"""add notification table and notify config group

Revision ID: 0007_notification
Revises: 0006_task_review
Create Date: 2026-09-29

Phase 16.6 提醒/催办（v1 仅站内通知）：

- 新增 `sys_notification`（第 21 张业务表）：个人资源，读接口服务层强制 `user_id = 当前用户`，
  **不新增权限码**。`(user_id, dedup_key)` 部分唯一索引保证扫描/事件重复执行不产生重复通知。
- `system_config.config_group` 的 CHECK 增加 `notify`（提醒配置分组），既有行不受影响。

本迁移不做数据回填：新表为空，`notify.*` 配置项由幂等初始化脚本（`scripts/init_db.py`）写入。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_notification"
down_revision: str | None = "0006_task_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_GROUPS = "'upload','conversion','archive','security','system'"
_NEW_GROUPS = "'upload','conversion','archive','security','system','notify'"


def upgrade() -> None:
    op.create_table(
        "sys_notification",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(length=30), nullable=False),
        sa.Column("level", sa.String(length=10), nullable=False, server_default=sa.text("'INFO'")),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.String(length=500), nullable=False),
        sa.Column("ref_type", sa.String(length=50), nullable=True),
        sa.Column("ref_id", sa.BigInteger(), nullable=True),
        sa.Column("dedup_key", sa.String(length=120), nullable=True),
        sa.Column(
            "is_read", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["sys_user.id"],
            name="fk_notification_user",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "type IN ('item_due','item_overdue','item_rejected','review_pending','manual_remind')",
            name="ck_notification_type",
        ),
        sa.CheckConstraint("level IN ('INFO','WARNING','DANGER')", name="ck_notification_level"),
    )
    op.create_index(
        "uq_notification_dedup",
        "sys_notification",
        ["user_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )
    op.create_index(
        "ix_notification_user_read_time",
        "sys_notification",
        ["user_id", "is_read", "created_at"],
    )
    op.create_index("ix_notification_user_time", "sys_notification", ["user_id", "created_at"])
    op.create_index("ix_notification_created", "sys_notification", ["created_at"])

    # 配置分组 CHECK 扩展：新增 notify
    op.drop_constraint("ck_config_group", "system_config", type_="check")
    op.create_check_constraint(
        "ck_config_group", "system_config", f"config_group IN ({_NEW_GROUPS})"
    )


def downgrade() -> None:
    # notify 分组的配置行必须先删除/迁移，否则新 CHECK 会失败
    op.execute("DELETE FROM system_config WHERE config_group = 'notify'")
    op.drop_constraint("ck_config_group", "system_config", type_="check")
    op.create_check_constraint(
        "ck_config_group", "system_config", f"config_group IN ({_OLD_GROUPS})"
    )

    op.drop_index("ix_notification_created", table_name="sys_notification")
    op.drop_index("ix_notification_user_time", table_name="sys_notification")
    op.drop_index("ix_notification_user_read_time", table_name="sys_notification")
    op.drop_index("uq_notification_dedup", table_name="sys_notification")
    op.drop_table("sys_notification")
