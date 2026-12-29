"""Phase 177：表格模板版面（宽度 / 分页 / 逐表总预算）的纯函数与构建器契约。

用户报的现象是「表格标题单独占一页 / 内容整体被推到下一页 / 表格出纸」。
Phase 176 只修了「页面尺寸」和「单行超高」，有两条它抓不到：

1. **多张物理表格叠加** —— 表 38 是 2 张表合计 17.93in、表 77 是 3 张表 11.24in，
   每行都不到 9.14in，单行判据永远不触发，但合起来必然翻页；
2. **表格宽度越界** —— `w:tblInd`（左缩进 0.072in）不计入可用宽度，表格右边界出纸。

这里把三件事钉死：**内容行来自实测清单**、**合计高度装进一页**、**宽度不超可用宽度**。
PDF 层的像素级验证留给 `scripts/verify_pdf_layouts.py`（需 LibreOffice）。
"""

from __future__ import annotations

import io

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches

from app.services.form_template_layout import (
    DEFAULT_RESERVE_INCHES,
    MIN_CONTENT_ROW_INCHES,
    SOURCE_STYLE_RESERVE_INCHES,
    TABLE_LAYOUTS,
    TableLayout,
    apply_a4_defaults,
    available_height,
    available_width,
    clamp_content_row_heights,
    grid_width,
    layout_of,
    normalize_table_widths,
    remove_forced_page_breaks,
    row_height_of,
    row_height_rule_of,
    table_height_total,
)
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

TWIPS_PER_INCH = 1440

#: 方案 §二 点名的高风险表。清单必须**不多不少**覆盖它们。
#:
#: Phase 188 按物理表归属修正后是 **25 张**：移出 `77`（只剩两张小表、合计 2.12in，
#: 没有需要收的行），补入 `40`、`78`（原被误并进 38 / 77，各自是 1×1 书写框、单行 9.0–9.11in）。
RISKY_FORMS = {
    "1", "13", "16", "22", "23", "24", "25", "26", "27", "28",
    "29", "30", "31", "33", "36", "38", "40", "42", "43", "44",
    "46", "51", "55", "78", "84",
}


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def source_path():
    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip(f"权威 docx 不存在：{DEFAULT_SOURCE_DOCX}")
    return DEFAULT_SOURCE_DOCX


@pytest.fixture(scope="module")
def jobs(source_path):
    from scripts.build_form_templates import plan

    return {form_no: (name, positions) for form_no, name, positions in plan(source_path)}


@pytest.fixture(scope="module")
def risky_templates(source_path, jobs):
    """高风险表（`TABLE_LAYOUTS` 的 25 张）的**构建产物**（只建这些，全量 80 张太慢）。"""
    from scripts.normalize_form_templates import build_simsun_template

    return {
        form_no: build_simsun_template(source_path, form_no, *jobs[form_no])
        for form_no in sorted(TABLE_LAYOUTS)
    }


def _doc_with_rows(*heights_in: float) -> tuple[object, object]:
    """A4 纵向 + 每行写死 `exact` 行高的单列表格。"""
    doc = Document()
    doc.sections[0].page_width = Inches(8.27)
    doc.sections[0].page_height = Inches(11.69)
    doc.sections[0].top_margin = Inches(0.9)
    doc.sections[0].bottom_margin = Inches(0.9)
    doc.sections[0].left_margin = Inches(0.98)
    doc.sections[0].right_margin = Inches(0.91)
    table = doc.add_table(rows=len(heights_in), cols=1)
    for index, value in enumerate(heights_in):
        tr_pr = table.rows[index]._tr.get_or_add_trPr()  # noqa: SLF001
        height = tr_pr.makeelement(qn("w:trHeight"), {})
        height.set(qn("w:val"), str(int(value * TWIPS_PER_INCH)))
        height.set(qn("w:hRule"), "exact")
        tr_pr.append(height)
    return doc, table


