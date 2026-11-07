"""Phase 173：字段配置口径（提示语 / 绑定 / v2 字段集）+ 全量审计。"""

from __future__ import annotations

import pytest

from app.services.form_field_layout import (
    DOC_HINT_FIELDS,
    MODE_APPEND,
    PDF_LABEL_HIDDEN,
    TEXT_BOX_BINDING,
    V2_FIELD_SETS,
    V2_FORM_NOS,
    binding_error_of,
    doc_hint_options,
    pdf_binding_of,
)
from scripts.audit_form_fields import audit
from scripts.seed_forms import SEED_FORM_FIELDS

# 交付清单里点名的 17 张
# Phase 208：77 已移出（`plan` 字段下线 —— 源表只有「图书」「期刊」两张物理表，
# 框内提示语属于表 78），清单保留 16 张 + 下方单独断言 77 不在其中。
LISTED_FORMS = (
    "1",
    "13",
    "16",
    "22",
    "25",
    "27",
    "29",
    "30",
    "31",
    "33",
    "36",
    "38",
    "44",
    "46",
    "51",
    "84",
)


def test_listed_forms_all_covered() -> None:
    assert set(LISTED_FORMS) <= set(DOC_HINT_FIELDS)
    assert "77" not in DOC_HINT_FIELDS


@pytest.mark.parametrize("form_no", LISTED_FORMS)
def test_hint_field_has_formal_label_and_hint(form_no: str) -> None:
    _key, label, hint = DOC_HINT_FIELDS[form_no]
    options = doc_hint_options(form_no)

    assert "、" not in label, f"表{form_no} 的字段名还是提示语：{label}"
    assert not label.startswith("填写")
    assert hint.startswith("填写") or "填写" in hint
    assert options is not None
    assert options["ui_hint"] == hint
    assert options["pdf_label_mode"] == PDF_LABEL_HIDDEN
    assert options["pdf_binding"] == TEXT_BOX_BINDING
    assert binding_error_of(options) is None


def test_v2_samples_are_not_patched_in_place() -> None:
    """表 1 的新文案在 v2 里，v1 保留历史 label。"""
    assert doc_hint_options("1") is not None
    assert "1" in V2_FORM_NOS


def test_seed_config_reflects_hint_fix() -> None:
    # Phase 208：77 的 `plan` 字段下线，本组改用 55（同为单 `c1` 制度字段）验证同一条链路。
    for form_no in ("22", "46", "55"):
        spec = DOC_HINT_FIELDS[form_no]
        field = next(item for item in SEED_FORM_FIELDS[form_no] if item["key"] == spec[0])
        assert field["label"] == spec[1]
        assert (field.get("options") or {}).get("ui_hint") == spec[2]


def test_seed_table1_keeps_historical_label() -> None:
    """表 1 的 v1 是历史归档件的真实标题，不许被改。"""
    field = SEED_FORM_FIELDS["1"][0]
    assert field["label"] == "创建、发展、主要大事迹"
    assert V2_FIELD_SETS["1"][0]["label"] == "发展史内容"


# --------------------------------------------------------------------------- #
# v2 字段集
# --------------------------------------------------------------------------- #
def test_trial_forms_have_twelve_fields() -> None:
    assert len(V2_FIELD_SETS["23"]) == 12
    assert [spec["key"] for spec in V2_FIELD_SETS["23"]][-2:] == ["record", "comments"]


@pytest.mark.parametrize("form_no", ["23", "24"])
def test_trial_fields_are_all_bound(form_no: str) -> None:
    for spec in V2_FIELD_SETS[form_no]:
        assert pdf_binding_of(spec["options"]) is not None, spec["key"]


def test_trial_attendee_count_appends_to_the_same_cell() -> None:
    spec = next(item for item in V2_FIELD_SETS["23"] if item["key"] == "attendee_count")
    binding = pdf_binding_of(spec["options"])
    assert binding is not None
    assert binding.mode == MODE_APPEND
    assert (binding.row, binding.column) == (3, 1)


@pytest.mark.parametrize("form_no", ["26", "28"])
def test_record_forms_carry_recorder_and_date(form_no: str) -> None:
    keys = {spec["key"] for spec in V2_FIELD_SETS[form_no]}
    assert {"recorder", "record_date"} <= keys


def test_form_28_six_fixed_fields_are_bound() -> None:
    bound = {
        spec["key"]
        for spec in V2_FIELD_SETS["28"]
        if pdf_binding_of(spec.get("options")) is not None
    }
    assert bound == {"office", "host", "lecturer", "place", "attendees", "content"}


# --------------------------------------------------------------------------- #
# 全量审计：不允许再有「提示语当字段名」
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def source_docx():
    from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip("本机没有权威 85 表 docx（该文件不进 Git）")
    return DEFAULT_SOURCE_DOCX


def test_audit_reports_no_hint_as_label(source_docx) -> None:
    findings = [item for item in audit(source=source_docx) if item.code == "hint_as_label"]
    assert findings == []


def test_audit_reports_no_binding_errors(source_docx) -> None:
    findings = [item for item in audit(source=source_docx) if item.level == "ERROR"]
    assert findings == []


def test_audit_reports_no_unbound_tables_after_batch5(source_docx) -> None:
    """Phase 188 第 5 批后，「没绑定 → 填值 PDF 回退合成版」的 WARN 必须清零。

    Phase 173 时矩阵表 11/19 与综合表 79-1/79-2 是「明确不做绑定」的（当时报 WARN）；
    用户裁决不接受「空白预览是原表、填值 PDF 回退合成版」，第 5 批把它们全部绑上了。
    这条从「确认 WARN 存在」反转为「确认 WARN 清零」—— 口径变化的记录在这里。
    """
    warned = {
        item.form_no
        for item in audit(source=source_docx)
        if item.code == "no_binding"
    }
    assert warned == set()
