"""Phase 49 维护档案配置闭环：仅附件 + 说明 + 撤销 + 组织范围面板

Revision ID: 0039_maintenance_config
Revises: 0038_theme_by_name
Create Date: 2026-10-05

方案见 docs/phase49-maintenance-config.md。

本迁移内容：

1. `maintenance_assignment.form_id` / `maintenance_item.form_id` 放开为**可空**
   —— 「表格不是必选，没选就没有表格」= 仅附件维护档案。
2. `maintenance_assignment` 新增 `remark`（说明，「修改配置」可改）。
3. `ck_maintenance_item_status` 放开加 `'cancelled'`
   —— 撤销：不删记录，配置与维护项状态都改 `cancelled`。
4. 新增部分唯一索引 `uq_maintenance_assignment_attach (department_task_id, user_id)`
   WHERE `form_id IS NULL` —— 旧唯一索引对 NULL 不去重，保证同一人同一来源
   只有一条"仅附件"配置（重复保存幂等）。

不删旧数据、不动 review_grant 机制。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0039_maintenance_config"
down_revision = "0038_theme_by_name"
branch_labels = None
depends_on = None

_ITEM_STATUSES_NEW = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled'"
)
_ITEM_STATUSES_OLD = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived'"
)


def _replace_item_status_check() -> None:
    op.execute("ALTER TABLE maintenance_item DROP CONSTRAINT IF EXISTS ck_maintenance_item_status")
    op.execute(
        "ALTER TABLE maintenance_item ADD CONSTRAINT ck_maintenance_item_status "
        f"CHECK (status IN ({_ITEM_STATUSES_NEW}))"
    )


def _restore_item_status_check() -> None:
    op.execute("ALTER TABLE maintenance_item DROP CONSTRAINT IF EXISTS ck_maintenance_item_status")
    op.execute(
        "ALTER TABLE maintenance_item ADD CONSTRAINT ck_maintenance_item_status "
        f"CHECK (status IN ({_ITEM_STATUSES_OLD}))"
    )


def upgrade() -> None:
    # 1) 仅附件维护：form_id 可空（配置层 + 维护项层）
    op.alter_column("maintenance_assignment", "form_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("maintenance_item", "form_id", existing_type=sa.BigInteger(), nullable=True)
    # 2) 说明（「修改配置」可改）
    op.add_column("maintenance_assignment", sa.Column("remark", sa.String(length=500), nullable=True))
    # 3) 撤销：维护项状态放开 cancelled
    _replace_item_status_check()
    # 4) 同人同来源只一条"仅附件"配置（旧唯一索引对 NULL form_id 不去重）
    op.create_index(
        "uq_maintenance_assignment_attach",
        "maintenance_assignment",
        ["department_task_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("form_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_maintenance_assignment_attach", table_name="maintenance_assignment")
    _restore_item_status_check()
    op.drop_column("maintenance_assignment", "remark")
    op.alter_column("maintenance_item", "form_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column(
        "maintenance_assignment", "form_id", existing_type=sa.BigInteger(), nullable=False
    )
