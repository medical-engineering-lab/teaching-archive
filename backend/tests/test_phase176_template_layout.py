"""Phase 176：模板版面（页面设置 + 超高固定行高）—— 纯函数与构建器契约。

用户看到的现象是「**表 1 标题单独占一页，正文从第二页开始**」。根因不在填充逻辑，
在模板骨架：

1. `Document()` 的默认 section 是 **Letter 8.5×11 + 1in 边距**，源 85 表 docx 是 **A4**；
2. 源表里有 **25 行** 写死 `w:trHeight`（7.38–9.12in），其中 9.0–9.12in 那几行
   在 9.0in 的可用高度里**必然溢出** —— 标题 + 这一行 + 落款排不进一页。

这里把两件事钉死：**页尺寸等于源 section**、**超高行高被收到安全值并改 `atLeast`**。
本机没有 LibreOffice，PDF 层的像素级验证留给 `scripts/verify_pdf_layouts.py`。
"""

from __future__ import annotations

import io

import pytest
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml.ns import qn
from docx.shared import Inches

from app.services.form_template_layout import (
    DEFAULT_RESERVE_INCHES,
    LayoutReport,
    apply_section_setup,
    available_height,
    clamp_table_row_heights,
    oversized_fixed_rows,
    prepare_template_layout,
    table_height_total,
    table_section_indexes,
)
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

TWIPS_PER_INCH = 1440


def _source() -> object:
    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip(f"权威 docx 不存在：{DEFAULT_SOURCE_DOCX}")
    return Document(str(DEFAULT_SOURCE_DOCX))


def _row_height_twips(table: object, index: int) -> tuple[int, str | None]:
    tr_pr = table.rows[index]._tr.trPr  # noqa: SLF001
    height = tr_pr.find(qn("w:trHeight"))
    return int(height.get(qn("w:val"))), height.get(qn("w:hRule"))


# --------------------------------------------------------------------------- #
# 1. 页面设置复制
# --------------------------------------------------------------------------- #
def test_apply_section_setup_replaces_letter_with_a4() -> None:
    src = Document()
    src.sections[0].page_width = Inches(8.27)
    src.sections[0].page_height = Inches(11.69)
    src.sections[0].top_margin = Inches(0.91)
    src.sections[0].bottom_margin = Inches(0.91)

    out = Document()
    assert round(out.sections[0].page_width.inches, 2) == 8.5  # python-docx 默认是 Letter

    apply_section_setup(out, src)
    section = out.sections[0]
    assert round(section.page_width.inches, 2) == 8.27
    assert round(section.page_height.inches, 2) == 11.69
    assert round(section.top_margin.inches, 2) == 0.91


def test_apply_section_setup_keeps_landscape_orientation() -> None:
    """顺序断言：先设 orientation 再设宽高，否则横版会被换回竖版尺寸。"""
    src = Document()
    src.sections[0].orientation = WD_ORIENT.LANDSCAPE
    src.sections[0].page_width = Inches(11.69)
    src.sections[0].page_height = Inches(8.27)

    out = Document()
    apply_section_setup(out, src)
    section = out.sections[0]
    assert section.orientation == WD_ORIENT.LANDSCAPE
    assert round(section.page_width.inches, 2) == 11.69
    assert round(section.page_height.inches, 2) == 8.27


def test_available_height_subtracts_margins() -> None:
    src = Document()
    src.sections[0].page_height = Inches(11.0)
    src.sections[0].top_margin = Inches(0.5)
    src.sections[0].bottom_margin = Inches(0.5)
    assert available_height(src.sections[0]) == pytest.approx(10.0)


# --------------------------------------------------------------------------- #
# 2. 超高固定行高
# --------------------------------------------------------------------------- #
def _doc_with_rows(*heights_in: float) -> tuple[object, object]:
    doc = Document()
    doc.sections[0].page_height = Inches(11.69)
    doc.sections[0].top_margin = Inches(0.9)
    doc.sections[0].bottom_margin = Inches(0.9)
    table = doc.add_table(rows=len(heights_in), cols=1)
    for index, value in enumerate(heights_in):
        tr_pr = table.rows[index]._tr.get_or_add_trPr()
        height = tr_pr.makeelement(qn("w:trHeight"), {})
        height.set(qn("w:val"), str(int(value * TWIPS_PER_INCH)))
        height.set(qn("w:hRule"), "exact")
        tr_pr.append(height)
    return doc, table


