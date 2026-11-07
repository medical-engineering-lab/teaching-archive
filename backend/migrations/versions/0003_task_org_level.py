"""make annual task organization-level

Revision ID: 0003_task_org_level
Revises: 0002_must_change_password
Create Date: 2026-09-27

任务改为组织级汇总（学年 + 栏目 + 学院 + 教研室），不再保存负责人；
负责人只存在于任务项（archive_annual_task_item.responsible_user_id）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_task_org_level"
down_revision: str | None = "0002_must_change_password"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_task_responsible", table_name="archive_annual_task")
    op.drop_index("uq_task_scope", table_name="archive_annual_task")
    op.drop_column("archive_annual_task", "responsible_user_id")
    op.create_index(
        "uq_task_scope",
        "archive_annual_task",
        ["year", "category_id", "college_id", "department_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_task_year_status", "archive_annual_task", ["year", "status"])


def downgrade() -> None:
    op.drop_index("ix_task_year_status", table_name="archive_annual_task")
    op.drop_index("uq_task_scope", table_name="archive_annual_task")
    op.add_column(
        "archive_annual_task",
        sa.Column("responsible_user_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_task_responsible",
        "archive_annual_task",
        "sys_user",
        ["responsible_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_task_responsible",
        "archive_annual_task",
        ["responsible_user_id", "year", "status"],
    )
    op.create_index(
        "uq_task_scope",
        "archive_annual_task",
        ["year", "category_id", "college_id", "department_id", "responsible_user_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
