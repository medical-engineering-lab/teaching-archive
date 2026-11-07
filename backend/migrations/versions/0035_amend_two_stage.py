"""Phase 45 归档修改「先修改，再提交审核」两段式：新增「修改中」标记

Revision ID: 0035_amend_two_stage
Revises: 0034_manual_archive_type
Create Date: 2026-10-04

方案见 docs/phase45-amend-two-stage-design.md。

本迁移内容：

1. `archive.review_kind` CHECK 放开，新增 **`ARCHIVE_AMEND_DRAFT`**（"修改中"标记）
   —— 申请修改后档案仍是 `archived`，只是带了该标记；点了「提交审核」才换成 `ARCHIVE_AMEND`。
   刻意**不新增** `archive.status` 取值（状态仍五态），避免状态机膨胀。
2. `review_record.action` CHECK 放开，新增 **`amend_draft`**（建修改申请）/ **`amend_submit`**（提交审核）。
   `amend_request` / `amend_approve` / `amend_reject` 已在 Phase 37 存在。

不新增表、不删旧数据、不改 review_grant 机制。
"""

from __future__ import annotations

from alembic import op

revision = "0035_amend_two_stage"
down_revision = "0034_manual_archive_type"
branch_labels = None
depends_on = None

_KINDS_NEW = (
    "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE','ARCHIVE_AMEND','ARCHIVE_AMEND_DRAFT')"
)
_KINDS_OLD = "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE','ARCHIVE_AMEND')"

_ACTIONS_NEW = (
    "('approve','reject','reopen','owner_transfer',"
    "'amend_request','amend_approve','amend_reject','amend_draft','amend_submit')"
)
_ACTIONS_OLD = (
    "('approve','reject','reopen','owner_transfer',"
    "'amend_request','amend_approve','amend_reject')"
)


def _replace(constraint_table: str, constraint: str, expression: str) -> None:
    op.execute(f"ALTER TABLE {constraint_table} DROP CONSTRAINT IF EXISTS {constraint}")
    op.execute(f"ALTER TABLE {constraint_table} ADD CONSTRAINT {constraint} CHECK ({expression})")


def upgrade() -> None:
    _replace(
        "archive",
        "ck_archive_review_kind",
        f"review_kind IS NULL OR review_kind IN {_KINDS_NEW}",
    )
    _replace(
        "review_record",
        "ck_review_record_action",
        f"action IN {_ACTIONS_NEW}",
    )


def downgrade() -> None:
    _replace(
        "review_record",
        "ck_review_record_action",
        f"action IN {_ACTIONS_OLD}",
    )
    _replace(
        "archive",
        "ck_archive_review_kind",
        f"review_kind IS NULL OR review_kind IN {_KINDS_OLD}",
    )
