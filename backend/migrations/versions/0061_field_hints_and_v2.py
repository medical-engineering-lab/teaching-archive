"""Phase 173：提示语字段修正 + 五张样板表的 v2 字段集。

两部分
------
**A. 文档型表的「提示语当字段名」修正（15 张）**

表 13/16/22/25/27/29/30/31/33/36/38/44/46/51/77/84 的 `label` 原本就是源表框内的
提示语（「制度、措施」「规划、措施、效果」）。改成正式字段名，原提示语搬进
`options.ui_hint`，并打上 `pdf_label_mode=hidden` 与 `pdf_binding`（1×1 书写框）。
**只改文案与 options，不动 key / 字段类型 / 已填内容**，历史 PDF 不重生成。

**B. 表 1 / 23 / 24 / 26 / 28 建 v2 版本**

- v1 一个字节都不改（表 1 的历史 `label` 就留在 v1，那是当年归档件的真实标题）；
- v2 `version_no=2, status=1`：`form_service._active_version()` 取 status=1 里
  version_no 最大的，所以**新实例自动用 v2**，历史实例仍绑 v1；
- v2 `template_path` **复制 v1 的值** —— v1 对象一定存在，不会出现「v2 指向不存在的对象、
  一渲染就 500」；随后 `scripts/build_form_template_v2.py --write --register`
  再把 v2 换成带占位符的规范化模板（可选、幂等）；
- v2 字段与绑定来自 `app/services/form_field_layout.py`（与测试、审计脚本同真源）。

Revision ID: 0061_field_hints_and_v2
Revises: 0060_form_layout_options
Create Date: 2026-10-21
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.services.form_field_layout import (
    DOC_HINT_FIELDS,
    V2_FIELD_SETS,
    V2_FORM_NOS,
    V2_LAYOUT_OPTIONS,
    doc_hint_options,
)

revision = "0061_field_hints_and_v2"
down_revision = "0060_form_layout_options"
branch_labels = None
depends_on = None

# 表 1 的新文案由 v2 承载（v1 保留历史 label）—— 其余 16 张就地改
_INPLACE_FORMS = tuple(sorted(form_no for form_no in DOC_HINT_FIELDS if form_no not in V2_FORM_NOS))


def _form_version_id(conn: Any, form_no: str, version_no: int) -> tuple[int, int, str | None] | None:
    row = conn.execute(
        sa.text(
            """
            SELECT v.id, a.id, v.template_path
            FROM archive_form a
            JOIN archive_form_version v ON v.form_id = a.id
            WHERE a.form_no = :form_no AND v.version_no = :version_no
            """
        ),
        {"form_no": form_no, "version_no": version_no},
    ).first()
    if row is None:
        return None
    return int(row[0]), int(row[1]), row[2]


def _patch_hint_field(conn: Any, form_no: str) -> None:
    spec = DOC_HINT_FIELDS.get(form_no)
    options = doc_hint_options(form_no)
    if spec is None or options is None:
        return
    key, label, _hint = spec
    conn.execute(
        sa.text(
            """
            UPDATE archive_form_field f
            SET label = :label,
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


def _create_v2(conn: Any, form_no: str) -> None:
    found = _form_version_id(conn, form_no, 1)
    if found is None:
        return
    _v1_id, form_id, v1_template = found
    if _form_version_id(conn, form_no, 2) is not None:
        return

    layout = V2_LAYOUT_OPTIONS.get(form_no)
    version_id = conn.execute(
        sa.text(
            """
            INSERT INTO archive_form_version
                (form_id, version_no, template_path, status, remark, layout_options)
            VALUES
                (:form_id, 2, :template_path, 1, :remark, CAST(:layout AS jsonb))
            RETURNING id
            """
        ),
        {
            "form_id": form_id,
            "template_path": v1_template,
            "remark": "Phase 173 v2：字段结构对齐源表 / PDF 单元格绑定",
            "layout": json.dumps(layout, ensure_ascii=False) if layout else None,
        },
    ).scalar_one()

    for order, spec in enumerate(V2_FIELD_SETS.get(form_no, []), start=1):
        conn.execute(
            sa.text(
                """
                INSERT INTO archive_form_field
                    (version_id, key, label, field_type, required, options, sort_order)
                VALUES
                    (:version_id, :key, :label, :field_type, :required,
                     CAST(:options AS jsonb), :sort_order)
                ON CONFLICT DO NOTHING
                """
            ),
            {
                "version_id": int(version_id),
                "key": spec["key"],
                "label": spec["label"],
                "field_type": spec["field_type"],
                "required": bool(spec.get("required", False)),
                "options": json.dumps(spec.get("options") or {}, ensure_ascii=False),
                "sort_order": order,
            },
        )


def upgrade() -> None:
    conn = op.get_bind()
    for form_no in _INPLACE_FORMS:
        _patch_hint_field(conn, form_no)
    for form_no in V2_FORM_NOS:
        _create_v2(conn, form_no)


def downgrade() -> None:
    conn = op.get_bind()
    # 只删 v2（历史实例绑的是 v1，删 v2 不碰任何归档内容）
    conn.execute(
        sa.text(
            """
            DELETE FROM archive_form_version
            WHERE version_no = 2
              AND remark LIKE 'Phase 173 v2%'
            """
        )
    )
