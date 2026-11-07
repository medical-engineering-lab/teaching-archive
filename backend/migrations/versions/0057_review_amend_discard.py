"""Phase 104：允许 review_record.action = amend_discard。

背景：`discard_amend_draft()` 会写一条 `review_record(action="amend_discard")`，
但旧 CHECK 约束未包含该值，导致废弃事务触发 CheckViolationError 并整体回滚。

Revision ID: 0057_review_amend_discard
Revises: 0056_item_prev_status
Create Date: 2026-10-09
"""

from __future__ import annotations

from alembic import op

revision = "0057_review_amend_discard"
down_revision = "0056_item_prev_status"
branch_labels = None
depends_on = None

_ACTION_CHECK = (
    "action IN ('approve','reject','reopen','owner_transfer',"
    "'amend_request','amend_approve','amend_reject','amend_draft','amend_submit',"
    "'amend_discard')"
)
_ACTION_CHECK_OLD = (
    "action IN ('approve','reject','reopen','owner_transfer',"
    "'amend_request','amend_approve','amend_reject','amend_draft','amend_submit')"
)


def upgrade() -> None:
    op.drop_constraint("ck_review_record_action", "review_record", type_="check")
    op.create_check_constraint(
        "ck_review_record_action",
        "review_record",
        _ACTION_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint("ck_review_record_action", "review_record", type_="check")
    op.create_check_constraint(
        "ck_review_record_action",
        "review_record",
        _ACTION_CHECK_OLD,
    )
