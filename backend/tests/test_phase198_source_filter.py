"""Phase 198：档案来源筛选口径统一 —— SQL 判据与展示判据逐项等价、且三值严格互斥。

生产现象：`archive_type=MAINTENANCE + status=archived + source=manual` 返回 164 条，
而每行卡片都写着「维护生成」。根因是两套判据：

- 展示走 `archive_service.archive_source()` —— **优先看 `series_key`**（新模型分组键）；
- 筛选走 `archive_repository._apply_filters()` 的旧 SQL —— `manual` 只判
  `task_item_id / maintenance_item_id / project_id` 三列为空，**漏了 `series_key`**。

而新建维护档案（`archive_entry_service._ensure_series_archive`）恰恰是
`task_item_id=None, maintenance_item_id=None, series_key=...` ⇒ 全部落进 `manual`。

本文件的做法：**把真 SQL 编译出来丢给 SQLite 求值**，逐格验证矩阵。
只断言 SQL 文本只能证明「写了」，求值才能证明「分类对」。
"""

from __future__ import annotations

import inspect
import re
import sqlite3
from functools import lru_cache
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.api.v1.endpoints import archives as archives_endpoint
from app.models.archive import Archive
from app.repositories import archive_repository
from app.services import archive_service

SOURCES = ("maintenance", "project", "manual")

# (说明, series_key, maintenance_item_id, project_id, task_item_id, 期望来源)
MATRIX = [
    ("仅 series_key（新维护档案，生产 164 条那种）", "M:1", None, None, None, "maintenance"),
    ("仅 maintenance_item_id（存量维护档案）", None, 11, None, None, "maintenance"),
    ("仅 task_item_id（旧任务链路遗留）", None, None, None, 21, "maintenance"),
    ("仅 project_id（项目档案）", None, None, 31, None, "project"),
    ("四列全空（真手工上传）", None, None, None, None, "manual"),
    # ---- 重叠组合：必须只命中一个来源，否则同一行会在两个筛选里同时出现 ----
    ("series_key + project_id", "M:2", None, 32, None, "maintenance"),
    ("maintenance_item_id + project_id", None, 12, 33, None, "maintenance"),
    ("task_item_id + project_id", None, None, 34, 22, "project"),
    ("series_key + project_id + task_item_id", "M:3", None, 35, 23, "maintenance"),
    ("maintenance_item_id + project_id + task_item_id", None, 13, 36, 24, "maintenance"),
    ("series_key + maintenance_item_id（无项目）", "M:4", 14, None, None, "maintenance"),
    ("四列全非空", "M:5", 15, 37, 25, "maintenance"),
]


MATRIX_IDS = [
    "series_key_only",
    "maintenance_item_only",
    "task_item_only",
    "project_only",
    "all_empty_manual",
    "series_key_plus_project",
    "maintenance_item_plus_project",
    "task_item_plus_project",
    "series_key_project_task",
    "maintenance_item_project_task",
    "series_key_plus_maintenance_item",
    "all_four_set",
]


