"""Phase 208：表单字段与 PDF 模板一致性（表 77 / 21-2 / 55 + 全局 round-trip）。

用户验收口径（原话要点）：

1. 在线表里填了，PDF 里不能静默丢数据；
2. PDF 不能填到错误格、覆盖表头；
3. 有模板的表不得静默回退合成版（空白预览是原表、填值也得是原表）。

三张问题表的根因（坐标按源 docx 物理表实测）：

- **77**：`books`/`periodicals` 无绑定（数字全丢）；`plan` 绑到 (0,0)，而那是表头「种类」；
- **21-2**：字段 label 与真实表头对不上（`项目名称` vs `科研项目名称`），恒回退合成版；
- **55**：目录是 `repeating`，源表却是 1×1 文档框，表头匹配恒失败。

本文件在 **docx 层**钉死：模板填充成功、token 唯一落点、表头原样、历史内容形状兼容。
PDF 像素级验收仍在 `scripts/verify_pdf_layouts.py --pdf`（需 LibreOffice）。
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml.ns import qn

from app.models.form import ArchiveFormField
from app.services import form_pdf_service
from app.services.form_field_layout import (
    MODE_MATRIX,
    V2_FIELD_SETS,
    V2_FORM_NOS,
    V2_LAYOUT_OPTIONS,
    field_bindings,
    pdf_binding_of,
)
from scripts.audit_form_fields import audit
from scripts.build_form_templates import build_template_docx, plan
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX, NO_TABLE_FORM_NOS, physical_positions
from scripts.seed_forms import SEED_FORM_FIELDS, catalog_entries, form_type_for

NOW = datetime(2026, 10, 24, 10, 0, 0)
META = {"year_label": "2026-2027", "term_label": "全学年", "responsible": "张三"}
ROW_TABLE_TYPES = ("repeating", "semester_table")


# --------------------------------------------------------------------------- #
# 夹具 / 工具
# --------------------------------------------------------------------------- #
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
    """80 张表的原表模板（与线上 build 流程同一函数）。"""
    return {
        form_no: build_template_docx(source_path, positions, form_no, name)
        for form_no, (name, positions) in jobs.items()
    }


def fields_of(form_no: str, *, active: bool = False) -> list[ArchiveFormField]:
    """种子配置 → ORM 字段替身。

    `active=True` 时样板表用 v2 字段集（`form_service._active_version` 取的就是它）。
    """
    specs = V2_FIELD_SETS[form_no] if active and form_no in V2_FORM_NOS else SEED_FORM_FIELDS[form_no]
    return [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=index,
        )
        for index, spec in enumerate(specs, start=1)
    ]


def grid(data: bytes) -> list[list[list[str]]]:
    """docx → `[表][行][列]` 文字矩阵。"""
    doc = Document(io.BytesIO(data))
    return [[[cell.text.strip() for cell in row.cells] for row in table.rows] for table in doc.tables]


def top_level_paragraphs(data: bytes) -> list[str]:
    doc = Document(io.BytesIO(data))
    return [
        "".join(node.text or "" for node in child.iter(qn("w:t")))
        for child in doc.element.body.iterchildren()
        if child.tag == qn("w:p")
    ]


def build(form_no: str, templates: dict, content: dict) -> bytes:
    """走线上唯一出口（含「填不进去才回退合成版」的判定）。"""
    return form_pdf_service.build_form_docx_bytes(
        form_no=form_no,
        form_name=form_no,
        form_type=form_type_for(form_no),
        fields=fields_of(form_no, active=form_no in V2_FORM_NOS),
        content=content,
        meta=META,
        generated_at=NOW,
        template_bytes=templates[form_no],
        layout_options=V2_LAYOUT_OPTIONS.get(form_no),
    )


def token_of(key: str) -> str:
    return f"【T{key}】"


# --------------------------------------------------------------------------- #
# 一、表 77：删计划字段、两张矩阵各自落对表
# --------------------------------------------------------------------------- #
def test_form77_has_only_two_matrix_fields() -> None:
    keys = [spec["key"] for spec in SEED_FORM_FIELDS["77"]]
    assert keys == ["books", "periodicals"]
    assert all(spec["field_type"] == "matrix" for spec in SEED_FORM_FIELDS["77"])
    assert "plan" not in keys


def test_form77_bindings_point_at_real_data_rows() -> None:
    assert field_bindings("77") == {
        "books": {"table_index": 0, "row": 1, "column": 1, "mode": MODE_MATRIX},
        "periodicals": {"table_index": 1, "row": 2, "column": 1, "mode": MODE_MATRIX},
    }
    # 绑定必须真的落到种子字段的 options 上（种子 / 迁移 / 测试同一真源）
    for spec in SEED_FORM_FIELDS["77"]:
        assert pdf_binding_of(spec.get("options")) is not None, spec["key"]


def test_form77_books_land_in_first_table(templates) -> None:
    content = {
        "cells": {
            "册数__公共图书": "10",
            "册数__专业图书": "15",
            "册数__工具书": "15",
            "册数__中文图书": "15",
            "册数__外文图书": "13",
        }
    }
    tables = grid(build("77", templates, content))
    assert [tables[0][1][column] for column in range(1, 6)] == ["10", "15", "15", "15", "13"]
    # 表头原样：种类 / 公共图书 / …（Phase 208 之前 plan 会把「种类」清掉）
    assert tables[0][0][0] == "种类"
    assert tables[0][1][0] == "册数"


def test_form77_periodicals_land_in_second_table(templates) -> None:
    content = {
        "cells": {
            "合计__中文-种类": "13",
            "合计__中文-册数": "15",
            "合计__外文-种类": "6",
            "合计__外文-册数": "14",
        }
    }
    tables = grid(build("77", templates, content))
    assert [tables[1][2][column] for column in range(1, 5)] == ["13", "15", "6", "14"]
    # 两层表头（合计 / 中文 / 中文 / 外文 / 外文 + 合计 / 种类 / 册数 …）一格都不能动
    # 源表表头用多空格做版式对齐，比对时去空白（不改模板本身）
    def _squash(row: list[str]) -> list[str]:
        return [re.sub(r"\s+", "", cell) for cell in row]

    assert _squash(tables[1][0]) == ["合计", "中文", "中文", "外文", "外文"]
    assert _squash(tables[1][1]) == ["合计", "种类", "册数", "种类", "册数"]


def test_form77_does_not_print_legacy_plan_but_keeps_it_in_content(templates) -> None:
    """`content.plan` 停止展示与打印，但数据本身不许被删。"""
    legacy_plan = "继续扩充专业图书。"
    content = {"cells": {"册数__公共图书": "10"}, "plan": legacy_plan}
    data = build("77", templates, content)
    doc = Document(io.BytesIO(data))
    texts = [p.text for p in doc.paragraphs]
    assert all(legacy_plan not in text for text in texts)
    assert all("图书资料建设计划" not in text for text in texts)
    # 内容字典本身没有被动过（渲染函数不得写回调用方数据）
    assert content["plan"] == legacy_plan


def test_form77_tokens_are_not_written_into_the_header_row(templates) -> None:
    """唯一落点：5 个图书 token + 1 个期刊 token，各出现一次，且不在表头格。"""
    content = {
        "cells": {
            **{f"册数__{label}": f"B{index}" for index, label in enumerate(
                ["公共图书", "专业图书", "工具书", "中文图书", "外文图书"], start=1
            )},
            "合计__中文-种类": "P1",
        }
    }
    tables = grid(build("77", templates, content))
    header_cells = set(tables[0][0]) | set(tables[1][0]) | set(tables[1][1])
    filled = {cell for table in tables for row in table for cell in row if cell}
    assert {"B1", "B2", "B3", "B4", "B5", "P1"} <= filled
    assert not ({"B1", "B2", "B3", "B4", "B5", "P1"} & header_cells)


# --------------------------------------------------------------------------- #
# 二、表 21-2：只映射真实表头，填值回到原表
# --------------------------------------------------------------------------- #
def test_form212_field_set_matches_source_headers() -> None:
    specs = SEED_FORM_FIELDS["21-2"]
    assert [spec["key"] for spec in specs] == ["project", "leader", "members", "period"]
    assert [spec["label"] for spec in specs] == [
        "科研项目名称",
        "指导教师",
        "学生名单",
        "起止时间",
    ]
    assert not {"level", "remark"} & {spec["key"] for spec in specs}


def test_form212_fill_template_returns_true(templates) -> None:
    """所有可见列都必须命中表头（Phase 208 起不再是「至少 2 列」）。"""
    doc = Document(io.BytesIO(templates["21-2"]))
    rows = [
        {"project": "项目一", "leader": "张老师", "members": "甲、乙", "period": "2021-2023"},
        {"project": "项目二", "leader": "李老师", "members": "丙", "period": "2022-2024"},
        {"project": "项目三", "leader": "王老师", "members": "丁、戊", "period": "2023-2025"},
    ]
    filled = form_pdf_service.fill_template(
        doc, form_pdf_service.pdf_columns(fields_of("21-2")), rows
    )
    assert filled is True
    table = doc.tables[0]
    assert [table.cell(0, column).text.strip() for column in (1, 2, 3, 5)] == [
        "科研项目名称",
        "指导教师",
        "学生名单",
        "起止时间",
    ]
    for offset, row in enumerate(rows):
        assert table.cell(1 + offset, 1).text.strip() == row["project"]
        assert table.cell(1 + offset, 2).text.strip() == row["leader"]
        assert table.cell(1 + offset, 3).text.strip() == row["members"]
        assert table.cell(1 + offset, 5).text.strip() == row["period"]
        # 第 5 列（列 4）源表无表头 → 永远不被写入
        assert table.cell(1 + offset, 4).text.strip() == ""


def test_form212_filled_docx_is_the_original_template(templates) -> None:
    rows = [{"project": "项目一", "leader": "张老师", "members": "甲", "period": "2021-2023"}]
    content = {"rows": rows}
    data = build("21-2", templates, content)
    template_paragraphs = top_level_paragraphs(templates["21-2"])
    filled_paragraphs = top_level_paragraphs(data)
    assert filled_paragraphs[: len(template_paragraphs)] == template_paragraphs
    assert grid(data)[0][0] == grid(templates["21-2"])[0][0]


# --------------------------------------------------------------------------- #
# 三、表 55：改成 doc 型，历史 rows 归一化
# --------------------------------------------------------------------------- #
def test_form55_is_doc_with_single_text_field() -> None:
    assert form_type_for("55") == "doc"
    specs = SEED_FORM_FIELDS["55"]
    assert [spec["key"] for spec in specs] == ["c1"]
    assert pdf_binding_of(specs[0].get("options")) is not None


def test_normalize_keeps_already_normalized_content() -> None:
    content = {"c1": "制度正文"}
    assert form_pdf_service.normalize_legacy_doc_content(content, keys=["c1"]) == content


def test_normalize_merges_identical_rows_into_one() -> None:
    rows = [{"c1": "同一段制度"}, {"c1": "同一段制度"}, {"c1": "同一段制度"}]
    merged = form_pdf_service.normalize_legacy_doc_content({"rows": rows}, keys=["c1"])
    assert merged["c1"] == "同一段制度"
    assert merged["_legacy_rows"] == rows


def test_normalize_joins_distinct_rows_with_separator() -> None:
    rows = [{"c1": "第一段"}, {"c1": "第二段"}, {"c1": ""}, {"c1": "第一段"}]
    merged = form_pdf_service.normalize_legacy_doc_content({"rows": rows}, keys=["c1"])
    assert merged["c1"] == "第一段\n\n---\n\n第二段"
    assert merged["_legacy_rows"] == rows


def test_form55_renders_legacy_rows_into_the_box(templates) -> None:
    """历史实例（content 还是 rows 形状）也必须填进 1×1 框，而不是回退合成版。"""
    content = {"rows": [{"c1": "毕业实习制度第一段"}, {"c1": "毕业实习制度第二段"}]}
    data = build("55", templates, content)
    tables = grid(data)
    assert len(tables) == 1
    box = "\n".join(tables[0][0])
    assert "毕业实习制度第一段" in box
    assert "毕业实习制度第二段" in box
    # 两段之间必须有可见分隔（`c1` 是 markdown 字段，`---` 会被渲染成整行分隔线）
    assert ("──" in box) or ("---" in box)
    # 「制度、措施」提示语被 replace_cell_content 清掉，不留假标题
    assert "制度、措施" not in box
    # 交付件仍是原模板（表格外段落没被合成版替换）
    template_paragraphs = top_level_paragraphs(templates["55"])
    assert top_level_paragraphs(data)[: len(template_paragraphs)] == template_paragraphs


# --------------------------------------------------------------------------- #
# 四、全局：80 张模板逐张 round-trip
# --------------------------------------------------------------------------- #
def active_fields(form_no: str) -> list[ArchiveFormField]:
    return fields_of(form_no, active=form_no in V2_FORM_NOS)


def test_row_table_headers_all_match(source_path, templates, jobs) -> None:
    """50 张行式表：每个可见列都必须能在自己的模板里找到表头（不再允许 2 列就算过）。

    Phase 208 之前是 51 张 —— 表 55 从 `repeating` 更正为 `doc`，退出本清单。
    """
    from app.services.form_pdf_service import locate_template_header

    positions = physical_positions(source_path)
    source = Document(str(source_path))
    checked = 0
    bad: list[str] = []
    for entry in catalog_entries():
        form_no = entry["form_no"]
        if entry["form_type"] not in ROW_TABLE_TYPES or form_no in NO_TABLE_FORM_NOS:
            continue
        fields = fields_of(form_no)
        labels = [re.sub(r"\s+", "", column["label"]) for column in form_pdf_service.pdf_columns(fields)]
        header_tables = [source.tables[pos] for pos in positions.get(form_no, [])]

        class _View:
            tables = header_tables

        _table, _row, _positions, score = locate_template_header(_View(), labels)
        checked += 1
        if score < len(labels):
            bad.append(f"{form_no}:{score}/{len(labels)}")
    assert checked == 50
    assert bad == [], f"行式表表头缺列：{bad}"


def test_every_visible_field_has_a_placement() -> None:
    """逐字段：要么有 pdf_binding，要么由 footer 明确声明，要么带原因豁免。"""
    from scripts.check_form_completeness import (
        check_pdf_bindings,
        check_row_table_headers,
    )

    entries = catalog_entries()
    results = check_pdf_bindings(entries) + check_row_table_headers(entries)
    failures = [result for result in results if not result.passed]
    assert failures == [], "\n".join(f"{f.name}: {f.detail}" for f in failures)


def test_only_form39_has_no_physical_table(jobs) -> None:
    catalog = {entry["form_no"] for entry in catalog_entries()}
    assert catalog - set(jobs) == set(NO_TABLE_FORM_NOS) == {"39"}


def test_roundtrip_every_template_places_each_token_once(templates, jobs) -> None:
    """80 张模板逐份：每个可见字段写唯一 token，token 恰好出现一次且不覆盖表头。

    矩阵字段例外：源表有合并格（表 19 的同一个 tc 会被 `row.cells` 重复返回），
    「唯一 token 一次」在合并格上不成立 —— 矩阵只断言「落到 PDF 里了」，
    单格精度由表 77 的专项用例（10/15/15/15/13）钉死。
    """
    problems: list[str] = []
    for form_no in sorted(jobs, key=lambda no: (int(no.split("-")[0]), no)):
        fields = active_fields(form_no)
        if not fields:
            problems.append(f"{form_no}: 没有字段")
            continue
        flat_tokens: list[str] = []
        matrix_tokens: list[str] = []
        if form_type_for(form_no) in ROW_TABLE_TYPES:
            content = {"rows": [{field.key: token_of(field.key) for field in fields}]}
        else:
            content: dict = {}
            for field in fields:
                if str(field.field_type) != "matrix":
                    content[field.key] = token_of(field.key)
                    flat_tokens.append(token_of(field.key))
                    continue
                token = token_of(field.key)
                matrix_tokens.append(token)
                cells = content.setdefault("cells", {})
                for row_name in (field.options or {}).get("rows") or []:
                    for column_name in (field.options or {}).get("columns") or []:
                        cells[f"{row_name}__{column_name}"] = token

        data = build(form_no, templates, content)
        doc = Document(io.BytesIO(data))
        # 只数**真实文本节点**：合并格里 `row.cells` 会把同一个 tc 重复返回，
        # 用它计数会把「写了 1 次」读成「出现 8 次」（表 23/26/28 全是合并格）。
        body = "".join(node.text or "" for node in doc.element.body.iter(qn("w:t")))

        template_top = top_level_paragraphs(templates[form_no])
        if top_level_paragraphs(data)[: len(template_top)] != template_top:
            problems.append(f"{form_no}: 回退成了合成版（表格外段落被替换）")

        for token in flat_tokens:
            count = body.count(token)
            if count != 1:
                problems.append(f"{form_no}: token {token} 出现 {count} 次")
        for token in matrix_tokens:
            if body.count(token) == 0:
                problems.append(f"{form_no}: 矩阵 token {token} 没落进 PDF")

        # 表格骨架不变（行/列数）；表头文字本身由静态规则守：
        # `audit_form_fields.binding_overwrites_header` 对全部 80 张表检查
        # 「replace 绑定不得落在表头格」，表 77 的动态断言见上面的专项用例。
        template_shapes = [(len(rows), len(rows[0]) if rows else 0) for rows in grid(templates[form_no])]
        filled_shapes = [(len(rows), len(rows[0]) if rows else 0) for rows in grid(data)]
        if template_shapes != filled_shapes:
            problems.append(f"{form_no}: 表格形状被改动 {template_shapes} → {filled_shapes}")
    assert problems == [], "\n".join(problems)


# --------------------------------------------------------------------------- #
# 五、审计规则：表 77 的旧错误必须被抓红
# --------------------------------------------------------------------------- #
def test_audit_flags_header_overwrite_for_old_77_config(source_path) -> None:
    legacy_plan = {
        "key": "plan",
        "label": "图书资料建设计划",
        "field_type": "textarea",
        "options": {
            "ui_hint": "填写思路、目标、措施",
            "pdf_binding": {
                "table_index": 0,
                "row": 0,
                "column": 0,
                "mode": "replace_cell_content",
            },
        },
    }
    findings = audit(source=source_path, fields_by_form={"77": [legacy_plan]})
    errors = {(item.form_no, item.code) for item in findings if item.level == "ERROR"}
    assert ("77", "binding_overwrites_header") in errors


def test_audit_is_clean_on_current_config(source_path) -> None:
    findings = audit(source=source_path)
    assert [item for item in findings if item.level == "ERROR"] == []


# --------------------------------------------------------------------------- #
# 六、变异验证：去掉 77 的绑定，本文件的用例必须变红
# --------------------------------------------------------------------------- #
def test_removing_77_binding_makes_fill_fail(templates) -> None:
    """文档化测试有牙齿：没有绑定 ⇒ 填充失败 ⇒ 退回合成版；补上绑定 ⇒ 成功。"""
    content = {"cells": {"册数__公共图书": "10"}}

    stripped = fields_of("77")
    for field in stripped:
        field.options = {
            key: value for key, value in (field.options or {}).items() if key != "pdf_binding"
        }
    doc = Document(io.BytesIO(templates["77"]))
    result = form_pdf_service.fill_template_by_bindings(doc, fields=stripped, content=content)
    assert result.ok is False
    assert result.applied == 0

    # 同一份夹具，只差绑定 —— 必须成功
    doc = Document(io.BytesIO(templates["77"]))
    result = form_pdf_service.fill_template_by_bindings(
        doc, fields=fields_of("77"), content=content
    )
    assert result.ok is True
    assert set(result.filled_keys) == {"books", "periodicals"}


def test_migration_does_not_touch_archive_form_data_plan() -> None:
    """77 段只删字段定义行；`archive_form_data.content.plan` 必须保持可审计。"""
    source = (
        DEFAULT_SOURCE_DOCX.parent
        / "backend"
        / "migrations"
        / "versions"
        / "0064_form_pdf_mapping_consistency.py"
    )
    text = source.read_text(encoding="utf-8")
    assert "DELETE FROM archive_form_data" not in text
    assert "content = content - 'plan'" not in text


def test_migration_revision_id_fits_alembic_version_column() -> None:
    """Alembic 的 version_num 只有 varchar(32)，revision id 超长会让整笔迁移在收尾时失败。"""
    source = (
        DEFAULT_SOURCE_DOCX.parent
        / "backend"
        / "migrations"
        / "versions"
        / "0064_form_pdf_mapping_consistency.py"
    )
    text = source.read_text(encoding="utf-8")
    match = re.search(r'^revision = "([^"]+)"', text, re.MULTILINE)
    assert match is not None
    assert match.group(1) == "0064_form_pdf_mapping"
    assert len(match.group(1).encode("utf-8")) <= 32


def test_pdf_columns_tolerates_legacy_array_options(templates) -> None:
    """生产历史 options 可能是 JSON 数组；渲染器必须按空配置处理，不能 500。"""
    fields = [
        SimpleNamespace(key="project", label="科研项目名称", options=[None, {}]),
        SimpleNamespace(key="leader", label="指导教师", options=[None, {}]),
        SimpleNamespace(key="members", label="学生名单", options=[None, {}]),
        SimpleNamespace(key="period", label="起止时间", options=[None, {}]),
    ]
    columns = form_pdf_service.pdf_columns(fields)
    assert [column["label"] for column in columns] == [
        "科研项目名称",
        "指导教师",
        "学生名单",
        "起止时间",
    ]
    doc = Document(io.BytesIO(templates["21-2"]))
    ok = form_pdf_service.fill_template(
        doc,
        columns,
        [{"project": "项目", "leader": "教师", "members": "学生", "period": "2026"}],
    )
    assert ok is True


def test_migration_0065_normalizes_non_object_options() -> None:
    """0065 必须把数组/标量 options 统一成对象，且 revision id 不超过 32 字符。"""
    source = (
        DEFAULT_SOURCE_DOCX.parent
        / "backend"
        / "migrations"
        / "versions"
        / "0065_form_field_options_shape.py"
    )
    text = source.read_text(encoding="utf-8")
    assert 'revision = "0065_form_field_options"' in text
    assert 'down_revision = "0064_form_pdf_mapping"' in text
    assert "jsonb_typeof(options) <> 'object'" in text
    assert "SET options = '{}'::jsonb" in text
