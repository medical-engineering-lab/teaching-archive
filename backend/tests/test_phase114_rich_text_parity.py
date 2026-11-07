"""Phase 114 · Step 5「逐项对版」：富文本 **前端产出 → 后端 DOCX 产物**。

## 要焊的是哪条缝

整条链路：

    编辑器 → Markdown 字符串 → form_pdf_service → docx 字节 →（soffice）→ PDF

前半段（`编辑器 → Markdown`）由前端 `frontend/src/utils/tiptapRichText.roundtrip.spec.ts` 验，
后半段（`Markdown → docx 字节`）由 `tests/test_phase63_rich_text.py` 验。
但**两边各测自己的样例** —— 接头（`<u>` / `<span style="color:…;font-size:…">`
这个**字符串约定**）没有人验。而它正是 Phase 114 这次改动的核心。

## 本文件怎么焊

读**同一份**共享语料 `frontend/src/test-utils/richMarkdownSamples.json`：

- 前端 `frontend/src/utils/richCorpusContract.spec.ts` 证明「前端的**落库值** == 语料字符串」；
- 本文件证明「把语料字符串喂进渲染链，产出的 DOCX 正确」。

⇒ 两半合起来 = **前端产出 == 后端消费**。缺任何一半，都还是「中间靠猜」。

**后端只吃落库值**：语料条目可用 `expected`（缺省 = `text`）给出「该形态落库后的正确值」，
渲染链一律走 `_render_text(entry)` —— 线上存的就是落库值，非规范写法不进渲染链。
`normalization` 组（Phase 114-C）就是这么用的：**非 canonical 输入 → canonical 输出**。

## 验的是产物、不是内存对象

每个用例都先把 `Document` 存成**字节**，再 `Document(io.BytesIO(...))` **回读**
（沿用 `test_phase63_rich_text.py` 的 harness 口径），关键断言直接读 zip 里的
`word/document.xml`（真字节） —— 否则「内存里对、写出来不对」这类问题查不出来。

## 单位陷阱（本文件存在的另一半理由）

- `w:sz` 是**半磅**：18pt → `w:sz=36`。写成磅就是「字号减半」，而
  「断言 `Pt(18)`」与「断言 `w:sz=18`」是**两种完全不同的错** → 单独立用例。
- `w:color` 是**六位十六进制、无 `#`**：`C00000`，不是 `#C00000`。
- `w:ind` 是 **twips**（1 in = 1440）：引用块 0.35in → 504。
- 对齐（`w:jc`）**不在行内白名单里**，是**块级**属性 —— 两个来源：**文档标题**
  （`_add_title`）与 **`<p style="text-align:…">`**（Phase 114-C，§5.5）。
- 段落属性（`<p style>`）三个落点：`w:jc` / `w:ind w:left`（twips，1pt = 20）/ `w:spacing w:line`
  （240 × 倍数，单倍 = 240）。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Inches, Pt

from app.models.enums import FormType
from app.services.form_pdf_service import _add_flat_fields, render_docx_bytes

NOW = datetime(2026, 10, 14, 10, 0, 0)

_REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = _REPO_ROOT / "frontend" / "src" / "test-utils" / "richMarkdownSamples.json"
FRONTEND_MODULE = _REPO_ROOT / "frontend" / "src" / "test-utils" / "legacyRichTextCorpus.ts"


class _Field:
    """字段替身（只带渲染需要的属性），与 `test_phase63_rich_text.py` 同形。"""

    def __init__(self, key: str, label: str, field_type: str, options: dict | None = None) -> None:
        self.key = key
        self.label = label
        self.field_type = field_type
        self.options = options


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #
def _fixture() -> dict[str, list[dict[str, Any]]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _entries() -> list[dict[str, Any]]:
    data = _fixture()
    return [*data["legacy"], *data["conformance"], *data["normalization"]]


def _label(entry: dict[str, Any]) -> str:
    return str(entry.get("name") or entry.get("source") or "?")


def _render_text(entry: dict[str, Any]) -> str:
    """后端**只吃落库值**：`expected` 缺省即 `text`（见语料 `_comment`）。"""
    return str(entry.get("expected") or entry["text"])


def _flat_bytes(markdown: str) -> bytes:
    """语料字符串 → DOCX **字节**（与 `test_phase63` 同一条渲染入口）。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("history", "发展史", "textarea", {"editor": "markdown"})],
        {"history": markdown},
    )
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _end_to_end_bytes(markdown: str) -> bytes:
    """完整产物：`render_docx_bytes`（带文档标题 / 元信息），即归档链真正调的函数。"""
    return render_docx_bytes(
        form_no="1",
        form_name="发展史",
        form_type=str(FormType.DOC),
        fields=[_Field("history", "创建、发展、主要大事迹", "textarea", {"editor": "markdown"})],
        content={"history": markdown},
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )


