"""Phase 69 迁移 `0053` 的结构守卫 + 存量回填逻辑（**离线**，不需要 PostgreSQL）。

沿用 `test_phase68_migration_structure.py` 的**记录式假 `op`** 手法。本迁移很轻（只加两列 +
一个 CHECK），但要守住三件事：

1. **可逆**：upgrade 加的列 / 约束，downgrade 必须全删（回滚不留垃圾）；
2. **与 ORM 一致**：模型声明的 `config_json` / `config_status` / `ck_archive_config_status`
   迁移必须建，且名字一致；
3. **回填保守**：只回填 `archive_type='PROJECT'` 且 `config_json` 为空的行；只写**有值**的字段；
   来源按立项人角色判 `COLLEGE` / `DEPARTMENT`；存量一律置 `configuring`（**不**直接置
   `configured` —— 老项目多半是系统兜底 deadline，误判「已配置」会让配置页看着没事其实没配完）。

回填用例走 `as_sql=False` + 假 `bind`，按脚本喂查询结果，不需要真库。

TTL：迁移冻结后可删，但零成本、无数据库依赖，建议长期保留。
"""

from __future__ import annotations

import importlib.util
import json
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
    / "0053_project_field_config.py"
)

_NEW_COLUMNS = {("archive", "config_json"), ("archive", "config_status")}
_NEW_CHECK = "ck_archive_config_status"
_CONFIG_STATUSES = {"pending_config", "configuring", "configured"}


class _FakeContext:
    """`op.get_context()` 的替身：`as_sql=True` 时迁移跳过取数（离线渲染）。"""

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
    """按脚本顺序返回查询结果的假连接（脚本用尽后返回空）。"""

    def __init__(self, script: list[list[Any]]) -> None:
        self._script = list(script)
        self.queries: list[tuple[str, Any]] = []

    def execute(self, stmt: Any, params: Any = None) -> _FakeResult:
        self.queries.append((str(stmt), params))
        return _FakeResult(self._script.pop(0) if self._script else [])

    def sql_text(self) -> str:
        return "\n".join(q for q, _ in self.queries)

    def update_payloads(self) -> list[dict[str, Any]]:
        """取出所有 UPDATE 语句的 `:payload` 参数，反序列化成 dict。

        回填的 UPDATE 走 `bind.execute`（不是 `op.execute`），所以要从连接侧读。
        """
        out: list[dict[str, Any]] = []
        for sql, params in self.queries:
            if "UPDATE archive" in sql and params and "payload" in params:
                out.append(json.loads(params["payload"]))
        return out


