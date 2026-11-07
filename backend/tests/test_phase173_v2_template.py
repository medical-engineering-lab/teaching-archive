"""Phase 173：v2 模板生成与「真实源表」端到端填充。

依赖本机权威 `教学档案纵表格式(85).docx`（只读）；没有就整体跳过 —— 该文件不进 Git，
CI 上自然不会跑这组，但本机开发/验收必须跑过。
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest
from docx import Document

from app.services import form_pdf_service
from app.services.form_field_layout import V2_FIELD_SETS, V2_FORM_NOS
from scripts.source_template_styles_generated import SOURCE_STYLES

SOURCE_FORMS = {
    "1": ("发展史", "doc"),
    "23": ("新教师试讲记录", "rich"),
    "24": ("新内容试讲记录", "rich"),
    "26": ("集体备课记录", "rich"),
    "28": ("教学法活动记录", "rich"),
}

META = {
    "year_label": "2026-2027",
    "term_label": "全学年",
    "college": "药学院",
    "department": "药剂教研室",
    "responsible": "张三",
}


@dataclass
class _Field:
    key: str
    label: str
    field_type: str = "text"
    options: dict[str, Any] | None = None


class _Content:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


@pytest.fixture(scope="module")
def source_docx():
    from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip("本机没有权威 85 表 docx（该文件不进 Git）")
    return DEFAULT_SOURCE_DOCX


def _v2_template(source, form_no: str) -> bytes:
    from scripts.build_form_template_v2 import build_template_v2_docx

    return build_template_v2_docx(source, form_no)


def _fields_of(form_no: str) -> list[_Field]:
    return [
        _Field(spec["key"], spec["label"], spec["field_type"], dict(spec.get("options") or {}))
        for spec in V2_FIELD_SETS[form_no]
    ]


def _doc_text(payload: bytes) -> str:
    doc = Document(io.BytesIO(payload))
    parts = [paragraph.text for paragraph in doc.paragraphs]
    kept: list[Any] = []
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                # 合并格在 row.cells 里会重复出现；保持 tc 代理存活后按 `is` 去重才可靠
                tc = cell._tc  # noqa: SLF001
                if any(tc is item for item in kept):
                    continue
                kept.append(tc)
                parts.append(cell.text)
    return "\n".join(parts)


def _fill(form_no: str, content: dict[str, Any], template: bytes | None) -> bytes:
    form_name, form_type = SOURCE_FORMS[form_no]
    return form_pdf_service.build_form_docx_bytes(
        form_no=form_no,
        form_name=form_name,
        form_type=form_type,
        fields=_fields_of(form_no),
        content=_Content(content),
        meta=META,
        generated_at=datetime(2026, 10, 21, 10, 0, 0),
        template_bytes=template,
        layout_options={"footer": {"fields": ["recorder", "record_date"]}},
    )


# --------------------------------------------------------------------------- #
# 模板生成
# --------------------------------------------------------------------------- #
def test_v2_template_1_clears_hint_and_inserts_placeholder(source_docx) -> None:
    doc = Document(io.BytesIO(_v2_template(source_docx, "1")))
    cell_text = doc.tables[0].cell(0, 0).text
    assert "创建、发展、主要大事迹" not in cell_text
    assert "{{field:history}}" in cell_text


def test_v2_template_26_pins_record_lines_in_place(source_docx) -> None:
    doc = Document(io.BytesIO(_v2_template(source_docx, "26")))
    texts = [paragraph.text for paragraph in doc.tables[0].cell(1, 0).paragraphs]
    assert "记 录：" in texts
    assert "{{field:content}}" in texts
    assert "记录人：{{field:recorder}}" in texts
    assert "记录日期：{{field:record_date}}" in texts


def test_v2_template_23_marks_fixed_info_cells(source_docx) -> None:
    doc = Document(io.BytesIO(_v2_template(source_docx, "23")))
    table = doc.tables[0]
    assert table.cell(0, 1).text == "{{field:name}}"
    assert table.cell(1, 8).text == "{{field:graduation_date}}"
    assert table.cell(3, 1).text == "{{field:attendees}}"


def test_v2_plan_covers_sample_tables(source_docx) -> None:
    from scripts.build_form_template_v2 import plan_v2

    rows = {row["form_no"]: row for row in plan_v2(source_docx)}
    assert set(rows) == set(V2_FORM_NOS)
    for form_no, row in rows.items():
        assert row["positions"], form_no
        assert row["bound"] > 0, form_no


# --------------------------------------------------------------------------- #
# 端到端：真实模板 + 真实字段集
# --------------------------------------------------------------------------- #
def test_table1_renders_one_title_one_body_no_hint(source_docx) -> None:
    payload = _fill(
        "1",
        {"history": "1978 年建院。\n1998 年增设药剂学专业。"},
        _v2_template(source_docx, "1"),
    )
    text_value = _doc_text(payload)
    # Phase 185：标题不再是合成的 `表1　发展史`，而是「表号段 + 标题段」两段，
    # 文本与字号都按源表（`发 展 史` 里的空格是版式，不能归一）
    style = SOURCE_STYLES["1"]
    assert text_value.startswith(f"{style['label_text']}\n{style['title_text'].strip()}")
    assert text_value.count(style["title_text"].strip()) == 1
    assert "创建、发展、主要大事迹" not in text_value
    assert "从创建、发展、主要大事迹等方面填写" not in text_value
    assert text_value.count("1978 年建院") == 1
    assert text_value.count("填表人：") == 1


def test_table23_renders_fixed_info_and_record_areas(source_docx) -> None:
    payload = _fill(
        "23",
        {
            "name": "李四",
            "title": "讲师",
            "education": "硕士",
            "graduate_school": "某医科大学",
            "graduation_date": "2015-07",
            "host": "王五",
            "time": "2026-09-10",
            "place": "A301",
            "attendees": "赵六、钱七",
            "attendee_count": 2,
            "record": "试讲第一段",
            "comments": "表达清晰",
        },
        _v2_template(source_docx, "23"),
    )
    table = Document(io.BytesIO(payload)).tables[0]
    assert table.cell(0, 1).text == "李四"
    assert table.cell(1, 8).text == "2015-07"
    assert table.cell(2, 7).text == "A301"
    assert table.cell(3, 1).text == "赵六、钱七，共 2 人"
    assert "试讲第一段" in table.cell(1, 1).text
    assert "表达清晰" in table.cell(4, 0).text


def test_table26_record_lines_are_filled_in_the_grid(source_docx) -> None:
    payload = _fill(
        "26",
        {
            "office": "药剂教研室",
            "host": "张三",
            "content": "讨论了第三章的课时安排。",
            "recorder": "李四",
            "record_date": "2026-09-15",
        },
        _v2_template(source_docx, "26"),
    )
    text_value = _doc_text(payload)
    assert "记 录：" in text_value
    assert "讨论了第三章的课时安排。" in text_value
    assert "记录人：李四" in text_value
    assert "记录日期：2026-09-15" in text_value
    # 占位符已填 → 文末不再重复一行记录人
    assert text_value.count("记录人：") == 1


def test_table28_footer_carries_record_fields(source_docx) -> None:
    payload = _fill(
        "28",
        {
            "office": "药剂教研室",
            "host": "张三",
            "lecturer": "王五",
            "place": "A301",
            "attendees": 8,
            "content": "示范课与研讨。",
            "recorder": "李四",
            "record_date": "2026-09-15",
        },
        _v2_template(source_docx, "28"),
    )
    text_value = _doc_text(payload)
    assert "示范课与研讨。" in text_value
    assert "记录人：李四" in text_value
    assert "记录日期：2026-09-15" in text_value


def test_all_sample_tables_have_single_title_and_no_placeholders(source_docx) -> None:
        content = {"content": "正文", "record": "正文", "history": "正文", "recorder": "李四"}
        for form_no, (form_name, _form_type) in SOURCE_FORMS.items():
            payload = _fill(form_no, content, _v2_template(source_docx, form_no))
            text_value = _doc_text(payload)
            # Phase 185：表号与标题是**两段**（源表结构），标题按源表文本（含排版空格）
            style = SOURCE_STYLES[form_no]
            assert text_value.count(style["label_text"]) >= 1, form_no
            assert text_value.count(style["title_text"].strip()) == 1, form_no
        assert "{{field:" not in text_value, form_no
        assert text_value.count("填表人：") == 1, form_no


def test_failed_template_falls_back_to_synthetic(source_docx) -> None:
    """模板里没有该表的表格（模拟 v1 模板缺失绑定）→ 整份重画，不拼页。"""
    doc = Document()
    doc.add_paragraph("原模板占位")
    payload = _fill("1", {"history": "正文"}, doc_text_bytes(doc))
    text_value = _doc_text(payload)
    assert "原模板占位" not in text_value
    assert text_value.count("表1\u3000发展史") == 1
    assert "正文" in text_value


def doc_text_bytes(doc: Document) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
