"""Phase 63：结构化富文本（Markdown）渲染与配置测试。

不依赖数据库与 LibreOffice：
- 行内解析、块级渲染（标题/列表/引用/表格/代码）为纯函数，用 python-docx 回读断言；
- 字段配置（种子 + 迁移目标）为纯结构校验；
- 「只给平铺字段启用、重复表/矩阵不动」是重点回归。
"""

from __future__ import annotations

import io
from datetime import datetime

from docx import Document
from docx.shared import Pt

from app.models.enums import FormFieldType, FormType
from app.services.form_pdf_service import (
    _add_flat_fields,
    _split_inline,
    is_markdown_field,
    render_docx_bytes,
)
from scripts.seed_forms import (
    RICH_FIELD_KEYS,
    RICH_FIELDS_BATCH_1,
    RICH_FIELDS_BATCH_2,
    SEED_FORM_FIELDS,
)

NOW = datetime(2026, 10, 6, 10, 0, 0)


class _Field:
    """字段替身（只带渲染需要的属性）。"""

    def __init__(self, key: str, label: str, field_type: str, options: dict | None = None) -> None:
        self.key = key
        self.label = label
        self.field_type = field_type
        self.options = options


def _read(data: bytes) -> Document:
    return Document(io.BytesIO(data))


# --------------------------------------------------------------------------- #
# 行内解析
# --------------------------------------------------------------------------- #
def test_split_inline_plain_and_simple_marks() -> None:
    assert _split_inline("纯文本") == [("纯文本", set())]
    assert _split_inline("**粗** 与 *斜*") == [
        ("粗", {"bold"}),
        (" 与 ", set()),
        ("斜", {"italic"}),
    ]
    assert _split_inline("`code` 后接 **粗**") == [
        ("code", {"code"}),
        (" 后接 ", set()),
        ("粗", {"bold"}),
    ]
    assert _split_inline("~~删除~~ 剩余") == [("删除", {"strike"}), (" 剩余", set())]


def test_split_inline_nested_and_link() -> None:
    """嵌套：`**a *b* c**` 里 b 应同时带 bold + italic；链接只保留文字。"""
    tokens = _split_inline("**a *b* c**")
    styles = {text: style for text, style in tokens}
    assert styles["b"] == {"bold", "italic"}
    assert styles["a "] == {"bold"}
    assert styles[" c"] == {"bold"}
    # 链接丢弃 URL（避免把外链写进 DOCX 关系表）
    assert _split_inline("[标题](http://evil.example/x)") == [("标题", set())]


# --------------------------------------------------------------------------- #
# 块级渲染
# --------------------------------------------------------------------------- #
def test_render_markdown_blocks_into_docx() -> None:
    md = (
        "# 发展历程\n\n"
        "## 2026年\n\n"
        "- 完成**重点**实验室\n"
        "- 新增 *3* 个方向\n\n"
        "1. 第一步\n"
        "2. 第二步\n\n"
        "> 引用说明\n\n"
        "| 项目 | 内容 |\n"
        "|---|---|\n"
        "| 实验室 | 药物制剂 |\n\n"
        "```python\nprint(1)\n```\n\n"
        "正文 `行内` 与 [链接](http://x)\n"
    )
    doc = Document()
    _add_flat_fields(
        doc, [_Field("history", "发展史", "textarea", {"editor": "markdown"})], {"history": md}
    )
    texts = [p.text for p in doc.paragraphs]
    styles = {p.text: p.style.name for p in doc.paragraphs}
    assert "发展历程" in texts and styles["发展历程"] == "Normal"
    assert "2026年" in texts
    assert styles["完成重点实验室"] == "List Bullet"
    assert styles["第一步"] == "List Number"
    assert any(t.startswith("│ 引用说明") for t in texts)
    assert "print(1)" in texts
    # 富文本渲染后**不应**残留原始 Markdown 标记
    assert not any("#" in t or "**" in t or "```" in t for t in texts)
    # 表格落成真正的 Word 表格
    assert len(doc.tables) == 1
    assert [c.text for c in doc.tables[0].rows[0].cells] == ["项目", "内容"]
    assert [c.text for c in doc.tables[0].rows[1].cells] == ["实验室", "药物制剂"]
    # 行内代码/链接文字保留
    assert any("正文 行内 与 链接" in t for t in texts)


