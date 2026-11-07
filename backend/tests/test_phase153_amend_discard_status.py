"""Phase 153：放弃修改后维护材料状态必须回到 finalized/draft。"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.enums import ArchiveType
from app.services import archive_service as ars


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    def __init__(self, items: list[Any], submit_ids: set[int]) -> None:
        self.items = items
        self.submit_ids = submit_ids
        self.flushed = 0

    async def scalars(self, _stmt: Any) -> _Rows:
        return _Rows(self.items)

    async def execute(self, _stmt: Any) -> _Rows:
        return _Rows([(iid,) for iid in sorted(self.submit_ids)])

    async def flush(self) -> None:
        self.flushed += 1


@pytest.mark.asyncio
async def test_amend_discard_syncs_maintenance_item_status() -> None:
    submitted = SimpleNamespace(id=843, status="draft")
    never_submitted = SimpleNamespace(id=844, status="draft")
    cancelled = SimpleNamespace(id=845, status="cancelled")
    session = _Session([submitted, never_submitted, cancelled], {843})
    archive = SimpleNamespace(id=581, archive_type=str(ArchiveType.MAINTENANCE))

    changed = await ars._sync_maintenance_items_after_amend_discard(
        session, archive=archive  # type: ignore[arg-type]
    )

    assert changed == 1
    assert submitted.status == "finalized"
    assert never_submitted.status == "draft"
    assert cancelled.status == "cancelled"
    assert session.flushed == 1


@pytest.mark.asyncio
async def test_amend_discard_syncs_only_maintenance_archive() -> None:
    item = SimpleNamespace(id=1, status="draft")
    session = _Session([item], {1})
    archive = SimpleNamespace(id=1, archive_type="PROJECT")
    changed = await ars._sync_maintenance_items_after_amend_discard(
        session, archive=archive  # type: ignore[arg-type]
    )
    assert changed == 0
    assert item.status == "draft"


def test_discard_amend_draft_calls_maintenance_sync() -> None:
    src = inspect.getsource(ars.discard_amend_draft)
    assert "_sync_maintenance_items_after_amend_discard(" in src
