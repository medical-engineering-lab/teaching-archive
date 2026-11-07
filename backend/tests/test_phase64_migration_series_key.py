"""Phase 64 迁移 `0051` 的 `series_key` 回填表达式守卫（**离线**，不需要 PostgreSQL）。

背景（真事故，务必保留本文件）：
`0051_maintenance_archive_rework` 里用 `sa.text()` 拼了一段 SQL 来按
`MAINT:college=..:department=..:owner=..:category=..:form=..` 口径回填 `archive.series_key`。
SQLAlchemy 的 `text()` 会把 `:name` 当成**绑定参数**，于是分隔符
`':department='` / `':owner='` / `':category='` / `':form='` 被吃掉、渲染成 `'NULL='`
（引号 + NULL + `='` 凑巧拼成合法字符串字面量），**SQL 照样执行成功、不报错**，
但回填出的键变成 `MAINT:college=1NULL=2NULL=3NULL=4NULL=5`，
与 `archive_entry_service.build_series_key()` 的口径不一致 →
后续按 `series_key` 查既有档案查不到 → **同一档案被重复创建**，正是本次整改要防的事。

更阴险的是 `'MAINT:college='` 的冒号前面是字母 `T`，躲过了参数解析（正则要求冒号前不是
标识符字符），所以症状是「只错一半」，肉眼几乎不可能发现。

修法：分隔符里的冒号在**源码**里转义成 `\:`，SQLAlchemy 渲染时再还原为 `:`；
`::text` 这类双冒号是类型转换，不要转义。
本文件把该口径固化成断言：**源码带转义 + 渲染后零绑定参数 + 分隔符逐字保留 + 与 build_series_key 同口径**。

TTL：迁移已应用并进入冻结状态后可删除，但**建议长期保留**——它零成本、无数据库依赖。
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.services.archive_entry_service import build_series_key

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "0051_maintenance_archive_rework.py"
)

# build_series_key 的参数顺序：college → department → owner → category → form → year
# （Phase 72：公式带 year —— 不同年 = 不同档案）
_EXPECTED_COLUMNS = [
    "college_id",
    "department_id",
    "responsible_user_id",
    "category_id",
    "form_id",
    "year",
]
# 源码里的字面分隔符（后 5 个必须带 `\:` 转义）
_SOURCE_SEPARATORS = [
    "MAINT:college=",
    "\\:department=",
    "\\:owner=",
    "\\:category=",
    "\\:form=",
    "\\:year=",
]
# 渲染进 SQL 后应有的分隔符（转义已被 SQLAlchemy 还原为单个冒号）
_RENDERED_SEPARATORS = [
    "MAINT:college=",
    ":department=",
    ":owner=",
    ":category=",
    ":form=",
    ":year=",
]
_SAMPLE_VALUES = ["1", "3", "9", "12", "7", "2026"]


def _load_migration() -> ModuleType:
    """按文件路径加载迁移模块（`0051_` 前缀不是合法模块名，无法常规 import）。"""
    spec = importlib.util.spec_from_file_location("mig_0051", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def series_expr() -> str:
    return str(_load_migration()._SERIES_EXPR)


def _render(series_expr: str) -> str:
    """按 Alembic offline 模式的口径渲染（PG 方言 + literal_binds）。"""
    stmt = sa.text(
        f"SELECT {series_expr} AS series FROM archive a "
        "JOIN maintenance_item mi ON mi.id = a.maintenance_item_id"
    )
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_series_expr_has_no_bind_params(series_expr: str) -> None:
    """核心断言：冒号必须全部转义，否则会被当成绑定参数。"""
    stmt = sa.text(f"SELECT {series_expr} FROM archive a")
    leaked = sorted(stmt._bindparams)  # type: ignore[attr-defined]
    assert leaked == [], (
        f"series 表达式里出现绑定参数 {leaked} —— 分隔符冒号未转义（应写成 '\\:department=' 等），"
        "回填出的 series_key 会是错的"
    )


def test_series_source_literals_are_escaped(series_expr: str) -> None:
    """源码字面量必须带上 `\\:` 转义，且还原后正好是期望的分隔符。"""
    literals = re.findall(r"'([^']*)'", series_expr)
    # '0' 是 COALESCE(mi.form_id::text, '0') 的兜底值，不属于分隔符（夹在 form 与 year 之间）
    separators = [item for item in literals if item != "0"]
    assert separators == _SOURCE_SEPARATORS
    unescaped = [item.replace("\\:", ":") for item in separators]
    assert unescaped == _RENDERED_SEPARATORS


def test_series_expr_keeps_separators(series_expr: str) -> None:
    """渲染后的 SQL 必须逐字保留分隔符，且不得残留旧 bug 的特征串 `NULL=`。"""
    rendered = _render(series_expr)
    for separator in _RENDERED_SEPARATORS:
        assert separator in rendered, f"渲染后丢失分隔符 {separator!r}：{rendered}"
    assert "NULL=" not in rendered, f"渲染结果里出现 `NULL=`，说明冒号又被当成了绑定参数：{rendered}"


def test_series_expr_column_order(series_expr: str) -> None:
    """拼接的列顺序必须与 build_series_key 的参数顺序一致。"""
    columns = re.findall(r"\b(?:a|mi)\.(\w+)\b", series_expr)
    assert columns == _EXPECTED_COLUMNS


def test_series_expr_matches_build_series_key() -> None:
    """分隔符 + 拼接顺序，必须能还原出 build_series_key() 的结果。

    这是「迁移回填口径 == 应用口径」的离线等价证明：不连库也能验出来。
    Phase 72：公式带 year（不同年 = 不同档案）。
    """
    rebuilt = "".join(
        separator + value
        for separator, value in zip(_RENDERED_SEPARATORS, _SAMPLE_VALUES, strict=True)
    )
    expected = build_series_key(
        college_id=1,
        department_id=3,
        owner_user_id=9,
        category_id=12,
        form_id=7,
        year=2026,
    )
    assert rebuilt == expected
    assert expected == "MAINT:college=1:department=3:owner=9:category=12:form=7:year=2026"


def test_form_id_coalesce_fallback(series_expr: str) -> None:
    """form_id 为空时迁移用 '0'、应用侧 build_series_key 也落到 0，两边一致。"""
    assert "COALESCE(mi.form_id::text, '0')" in series_expr
    assert build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=None, year=2026
    ) == "MAINT:college=1:department=3:owner=9:category=12:form=0:year=2026"
