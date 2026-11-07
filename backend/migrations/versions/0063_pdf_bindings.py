"""Phase 188 第 5 批：给「有表格但没绑定」的表补 `pdf_binding`，让填值 PDF 回到原表。

问题
----
`fill_template_by_bindings` 的成功判据是 ``bound > 0 and not missing and applied > 0``。
一张 doc / matrix / composite 表**一个绑定都没配**时 ``bound`` 恒为 0 → 永远 ``ok=False``
→ `build_form_docx_bytes` 丢弃模板、重画合成版。于是同一次归档：
**空白预览是原表，填完值变成合成版**（标题字体、表格边框、表头全变）。

本迁移只改 `options`，不动 key / 类型 / 已填内容，历史 PDF 不重生成：

- **A. 表 40 / 78**：1×1 框里写着提示语（「制度、措施」「思路、目标、措施」），
  与 Phase 173 那批同病 —— 走 `DOC_HINT_FIELDS`：正式字段名 + `ui_hint` + 1×1 框绑定；
- **B. 表 42 / 43**：框本来就是空的，文案无需改，只补「写进 (0,0)」的绑定；
- **C. 表 11 / 19**：矩阵表补 `matrix_cell` 绑定（19 的两张表各一个字段）；
- **D. 表 79-1 / 79-2**：5 个扁平字段落到源表表体第一行的对应列。

坐标真源：`app/services/form_field_layout.py` 的 `FIELD_BINDINGS` /
`DOC_HINT_FIELDS`，本迁移不另抄一份坐标。

Revision ID: 0063_pdf_bindings
Revises: 0062_project_dispatch_notice
Create Date: 2026-10-22
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.services.form_field_layout import DOC_HINT_FIELDS, FIELD_BINDINGS, doc_hint_options

revision = "0063_pdf_bindings"
down_revision = "0062_project_dispatch_notice"
branch_labels = None
depends_on = None

#: 0061 已经处理过的提示语表；这里只补**新增**的两张（40 / 78 是 Phase 188 归属修正
#: 之后才独立成表的 —— 以前它们的物理表被并进了 38 / 77，根本没机会被发现）。
_NEW_HINT_FORMS = ("40", "78")
_BINDING_FORMS = tuple(sorted(FIELD_BINDINGS))


def _patch_options(conn: Any, form_no: str, key: str, options: dict[str, Any], label: str | None) -> None:
    """把 `options` 合并进该表**所有版本**的对应字段（历史实例绑的是 v1，也要能填）。"""
    conn.execute(
        sa.text(
            """
            UPDATE archive_form_field f
            SET label = COALESCE(:label, f.label),
                options = COALESCE(f.options, '{}'::jsonb) || CAST(:patch AS jsonb)
            FROM archive_form_version v, archive_form a
            WHERE f.version_id = v.id
              AND v.form_id = a.id
              AND a.form_no = :form_no
              AND f.key = :key
            """
        ),
        {
            "label": label,
            "patch": json.dumps(options, ensure_ascii=False),
            "form_no": form_no,
            "key": key,
        },
    )


def upgrade() -> None:
    conn = op.get_bind()
    for form_no in _NEW_HINT_FORMS:
        spec = DOC_HINT_FIELDS.get(form_no)
        options = doc_hint_options(form_no)
        if spec is None or options is None:
            continue
        _patch_options(conn, form_no, spec[0], options, spec[1])
    for form_no in _BINDING_FORMS:
        for key, binding in FIELD_BINDINGS[form_no].items():
            _patch_options(conn, form_no, key, {"pdf_binding": binding}, None)


def downgrade() -> None:
    conn = op.get_bind()
    # 只摘掉本次加上的 `pdf_binding`（其余 options 原样保留）：
    # 回退后这些表恢复「填值 PDF 走合成版」的旧行为，不影响任何已归档内容。
    keys = [spec[0] for spec in (DOC_HINT_FIELDS.get(f) for f in _NEW_HINT_FORMS) if spec]
    keys += [key for form_no in _BINDING_FORMS for key in FIELD_BINDINGS[form_no]]
    form_nos = list(_NEW_HINT_FORMS) + list(_BINDING_FORMS)
    conn.execute(
        sa.text(
            """
            UPDATE archive_form_field f
            SET options = COALESCE(f.options, '{}'::jsonb) - 'pdf_binding'
            FROM archive_form_version v, archive_form a
            WHERE f.version_id = v.id
              AND v.form_id = a.id
              AND a.form_no = ANY(:form_nos)
              AND f.key = ANY(:keys)
            """
        ),
        {"form_nos": form_nos, "keys": keys},
    )
