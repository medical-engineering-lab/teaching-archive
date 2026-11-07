"""Phase 130：材料记住"它是在哪一轮『归档后修改』里新增的"。

背景（DR-009）：归档档案上「+ 新增材料」此前**什么都不触发** —— 新建的材料
不属于任何一轮修改，于是「本轮新增可直接删」与「放弃修改不保留新增」都做不到。

改动：

1. `maintenance_item` 新增 `amend_round_id BIGINT NULL` —— 指向 `review_record.id`
   （本轮 `action='amend_draft'` 锚点），**刻意不带 FK**（与 `archive.prev_status`
   同款的「弱引用」惯例，避免锚点记录被清理时挡住材料行）。
2. **存量回填：全部 NULL** —— 老材料行为完全不变（NULL 一律走既有矩阵）。

语义与不变式见 `docs/decisions/DR-009-amend-new-material.md`：
`amend_round_id` 的写入入口**唯一** —— `archive_entry_service._mark_new_material_amend_round`。

Revision ID: 0058_material_amend_round
Revises: 0057_review_amend_discard
Create Date: 2026-10-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0058_material_amend_round"
down_revision = "0057_review_amend_discard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "maintenance_item",
        sa.Column("amend_round_id", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("maintenance_item", "amend_round_id")