def _read(data: bytes) -> Document:
    """**回读产物字节**（不是复用内存对象）。"""
    return Document(io.BytesIO(data))


def _document_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


def _zip_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.namelist()


def _run_for(xml: str, text: str) -> str:
    """取承载 `text` 的那个 `<w:r>` 片段（run 属性 `<w:rPr>` 就在片段里）。"""
    needle = f">{text}</w:t>"
    for fragment in re.findall(r"<w:r>.*?</w:r>", xml, re.S):
        if needle in fragment:
            return fragment
    raise AssertionError(f"产物 XML 里找不到文本 {text!r} 的 run")


def _paragraph_with(xml: str, needle: str) -> str:
    """取含 `needle` 的第一个 `<w:p>` 片段（段落属性 `<w:pPr>` 就在片段里）。"""
    for fragment in re.findall(r"<w:p\b.*?</w:p>", xml, re.S):
        if needle in fragment:
            return fragment
    raise AssertionError(f"产物 XML 里找不到含 {needle!r} 的段落")


def _paragraph_for(xml: str, text: str) -> str:
    """取承载 `text` 的那个 `<w:p>` 片段（**段落属性** `<w:pPr>` 就在片段里）。"""
    return _paragraph_with(xml, f">{text}</w:t>")


def _all_text(doc: Document) -> str:
    parts = [paragraph.text for paragraph in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# 5.1 · 共享语料本身（前后端唯一真源）
# --------------------------------------------------------------------------- #
def test_fixture_is_the_single_shared_corpus() -> None:
    assert FIXTURE_PATH.is_file(), f"共享语料缺失：{FIXTURE_PATH}"
    data = _fixture()
    assert len(data["legacy"]) == 26
    # 2026-10-16：+2 条「段落首行缩进」（`text-indent` 12pt / 24pt）—— 首行缩进与整段缩进
    # 是两种能力，语料里必须各有一条，否则跨栈焊点只焊住一半。
    assert len(data["conformance"]) == 34
    assert len(data["normalization"]) == 5
    for entry in _entries():
        assert entry["text"], f"空语料：{entry}"
        assert "&nbsp;" not in entry["text"], f"语料含 &nbsp;：{entry}"


def test_fixture_is_the_same_file_the_frontend_imports() -> None:
    """「两边读同一份」必须可证伪，否则只是注释里的口号。"""
    source = FRONTEND_MODULE.read_text(encoding="utf-8")
    assert "richMarkdownSamples.json" in source
    assert ".legacy" in source and ".conformance" in source
    assert ".normalization" in source and "NORMALIZATION_CORPUS" in source


# 含行内白名单、却**不是** strict 的条目 —— 必须逐条登记「为什么」：
# 这几条的差异来自**别处**（块级语法 / style 属性值里的空格），**不是行内标签本身不稳**。
# 后端对这两种形态都有容忍用例（见本文件 `test_unit_color_tolerates_attribute_whitespace_variants`）。
NON_STRICT_INLINE: tuple[str, ...] = ("块级混合", "颜色 rgb 含空格")


def test_inline_whitelist_entries_are_byte_stable_or_registered() -> None:
    inline = [e for e in _fixture()["conformance"] if "<u>" in e["text"] or "<span" in e["text"]]
    assert inline, "conformance 里没有行内 HTML 条目：接头根本没被覆盖"
    non_strict = sorted(_label(entry) for entry in inline if entry["strict"] is not True)
    assert non_strict == sorted(NON_STRICT_INLINE), (
        f"行内条目的非 strict 清单变了：{non_strict}（扩大即红 —— 行内新形态必须字节稳定，"
        "否则接头没焊住）"
    )
    assert len(inline) - len(non_strict) >= 6  # 6 条纯行内形态必须 strict


def test_conformance_covers_every_new_form() -> None:
    texts = [e["text"] for e in _fixture()["conformance"]]
    assert any("<u>" in t for t in texts)
    assert any("color" in t for t in texts)
    assert any("font-size" in t for t in texts)
    assert any("color" in t and "font-size" in t for t in texts)
    assert any("**" in t and "<u>" in t for t in texts)


def test_corpus_covers_every_new_paragraph_form() -> None:
    """段落级能力（Phase 114-C）必须在**共享语料**里被覆盖 —— 否则跨栈零证据。

    与 `test_conformance_covers_every_new_form` 同形：覆盖性写成断言，别只写在注释里。
    """
    texts = [e["text"] for e in _entries()]
    assert any("<p style=" in t for t in texts), "语料没有块级 `<p style=` 条目"
    assert any("text-align" in t for t in texts)
    assert any("margin-left" in t for t in texts)
    assert any("line-height" in t for t in texts)
    assert any("text-align" in t and "margin-left" in t and "line-height" in t for t in texts), (
        "缺少「一个标签含三个声明」的组合形态"
    )
    # 跨行写法（`<p style=` 与 `</p>` 分行）—— Step A 的唯一架构改动，必须钉住
    assert any("<p style=" in t and "\n" in t for t in texts), "缺少跨行 `<p style>` 条目"


# --------------------------------------------------------------------------- #
# 5.1 · 焊点：语料字符串 → 渲染链 → 产物（逐条）
# --------------------------------------------------------------------------- #
def test_every_corpus_entry_renders_without_markup_leak() -> None:
    """63 条语料逐条 render：产物文本不得残留任何标记（行内标签 / 实体 / 块级语法）。"""
    tokens = ("<u>", "</u>", "<span", "</span>", "&nbsp;", "**", "~~", "```", "|---", "<p ")
    bad: list[str] = []
    for entry in _entries():
        data = _flat_bytes(_render_text(entry))
        text = _all_text(_read(data))
        for token in tokens:
            if token in text:
                bad.append(f"[{_label(entry)}] 产物文本泄漏 {token}：{text!r}")
        if "<w:drawing>" in _document_xml(data):
            bad.append(f"[{_label(entry)}] 产物里出现 w:drawing")
    assert bad == [], "\n".join(bad)


def test_every_corpus_entry_round_trips_through_product_entry_point() -> None:
    """端到端（`render_docx_bytes`，带文档标题）同样零泄漏。"""
    bad: list[str] = []
    for entry in _entries():
        text = _all_text(_read(_end_to_end_bytes(_render_text(entry))))
        for token in ("<u>", "<span", "&nbsp;", "**", "```", "<p "):
            if token in text:
                bad.append(f"[{_label(entry)}] 端到端产物泄漏 {token}")
    assert bad == [], "\n".join(bad)


# --------------------------------------------------------------------------- #
# 5.2 ① · 组合用例（一条里叠三种修饰 —— 最容易只保住一层）
# --------------------------------------------------------------------------- #
def test_combination_keeps_all_three_styles_on_one_run() -> None:
    markdown = '<u><span style="color:#C00000;font-size:18pt">全都要</span></u>'
    xml = _document_xml(_flat_bytes(markdown))
    run = _run_for(xml, "全都要")
    assert '<w:u w:val="single"/>' in run
    assert '<w:color w:val="C00000"/>' in run
    assert '<w:sz w:val="36"/>' in run
    # 三种修饰必须在**同一个** rPr 里：拆成多个 run 就等于「只保住一层」
    assert run.count("<w:rPr>") == 1


# --------------------------------------------------------------------------- #
# 5.2 ② · 单位用例（逐项单列 —— 这是最容易验错的地方）
# --------------------------------------------------------------------------- #
def test_unit_underline_is_single_val() -> None:
    run = _run_for(_document_xml(_flat_bytes("<u>下</u>")), "下")
    assert '<w:u w:val="single"/>' in run


def test_unit_color_is_six_hex_without_hash() -> None:
    xml = _document_xml(_flat_bytes('<span style="color:#C00000">红</span>'))
    assert '<w:color w:val="C00000"/>' in _run_for(xml, "红")
    assert 'w:val="#' not in xml


def test_unit_color_tolerates_attribute_whitespace_variants() -> None:
    """`颜色 rgb 含空格` 这条语料是非 strict（属性值内空格会被前端归一）→ 后端**两种形态都要认**。

    否则「归一前就已存在的老值」会渲染成无色 —— 那才是真正会被用户看见的丢格式。
    """
    variants = (
        "color:#C00000",
        "color: #C00000",
        "color:rgb(192, 0, 0)",
        "color: rgb(192, 0, 0)",
        " color:rgb(192,0,0) ; font-size: 12pt ",
    )
    for style in variants:
        xml = _document_xml(_flat_bytes(f'<span style="{style}">红</span>'))
        assert '<w:color w:val="C00000"/>' in _run_for(xml, "红"), style


def test_unit_font_size_is_half_points() -> None:
    """18pt → `w:sz=36`（**半磅**）。写成 18 就是「字号减半」的经典 bug。"""
    data = _flat_bytes('<span style="font-size:18pt">大</span>')
    xml = _document_xml(data)
    assert '<w:sz w:val="36"/>' in _run_for(xml, "大")
    assert '<w:sz w:val="18"/>' not in xml
    # 同一事实用对象模型再读一遍（18pt == 36 半磅）
    sizes = [run.font.size for p in _read(data).paragraphs for run in p.runs if run.text == "大"]
    assert sizes == [Pt(18)]


def test_unit_font_size_half_points_for_heading() -> None:
    """标题 1 级 = 16pt → `w:sz=32`：半磅口径的第二个锚点。"""
    xml = _document_xml(_flat_bytes("# 标题一"))
    assert '<w:sz w:val="32"/>' in xml
    assert '<w:sz w:val="16"/>' not in xml


def test_unit_alignment_center_is_jc_val() -> None:
    """对齐**不在行内白名单里**：它来自**文档标题**（`_add_title`）→ 块级落点。"""
    assert '<w:jc w:val="center"/>' in _document_xml(_end_to_end_bytes("正文"))


def test_unit_indent_is_twips() -> None:
    """缩进单位是 **twips**（1 in = 1440）：引用块 0.35in → 504；代码块 0.25in → 360。"""
    assert '<w:ind w:left="504"/>' in _document_xml(_flat_bytes("> 引用一句"))
    assert '<w:ind w:left="360"/>' in _document_xml(_flat_bytes("```python\nprint(1)\n```"))
    # 数值口径由 python-docx 的长度对象直接给出，证明「不是 pt、也不是 inch」
    assert Inches(0.35).twips == 504
    assert Inches(0.25).twips == 360


# --------------------------------------------------------------------------- #
# 5.3 · 段落级 `<p style>`（Phase 114-C：对齐 / 缩进 / 行距）
#
# 落点：`w:jc`（对齐）/ `w:ind w:left`（**整段**缩进 = twips，1pt = 20）/
# `w:ind w:firstLine`（**首行**缩进 = twips，2026-10-16）/ `w:spacing w:line`（行距 = 240 × 倍数）。
#
# 用的都是**共享语料里的字符串**（`_conformance_text` 按 name 取），不就地另造 ——
# 否则「语料覆盖了」这条又只是注释里的口号。
# --------------------------------------------------------------------------- #
def _conformance_text(name: str) -> str:
    for entry in _fixture()["conformance"]:
        if entry["name"] == name:
            return str(entry["text"])
    raise AssertionError(f"conformance 里没有 {name!r}")


def _normalization_entries() -> list[dict[str, Any]]:
    return list(_fixture()["normalization"])


def test_unit_paragraph_alignment_is_w_jc() -> None:
    assert _conformance_text("段落对齐 center") == '<p style="text-align:center">甲</p>'
    xml = _document_xml(_flat_bytes(_conformance_text("段落对齐 center")))
    assert '<w:jc w:val="center"/>' in _paragraph_for(xml, "甲")
    xml = _document_xml(_flat_bytes(_conformance_text("段落对齐 right")))
    assert '<w:jc w:val="right"/>' in _paragraph_for(xml, "甲")
    # 普通段落（无 `<p style>`）**不得**出现块级对齐 —— 否则整篇都偏
    assert "<w:jc" not in _paragraph_for(_document_xml(_flat_bytes("甲")), "甲")


def test_unit_paragraph_indent_is_twips() -> None:
    for name, twips in {"段落缩进 36pt": 720, "段落缩进 72pt": 1440, "段落缩进 108pt": 2160}.items():
        xml = _document_xml(_flat_bytes(_conformance_text(name)))
        assert f'<w:ind w:left="{twips}"/>' in _paragraph_for(xml, "甲"), name
    # 单位口径自证：1pt = 20 twips
    assert Pt(36).twips == 720
    assert Pt(72).twips == 1440
    assert Pt(108).twips == 2160


def test_unit_paragraph_first_line_indent_is_w_first_line() -> None:
    """**首行缩进**（`text-indent`，2026-10-16）→ `w:ind w:firstLine`（1pt = 20 twips）。

    ⚠️ 与 `test_unit_paragraph_indent_is_twips`（`margin-left` → `w:ind w:left`）是**两种能力**：
    整段缩进把每一行都推右；首行缩进**只推第一行**。两条各守一半，缺一条就等于只焊住一端。
    """
    for name, twips in {"段落首行缩进 12pt": 240, "段落首行缩进 24pt": 480}.items():
        paragraph = _paragraph_for(_document_xml(_flat_bytes(_conformance_text(name))), "甲")
        assert f'w:firstLine="{twips}"' in paragraph, name
        # 首行缩进**不得**顺手设整段左缩进（两者别混）
        assert "w:left=" not in paragraph, name
    assert Pt(12).twips == 240
    assert Pt(24).twips == 480


def test_unit_paragraph_line_spacing_is_240x() -> None:
    for name, line in {"段落行距 1.5": 360, "段落行距 2": 480}.items():
        xml = _document_xml(_flat_bytes(_conformance_text(name)))
        assert f'<w:spacing w:line="{line}"' in _paragraph_for(xml, "甲"), name
    # 「单倍 = 240」的口径自证（12pt = 240 twips）
    assert Pt(12).twips == 240


def test_paragraph_combination_keeps_all_three_in_one_pPr() -> None:
    """一个标签三个声明 → **一个** `w:pPr` 里同时落对齐 / 缩进 / 行距。"""
    text = _conformance_text("段落三属性组合（一个标签，顺序固定）")
    paragraph = _paragraph_for(_document_xml(_flat_bytes(text)), "甲")
    assert paragraph.count("<w:pPr>") == 1
    assert '<w:jc w:val="center"/>' in paragraph
    assert '<w:ind w:left="720"/>' in paragraph
    assert '<w:spacing w:line="360"' in paragraph


def test_paragraph_inline_coexist_keeps_both_levels() -> None:
    """块级 `<p style>` 与行内 `<u>` 同段共存：两层都要落。"""
    text = _conformance_text("段内行内共存（块级 + 行内白名单）")
    xml = _document_xml(_flat_bytes(text))
    paragraph = _paragraph_with(xml, "<w:u ")
    assert "<w:u " in paragraph
    assert '<w:jc w:val="center"/>' in paragraph


def test_cross_line_paragraph_form_is_tolerated() -> None:
    """跨行写法（`<p style=` 与 `</p>` 分行）—— 消费侧**必须宽容**（Step A 的架构点）。

    前端 `renderMarkdown` 的**规范产出是单行**，故跨行属**非 canonical 存量写法**：
    语料把它放在 `normalization` 组（前端负责归一成单行）。但后端仍要能**直接吃**它 ——
    与 `_BLOCK_ALIGN` 保留 `"left"` 同一哲学：**产出侧严、消费侧宽**。
    """
    entry = next(e for e in _normalization_entries() if "\n" in e["text"])
    assert entry["text"] == '<p style="text-align:center">\n甲\n</p>'
    xml = _document_xml(_flat_bytes(str(entry["text"])))
    assert '<w:jc w:val="center"/>' in _paragraph_for(xml, "甲")


def test_normalization_zero_form_entries_render_as_plain_paragraphs() -> None:
    """三个零档 + 三维全零：落库值（`甲`）渲染后**不得带任何段落属性**。"""
    zero_entries = [e for e in _normalization_entries() if _render_text(e) == "甲"]
    assert len(zero_entries) == 4, f"零档条目应为 4 条，实为 {len(zero_entries)}"
    for entry in zero_entries:
        paragraph = _paragraph_for(_document_xml(_flat_bytes(_render_text(entry))), "甲")
        assert "<w:jc" not in paragraph, f"[{_label(entry)}] 落库值仍带对齐：{paragraph}"
        assert "<w:ind" not in paragraph, f"[{_label(entry)}] 落库值仍带缩进：{paragraph}"
        assert "<w:spacing" not in paragraph, f"[{_label(entry)}] 落库值仍带行距：{paragraph}"


def test_normalization_landing_value_renders_like_the_raw_form() -> None:
    """跨行条目：`expected`（落库值，单行）与**原始跨行写法**渲染结果**一致** —— 归一不丢语义。"""
    entry = next(e for e in _normalization_entries() if "\n" in e["text"])
    assert "\n" not in _render_text(entry)
    landing = _paragraph_for(_document_xml(_flat_bytes(_render_text(entry))), "甲")
    raw = _paragraph_for(_document_xml(_flat_bytes(str(entry["text"]))), "甲")
    assert landing == raw


# --------------------------------------------------------------------------- #
# 5.2 ③ · 越界回归（白名单外的东西不得进 DOCX）
# --------------------------------------------------------------------------- #
def test_boundary_div_with_position_becomes_plain_text() -> None:
    data = _flat_bytes('<div style="position:absolute">怪东西</div>')
    assert "怪东西" in _all_text(_read(data))  # 文字保留
    xml = _document_xml(data)
    assert "&lt;div" in xml  # 标签被**转义成文本**，不是元素
    assert "<w:drawing>" not in xml
    assert "<w:jc" not in xml  # 也没被当成块级结构


def test_boundary_img_data_uri_never_becomes_an_image() -> None:
    data = _flat_bytes('<img src="data:image/png;base64,AAAA">')
    xml = _document_xml(data)
    assert "<w:drawing>" not in xml
    assert "w:blip" not in xml
    assert not [name for name in _zip_names(data) if name.startswith("word/media/")]
    assert "<img" in _all_text(_read(data))


def test_boundary_unclosed_whitelisted_tag_stays_literal() -> None:
    xml = _document_xml(_flat_bytes("前 <u>未闭合 后"))
    assert "<w:u " not in xml
    assert "&lt;u&gt;" in xml
