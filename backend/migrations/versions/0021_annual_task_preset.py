"""Annual task presets.

Revision ID: 0021_annual_task_preset
Revises: 0020_archive_review_submitter
Create Date: 2026-10-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021_annual_task_preset"
down_revision = "0020_archive_review_submitter"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "annual_task_preset",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("college_id", sa.BigInteger(), nullable=True),
        sa.Column("department_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["topic_id"], ["archive_category.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_id"], ["sys_user.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["college_id"], ["department.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_annual_task_preset_owner", "annual_task_preset", ["owner_id"])
    op.create_index("ix_annual_task_preset_topic", "annual_task_preset", ["topic_id"])
    op.create_table(
        "annual_task_preset_form",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("preset_id", sa.BigInteger(), nullable=False),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("copies", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("sort", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(["preset_id"], ["annual_task_preset.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["form_id"], ["archive_form.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_annual_task_preset_form", "annual_task_preset_form", ["preset_id", "form_id"], unique=True)
    op.create_index("ix_annual_task_preset_form_preset", "annual_task_preset_form", ["preset_id"])


def downgrade() -> None:
    op.drop_index("ix_annual_task_preset_form_preset", table_name="annual_task_preset_form")
    op.drop_index("uq_annual_task_preset_form", table_name="annual_task_preset_form")
    op.drop_table("annual_task_preset_form")
    op.drop_index("ix_annual_task_preset_topic", table_name="annual_task_preset")
    op.drop_index("ix_annual_task_preset_owner", table_name="annual_task_preset")
    op.drop_table("annual_task_preset")