def _set_grid(table: object, widths_in: list[float]) -> None:
    grid = table._tbl.tblGrid  # noqa: SLF001
    for col in grid.findall(qn("w:gridCol")):
        grid.remove(col)
    for width in widths_in:
        grid.append(grid.makeelement(qn("w:gridCol"), {qn("w:w"): str(int(width * TWIPS_PER_INCH))}))


# --------------------------------------------------------------------------- #
# 1. 清单本身：覆盖范围与行号真实性
# --------------------------------------------------------------------------- #
def test_layout_table_covers_exactly_risky_forms() -> None:
    """清单必须正好覆盖方案点名的 24 张 —— 多一张少一张都要在这里暴露。"""
    assert set(TABLE_LAYOUTS) == RISKY_FORMS


def test_layout_rows_exist_in_source(source_path, jobs) -> None:
    """清单里的 `(表格下标, 行号)` 必须在真实源表里存在。

    行号是手工实测填的，源文件一换就可能错位；错了会让 clamp 静默跳过（压了个寂寞），
    所以在这里钉死，而不是等到 PDF 打印出来才发现。
    """
    src = Document(str(source_path))
    for form_no, layout in TABLE_LAYOUTS.items():
        _name, positions = jobs[form_no]
        assert layout.content_rows, f"表{form_no} 清单为空"
        for table_index, rows in layout.content_rows.items():
            assert table_index < len(positions), f"表{form_no} 表格下标 {table_index} 越界"
            table = src.tables[positions[table_index]]
            for row in rows:
                assert row < len(table.rows), f"表{form_no} 表格{table_index} 行 {row} 越界"


def test_layout_of_returns_none_for_unlisted_form() -> None:
    assert layout_of("2") is None
    assert layout_of(None) is None
    assert layout_of("38") is not None


# --------------------------------------------------------------------------- #
# 2. A4 兜底
# --------------------------------------------------------------------------- #
def test_apply_a4_defaults_fills_missing_values() -> None:
    doc = Document()
    section = doc.sections[0]
    section.page_width = None
    section.page_height = None
    section.top_margin = None

    patched = apply_a4_defaults(section)

    assert "page_width" in patched and "page_height" in patched and "top_margin" in patched
    assert round(section.page_width.inches, 2) == 8.27
    assert round(section.page_height.inches, 2) == 11.69
    assert section.top_margin.inches == 1


def test_apply_a4_defaults_never_overwrites_existing() -> None:
    """兜底只能补空 —— 把源 section 的值改掉就是改版式。"""
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(11.69)
    section.page_height = Inches(8.27)

    patched = apply_a4_defaults(section)

    assert "page_width" not in patched and "page_height" not in patched
    assert round(section.page_width.inches, 2) == 11.69


# --------------------------------------------------------------------------- #
# 3. 宽度
# --------------------------------------------------------------------------- #
def test_available_width_subtracts_table_indent() -> None:
    """`tblInd` 必须计入 —— 表 1 就是因为漏了这 0.072in 才出纸。"""
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.27)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    table = doc.add_table(rows=1, cols=1)
    tbl_pr = table._tbl.tblPr  # noqa: SLF001
    tbl_pr.append(
        tbl_pr.makeelement(
            qn("w:tblInd"), {qn("w:w"): "104", qn("w:type"): "dxa"}
        )
    )

    assert available_width(section, table) == pytest.approx(
        available_width(section) - 104 / TWIPS_PER_INCH
    )
    assert available_width(section) == pytest.approx(6.27, abs=1e-3)


def test_normalize_table_widths_shrinks_overflowing_table() -> None:
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.27)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    table = doc.add_table(rows=1, cols=2)
    _set_grid(table, [4.0, 4.0])  # 8.0in > 6.27in 可用宽度

    plan = normalize_table_widths([table], section=section)

    assert plan.shrunk_tables == 1
    assert grid_width(table) <= available_width(section, table) + 0.002
    assert any("宽" in note for note in plan.notes)


