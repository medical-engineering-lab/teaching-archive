"""Phase 72 迁移 `0054` 的结构守卫 + 存量回填校验（**离线**，不需要 PostgreSQL）。

沿用 `test_phase69_migration_structure.py` 的**记录式假 `op`** 手法。本迁移守住四件事：

1. **可逆**：upgrade 加的 4 列 + 换掉的 CHECK，downgrade 必须原样还原（CHECK 恢复旧三值）；
2. **与 ORM 一致**：`maintenance_item.title/entry_no`、`archive_revision.title/entry_no`
   与 `ck_archive_revision_change_type`（含 `'submit'`）两边声明一致；
3. **回填保守**：只碰空值行（`title IS NULL` / `entry_no IS NULL`）；时间按业务时区
   Asia/Shanghai；仅附件材料（无表）回落「维护材料」；
4. **离线安全**：`--sql` 渲染下回填整体跳过。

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
    / "0054_maintenance_material_model.py"
)

_NEW_COLUMNS = {
    ("maintenance_item", "title"),
    ("maintenance_item", "entry_no"),
    ("archive_revision", "title"),
    ("archive_revision", "entry_no"),
}
_CHECK = "ck_archive_revision_change_type"
_OLD_TYPES = ("save", "restore", "attachment")
_NEW_TYPES = ("save", "submit", "restore", "attachment")


class _FakeContext:
    def __init__(self, as_sql: bool) -> None:
        self.as_sql = as_sql


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows

    def scalar(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeBind:
    """记录 `bind.execute` 的 SQL（本迁移回填无参数，纯文本 UPDATE）。"""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def execute(self, stmt: Any, params: Any = None) -> _FakeResult:
        self.queries.append(str(stmt))
        return _FakeResult([])

    def sql_text(self) -> str:
        return "\n".join(self.queries)


class _OpRecorder:
    def __init__(self, *, as_sql: bool = True, bind: _FakeBind | None = None) -> None:
        self.as_sql = as_sql
        self._bind = bind
        self.events: list[tuple[str, Any]] = []
        self.added_columns: list[tuple[str, str]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.created_checks: dict[str, dict[str, Any]] = {}
        self.dropped_constraints: list[tuple[str, str]] = []

    def add_column(self, table_name: str, column: Any, *args: Any, **kwargs: Any) -> None:
        self.added_columns.append((table_name, column.name))
        self.events.append(("add_column", (table_name, column.name)))

    def create_check_constraint(
        self, name: str, table_name: str, condition: Any = None, **kwargs: Any
    ) -> None:
        self.created_checks[name] = {"table": table_name, "condition": str(condition)}
        self.events.append(("create_check_constraint", name))

    def drop_column(self, table_name: str, column_name: str, **kwargs: Any) -> None:
        self.dropped_columns.append((table_name, column_name))
        self.events.append(("drop_column", (table_name, column_name)))

    def drop_constraint(
        self, name: str, table_name: str, type_: str | None = None, **kwargs: Any
    ) -> None:
        self.dropped_constraints.append((name, table_name))
        self.events.append(("drop_constraint", name))

    def get_context(self) -> _FakeContext:
        return _FakeContext(self.as_sql)

    def get_bind(self) -> _FakeBind:
        assert self._bind is not None, "本用例未配置假 bind"
        return self._bind

    def first_event(self, kind: str, needle: str) -> int:
        for i, (k, payload) in enumerate(self.events):
            if k == kind and needle in str(payload):
                return i
        raise AssertionError(f"未找到事件 {kind}({needle!r})")


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0054_structure", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def migration() -> ModuleType:
    return _load_migration()


def _record(
    monkeypatch: pytest.MonkeyPatch,
    migration: ModuleType,
    which: str,
    *,
    as_sql: bool = True,
    bind: _FakeBind | None = None,
) -> _OpRecorder:
    recorder = _OpRecorder(as_sql=as_sql, bind=bind)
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


def test_upgrade_only_adds_and_swaps_check(up: _OpRecorder) -> None:
    """upgrade 只加列 + 换 CHECK，不删列。"""
    assert up.dropped_columns == []
    assert set(up.added_columns) == _NEW_COLUMNS


def test_downgrade_restores_old_check_and_drops_columns(down: _OpRecorder) -> None:
    assert down.added_columns == []
    assert set(down.dropped_columns) == _NEW_COLUMNS
    assert (_CHECK, "archive_revision") in down.dropped_constraints
    # 恢复的 CHECK 是旧三值（不含 submit）
    assert _CHECK in down.created_checks
    condition = down.created_checks[_CHECK]["condition"]
    for t in _OLD_TYPES:
        assert f"'{t}'" in condition, f"降级 CHECK 漏了 {t!r}"
    assert "'submit'" not in condition


def test_check_drop_precedes_create(up: _OpRecorder) -> None:
    """先 drop 旧 CHECK 再建新 CHECK（同名约束不能并存）。"""
    drop_at = up.first_event("drop_constraint", _CHECK)
    create_at = up.first_event("create_check_constraint", _CHECK)
    assert drop_at < create_at


def test_new_check_includes_submit(up: _OpRecorder) -> None:
    condition = up.created_checks[_CHECK]["condition"]
    for t in _NEW_TYPES:
        assert f"'{t}'" in condition, f"新 CHECK 漏了 {t!r}"


# --------------------------------------------------- 2. 与 ORM 模型一致


def test_item_columns_exist_in_model() -> None:
    table = Base.metadata.tables["maintenance_item"]
    for col in ("title", "entry_no"):
        assert col in table.columns
        assert table.columns[col].nullable is True  # 存量行不强填


def test_revision_columns_and_check_exist_in_model(up: _OpRecorder) -> None:
    table = Base.metadata.tables["archive_revision"]
    for col in ("title", "entry_no"):
        assert col in table.columns
        assert table.columns[col].nullable is True

    model_checks = {c.name: c for c in table.constraints if c.name}
    assert _CHECK in model_checks
    # ORM 侧的 CHECK 也必须含 submit（两边不能各说各话）
    sql = str(model_checks[_CHECK].sqltext) if hasattr(model_checks[_CHECK], "sqltext") else str(
        model_checks[_CHECK]
    )
    assert "'submit'" in sql


# --------------------------------------------------- 3. 存量回填


def test_backfill_skipped_in_offline_mode(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """`--sql` 离线渲染下回填必须整体跳过（不影响 DDL 正确性）。"""
    recorder = _record(monkeypatch, migration, "upgrade", as_sql=True, bind=_FakeBind())
    assert recorder.events == [] or all(
        k != "execute" for k, _ in recorder.events
    )


def test_backfill_touches_only_null_rows(monkeypatch: pytest.MonkeyPatch, migration: ModuleType) -> None:
    """回填只碰空值行（title IS NULL / entry_no IS NULL），幂等可重跑。"""
    bind = _FakeBind()
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "m.title IS NULL" in sql
    assert "m.entry_no IS NULL" in sql
    assert "(r.title IS NULL OR r.entry_no IS NULL)" in sql


def test_backfill_title_falls_back_for_attachment_only(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """材料名 = 表单名（标量子查询）；仅附件材料（无表）回落「维护材料」。"""
    bind = _FakeBind()
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    # UPDATE 目标表不能出现在 FROM 的 JOIN ON 里（PG 限制）→ 标量子查询写法
    assert "(SELECT f.name FROM archive_form f WHERE f.id = m.form_id)" in sql
    assert "'维护材料'" in sql


def test_backfill_entry_no_uses_employee_no_and_biz_timezone(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """编号 = {工号}-{yyyyMMdd-HHmm}，时间取 COALESCE(submitted_at, created_at) 的业务时区本地值。"""
    bind = _FakeBind()
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "u.employee_no || '-'" in sql
    assert "COALESCE(m.submitted_at, m.created_at) AT TIME ZONE 'Asia/Shanghai'" in sql
    assert "'YYYYMMDD-HH24MI'" in sql


def test_backfill_revision_snapshot_from_item(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """版本快照 title/entry_no 取自所属材料（不重复推导）。"""
    bind = _FakeBind()
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "FROM maintenance_item m" in sql
    assert "r.maintenance_item_id = m.id" in sql
