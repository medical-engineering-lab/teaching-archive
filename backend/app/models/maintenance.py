"""教师档案维护链路模型（Phase 24，方案见 docs/maintenance-chain.md）。

五张表构成一条与既有任务链路**并存**的新业务线：

```
form_entry（表库词条，维护口径）
task_batch（学院任务） → department_task（教研室任务）
  → maintenance_assignment（教师维护配置） → maintenance_item（教师实际维护项）
     → archive（现有档案落库，archive.maintenance_item_id）
```

**边界（D5 拍板）**：
- 新业务只写本模块的表；`archive_annual_task` / `archive_annual_task_item`
  只保留旧数据与只读兼容，**不做双写、不新增活动数据**。
- 维护项提交走既有「手工档案通道」（`archive_form_instance.archive_id`），
  **不写 `archive_annual_task_item`**，因此不污染任务应提交数 / 完成率 / 审核统计。
- 审核完全沿用 `review_grant` 与现有 `submit_archive`/`review_archive`，本模块不设审核状态。
"""

from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

_OWNER_LEVELS = "'TEACHER','DEPARTMENT','COLLEGE'"
_FREQUENCIES = "'annual','semester','on_change','first','na'"
_MAINTENANCE_MODES = "'ONLINE','ATTACHMENT','MIXED'"
# Phase 27：状态口径对齐《学院管理员端完整改造方案》第十四章
_BATCH_STATUSES = "'draft','published','in_progress','partial','completed','cancelled'"
_DEPT_TASK_STATUSES = "'pending','accepted','in_progress','completed','cancelled'"
_ASSIGNMENT_STATUSES = "'draft','active','paused','cancelled'"
# Phase 34：新增 ready —— 项目档案里协作人填完自己那部分、标记完成，等负责人最终提交。
# 单人维护档案不使用 ready。
# Phase 64：维护档案的年度记录改用 draft/finalized/cancelled（不再用 submitted/reviewing/
#   rejected/completed/archived）。项目档案协作人沿用旧值，故这里是**并集**——
#   整表替换会直接打断项目链路（见 docs/phase64-maintenance-archive-rework.md §2.2）。
# Phase 68：**去掉 locked** —— 维护档案没有锁定，确认只是状态标记，教师随时可继续编辑
#   （见 docs/phase68-maintenance-unlock-and-entry-attachments.md）。
_ITEM_STATUSES = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled',"
    "'draft','finalized'"
)
# Phase 64：维护档案年度记录的合法状态（新口径；Phase 68 去 locked）
MAINTENANCE_ITEM_STATUSES = ("draft", "finalized", "cancelled")
# Phase 27：维护项来源（学院直发个人是例外链路，需可审计）
_ITEM_SOURCES = "'DEPARTMENT_CONFIG','COLLEGE_DIRECT','SYSTEM_FALLBACK'"


class FormEntry(Base, TimestampMixin):
    """表库词条：给 `archive_form`（表格本体）挂一层**维护业务属性**（D3 双目录）。

    `archive_form` 是固定 85 表目录（删行会毁历史版本绑定），词条是业务口径、
    需要超管按实际业务增删。分工：**表号 / 表名 / 字段定义一律不在本表重复维护**；
    `form_id` 是真实外键，删表会被 RESTRICT 挡住。
    """

    __tablename__ = "form_entry"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    entry_code: Mapped[str] = mapped_column(String(30), nullable=False)
    form_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="RESTRICT"), nullable=True
    )
    parent_entry_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("form_entry.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    owner_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    maintenance_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 周期覆盖：NULL = 沿用 archive_form.form_frequency
    frequency_override: Mapped[str | None] = mapped_column(String(20), nullable=True)
    allow_online_fill: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default=sa.text("true")
    )
    allow_attachment: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default=sa.text("true")
    )
    default_required: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=sa.text("false")
    )
    default_copies: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False, server_default="1"
    )
    active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default=sa.text("true")
    )
    source_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "entry_code <> ''", name="ck_form_entry_code_not_empty"
        ),
        CheckConstraint(f"owner_level IS NULL OR owner_level IN ({_OWNER_LEVELS})", name="ck_form_entry_owner_level"),
        CheckConstraint(
            f"maintenance_mode IS NULL OR maintenance_mode IN ({_MAINTENANCE_MODES})",
            name="ck_form_entry_mode_raw",
        ),
        CheckConstraint(
            f"frequency_override IS NULL OR frequency_override IN ({_FREQUENCIES})",
            name="ck_form_entry_frequency_override",
        ),
        CheckConstraint("default_copies >= 1", name="ck_form_entry_copies"),
        Index("uq_form_entry_code", "entry_code", unique=True),
        Index("ix_form_entry_form", "form_id"),
        Index("ix_form_entry_parent", "parent_entry_id"),
    )


