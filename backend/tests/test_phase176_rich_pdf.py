"""Phase 176：富文本 → 归档 PDF，**不许印出源码**。

用户实测表 26 的 PDF 正文里直接出现了
`<h1 style="text-align:center">今天发展根本没有这种事，是吗</h1>` 这一整行标签。

根因不是「Markdown 解析器不认 HTML」—— `_add_markdown()` 早就认（白名单块级 / 内联都通）。
漏的是**占位符路径**：`_fill_placeholder_paragraph()` 的 `rich` 形参在函数体里
**一次都没被读**，富文本被当普通文本 `split("\\n")` 后逐行 `add_run` ——
标签于是变成正文的一部分。

本文件钉三件事：

1. `rich=True` 时块级渲染（标签消失、样式落在 DOCX 属性上）；
2. 占位符前后的固定文字（「记录人：」「等共＿人」）**照样保留且位置正确**；
3. `rich=False` 的历史纯文本行为**一字未变**。
"""

from __future__ import annotations

import io
import zipfile
from typing import Any

import pytest
from docx import Document

from app.services import form_pdf_service

# 用户截图里的真实内容：块级 `<h1 style>` + 块级 `<p style>` + 内联 `<span style>`
USER_HTML = (
    '<h1 style="text-align:center">今天发展根本没有这种事，是吗</h1>\n'
    '<p style="text-indent:24pt"><span style="font-size:22pt">很神奇……111111……</span></p>'
)

META = {"year_label": "2026-2027", "term_label": "全学年", "responsible": "张三"}


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _cell_with(placeholder: str) -> tuple[Any, Any]:
    """建一个「一格一段」的最小文档，返回 `(doc, cell)`。"""
    doc = Document()
    cell = doc.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = ""
    cell.paragraphs[0].add_run(placeholder)
    return doc, cell


def _fill(cell: Any, value: str, *, rich: bool) -> bool:
    paragraph = cell.paragraphs[0]
    return form_pdf_service._fill_placeholder_paragraph(  # noqa: SLF001 - 本阶段的 SUT
        paragraph, value, rich=rich
    )


def _document_xml(doc: Any) -> str:
    """按**真实出口**保存（走宋体归一），再解包读 `word/document.xml` 原文。"""
    payload = form_pdf_service._save_docx_with_simsun(doc)  # noqa: SLF001 - 唯一出口
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


# --------------------------------------------------------------------------- #
# P0：rich=True 不再印出源码
# --------------------------------------------------------------------------- #
def test_rich_placeholder_renders_blocks_instead_of_source() -> None:
    doc, cell = _cell_with("{{field:content}}")
    assert _fill(cell, USER_HTML, rich=True)
    xml = _document_xml(doc)

    # 1) 源码一个都不许出现（`w:p` 是 DOCX 自己的段落标签，`<p style` 不会误伤）
    assert "<h1" not in xml
    assert "<p style" not in xml
    assert "<span style" not in xml
    assert "{{field:" not in xml

    # 2) 文字还在
    assert "今天发展根本没有这种事，是吗" in xml
    assert "很神奇" in xml


def test_rich_placeholder_keeps_block_styles() -> None:
    doc, cell = _cell_with("{{field:content}}")
    _fill(cell, USER_HTML, rich=True)
    xml = _document_xml(doc)

    # `<h1 style="text-align:center">` → 居中 + 16pt（w:sz 是半磅值）
    assert 'w:jc w:val="center"' in xml
    assert 'w:sz w:val="32"' in xml
    # `<p style="text-indent:24pt">` → w:firstLine="480"（1pt = 20 twips）
    assert 'w:firstLine="480"' in xml
    # `<span style="font-size:22pt">` → 22pt
    assert 'w:sz w:val="44"' in xml


def test_rich_placeholder_is_still_simsun() -> None:
    """Phase 174 的字体兜底不能被新路径绕过（新块是新 `add_paragraph`）。"""
    doc, cell = _cell_with("{{field:content}}")
    _fill(cell, USER_HTML, rich=True)
    xml = _document_xml(doc)

    assert 'w:ascii="SimSun"' in xml
    assert 'w:eastAsia="宋体"' in xml


def test_rich_placeholder_keeps_prefix_before_body() -> None:
    """前缀（「记录人：」这类半句话）留在原段落，且**在正文之前**。"""
    doc, cell = _cell_with("记录人：{{field:recorder}}")
    _fill(cell, USER_HTML, rich=True)
    xml = _document_xml(doc)

    assert "记录人：" in xml
    assert xml.index("记录人：") < xml.index("今天发展根本没有这种事")


