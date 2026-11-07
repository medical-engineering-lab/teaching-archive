"""Phase 57：`task_batch.form_ids` —— 表格配置在项目上

Revision ID: 0042_project_form_ids
Revises: 0041_review_record_created_at
Create Date: 2026-10-05

## 需求

- 表格**配置给项目**（不是配置给每个人）：学院下发时选主题 + 表格，选完固定；
- 教研室在「项目配置」里只指定负责人 + 协作人，**不再选表**；
- 成员按项目固定的表各自填报。

## 改动

`task_batch` 新增 `form_ids JSONB NOT NULL DEFAULT '[]'`：学院下发时写入所选表格。
`configure_project` 读该列，为每个成员 × 每张项目表生成维护项。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0042_project_form_ids"
down_revision = "0041_review_record_created_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "task_batch",
        sa.Column(
            "form_ids",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("task_batch", "form_ids")