@lru_cache(maxsize=None)
def _predicate_sql(source: str) -> str:
    """`source=<值>` 对应的 WHERE 子句（PostgreSQL 方言 + 字面量内联）。

    只取 `whereclause` —— 它恒含软删过滤（`archive.deleted_at IS NULL`），
    顺带钉住「来源筛选不会把软删行放进来」。
    """
    stmt = archive_repository._apply_filters(select(Archive), source=source)
    assert stmt.whereclause is not None, f"source={source} 没有产生任何筛选条件"
    return str(
        stmt.whereclause.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def _matched_sources(row: tuple[str | None, int | None, int | None, int | None]) -> set[str]:
    """把编译出的 WHERE 原样交给 SQLite 求值，返回命中的来源集合。

    用 SQLite 而不是 PG：本机没有 PostgreSQL，而这里只需要布尔语义
    （`IS NULL` / `IS NOT NULL` / `AND` / `OR`），与方言无关。
    """
    series_key, maintenance_item_id, project_id, task_item_id = row
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE TABLE archive ("
            "series_key TEXT, maintenance_item_id INTEGER, "
            "project_id INTEGER, task_item_id INTEGER, deleted_at TEXT)"
        )
        conn.execute(
            "INSERT INTO archive VALUES (?, ?, ?, ?, NULL)",
            row,
        )
        hits: set[str] = set()
        for source in SOURCES:
            sql = f"SELECT CASE WHEN ({_predicate_sql(source)}) THEN 1 ELSE 0 END FROM archive"
            if conn.execute(sql).fetchone()[0]:
                hits.add(source)
        assert conn.execute("SELECT count(*) FROM archive").fetchone()[0] == 1
        return hits
    finally:
        conn.close()


@pytest.mark.parametrize(
    "label,series_key,maintenance_item_id,project_id,task_item_id,expected",
    MATRIX,
    ids=MATRIX_IDS,
)
def test_sql_source_filter_hits_exactly_one_source(
    label: str,
    series_key: str | None,
    maintenance_item_id: int | None,
    project_id: int | None,
    task_item_id: int | None,
    expected: str,
) -> None:
    """每个形态只能命中一个来源（互斥 + 穷尽）。"""
    hits = _matched_sources((series_key, maintenance_item_id, project_id, task_item_id))
    assert hits == {expected}, f"{label}：命中 {hits}，期望只命中 {expected}"


@pytest.mark.parametrize(
    "label,series_key,maintenance_item_id,project_id,task_item_id,expected",
    MATRIX,
    ids=MATRIX_IDS,
)
def test_display_classifier_agrees_with_sql(
    label: str,
    series_key: str | None,
    maintenance_item_id: int | None,
    project_id: int | None,
    task_item_id: int | None,
    expected: str,
) -> None:
    """页面来源标签与筛选结果必须同源 —— 这条就是「显示维护生成、筛选当手工上传」的守卫。"""
    archive = SimpleNamespace(
        series_key=series_key,
        maintenance_item_id=maintenance_item_id,
        project_id=project_id,
        task_item_id=task_item_id,
    )
    assert archive_service.archive_source(archive) == expected, f"{label}：展示口径与 SQL 不一致"


def test_manual_source_never_matches_new_series_archives() -> None:
    """生产回归定点：series_key 维护档案不得再被「手工上传」筛出。"""
    assert _matched_sources(("M:2026:1", None, None, None)) == {"maintenance"}


def test_legacy_task_only_archive_stays_maintenance() -> None:
    """旧任务链路（仅 task_item_id）归维护生成 —— 不得因为「三列为空」落回手工上传。"""
    assert _matched_sources((None, None, None, 7)) == {"maintenance"}


def test_source_filter_keeps_soft_delete_guard() -> None:
    for source in SOURCES:
        assert "archive.deleted_at IS NULL" in _predicate_sql(source)


def test_allowlist_accepts_only_three_sources() -> None:
    pattern = archive_service.SOURCE_FILTER_PATTERN
    for value in SOURCES:
        assert re.fullmatch(pattern, value) is not None, value
    for legacy in ("annual", "adhoc", "task", "MANUAL", "maintenance2", ""):
        assert re.fullmatch(pattern, legacy) is None, legacy


def _query_pattern(func: object) -> str:
    """取 FastAPI `Query(pattern=...)` 的实际约束。

    pydantic v2 会把 `pattern` 收进 `FieldInfo.metadata`（`_PydanticGeneralMetadata`），
    不是 `.pattern` 属性 —— 两种形态都认。
    """
    default = inspect.signature(func).parameters["source"].default  # type: ignore[arg-type]
    direct = getattr(default, "pattern", None)
    if isinstance(direct, str) and direct:
        return direct
    for meta in getattr(default, "metadata", ()) or ():
        value = getattr(meta, "pattern", None)
        if isinstance(value, str) and value:
            return value
    raise AssertionError("source 参数的 Query 没有 pattern 约束")


@pytest.mark.parametrize(
    "func",
    [archives_endpoint.search_archives, archives_endpoint.export_archives],
    ids=["search", "export"],
)
def test_endpoints_share_single_source_allowlist(func: object) -> None:
    """搜索与导出共用一个白名单常量（历史上是两份逐字相同的字面量，必然漂移）。"""
    assert _query_pattern(func) == archive_service.SOURCE_FILTER_PATTERN


def test_endpoint_module_has_no_legacy_source_literal() -> None:
    source = inspect.getsource(archives_endpoint)
    assert "annual|adhoc|task|manual" not in source
    assert source.count("archive_service.SOURCE_FILTER_PATTERN") == 2


def test_repository_has_no_legacy_source_branches() -> None:
    source = inspect.getsource(archive_repository._apply_filters)
    for legacy in ('source == "annual"', 'source == "adhoc"', 'source == "task"'):
        assert legacy not in source, legacy


def test_no_duplicate_series_key_predicate_in_manual_branch() -> None:
    """`manual` 必须同时排除四条归属列 —— 少任何一条都会把某类档案误吞。"""
    manual = _predicate_sql("manual")
    for column in ("series_key", "maintenance_item_id", "project_id", "task_item_id"):
        assert f"archive.{column} IS NULL" in manual, column


def test_unknown_source_value_is_rejected_not_ignored() -> None:
    """未知／旧来源值必须显式拒绝 —— 静默忽略会让「筛选没生效」看起来像成功。

    `None` 与空串是**未选择**的两种写法（前端发 `undefined`），不参与判定，不算未知值。
    """
    for legacy in ("annual", "adhoc", "task", "MANUAL", "maintenance2"):
        with pytest.raises(ValueError):
            archive_repository._apply_filters(select(Archive), source=legacy)
    for unset in (None, ""):
        stmt = archive_repository._apply_filters(select(Archive), source=unset)
        # 只看 WHERE：`select(Archive)` 的列清单里本来就有 series_key
        assert "series_key" not in str(stmt.whereclause)


def test_build_search_filters_passes_source_through() -> None:
    """搜索与导出都经 `build_search_filters` 汇入同一个仓储判据。"""
    filters = archive_service.build_search_filters(
        keyword=None,
        name=None,
        archive_no=None,
        college_id=None,
        department_id=None,
        category_id=None,
        year=None,
        responsible_user_id=None,
        uploader_id=None,
        file_type=None,
        status=None,
        task_item_id=None,
        source="maintenance",
        conversion_status=None,
        created_from=None,
        created_to=None,
    )
    assert filters["source"] == "maintenance"
