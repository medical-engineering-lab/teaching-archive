"""回归：已作废材料不进教师列表 + 维护档案「已归档」口径（2026-10-06 修复）。

两个线上暴露的问题：

1. `/maintenance/mine`（`repo.item_page`）**不过滤 `cancelled`** →
   已作废材料仍留在「我维护中的档案」，点进去 404；
   前端分桶对维护档案分支同样不判状态。
2. 统计「已归档」只认 `maintenance_item.status == 'archived'` →
   但维护档案 Phase 64/68 后终态是 `finalized`（`archived` 读时被归一），
   导致维护档案完成率**恒为 0**。

本文件用打桩 session 抓 SQL 断言（本机无 PostgreSQL）。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.repositories import maintenance_repository as mi_repo
from app.repositories import statistics_repository as st_repo


def _sql(stmt: Any) -> str:
    return str(
        stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def one(self) -> Any:
        return self._rows[0]

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeSession:
    """只实现被测代码用到的两个方法，并保留最后一次语句用于断言。"""

    def __init__(self, *, scalar: Any = 0, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows if rows is not None else []
        self.captured: Any = None

    async def scalar(self, stmt: Any) -> Any:
        self.captured = stmt
        return self._scalar

    async def scalars(self, stmt: Any) -> _Rows:
        self.captured = stmt
        return _Rows(self._rows)

    async def execute(self, stmt: Any) -> _Rows:
        self.captured = stmt
        return _Rows(self._rows)


@pytest.mark.asyncio
async def test_item_page_excludes_cancelled_by_default() -> None:
    """默认（不带 status）必须排除已作废材料。"""
    session = _FakeSession(scalar=0, rows=[])
    rows, total = await mi_repo.item_page(
        session,  # type: ignore[arg-type]
        user_id=3,
        offset=0,
        limit=20,
    )
    assert rows == [] and total == 0
    sql = _sql(session.captured)
    assert "maintenance_item.status != 'cancelled'" in sql
    assert "maintenance_item.user_id = 3" in sql


@pytest.mark.asyncio
async def test_item_page_explicit_status_filter_keeps_cancelled_queryable() -> None:
    """显式传 status 时按传值过滤（仍可查已作废，供管理端 / 撤销流程用）。"""
    session = _FakeSession(scalar=0, rows=[])
    await mi_repo.item_page(
        session,  # type: ignore[arg-type]
        user_id=3,
        status="cancelled",
        offset=0,
        limit=20,
    )
    sql = _sql(session.captured)
    assert "maintenance_item.status = 'cancelled'" in sql
    assert "maintenance_item.status != 'cancelled'" not in sql


@pytest.mark.asyncio
async def test_item_stats_total_counts_finalized_as_completed() -> None:
    """「已归档」必须同时认 `finalized`（维护档案终态）与 `archived`（项目档案）。"""
    session = _FakeSession(rows=[(0, 0, 0, 0, 0, 0, 0)])
    await st_repo.item_stats_total(session, spec_clauses=None)  # type: ignore[arg-type]
    sql = _sql(session.captured)
    assert "maintenance_item.status IN ('finalized', 'archived')" in sql
    # 不能退化成只认 archived
    assert "maintenance_item.status = 'archived'" not in sql
