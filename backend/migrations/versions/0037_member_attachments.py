"""Phase 47 项目档案「成员维度附件」

Revision ID: 0037_member_attachments
Revises: 0036_project_archive_mode
Create Date: 2026-10-04

需求（Phase 36 §3.5 / Phase 38-1【一】）：协作人只能上传/查看**自己的**附件，
负责人可查看**所有**协作人的附件。因此附件必须挂到 `archive_member` 而不是
档案版本（`archive_version` 是**整档一份**，天然满足不了"成员私有内容"）。

本迁移只新建一张表 `archive_member_attachment`：

- `archive_id` / `member_id`：归属（删档案/删成员级联删除附件行）；
- `file_id` → `archive_file`（物理文件仍在既有表里，`file_kind='original'`，不新增 kind）；
- `original_name` / `file_size` / `file_type` / `remark`：展示用；
- `uploaded_by` / `deleted_at` / `created_at` / `updated_at`：审计与软删。

不删旧表旧数据、不改 review_grant 机制。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0037_member_attachments"
down_revision = "0036_project_archive_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "archive_member_attachment",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "archive_id",
            sa.BigInteger(),
            sa.ForeignKey("archive.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_file.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_type", sa.String(length=20), nullable=False),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column(
            "uploaded_by",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("member_id", "file_id", name="uq_member_attachment"),
        sa.CheckConstraint(
            "file_type IN ('original','pdf','image_pdf')",
            name="ck_member_attachment_file_type",
        ),
    )
    op.create_index("ix_member_attachment_member", "archive_member_attachment", ["member_id"])
    op.create_index(
        "ix_member_attachment_archive", "archive_member_attachment", ["archive_id", "member_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_member_attachment_archive", table_name="archive_member_attachment")
    op.drop_index("ix_member_attachment_member", table_name="archive_member_attachment")
    op.drop_table("archive_member_attachment")
