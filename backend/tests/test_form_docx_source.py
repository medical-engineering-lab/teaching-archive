"""Phase 22：权威 docx 解析与批量字段配置守卫测试。

不依赖真实 docx 路径（本模块的解析用例现场构造小 docx）；批量字段的账目
断言依赖仓库内已生成的 form_fields_generated.py 与 seed_forms 的合并结果。
"""

from __future__ import annotations

import io

from docx import Document
from scripts.form_docx_source import (
    DOCX_LABEL_ALIASES,
    NO_TABLE_FORM_NOS,
    iter_tables,
    normalize_form_no,
    physical_positions,
)
from scripts.seed_forms import (
    CURATED_FORM_FIELDS,
    SEED_FORM_FIELDS,
    catalog_entries,
    form_type_for,
)


def _mini_docx(paragraphs_and_tables: list[object]) -> bytes:
    """现场构造最小 docx：("p", 文本) 与 ("t", 行列表) 交替。"""
    doc = Document()
    for item in paragraphs_and_tables:
        kind, payload = item  # type: ignore[misc]
        if kind == "p":
            doc.add_paragraph(str(payload))
        else:
            table = doc.add_table(rows=len(payload), cols=len(payload[0]))
            table.style = "Table Grid"
            for r, row in enumerate(payload):
                for c, value in enumerate(row):
                    table.rows[r].cells[c].text = str(value)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def test_normalize_form_no() -> None:
    assert normalize_form_no("01") == "1"
    assert normalize_form_no("18-1") == "18-1"
    assert normalize_form_no("85-2") == "85-2"
    assert normalize_form_no("14") == "14"


def test_label_requires_paragraph_start() -> None:
    """表号标签只认段落开头；正文句引用（如「注：附教学任务书表39」）不算。"""
    data = _mini_docx(
        [
            ("p", "表2 历届负责人"),
            ("t", [["序号", "姓名"], ["1", "张三"]]),
            ("p", "注：附教学任务书表39"),
            ("t", [["说明"], ["无表号归属"]]),
            ("p", "填表人：年 月 日表78"),
        ]
    )
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mini.docx"
        path.write_bytes(data)
        pairs = iter_tables(path)
        assert len(pairs) == 2
        assert pairs[0][0] == "2"
        # 「注：附教学任务书表39」不构成标签：current 沿用最近的段落标签「2」
        # （与权威 docx 行为一致——标签只来自段落开头的表号标题）
        assert pairs[1][0] == "2"
        positions = physical_positions(path)
        assert set(positions) == {"2"}
        assert positions["2"] == [0, 1]


def test_alias_and_normalization_in_positions() -> None:
    data = _mini_docx(
        [
            ("p", "表01 某表"),
            ("t", [["A"]]),
            ("p", "表14-1 教师在岗培训和进修情况"),
            ("t", [["B"]]),
        ]
    )
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mini.docx"
        path.write_bytes(data)
        positions = physical_positions(path)
        # "01" 归一化为 "1"
        assert set(positions) == {"1", "14-1"}


def test_alias_map_documents_table14() -> None:
    """docx「表14」= 目录 14-1（表头比对结论固化）。"""
    assert DOCX_LABEL_ALIASES == {"14": "14-1"}


# --------------------------------------------------------------------------- #
# Phase 22.3：批量字段配置完整性（账目铁律）
# --------------------------------------------------------------------------- #
def test_batch_fields_cover_all_81() -> None:
    """Phase 22.4 收口：目录字段配置 **全部闭合**，无待人工残留。

    2026-12-23：T02 拆成 T02-1/T02-2 → 目录 81→82。
    """
    catalog = {e["form_no"] for e in catalog_entries()}
    assert len(catalog) == 82
    covered = {no for no in catalog if SEED_FORM_FIELDS.get(no)}
    assert covered == catalog, f"缺字段配置：{sorted(catalog - covered)}"
    # 原「待人工」10 张必须落在精配清单（不靠批量抽取兜底）
    for no in ("19", "35", "41", "45", "21-2", "39", "40", "42", "43", "78"):
        assert no in CURATED_FORM_FIELDS, f"表{no} 应为精配"
        assert SEED_FORM_FIELDS.get(no), f"表{no} 精配字段缺失"
    # 解析模块的「无独立物理表」清单（Phase 188 起只剩 39）
    assert set(NO_TABLE_FORM_NOS) == {"39"}


