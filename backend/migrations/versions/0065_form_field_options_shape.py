"""Phase 208 补丁：把脏的非对象 `archive_form_field.options` 归一为空对象。

生产库发现表 21-2 的四个字段 options 是 JSON 数组 `[null, {}]`。模型与 API
约定 options 必须是对象；数组会让人 `.get()` 直接抛 AttributeError，导致填值
PDF / 字段配置读取 500。该迁移只做形状修复，不改变字段 label、业务内容或模板。

Revision ID: 0065_form_field_options
Revises: 0064_form_pdf_mapping
Create Date: 2026-10-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0065_form_field_options"
down_revision = "0064_form_pdf_mapping"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    result = conn.execute(
        sa.text(
            """
            UPDATE archive_form_field
            SET options = '{}'::jsonb
            WHERE options IS NOT NULL
              AND jsonb_typeof(options) <> 'object'
            """
        )
    )
    print(f"[0065] 非对象 options 归一 → {int(result.rowcount or 0)} 行")


def downgrade() -> None:
    """形状修复不可逆：原数组没有业务语义，恢复它只会再次制造 500。"""
