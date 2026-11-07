"""Phase 64 迁移 `0051` 的结构守卫（**离线**，不需要 PostgreSQL）。

本机没有 PostgreSQL，无法真跑 `alembic upgrade head`。这个文件用**记录式假 `op`**
把 `upgrade()` / `downgrade()` 跑一遍，把迁移「做了什么」拆成可断言的数据，从而离线守住三类事故：

1. **不可逆**：upgrade 建了、downgrade 忘了删（回滚时留垃圾表/列/索引）；
2. **与模型不一致**：模型声明了索引、迁移没建（或反之名不对）——
   这类问题只会在运行时暴露成「索引不存在」或「唯一约束失效」；
3. **部分唯一索引谓词写错/漏写**：`uq_archive_series_key` 少了
   `WHERE series_key IS NOT NULL AND deleted_at IS NULL`，就会把 `series_key IS NULL`
   的历史行也纳入唯一约束，直接卡住回填。

配合 `test_phase64_migration_series_key.py`（口径守卫）一起构成迁移的离线门禁。
TTL：迁移冻结后可删，但**建议长期保留**——零成本、无数据库依赖。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import app.models  # noqa: F401  确保所有模型注册进 Base.metadata
from app.models.base import Base

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "0051_maintenance_archive_rework.py"
)

# Phase 64 在既有表上新增的列
_EXPECTED_NEW_COLUMNS = {
    ("archive", "series_key"),
    ("archive", "lifecycle_status"),
    ("archive_form_attachment", "deleted_at"),
    ("archive_form_attachment", "deleted_by"),
    ("archive_form_attachment", "revision_id"),
}

_OLD_ITEM_STATUSES = {
    "pending",
    "ready",
    "submitted",
    "reviewing",
    "rejected",
    "completed",
    "archived",
    "cancelled",
}
_NEW_ITEM_STATUSES = {"draft", "finalized", "locked"}


class _OpRecorder:
    """把 Alembic 的 `op.*` 调用记成可断言的数据。"""

    def __init__(self) -> None:
        self.created_tables: list[str] = []
        self.dropped_tables: list[str] = []
        self.added_columns: list[tuple[str, str]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.created_indexes: dict[str, dict[str, Any]] = {}
        self.dropped_indexes: list[tuple[str, str | None]] = []
        self.created_checks: dict[str, dict[str, Any]] = {}
        self.dropped_constraints: list[tuple[str, str]] = []
        self.executed: list[str] = []

    # -- create ---------------------------------------------------------
    def create_table(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.created_tables.append(name)

    def create_index(
        self, name: str, table_name: str, columns: Any = None, **kwargs: Any
    ) -> None:
        self.created_indexes[name] = {"table": table_name, **kwargs}

    def add_column(self, table_name: str, column: Any, *args: Any, **kwargs: Any) -> None:
        self.added_columns.append((table_name, column.name))

    def create_check_constraint(
        self, name: str, table_name: str, condition: Any = None, **kwargs: Any
    ) -> None:
        self.created_checks[name] = {"table": table_name, "condition": str(condition)}

    # -- drop -----------------------------------------------------------
    def drop_table(self, name: str, **kwargs: Any) -> None:
        self.dropped_tables.append(name)

    def drop_index(self, name: str, table_name: str | None = None, **kwargs: Any) -> None:
        self.dropped_indexes.append((name, table_name))

    def drop_column(self, table_name: str, column_name: str, **kwargs: Any) -> None:
        self.dropped_columns.append((table_name, column_name))

    def drop_constraint(
        self, name: str, table_name: str, type_: str | None = None, **kwargs: Any
    ) -> None:
        self.dropped_constraints.append((name, table_name))

    # -- raw SQL --------------------------------------------------------
    def execute(self, sqltext: Any, **kwargs: Any) -> None:
        self.executed.append(str(sqltext))

    # -- helpers --------------------------------------------------------
    def indexes_created_on(self, table: str) -> set[str]:
        return {n for n, meta in self.created_indexes.items() if meta["table"] == table}

    def executed_sql(self) -> str:
        return "\n".join(self.executed)


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0051_structure", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def migration() -> ModuleType:
    return _load_migration()


def _record(monkeypatch: pytest.MonkeyPatch, migration: ModuleType, which: str) -> _OpRecorder:
    recorder = _OpRecorder()
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, which)()
    return recorder


@pytest.fixture()
def up(monkeypatch: pytest.MonkeyPatch, migration: ModuleType) -> _OpRecorder:
    return _record(monkeypatch, migration, "upgrade")


@pytest.fixture()
def down(monkeypatch: pytest.MonkeyPatch, migration: ModuleType) -> _OpRecorder:
    return _record(monkeypatch, migration, "downgrade")


# --------------------------------------------------------------- 1. 可逆性


def test_upgrade_is_additive(up: _OpRecorder) -> None:
    """upgrade 只加不删，唯一例外是重建维护项状态的 CHECK 约束。"""
    assert up.dropped_tables == []
    assert up.dropped_columns == []
    assert up.dropped_indexes == []
    assert up.dropped_constraints == [("ck_maintenance_item_status", "maintenance_item")]


def test_downgrade_is_reductive(down: _OpRecorder) -> None:
    """downgrade 只删不加，唯一例外是把维护项状态约束缩回旧口径。"""
    assert down.created_tables == []
    assert down.added_columns == []
    assert down.created_indexes == {}
    assert set(down.created_checks) == {"ck_maintenance_item_status"}


def test_indexes_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 建的每个索引，downgrade 都必须删掉（否则回滚留垃圾）。"""
    assert set(up.created_indexes) == {name for name, _ in down.dropped_indexes}