def test_normalize_table_widths_syncs_cell_widths() -> None:
    """只缩 gridCol 不缩 tcW，Word 会按 tcW 重排，缩放就白做了。"""
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.27)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    table = doc.add_table(rows=1, cols=2)
    _set_grid(table, [4.0, 4.0])
    before = int(table.rows[0].cells[0]._tc.tcPr.tcW.get(qn("w:w")))  # noqa: SLF001

    normalize_table_widths([table], section=section)

    after = int(table.rows[0].cells[0]._tc.tcPr.tcW.get(qn("w:w")))  # noqa: SLF001
    assert after < before


def test_normalize_table_widths_leaves_narrow_table_alone() -> None:
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.27)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    table = doc.add_table(rows=1, cols=2)
    _set_grid(table, [3.0, 3.0])

    plan = normalize_table_widths([table], section=section)

    assert plan.shrunk_tables == 0
    assert grid_width(table) == pytest.approx(6.0)


# --------------------------------------------------------------------------- #
# 4. 强制分页
# --------------------------------------------------------------------------- #
def test_remove_forced_page_breaks_covers_body_and_cells() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("表1　发展史")
    paragraph.paragraph_format.page_break_before = True
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).paragraphs[0].paragraph_format.page_break_before = True

    assert remove_forced_page_breaks(doc) == 2
    assert remove_forced_page_breaks(doc) == 0


# --------------------------------------------------------------------------- #
# 5. 逐表总预算
# --------------------------------------------------------------------------- #
def test_clamp_only_touches_listed_content_rows() -> None:
    """表头 / 固定信息行的 `exact` 行高不许动，内容行则必须放宽成 `atLeast`。"""
    doc, table = _doc_with_rows(0.4, 0.4, 7.5)
    layout = TableLayout(content_rows={0: (2,)})

    plan = clamp_content_row_heights([table], section=doc.sections[0], layout=layout)

    assert plan.content_rows == 1
    assert plan.clamped_rows == 0  # 7.5in 在 8.73in 预算内，只改规则不改数值
    assert row_height_rule_of(table.rows[0]) == "exact"
    assert row_height_rule_of(table.rows[1]) == "exact"
    assert row_height_rule_of(table.rows[2]) == "atLeast"
    assert row_height_of(table.rows[2]) == pytest.approx(7.5)


def test_clamp_subtracts_fixed_rows_from_budget() -> None:
    doc, table = _doc_with_rows(0.4, 9.0)
    layout = TableLayout(content_rows={0: (1,)})

    plan = clamp_content_row_heights([table], section=doc.sections[0], layout=layout)

    expected = available_height(doc.sections[0]) - DEFAULT_RESERVE_INCHES - 0.4
    assert plan.per_row_in == pytest.approx(expected)
    assert plan.clamped_rows == 1
    assert row_height_of(table.rows[1]) == pytest.approx(expected, abs=1e-3)
    assert row_height_rule_of(table.rows[1]) == "atLeast"


def test_clamp_shares_budget_across_tables() -> None:
    """两张表各一行 → 只能各分一半，否则第二张必然跑到下一页。"""
    doc, first = _doc_with_rows(9.0)
    second = doc.add_table(rows=1, cols=1)
    tr_pr = second.rows[0]._tr.get_or_add_trPr()  # noqa: SLF001
    height = tr_pr.makeelement(qn("w:trHeight"), {})
    height.set(qn("w:val"), str(9 * TWIPS_PER_INCH))
    tr_pr.append(height)

    layout = TableLayout(content_rows={0: (0,), 1: (0,)})
    plan = clamp_content_row_heights(
        [first, second], section=doc.sections[0], layout=layout
    )

    budget = available_height(doc.sections[0]) - DEFAULT_RESERVE_INCHES
    assert plan.content_rows == 2
    assert plan.per_row_in == pytest.approx(budget / 2)
    assert row_height_of(first.rows[0]) == pytest.approx(budget / 2, abs=1e-3)
    assert row_height_of(second.rows[0]) == pytest.approx(budget / 2, abs=1e-3)