class TaskBatch(Base, TimestampMixin):
    """学院任务：本业务线的**唯一写入入口**（D5，新业务只写 task_batch）。"""

    __tablename__ = "task_batch"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    batch_no: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # 0 全学年 / 1 第一学期 / 2 第二学期（学年是主维度，学期是其子维度）
    term: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    # 2026-10-05（需求）：项目**固定的表格集合**（学院下发时选定，
    # 教研室不再选表；成员按这些表各自填报）。
    form_ids: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_task_batch_year"),
        CheckConstraint("term BETWEEN 0 AND 2", name="ck_task_batch_term"),
        CheckConstraint(f"status IN ({_BATCH_STATUSES})", name="ck_task_batch_status"),
        Index("uq_task_batch_no", "batch_no", unique=True),
        Index("ix_task_batch_college_year", "college_id", "year"),
        Index("ix_task_batch_status", "status"),
    )


class DepartmentTask(Base, TimestampMixin):
    """教研室任务：学院任务的下发结果，一个学院任务对一个教研室只一条。"""

    __tablename__ = "department_task"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("task_batch.id", ondelete="CASCADE"), nullable=False
    )
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    accepted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            f"status IN ({_DEPT_TASK_STATUSES})", name="ck_department_task_status"
        ),
        # ★「下发」幂等：重复下发同一个学院任务不会产生第二条
        Index("uq_department_task", "batch_id", "department_id", unique=True),
        Index("ix_department_task_department", "department_id", "status"),
        Index("ix_department_task_collapse", "college_id", "status"),
    )


class MaintenanceAssignment(Base, TimestampMixin):
    """教师维护配置：谁维护哪张表（配置层，可多次配置、可改期）。"""

    __tablename__ = "maintenance_assignment"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    # ★ Phase 27：学院「直发个人」不挂教研室任务，故由 NOT NULL 放宽为可空
    department_task_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("department_task.id", ondelete="CASCADE"),
        nullable=True,
    )
    # ★ Phase 27：来源可审计（DEPARTMENT_CONFIG 默认 / COLLEGE_DIRECT 学院直发 / SYSTEM_FALLBACK 系统兜底）
    source_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="DEPARTMENT_CONFIG", server_default="DEPARTMENT_CONFIG"
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    # Phase 49：可空 —— 「仅附件」维护配置不挂表格
    form_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="RESTRICT"), nullable=True
    )
    form_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("archive_form_version.id", ondelete="SET NULL"),
        nullable=True,
    )
    entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("form_entry.id", ondelete="SET NULL"), nullable=True
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    term: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    copies: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False, server_default="1"
    )
    required: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=sa.text("false")
    )
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    effective_from: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    # Phase 49：说明（「修改配置」只允许改 截止时间 + 说明）
    remark: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_maintenance_assignment_year"),
        CheckConstraint("term BETWEEN 0 AND 2", name="ck_maintenance_assignment_term"),
        CheckConstraint("copies >= 1", name="ck_maintenance_assignment_copies"),
        CheckConstraint(
            f"status IN ({_ASSIGNMENT_STATUSES})", name="ck_maintenance_assignment_status"
        ),
        CheckConstraint(f"source_type IN ({_ITEM_SOURCES})", name="ck_maintenance_assignment_source"),
        # 同配置重复插入幂等
        Index(
            "uq_maintenance_assignment", "department_task_id", "user_id", "form_id", unique=True
        ),
        Index("ix_maintenance_assignment_user", "user_id", "status", "deadline"),
        Index("ix_maintenance_assignment_dept_task", "department_task_id"),
        # Phase 49：仅附件配置（form_id IS NULL）去重 —— 旧唯一索引对 NULL 不生效
        Index(
            "uq_maintenance_assignment_attach",
            "department_task_id",
            "user_id",
            unique=True,
            postgresql_where=text("form_id IS NULL"),
        ),
    )


