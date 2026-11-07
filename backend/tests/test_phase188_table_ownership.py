"""Phase 188：原表模板整改 —— **物理表归属**与 **80 张模板**的守卫测试。

背景（用户验收口径）：原文件里有 82 张物理表格，但旧解析把三张表并进了前一张 ——
`21-2`→`21-1`、`40`→`38`、`78`→`77`，于是模板库有 77 份、导出 PDF 里两张表挤在一个文件。
本轮把「谁是哪张表」写成可执行的真源（`SOURCE_TABLE_BINDINGS`），并强制：

```text
82 张物理表  →  80 个表号（各 1 张；19 与 77 各 2 张）  →  80 份模板
81 个目录项  =  80（有物理表）  +  1（39：附件型逻辑表，走合成版式）
```

这里钉死三件事：**归属唯一**、**模板范围 = 80**、**拆出来的三张表各自独立成模板**。
PDF 层的像素级验收留给 `scripts/verify_pdf_layouts.py`（需 LibreOffice）。
"""

from __future__ import annotations

import io

import pytest
from docx import Document

from app.services import docx_font
from app.services.form_template_layout import (
    SOURCE_STYLE_RESERVE_INCHES,
    available_height,
    layout_of,
    row_height_of,
)
from scripts import form_docx_source
from scripts.build_form_templates import plan
from scripts.form_docx_source import (
    DEFAULT_SOURCE_DOCX,
    LOGICAL_ONLY_FORMS,
    NO_TABLE_FORM_NOS,
    SOURCE_TABLE_BINDINGS,
    SOURCE_TABLE_EXCLUSIONS,
    build_positions,
    physical_positions,
    validate_physical_ownership,
)
from scripts.source_template_style import TITLE_ANOMALIES
from scripts.source_template_styles_generated import SOURCE_STYLES

#: 用户人工核对后给出的**强制映射**（方案开头的「已确认的物理表对应关系」）
CONFIRMED: dict[str, tuple[int, ...]] = {
    "21-1": (24,),
    "21-2": (25,),
    "38": (41,),
    "40": (42,),
    "77": (70, 71),
    "78": (72,),
}

#: 被拆出来的三张表（源文件表号写坏，靠 TITLE_ANOMALIES 定位）
MIGRATED = ("21-2", "40", "78")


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
    """只建本次受影响的 6 张（21-1/21-2/38/40/77/78），避免每条用例重复构建。"""
    from scripts.normalize_form_templates import build_simsun_template

    return {
        form_no: build_simsun_template(source_path, form_no, *jobs[form_no])
        for form_no in ("21-1", "21-2", "38", "40", "77", "78")
    }


# --------------------------------------------------------------------------- #
# 一、归属真源：强制映射 + 唯一性
# --------------------------------------------------------------------------- #
def test_confirmed_mapping_is_enforced(source_path) -> None:
    """方案里人工核对的 6 组映射必须逐一对上（这是本轮整改的前提）。"""
    positions = physical_positions(source_path)
    for form_no, expected in CONFIRMED.items():
        assert tuple(positions[form_no]) == expected, f"表{form_no} 归属错了：{positions[form_no]}"


def test_bindings_and_exclusions_are_symmetric() -> None:
    """「归给谁」与「从谁那里摘掉」必须成对出现，否则一张表会进两个模板。"""
    assert set(SOURCE_TABLE_BINDINGS) == set(MIGRATED)
    for form_no, (pos,) in SOURCE_TABLE_BINDINGS.items():
        assert SOURCE_TABLE_EXCLUSIONS[pos] == {
            "21-2": "21-1",
            "40": "38",
            "78": "77",
        }[form_no]


def test_migrated_tables_dropped_from_hosts(source_path) -> None:
    """21-1 / 38 / 77 不能再带着下一张表（旧 bug 的直接反例）。"""
    raw = build_positions(source_path)
    for pos, host in SOURCE_TABLE_EXCLUSIONS.items():
        assert pos not in raw[host], f"物理表 {pos} 仍留在表{host} 里"


def test_every_physical_table_owned_exactly_once(source_path) -> None:
    """82 张物理表每张恰好归属一次：既不漏（模板缺表）也不重（模板夹带）。"""
    report = validate_physical_ownership(source_path)
    assert report.ok, report.problems
    assert report.total_tables == 82
    assert report.assigned == 82
    assert report.unassigned == ()
    assert report.duplicated == ()
    assert "82 张物理表 → 80 个表号" in report.describe()


def test_ownership_gate_catches_the_original_bug(source_path, monkeypatch) -> None:
    """把「摘除」拿掉，就复现旧 bug（一张表同时归两个表号）—— 校验必须报红。

    这条不是测实现细节，而是证明**闸门真的会响**：整改前的状态正是 `duplicated` 非空。
    """
    monkeypatch.setattr(form_docx_source, "SOURCE_TABLE_EXCLUSIONS", {})
    report = form_docx_source.validate_physical_ownership(source_path)
    assert not report.ok
    assert report.duplicated, "同一张物理表被两个表号归属时必须被标为 duplicated"
    assert any("被多个表号归属" in item for item in report.problems)


def test_only_39_is_logical_only(source_path) -> None:
    """81 个目录项里只有 39 没有独立物理表，且必须写明原因。"""
    assert NO_TABLE_FORM_NOS == ("39",)
    assert set(LOGICAL_ONLY_FORMS) == {"39"}
    assert LOGICAL_ONLY_FORMS["39"].strip(), "逻辑表必须写明为什么没有物理表"
    assert "39" not in physical_positions(source_path)


