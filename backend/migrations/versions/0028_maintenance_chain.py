"""Phase 24 教师档案维护链路：form_entry / task_batch / department_task /
maintenance_assignment / maintenance_item + archive.maintenance_item_id

Revision ID: 0028_maintenance_chain
Revises: 0027_instance_archive_link
Create Date: 2026-10-03

用户 2026-10-03 拍板（D1–D5）后的首次落地。业务结构：

```
form_entry（表库词条 · 维护口径）
task_batch（学院任务） → department_task（教研室任务）
  → maintenance_assignment（教师维护配置） → maintenance_item（教师实际维护项）
     → archive（现有档案落库，archive.maintenance_item_id）
```

**边界（不动既有任务链路）**：
- 新业务只写本迁移的 5 张新表；`archive_annual_task` / `archive_annual_task_item`
  只保留旧数据与只读兼容，不做双写、不新增活动数据（D5）。
- 维护项提交走既有「手工档案通道」（`archive_form_instance.archive_id`），
  **不写 `archive_annual_task_item`**，因此不污染任务应提交数 / 完成率 / 审核统计（D2/D4）。
- 审核沿用 `review_grant` 与现有 `submit_archive`，本迁移不建任何审核表。
- 「即将到期」是派生状态，不建状态列、不落库。

顺序注意：`maintenance_item.archive_id` 引用 `archive`、而 `archive.maintenance_item_id`
反向引用 `maintenance_item` —— 单向，无循环，先建 `maintenance_item` 再给 `archive` 加列。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0028_maintenance_chain"
down_revision = "0027_instance_archive_link"
branch_labels = None
depends_on = None

_OWNER_LEVELS = "'TEACHER','DEPARTMENT','COLLEGE'"
_FREQUENCIES = "'annual','semester','on_change','first','na'"
_MODES = "'ONLINE','ATTACHMENT','MIXED'"
_BATCH_STATUSES = "'draft','pending','published','closed','cancelled'"
_DEPT_TASK_STATUSES = "'pending','accepted','completed','closed','cancelled'"
_ASSIGNMENT_STATUSES = "'draft','active','paused','cancelled'"
_ITEM_STATUSES = "'pending','submitted','reviewing','rejected','completed','archived'"


def _in_list(raw: str) -> str:
    return f"status IN ({raw})"


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    # ------------------------------------------------------------------ 词条
    op.create_table(
        "form_entry",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("entry_code", sa.String(length=30), nullable=False),
        sa.Column("form_id", sa.BigInteger(), nullable=True),
        sa.Column("parent_entry_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("owner_level", sa.String(length=20), nullable=True),
        sa.Column("maintenance_mode", sa.String(length=20), nullable=True),
        sa.Column("frequency_override", sa.String(length=20), nullable=True),
        sa.Column(
            "allow_online_fill", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "allow_attachment", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "default_required", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("default_copies", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("source_note", sa.Text(), nullable=True),
        *_ts(),
    )
    op.create_index("uq_form_entry_code", "form_entry", ["entry_code"], unique=True)
    op.create_index("ix_form_entry_form", "form_entry", ["form_id"])
    op.create_index("ix_form_entry_parent", "form_entry", ["parent_entry_id"])
    op.create_check_constraint("ck_form_entry_code_not_empty", "form_entry", "entry_code <> ''")
    op.create_check_constraint(
        "ck_form_entry_owner_level",
        "form_entry",
        f"owner_level IS NULL OR owner_level IN ({_OWNER_LEVELS})",
    )
    op.create_check_constraint(
        "ck_form_entry_mode_raw",
        "form_entry",
        f"maintenance_mode IS NULL OR maintenance_mode IN ({_MODES})",
    )
    op.create_check_constraint(
        "ck_form_entry_frequency_override",
        "form_entry",
        f"frequency_override IS NULL OR frequency_override IN ({_FREQUENCIES})",
    )
    op.create_check_constraint("ck_form_entry_copies", "form_entry", "default_copies >= 1")

    # ------------------------------------------------------------ 学院任务
    op.create_table(
        "task_batch",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("batch_no", sa.String(length=60), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("term", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("college_id", sa.BigInteger(), nullable=False),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        *_ts(),
    )
    op.create_index("uq_task_batch_no", "task_batch", ["batch_no"], unique=True)
    op.create_index("ix_task_batch_college_year", "task_batch", ["college_id", "year"])
    op.create_index("ix_task_batch_status", "task_batch", ["status"])
    op.create_check_constraint("ck_task_batch_year", "task_batch", "year BETWEEN 2000 AND 2100")
    op.create_check_constraint("ck_task_batch_term", "task_batch", "term BETWEEN 0 AND 2")
    op.create_check_constraint("ck_task_batch_status", "task_batch", _in_list(_BATCH_STATUSES))

    # ---------------------------------------------------------- 教研室任务
    op.create_table(
        "department_task",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("college_id", sa.BigInteger(), nullable=False),
        sa.Column("department_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by", sa.BigInteger(), nullable=True),
        *_ts(),
    )
    op.create_index("uq_department_task", "department_task", ["batch_id", "department_id"], unique=True)
    op.create_index("ix_department_task_department", "department_task", ["department_id", "status"])
    op.create_index("ix_department_task_collapse", "department_task", ["college_id", "status"])
    op.create_check_constraint(
        "ck_department_task_status", "department_task", _in_list(_DEPT_TASK_STATUSES)
    )

    # -------------------------------------------------------- 教师维护配置
    op.create_table(
        "maintenance_assignment",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("department_task_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("form_version_id", sa.BigInteger(), nullable=True),
        sa.Column("entry_id", sa.BigInteger(), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("term", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("copies", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        *_ts(),
    )
    op.create_index(
        "uq_maintenance_assignment",
        "maintenance_assignment",
        ["department_task_id", "user_id", "form_id"],
        unique=True,
    )
    op.create_index(
        "ix_maintenance_assignment_user",
        "maintenance_assignment",
        ["user_id", "status", "deadline"],
    )
    op.create_index(
        "ix_maintenance_assignment_dept_task", "maintenance_assignment", ["department_task_id"]
    )
    op.create_check_constraint(
        "ck_maintenance_assignment_year", "maintenance_assignment", "year BETWEEN 2000 AND 2100"
    )
    op.create_check_constraint(
        "ck_maintenance_assignment_term", "maintenance_assignment", "term BETWEEN 0 AND 2"
    )
    op.create_check_constraint(
        "ck_maintenance_assignment_copies", "maintenance_assignment", "copies >= 1"
    )
    op.create_check_constraint(
        "ck_maintenance_assignment_status", "maintenance_assignment", _in_list(_ASSIGNMENT_STATUSES)
    )

    # -------------------------------------------------------- 教师维护项
    op.create_table(
        "maintenance_item",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("assignment_id", sa.BigInteger(), nullable=True),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("form_version_id", sa.BigInteger(), nullable=True),
        sa.Column("entry_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("college_id", sa.BigInteger(), nullable=False),
        sa.Column("department_id", sa.BigInteger(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("term", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("archive_id", sa.BigInteger(), nullable=True),
        sa.Column("form_instance_id", sa.BigInteger(), nullable=True),
        *_ts(),
    )
    op.create_index(
        "uq_maintenance_item_assignment", "maintenance_item", ["assignment_id"], unique=True
    )
    op.create_index(
        "ix_maintenance_item_user_status", "maintenance_item", ["user_id", "status", "deadline"]
    )
    op.create_index("ix_maintenance_item_form", "maintenance_item", ["form_id"])
    op.create_index("ix_maintenance_item_archive", "maintenance_item", ["archive_id"])
    op.create_check_constraint(
        "ck_maintenance_item_year", "maintenance_item", "year BETWEEN 2000 AND 2100"
    )
    op.create_check_constraint("ck_maintenance_item_term", "maintenance_item", "term BETWEEN 0 AND 2")
    op.create_check_constraint(
        "ck_maintenance_item_status", "maintenance_item", _in_list(_ITEM_STATUSES)
    )

    # --------------------------------------- 外键（先建表后挂，便于 down 干净）
    op.create_foreign_key(
        "fk_form_entry_form",
        "form_entry",
        "archive_form",
        ["form_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_form_entry_parent",
        "form_entry",
        "form_entry",
        ["parent_entry_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_task_batch_college",
        "task_batch",
        "department",
        ["college_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_task_batch_creator",
        "task_batch",
        "sys_user",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_department_task_batch",
        "department_task",
        "task_batch",
        ["batch_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_department_task_college",
        "department_task",
        "department",
        ["college_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_department_task_department",
        "department_task",
        "department",
        ["department_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_department_task_acceptor",
        "department_task",
        "sys_user",
        ["accepted_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_dept_task",
        "maintenance_assignment",
        "department_task",
        ["department_task_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_user",
        "maintenance_assignment",
        "sys_user",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_form",
        "maintenance_assignment",
        "archive_form",
        ["form_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_version",
        "maintenance_assignment",
        "archive_form_version",
        ["form_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_entry",
        "maintenance_assignment",
        "form_entry",
        ["entry_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_assignment_creator",
        "maintenance_assignment",
        "sys_user",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_item_assignment",
        "maintenance_item",
        "maintenance_assignment",
        ["assignment_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_item_form",
        "maintenance_item",
        "archive_form",
        ["form_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_item_version",
        "maintenance_item",
        "archive_form_version",
        ["form_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_item_entry",
        "maintenance_item",
        "form_entry",
        ["entry_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_item_user",
        "maintenance_item",
        "sys_user",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_item_college",
        "maintenance_item",
        "department",
        ["college_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_item_department",
        "maintenance_item",
        "department",
        ["department_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_maintenance_item_archive",
        "maintenance_item",
        "archive",
        ["archive_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_maintenance_item_instance",
        "maintenance_item",
        "archive_form_instance",
        ["form_instance_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # ------------------------- archive 增列（引用 maintenance_item，故后置）
    op.add_column("archive", sa.Column("maintenance_item_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_archive_maintenance_item",
        "archive",
        "maintenance_item",
        ["maintenance_item_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_archive_maintenance_item", "archive", ["maintenance_item_id"])

    # ---------------------------- 通知类型扩展：maintenance_assigned
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint(
        "ck_notification_type",
        "sys_notification",
        "type IN ('item_due','item_overdue','item_rejected','review_pending',"
        "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint(
        "ck_notification_type",
        "sys_notification",
        "type IN ('item_due','item_overdue','item_rejected','review_pending','manual_remind')",
    )

    op.drop_index("ix_archive_maintenance_item", table_name="archive")
    op.drop_constraint("fk_archive_maintenance_item", "archive", type_="foreignkey")
    op.drop_column("archive", "maintenance_item_id")

    op.drop_table("maintenance_item")
    op.drop_table("maintenance_assignment")
    op.drop_table("department_task")
    op.drop_table("task_batch")
    op.drop_table("form_entry")