class MaintenanceItem(Base, TimestampMixin):
    """维护项 = **一份材料**（Phase 72 术语，旧称「年度记录」）。

    一条逻辑档案（`archive`）下挂 N 份材料，各自独立：内容（`form_instance`）、
    附件、版本链（`archive_revision`）、归档 PDF 互不影响。
    `status`：`draft`=编辑中；`finalized`=**已提交过**（可再次提交）；`cancelled`=作废。
    `year`/`term` 仅作历史属性保留，**退出业务**（不分组、不筛选、不参与幂等）。
    """

    __tablename__ = "maintenance_item"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    assignment_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("maintenance_assignment.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Phase 49：可空 —— 「仅附件」维护档案没有表格（教师只上传附件）
    form_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="RESTRICT"), nullable=True
    )
    form_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("archive_form_version.id", ondelete="SET NULL"),
        nullable=True,
    )
    entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("form_entry.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    term: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # Phase 27：来源随配置继承（学院直发个人 → COLLEGE_DIRECT），供统计分析下钻
    source_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="DEPARTMENT_CONFIG", server_default="DEPARTMENT_CONFIG"
    )
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    # Phase 34：管理员「补交」豁免标记 —— 置 True 后忽略截止时间锁定（补交流程，见方案 §4.1）
    late_allowed: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=sa.text("false")
    )
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 2026-10-05：配置端写给教师的说明（无表项目也可独立保存/展示）
    remark: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 落库档案（手工通道）。与 archive.task_item_id 并列构成「档案来源判据」
    archive_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="SET NULL"), nullable=True
    )
    form_instance_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_form_instance.id", ondelete="SET NULL"), nullable=True
    )
    # Phase 72「材料化」：一条 maintenance_item = 一份**材料**（不再叫年度记录）。
    # title：材料名，老师可填；空则提交时自动生成 `{表名}-{工号}-{yyyyMMdd-HHmm}`。
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # entry_no：材料编号 `{工号}-{yyyyMMdd-HHmm}`；**提交时生成**，生成后不回改。
    entry_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Phase 97 §3.2：教研「删除」= 作废留档时记住删除前状态（draft / finalized），
    # 审核通过即真删该行、审核退回按本列还原。与 `archive.prev_status`（Phase 45 两段式）
    # 同款惯例，不新造范式。NULL = 非「本轮待删」行（历史 cancelled 行不得被误恢复）。
    prev_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Phase 130 §A1：本材料是在**哪一轮「归档后修改」**里新增的（指向 `review_record.id`，刻意**不带 FK**）
    # 语义：「这份材料还没进过归档产物」—— 本轮可直接删（§A3）、放弃修改即撤销（§A4）。存量全为 NULL（老材料行为不变）
    amend_round_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_maintenance_item_year"),
        CheckConstraint(
            "prev_status IS NULL OR prev_status IN ('draft','finalized','cancelled')",
            name="ck_maintenance_item_prev_status",
        ),
        CheckConstraint("term BETWEEN 0 AND 2", name="ck_maintenance_item_term"),
        CheckConstraint(
            f"status IN ({_ITEM_STATUSES})", name="ck_maintenance_item_status"
        ),
        Index("ix_maintenance_item_deadline", "deadline", "late_allowed"),
        CheckConstraint(f"source_type IN ({_ITEM_SOURCES})", name="ck_maintenance_item_source"),
        # ★一个配置只产一条维护项：配置重跑只覆盖、不新增
        Index("uq_maintenance_item_assignment", "assignment_id", unique=True),
        Index("ix_maintenance_item_user_status", "user_id", "status", "deadline"),
        Index("ix_maintenance_item_form", "form_id"),
        Index("ix_maintenance_item_archive", "archive_id"),
        # Phase 64：维护档案按「逻辑档案 + 年度」查年度记录
        Index("ix_maintenance_item_archive_year", "archive_id", "year", "term"),
    )