# --------------------------------------------------------------------------- #
# 二、模板范围：80 份、覆盖 82 张物理表
# --------------------------------------------------------------------------- #
def test_plan_covers_eighty_templates(source_path, jobs) -> None:
    assert len(jobs) == 80
    assert sum(len(positions) for _n, positions in jobs.values()) == 82
    assert "39" not in jobs
    for form_no in MIGRATED:
        assert form_no in jobs, f"表{form_no} 必须有独立模板"


def test_source_styles_match_plan(jobs) -> None:
    """源表样式清单与抽取计划必须完全同集（80 条，逐一对应）。"""
    assert len(SOURCE_STYLES) == 80
    assert set(SOURCE_STYLES) == set(jobs)
    assert "39" not in SOURCE_STYLES


def test_title_anomalies_are_documented() -> None:
    """三条异常都要写清「怎么定位」和「为什么」，且与强制映射同集。"""
    assert set(TITLE_ANOMALIES) == set(MIGRATED)
    for form_no, anomaly in TITLE_ANOMALIES.items():
        assert anomaly.reason.strip(), f"表{form_no} 异常没写原因"
        assert anomaly.label_pattern.strip()
    # 21-2 原文就写「21-2」，不替它补「表」字；40/78 的表号是系统口径（表40 / 表78）
    assert TITLE_ANOMALIES["21-2"].label_text is None
    assert SOURCE_STYLES["21-2"]["label_text"] == "21-2"
    assert SOURCE_STYLES["40"]["label_text"] == "表40"
    assert SOURCE_STYLES["78"]["label_text"] == "表78"


# --------------------------------------------------------------------------- #
# 三、产物：拆出来的三张表各自独立、标题与版面到位
# --------------------------------------------------------------------------- #
def test_migrated_forms_have_single_own_table(templates) -> None:
    """21-2 / 40 / 78 的模板里**只有自己那 1 张表**（不再夹带邻居）。"""
    for form_no in ("21-2", "40", "78"):
        doc = Document(io.BytesIO(templates[form_no]))
        assert len(doc.tables) == 1, f"表{form_no} 模板里有 {len(doc.tables)} 张表"
        assert SOURCE_STYLES[form_no]["template_tables"] == 1


def test_hosts_no_longer_include_next_form_table(jobs) -> None:
    """21-1 / 38 各 1 张、77 是 2 张 —— 模板表数与归属一一对应。"""
    assert len(jobs["21-1"][1]) == 1
    assert len(jobs["38"][1]) == 1
    assert len(jobs["77"][1]) == 2


def test_migrated_forms_carry_own_title(templates) -> None:
    """每张拆出来的表都有自己的表号段 + 标题段，且标题是原表标题。"""
    expected = {
        "21-2": "大学生创新基地科研项目一览",
        "40": "同行专家评价制度",
        "78": "教学改革规划",
    }
    for form_no, title in expected.items():
        doc = Document(io.BytesIO(templates[form_no]))
        labels = [p for p in doc.paragraphs if p.style.name == docx_font.LABEL_STYLE_NAME]
        titles = [p for p in doc.paragraphs if p.style.name == docx_font.TITLE_STYLE_NAME]
        assert len(labels) == 1 and len(titles) == 1
        assert labels[0].text.strip() == SOURCE_STYLES[form_no]["label_text"]
        assert titles[0].text.strip() == title
        # 标题必须按源表口径：楷体_GB2312 18pt 粗（21-2 是收敛过去的，见 TITLE_ANOMALIES）
        assert docx_font.audit_title_fonts(doc) == []


def test_migrated_forms_pass_docx_font_audit(templates) -> None:
    for form_no in MIGRATED:
        doc = Document(io.BytesIO(templates[form_no]))
        assert docx_font.audit_document_fonts(doc) == [], f"表{form_no} 正文字体审计未过"
        assert docx_font.foreign_fonts_in_docx(templates[form_no]) == []


def test_box_forms_are_clamped_into_one_page(templates) -> None:
    """38 / 40 / 78 都是单张 1×1 书写框：单行 9.0–9.11in，必须收进单页预算。

    修表号之前，40/78 的框被算在 38/77 名下（合计 17.9in / 11.2in），
    归属拆开后它们各自都要有自己的版面清单，否则「标题 + 大框 + 落款」会翻页。
    """
    for form_no in ("38", "40", "78"):
        assert layout_of(form_no) is not None, f"表{form_no} 缺版面清单"
        doc = Document(io.BytesIO(templates[form_no]))
        ceiling = available_height(doc.sections[0]) - SOURCE_STYLE_RESERVE_INCHES
        assert row_height_of(doc.tables[0].rows[0]) == pytest.approx(ceiling, abs=0.01)


def test_form_77_no_longer_needs_layout_clamp(templates) -> None:
    """77 只剩两张小表（合计 2.12in），不再是高风险表 —— 版面清单已移除。"""
    assert layout_of("77") is None
    doc = Document(io.BytesIO(templates["77"]))
    assert len(doc.tables) == 2
    # 源表行高原样保留（0.481 / 0.351），一个都没被动过
    assert row_height_of(doc.tables[0].rows[0]) == pytest.approx(0.481, abs=1e-3)
    assert row_height_of(doc.tables[1].rows[0]) == pytest.approx(0.351, abs=1e-3)
