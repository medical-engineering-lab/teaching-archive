"""Phase 130 迁移 `0058` 的结构守卫（**离线**，不需要 PostgreSQL）。

沿用 `test_phase72_migration_structure.py` 的**记录式假 `op`** 手法。本迁移守住三件事：

1. **可逆**：upgrade 加的那一列，downgrade 必须原样还原（且不误删别的列）；
2. **与 ORM 一致**：`maintenance_item.amend_round_id` 模型侧存在、可空（存量行全 NULL）；
3. **刻意不带 FK**：它是「弱引用」（指向 `review_record.id`，与 `archive.prev_status` 同款
   惯例）—— 带上 FK 会在锚点记录被清理时挡住材料行。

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
    / "0058_material_amend_round.py"
)
_COLUMN = "amend_round_id"
_TABLE = "maintenance_item"


class _OpRecorder:
    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []
        self.dropped: list[tuple[str, str]] = []
        self.created_constraints: list[str] = []
        self.created_indexes: list[str] = []
        self.events: list[str] = []

    def add_column(self, table_name: str, column: Any, *a: Any, **k: Any) -> None:  # noqa: ARG002
        self.added.append((table_name, column.name))
        self.events.append(f"add_column:{column.name}")

    def drop_column(self, table_name: str, name: str, **k: Any) -> None:  # noqa: ARG002
        self.dropped.append((table_name, name))
        self.events.append(f"drop_column:{name}")

    def create_check_constraint(self, name: str, *a: Any, **k: Any) -> None:  # noqa: ARG002
        self.created_constraints.append(name)

    def create_index(self, name: str, *a: Any, **k: Any) -> None:  # noqa: ARG002
        self.created_indexes.append(name)


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0058_structure", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def migration() -> ModuleType:
    return _load_migration()


def _record(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType, which: str
) -> _OpRecorder:
    recorder = _OpRecorder()
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, which)()
    return recorder


def test_revision_chain_points_at_0057(migration: ModuleType) -> None:
    assert migration.revision == "0058_material_amend_round"
    assert migration.down_revision == "0057_review_amend_discard"


def test_upgrade_adds_only_the_new_column(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    up = _record(monkeypatch, migration, "upgrade")
    assert up.dropped == []
    assert up.added == [(_TABLE, _COLUMN)]
    # 不加 CHECK（该列是弱引用，值域由 `review_record.id` 决定，不写死枚举）
    assert up.created_constraints == []


def test_downgrade_drops_exactly_that_column(
    monkeypatch: pytest.MonkeyPatch, migration: ModuleType
) -> None:
    down = _record(monkeypatch, migration, "downgrade")
    assert down.added == []
    assert down.dropped == [(_TABLE, _COLUMN)]


def test_column_matches_orm_and_has_no_fk() -> None:
    table = Base.metadata.tables[_TABLE]
    assert _COLUMN in table.columns
    col = table.columns[_COLUMN]
    assert col.nullable is True, "存量行必须能保持 NULL（老材料行为不变）"
    assert set(col.foreign_keys) == set(), "刻意不带 FK：弱引用 review_record.id"
