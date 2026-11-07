"""Phase 97：材料「作废留档」需记住删除前状态（审核退回要还原）。

方案见 `docs/phase97-material-delete-review-and-consistency.md` §3.2。

改动：

1. `maintenance_item` 新增 `prev_status VARCHAR(20) NULL` —— 教研「删除」= 作废留档时，
   把原状态（draft / finalized）记到本列；审核通过后真删该行，审核退回则按本列还原原状态。
2. 加 CHECK：`prev_status IS NULL OR prev_status IN ('draft','finalized','cancelled')`。

与 `archive.prev_status`（Phase 45 两段式）同款惯例，不新造范式。

Revision ID: 0056_item_prev_status
Revises: 0055_maint_status_lifecycle
Create Date: 2026-10-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0056_item_prev_status"
down_revision = "0055_maint_status_lifecycle"
branch_labels = None
depends_on = None

_PREV_STATUS_CHECK = (
    "prev_status IS NULL OR prev_status IN ('draft','finalized','cancelled')"
)


def upgrade() -> None:
    op.add_column(
        "maintenance_item",
        sa.Column("prev_status", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "ck_maintenance_item_prev_status",
        "maintenance_item",
        _PREV_STATUS_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_maintenance_item_prev_status", "maintenance_item", type_="check"
    )
    op.drop_column("maintenance_item", "prev_status")