class _OpRecorder:
    """把 Alembic 的 `op.*` 调用记成可断言的数据（含**顺序**）。"""

    def __init__(self, *, as_sql: bool = True, bind: _FakeBind | None = None) -> None:
        self.as_sql = as_sql
        self._bind = bind
        self.events: list[tuple[str, Any]] = []
        self.added_columns: list[tuple[str, str]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.created_checks: dict[str, dict[str, Any]] = {}
        self.dropped_constraints: list[tuple[str, str]] = []
        self.executed: list[tuple[str, Any]] = []

    def _log(self, kind: str, payload: Any) -> None:
        self.events.append((kind, payload))

    # -- create ---------------------------------------------------------
    def add_column(self, table_name: str, column: Any, *args: Any, **kwargs: Any) -> None:
        self.added_columns.append((table_name, column.name))
        self._log("add_column", (table_name, column.name))

    def create_check_constraint(
        self, name: str, table_name: str, condition: Any = None, **kwargs: Any
    ) -> None:
        self.created_checks[name] = {"table": table_name, "condition": str(condition)}
        self._log("create_check_constraint", name)

    # -- drop -----------------------------------------------------------
    def drop_column(self, table_name: str, column_name: str, **kwargs: Any) -> None:
        self.dropped_columns.append((table_name, column_name))
        self._log("drop_column", (table_name, column_name))

    def drop_constraint(
        self, name: str, table_name: str, type_: str | None = None, **kwargs: Any
    ) -> None:
        self.dropped_constraints.append((name, table_name))
        self._log("drop_constraint", name)

    # -- raw SQL / context ----------------------------------------------
    def execute(self, sqltext: Any, **kwargs: Any) -> None:
        self.executed.append((str(sqltext), kwargs.get("params")))
        self._log("execute", str(sqltext))

    def get_context(self) -> _FakeContext:
        return _FakeContext(self.as_sql)

    def get_bind(self) -> _FakeBind:
        assert self._bind is not None, "本用例未配置假 bind"
        return self._bind

    # -- helpers --------------------------------------------------------
    def first_event(self, kind: str, needle: str) -> int:
        for i, (k, payload) in enumerate(self.events):
            if k == kind and needle in str(payload):
                return i
        raise AssertionError(f"未找到事件 {kind}({needle!r})")


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0053_structure", _MIGRATION_PATH)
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


def test_upgrade_is_purely_additive(up: _OpRecorder) -> None:
    """upgrade 只加不删。"""
    assert up.dropped_columns == []
    assert up.dropped_constraints == []


def test_downgrade_is_purely_reductive(down: _OpRecorder) -> None:
    """downgrade 只删不加。"""
    assert down.added_columns == []
    assert down.created_checks == {}


def test_columns_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    assert set(up.added_columns) == _NEW_COLUMNS
    assert set(down.dropped_columns) == _NEW_COLUMNS


def test_check_constraint_round_trip(up: _OpRecorder, down: _OpRecorder) -> None:
    assert _NEW_CHECK in up.created_checks
    assert (_NEW_CHECK, "archive") in down.dropped_constraints


def test_check_precedes_nothing_else(up: _OpRecorder) -> None:
    """两列都加完才建 CHECK（约束引用的是新列，顺序反了会建不起来）。"""
    json_at = up.first_event("add_column", "config_json")
    status_at = up.first_event("add_column", "config_status")
    check_at = up.first_event("create_check_constraint", _NEW_CHECK)
    assert json_at < check_at and status_at < check_at


# --------------------------------------------------- 2. 与 ORM 模型一致


def test_new_columns_exist_in_model(up: _OpRecorder) -> None:
    """迁移建的列 / 约束必须都在 ORM 模型里声明（两边不能各说各话）。"""
    table = Base.metadata.tables["archive"]
    assert "config_json" in table.columns
    assert "config_status" in table.columns
    # 两列都可空 —— 存量行不写也合法（无法判断来源时不强填）
    assert table.columns["config_json"].nullable is True
    assert table.columns["config_status"].nullable is True

    model_checks = {c.name for c in table.constraints if c.name}
    assert _NEW_CHECK in model_checks
    assert _NEW_CHECK in up.created_checks


def test_config_status_enum_matches_check(up: _OpRecorder) -> None:
    """CHECK 里的三值必须与落档 §3.4 一致（pending_config/configuring/configured）。"""
    condition = up.created_checks[_NEW_CHECK]["condition"]
    for status in _CONFIG_STATUSES:
        assert f"'{status}'" in condition, f"约束漏了 {status!r}"
    assert "config_status IS NULL OR" in condition  # 允许 NULL（存量 / 维护档案）


# --------------------------------------------------- 3. 存量回填逻辑


def test_backfill_skipped_in_offline_mode(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """`--sql` 离线渲染下 `get_bind()` 不可用 → 回填必须整体跳过，不影响 DDL。"""
    recorder = _record(monkeypatch, migration, "upgrade", as_sql=True, bind=_FakeBind([]))
    assert recorder.executed == []


def test_backfill_only_touches_project_archives(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """回填必须限定 `archive_type='PROJECT'` 且 `config_json` 为空（不碰维护档案 / 已回填行）。"""
    bind = _FakeBind([[]])  # 首查返回空 → 直接 return
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "a.archive_type = 'PROJECT'" in sql
    assert "a.config_json IS NULL OR a.config_json = CAST('{}' AS jsonb)" in sql
    assert bind.update_payloads() == []


def test_backfill_marks_college_source(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """学院 / 超管立项 → 有值的字段来源记 `COLLEGE`（锁）。"""
    bind = _FakeBind(
        [
            [(1, "FORM_ONLY", 10, [1, 11], "2026-12-31", 12)],  # 项目行
            [(12,)],  # 立项人命中 COLLEGE_ADMIN / SUPER_ADMIN
            [(1, 8)],  # OWNER 成员
            [],  # UPDATE
        ]
    )
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)

    payloads = bind.update_payloads()
    assert len(payloads) == 1
    values, sources = payloads[0]["values"], payloads[0]["sources"]
    assert values == {
        "archive_mode": "FORM_ONLY",
        "category_id": 10,
        "form_ids": [1, 11],
        "deadline": "2026-12-31",
        "owner_user_id": 8,
    }
    assert set(sources) == set(values)  # 有值才记来源
    assert all(s["source"] == "COLLEGE" for s in sources.values())
    assert all(s["by"] == 12 for s in sources.values())


def test_backfill_marks_department_source_and_skips_empty(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    """教研室立项 → `DEPARTMENT`（不锁）；没值的字段**不写 key**（= 未配置、可改）。"""
    bind = _FakeBind(
        [
            [(2, "ATTACHMENT_ONLY", None, None, None, 7)],  # 无栏目 / 无表 / 无截止
            [],  # 立项人未命中学院角色
            [],  # 没有 OWNER 成员
            [],  # UPDATE
        ]
    )
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)

    payloads = bind.update_payloads()
    assert len(payloads) == 1
    values, sources = payloads[0]["values"], payloads[0]["sources"]
    assert values == {"archive_mode": "ATTACHMENT_ONLY"}
    assert sources["archive_mode"]["source"] == "DEPARTMENT"


def test_backfill_never_sets_configured(monkeypatch: pytest.MonkeyPatch, migration: ModuleType) -> None:
    """存量一律置 `configuring`，**不**直接置 `configured`（防系统兜底 deadline 误判）。"""
    bind = _FakeBind(
        [
            [(3, "FORM_ONLY", 10, [1], "2026-12-31", 12)],
            [(12,)],
            [(3, 8)],
            [],
        ]
    )
    _ = _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "config_status = 'configuring'" in sql
    assert "config_status = 'configured'" not in sql


def test_backfill_does_not_infer_remark(monkeypatch: pytest.MonkeyPatch, migration: ModuleType) -> None:
    """说明不回填 —— 存量「谁写的」无从判断，按方案 §8「无法判断来源 → 不锁」。"""
    bind = _FakeBind(
        [
            [(4, "FORM_ONLY", 10, [1], "2026-12-31", 12)],
            [(12,)],
            [(4, 8)],
            [],
        ]
    )
    _record(monkeypatch, migration, "upgrade", as_sql=False, bind=bind)
    sql = bind.sql_text()
    assert "description" not in sql
    assert "remark" not in bind.update_payloads()[0]["values"]
