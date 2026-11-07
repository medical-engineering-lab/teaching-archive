"""add task term and category form_frequency

Revision ID: 0004_term_frequency
Revises: 0003_task_org_level
Create Date: 2026-09-28

方案 C 完整版：把「填报周期」从栏目备注升级为可机读字段，并让任务按周期拆分学期。

- `archive_category.form_frequency`：annual / semester / on_change / first / na（默认 annual）。
- `archive_annual_task.term`：0=全学年（默认）、1=第一学期、2=第二学期。
- 任务幂等键升级为 `year + term + category_id + college_id + department_id`。

既有数据全部回填为默认值（annual / term=0），语义与升级前一致。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_term_frequency"
down_revision: str | None = "0003_task_org_level"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 栏目填报周期 ------------------------------------------------------- #
    op.add_column(
        "archive_category",
        sa.Column(
            "form_frequency",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'annual'"),
        ),
    )
    op.create_check_constraint(
        "ck_category_form_frequency",
        "archive_category",
        "form_frequency IN ('annual','semester','on_change','first','na')",
    )

    # --- 任务学期 ----------------------------------------------------------- #
    op.add_column(
        "archive_annual_task",
        sa.Column("term", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.create_check_constraint(
        "ck_task_term",
        "archive_annual_task",
        "term BETWEEN 0 AND 2",
    )

    # --- 幂等键升级：加入 term ---------------------------------------------- #
    op.drop_index("uq_task_scope", table_name="archive_annual_task")
    op.create_index(
        "uq_task_scope",
        "archive_annual_task",
        ["year", "term", "category_id", "college_id", "department_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_task_scope", table_name="archive_annual_task")
    op.create_index(
        "uq_task_scope",
        "archive_annual_task",
        ["year", "category_id", "college_id", "department_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_constraint("ck_task_term", "archive_annual_task", type_="check")
    op.drop_column("archive_annual_task", "term")
    op.drop_constraint("ck_category_form_frequency", "archive_category", type_="check")
    op.drop_column("archive_category", "form_frequency")