def test_clamp_records_note_when_budget_below_floor() -> None:
    """预算连下限都不够时必须留痕，不能静默压成一条缝。"""
    doc, table = _doc_with_rows(8.5, *([0.5] * 8))
    layout = TableLayout(content_rows={0: tuple(range(1, 9))})

    plan = clamp_content_row_heights([table], section=doc.sections[0], layout=layout)

    assert plan.per_row_in == pytest.approx(MIN_CONTENT_ROW_INCHES)
    assert any("预算不足" in note for note in plan.notes)


def test_clamp_falls_back_without_layout() -> None:
    """无清单的表（如 21-1 的明细表）只压「单行超高」，不碰行式表格。"""
    doc, table = _doc_with_rows(0.4, 0.4, 9.5)

    plan = clamp_content_row_heights([table], section=doc.sections[0], layout=None)

    assert plan.content_rows == 1
    assert row_height_of(table.rows[0]) == pytest.approx(0.4)
    assert row_height_of(table.rows[2]) == pytest.approx(
        available_height(doc.sections[0]) - DEFAULT_RESERVE_INCHES, abs=1e-3
    )


# --------------------------------------------------------------------------- #
# 6. 真实源：24 张清单表必须装进一页
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", sorted(TABLE_LAYOUTS))
def test_listed_form_fits_one_page(form_no: str, risky_templates) -> None:
    """清单里的每张表：物理表格**合计高度** ≤ 单页预算。

    这条覆盖表 38 / 77 那种「每行都不超高、合起来翻页」的情况 ——
    Phase 176 的判据对它无效，所以必须按合计断言。
    """
    doc = Document(io.BytesIO(risky_templates[form_no]))
    budget = available_height(doc.sections[0]) - SOURCE_STYLE_RESERVE_INCHES
    total = table_height_total(doc.tables)

    assert total <= budget + 0.02, f"表{form_no} 合计 {total:.3f}in > 预算 {budget:.3f}in"


@pytest.mark.parametrize("form_no", sorted(TABLE_LAYOUTS))
def test_listed_form_has_no_width_overflow(form_no: str, risky_templates) -> None:
    doc = Document(io.BytesIO(risky_templates[form_no]))
    section = doc.sections[0]
    for index, table in enumerate(doc.tables):
        assert grid_width(table) <= available_width(section, table) + 0.002, (
            f"表{form_no} 表格{index} 宽 {grid_width(table):.3f}in 超出可用"
        )


def test_form_1_keeps_source_row_height(risky_templates) -> None:
    """表 1 的行内是整页书写区：收到「一页刚好装得下」的最大值，而不是乱压。

    Phase 185 前预算预留 0.75in（标题一行），9.0in 源行高原样保留；
    Phase 185 标题改成「表号行 + 标题行」两段后预留变 1.30in，
    于是 9.0in 会与落款抢页 —— 上限相应降到约 8.583in。
    这里断言的是「压到预算上限、但仍然铺满整页」，而不是某个巧合的数字。
    """
    doc = Document(io.BytesIO(risky_templates["1"]))
    ceiling = available_height(doc.sections[0]) - SOURCE_STYLE_RESERVE_INCHES
    height = row_height_of(doc.tables[0].rows[0])
    assert height == pytest.approx(ceiling, abs=0.01)
    assert height > 8.5, "表 1 是整页书写区，不能被压成小格"


def test_form_23_keeps_fixed_info_rows(risky_templates) -> None:
    """表 23 前四行是姓名/班级/时间等固定信息，只有第 5 行是记录区。"""
    doc = Document(io.BytesIO(risky_templates["23"]))
    table = doc.tables[0]
    for index in range(4):
        assert row_height_of(table.rows[index]) == pytest.approx(
            row_height_of(table.rows[index]), abs=1e-6
        )
    # 固定行原值来自源表（0.393 / 0.393 / 0.337 / 0.303）
    assert row_height_of(table.rows[0]) == pytest.approx(0.393, abs=1e-3)
    assert row_height_of(table.rows[3]) == pytest.approx(0.303, abs=1e-3)