def test_columns_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 加的每一列，downgrade 都必须删掉，且集合与预期一致。"""
    assert set(up.added_columns) == _EXPECTED_NEW_COLUMNS
    assert set(down.dropped_columns) == _EXPECTED_NEW_COLUMNS


def test_table_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    assert up.created_tables == ["archive_revision"]
    assert down.dropped_tables == ["archive_revision"]


# --------------------------------------------------- 2. 与 ORM 模型一致


def test_archive_revision_indexes_match_model(up: _OpRecorder) -> None:
    """新表 `archive_revision` 的索引必须与模型声明**完全一致**（名字级）。"""
    model_names = {index.name for index in Base.metadata.tables["archive_revision"].indexes}
    assert up.indexes_created_on("archive_revision") == model_names
    assert model_names == {
        "uq_revision_item_no",
        "ix_revision_archive",
        "ix_revision_item",
        "ix_revision_pdf",
    }


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("archive", {"uq_archive_series_key", "ix_archive_lifecycle"}),
        (
            "archive_form_attachment",
            {"ix_form_attachment_revision", "ix_form_attachment_deleted"},
        ),
        ("maintenance_item", {"ix_maintenance_item_archive_year"}),
    ],
)
def test_new_indexes_exist_in_model(
    up: _OpRecorder, table: str, expected: set[str]
) -> None:
    """Phase 64 新增的索引必须既被迁移创建、也存在于模型（两边不能各说各话）。"""
    created = up.indexes_created_on(table)
    assert expected <= created
    model_names = {index.name for index in Base.metadata.tables[table].indexes}
    assert expected <= model_names


# ------------------------------------------- 3. 部分唯一索引的谓词与唯一性


@pytest.mark.parametrize("index_name", ["uq_archive_series_key", "uq_revision_item_no"])
def test_partial_unique_index_predicate_matches_model(
    up: _OpRecorder, index_name: str
) -> None:
    """部分唯一索引的 WHERE 谓词与 unique 标志必须和模型一致。

    少了 `WHERE ...` 会把这些列为 NULL 的历史行也纳入唯一约束，回填直接失败。
    """
    created = up.created_indexes[index_name]
    assert created.get("unique") is True

    model_index = next(
        index
        for index in Base.metadata.tables[created["table"]].indexes
        if index.name == index_name
    )
    assert model_index.unique is True

    where = created.get("postgresql_where")
    assert where is not None, f"{index_name} 缺少 postgresql_where 谓词"
    model_where = model_index.dialect_options["postgresql"].get("where")
    assert " ".join(str(where).split()) == " ".join(str(model_where).split())


# --------------------------------------------- 4. 状态约束是「并集」不误伤


def test_item_status_constraint_is_superset(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 的状态约束必须同时含旧值与新值（并集），downgrade 缩回旧值。"""
    created = up.created_checks["ck_maintenance_item_status"]["condition"]
    for status in _OLD_ITEM_STATUSES | _NEW_ITEM_STATUSES:
        assert f"'{status}'" in created, f"状态约束漏了 {status!r}"

    reverted = down.created_checks["ck_maintenance_item_status"]["condition"]
    for status in _OLD_ITEM_STATUSES:
        assert f"'{status}'" in reverted
    for status in _NEW_ITEM_STATUSES:
        assert f"'{status}'" not in reverted, f"回滚后的旧约束不应含 {status!r}"


def test_status_backfill_matches_runtime_aliases(up: _OpRecorder) -> None:
    """状态归一的映射必须与运行时 `_STATUS_ALIASES` **完全一致**（漏一个就有一批行状态不对）。"""
    import re

    from app.services import archive_entry_service

    sql = up.executed_sql()
    pairs = dict(re.findall(r"WHEN '(\w+)'\s+THEN '(\w+)'", sql))
    # 0051 只覆盖「项目旧值 → 维护档案三态」；运行时 `_STATUS_ALIASES` 是它的**超集**
    # （Phase 68 又加了 `locked → finalized` 的读时兜底，存量由 0052 负责清理）。
    assert pairs.items() <= archive_entry_service._STATUS_ALIASES.items()
    # 只归一维护档案的年度记录，且不重复归一已合规的值
    assert "archive_type = 'MAINTENANCE'" in sql
    assert "mi.status NOT IN ('draft','finalized','locked','cancelled')" in sql
