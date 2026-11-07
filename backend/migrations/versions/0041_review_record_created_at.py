"""Phase 55：补 `review_record.created_at` 缺失的库级默认值

Revision ID: 0041_review_record_created_at
Revises: 0040_identity_fix
Create Date: 2026-10-05

## 问题

模型 `ReviewRecord.created_at` 声明了 `server_default=text("now()")`，但迁移
`0032_archive_system_rework` 建表时只写了 `sa.DateTime(timezone=True), nullable=False`，
**没有落到库里**。ORM 因为模型只给了 server_default（无 python 端 default）而不会带值，
于是插入报 `NotNullViolationError: null value in column "created_at"` —— 审核通过 /
退回 / 修改申请等任何写 `review_record` 的接口都 500。

真库复现：`POST /archives/{id}/review`（approve）→ 500 IntegrityError。

## 修法

给该列补库级默认 `now()`，与模型声明一致；所有新插入自动带时间戳。
"""

from __future__ import annotations

from alembic import op

revision = "0041_review_record_created_at"
down_revision = "0040_identity_fix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE review_record ALTER COLUMN created_at SET DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE review_record ALTER COLUMN created_at DROP DEFAULT")
