"""Phase 68 迁移 `0052` 的结构守卫（**离线**，不需要 PostgreSQL）。

沿用 `test_phase64_migration_structure.py` 的**记录式假 `op`** 手法，把
`upgrade()` / `downgrade()` 跑一遍并断言「做了什么、按什么顺序做」。本迁移的顺序
**不能调换**——先把存量 `locked` 归一，才允许重建状态 CHECK（否则 CHECK 会拦住归一）：

    ... 回填 maintenance_item_id
    4. ADD CONSTRAINT ck_form_attachment_owner
    5. UPDATE status → finalized / draft（归一）
    6. DROP + ADD ck_maintenance_item_status（此时已无 locked 行）

守住三类事故：
1. **不可逆**：upgrade 加了列 / 索引 / 约束，downgrade 忘了删（回滚留垃圾）；
2. **与 ORM 不一致**：模型声明了 `ix_form_attachment_entry` / `ck_form_attachment_owner`，
   迁移没建（或名字不一致）；
3. **顺序颠倒**：归一排在重建 CHECK 之后 —— 真机会直接报 CHECK 违例。

TTL：迁移冻结后可删，但零成本、无数据库依赖，建议长期保留。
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
    / "0052_maintenance_unlock_attach.py"
)

_NEW_COLUMNS = {("archive_form_attachment", "maintenance_item_id")}
_NEW_INDEX = "ix_form_attachment_entry"
_NEW_CHECK = "ck_form_attachment_owner"
_NEW_FK = "fk_form_attachment_maintenance_item"

# 并集里必须保留的项目链路旧值
_LEGACY_ITEM_STATUSES = {
    "pending",
    "ready",
    "submitted",
    "reviewing",
    "rejected",
    "completed",
    "archived",
    "cancelled",
}
_MAINTENANCE_ITEM_STATUSES = {"draft", "finalized", "cancelled"}


class _FakeContext:
    """离线渲染伪装：`as_sql=True` 让 downgrade 跳过 orphan 计数查询。"""

    as_sql = True


class _OpRecorder:
    """把 Alembic 的 `op.*` 调用记成可断言的数据（含**顺序**）。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []
        self.created_indexes: dict[str, dict[str, Any]] = {}
        self.dropped_indexes: list[tuple[str, str | None]] = []
        self.created_checks: dict[str, dict[str, Any]] = {}
        self.created_fks: dict[str, dict[str, Any]] = {}
        self.dropped_constraints: list[tuple[str, str]] = []
        self.added_columns: list[tuple[str, str]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.altered_columns: list[tuple[str, str, bool | None]] = []
        self.executed: list[str] = []

    def _log(self, kind: str, payload: Any) -> None:
        self.events.append((kind, payload))

    # -- create ---------------------------------------------------------
    def add_column(self, table_name: str, column: Any, *args: Any, **kwargs: Any) -> None:
        self.added_columns.append((table_name, column.name))
        self._log("add_column", (table_name, column.name))

    def create_index(
        self, name: str, table_name: str, columns: Any = None, **kwargs: Any
    ) -> None:
        self.created_indexes[name] = {"table": table_name, **kwargs}
        self._log("create_index", name)

    def create_check_constraint(
        self, name: str, table_name: str, condition: Any = None, **kwargs: Any
    ) -> None:
        self.created_checks[name] = {"table": table_name, "condition": str(condition)}
        self._log("create_check_constraint", name)

    def create_foreign_key(
        self,
        name: str,
        source: str,
        referent: str,
        local_cols: Any = None,
        remote_cols: Any = None,
        **kwargs: Any,
    ) -> None:
        self.created_fks[name] = {"source": source, "referent": referent, **kwargs}
        self._log("create_foreign_key", name)

    def alter_column(self, table_name: str, column_name: str, **kwargs: Any) -> None:
        self.altered_columns.append((table_name, column_name, kwargs.get("nullable")))
        self._log("alter_column", (table_name, column_name, kwargs.get("nullable")))

    # -- drop -----------------------------------------------------------
    def drop_column(self, table_name: str, column_name: str, **kwargs: Any) -> None:
        self.dropped_columns.append((table_name, column_name))
        self._log("drop_column", (table_name, column_name))

    def drop_index(self, name: str, table_name: str | None = None, **kwargs: Any) -> None:
        self.dropped_indexes.append((name, table_name))
        self._log("drop_index", name)

    def drop_constraint(
        self, name: str, table_name: str, type_: str | None = None, **kwargs: Any
    ) -> None:
        self.dropped_constraints.append((name, table_name))
        self._log("drop_constraint", name)

    # -- raw SQL / context ----------------------------------------------
    def execute(self, sqltext: Any, **kwargs: Any) -> None:
        self.executed.append(str(sqltext))
        self._log("execute", str(sqltext))

    def get_context(self) -> _FakeContext:
        return _FakeContext()

    # -- helpers --------------------------------------------------------
    def executed_sql(self) -> str:
        return "\n".join(self.executed)

    def first_event(self, kind: str, needle: str) -> int:
        for i, (k, payload) in enumerate(self.events):
            if k == kind and needle in str(payload):
                return i
        raise AssertionError(f"未找到事件 {kind}({needle!r})")


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0052_structure", _MIGRATION_PATH)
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
    assert up.dropped_columns == []
    assert up.dropped_indexes == []
    assert up.dropped_constraints == [("ck_maintenance_item_status", "maintenance_item")]


def test_downgrade_is_reductive(down: _OpRecorder) -> None:
    """downgrade 只删不加，唯一例外是把维护项状态约束加回旧口径。"""
    assert down.added_columns == []
    assert down.created_indexes == {}
    assert set(down.created_checks) == {"ck_maintenance_item_status"}


def test_columns_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    assert set(up.added_columns) == _NEW_COLUMNS
    assert set(down.dropped_columns) == _NEW_COLUMNS


def test_indexes_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 建的每个索引，downgrade 都必须删掉（否则回滚留垃圾）。"""
    assert set(up.created_indexes) == {name for name, _ in down.dropped_indexes}


def test_foreign_key_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    assert set(up.created_fks) == {_NEW_FK}
    assert up.created_fks[_NEW_FK]["source"] == "archive_form_attachment"
    assert up.created_fks[_NEW_FK]["referent"] == "maintenance_item"
    assert (_NEW_FK, "archive_form_attachment") in down.dropped_constraints


def test_instance_id_relaxed_to_nullable(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 放开 `instance_id`（「仅附件」年度没有实例），downgrade 收回 NOT NULL。"""
    assert ("archive_form_attachment", "instance_id", True) in up.altered_columns
    assert ("archive_form_attachment", "instance_id", False) in down.altered_columns


# --------------------------------------------------- 2. 与 ORM 模型一致


def test_new_objects_exist_in_model(up: _OpRecorder) -> None:
    """迁移建的列 / 索引 / 约束必须都在 ORM 模型里声明（两边不能各说各话）。"""
    table = Base.metadata.tables["archive_form_attachment"]
    assert "maintenance_item_id" in table.columns
    assert table.columns["instance_id"].nullable is True

    model_indexes = {index.name for index in table.indexes}
    assert _NEW_INDEX in model_indexes
    assert _NEW_INDEX in up.created_indexes

    model_checks = {c.name for c in table.constraints if c.name}
    assert _NEW_CHECK in model_checks
    assert _NEW_CHECK in up.created_checks


def test_orm_statuses_drop_locked() -> None:
    """ORM 的维护档案状态集合必须已去掉 `locked`（三态）。"""
    from app.models import maintenance

    assert set(maintenance.MAINTENANCE_ITEM_STATUSES) == _MAINTENANCE_ITEM_STATUSES
    assert "locked" not in maintenance.MAINTENANCE_ITEM_STATUSES


# --------------------------------------------- 3. 状态约束与顺序


def test_item_status_constraint_drops_locked(up: _OpRecorder, down: _OpRecorder) -> None:
    """upgrade 的并集去 `locked` 且保留全部旧值；downgrade 把 `locked` 加回。"""
    created = up.created_checks["ck_maintenance_item_status"]["condition"]
    for status in _LEGACY_ITEM_STATUSES | _MAINTENANCE_ITEM_STATUSES:
        assert f"'{status}'" in created, f"状态约束漏了 {status!r}"
    assert "'locked'" not in created

    reverted = down.created_checks["ck_maintenance_item_status"]["condition"]
    assert "'locked'" in reverted


def test_backfill_runs_before_owner_check(up: _OpRecorder) -> None:
    """回填 `maintenance_item_id` 必须排在加 `ck_form_attachment_owner` 之前。"""
    backfill = up.first_event("execute", "SET maintenance_item_id = m.id")
    owner_check = up.first_event("create_check_constraint", _NEW_CHECK)
    assert backfill < owner_check


def test_normalize_runs_before_shrinking_status_check(up: _OpRecorder) -> None:
    """`locked` 归一必须排在重建状态 CHECK 之前，否则 CHECK 会拦住归一。"""
    normalize = up.first_event("execute", "SET status = 'finalized'")
    shrink = up.first_event("drop_constraint", "ck_maintenance_item_status")
    assert normalize < shrink
    # 两条 UPDATE 都在，且第二条不带条件收尾（空年度 → draft）
    draft = up.first_event("execute", "SET status = 'draft' WHERE status = 'locked'")
    assert normalize < draft < shrink


def test_backfill_targets_maintenance_instances_only(up: _OpRecorder) -> None:
    """回填 JOIN 走 `maintenance_item.form_instance_id` —— 项目实例（task_item_id）天然不命中。"""
    sql = up.executed_sql()
    assert "JOIN maintenance_item m ON m.form_instance_id = i.id" in sql
    assert "a.maintenance_item_id IS NULL" in sql
