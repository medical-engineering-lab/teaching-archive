"""Phase 230：字段取值约束的纯函数行为（不需要数据库）。

约束定义是**播种 / 存量迁移 / 保存校验**三方共用的真源，
所以这里只钉这份定义本身：哪些表头被收、收成什么、旧值怎么归一。

表 7 硕士生导师的现场（用户 2026-11-20 截图）就是这些用例的由来：
`出生年月` 一行 `1990-1-1`、一行 `1900000000`，`性别/职称/最后学历/起止时间` 全是自由文本。
"""

from __future__ import annotations

import re

import pytest

from app.core.form_field_constraints import (
    COUNT_LABELS,
    FIELD_CONSTRAINTS,
    apply_to_spec,
    apply_to_specs,
    constraint_for,
    normalize_date_text,
    normalize_number_text,
)


def _matches_period(value: str) -> bool:
    pattern = FIELD_CONSTRAINTS["起止时间"]["pattern"]
    return re.fullmatch(pattern, value) is not None


@pytest.mark.parametrize(
    "value",
    [
        "2026-至今",  # 老师最常写的在任形式
        "2020-09 至 2024-06",
        "2020-09至2024-06",
        "2020-09-01 至 2024-06-30",
        "2020-09",  # 只写月份
        "2020",  # 只写年份
        "2020-1",  # 月份不补零也收
        # 2026-12-23 用户口径「表18-1 起止时间和上传文件一致」：上传的 PDF 写作点号分隔，
        # 如 `2025.08-2025.12` / `2026.02-2026.07` —— 年月分隔符同时接受 `.`。
        "2025.08-2025.12",
        "2026.02-2026.07",
        "2020.09 至 2024.06",
        "2020.09",
    ],
)
def test_period_pattern_accepts(value: str) -> None:
    assert _matches_period(value)


@pytest.mark.parametrize(
    "value",
    [
        "1900000000",  # 截图里的那一行
        "1990-1-1 至 1994-7-1 至今",  # 不可能的时间段
        "2020/09",  # 不是 ISO 写法
        "2020-13",  # 月份越界
        "乱写",
        "至今",  # 光有「至今」没有起点
        "",
        "2020-09 - ",  # 有分隔符没有终点
    ],
)
def test_period_pattern_rejects(value: str) -> None:
    assert not _matches_period(value)


def test_enum_labels_have_choices() -> None:
    assert FIELD_CONSTRAINTS["性别"]["choices"] == ["男", "女"]
    assert FIELD_CONSTRAINTS["是否主持"]["choices"] == ["是", "否"]
    assert "副教授" in FIELD_CONSTRAINTS["职称"]["choices"]
    assert "博士" in FIELD_CONSTRAINTS["最后学历"]["choices"]


def test_birth_is_year_month_text_and_counts_are_numbers() -> None:
    # Phase 337：出生年月由 date 改为 text + pattern —— 只要年月，不要「日」
    # （用户原话：「出生日期到月就可以」，date 控件会渲染成 1971-02-01）。
    assert FIELD_CONSTRAINTS["出生年月"]["field_type"] == "text"
    assert FIELD_CONSTRAINTS["出生年月"]["pattern"]
    assert COUNT_LABELS, "计数类表头不能是空的"
    for label in COUNT_LABELS:
        assert FIELD_CONSTRAINTS[label]["field_type"] == "number"


def _matches_birth(value: str) -> bool:
    pattern = FIELD_CONSTRAINTS["出生年月"]["pattern"]
    return re.fullmatch(pattern, value) is not None


@pytest.mark.parametrize("value", ["1971.02", "1971-02", "1971/2", "2000.1", "1982.12"])
def test_birth_pattern_accepts_year_month(value: str) -> None:
    assert _matches_birth(value)


@pytest.mark.parametrize(
    "value",
    [
        "1971-02-01",  # Phase 337 之前的 ISO 写法，多了「日」
        "1900000000",  # 截图里那一行
        "1971.13",  # 月份越界
        "71.02",  # 年份不足四位
        "1971",  # 只有年份
        "1971.02.01",
        "",
    ],
)
def test_birth_pattern_rejects(value: str) -> None:
    assert not _matches_birth(value)


def test_constraint_lookup_ignores_whitespace() -> None:
    assert constraint_for("  性别 ") is not None
    assert constraint_for("姓名") is None
    assert constraint_for(None) is None


def test_apply_to_spec_keeps_other_options_and_keys() -> None:
    spec = {
        "key": "col7",
        "label": "起止时间",
        "field_type": "text",
        "required": True,
        "options": {"source_column": "7", "editor": "markdown"},
    }
    out = apply_to_spec(spec)
    assert out["key"] == "col7"
    assert out["required"] is True
    assert out["field_type"] == "text"
    # 原有配置不被冲掉，只**新增**写法与提示
    assert out["options"]["source_column"] == "7"
    assert out["options"]["editor"] == "markdown"
    assert out["options"]["pattern"] == FIELD_CONSTRAINTS["起止时间"]["pattern"]
    assert "2020-09" in out["options"]["placeholder"]


def test_apply_to_spec_leaves_unknown_labels_alone() -> None:
    spec = {"key": "name", "label": "姓名", "field_type": "text"}
    assert apply_to_spec(spec) == spec
    assert apply_to_specs([spec]) == [spec]


def test_apply_to_spec_does_not_mutate_input() -> None:
    spec = {"key": "col3", "label": "性别", "field_type": "text"}
    out = apply_to_spec(spec)
    assert spec["field_type"] == "text"
    assert out["field_type"] == "select"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1990-1-1", "1990-01-01"), ("1990-01-01", "1990-01-01"), ("1990-12", "1990-12-01")],
)
def test_normalize_date_text_pads(raw: str, expected: str) -> None:
    assert normalize_date_text(raw) == expected


@pytest.mark.parametrize("raw", ["1900000000", "1990-13-01", "1990-01-99", "未知", ""])
def test_normalize_date_text_gives_up(raw: str) -> None:
    assert normalize_date_text(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2", 2), (" 12 ", 12), ("2,000", 2000), (3, 3), ("2.5", 2.5)],
)
def test_normalize_number_text(raw: object, expected: object) -> None:
    assert normalize_number_text(raw) == expected


@pytest.mark.parametrize("raw", ["十余人", "约十人", "", None, "无"])
def test_normalize_number_text_gives_up(raw: object) -> None:
    assert normalize_number_text(raw) is None
