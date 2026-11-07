"""instance.archive_id：手工通道「在线填表建档」——实例直接挂在档案下

Revision ID: 0027_instance_archive_link
Revises: 0026_academic_year_term_backfill
Create Date: 2026-10-02

需求（用户口径）：**手动上传不止能传文件，也能只填那 85 个表**。
手工档案没有任务项，原先 `archive_form_instance.task_item_id` NOT NULL，
导致「选表建档 → 填表 → 提交」这条链路走不通。

改动（对齐 docs/manual-form-archive.md §2.1）：
1. 新增 `archive_form_instance.archive_id` → `archive(id)`（可空，ON DELETE CASCADE）；
2. `task_item_id` 改**可空**（历史行不变，Postgres 里 NULL 不参与唯一冲突）；
3. CHECK `ck_form_instance_linked`：`task_item_id IS NOT NULL OR archive_id IS NOT NULL`
   —— 实例必须挂在任务项或档案之一；
4. 部分唯一索引 `uq_form_instance_archive (archive_id, form_id, seq) WHERE archive_id IS NOT NULL`
   —— 同一档案同表第几份唯一。原 `uq_form_instance` 保留不变。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027_instance_archive_link"
down_revision = "0026_academic_year_term_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_form_instance",
        sa.Column("archive_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_form_instance_archive",
        "archive_form_instance",
        "archive",
        ["archive_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column(
        "archive_form_instance",
        "task_item_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_form_instance_linked",
        "archive_form_instance",
        "task_item_id IS NOT NULL OR archive_id IS NOT NULL",
    )
    op.create_index(
        "uq_form_instance_archive",
        "archive_form_instance",
        ["archive_id", "form_id", "seq"],
        unique=True,
        postgresql_where=sa.text("archive_id IS NOT NULL"),
    )
    op.create_index(
        "ix_form_instance_archive",
        "archive_form_instance",
        ["archive_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_form_instance_archive", table_name="archive_form_instance")
    op.drop_index("uq_form_instance_archive", table_name="archive_form_instance")
    op.drop_constraint("ck_form_instance_linked", "archive_form_instance", type_="check")
    op.alter_column(
        "archive_form_instance",
        "task_item_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.drop_constraint("fk_form_instance_archive", "archive_form_instance", type_="foreignkey")
    op.drop_column("archive_form_instance", "archive_id")
