"""Phase 23 阶段四 4.2b：组织节点岗位表（department_position）。

组织节点声明「填报人 / 初审人 / 复审人」（支持多人与代理）。声明性元数据；
审核人实际来源仍是 `review_grant`。详见 docs/phase23-stage4-org-permission.md 第 4 节。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_department_position"
down_revision = "0010_review_grant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "department_position",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "department_id",
            sa.BigInteger(),
            sa.ForeignKey("department.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.String(length=16), nullable=False),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("is_agent", sa.Boolean(), nullable=False, server_default="false"),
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
        sa.CheckConstraint(
            "position IN ('FILLER','REVIEWER1','REVIEWER2')", name="ck_department_position"
        ),
    )
    op.create_index(
        "uq_department_position_active",
        "department_position",
        ["department_id", "position", "user_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_department_position_node",
        "department_position",
        ["department_id", "position"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_department_position_node", table_name="department_position")
    op.drop_index("uq_department_position_active", table_name="department_position")
    op.drop_table("department_position")
