"""cascade form instance children on archive purge

Revision ID: 0028_form_instance_cascade
Revises: 0027_instance_archive_link
"""

from __future__ import annotations

from alembic import op

revision = "0028_form_instance_cascade"
down_revision = "0027_instance_archive_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("fk_form_data_instance", "archive_form_data", type_="foreignkey")
    op.create_foreign_key(
        "fk_form_data_instance",
        "archive_form_data",
        "archive_form_instance",
        ["instance_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("fk_form_pdf_instance", "archive_form_pdf", type_="foreignkey")
    op.create_foreign_key(
        "fk_form_pdf_instance",
        "archive_form_pdf",
        "archive_form_instance",
        ["instance_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_form_pdf_instance", "archive_form_pdf", type_="foreignkey")
    op.create_foreign_key(
        "fk_form_pdf_instance",
        "archive_form_pdf",
        "archive_form_instance",
        ["instance_id"],
        ["id"],
    )
    op.drop_constraint("fk_form_data_instance", "archive_form_data", type_="foreignkey")
    op.create_foreign_key(
        "fk_form_data_instance",
        "archive_form_data",
        "archive_form_instance",
        ["instance_id"],
        ["id"],
    )