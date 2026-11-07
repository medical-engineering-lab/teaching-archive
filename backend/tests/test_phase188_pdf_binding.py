"""Phase 188 第 5 批：doc / matrix / composite 表的 **pdf_binding** —— 填值 PDF 回到原表。

用户验收口径（裁决原文要点）：

1. 用真实非空内容填充后，`fill_template_by_bindings` 必须返回成功；
2. 不得静默回退合成版；
3. 生成的 PDF 必须保留原表标题、表格边框、表头、字体和内容位置；
4. 每张表至少一条「有内容填值 PDF」测试，不只测空白预览；
5. 确实无法绑定的表要单独列出（本轮 9 张全部绑定成功，无豁免）。

范围：1×1 框 `38/40/78/42/43` + 矩阵 `11/19` + 单元格清单 `79-1/79-2`。
PDF 层的像素级验收在 `scripts/verify_pdf_layouts.py --pdf`（需 LibreOffice）；
这里在 **docx 层**钉死同一件事 —— 交付的 DOCX 就是「原模板 + 格子里的正文」，
LibreOffice 只做 docx→pdf 转换，不再改版式。
"""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from docx import Document
from docx.oxml.ns import qn

from app.models.form import ArchiveFormField
from app.services import docx_font, form_pdf_service
from app.services.form_field_layout import (
    FIELD_BINDINGS,
    MODE_MATRIX,
    MODE_REPLACE,
    TEXT_BOX_BINDING,
    field_bindings,
)
from scripts.audit_form_fields import audit
from scripts.build_form_templates import build_template_docx, plan
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX
from scripts.seed_forms import SEED_FORM_FIELDS, form_type_for

#: 用户点名的 9 张表（裁决顺序：先 1×1 框，再矩阵类）
BOX_FORMS = ("38", "40", "78", "42", "43")
MATRIX_FORMS = ("11", "19")
CELL_FORMS = ("79-1", "79-2")
BATCH5_FORMS = (*BOX_FORMS, *MATRIX_FORMS, *CELL_FORMS)

NOW = datetime(2026, 10, 22, 10, 0, 0)
META = {"year_label": "2026-2027", "term_label": "全学年", "responsible": "张三"}

#: 1×1 框里源文件自带的提示语 —— 填值后必须被 `replace_cell_content` 清掉
BOX_HINTS = {"38": "制度、措施", "40": "制度、措施", "78": "思路、目标、措施"}


@pytest.fixture(scope="module")
def source_path():
    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip(f"权威 docx 不存在：{DEFAULT_SOURCE_DOCX}")
    return DEFAULT_SOURCE_DOCX


@pytest.fixture(scope="module")
def jobs(source_path):
    return {form_no: (name, positions) for form_no, name, positions in plan(source_path)}


@pytest.fixture(scope="module")
def templates(source_path, jobs):
    """9 张表的原表模板（与线上 build 流程同一函数）。"""
    return {
        form_no: build_template_docx(source_path, jobs[form_no][1], form_no, jobs[form_no][0])
        for form_no in BATCH5_FORMS
    }


def fields_of(form_no: str) -> list[ArchiveFormField]:
    return [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=index,
        )
        for index, spec in enumerate(SEED_FORM_FIELDS[form_no], start=1)
    ]


def filled_content(form_no: str) -> dict:
    """真实非空内容：正文带可识别标记，矩阵写满基础数值格。"""
    content: dict = {}
    cells: dict = {}
    for spec in SEED_FORM_FIELDS[form_no]:
        options = spec.get("options") or {}
        if spec["field_type"] == "matrix":
            for row_name in options.get("rows") or []:
                for column_name in options.get("columns") or []:
                    if "合计" in column_name or "%" in column_name:
                        continue
                    cells[f"{row_name}__{column_name}"] = "12"
        else:
            content[spec["key"]] = f"〈{spec['label']}〉第一行\n第二行"
    if cells:
        content["cells"] = cells
    return content