def test_render_plain_field_keeps_legacy_behaviour() -> None:
    """未启用富文本的字段：Markdown 语法**原样**保留（历史纯文本兼容）。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("summary", "总结", "textarea", None)],
        {"summary": "# 不是标题\n**不是粗体**"},
    )
    texts = [p.text for p in doc.paragraphs]
    assert "# 不是标题" in texts
    assert "**不是粗体**" in texts


def test_is_markdown_field() -> None:
    assert is_markdown_field(_Field("a", "A", "text", {"editor": "markdown"})) is True
    assert is_markdown_field(_Field("a", "A", "text", {"editor": "plain"})) is False
    assert is_markdown_field(_Field("a", "A", "text", None)) is False


def test_render_docx_bytes_uses_markdown_for_rich_field() -> None:
    """端到端：render_docx_bytes 走 `_add_flat_fields`，富文本字段不再吐 `#`。"""
    fields = [
        _Field("history", "创建、发展、主要大事迹", "textarea", {"editor": "markdown"}),
    ]
    data = render_docx_bytes(
        form_no="1",
        form_name="发展史",
        form_type=str(FormType.DOC),
        fields=fields,  # type: ignore[arg-type]
        content={"history": "# 开头\n\n- 一条"},
        meta={"year_label": "2026-2027", "term_label": "全学年"},
        generated_at=NOW,
    )
    doc = _read(data)
    texts = [p.text for p in doc.paragraphs]
    assert "开头" in texts
    assert "一条" in texts
    assert not any(t.startswith("# ") for t in texts)


# --------------------------------------------------------------------------- #
# 行内 HTML 白名单（Phase 114 §9-2 · 2026-10-14 用户裁决 1/2）
#
# 口径：`docs/当前口径.md` §5.1 / §5.2；实测与裁决：`docs/phase114-tiptap-probe.md` §9.2。
# 只认 `<u>` 与 `<span style="color:…;font-size:…">` 两个标签；白名单外仍是纯文本。
# --------------------------------------------------------------------------- #
def test_split_inline_underline_and_span_whitelist() -> None:
    assert _split_inline("前 <u>下</u> 后") == [("前 ", set()), ("下", {"underline"}), (" 后", set())]
    assert _split_inline('前 <span style="color:#ff0000">红</span> 后') == [
        ("前 ", set()),
        ("红", {"color:#ff0000"}),
        (" 后", set()),
    ]
    assert _split_inline('前 <span style="font-size:20pt">大</span> 后') == [
        ("前 ", set()),
        ("大", {"size:20pt"}),
        (" 后", set()),
    ]
    assert _split_inline('前 <span style="color:#ff0000;font-size:20pt">红大</span> 后') == [
        ("前 ", set()),
        ("红大", {"color:#ff0000", "size:20pt"}),
        (" 后", set()),
    ]


def test_split_inline_accepts_three_color_value_forms() -> None:
    """颜色值三种形态都要认：`#rrggbb` / `rgb(r,g,b)` / 命名色。"""
    assert _split_inline('前 <span style="color: rgb(255, 0, 0)">红</span> 后')[1] == (
        "红",
        {"color:rgb(255, 0, 0)"},
    )
    assert _split_inline('前 <span style="color:red">红</span> 后')[1] == ("红", {"color:red"})


def test_split_inline_drops_non_whitelisted_style_but_keeps_text() -> None:
    """白名单外的属性被丢弃，**但 span 外壳照去**（文字保留）—— 与前端钩子行为一致。"""
    assert _split_inline('前 <span style="position:absolute;top:0">怪</span> 后') == [
        ("前 ", set()),
        ("怪", set()),
        (" 后", set()),
    ]
    # 认不出的颜色值同样不设颜色（文字照常）
    assert _split_inline('前 <span style="color:notacolor">红</span> 后') == [
        ("前 ", set()),
        ("红", set()),
        (" 后", set()),
    ]
    # 非 pt / px 单位不换算（宁可不设字号，也不猜基准字号）
    assert _split_inline('前 <span style="font-size:1.5em">相对</span> 后') == [
        ("前 ", set()),
        ("相对", set()),
        (" 后", set()),
    ]


def test_split_inline_nests_markdown_and_whitelisted_html() -> None:
    """`**前 <u>下</u> 后**` → 下划线那一段同时带 bold。"""
    assert _split_inline("**前 <u>下</u> 后**") == [
        ("前 ", {"bold"}),
        ("下", {"bold", "underline"}),
        (" 后", {"bold"}),
    ]
    assert _split_inline('<u><span style="color:#0000ff">蓝下</span></u>') == [
        ("蓝下", {"color:#0000ff", "underline"}),
    ]


def test_render_whitelisted_inline_html_into_docx_runs() -> None:
    """端到端：`<u>` → run 下划线；`<span style>` → run 颜色 / 字号（DOCX run 属性）。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("history", "发展史", "textarea", {"editor": "markdown"})],
        {"history": '甲 <u>下划线</u> 与 <span style="color:#ff0000;font-size:20pt">红大</span>'},
    )
    runs = {run.text: run for p in doc.paragraphs for run in p.runs}
    assert runs["下划线"].font.underline is True
    assert str(runs["红大"].font.color.rgb) == "FF0000"
    assert runs["红大"].font.size == Pt(20)
    # 普通文字不带样式（白名单只在标签内生效）
    assert runs["甲 "].font.underline is None
    assert runs["甲 "].font.color.rgb is None