def test_clamp_only_touches_oversized_rows() -> None:
    doc, table = _doc_with_rows(2.0, 9.5)
    safe_in = available_height(doc.sections[0]) - DEFAULT_RESERVE_INCHES  # 9.89 − 0.75 = 9.14

    assert clamp_table_row_heights(table, section=doc.sections[0]) == 1

    normal_val, normal_rule = _row_height_twips(table, 0)
    assert normal_val == 2 * TWIPS_PER_INCH
    assert normal_rule == "exact"  # 正常行高不动，连 hRule 都不改

    clamped_val, clamped_rule = _row_height_twips(table, 1)
    assert clamped_val == int(safe_in * TWIPS_PER_INCH)
    assert clamped_rule == "atLeast"  # exact 会把内容裁掉，必须放宽


def test_clamp_is_idempotent() -> None:
    doc, table = _doc_with_rows(9.5)
    assert clamp_table_row_heights(table, section=doc.sections[0]) == 1
    assert clamp_table_row_heights(table, section=doc.sections[0]) == 0


def test_oversized_fixed_rows_reports_after_clamp() -> None:
    doc, table = _doc_with_rows(2.0, 9.5)
    assert oversized_fixed_rows(table, section=doc.sections[0]) == [pytest.approx(9.5, abs=1e-3)]
    clamp_table_row_heights(table, section=doc.sections[0])
    assert oversized_fixed_rows(table, section=doc.sections[0]) == []


# --------------------------------------------------------------------------- #
# 3. 表格归属 section
# --------------------------------------------------------------------------- #
def test_table_section_indexes_follow_section_breaks() -> None:
    doc = Document()
    doc.add_table(rows=1, cols=1)
    doc.add_section()  # 在段落 pPr 里插 w:sectPr
    doc.add_table(rows=1, cols=1)
    assert table_section_indexes(doc) == [0, 1]


def test_table_section_indexes_without_breaks_is_all_zero() -> None:
    doc = Document()
    doc.add_table(rows=1, cols=1)
    doc.add_table(rows=1, cols=1)
    assert table_section_indexes(doc) == [0, 0]


# --------------------------------------------------------------------------- #
# 4. 组合：真实源 docx
# --------------------------------------------------------------------------- #
def test_prepare_layout_on_real_source_uses_a4() -> None:
    src = _source()
    report = prepare_template_layout(Document(), src, [0])  # type: ignore[arg-type]

    assert isinstance(report, LayoutReport)
    assert report.section_index == 0
    assert round(report.page_width_in, 2) == 8.27
    assert round(report.page_height_in, 2) == 11.69
    assert report.mixed_sections is False
    assert report.safe_row_in == pytest.approx(report.available_in - DEFAULT_RESERVE_INCHES)


def test_prepare_layout_clamps_multi_table_over_budget(monkeypatch) -> None:
    """两张各约 8.9in 的表**叠加** → 必须共享同一个单页预算。

    Phase 176 的「单行 > 安全高度」判据对这种情形完全失效（每行 8.9in 都低于 9.14in），
    这正是「内容整体被推到第二页」的真凶；Phase 177 换成逐表总预算才压得住。
    收紧对象是**模板里的副本**，源 docx 一个字节都不动（Phase 17 铁律）。

    Phase 188 说明：源文件里已**没有**这种真实样本 —— 当年「表 38 的两张表 17.93in」
    其实是表 38 + 表 40（「表 77 的三张 11.24in」同理是 77 + 表 78），归属更正后
    它们各自都只是单行超高。因此这里改用**合成文档**继续守住「跨表共享预算」这条判据，
    真实源表的等价断言在 `tests/test_phase177_table_layout.py`（表 78）与
    `tests/test_phase188_table_ownership.py`（38/40/78 单框压到上限）。
    """
    from app.services import form_template_layout as layout_module
    from app.services.form_template_layout import TableLayout

    src = _source()
    target = Document()
    target.add_paragraph("表38　教学任务书管理制度与任务书")
    for _ in range(2):
        table = target.add_table(rows=1, cols=1)
        table.cell(0, 0).text = "制度、措施"
        tr_pr = table.rows[0]._tr.get_or_add_trPr()  # noqa: SLF001
        height = tr_pr.makeelement(qn("w:trHeight"), {})
        height.set(qn("w:val"), str(int(8.9 * TWIPS_PER_INCH)))
        tr_pr.append(height)

    # 合成用例需要「两张表都是内容行」的清单；真实清单里 38 现在只有 1 张表
    monkeypatch.setitem(
        layout_module.TABLE_LAYOUTS, "38", TableLayout(content_rows={0: (0,), 1: (0,)})
    )

    before = table_height_total(target.tables)
    assert before > available_height(src.sections[0]), "两张 8.9in 表合计应超过一页（回归前提）"

    report = prepare_template_layout(target, src, [0], form_no="38")
    after = table_height_total(target.tables)

    assert report.clamped_rows == 2
    assert after <= available_height(target.sections[0]) - DEFAULT_RESERVE_INCHES + 0.02


