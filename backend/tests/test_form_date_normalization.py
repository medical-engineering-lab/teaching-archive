"""T04/T05/T02 的日期字段容错回归测试：校验与归一化。"""

from __future__ import annotations

from app.services import form_service as svc


def _specs():
    return [
        svc.FieldSpec(
            key="seq", label="序号", field_type="text", required=False, choices=(), pattern="", pattern_hint=""
        ),
        svc.FieldSpec(
            key="speaker", label="主持人", field_type="text", required=False, choices=(), pattern="", pattern_hint=""
        ),
        svc.FieldSpec(
            key="date", label="时间", field_type="date", required=False, choices=(), pattern="", pattern_hint=""
        ),
    ]


def test_date_accepts_common_variants_and_normalizes() -> None:
    for raw in ["2027-3-30", "2027/03/30", "2027-03-30 ", "2027-03-30T00:00:00+08:00"]:
        content = {"rows": [{"seq": "1", "speaker": "x", "date": raw}]}
        assert svc.validate_content(_specs(), "repeating", content, strict=False) == []
        normalized = svc.normalize_date_fields(_specs(), "repeating", content)
        assert normalized["rows"][0]["date"] == "2027-03-30"


def test_date_rejects_garbage() -> None:
    content = {"rows": [{"seq": "1", "speaker": "x", "date": "1900000000"}]}
    errors = svc.validate_content(_specs(), "repeating", content, strict=False)
    assert errors == ["第 1 行 「时间」必须是日期（YYYY-MM-DD）"]


def test_date_accepts_wide_and_chinese_forms() -> None:
    """2026-12-23 用户再次反馈「表26,28 时间格式错误」：全角/中文年月日/JS Date 串也要认。"""
    cases = {
        "2027－08－14": "2027-08-14",
        "2027—08—14": "2027-08-14",
        "2027年08月14日": "2027-08-14",
        "2027年8月": "2027-08-01",
        "20270814": "2027-08-14",
        "2027-08-14（周一）": "2027-08-14",
        "2027-08-14星期一": "2027-08-14",
        "Mon Aug 14 2027 00:00:00 GMT+0800 (中国标准时间)": "2027-08-14",
        "Aug 14, 2027": "2027-08-14",
    }
    for raw, expect in cases.items():
        content = {"rows": [{"seq": "1", "speaker": "x", "date": raw}]}
        assert svc.validate_content(_specs(), "repeating", content, strict=False) == [], raw
        normalized = svc.normalize_date_fields(_specs(), "repeating", content)
        assert normalized["rows"][0]["date"] == expect, raw


def test_t04_t05_date_field_is_text_no_format_check() -> None:
    """2026-12-23 用户口径：表26/28「时间」列不再用日期格式，改成文本、不校验格式。

    真实输入（之前被 date 校验拒掉）：`2025年11月28日（周五）下午`、`2027-8-14`、
    `2027/03/30`、`1900000000`、空串 —— 作为 text 一律通过。
    """
    specs = [
        svc.FieldSpec(
            key="date", label="时间", field_type="text", required=False, choices=(), pattern="", pattern_hint=""
        ),
    ]
    for raw in ["2025年11月28日（周五）下午", "2027-8-14", "2027/03/30", "1900000000", ""]:
        content = {"rows": [{"seq": "1", "date": raw}]}
        assert svc.validate_content(specs, "repeating", content, strict=False) == [], raw
    # text 字段不做日期归一（原样保留）
    content = {"rows": [{"seq": "1", "date": "2025年11月28日（周五）下午"}]}
    assert svc.normalize_date_fields(specs, "repeating", content)["rows"][0]["date"] == "2025年11月28日（周五）下午"