def test_curated_fields_survive_batch_merge() -> None:
    """精配表（含 Phase 22.4 手工 10 张）不被批量抽取覆盖——铁律：不冲掉人工成果。"""
    assert any(
        (f.get("options") or {}).get("pdf_merge_with") == "lab_hours"
        for f in SEED_FORM_FIELDS["18-1"]
    )
    assert SEED_FORM_FIELDS["1"][0]["key"] == "history"
    assert SEED_FORM_FIELDS["1"][0]["field_type"] == "textarea"
    assert SEED_FORM_FIELDS["11"][0]["field_type"] == "matrix"
    # 表19：双矩阵（人数版 + 学时版），双层子列扁平化
    nines = SEED_FORM_FIELDS["19"]
    assert [f["key"] for f in nines] == ["stats_persons", "stats_hours"]
    assert nines[0]["options"]["columns"][0] == "正高职-人数"
    assert nines[1]["options"]["columns"][0] == "正高职-学时"
    # 表35/41/45：docx 实测为普通重复表（原误归矩阵，22.4 修正）
    assert SEED_FORM_FIELDS["35"][0]["key"] == "name"
    assert SEED_FORM_FIELDS["41"][1]["key"] == "title"
    assert SEED_FORM_FIELDS["45"][4]["label"] == "迟到"
    # 草案/纯文字表（42/43 按原文空白框统一为 doc 单 textarea）
    assert SEED_FORM_FIELDS["39"][0]["field_type"] == "textarea"
    assert SEED_FORM_FIELDS["42"][0]["key"] == "record"
    assert SEED_FORM_FIELDS["43"][0]["key"] == "summary"
    assert SEED_FORM_FIELDS["21-2"][0]["key"] == "project"
    # 22.A-2~A-5 新精配：23/24/26/28 rich
    assert SEED_FORM_FIELDS["23"] is SEED_FORM_FIELDS["24"]
    assert SEED_FORM_FIELDS["26"][2]["field_type"] == "textarea"
    assert SEED_FORM_FIELDS["28"][4]["label"] == "参加人数"
    # Phase 262：表 77 按《2025图书目录》重设计成重复表（名称/主编/出版社/出版日期/种类），
    # 不再是「两张矩阵」——序号由行号生成，不设字段
    assert [f["key"] for f in SEED_FORM_FIELDS["77"]] == [
        "seq",  # 序号：界面不填，PDF 印行号（Phase 263b）
        "name",
        "editor",
        "publisher",
        "publish_date",
        "category",
    ]


def test_form_type_overrides_updated_by_docx_reality() -> None:
    """22.4 实测修正：35/41/45 = repeating；19/11 = matrix；39/43/40/78 = doc。"""
    from app.models.enums import FormType

    assert form_type_for("35") == str(FormType.REPEATING)
    assert form_type_for("41") == str(FormType.REPEATING)
    assert form_type_for("45") == str(FormType.REPEATING)
    assert form_type_for("19") == str(FormType.MATRIX)
    assert form_type_for("39") == str(FormType.DOC)
    assert form_type_for("43") == str(FormType.DOC)


def test_generated_fields_have_no_default_and_safe_keys() -> None:
    """批量字段：无默认值（历史示例数据严禁当默认值）、key 为列序技术标识。"""
    curated = set(CURATED_FORM_FIELDS)
    batch = {no: fields for no, fields in SEED_FORM_FIELDS.items() if no not in curated}
    assert batch, "批量抽取结果为空"
    for no, fields in batch.items():
        for spec in fields:
            assert "default" not in spec or spec.get("default") is None, f"表{no} {spec['key']}"
            assert spec["key"].startswith("c"), f"表{no} 非法 key {spec['key']}"
            assert spec["label"].strip(), f"表{no} 空 label"
            assert spec.get("required") is False, f"表{no} 批量字段不得默认必填"


def test_no_orphan_field_keys() -> None:
    """字段配置的键必须全部落在目录表号内（防止归一化错位）。"""
    catalog = {e["form_no"] for e in catalog_entries()}
    orphans = set(SEED_FORM_FIELDS) - catalog
    assert orphans == set()


