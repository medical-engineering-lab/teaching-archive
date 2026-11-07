"""Phase 125 · Step A2：**块级 heading** —— 标题也能带段落格式。

## 为什么单开一个文件

Phase 114-C 的块级白名单只认 `<p style="…">`（`test_phase114c_paragraph_layout.py`）。
本步把**同构**能力扩到标题：`<h1>`–`<h6 style="…">`。

**技术前提**（写进 `form_pdf_service` 的注释）：Markdown 标题语法 `## 标题` **没有属性位** ⇒
带段落属性的标题**只能存 HTML 块级形态**：

| 形态 | 何时产出 |
|---|---|
| `## 标题` | 三维全零（无属性）—— **保持现状、逐字不变** |
| `<h2 style="text-align:center">标题</h2>` | 有属性 —— **新增形态** |

这套逻辑与 `<p style="…">` **完全同构**，实现照它抄（`_consume_block_heading`
逐行照抄 `_consume_block_paragraph`）。

## 先红后绿（Step A 的教训，照做）

本文件第一条 `test_block_scan_handles_heading_spanning_lines` 是**岔路口**：
它**先红**，实现才动手。跨行块扫描没做对，后面所有标题排版都是假绿。

## 已知边界（本步**不做**，只登记）

前端 6 档（`h1`–`h6`）/ 后端塌成 **3 档**（16 / 14 / 12 pt）—— `h4`–`h6` 与 `h3` **同渲染**。
这是**已知静默退化**，2026-10-16 按用户决定**保留**（`test_heading_levels_collapse_to_three_sizes`
把它钉成**显式契约**，免得后人以为是漏实现）。

## 两种读法（沿用 114-C）

每个单位用例**同时**用 ① 产物 zip 里 `word/document.xml` 的**真字节**、
② `python-docx` 的**对象模型**各断一次。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from app.services.form_pdf_service import _add_flat_fields, render_docx_bytes

NOW = datetime(2026, 10, 16, 20, 0, 0)


class _Field:
    """字段替身（只带渲染需要的属性），与 `test_phase114c_paragraph_layout.py` 同形。"""

    def __init__(self, key: str, label: str, field_type: str, options: dict | None = None) -> None:
        self.key = key
        self.label = label
        self.field_type = field_type
        self.options = options


# --------------------------------------------------------------------------- #
# harness（与 114-C 同口径：验**产物字节**，不验内存对象）
# --------------------------------------------------------------------------- #
def _flat_bytes(markdown: str) -> bytes:
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("history", "发展史", "textarea", {"editor": "markdown"})],
        {"history": markdown},
    )
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _read(data: bytes) -> Document:
    """**回读产物字节**（不是复用内存对象）。"""
    return Document(io.BytesIO(data))


def _document_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


def _paragraphs(data: bytes) -> list[str]:
    return [paragraph.text for paragraph in _read(data).paragraphs]


def _paragraph(data: bytes, text: str):
    for paragraph in _read(data).paragraphs:
        if paragraph.text == text:
            return paragraph
    raise AssertionError(f"产物里找不到文本 {text!r} 的段落：{_paragraphs(data)}")


def _paragraph_xml(data: bytes, text: str) -> str:
    """取文本为 `text` 的那个 `<w:p>` 片段（`w:pPr` 就在片段里）。

    ⚠️ 判据是「拼接片段内**所有** `<w:t>`」，**不是** `<w:t>{text}</w:t>` 单针 ——
    python-docx 会把 run 文本里的 `\\n` 落成 `<w:br/>`，跨行内容用单针**恒查不到**
    （本文件 `test_cross_line_heading_joins_inner_lines_without_swallowing_content` 就踩过）。
    """
    for fragment in re.findall(r"<w:p>.*?</w:p>", _document_xml(data), re.S):
        # 按 `<w:t>` / `<w:br/>` 的**出现顺序**拼回文本：`<w:br/>` 就是 run 文本里的 `\n`
        # （python-docx 把 `\n` 落成 br）—— 只 join `<w:t>` 会丢掉换行本身的位置。
        pieces = [
            "\n" if token.group(1) is None else token.group(1)
            for token in re.finditer(r"<w:t[^>]*>(.*?)</w:t>|<w:br\s*/>", fragment, re.S)
        ]
        if "".join(pieces) == text:
            return fragment
    raise AssertionError(f"产物 XML 里找不到文本为 {text!r} 的段落")


def _h(level: int, style: str | None, text: str = "标题") -> str:
    attrs = f' style="{style}"' if style is not None else ""
    return f"<h{level}{attrs}>{text}</h{level}>"


# --------------------------------------------------------------------------- #
# 岔路口：跨行块扫描（**先红**）
# --------------------------------------------------------------------------- #
CROSS_LINE = '<h2 style="text-align:center">\n标题\n</h2>'


def test_block_scan_handles_heading_spanning_lines() -> None:
    """`<h2 style="…">` 与 `</h2>` **不在同一行** —— 逐行扫描吃不下它。

    这条不过，就说明标题的块扫描还没做对：逐行的 `_add_markdown` 会把
    第一行 `&lt;h2 style=…&gt;` 当**纯文本**印出来，把内容当普通段落、`</h2>` 再印一遍。
    """
    data = _flat_bytes(CROSS_LINE)
    xml = _document_xml(data)
    # ① 块级属性必须落到段落上
    assert '<w:jc w:val="center"/>' in _paragraph_xml(data, "标题")
    # ② 文字必须保留、且**不留标签字面**
    assert "标题" in _paragraphs(data)
    assert "&lt;h2" not in xml
    assert "&lt;/h2" not in xml
    # ③ 不该被拆成多个段落（开口行 / 内容行 / 收尾行）
    assert _paragraphs(data) == ["发展史", "标题"]
    # ④ 标题自身的样式（bold + 14pt）仍在
    assert "<w:b/>" in _paragraph_xml(data, "标题")
    assert '<w:sz w:val="28"/>' in _paragraph_xml(data, "标题")


def test_cross_line_heading_joins_inner_lines_without_swallowing_content() -> None:
    """跨行写法里的**多行内容**不许丢 —— 但外层缩进与收尾换行不是内容（掐掉）。"""
    markdown = '<h3 style="line-height:1.5">\n第一行\n第二行\n</h3>'
    data = _flat_bytes(markdown)
    assert _paragraphs(data) == ["发展史", "第一行\n第二行"]
    assert '<w:spacing w:line="360" w:lineRule="auto"/>' in _paragraph_xml(data, "第一行\n第二行")


# --------------------------------------------------------------------------- #
# 标题档位 → 三档字号（**已知塌陷**，钉成显式契约）
# --------------------------------------------------------------------------- #
def test_heading_levels_collapse_to_three_sizes() -> None:
    """`h1`→16pt(`w:sz=32`) / `h2`→14pt(`w:sz=28`) / `h3`–`h6`→12pt(`w:sz=24`)。

    ⚠️ **这是登记项，不是能力**：前端 6 档 / 后端塌成 3 档，`h4`–`h6` 与 `h3` 同渲染。
    2026-10-16 按用户决定**保留**（改后端档位会动归档件版式）—— 本用例把它**显式钉住**，
    免得后人把「h5 变 12pt」当 bug 顺手改掉（那会让存量归档 PDF 版式漂移）。
    """
    expected = {1: 32, 2: 28, 3: 24, 4: 24, 5: 24, 6: 24}
    for level, size in expected.items():
        # ⚠️ 无属性的标题**存量形态是 Markdown**（`## 标题`），不是 `<h1>` 裸标签 ——
        # 「带属性才走 HTML 块级形态」正是本步的技术前提。
        data = _flat_bytes(f"{'#' * level} 第{level}级")
        assert f'<w:sz w:val="{size}"/>' in _paragraph_xml(data, f"第{level}级"), level
        assert "<w:b/>" in _paragraph_xml(data, f"第{level}级"), level


def test_heading_bold_and_size_survive_when_style_present() -> None:
    """**先套标题样式、再套块级属性** —— 两者同在，字号/加粗不被块级属性顶掉。"""
    data = _flat_bytes(_h(2, "text-align:right", "带样式"))
    paragraph_xml = _paragraph_xml(data, "带样式")
    assert '<w:jc w:val="right"/>' in paragraph_xml
    assert "<w:b/>" in paragraph_xml
    assert '<w:sz w:val="28"/>' in paragraph_xml
    assert paragraph_xml.count("<w:pPr>") == 1
    paragraph = _paragraph(data, "带样式")
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.RIGHT


# --------------------------------------------------------------------------- #
# 能力矩阵：三维逐项（复用 114-C 的换算口径）
# --------------------------------------------------------------------------- #
def test_heading_unit_text_align_is_jc_val() -> None:
    """`text-align` → `<w:jc w:val="…"/>`；三档各自可辨（不是「有 jc 就算过」）。"""
    for token in ("left", "center", "right"):
        data = _flat_bytes(_h(2, f"text-align:{token}", token))
        assert f'<w:jc w:val="{token}"/>' in _paragraph_xml(data, token), token
        assert _paragraph(data, token).alignment == {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
        }[token]


def test_heading_unit_indent_is_twips() -> None:
    """`margin-left:36pt` → `w:ind w:left="720"`（twips）—— 与 `<p style>` 同一换算。"""
    expected = {"36pt": 720, "72pt": 1440, "108pt": 2160}
    for token, twips in expected.items():
        data = _flat_bytes(_h(2, f"margin-left:{token}", token))
        assert f'<w:ind w:left="{twips}"/>' in _paragraph_xml(data, token), token
        assert _paragraph(data, token).paragraph_format.left_indent == Pt(
            float(token.removesuffix("pt"))
        )


def test_heading_unit_line_spacing_uses_240_base() -> None:
    """`line-height:1.5` → `w:line="360"`（**240 × 倍数**，`lineRule="auto"`）。"""
    expected = {"1": 240, "1.5": 360, "2": 480}
    for token, line in expected.items():
        data = _flat_bytes(_h(2, f"line-height:{token}", token))
        assert (
            f'<w:spacing w:line="{line}" w:lineRule="auto"/>' in _paragraph_xml(data, token)
        ), token
        assert _paragraph(data, token).paragraph_format.line_spacing == float(token)


def test_heading_combination_applies_all_three_on_one_paragraph() -> None:
    """三个属性同时在 → **同一个 `<w:pPr>`**（不是三层嵌套、也不是只保住一层）。"""
    style = "text-align:center;margin-left:36pt;line-height:1.5"
    data = _flat_bytes(_h(2, style, "三个都要"))
    paragraph_xml = _paragraph_xml(data, "三个都要")
    assert '<w:jc w:val="center"/>' in paragraph_xml
    assert '<w:ind w:left="720"/>' in paragraph_xml
    assert '<w:spacing w:line="360" w:lineRule="auto"/>' in paragraph_xml
    assert paragraph_xml.count("<w:pPr>") == 1
    paragraph = _paragraph(data, "三个都要")
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert paragraph.paragraph_format.left_indent == Pt(36)
    assert paragraph.paragraph_format.line_spacing == 1.5


# --------------------------------------------------------------------------- #
# 与既有形态共存 / 边界
# --------------------------------------------------------------------------- #
def test_plain_markdown_heading_is_unchanged() -> None:
    """**零属性形态逐字不变**：`## 标题` 仍走既有 `_MD_HEADING` 分支（不产 `w:jc` 等）。"""
    data = _flat_bytes("## 纯语法标题")
    paragraph_xml = _paragraph_xml(data, "纯语法标题")
    assert "<w:b/>" in paragraph_xml
    assert '<w:sz w:val="28"/>' in paragraph_xml
    assert "<w:jc" not in paragraph_xml
    assert "<w:ind" not in paragraph_xml
    assert "<w:spacing" not in paragraph_xml
    assert _paragraphs(data) == ["发展史", "纯语法标题"]


def test_heading_inline_styles_still_work_inside_block() -> None:
    """标题内**照常**走行内解析：`<h2 style="text-align:center">**粗**<u>下</u></h2>`。"""
    data = _flat_bytes('<h2 style="text-align:center">**粗**<u>下</u></h2>')
    xml = _document_xml(data)
    assert '<w:jc w:val="center"/>' in xml
    assert "粗下" in _paragraphs(data)
    assert "<w:b/>" in xml
    assert '<w:u w:val="single"/>' in xml
    assert "&lt;u&gt;" not in xml


def test_heading_out_of_domain_values_are_ignored_without_literal_leak() -> None:
    """值域**定死**：`justify` / `40pt` / `3` 都不认 —— 标题文字照常保留、标签照去。"""
    cases: list[tuple[str, str, str, str]] = [
        ("text-align:justify", "justify", "<w:jc", "甲"),
        ("margin-left:40pt", "40pt", "<w:ind", "乙"),
        ("line-height:3", "line-height:3", "<w:spacing", "丙"),
        ("position:absolute", "position", "position", "丁"),
    ]
    bad: list[str] = []
    for style, keyword, forbidden, text in cases:
        data = _flat_bytes(_h(2, style, text))
        xml = _document_xml(data)
        if forbidden in xml:
            bad.append(f"[{style}] 产物里出现了 {forbidden}")
        if text not in _paragraphs(data):
            bad.append(f"[{style}] 标题文字丢了：{_paragraphs(data)}")
        if "&lt;h2" in xml:
            bad.append(f"[{style}] 留了标签字面（应被吃掉、只丢属性）")
        if "style=" in xml:
            bad.append(f"[{style}] style 属性泄漏进产物")
        if keyword in "".join(_paragraphs(data)).replace(text, ""):
            bad.append(f"[{style}] 关键词 {keyword} 落成了正文")
    assert bad == [], "\n".join(bad)


def test_empty_heading_style_becomes_a_plain_heading() -> None:
    """`<h2 style="">` → 普通标题（标签被吃掉，不产块级属性、不留字面）。"""
    data = _flat_bytes('<h2 style="">空</h2>')
    paragraph_xml = _paragraph_xml(data, "空")
    assert "空" in _paragraphs(data)
    assert "&lt;h2" not in _document_xml(data)
    assert "<w:jc" not in paragraph_xml
    assert "<w:ind" not in paragraph_xml
    assert "<w:spacing" not in paragraph_xml
    # 标题样式仍在（不是退化成普通段落）
    assert "<w:b/>" in paragraph_xml
    assert '<w:sz w:val="28"/>' in paragraph_xml


def test_text_after_closing_heading_tag_is_not_lost() -> None:
    """`</h2>` 之后同一行的残余文本必须**塞回行流**继续解析 —— 不许静默吞掉。"""
    data = _flat_bytes('<h2 style="text-align:center">居中</h2>尾巴')
    assert _paragraphs(data) == ["发展史", "居中", "尾巴"]
    assert '<w:jc w:val="center"/>' in _paragraph_xml(data, "居中")


def test_unclosed_heading_tag_degrades_to_literal_text() -> None:
    """未闭合 `<h2 style>` → 整体按**纯文本**（与「未闭合 `<p style>`」同口径）。"""
    data = _flat_bytes('<h2 style="text-align:center">没关')
    xml = _document_xml(data)
    assert "&lt;h2" in xml
    assert "<w:jc" not in xml
    assert '<h2 style="text-align:center">没关' in _paragraphs(data)


def test_heading_coexists_with_paragraph_block() -> None:
    """两种块级形态（`<p style>` / `<h2 style>`）在**同一个块扫描里**各归各位，互不覆盖。"""
    markdown = "\n\n".join(
        [
            _h(2, "text-align:center", "居中标题"),
            '<p style="text-align:right">右对齐段</p>',
            "## 纯语法标题",
        ]
    )
    data = _flat_bytes(markdown)
    assert '<w:jc w:val="center"/>' in _paragraph_xml(data, "居中标题")
    assert '<w:jc w:val="right"/>' in _paragraph_xml(data, "右对齐段")
    assert "<w:jc" not in _paragraph_xml(data, "纯语法标题")
    assert _paragraphs(data) == ["发展史", "居中标题", "右对齐段", "纯语法标题"]


# --------------------------------------------------------------------------- #
# 端到端：产品入口 `render_docx_bytes`
# --------------------------------------------------------------------------- #
def test_product_entry_point_applies_heading_layout() -> None:
    """归档链真正调的是 `render_docx_bytes` —— 标题的块级属性同样生效。"""
    payload: dict[str, Any] = {
        "form_no": "1",
        "form_name": "发展史",
        "form_type": "DOC",
        "fields": [_Field("history", "创建、发展、主要大事迹", "textarea", {"editor": "markdown"})],
        "content": {"history": '<h2 style="text-align:right;margin-left:72pt">右对齐标题</h2>'},
        "meta": {"year_label": "2026-2027", "term_label": "全学年"},
        "generated_at": NOW,
    }
    data = render_docx_bytes(**payload)
    paragraph_xml = _paragraph_xml(data, "右对齐标题")
    assert '<w:jc w:val="right"/>' in paragraph_xml
    assert '<w:ind w:left="1440"/>' in paragraph_xml
    assert '<w:sz w:val="28"/>' in paragraph_xml