def build_filled(jobs, templates: dict, form_no: str, content: dict) -> bytes:
    """走线上唯一出口 `build_form_docx_bytes`（含字体策略与失败回退逻辑）。"""
    name, _positions = jobs[form_no]
    return form_pdf_service.build_form_docx_bytes(
        form_no=form_no,
        form_name=name,
        form_type=form_type_for(form_no),
        fields=fields_of(form_no),
        content=content,
        meta=META,
        generated_at=NOW,
        template_bytes=templates[form_no],
    )


def top_level_paragraphs(data: bytes) -> list[str]:
    """表格**外**的段落文字（body 顶层 w:p）—— 填充不碰它们，合成版必然不同。"""
    doc = Document(io.BytesIO(data))
    texts: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            texts.append("".join(node.text or "" for node in child.iter(qn("w:t"))))
    return texts


def table_shapes(data: bytes) -> list[tuple[int, int]]:
    doc = Document(io.BytesIO(data))
    return [(len(table.rows), len(table.columns)) for table in doc.tables]


def has_borders(data: bytes) -> list[bool]:
    doc = Document(io.BytesIO(data))
    return [
        table._tbl.tblPr.find(qn("w:tblBorders")) is not None  # noqa: SLF001
        for table in doc.tables
    ]


# --------------------------------------------------------------------------- #
# 一、绑定真源
# --------------------------------------------------------------------------- #
def test_binding_truth_source_covers_the_nine_forms() -> None:
    """9 张表的绑定逐张钉死（坐标来自源 docx 实测，见 FIELD_BINDINGS 注释）。"""
    box = {"table_index": 0, "row": 0, "column": 0, "mode": MODE_REPLACE}
    assert field_bindings("38") == {"c1": TEXT_BOX_BINDING}
    for form_no in ("40", "78"):
        assert field_bindings(form_no) == {"content_text": TEXT_BOX_BINDING}
    for form_no, key in (("42", "record"), ("43", "summary")):
        assert field_bindings(form_no) == {key: box}
    assert field_bindings("11") == {
        "stats": {
            "table_index": 0,
            "row": 2,
            "column": 1,
            "mode": MODE_MATRIX,
            "columns": [1, 2, 4, 6],
        }
    }
    assert field_bindings("19") == {
        "stats_persons": {"table_index": 0, "row": 2, "column": 1, "mode": MODE_MATRIX},
        "stats_hours": {"table_index": 1, "row": 2, "column": 1, "mode": MODE_MATRIX},
    }
    for form_no, keys in (
        ("79-1", ("name", "leader", "period", "level", "remark")),
        ("79-2", ("name", "author", "rank", "time", "level")),
    ):
        bindings = field_bindings(form_no)
        assert tuple(bindings) == keys
        assert all(
            binding == {"table_index": 0, "row": 1, "column": column, "mode": MODE_REPLACE}
            for column, binding in enumerate(bindings.values(), start=1)
        )


def test_field_bindings_keys_exist_in_seed() -> None:
    """绑定真源里的字段 key 必须真实存在（表号/字段改名时这里先红）。"""
    for form_no, bindings in FIELD_BINDINGS.items():
        keys = {spec["key"] for spec in SEED_FORM_FIELDS[form_no]}
        assert set(bindings) <= keys, f"表{form_no} 绑定了不存在的字段：{set(bindings) - keys}"


def test_seed_fields_carry_batch5_bindings() -> None:
    """种子配置里这 9 张表每个该绑的字段都真的带上了 `pdf_binding`。"""
    for form_no in BATCH5_FORMS:
        bindings = field_bindings(form_no)
        assert bindings, f"表{form_no} 没有任何绑定"
        for spec in SEED_FORM_FIELDS[form_no]:
            binding = (spec.get("options") or {}).get("pdf_binding")
            if spec["key"] in bindings:
                assert binding == bindings[spec["key"]], f"表{form_no}.{spec['key']} 绑定不一致"
            else:
                assert binding is None, f"表{form_no}.{spec['key']} 不该有绑定"


