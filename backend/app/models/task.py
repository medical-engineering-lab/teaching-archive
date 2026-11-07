"""年度任务模型：任务汇总与可追溯的任务项。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class ArchiveAnnualTask(Base, TimestampMixin, SoftDeleteMixin):
    """学年任务汇总。统计值只由服务端重算，API 不接受客户端写入。"""

    __tablename__ = "archive_annual_task"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # 学期：0=全学年（默认），1=第一学期，2=第二学期（方案 C 完整版）
    term: Mapped[int] = mapped_column(
        SmallInteger, default=0, server_default=text("0"), nullable=False
    )
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False
    )
    # 阶段六 6.2：任务绑定的主题（栏目树顶层祖先）；过渡期可空，6.8 收口为 NOT NULL + 唯一键
    topic_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=True
    )
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    # 计数口径（Phase 16.4，单一来源 recalculate_task）：
    # required = 有效任务项数（排除 waived/cancelled）；
    # submitted = 已提交过（submitted/reviewing/completed）；
    # completed = 审核通过（**完成率分子**）；reviewing = 待审核；rejected = 已退回；
    # pending = 待提交（pending）；overdue = 逾期未提交（overdue）。
    required_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    submitted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reviewing_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overdue_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0"), nullable=False
    )
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # 2026-09-30：任务类型。ANNUAL=年度任务（按学年/学期周期下发，计入完成率）；
    # ADHOC=临时任务（一次性交办，不计入年度完成率，仍走同一套提交/审核闭环）。
    kind: Mapped[str] = mapped_column(
        String(12), nullable=False, default="ANNUAL", server_default=text("'ANNUAL'")
    )
    # 6.6 绑表下发（8.12）：NONE=不绑表（执行人自主选表，不计完成率）；SPECIFIED=绑表（应提交清单）
    bind_mode: Mapped[str] = mapped_column(
        String(12), nullable=False, default="NONE", server_default=text("'NONE'")
    )
    allow_extra: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    requirement: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_task_year"),
        CheckConstraint("term BETWEEN 0 AND 2", name="ck_task_term"),
        CheckConstraint(
            "status IN ('pending','partial','completed','overdue','cancelled')",
            name="ck_task_status",
        ),
        CheckConstraint(
            "completion_rate >= 0 AND completion_rate <= 100", name="ck_task_rate"
        ),
        CheckConstraint("bind_mode IN ('NONE','SPECIFIED')", name="ck_task_bind_mode"),
        Index(
            "uq_task_scope",
            "year",
            "term",
            "category_id",
            "college_id",
            "department_id",
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index("ix_task_year_org", "year", "college_id", "department_id", "category_id"),
        Index("ix_task_topic", "topic_id"),
        Index("ix_task_year_status", "year", "status"),
        Index("ix_task_deadline", "deadline"),
    )


class ArchiveAnnualTaskItem(Base, TimestampMixin, SoftDeleteMixin):
    """任务项：一项应提交档案，是完成率与缺失明细的追溯单位。

    关联方向固定为档案指向任务项（archive.task_item_id），因此一个任务项可挂多份档案。
    """

    __tablename__ = "archive_annual_task_item"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_annual_task.id", ondelete="CASCADE"), nullable=False
    )
    item_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    responsible_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    deadline: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 审核闭环（Phase 16.4）：审核人 / 审核时间 / 退回原因（退回必填）。
    # 多次退回的历史动作由 operation_log 追踪，第一版不建审核历史表。
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','submitted','reviewing','rejected','completed',"
            "'overdue','waived','cancelled')",
            name="ck_task_item_status",
        ),
        Index("uq_task_item_no", "task_id", "item_no", unique=True),
        Index("ix_task_item_task_status", "task_id", "status"),
        Index("ix_task_item_responsible", "responsible_user_id", "status", "deadline"),
        Index("ix_task_item_assigned_by", "assigned_by"),
        Index("ix_task_item_reviewed_by", "reviewed_by", "reviewed_at"),
    )


class TaskRequiredForm(Base, TimestampMixin):
    """应提交清单（8.12 / 阶段六 6.6）：绑表模式下任务绑定的一张表（copies=同表份数）。"""

    __tablename__ = "task_required_form"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_annual_task.id", ondelete="CASCADE"), nullable=False
    )
    form_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="RESTRICT"), nullable=False
    )
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    copies: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        Index("ix_task_required_form_task", "task_id"),
        Index("uq_task_required_form", "task_id", "form_id", unique=True),
    )


class AnnualTaskPreset(Base, TimestampMixin, SoftDeleteMixin):
    """可维护的年度任务预设。"""

    __tablename__ = "annual_task_preset"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    topic_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    college_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="SET NULL"), nullable=True
    )
    department_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index("ix_annual_task_preset_owner", "owner_id"),
        Index("ix_annual_task_preset_topic", "topic_id"),
    )


class AnnualTaskPresetForm(Base):
    """年度任务预设包含的表单清单。"""

    __tablename__ = "annual_task_preset_form"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    preset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("annual_task_preset.id", ondelete="CASCADE"), nullable=False
    )
    form_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="RESTRICT"), nullable=False
    )
    copies: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))

    __table_args__ = (
        Index("uq_annual_task_preset_form", "preset_id", "form_id", unique=True),
        Index("ix_annual_task_preset_form_preset", "preset_id"),
    )

