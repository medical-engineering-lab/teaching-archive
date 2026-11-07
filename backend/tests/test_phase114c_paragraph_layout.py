"""Phase 114-C · Step A：**块级内联 HTML**（段落排版）后端白名单。

## 为什么单开一个文件

Step 5 焊的是**行内**白名单（`<u>` / `<span style>`）。本批扩到**块级**：
`<p style="text-align:…;margin-left:…;line-height:…">` —— 这是 114 以来**第一次动块解析器**
（`_add_markdown` 原本是**逐行**扫描，而新形态的 `<p style>` 与 `</p>` **可能跨行**）。

## 先红后绿

本文件第一条 `test_block_scan_handles_tag_spanning_lines` 是整批的**岔路口**：
它先红，实现才动手。跨行扫描没做对，后面所有块级能力都是假绿。

## 单位陷阱（本步两处，各单独立用例）

| 能力 | 前端产出 | DOCX XML | 换算 |
|---|---|---|---|
| 对齐 | `text-align:center` | `<w:jc w:val="center"/>` | — |
| 缩进 | `margin-left:36pt` | `<w:ind w:left="720"/>` | **1pt = 20 twips** |
| 行距 | `line-height:1.5` | `<w:spacing w:line="360" w:lineRule="auto"/>` | **单倍 = 240** |

缩进与行距**不许混在「对齐」里一起测** —— 它们的错法各不相同（twips 少乘 20 / 240 基准写错）。

## 两种读法（沿用 Step 5）

每个单位用例**同时**用 ① 产物 zip 里 `word/document.xml` 的**真字节**、
② `python-docx` 的**对象模型**各断一次 —— 「断言 `Pt(36)`」与「断言 `w:ind=36`」
是**两种完全不同的错**，只看一边会漏掉单位换算错。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from app.models.enums import FormType
from app.services.form_pdf_service import _add_flat_fields, render_docx_bytes

NOW = datetime(2026, 10, 14, 20, 0, 0)


class _Field:
    """字段替身（只带渲染需要的属性），与 `test_phase114_rich_text_parity.py` 同形。"""

    def __init__(self, key: str, label: str, field_type: str, options: dict | None = None) -> None:
        self.key = key
        self.label = label
        self.field_type = field_type
        self.options = options


# --------------------------------------------------------------------------- #
# harness（与 Step 5 同口径：验**产物字节**，不验内存对象）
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
    """按文本取回读后的段落对象（对象模型读法的入口）。"""
    for paragraph in _read(data).paragraphs:
        if paragraph.text == text:
            return paragraph
    raise AssertionError(f"产物里找不到文本 {text!r} 的段落：{_paragraphs(data)}")


def _paragraph_xml(data: bytes, text: str) -> str:
    """取承载 `text` 的那个 `<w:p>` 片段（`w:pPr` 就在片段里）。"""
    needle = f"<w:t>{text}</w:t>"
    for fragment in re.findall(r"<w:p>.*?</w:p>", _document_xml(data), re.S):
        if needle in fragment:
            return fragment
    raise AssertionError(f"产物 XML 里找不到 {text!r} 的段落")


def _block(style: str, text: str = "X") -> str:
    return f'<p style="{style}">{text}</p>'


# --------------------------------------------------------------------------- #
# 岔路口：跨行块扫描（**先红**）
# --------------------------------------------------------------------------- #
CROSS_LINE = '<p style="text-align:center">\n两行之间的内容\n</p>'


def test_block_scan_handles_tag_spanning_lines() -> None:
    """`<p style="…">` 与 `</p>` **不在同一行** —— 逐行扫描吃不下它。

    这条不过，就说明块扫描还没做对：逐行的 `_add_markdown` 会把
    第一行 `&lt;p style=…&gt;` 当**纯文本**印出来，把内容当普通段落、`</p>` 再印一遍。
    """
    data = _flat_bytes(CROSS_LINE)
    xml = _document_xml(data)
    # ① 块级属性必须落到段落上
    assert '<w:jc w:val="center"/>' in xml
    # ② 文字必须保留、且**不留标签字面**
    assert "两行之间的内容" in _paragraphs(data)
    assert "&lt;p" not in xml
    assert "&lt;/p" not in xml
    # ③ 不该被拆成多个段落（标签行 / 内容行 / 收尾行）
    assert _paragraphs(data) == ["发展史", "两行之间的内容"]


def test_cross_line_block_joins_inner_lines_without_swallowing_content() -> None:
    """跨行写法里的**多行内容**不许丢 —— 但外层缩进与收尾换行不是内容（掐掉）。"""
    markdown = '<p style="line-height:1.5">\n第一行\n第二行\n</p>'
    data = _flat_bytes(markdown)
    assert _paragraphs(data) == ["发展史", "第一行\n第二行"]
    assert '<w:spacing w:line="360" w:lineRule="auto"/>' in _document_xml(data)


# --------------------------------------------------------------------------- #
# 能力矩阵 · ① 对齐（逐项单列）
# --------------------------------------------------------------------------- #
def test_unit_text_align_is_jc_val() -> None:
    """`text-align` → `<w:jc w:val="…"/>`；三档各自可辨（不是「有 jc 就算过」）。"""
    for token in ("left", "center", "right"):
        data = _flat_bytes(_block(f"text-align:{token}", token))
        assert f'<w:jc w:val="{token}"/>' in _paragraph_xml(data, token), token
        assert _paragraph(data, token).alignment == {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
        }[token]


def test_unit_text_align_does_not_touch_inline_whitelist() -> None:
    """块级对齐**不得**波及行内白名单：`<u>` 仍然只是 run 下划线。"""
    xml = _document_xml(_flat_bytes('<p style="text-align:center"><u>下</u></p>'))
    assert '<w:jc w:val="center"/>' in xml
    assert '<w:u w:val="single"/>' in xml


# --------------------------------------------------------------------------- #
# 能力矩阵 · ② 缩进（**1pt = 20 twips**，最容易少乘 20）
# --------------------------------------------------------------------------- #
def test_unit_indent_is_twips() -> None:
    """`margin-left:36pt` → `w:ind w:left="720"`（twips）——**不是** 36、也不是 inches。

    36pt × 20 = **720 twips**；写成 `w:ind w:left="36"` 就是「缩进几乎看不见」的经典 bug。
    """
    expected = {"36pt": 720, "72pt": 1440, "108pt": 2160}
    for token, twips in expected.items():
        data = _flat_bytes(_block(f"margin-left:{token}", token))
        assert f'<w:ind w:left="{twips}"/>' in _paragraph_xml(data, token), token
        # 对象模型读法：同一事实的第二条独立路径
        indent = _paragraph(data, token).paragraph_format.left_indent
        assert indent == Pt(float(token.removesuffix("pt")))
        assert indent.twips == twips
    # 换算口径本身（不依赖实现）：Pt(36).twips == 720
    assert Pt(36).twips == 720
    assert Pt(108).twips == 2160


# --------------------------------------------------------------------------- #
# 能力矩阵 · ③ 行距（**单倍 = 240**）
# --------------------------------------------------------------------------- #
def test_unit_line_spacing_uses_240_base() -> None:
    """`line-height:1.5` → `w:line="360"`（**240 × 倍数**，`lineRule="auto"`）。"""
    expected = {"1": 240, "1.5": 360, "2": 480}
    for token, line in expected.items():
        data = _flat_bytes(_block(f"line-height:{token}", token))
        paragraph_xml = _paragraph_xml(data, token)
        assert f'<w:spacing w:line="{line}" w:lineRule="auto"/>' in paragraph_xml, token
        assert _paragraph(data, token).paragraph_format.line_spacing == float(token)
    # 换算口径本身：单倍 = 240（Pt(12).twips）
    assert Pt(12).twips == 240


# --------------------------------------------------------------------------- #
# 能力矩阵 · ④ **首行缩进**（`text-indent`，2026-10-16 用户裁决）
#
# ⚠️ 与 ② 的「整段缩进」（`margin-left` → `w:ind w:left`）是**两种能力**：
#    整段缩进把每一行（含折行）都推右；首行缩进**只推第一行**（`w:ind w:firstLine`）。
# --------------------------------------------------------------------------- #
def test_unit_first_line_indent_is_twips() -> None:
    """`text-indent:12pt` → `w:firstLine="240"`（12pt × 20 = 240 twips）。"""
    expected = {"12pt": 240, "24pt": 480}
    for token, twips in expected.items():
        data = _flat_bytes(_block(f"text-indent:{token}", token))
        assert f'w:firstLine="{twips}"' in _paragraph_xml(data, token), token
        # 对象模型读法：同一事实的第二条独立路径
        first_line = _paragraph(data, token).paragraph_format.first_line_indent
        assert first_line == Pt(float(token.removesuffix("pt")))
        assert first_line.twips == twips
    # 换算口径本身（不依赖实现）
    assert Pt(12).twips == 240
    assert Pt(24).twips == 480


def test_first_line_indent_does_not_set_left_indent() -> None:
    """首行缩进**只**动 `firstLine`，不得顺手把整段左缩进也设上（两者别混）。"""
    data = _flat_bytes(_block("text-indent:24pt", "只推首行"))
    paragraph_xml = _paragraph_xml(data, "只推首行")
    assert 'w:firstLine="480"' in paragraph_xml
    assert "w:left=" not in paragraph_xml
    assert _paragraph(data, "只推首行").paragraph_format.left_indent is None


def test_first_line_indent_coexists_with_left_indent_on_one_w_ind() -> None:
    """首行 + 整段同时给 → **同一个 `<w:ind>` 元素**（`w:left` 与 `w:firstLine` 并存）。"""
    data = _flat_bytes(_block("margin-left:36pt;text-indent:24pt", "两个都要"))
    paragraph_xml = _paragraph_xml(data, "两个都要")
    assert 'w:left="720"' in paragraph_xml
    assert 'w:firstLine="480"' in paragraph_xml
    assert paragraph_xml.count("<w:ind ") == 1, paragraph_xml
    paragraph = _paragraph(data, "两个都要")
    assert paragraph.paragraph_format.left_indent == Pt(36)
    assert paragraph.paragraph_format.first_line_indent == Pt(24)


def test_out_of_whitelist_first_line_indent_is_ignored() -> None:
    """白名单外的 `text-indent`（自由值 / `em`）**静默忽略**：不报错、不留字面、文字保留。"""
    for style, text in (
        ("text-indent:2em", "两个字符em"),
        ("text-indent:40pt", "自由值"),
        ("text-indent:0pt", "零档"),
    ):
        data = _flat_bytes(_block(style, text))
        paragraph_xml = _paragraph_xml(data, text)
        assert "w:firstLine" not in paragraph_xml, style
        assert text in paragraph_xml, style
        assert _paragraph(data, text).paragraph_format.first_line_indent is None, style


# --------------------------------------------------------------------------- #
# Phase 183：首行缩进**取消两档上限**（12pt 的任意整数倍，0 < pt ≤ 396）
#
# 为什么必须单独钉这两条：前端工具栏已放开到 33 档，若后端仍走
# `{"12pt": 12.0, "24pt": 24.0}` 枚举表，**第 3 档以后会被静默丢掉** ——
# 表现是「编辑器里缩进好好的，归档 PDF 却没缩」，且没有任何报错。
# --------------------------------------------------------------------------- #
def test_first_line_indent_accepts_any_multiple_of_12pt() -> None:
    """任意 12pt 整数倍都认：`1 字符 = 12pt = 240 twips`（`w:firstLine` 逐档递增）。

    覆盖 1 / 2 / 3 / 5 / 33 档 —— 3 档以后是 Phase 183 新放开的区间，33 档是上限本身。
    """
    expected = {
        "12pt": (1, 240),
        "24pt": (2, 480),
        "36pt": (3, 720),
        "60pt": (5, 1200),
        "396pt": (33, 7920),
    }
    for token, (level, twips) in expected.items():
        data = _flat_bytes(_block(f"text-indent:{token}", token))
        paragraph_xml = _paragraph_xml(data, token)
        assert f'w:firstLine="{twips}"' in paragraph_xml, token
        # 对象模型读法（第二条独立路径）
        first_line = _paragraph(data, token).paragraph_format.first_line_indent
        assert first_line == Pt(level * 12), token
        assert first_line.twips == twips, token
        # 仍**只动 firstLine**，不许顺手把整段左缩进也设上
        assert "w:left=" not in paragraph_xml, token


def test_first_line_indent_rejects_off_step_over_limit_and_negative() -> None:
    """非 12 的整数倍 / 超 396pt / 负值 / 零档 → **继续忽略**（静默，不报错、不留字面）。

    `40pt` 与 `2em` 是旧口径就有的防线（Phase 183 不许因为「放开」而放它过去）；
    `408pt` / `420pt` 是新增的上限防线；`-12pt` 连 `<数字>pt` 都不匹配。
    """
    for style, text in (
        ("text-indent:40pt", "不是整档"),
        ("text-indent:408pt", "刚超上限"),
        ("text-indent:420pt", "更超上限"),
        ("text-indent:-12pt", "负值"),
        ("text-indent:0pt", "零档"),
    ):
        data = _flat_bytes(_block(style, text))
        paragraph_xml = _paragraph_xml(data, text)
        assert "w:firstLine" not in paragraph_xml, style
        assert text in paragraph_xml, style
        assert _paragraph(data, text).paragraph_format.first_line_indent is None, style


def test_first_line_indent_parses_continuously_with_other_styles() -> None:
    """深档缩进（36pt）与 `text-align` / `margin-left` / `line-height` / 字号**共存**。

    一条 `style` 里四个维度 + 行内字号，全部落在**同一个 `<w:pPr>`**，不互相顶掉。
    """
    style = "text-align:right;margin-left:36pt;line-height:1.5;text-indent:36pt"
    data = _flat_bytes(
        f'<p style="{style}"><span style="font-size:14pt">深档缩进</span></p>'
    )
    paragraph_xml = _paragraph_xml(data, "深档缩进")
    assert '<w:jc w:val="right"/>' in paragraph_xml
    assert 'w:left="720"' in paragraph_xml
    assert '<w:spacing w:line="360" w:lineRule="auto"/>' in paragraph_xml
    assert 'w:firstLine="720"' in paragraph_xml
    assert paragraph_xml.count("<w:pPr>") == 1
    paragraph = _paragraph(data, "深档缩进")
    assert paragraph.paragraph_format.first_line_indent == Pt(36)
    assert paragraph.paragraph_format.left_indent == Pt(36)


# --------------------------------------------------------------------------- #
# 组合 / 段内行内 / 不嵌套
# --------------------------------------------------------------------------- #
def test_combination_applies_all_four_on_one_paragraph() -> None:
    """四个属性同时在 → **同一个 `<w:pPr>`**（不是多层嵌套、也不是只保住一层）。"""
    style = "text-align:center;margin-left:36pt;line-height:1.5;text-indent:24pt"
    data = _flat_bytes(_block(style, "三个都要"))
    paragraph_xml = _paragraph_xml(data, "三个都要")
    assert '<w:jc w:val="center"/>' in paragraph_xml
    # ⚠️ 2026-10-16 起 `w:left` 与 `w:firstLine` **同属一个 `<w:ind>` 元素**
    #（`<w:ind w:left="720" w:firstLine="480"/>`）—— 故这里只能按**属性串**断言，
    # 不能再匹配 `<w:ind w:left="720"/>` 那种「独占整个元素」的旧形态。
    assert 'w:left="720"' in paragraph_xml
    assert '<w:spacing w:line="360" w:lineRule="auto"/>' in paragraph_xml
    assert 'w:firstLine="480"' in paragraph_xml
    assert paragraph_xml.count("<w:pPr>") == 1
    # 对象模型：四条属性都落在**同一个**段落上
    paragraph = _paragraph(data, "三个都要")
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert paragraph.paragraph_format.left_indent == Pt(36)
    assert paragraph.paragraph_format.line_spacing == 1.5
    assert paragraph.paragraph_format.first_line_indent == Pt(24)


def test_inline_styles_still_work_inside_block() -> None:
    """段内**照常**走行内解析：`<p style="text-align:center">**粗**<u>下</u></p>`。"""
    data = _flat_bytes('<p style="text-align:center">**粗**<u>下</u></p>')
    xml = _document_xml(data)
    assert '<w:jc w:val="center"/>' in xml
    assert "粗下" in _paragraphs(data)
    assert "<w:b/>" in xml  # **粗**
    assert '<w:u w:val="single"/>' in xml  # <u>
    assert "&lt;u&gt;" not in xml  # 行内标签确实被吃掉了


def test_inner_block_tag_is_literal_not_nested() -> None:
    """**不嵌套**：只处理最外层一层，里面再有 `<p style>` 当**字面文本**。"""
    data = _flat_bytes('<p style="text-align:center">甲<p style="margin-left:36pt">乙</p>')
    xml = _document_xml(data)
    assert '<w:jc w:val="center"/>' in xml  # 外层认
    assert "&lt;p" in xml  # 内层按字面转义
    assert "<w:ind" not in xml  # 内层**没有**生效


# --------------------------------------------------------------------------- #
# 越界回归：白名单外的 style 一律忽略（不报错、**不留字面**）
# --------------------------------------------------------------------------- #
def test_out_of_domain_values_are_ignored_without_literal_leak() -> None:
    """值域**定死**：`justify` / `40pt` / `3` 都不认 —— 段落文字照常保留、标签照去。"""
    # (style 声明, 该声明的关键词, 产物里**不许**出现的 XML 片段, 该段的可见文本)
    cases: list[tuple[str, str, str, str]] = [
        ("text-align:justify", "justify", "<w:jc", "甲"),
        ("margin-left:40pt", "40pt", "<w:ind", "乙"),
        ("line-height:3", "line-height:3", "<w:spacing", "丙"),
        ("position:absolute", "position", "position", "丁"),
        ("background:red", "background", "background", "戊"),
        ("margin-left:2em", "2em", "<w:ind", "己"),
    ]
    bad: list[str] = []
    for style, keyword, forbidden, text in cases:
        data = _flat_bytes(_block(style, text))
        xml = _document_xml(data)
        if forbidden in xml:
            bad.append(f"[{style}] 产物里出现了 {forbidden}")
        if text not in _paragraphs(data):
            bad.append(f"[{style}] 段落文字丢了：{_paragraphs(data)}")
        if "&lt;p" in xml:
            bad.append(f"[{style}] 留了标签字面（应被吃掉、只丢属性）")
        if "style=" in xml:
            bad.append(f"[{style}] style 属性泄漏进产物")
        if keyword in "".join(_paragraphs(data)).replace(text, ""):
            bad.append(f"[{style}] 关键词 {keyword} 落成了正文")
    assert bad == [], "\n".join(bad)


def test_partially_recognized_style_keeps_the_recognized_part() -> None:
    """`text-align:center;background:red` → **认对齐、丢背景**（不是整条 style 一起废）。"""
    data = _flat_bytes(_block("text-align:center;background:red", "半认"))
    xml = _document_xml(data)
    assert '<w:jc w:val="center"/>' in xml
    assert "background" not in xml
    assert "半认" in _paragraphs(data)


def test_unclosed_block_tag_degrades_to_literal_text() -> None:
    """未闭合 `<p style>` → 整体按**纯文本**（与「未闭合 `<u>`」同口径），不产半个结构。"""
    data = _flat_bytes('<p style="text-align:center">没关')
    xml = _document_xml(data)
    assert "&lt;p" in xml
    assert "<w:jc" not in xml
    assert "<p style=\"text-align:center\">没关" in _paragraphs(data)


def test_empty_style_becomes_a_plain_paragraph() -> None:
    """`<p style="">` → 普通段落（标签被吃掉，不产空壳属性、不留字面）。"""
    data = _flat_bytes('<p style="">空</p>')
    xml = _document_xml(data)
    assert "空" in _paragraphs(data)
    assert "&lt;p" not in xml
    assert "<w:jc" not in xml and "<w:ind" not in xml and "<w:spacing" not in xml


# --------------------------------------------------------------------------- #
# 与既有块级形态共存（第四种块级形态不许与它们打架）
# --------------------------------------------------------------------------- #
def test_coexists_with_markdown_block_forms() -> None:
    """`w:jc` / `w:ind` 原本由**文档标题 / 引用 / 代码块**产出；`<p style>` 是**第四种**。

    三者必须在**同一个块扫描里**各归各位，互不覆盖。
    """
    markdown = '\n\n'.join(
        [
            "# 标题一",
            _block("text-align:center", "居中段"),
            "> 引用一句",
            "```python\nprint(1)\n```",
        ]
    )
    data = _flat_bytes(markdown)
    xml = _document_xml(data)
    # 标题：16pt → w:sz=32（半磅），既有口径不许被本批改动
    assert '<w:sz w:val="32"/>' in xml
    # 居中段：块级对齐
    assert '<w:jc w:val="center"/>' in _paragraph_xml(data, "居中段")
    # 引用：w:ind 504（既有块级缩进）。`│ ` 是**独立 run**，故 XML 侧按第二段文本查。
    assert '<w:ind w:left="504"/>' in _paragraph_xml(data, "引用一句")
    # 代码块：w:ind 360
    assert '<w:ind w:left="360"/>' in _paragraph_xml(data, "print(1)")
    # 正文段落顺序未被搅乱
    assert _paragraphs(data) == [
        "发展史",
        "标题一",
        "居中段",
        "│ 引用一句",
        "print(1)",
    ]


def test_text_after_closing_tag_is_not_lost() -> None:
    """`</p>` 之后同一行的残余文本必须**塞回行流**继续解析 —— 不许静默吞掉。"""
    data = _flat_bytes('<p style="text-align:center">居中</p>尾巴')
    assert _paragraphs(data) == ["发展史", "居中", "尾巴"]
    assert '<w:jc w:val="center"/>' in _paragraph_xml(data, "居中")


# --------------------------------------------------------------------------- #
# 端到端：产品入口 `render_docx_bytes`
# --------------------------------------------------------------------------- #
def test_product_entry_point_applies_block_layout() -> None:
    """归档链真正调的是 `render_docx_bytes`（带文档标题 / 元信息）—— 块级属性同样生效。

    这里刻意让**正文**用右对齐，与**文档标题**的居中形成对照：
    产物里应同时出现 `w:jc right`（正文）与 `w:jc center`（标题），二者互不覆盖。
    """
    data = render_docx_bytes(
        form_no="1",
        form_name="发展史",
        form_type=str(FormType.DOC),
        fields=[_Field("history", "创建、发展、主要大事迹", "textarea", {"editor": "markdown"})],
        content={"history": _block("text-align:right;margin-left:72pt", "右对齐缩进")},
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )
    xml = _document_xml(data)
    assert '<w:jc w:val="right"/>' in _paragraph_xml(data, "右对齐缩进")
    assert '<w:ind w:left="1440"/>' in _paragraph_xml(data, "右对齐缩进")
    assert '<w:jc w:val="center"/>' in xml  # 文档标题的居中仍在