# --------------------------------------------------------------------------- #
# 二、验收 1 + 2：真实填值 → ok=True，且交付的是模板（不是合成版）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", BATCH5_FORMS)
def test_filled_fill_returns_ok(templates, form_no) -> None:
    """验收 1：真实非空内容填充，`fill_template_by_bindings` 必须成功。"""
    doc = Document(io.BytesIO(templates[form_no]))
    result = form_pdf_service.fill_template_by_bindings(
        doc, fields=fields_of(form_no), content=filled_content(form_no)
    )
    assert result.ok, f"表{form_no} 填充失败：missing={result.missing}"
    assert result.missing == []
    assert set(result.filled_keys) == set(field_bindings(form_no))


@pytest.mark.parametrize("form_no", BATCH5_FORMS)
def test_filled_pdf_is_the_original_template(jobs, templates, form_no) -> None:
    """验收 2 + 3（结构）：交付 DOCX 的段落与表格骨架 = 原模板，合成页不存在。

    合成版会从空白 Document 重新画（标题/meta/字段一整套新段落）；
    模板填充版只改**格子里的字**，表格外的段落原样保留、只在末尾追加落款行。
    """
    template_paragraphs = top_level_paragraphs(templates[form_no])
    filled = build_filled(jobs, templates, form_no, filled_content(form_no))
    filled_paragraphs = top_level_paragraphs(filled)
    assert filled_paragraphs[: len(template_paragraphs)] == template_paragraphs, (
        f"表{form_no} 表格外段落被改动 —— 交付件不是原模板"
    )
    assert len(filled_paragraphs) == len(template_paragraphs) + 1  # 追加的落款行
    assert "填表人：张三" in filled_paragraphs[-1]
    assert table_shapes(filled) == table_shapes(templates[form_no])
    assert has_borders(filled) == has_borders(templates[form_no])


# --------------------------------------------------------------------------- #
# 三、验收 3：内容位置 / 表头 / 字体
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", BOX_FORMS)
def test_box_content_lands_in_the_single_cell(jobs, templates, form_no) -> None:
    """1×1 框：正文写进 (0,0)，框内原提示语被清掉（`replace_cell_content` 约定）。"""
    doc = Document(io.BytesIO(build_filled(jobs, templates, form_no, filled_content(form_no))))
    text = "\n".join(p.text for p in doc.tables[0].cell(0, 0).paragraphs)
    assert "第一行" in text and "第二行" in text
    hint = BOX_HINTS.get(form_no)
    if hint:
        assert hint not in text, f"表{form_no} 框内提示语没被清掉：{hint}"


def test_matrix_content_lands_in_grid_cells(jobs, templates) -> None:
    """表 11：11 个项目行 × 三档人数列落在物理列 2/4/6；合计与 % 列留待 `auto_compute`。"""
    doc = Document(io.BytesIO(build_filled(jobs, templates, "11", filled_content("11"))))
    table = doc.tables[0]
    for row in range(2, 13):
        # 合计列（1）数据模型里由 `compute_matrix_cells` 算，填写人只填基础数值
        assert table.cell(row, 1).text == "", f"r{row} 合计列不该被直填"
        assert table.cell(row, 2).text == "12", f"r{row} 50岁以上列没写进去"
        assert table.cell(row, 4).text == "12"
        assert table.cell(row, 6).text == "12"
        # 三个 % 列数据模型里没有 → 留空（保持原表外观，不发明数据）
        for column in (3, 5, 7):
            assert table.cell(row, column).text == ""
    # 表头行一个字都不能动
    assert table.cell(0, 0).text.strip() == "项目"


