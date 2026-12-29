"""Phase 252：复合表单的「佐证内容」（`field_type='attachment'`）要进归档 PDF。

背景（2026-12-02 用户截图，表 79-2 教学改革成果）：
> 编辑形式和教学论文保持一致，提供上传的pdf佐证材料

- 前端：`flatFields` 曾把 attachment 字段一刀切过滤掉，composite 表连上传入口都没有；
- 后端：`_add_flat_fields` 也曾 `continue` 跳过 attachment（Phase 154「附件退役」的遗留，
  Phase 241 又把佐证列加回来了）。

本文件只钉后端那一半：**复合表单的佐证字段要印「label + 文件名」**，且脏数据不能把
`str(dict)` 打进 PDF（与重复表 `_plain` 同口径）。
"""

from __future__ import annotations

from docx import Document

from app.services.form_pdf_service import _add_flat_fields


class _Field:
    """字段替身（只带渲染需要的属性），与 `test_phase114c_paragraph_layout.py` 同形。"""

    def __init__(self, key: str, label: str, field_type: str, options: dict | None = None) -> None:
        self.key = key
        self.label = label
        self.field_type = field_type
        self.options = options


def _texts(doc: Document) -> list[str]:
    return [p.text for p in doc.paragraphs]


def test_flat_attachment_field_prints_label_and_file_name() -> None:
    """复合表单的佐证：标题 + 文件名（不是「见附件清单」，也不是 Python 字面量）。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [
            _Field("col2", "成果名称", "text"),
            _Field("col7", "佐证内容", "attachment", {"accept": "application/pdf"}),
        ],
        {
            "col2": "教改成果一",
            "col7": {"attachment_id": 91, "file_name": "教改佐证.pdf", "file_size": 2048},
        },
    )
    texts = _texts(doc)
    assert "佐证内容" in texts
    assert "教改佐证.pdf" in texts
    # 不许把 dict 打出来
    assert not any("attachment_id" in t for t in texts)


def test_flat_attachment_with_dirty_value_prints_dash() -> None:
    """半成品/脏数据（dict 里没有 file_name）→ 出「—」，绝不 `str(dict)`。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("col7", "佐证内容", "attachment")],
        {"col7": {"attachment_id": 9}},
    )
    texts = _texts(doc)
    assert texts == ["佐证内容", "—"]
