"""Phase 22.6：表单附件表（archive_form_attachment）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_form_attachment"
down_revision = "0008_archive_forms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "archive_form_attachment",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "instance_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_form_instance.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("field_key", sa.String(length=50), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column(
            "uploaded_by",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_form_attachment_instance_field",
        "archive_form_attachment",
        ["instance_id", "field_key"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_form_attachment_instance_field", table_name="archive_form_attachment"
    )
    op.drop_table("archive_form_attachment")
    _ = postgresql