def test_rich_placeholder_keeps_suffix_after_body() -> None:
    """后缀接在**最后一个新块**的末尾（不另起一段，否则半句话被拆成两行）。"""
    doc, cell = _cell_with("{{field:content}}等共＿＿人")
    _fill(cell, USER_HTML, rich=True)
    xml = _document_xml(doc)

    assert "等共＿＿人" in xml
    assert xml.index("111111") < xml.index("等共＿＿人")
    # 末块是 `<p style>` 段落 → 后缀**并进那一段**，不新增段落
    assert len(cell.paragraphs) == 2


def test_rich_placeholder_without_prefix_drops_empty_paragraph() -> None:
    """无前缀时整段删除 —— 否则正文前多一个空行。"""
    doc, cell = _cell_with("{{field:content}}")
    _fill(cell, USER_HTML, rich=True)

    assert len(cell.paragraphs) == 2
    assert cell.paragraphs[0].text == "今天发展根本没有这种事，是吗"
    assert "很神奇" in cell.paragraphs[1].text


def test_rich_placeholder_accepts_plain_text_too() -> None:
    """富文本字段里用户只敲了一行字 —— 行为不变（一个段落）。"""
    doc, cell = _cell_with("{{field:content}}")
    _fill(cell, "1978 年建院。", rich=True)

    assert len(cell.paragraphs) == 1
    assert cell.paragraphs[0].text == "1978 年建院。"


# --------------------------------------------------------------------------- #
# 反向：rich=False 的历史行为必须一字未变
# --------------------------------------------------------------------------- #
def test_plain_placeholder_still_splits_lines_into_paragraphs() -> None:
    doc, cell = _cell_with("{{field:history}}")
    _fill(cell, "第一行\n第二行\n第三行", rich=False)

    assert [p.text for p in cell.paragraphs] == ["第一行", "第二行", "第三行"]


def test_plain_placeholder_keeps_prefix_and_suffix() -> None:
    doc, cell = _cell_with("记录人：{{field:recorder}}")
    _fill(cell, "李四", rich=False)

    assert cell.paragraphs[0].text == "记录人：李四"


# --------------------------------------------------------------------------- #
# 端到端：真实 v2 模板（表 26 的「记 录：」正文区）
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def source_docx():
    from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip("本机没有权威 85 表 docx（该文件不进 Git）")
    return DEFAULT_SOURCE_DOCX


def test_table26_renders_rich_content_without_source(source_docx) -> None:
    from scripts.build_form_template_v2 import build_template_v2_docx

    from tests.test_phase173_v2_template import _fill as _fill_v2

    payload = _fill_v2(
        "26",
        {
            "office": "药剂教研室",
            "host": "张三",
            "content": USER_HTML,
            "recorder": "李四",
            "record_date": "2026-09-15",
        },
        build_template_v2_docx(source_docx, "26"),
    )
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")

    assert "<h1" not in xml
    assert "<span style" not in xml
    assert "{{field:" not in xml
    # 固定行仍在原位（占位符替换没把格子结构冲掉）
    assert "记 录：" in xml
    assert "记录人：李四" in xml
    assert "记录日期：2026-09-15" in xml
    # 正文确实渲染成了块级（居中标题 + 22pt 正文）
    assert 'w:jc w:val="center"' in xml
    assert 'w:sz w:val="44"' in xml


def test_table1_keeps_record_footer_once(source_docx) -> None:
    """表 1 的 rich 字段走的是坐标路径（早已正确）—— 本次改动不能碰坏它。"""
    from scripts.build_form_template_v2 import build_template_v2_docx

    from tests.test_phase173_v2_template import _fill as _fill_v2

    payload = _fill_v2(
        "1",
        {"history": "<p>1978 年建院。</p>\n<p>1998 年增设药剂学专业。</p>"},
        build_template_v2_docx(source_docx, "1"),
    )
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")

    assert "<p style" not in xml
    assert "1978 年建院。" in xml
    assert "1998 年增设药剂学专业。" in xml
    assert xml.count("填表人：") == 1


# --------------------------------------------------------------------------- #
# 单元：块容器本身
# --------------------------------------------------------------------------- #
def test_block_sink_appends_strictly_after_anchor() -> None:
    doc, cell = _cell_with("锚点段落")
    anchor = cell.paragraphs[0]
    sink = form_pdf_service._BlockSinkAfter(cell, anchor)  # noqa: SLF001

    sink.add_paragraph("甲")
    sink.add_paragraph("乙")

    assert [p.text for p in cell.paragraphs] == ["锚点段落", "甲", "乙"]
    assert sink.inserted == 2


def test_block_sink_last_paragraph_is_none_after_table() -> None:
    doc, cell = _cell_with("锚点段落")
    sink = form_pdf_service._BlockSinkAfter(cell, cell.paragraphs[0])  # noqa: SLF001

    sink.add_table(rows=1, cols=1)

    assert sink.last_paragraph is None


def test_fill_returns_false_without_placeholder() -> None:
    doc, cell = _cell_with("没有占位符")
    assert _fill(cell, "正文", rich=True) is False
