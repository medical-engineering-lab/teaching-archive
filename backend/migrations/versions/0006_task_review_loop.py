"""add task review loop

Revision ID: 0006_task_review
Revises: 0005_term_deadlines
Create Date: 2026-09-28

Phase 16.4 审核闭环（用户 2026-09-28 拍板口径）：

- 任务项状态扩展为 `pending/submitted/reviewing/rejected/completed/overdue/waived/cancelled`；
  **提交 ≠ 完成**，只有 `completed`（审核通过）计入完成率。
- 任务项新增 `reviewed_by` / `reviewed_at` / `reject_reason`（退回必填原因）。
  多次退回的历史动作由 `operation_log` 追踪，本版不建审核历史表。
- 任务汇总新增 `completed_count` / `reviewing_count` / `rejected_count` / `overdue_count`，
  与既有 `required_count` / `submitted_count` / `pending_count` 一起构成派生统计。

既有数据回填默认值（计数 0、审核字段 NULL），语义与升级前一致。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_task_review"
down_revision: str | None = "0005_term_deadlines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUS = "'pending','submitted','completed','overdue','waived','cancelled'"
_NEW_STATUS = (
    "'pending','submitted','reviewing','rejected','completed','overdue','waived','cancelled'"
)


def upgrade() -> None:
    # --- 任务项：审核字段 ---------------------------------------------------- #
    op.add_column("archive_annual_task_item", sa.Column("reviewed_by", sa.BigInteger(), nullable=True))
    op.add_column(
        "archive_annual_task_item",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("archive_annual_task_item", sa.Column("reject_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_task_item_reviewed_by",
        "archive_annual_task_item",
        "sys_user",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_task_item_reviewed_by", "archive_annual_task_item", ["reviewed_by", "reviewed_at"]
    )

    # --- 任务项：状态约束扩展 ------------------------------------------------ #
    op.drop_constraint("ck_task_item_status", "archive_annual_task_item", type_="check")
    op.create_check_constraint(
        "ck_task_item_status", "archive_annual_task_item", f"status IN ({_NEW_STATUS})"
    )

    # --- 任务汇总：审核相关计数 ---------------------------------------------- #
    for column in ("completed_count", "reviewing_count", "rejected_count", "overdue_count"):
        op.add_column(
            "archive_annual_task",
            sa.Column(column, sa.Integer(), nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    for column in ("overdue_count", "rejected_count", "reviewing_count", "completed_count"):
        op.drop_column("archive_annual_task", column)

    op.drop_constraint("ck_task_item_status", "archive_annual_task_item", type_="check")
    # 回退前把新状态归一到旧取值，避免 CHECK 校验失败
    op.execute(
        "UPDATE archive_annual_task_item SET status = 'submitted' "
        "WHERE status IN ('reviewing','rejected')"
    )
    op.create_check_constraint(
        "ck_task_item_status", "archive_annual_task_item", f"status IN ({_OLD_STATUS})"
    )

    op.drop_index("ix_task_item_reviewed_by", table_name="archive_annual_task_item")
    op.drop_constraint(
        "fk_task_item_reviewed_by", "archive_annual_task_item", type_="foreignkey"
    )
    op.drop_column("archive_annual_task_item", "reject_reason")
    op.drop_column("archive_annual_task_item", "reviewed_at")
    op.drop_column("archive_annual_task_item", "reviewed_by")
