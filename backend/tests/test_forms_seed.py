"""在线表单模型与目录种子测试（Phase 17）。

无需数据库：模型元数据与种子的目录/字段均为纯结构校验。
"""

from __future__ import annotations

from app.models import Base
from app.models.enums import FormFieldType, FormType
from scripts.seed_forms import (
    FORM_18_1_FIELDS,
    FORM_TYPE_OVERRIDES,
    catalog_entries,
    form_no_of,
    form_type_for,
)

EXPECTED_FORM_TABLES = {
    "archive_form",
    "archive_form_version",
    "archive_form_field",
    "archive_form_instance",
    "archive_form_data",
    "archive_form_pdf",
}


def test_form_tables_registered() -> None:
    """Phase 17：业务表 21 → 27，6 张在线表单表全部登记。"""
    for name in EXPECTED_FORM_TABLES:
        assert name in Base.metadata.tables, f"缺少表 {name}"
    # 关键唯一键
    assert Base.metadata.tables["archive_form"].indexes  # uq_form_no
    dedup = {
        i.name: [c.name for c in i.columns]
        for t in EXPECTED_FORM_TABLES
        for i in Base.metadata.tables[t].indexes
        if i.name.startswith("uq_")
    }
    assert dedup["uq_form_version"] == ["form_id", "version_no"]
    assert dedup["uq_form_field_key"] == ["version_id", "key"]
    assert dedup["uq_form_instance"] == ["task_item_id", "form_id", "seq"]
    assert dedup["uq_form_instance_archive"] == [
        "archive_id",
        "form_id",
        "member_user_id",
        "seq",
    ]
    assert dedup["uq_form_data_instance"] == ["instance_id"]
    assert dedup["uq_form_pdf_no"] == ["pdf_no"]


def test_form_no_mapping() -> None:
    """表号 = 栏目 code 去掉 T 前缀（保留零填充，与目录 code 一一对应）。"""
    assert form_no_of("T01") == "1"
    assert form_no_of("T18-1") == "18-1"
    assert form_no_of("T85-2") == "85-2"


def test_catalog_covers_all_85_tables() -> None:
    """目录条目 = seed_demo 的全部 T* 子栏目（82 张：81 原有 + T02 拆成 T02-1/T02-2 净 +1），类型在六类枚举内。"""
    entries = catalog_entries()
    valid_types = {str(v) for v in FormType}
    assert len(entries) == 82
    nos = [e["form_no"] for e in entries]
    assert len(nos) == len(set(nos)), "表号必须唯一"
    assert "18-1" in nos and "1" in nos and "85-2" in nos
    for entry in entries:
        assert entry["form_type"] in valid_types
        assert entry["form_frequency"] in {"annual", "semester", "on_change", "first", "na"}


def test_form_type_overrides_match_user_classification() -> None:
    """用户点名的结构分类必须落位；未点名的默认 repeating。"""
    assert form_type_for("18-1") == str(FormType.SEMESTER_TABLE)
    assert form_type_for("1") == str(FormType.DOC)
    assert form_type_for("11") == str(FormType.MATRIX)
    # Phase 258/262：79-1、79-2、77 都按用户口径并入重复表（综合型暂无实际表单）
    assert form_type_for("79-1") == str(FormType.REPEATING)
    assert form_type_for("77") == str(FormType.REPEATING)
    assert form_type_for("23") == str(FormType.RICH)
    # 未点名 → 默认重复表
    assert form_type_for("69") == str(FormType.REPEATING)
    assert form_type_for("999") == str(FormType.REPEATING)
    # 点名清单与映射文档一致的关键表号
    for no in ("18-2", "18-3", "18-4", "21-1"):
        assert FORM_TYPE_OVERRIDES[no] == str(FormType.SEMESTER_TABLE)
    # Phase 22.4 实测修正：19 真矩阵；35/41/45 原文为普通重复表；21-2 缺表格改 repeating
    assert FORM_TYPE_OVERRIDES["19"] == str(FormType.MATRIX)
    for no in ("35", "41", "45"):
        assert form_type_for(no) == str(FormType.REPEATING)
    assert form_type_for("21-2") == str(FormType.REPEATING)


def test_form_18_1_fields_match_source_docx() -> None:
    """表18-1 v1 字段必须覆盖权威 docx 表头（序号由行号生成，不设字段）。

    原表头：序号/姓名/课程/职称/对象/起止时间/学时（理论/实验）/授课形式。
    「学时（理论/实验）」在网页端拆为 theory_hours + lab_hours 两个数字列。
    """
    keys = [f["key"] for f in FORM_18_1_FIELDS]
    assert keys == [
        "name",
        "course",
        "title",
        "audience",
        "period",
        "theory_hours",
        "lab_hours",
        "teaching_mode",
    ]
    by_key = {f["key"]: f for f in FORM_18_1_FIELDS}
    # Phase 22 复核纪律：原表无必填标注 → required 全 False（提交完整性由 has_content 兜底）
    assert by_key["name"]["required"] is False
    assert by_key["course"]["required"] is False
    assert by_key["theory_hours"]["field_type"] == str(FormFieldType.NUMBER)
    assert by_key["lab_hours"]["field_type"] == str(FormFieldType.NUMBER)
    # 授课形式示例值出现「理论/实验」等用法，但非穷尽选项清单 → 22.A-2 复核改 text
    assert by_key["teaching_mode"]["field_type"] == str(FormFieldType.TEXT)
    assert "choices" not in (by_key["teaching_mode"].get("options") or {})
    # 严禁把原表示例数据写成默认值
    assert all("default_value" not in f for f in FORM_18_1_FIELDS)
