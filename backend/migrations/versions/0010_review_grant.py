"""Phase 23 阶段二：审核授权表（review_grant）。

审核授权独立于角色与数据范围：超管把"谁审哪个组织提交的什么"挂在组织节点上，
解决"审核一律上到最高管理"。详见 docs/phase23-stage2-review-grant.md。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_review_grant"
down_revision = "0009_form_attachment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_grant",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "grantee_user_id",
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
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("also_handles_lower", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("can_reject", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "granted_by",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("status", sa.BigInteger(), nullable=False, server_default="1"),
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
            "target_type IN ('TASK_ITEM','ARCHIVE','BOTH')", name="ck_review_grant_target"
        ),
    )
    op.create_index(
        "uq_review_grant_active",
        "review_grant",
        ["grantee_user_id", "org_id", "target_type"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_review_grant_org", "review_grant", ["org_id", "target_type"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_review_grant_org", table_name="review_grant")
    op.drop_index("uq_review_grant_active", table_name="review_grant")
    op.drop_table("review_grant")