# --------------------------------------------------------------------------- #
# Phase 22.A-1：第一批人工复核守卫（表2~17）
# --------------------------------------------------------------------------- #
def test_batch1_tables_2_to_17_configured() -> None:
    """表2~17（含矩阵 11，共 16 张）配置存在且字段数与 docx 列数（去序号）一致。"""
    expected_counts = {
        "2": 6, "3": 7, "4": 8, "5": 8, "6": 8, "7": 7, "8": 7,
        "9": 7, "10": 7, "11": 1, "12": 8, "13": 1,
        "14-1": 5, "15": 5, "16": 1, "17": 5,
    }
    for no, count in expected_counts.items():
        fields = SEED_FORM_FIELDS.get(no)
        assert fields, f"表{no} 缺配置"
        assert len(fields) == count, f"表{no} 字段数 {len(fields)} != {count}"


def test_batch1_required_and_options_discipline() -> None:
    """第一批复核纪律：原表无必填标注 → required 全 False（矩阵整体必填除外）；
    原文无固定选项 → 不得配置 select choices。

    Phase 230 例外：**语义确定的表头**（性别 / 职称 / 最后学历 / 是否X）由
    `app.core.form_field_constraints` 统一收成下拉 —— 这是用户 2026-11-20 明确要求的
    「这些内容都需要做限定，不然容易填错」，不是「凭感觉发明选项」。判据是
    「这份定义在约束表里」，而不是"这个测试允许某些表有 choices"。
    """
    from app.core.form_field_constraints import constraint_for

    for no in ["2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14-1", "15", "16", "17"]:
        for spec in SEED_FORM_FIELDS[no]:
            is_matrix = spec["field_type"] == "matrix"
            assert not spec.get("required") or is_matrix, f"表{no} {spec['key']} 不得凭感觉必填"
            choices = (spec.get("options") or {}).get("choices")
            if choices and constraint_for(spec["label"]) is not None:
                continue
            assert not choices, f"表{no} {spec['key']} 原文无固定选项，不得发明 {choices}"


def test_batch1_sample_data_not_in_defaults() -> None:
    """历史示例数据（2010.09 / 2010级药物制剂本科 / （无））不得进入任何 default。"""
    forbidden = ("2010.09", "2010级", "（无）", "74（48/26）")
    for no, fields in SEED_FORM_FIELDS.items():
        for spec in fields:
            assert not spec.get("default"), f"表{no} {spec['key']} 出现默认值"
            for text_value in forbidden:
                assert text_value not in str(spec.get("label", "")), f"表{no} label 含示例数据"


# --------------------------------------------------------------------------- #
# Phase 22.8：特殊表收口
# --------------------------------------------------------------------------- #
def test_special_tables_phase228() -> None:
    """特殊表类型落位；Phase 154 起 attachment 字段已全部退役。"""
    # 空白书写框（42/43）→ doc 单字段草案
    for no, key in (("42", "record"), ("43", "summary")):
        assert form_type_for(no) == "doc"
        assert [f["key"] for f in SEED_FORM_FIELDS[no]] == [key]
    # 制度/规划页（39/40/78）→ doc；其中 40/78 有 1×1 书写框（Phase 188 起正常建模板），
    # 39 是无独立物理表的附件型逻辑表
    for no in ("39", "40", "78"):
        assert form_type_for(no) == "doc"
    # 21-2 有物理登记表（Phase 188 前因表号缺「表」字被误判为「原文缺表格」）
    assert form_type_for("21-2") == "repeating"
    # 77（Phase 262）：源文档是 304 行 × 6 列的图书清单 → 重复表；序号由行号生成。
    # 「综合型」暂时没有实际表单了（79-1/79-2 也是 Phase 258 并进重复表的），
    # 但枚举与渲染分支保留，这里不再要求存在 composite 表。
    assert form_type_for("77") == "repeating"
    kinds = [f["field_type"] for f in SEED_FORM_FIELDS["77"]]
    assert "matrix" not in kinds and len(kinds) == 6
    # Phase 154：attachment 字段已全部退役（原文「附××」改用文件材料上传）
    attachment_forms = sorted(
        no
        for no, fields in SEED_FORM_FIELDS.items()
        if any("attachment" in f["field_type"] for f in fields)
    )
    assert attachment_forms == []
