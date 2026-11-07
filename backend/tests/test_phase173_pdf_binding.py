"""Phase 173：PDF 模板绑定与「禁止原模板 + 合成页」的回归。

只测**纯函数**（`build_form_docx_bytes` / `fill_template_by_bindings`），不碰数据库、
不启 LibreOffice —— 交付件是 DOCX 字节，用 python-docx 读回来断言即可。
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from docx import Document

from app.services import form_pdf_service
from app.services.form_field_layout import (
    MODE_APPEND,
    PDF_LABEL_HIDDEN,
    TEXT_BOX_BINDING,
    V2_FIELD_SETS,
    binding_error_of,
    pdf_binding_of,
    resolve_layout_options,
)


@dataclass
class _Field:
    key: str
    label: str
    field_type: str = "text"
    options: dict[str, Any] | None = None


@dataclass
class _Content:
    """`build_form_docx_bytes` 只调 `.get()`，给个够用的壳。"""

    data: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


META = {
    "year_label": "2026-2027",
    "term_label": "全学年",
    "college": "药学院",
    "department": "药剂教研室",
    "responsible": "张三",
}
MOMENT = datetime(2026, 10, 21, 10, 0, 0)


# --------------------------------------------------------------------------- #
# 造模板
# --------------------------------------------------------------------------- #
def _bytes_of(doc: Document) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def text_box_template() -> bytes:
    """1×1 书写框模板：框里就是原表的提示语（表 1/13/16/22… 都是这个形状）。"""
    doc = Document()
    doc.add_paragraph("表1　发展史")
    table = doc.add_table(rows=1, cols=1)
    table.style = "Table Grid"
    table.rows[0].cells[0].text = "创建、发展、主要大事迹"
    return _bytes_of(doc)


def trial_template() -> bytes:
    """表 23/24 的合并格骨架（5 行 × 9 列），坐标与源表一致。"""
    doc = Document()
    doc.add_paragraph("表23 新教师试讲记录")
    table = doc.add_table(rows=5, cols=9)
    table.style = "Table Grid"
    labels = {
        (0, 0): "姓  名",
        (0, 2): "职称",
        (0, 4): "学历",
        (0, 6): "毕业学校",
        (1, 0): "内  容",
        (1, 6): "毕业日期",
        (2, 0): "主持人",
        (2, 2): "时间",
        (2, 5): "地 点",
        (3, 0): "参加人员",
        (4, 0): "讲评：",
    }
    for (row, column), text_value in labels.items():
        table.cell(row, column).text = text_value
    table.cell(3, 1).merge(table.cell(3, 8)).text = "等共    人"
    table.cell(4, 0).merge(table.cell(4, 8))
    return _bytes_of(doc)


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


def _count(haystack: str, needle: str) -> int:
    return haystack.count(needle)


def _build(
    *,
    form_no: str,
    form_name: str,
    form_type: str,
    fields: list[Any],
    content: dict[str, Any],
    template_bytes: bytes | None,
    layout_options: dict[str, Any] | None = None,
) -> bytes:
    return form_pdf_service.build_form_docx_bytes(
        form_no=form_no,
        form_name=form_name,
        form_type=form_type,
        fields=fields,
        content=_Content(content),
        meta=META,
        generated_at=MOMENT,
        template_bytes=template_bytes,
        layout_options=layout_options,
    )


# --------------------------------------------------------------------------- #
# 表 1：一个标题、一份正文、提示语消失
# --------------------------------------------------------------------------- #
def test_table1_fill_replaces_hint_and_keeps_single_title() -> None:
    fields = [_Field("history", "发展史内容", "textarea", dict(V2_FIELD_SETS["1"][0]["options"]))]
    payload = _build(
        form_no="1",
        form_name="发展史",
        form_type="doc",
        fields=fields,
        content={"history": "1978 年建院，1998 年增设药剂学专业。"},
        template_bytes=text_box_template(),
    )
    text_value = _doc_text(payload)

    assert _count(text_value, "表1　发展史") == 1
    assert _count(text_value, "1978 年建院") == 1
    # 原表框内提示语被 replace_cell_content 清掉了
    assert "创建、发展、主要大事迹" not in text_value
    # 提示语只属于填写页
    assert "从创建、发展、主要大事迹等方面填写" not in text_value
    # 合成版的字段标题也不许出现（pdf_label_mode=hidden）
    assert "发展史内容" not in text_value


def test_table1_keeps_one_footer_only() -> None:
    fields = [_Field("history", "发展史内容", "textarea", dict(V2_FIELD_SETS["1"][0]["options"]))]
    payload = _build(
        form_no="1",
        form_name="发展史",
        form_type="doc",
        fields=fields,
        content={"history": "正文"},
        template_bytes=text_box_template(),
    )
    assert _count(_doc_text(payload), "填表人：") == 1


def test_table1_without_template_is_synthetic_only() -> None:
    fields = [_Field("history", "发展史内容", "textarea", dict(V2_FIELD_SETS["1"][0]["options"]))]
    payload = _build(
        form_no="1",
        form_name="发展史",
        form_type="doc",
        fields=fields,
        content={"history": "正文"},
        template_bytes=None,
    )
    text_value = _doc_text(payload)
    assert _count(text_value, "表1　发展史") == 1
    assert _count(text_value, "正文") == 1


# --------------------------------------------------------------------------- #
# 失败回退：绝不把合成内容追加到模板后面
# --------------------------------------------------------------------------- #
def test_failed_fill_discards_template_instead_of_appending() -> None:
    """模板里没有可绑定的表格 → 丢模板，整份重画（模板里的占位文字不许留在交付件里）。"""
    doc = Document()
    doc.add_paragraph("这是模板里的原表标题")
    template = _bytes_of(doc)
    fields = [_Field("history", "发展史内容", "textarea", dict(V2_FIELD_SETS["1"][0]["options"]))]

    payload = _build(
        form_no="1",
        form_name="发展史",
        form_type="doc",
        fields=fields,
        content={"history": "正文"},
        template_bytes=template,
    )
    text_value = _doc_text(payload)

    assert "这是模板里的原表标题" not in text_value  # 模板被丢弃，而不是被追加
    assert _count(text_value, "表1　发展史") == 1
    assert "正文" in text_value


def test_fill_returns_missing_keys_for_out_of_range_binding() -> None:
    doc = Document()
    doc.add_table(rows=1, cols=1)
    fields = [
        _Field(
            "c1",
            "制度",
            "textarea",
            {"pdf_binding": {"table_index": 3, "row": 0, "column": 0}},
        )
    ]
    result = form_pdf_service.fill_template_by_bindings(doc, fields=fields, content={})
    assert result.ok is False
    assert result.missing == ["c1"]


def test_fill_ok_requires_at_least_one_bound_field() -> None:
    doc = Document()
    fields = [_Field("c1", "制度", "textarea", None)]
    result = form_pdf_service.fill_template_by_bindings(doc, fields=fields, content={})
    assert result.ok is False
    assert result.applied == 0


def test_unbound_fields_do_not_block_template_fill() -> None:
    """没配 pdf_binding 的字段只是不出现在 PDF 里，不该让整张表退化成合成版。"""
    doc = Document()
    doc.add_table(rows=1, cols=1)
    fields = [
        _Field("c1", "制度", "textarea", {"pdf_binding": {**TEXT_BOX_BINDING}}),
        _Field("memo", "备注", "text", None),
    ]
    result = form_pdf_service.fill_template_by_bindings(doc, fields=fields, content={})
    assert result.ok is True
    assert result.missing == []


# --------------------------------------------------------------------------- #
# 表 23/24：固定信息进对应格，正文与讲评分区
# --------------------------------------------------------------------------- #
def test_table23_fields_land_in_expected_cells() -> None:
    fields = [_Field(spec["key"], spec["label"], spec["field_type"], dict(spec["options"])) for spec in V2_FIELD_SETS["23"]]
    content = {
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
        "record": "试讲第一段\n试讲第二段",
        "comments": "表达清晰",
    }
    payload = _build(
        form_no="23",
        form_name="新教师试讲记录",
        form_type="rich",
        fields=fields,
        content=content,
        template_bytes=trial_template(),
    )
    doc = Document(io.BytesIO(payload))
    table = doc.tables[0]

    assert table.cell(0, 1).text == "李四"
    assert table.cell(0, 3).text == "讲师"
    assert table.cell(0, 5).text == "硕士"
    assert table.cell(0, 8).text == "某医科大学"
    assert table.cell(1, 8).text == "2015-07"
    assert table.cell(2, 1).text == "王五"
    assert table.cell(2, 3).text == "2026-09-10"
    assert table.cell(2, 7).text == "A301"
    # 参加人员 + 人数拼在同一格（源表就是「＿＿等共＿＿人」一个长格）
    assert table.cell(3, 1).text == "赵六、钱七，共 2 人"
    # 正文进大内容区，讲评接在「讲评：」后面
    assert "试讲第一段" in table.cell(1, 1).text
    assert "试讲第二段" in table.cell(1, 1).text
    assert table.cell(4, 0).text.startswith("讲评：")
    assert "表达清晰" in table.cell(4, 0).text
    # 原来的「内  容」小标题还在，没被正文顶掉
    assert table.cell(1, 0).text == "内  容"


def test_table23_has_all_source_fields() -> None:
    keys = {spec["key"] for spec in V2_FIELD_SETS["23"]}
    assert keys == {
        "name",
        "title",
        "education",
        "graduate_school",
        "graduation_date",
        "host",
        "time",
        "place",
        "attendees",
        "attendee_count",
        "record",
        "comments",
    }
    assert V2_FIELD_SETS["24"] is V2_FIELD_SETS["23"]


# --------------------------------------------------------------------------- #
# 表 26/28：文末补记录人 / 记录日期
# --------------------------------------------------------------------------- #
def test_table26_footer_fields_are_written() -> None:
    doc = Document()
    doc.add_paragraph("表26 集体备课记录")
    table = doc.add_table(rows=2, cols=6)
    table.style = "Table Grid"
    table.rows[0].cells[0].text = "教研室"
    table.rows[0].cells[2].text = "主持人"
    table.rows[1].cells[0].merge(table.rows[1].cells[5]).text = "记 录："

    fields = [
        _Field(spec["key"], spec["label"], spec["field_type"], dict(spec["options"] or {}))
        for spec in V2_FIELD_SETS["26"]
    ]
    payload = _build(
        form_no="26",
        form_name="集体备课记录",
        form_type="rich",
        fields=fields,
        content={
            "office": "药剂教研室",
            "host": "张三",
            "content": "讨论了第三章的课时安排。",
            "recorder": "李四",
            "record_date": "2026-09-15",
        },
        template_bytes=_bytes_of(doc),
        layout_options={"footer": {"fields": ["recorder", "record_date"]}},
    )
    text_value = _doc_text(payload)
    assert "记录人：李四" in text_value
    assert "记录日期：2026-09-15" in text_value
    # 「记 录：」小标题保留
    assert "记 录：" in text_value


def test_layout_footer_is_opt_in() -> None:
    doc = Document()
    doc.add_table(rows=1, cols=2)
    fields = [_Field("recorder", "记录人", "text", None)]
    payload = _build(
        form_no="26",
        form_name="集体备课记录",
        form_type="rich",
        fields=fields,
        content={"recorder": "李四"},
        template_bytes=_bytes_of(doc),
        layout_options=None,
    )
    assert "记录人：李四" not in _doc_text(payload)


# --------------------------------------------------------------------------- #
# 配置解析
# --------------------------------------------------------------------------- #
def test_binding_error_reports_human_reason() -> None:
    assert binding_error_of(None) is None
    assert binding_error_of({"pdf_binding": {"table_index": -1, "row": 0, "column": 0}})
    assert binding_error_of({"pdf_binding": {"table_index": 0, "row": 0, "column": 0, "mode": "x"}})
    assert binding_error_of({"pdf_label_mode": "maybe"})


def test_pdf_binding_of_parses_prefix_and_mode() -> None:
    binding = pdf_binding_of(
        {"pdf_binding": {"table_index": 0, "row": 3, "column": 1, "mode": MODE_APPEND, "prefix": "，共 "}}
    )
    assert binding is not None
    assert binding.row == 3
    assert binding.is_append is True
    assert binding.prefix == "，共 "


def test_resolve_layout_options_defaults_when_null() -> None:
    layout = resolve_layout_options(None)
    assert layout.render_mode == "template_fill"
    assert layout.fallback == "synthetic_only"
    assert layout.meta == {}
    assert layout.footer == {}


def test_v2_hint_field_hides_pdf_label() -> None:
    options = V2_FIELD_SETS["1"][0]["options"]
    assert options["pdf_label_mode"] == PDF_LABEL_HIDDEN
    assert options["ui_hint"] == "从创建、发展、主要大事迹等方面填写"
