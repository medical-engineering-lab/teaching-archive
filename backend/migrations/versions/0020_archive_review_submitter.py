"""Track the actual archive review submitter.

Revision ID: 0020_archive_review_submitter
Revises: 0019_archive_review_kind
Create Date: 2026-09-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020_archive_review_submitter"
down_revision = "0019_archive_review_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column("review_submitter_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_archive_review_submitter",
        "archive",
        "sys_user",
        ["review_submitter_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_archive_review_submitter", "archive", type_="foreignkey")
    op.drop_column("archive", "review_submitter_id")
