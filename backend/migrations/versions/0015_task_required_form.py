"""Phase 23 阶段六 6.6：任务绑表与应提交清单（8.12）。

- archive_annual_task 加 bind_mode（NONE 不绑表 / SPECIFIED 绑表）、allow_extra（允许清单外加交）、
  requirement（任务要求，发布人填写）；
- 新表 task_required_form（绑表模式：一行一张表，copies 为同表份数）。
详见 docs/phase23-stage6-task-center.md 第 11 节。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_task_required_form"
down_revision = "0014_task_topic"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_annual_task",
        sa.Column(
            "bind_mode",
            sa.String(length=12),
            nullable=False,
            server_default="NONE",
        ),
    )
    op.add_column(
        "archive_annual_task",
        sa.Column("allow_extra", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column("archive_annual_task", sa.Column("requirement", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_task_bind_mode", "archive_annual_task", "bind_mode IN ('NONE','SPECIFIED')"
    )

    op.create_table(
        "task_required_form",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "task_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_annual_task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "form_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_form.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("copies", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        # TimestampMixin 的 updated_at（非空，onupdate 由 ORM 层维护）
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("task_id", "form_id", name="uq_task_required_form"),
    )
    op.create_index("ix_task_required_form_task", "task_required_form", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_task_required_form_task", table_name="task_required_form")
    op.drop_table("task_required_form")
    op.drop_constraint("ck_task_bind_mode", "archive_annual_task", type_="check")
    op.drop_column("archive_annual_task", "requirement")
    op.drop_column("archive_annual_task", "allow_extra")
    op.drop_column("archive_annual_task", "bind_mode")