def test_matrix_two_tables_each_get_their_own_field(jobs, templates) -> None:
    """表 19：人数版（表 0）与学时版（表 1）各写各的，9 列密排落位正确。"""
    doc = Document(io.BytesIO(build_filled(jobs, templates, "19", filled_content("19"))))
    assert len(doc.tables) == 2
    for index, table in enumerate(doc.tables):
        # 人数列（1/3/5/7）有直填值
        for column in (1, 3, 5, 7):
            assert table.cell(2, column).text == "12", f"表{index} 列{column} 人数没写进去"
        # %（2/4/6/8）与合计（9）本次没给值 → **不覆写**：源表自带什么就留什么
        # （人数版表体首行是示例字母 A–E；学时版那几格本来就是空的）
        kept = {2: "B", 4: "D", 9: "E"} if index == 0 else {2: "", 4: "", 9: ""}
        for column, expected in kept.items():
            assert table.cell(2, column).text.strip() == expected, (
                f"表{index} 列{column} 应为 {expected!r}，实际 {table.cell(2, column).text!r}"
            )
        assert "正高职" in table.cell(0, 1).text


def test_cell_form_content_lands_in_first_data_row(jobs, templates) -> None:
    """表 79-1/79-2：5 个字段落到表体第一行的 1..5 列，序号列保持原样。"""
    for form_no in CELL_FORMS:
        doc = Document(io.BytesIO(build_filled(jobs, templates, form_no, filled_content(form_no))))
        table = doc.tables[0]
        first = [table.cell(1, column).text for column in range(6)]
        assert first[0] == "", "序号列不该被写字段内容"
        assert all("〈" in text for text in first[1:]), f"表{form_no} 数据列没落齐：{first}"
        assert table.cell(0, 1).text.strip() != "", "表头被清掉了"


@pytest.mark.parametrize("form_no", BATCH5_FORMS)
def test_filled_pdf_fonts_follow_region_policy(jobs, templates, form_no) -> None:
    """验收 3（字体）：统一出口跑完字体策略后，不允许出现约定外字体。"""
    filled = build_filled(jobs, templates, form_no, filled_content(form_no))
    assert docx_font.foreign_fonts_in_docx(filled) == []


# --------------------------------------------------------------------------- #
# 四、空白预览仍是原表（矩阵空格不覆写）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", BATCH5_FORMS)
def test_blank_preview_keeps_template(jobs, templates, form_no) -> None:
    """`content={}`（空表预览）同样交付原模板。"""
    blank = build_filled(jobs, templates, form_no, {})
    template_paragraphs = top_level_paragraphs(templates[form_no])
    assert top_level_paragraphs(blank)[: len(template_paragraphs)] == template_paragraphs
    assert table_shapes(blank) == table_shapes(templates[form_no])


def test_matrix_placeholder_letters_survive_blank_fill(jobs, templates) -> None:
    """表 19 表体首行的 A/B/C/D/E 是源表自带标记，空表预览不该把它们抹掉。"""
    doc = Document(io.BytesIO(build_filled(jobs, templates, "19", {})))
    table = doc.tables[0]
    assert table.cell(2, 1).text.strip() == "A"
    assert table.cell(2, 2).text.strip() == "B"
    assert table.cell(2, 3).text.strip() == "C"
    assert table.cell(2, 4).text.strip() == "D"
    assert table.cell(2, 9).text.strip() == "E"


# --------------------------------------------------------------------------- #
# 五、验收 5：审计口径 —— 不再有任何 no_binding 警告
# --------------------------------------------------------------------------- #
def test_audit_reports_no_missing_bindings(source_path) -> None:
    """「非行式表且源表有表格但没绑定」的 WARN 应清零（此前正好是这 8 张）。

    Phase 208：ERROR 必须为 0（新增了「replace 绑定覆盖表头」这条 ERROR 规则）；
    WARN 允许保留 —— 现在是表 23/24 的「等共　人」与表 28 的「记录人：」这两类
    **正文格内既有文字会被清掉**的历史行为（见 `audit_form_fields._overwrite_finding`），
    不属于本轮范围，等专门一轮再改（改法要动 v2 模板，不是改配置）。
    """
    findings = audit(source=source_path)
    assert [item for item in findings if item.level == "ERROR"] == []
    assert {item.code for item in findings if item.level == "WARN"} <= {"binding_clears_text"}
