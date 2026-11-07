"""add academic year term periods

Revision ID: 0025_academic_year_terms
Revises: 0024_archive_edit_pdf_dirty
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_academic_year_terms"
down_revision: str | None = "0024_archive_edit_pdf_dirty"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("academic_year", sa.Column("term1_start_date", sa.Date(), nullable=True))
    op.add_column("academic_year", sa.Column("term1_end_date", sa.Date(), nullable=True))
    op.add_column("academic_year", sa.Column("term2_start_date", sa.Date(), nullable=True))
    op.add_column("academic_year", sa.Column("term2_end_date", sa.Date(), nullable=True))
    op.add_column(
        "academic_year",
        sa.Column("current_term", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        UPDATE academic_year
        SET term1_start_date = start_date,
            term1_end_date = COALESCE(term1_deadline, start_date + INTERVAL '1 day'),
            term2_start_date = COALESCE(term1_deadline, start_date + INTERVAL '1 day') + INTERVAL '1 day',
            term2_end_date = end_date
        WHERE term1_start_date IS NULL
        """
    )
    for column in (
        "term1_start_date",
        "term1_end_date",
        "term2_start_date",
        "term2_end_date",
    ):
        op.alter_column("academic_year", column, nullable=False)
    op.create_check_constraint(
        "ck_academic_year_current_term",
        "academic_year",
        "current_term BETWEEN 0 AND 2",
    )


def downgrade() -> None:
    op.drop_constraint("ck_academic_year_current_term", "academic_year", type_="check")
    for column in (
        "term2_end_date",
        "term2_start_date",
        "term1_end_date",
        "term1_start_date",
        "current_term",
    ):
        op.drop_column("academic_year", column)