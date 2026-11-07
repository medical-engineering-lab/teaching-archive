"""Phase 107 §五：`inspect_empty_form_materials.py` 只读调查脚本 —— 回归。

守住的核心不变量：**ORM 实例绝不离开会话**。

脚本 `run()` 在会话内 `rollback()`（只读保证），而 `rollback()` 会**过期**所有实例；
会话关闭后再读属性必然 `DetachedInstanceError`。初版把 `MaintenanceItem` 实例直接
返回出会话，一跑就崩（假会话单测掩盖了它）。本测试用「过期后属性访问即抛错」的
假行复现该场景，钉住「投影发生在会话内」这一点。

本机无 PostgreSQL，全部打桩。`scripts/` 不在包内，按文件路径加载（同 Phase 92/99）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "inspect_empty_form_materials.py"
)


def _load() -> ModuleType:
    """按文件路径加载只读脚本（`scripts/` 不在包内，不走 pytest 收集）。"""
    spec = importlib.util.spec_from_file_location(
        "inspect_empty_form_materials", _SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 先登记进 sys.modules：脚本带 `from __future__ import annotations`，注解解析要回查模块。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()


class _Row:
    """假 ORM 行：一旦被「过期」（= 表达式层的 rollback / close），属性访问即抛错。"""

    def __init__(self, **fields: Any) -> None:
        object.__setattr__(self, "_fields", fields)
        object.__setattr__(self, "_alive", True)

    def __getattr__(self, name: str) -> Any:
        if not object.__getattribute__(self, "_alive"):
            raise RuntimeError("DetachedInstanceError")
        fields = object.__getattribute__(self, "_fields")
        if name in fields:
            return fields[name]
        raise AttributeError(name)


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """第 1 次 `scalars` 回材料行，第 2 次回档案行；`rollback()` 过期所有行。"""

    def __init__(self, item_rows: list[Any], archive_rows: list[Any]) -> None:
        self._item_rows = item_rows
        self._archive_rows = archive_rows
        self._calls = 0
        self.rolled_back = False

    async def __aenter__(self) -> "_Session":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    async def scalars(self, stmt: Any) -> _Result:  # noqa: ARG002
        self._calls += 1
        return _Result(self._item_rows if self._calls == 1 else self._archive_rows)

    async def rollback(self) -> None:
        self.rolled_back = True
        for row in [*self._item_rows, *self._archive_rows]:
            object.__setattr__(row, "_alive", False)


def _item_row(**over: Any) -> _Row:
    fields: dict[str, Any] = {
        "id": 769,
        "archive_id": 518,
        "user_id": 3,
        "year": 2027,
        "term": 1,
        "status": "draft",
        "title": "教学活动",
        "entry_no": None,
        "created_at": "2027-01-01 00:00:00",
    }
    fields.update(over)
    return _Row(**fields)


def _archive_row(**over: Any) -> _Row:
    fields: dict[str, Any] = {
        "id": 518,
        "archive_no": "M-C-JX-R-JX-RJ-S4-17-202700-1234567890",
        "name": "软件教研室项目",
        "archive_type": "MAINTENANCE",
        "status": "draft",
    }
    fields.update(over)
    return _Row(**fields)


def _factory(session: _Session) -> Any:
    """`run()` 只调 `factory()` 一次 —— 复用同一个假会话。"""

    def _make() -> _Session:
        return session

    return _make


def test_item_view_is_plain_values_and_survives_expiry() -> None:
    """`item_view` 产出纯值字典 —— 行过期后依旧可读（旧实现直接返回行，必崩）。"""
    row = _item_row()
    view = mod.item_view(row)
    assert isinstance(view, dict)
    object.__setattr__(row, "_alive", False)  # 模拟 rollback 过期
    assert view["id"] == 769
    assert view["status"] == "draft"
    assert view["archive_id"] == 518


def test_collect_returns_dicts_not_orm_instances() -> None:
    """`collect()` 必须**离开会话前**完成投影：返回列表 / 映射里只允许 dict。"""
    session = _Session([_item_row()], [_archive_row()])
    items, archives = asyncio.run(mod.collect(session, archive_id=518))  # type: ignore[arg-type]
    assert all(isinstance(i, dict) for i in items)
    assert all(isinstance(a, dict) for a in archives.values())
    assert 518 in archives


def test_run_survives_rollback_after_session_exit() -> None:
    """端到端：`run()` 在 `rollback()`（过期实例）之后仍能完成渲染 —— 初版此处崩。"""
    session = _Session([_item_row()], [_archive_row()])
    code = asyncio.run(mod.run(archive_id=518, factory=_factory(session)))
    assert code == 0
    assert session.rolled_back is True


def test_run_renders_blocking_line(capsys: pytest.CaptureFixture[str]) -> None:
    session = _Session([_item_row()], [_archive_row()])
    asyncio.run(mod.run(archive_id=518, factory=_factory(session)))
    out = capsys.readouterr().out
    assert "阻塞中(active)" in out
    assert "#769" in out
    assert "合计：1 份空表格材料" in out


def test_split_by_status_classifies_cancelled() -> None:
    active, retired = mod.split_by_status(
        [{"id": 1, "status": "draft"}, {"id": 2, "status": "cancelled"}]
    )
    assert [i["id"] for i in active] == [1]
    assert [i["id"] for i in retired] == [2]


def test_run_reports_missing_archive_row(capsys: pytest.CaptureFixture[str]) -> None:
    """档案行查不到（已删）时也要能打印，而不是崩。"""
    session = _Session([_item_row(archive_id=999)], [])
    code = asyncio.run(mod.run(archive_id=999, factory=_factory(session)))
    assert code == 0
    assert "档案行缺失 / 已删除" in capsys.readouterr().out


def test_run_empty_report(capsys: pytest.CaptureFixture[str]) -> None:
    session = _Session([], [])
    assert asyncio.run(mod.run(archive_id=None, factory=_factory(session))) == 0
    assert "未发现空表格材料" in capsys.readouterr().out