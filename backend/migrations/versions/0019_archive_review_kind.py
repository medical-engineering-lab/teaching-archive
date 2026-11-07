"""Archive review kind for archive submission vs archive edit.

Revision ID: 0019_archive_review_kind
Revises: 0018_notification_types
Create Date: 2026-09-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_archive_review_kind"
down_revision = "0018_notification_types"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("archive", sa.Column("review_kind", sa.String(length=30), nullable=True))
    op.create_check_constraint(
        "ck_archive_review_kind",
        "archive",
        "review_kind IS NULL OR review_kind IN ('ARCHIVE_SUBMIT','ARCHIVE_EDIT')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_archive_review_kind", "archive", type_="check")
    op.drop_column("archive", "review_kind")