def test_non_whitelisted_html_is_plain_text() -> None:
    """**白名单外**的原始 HTML 按纯文本输出（不执行、不成标签）→ 无需引入清洗依赖。

    原名 `test_html_in_markdown_is_plain_text`（Phase 63）。Phase 114 引入
    `<u>` / `<span style>` 白名单后，本用例收紧为「**白名单外**才是纯文本」，
    故名与新前缀一并调整 —— 见 `docs/当前口径.md` §5.2、`docs/phase114-tiptap-probe.md` §9.2。
    """
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("history", "发展史", "textarea", {"editor": "markdown"})],
        {"history": "<script>alert(1)</script>"},
    )
    texts = "".join(p.text for p in doc.paragraphs)
    assert "<script>alert(1)</script>" in texts
    assert "alert(1)" in texts  # 只是文本，不存在 HTML 节点
    assert len(doc.tables) == 0  # 也没被解析成结构


def test_unclosed_whitelisted_tag_stays_literal() -> None:
    """未闭合的 `<u>` 不吞掉后续文字（整行原样留成文本，不产出「半个标签」）。"""
    assert _split_inline("前 <u>未闭合 后") == [("前 <u>未闭合 后", set())]


def test_whitelist_empty_tag_produces_no_extra_content() -> None:
    """`<u></u>` 空壳不产出 run（空内容被跳过），文字部分照常渲染。"""
    doc = Document()
    _add_flat_fields(
        doc,
        [_Field("history", "发展史", "textarea", {"editor": "markdown"})],
        {"history": "<u></u>空壳"},
    )
    texts = [p.text for p in doc.paragraphs]
    assert "空壳" in texts
    assert all("<u>" not in line for line in texts)




# --------------------------------------------------------------------------- #
# 配置：两批 27 张、只给平铺字段启用
# --------------------------------------------------------------------------- #
def test_rich_batches_cover_27_tables() -> None:
    # Phase 208：表 77 的 `plan` 字段下线（源表没有计划区）→ 第一批 13 → 12，合计 27 → 26。
    assert len(RICH_FIELDS_BATCH_1) == 12
    # Phase 173：审计发现表 55「毕业实习制度与实习情况」同为单列 `c1` 制度字段，补入第二批。
    assert len(RICH_FIELDS_BATCH_2) == 14
    assert len(RICH_FIELD_KEYS) == 26


def test_seed_applies_editor_option_only_to_flat_text_fields() -> None:
    """启用的字段必须存在、且不是矩阵/数字/日期/下拉/附件等不该富文本的类型。"""
    forbidden = {
        str(FormFieldType.MATRIX),
        str(FormFieldType.NUMBER),
        str(FormFieldType.DATE),
        str(FormFieldType.SELECT),
        str(FormFieldType.RADIO),
        str(FormFieldType.CHECKBOX),
        str(FormFieldType.ATTACHMENT),
    }
    enabled: list[tuple[str, str]] = []
    for form_no, fields in SEED_FORM_FIELDS.items():
        by_key = {f["key"]: f for f in fields}
        for key in RICH_FIELD_KEYS.get(form_no, set()):
            assert key in by_key, f"表 {form_no} 缺少富文本字段 {key}"
            spec = by_key[key]
            assert (spec.get("options") or {}).get("editor") == "markdown"
            assert spec["field_type"] not in forbidden
        for f in fields:
            if (f.get("options") or {}).get("editor") == "markdown":
                enabled.append((form_no, f["key"]))
                assert f["field_type"] not in forbidden
    # Phase 173：审计脚本发现表 55 也是一个「制度、措施」式整段文档字段，
    # 由 `form_field_layout.DOC_HINT_FIELDS` 统一补上 editor=markdown（26 → 27）。
    # Phase 208：表 77 的 `plan` 下线后回到 26。
    assert len(enabled) == 26
    assert len({form_no for form_no, _ in enabled}) == 26


def test_rich_never_lands_on_repeating_row_fields() -> None:
    """重复表行内字段 key（c2…）不得被启用（只有第二批的 c1 单列制度表例外）。"""
    for form_no, fields in SEED_FORM_FIELDS.items():
        for f in fields:
            if (f.get("options") or {}).get("editor") != "markdown":
                continue
            # 制度表单列表：只有一个 c1 平铺字段；其余表的富文本字段都应是具名 key
            if form_no in RICH_FIELDS_BATCH_2:
                assert f["key"] == "c1"
            else:
                assert f["key"] != "c1"