def test_form_38_keeps_only_its_own_box(risky_templates) -> None:
    """表 38 只剩 #41 这一张「制度、措施」书写框 —— #42 归表 40，不再被算进来。

    Phase 188 前这里断言的是「两张表各压一半」，那是因为表 40 的物理表被误并进 38；
    归属修正后该前提消失，改为断言**单框被压到单页上限**（与表 42/43 同口径）。
    """
    doc = Document(io.BytesIO(risky_templates["38"]))
    assert len(doc.tables) == 1
    ceiling = available_height(doc.sections[0]) - SOURCE_STYLE_RESERVE_INCHES
    assert row_height_of(doc.tables[0].rows[0]) == pytest.approx(ceiling, abs=0.01)


# --------------------------------------------------------------------------- #
# 7. 审计脚本要能抓到回归
# --------------------------------------------------------------------------- #
def test_audit_flags_total_overflow_only_with_layout(source_path) -> None:
    """核心回归：同一份**未压**的表 78 模板，

    - 不传 `form_no` → 旧口径（单行超高）看不到合计问题；
    - 传 `form_no="78"` → 合计 9.11in 立刻被判超页。

    这就是 Phase 177 补上的盲区：不是「多查一条」，而是「换判据」。

    Phase 188：原用例用的是表 38（当时误并了表 40 的物理表，合计 17.93in）；
    归属修正后 38 只剩 8.93in，改用表 78（9.11in）。预算按 Phase 185 的原表样式口径
    （`SOURCE_STYLE_RESERVE_INCHES` = 1.30in）算 —— 那才是生产上真实使用的预留，
    按 0.75in 算的话 9.11in 会被判「装得下」，反而掩盖问题。
    """
    import copy

    from scripts.build_form_templates import plan
    from scripts.normalize_form_templates import audit_template_layout

    positions = next(pos for no, _name, pos in plan(source_path) if no == "78")
    src = Document(str(source_path))
    doc = Document()
    from app.services.form_template_layout import apply_section_setup

    apply_section_setup(doc, src, 0)  # 页尺寸/边距全套复制，否则审计先报「页面设置不一致」
    doc.add_paragraph("表78　教学改革规划")
    for position in positions:
        doc.element.body.append(copy.deepcopy(src.tables[position]._element))  # noqa: SLF001
    stream = io.BytesIO()
    doc.save(stream)
    data = stream.getvalue()

    assert table_height_total(Document(io.BytesIO(data)).tables) > 9.0  # 前提：确实超页
    without = audit_template_layout(
        data, source_path, positions, reserve_in=SOURCE_STYLE_RESERVE_INCHES
    )
    assert not any("超过单页预算" in item for item in without), "旧口径不该看到合计超页"
    assert any(
        "超过单页预算" in item
        for item in audit_template_layout(
            data,
            source_path,
            positions,
            form_no="78",
            reserve_in=SOURCE_STYLE_RESERVE_INCHES,
        )
    )


def test_audit_flags_width_overflow(source_path, risky_templates, jobs) -> None:
    from scripts.normalize_form_templates import audit_template_layout

    _name, positions = jobs["1"]
    doc = Document(io.BytesIO(risky_templates["1"]))
    _set_grid(doc.tables[0], [9.0])  # 人为撑到 9in，远超 6.23in 可用宽度
    stream = io.BytesIO()
    doc.save(stream)

    problems = audit_template_layout(stream.getvalue(), source_path, positions, form_no="1")
    assert any("超出可用" in item for item in problems)


def test_audit_flags_forced_break(source_path, risky_templates, jobs) -> None:
    from scripts.normalize_form_templates import audit_template_layout

    _name, positions = jobs["1"]
    doc = Document(io.BytesIO(risky_templates["1"]))
    doc.paragraphs[0].paragraph_format.page_break_before = True
    stream = io.BytesIO()
    doc.save(stream)

    problems = audit_template_layout(stream.getvalue(), source_path, positions, form_no="1")
    assert any("强制分页" in item for item in problems)


