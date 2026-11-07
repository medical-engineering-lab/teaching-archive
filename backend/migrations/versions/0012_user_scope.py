"""Phase 23 阶段四 4.4：用户数据范围例外表（user_scope）。

默认数据范围由用户组织节点自动推导；本表只存例外（跨学院、全校只读等）。
详见 docs/phase23-stage4-org-permission.md 第 7 节。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_user_scope"
down_revision = "0011_department_position"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_scope",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "org_id",
            sa.BigInteger(),
            sa.ForeignKey("department.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "include_descendants", sa.Boolean(), nullable=False, server_default="true"
        ),
        sa.Column("access", sa.String(length=10), nullable=False),
        sa.Column("remark", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("access IN ('READ','WRITE')", name="ck_user_scope_access"),
    )
    op.create_index(
        "uq_user_scope_active",
        "user_scope",
        ["user_id", "org_id", "access"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_user_scope_user", "user_scope", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_user_scope_user", table_name="user_scope")
    op.drop_index("uq_user_scope_active", table_name="user_scope")
    op.drop_table("user_scope")