def test_real_source_has_no_oversized_rows_in_landscape_sections() -> None:
    """横版可用高度只有 6.3in；若这里出现超高行，收紧幅度会很大 —— 先钉住现状。"""
    src = _source()
    indexes = table_section_indexes(src)
    for position, table in enumerate(src.tables):
        section = src.sections[indexes[position]]
        if section.orientation != WD_ORIENT.LANDSCAPE:
            continue
        assert oversized_fixed_rows(table, section=section) == [], f"表格{position} 横版超高"


# --------------------------------------------------------------------------- #
# 5. 构建器在生成期就套好版面
# --------------------------------------------------------------------------- #
def test_v2_builder_output_matches_source_page_size() -> None:
    from scripts.build_form_template_v2 import build_template_v2_docx

    src = _source()
    data = build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")
    doc = Document(io.BytesIO(data))
    section = doc.sections[0]
    assert round(section.page_width.inches, 2) == round(src.sections[0].page_width.inches, 2)
    assert round(section.page_height.inches, 2) == round(src.sections[0].page_height.inches, 2)
    assert round(section.left_margin.inches, 2) == round(src.sections[0].left_margin.inches, 2)


def test_v1_builder_output_matches_source_page_size() -> None:
    from scripts.build_form_templates import build_template_docx, plan

    src = _source()
    positions = next(pos for form_no, _name, pos in plan(DEFAULT_SOURCE_DOCX) if form_no == "23")
    data = build_template_docx(DEFAULT_SOURCE_DOCX, positions, "23", "新教师试讲记录")
    doc = Document(io.BytesIO(data))
    assert round(doc.sections[0].page_width.inches, 2) == round(
        src.sections[0].page_width.inches, 2
    )
    # 表 23 在横版节里：方位与尺寸都要跟着源走
    assert doc.sections[0].orientation == src.sections[0].orientation


def test_builder_output_has_no_oversized_fixed_rows() -> None:
    from scripts.build_form_template_v2 import build_template_v2_docx

    data = build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")
    doc = Document(io.BytesIO(data))
    for table in doc.tables:
        assert oversized_fixed_rows(table, section=doc.sections[0]) == []


def test_normalize_script_audits_layout() -> None:
    """`normalize_form_templates.audit_template_layout` 对合格模板返回空清单。"""
    from scripts.build_form_template_v2 import build_template_v2_docx
    from scripts.normalize_form_templates import audit_template_layout

    _source()
    data = build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")
    assert audit_template_layout(data, DEFAULT_SOURCE_DOCX, [0]) == []


def test_normalize_script_flags_letter_page_size() -> None:
    """把模板的 section 改回 Letter，审计必须报出来（防止回归成静默问题）。"""
    from scripts.build_form_template_v2 import build_template_v2_docx
    from scripts.normalize_form_templates import audit_template_layout

    _source()
    doc = Document(io.BytesIO(build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")))
    doc.sections[0].page_width = Inches(8.5)
    doc.sections[0].page_height = Inches(11.0)
    stream = io.BytesIO()
    doc.save(stream)

    problems = audit_template_layout(stream.getvalue(), DEFAULT_SOURCE_DOCX, [0])
    assert any("page_width" in item for item in problems)
    assert any("page_height" in item for item in problems)


# --------------------------------------------------------------------------- #
# 6. 验收脚本的 docx 层自检
# --------------------------------------------------------------------------- #
def test_forced_page_breaks_detects_hard_break() -> None:
    from scripts.verify_pdf_layouts import forced_page_breaks

    doc = Document()
    doc.add_paragraph("表1　发展史")
    broken = doc.add_paragraph("正文")
    broken.paragraph_format.page_break_before = True
    stream = io.BytesIO()
    doc.save(stream)

    assert forced_page_breaks(stream.getvalue()) == ["正文"]


def test_verify_script_flags_forced_break_in_template() -> None:
    from scripts.build_form_template_v2 import build_template_v2_docx
    from scripts.verify_pdf_layouts import docx_problems

    _source()
    doc = Document(io.BytesIO(build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")))
    doc.paragraphs[0].paragraph_format.page_break_before = True
    stream = io.BytesIO()
    doc.save(stream)

    problems = docx_problems(stream.getvalue(), DEFAULT_SOURCE_DOCX, "1", [0])
    assert any("强制分页" in item for item in problems)


def test_verify_script_accepts_good_template() -> None:
    from scripts.build_form_template_v2 import build_template_v2_docx
    from scripts.verify_pdf_layouts import docx_problems

    _source()
    data = build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")
    assert docx_problems(data, DEFAULT_SOURCE_DOCX, "1", [0]) == []
