"""add must_change_password to sys_user

Revision ID: 0002_must_change_password
Revises: 0001_init_schema
Create Date: 2026-09-27

承载“首次登录 / 管理员重置密码后强制修改密码”的持久化标记。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_must_change_password"
down_revision: str | None = "0001_init_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sys_user",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("sys_user", "must_change_password")