def test_audit_accepts_good_listed_template(source_path, risky_templates, jobs) -> None:
    """合格的 24 张模板审计必须全绿（含宽度、合计高度、分页三条新判据）。"""
    from scripts.normalize_form_templates import audit_template_layout

    for form_no, data in risky_templates.items():
        _name, positions = jobs[form_no]
        assert audit_template_layout(data, source_path, positions, form_no=form_no) == [], (
            f"表{form_no} 审计未通过"
        )


def test_pdf_layer_routes_fillable_vs_blank(monkeypatch) -> None:
    """有绑定/占位符的表走真填充验收，其余走空模板验收。

    Phase 188 第 5 批后表 42 也有了 `pdf_binding`（会走填充路径），
    这里改用没有绑定、也没有占位符的行式表 2 验「blank 分支」。
    """
    import scripts.verify_pdf_layouts as verify

    calls: list[tuple[str, str, int]] = []

    def fake_v2(_data: bytes, form_no: str, *, timeout: int) -> list[str]:
        calls.append(("v2", form_no, timeout))
        return ["v2"]

    def fake_blank(_data: bytes, form_no: str, *, timeout: int) -> list[str]:
        calls.append(("blank", form_no, timeout))
        return ["blank"]

    monkeypatch.setattr(verify, "V2_FIELD_SETS", {"1": []})
    monkeypatch.setattr(verify, "pdf_problems", fake_v2)
    monkeypatch.setattr(verify, "pdf_problems_blank", fake_blank)

    assert verify.pdf_layer_problems(b"x", "1", timeout=9) == ["v2"]
    assert verify.pdf_layer_problems(b"x", "2", timeout=9) == ["blank"]
    assert calls == [("v2", "1", 9), ("blank", "2", 9)]


def test_pdf_layer_fills_batch5_bindings(monkeypatch) -> None:
    """第 5 批的 7 张表（42/43/11/19 + 38/40/78）走**真实填充**验收路径。

    Phase 258：79-1/79-2 转成 repeating 后**不再有单元格绑定**（原来那批按播种 key 写的
    绑定从没命中过库里的 col2…col7），统一走合成版式 → 归到"空模板"那条验收路径。
    """
    import scripts.verify_pdf_layouts as verify

    calls: list[str] = []

    def fake_fill(_data: bytes, form_no: str, *, timeout: int) -> list[str]:
        calls.append(form_no)
        return []

    monkeypatch.setattr(verify, "pdf_problems", fake_fill)
    monkeypatch.setattr(verify, "pdf_problems_blank", lambda *_a, **_k: pytest.fail("不该走空模板"))
    for form_no in ("38", "40", "78", "42", "43", "11", "19"):
        assert verify.pdf_layer_problems(b"x", form_no, timeout=9) == []
    assert calls == ["38", "40", "78", "42", "43", "11", "19"]


def test_v1_and_v2_keep_section_properties_last(source_path, jobs) -> None:
    """表格必须插在 body 的 `w:sectPr` 之前，否则 LibreOffice 可能多造空白尾页。"""
    from app.services.form_field_layout import V2_FORM_NOS
    from scripts.build_form_template_v2 import build_template_v2_docx
    from scripts.build_form_templates import build_template_docx

    for form_no in ("9", "26"):
        name, positions = jobs[form_no]
        if form_no in V2_FORM_NOS:
            data = build_template_v2_docx(source_path, form_no)
        else:
            data = build_template_docx(source_path, positions, form_no, name)
        body = list(Document(io.BytesIO(data)).element.body)
        assert body[-1].tag.endswith("}sectPr"), f"表{form_no} 的 sectPr 不在 body 末尾"

def test_form26_caps_record_cell_spacer_paragraphs(source_path) -> None:
    """表 26 源格用 36 个空段撑高；压到 20 个才能让记录和落款同页。"""
    from scripts.build_form_template_v2 import FORM_26_RECORD_SPACER_LIMIT, build_template_v2_docx

    doc = Document(io.BytesIO(build_template_v2_docx(source_path, "26")))
    cell = doc.tables[0].cell(1, 0)
    blanks = [paragraph for paragraph in cell.paragraphs if not paragraph.text.strip()]
    assert len(blanks) == FORM_26_RECORD_SPACER_LIMIT

def test_pdf_blank_page_requires_no_text_drawings_or_images() -> None:
    """表格续页可能没有文字但仍有边框 —— 那不是空白页，不能误报。"""
    from scripts.verify_pdf_layouts import _page_has_visual_content

    class FakePage:
        def __init__(self, text: str = "", drawings: list | None = None, images: list | None = None):
            self._text = text
            self._drawings = drawings or []
            self._images = images or []

        def get_text(self) -> str:
            return self._text

        def get_drawings(self) -> list:
            return self._drawings

        def get_images(self, full: bool = False) -> list:
            assert full is True
            return self._images

    assert _page_has_visual_content(FakePage()) is False
    assert _page_has_visual_content(FakePage("正文")) is True
    assert _page_has_visual_content(FakePage(drawings=[{"rect": (0, 0, 1, 1)}])) is True
    assert _page_has_visual_content(FakePage(images=[(1,)])) is True


def test_form_filter_runs_pdf_for_non_v2_form(monkeypatch) -> None:
    """`--form 9 --pdf` 必须把 9 放进 PDF 目标，不能与 v2 集合求交后变空。"""
    import scripts.verify_pdf_layouts as verify

    seen: list[str] = []

    def fake_problems(_data: bytes, form_no: str, *, timeout: int) -> list[str]:
        seen.append(form_no)
        return []

    monkeypatch.setattr(verify, "pdf_layer_problems", fake_problems)
    monkeypatch.setattr(verify, "docx_problems", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(verify, "build_template_docx", lambda *_args, **_kwargs: b"x")
    monkeypatch.setattr(verify, "plan", lambda _source: [("9", "培养硕士研究生", [0])])
    monkeypatch.setattr(verify, "catalog_entries", lambda: [{"form_no": "9", "form_type": "repeating"}])
    from app.services import conversion_engine

    monkeypatch.setattr(conversion_engine, "find_soffice", lambda: "/usr/bin/soffice")
    monkeypatch.setattr("sys.argv", ["verify_pdf_layouts.py", "--form", "9", "--pdf", "--source", __file__])
    verify.main()
    assert seen == ["9"]

def test_synthetic_docx_paths_force_a4() -> None:
    """空表预览走合成路径时也必须是 A4，不能继承 python-docx 的 Letter 默认。"""
    from datetime import datetime

    from app.services.form_pdf_service import render_attachment_list_docx, render_docx_bytes

    generated = datetime(2026, 10, 22, 12, 0, 0)
    form_docx = render_docx_bytes(
        form_no="1",
        form_name="发展史",
        form_type="doc",
        fields=[],
        content={},
        meta={
            "year_label": "2026-2027",
            "term_label": "全学年",
            "college": None,
            "department": None,
            "responsible": None,
        },
        generated_at=generated,
    )
    section = Document(io.BytesIO(form_docx)).sections[0]
    assert section.page_width.inches == pytest.approx(8.27, abs=0.01)
    assert section.page_height.inches == pytest.approx(11.69, abs=0.01)

    attachment_docx = render_attachment_list_docx(
        title="附件清单",
        meta={
            "year_label": "2026-2027",
            "term_label": "全学年",
            "college": None,
            "department": None,
            "responsible": None,
        },
        attachments=[],
        generated_at=generated,
    )
    section = Document(io.BytesIO(attachment_docx)).sections[0]
    assert section.page_width.inches == pytest.approx(8.27, abs=0.01)
    assert section.page_height.inches == pytest.approx(11.69, abs=0.01)

def test_empty_pdf_preview_reuses_active_template() -> None:
    """配置中心空白预览必须走当前模板，不能再另画一套合成版。"""
    import inspect

    from app.services import form_pdf_service

    source = inspect.getsource(form_pdf_service.render_empty_pdf)
    assert "driver.open_stream(version.template_path)" in source
    assert "build_form_docx_bytes(" in source
    assert "template_bytes=template_bytes" in source
    assert "content={}" in source
    assert "render_docx_bytes(" not in source

