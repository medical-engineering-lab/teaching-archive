# -*- coding: utf-8 -*-
"""v3 §1.1（2026-10-13 用户裁决「**B 档：告知，不二次确认**」）。

删材料接口返回体新增字段 `transferred_to` —— **仅维护配置接棒真发生**时非空：

1. **真发生** → `transferred_to = {"item_id": int, "title": str | None}`，前端据此
   toast 一句「关联维护配置已转至〈材料名〉」（**不是**二次确认框）；
2. **未发生转移**（材料本就没挂配置）→ 字段为空（`None`）—— 这是**防误报**：
   不能因为「删过材料」就一律提示「配置已转走」。

接线点：`archive_entry_service._hard_delete_material` 捕获
`_transfer_assignment_to_successor()` 的返回值（`int | None`，契约未变：
仍返回接棒材料 id），组进返回体。审计**不用补** —— 接棒本就会写
`action=assignment_successor_transfer`（`_transfer_assignment_to_successor` 内）。

沿用 phase95 的打桩 session + monkeypatch 手法（本机无 PG）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem
from app.services import archive_entry_service as aes

ARCHIVE_ID = 951
ENTRY_ID = 9511
SUCCESSOR_ID = 9512
ASSIGNMENT_ID = 177
OWNER_ID = 9
COLLEGE = 1
DEPARTMENT = 3

_AUDITS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(user_id: int = OWNER_ID, *, is_super: bool = True) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset(),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive() -> SimpleNamespace:
    # 维护档案：`_recalc_member_status_after_material_delete` 对它直接 return 0，
    # 桩不必再喂成员查询队列（本用例与协作人状态无关）。
    return SimpleNamespace(
        id=ARCHIVE_ID,
        name="维护档案 951",
        archive_type=str(ArchiveType.MAINTENANCE),
        status=str(ArchiveStatus.DRAFT),
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        current_version_id=None,
        edit_pdf_dirty=False,
        responsible_user_id=OWNER_ID,
    )


def _item(item_id: int, *, assignment_id: int | None = None, title: str = "发展史-1") -> Any:
    return SimpleNamespace(
        id=item_id,
        archive_id=ARCHIVE_ID,
        form_id=7,
        form_version_id=33,
        user_id=OWNER_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        status="finalized",
        title=title,
        entry_no="1",
        assignment_id=assignment_id,
        form_instance_id=None,
    )


class _Session:
    """最小桩：`get` 按**主键**给材料 / 档案 / 配置（区分原材料与接棒材料是关键）。"""

    def __init__(
        self,
        *,
        items: dict[int, Any],
        archive: Any,
        assignments: dict[int, Any] | None = None,
        live_count: int = 5,
        scalars_queue: list[list[Any]] | None = None,
    ) -> None:
        self._items = {int(k): v for k, v in items.items()}
        self._archive = archive
        self._assignments = dict(assignments or {})
        self.live_count = live_count
        self._queue = list(scalars_queue or [])
        self.deleted: list[Any] = []

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        if entity is MaintenanceItem:
            return self._items.get(int(pk))
        if entity is MaintenanceAssignment:
            return self._assignments.get(int(pk))
        return self._archive

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.live_count

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        rows = self._queue.pop(0) if self._queue else []

        class _Rows:
            def all(self) -> list[Any]:
                return list(rows)

            def first(self) -> Any:
                return rows[0] if rows else None

        return _Rows()

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return None

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        return None


class _NoopDriver:
    def delete(self, object_key: str) -> bool:  # noqa: ARG002
        return True


@pytest.fixture(autouse=True)
def _silence(monkeypatch: pytest.MonkeyPatch) -> None:
    _AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        _AUDITS.append(kwargs)

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "get_storage_driver", lambda: _NoopDriver())


def _patch_load(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Any) -> None:
    async def fake_load(_s: Any, _entry_id: int) -> tuple[Any, Any]:
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)


def _audit_actions() -> list[str]:
    return [str(a.get("detail", {}).get("action")) for a in _AUDITS]


def _session(
    monkeypatch: pytest.MonkeyPatch,
    *,
    item: Any,
    archive: Any,
    successor: Any,
    assignment: Any = None,
) -> _Session:
    items = {int(item.id): item}
    if successor is not None:
        items[int(successor.id)] = successor

    async def fake_successor(_s: Any, _i: Any, _a: Any) -> Any:
        return successor

    monkeypatch.setattr(aes, "_find_assignment_successor", fake_successor)
    # 级联只查两次 `scalars`：revisions、attachments（其余分支因空集跳过）
    return _Session(
        items=items,
        archive=archive,
        assignments=({ASSIGNMENT_ID: assignment} if assignment is not None else None),
        live_count=2,
        scalars_queue=[[], []],
    )


# =========================================================================== #
# ① 接棒真发生 → 返回体带 `transferred_to`
# =========================================================================== #
@pytest.mark.asyncio
async def test_transfer_happened_exposes_transferred_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """删掉「挂着维护配置」的材料、且找到接棒 → 返回体带 `{"item_id", "title"}`。"""
    item = _item(ENTRY_ID, assignment_id=ASSIGNMENT_ID, title="发展史-1")
    successor = _item(SUCCESSOR_ID, title="发展史-2")
    archive = _archive()
    _patch_load(monkeypatch, item, archive)
    session = _session(monkeypatch, item=item, archive=archive, successor=successor)

    result = await aes.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert result["transferred_to"] == {"item_id": SUCCESSOR_ID, "title": "发展史-2"}
    # 接棒本就会写审计 —— 本次不改审计（用户明确「审计不用补」）
    assert "assignment_successor_transfer" in _audit_actions()


@pytest.mark.asyncio
async def test_transfer_title_falls_back_to_none_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """接棒材料没有标题 → `title` 为 `None`（前端再兜底文案），字段**仍非空**。"""
    item = _item(ENTRY_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, title=None)  # type: ignore[arg-type]
    archive = _archive()
    _patch_load(monkeypatch, item, archive)
    session = _session(monkeypatch, item=item, archive=archive, successor=successor)

    result = await aes.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert result["transferred_to"] == {"item_id": SUCCESSOR_ID, "title": None}


# =========================================================================== #
# ② 未发生转移 → 字段为空（**防误报**）
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_transfer_keeps_field_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """材料**本就没挂配置**（`assignment_id is None`）→ `transferred_to is None`。"""
    item = _item(ENTRY_ID, assignment_id=None)
    archive = _archive()
    _patch_load(monkeypatch, item, archive)
    # successor 给 None：`_find_assignment_successor` 根本不该被调用
    session = _session(monkeypatch, item=item, archive=archive, successor=None)

    result = await aes.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert result["transferred_to"] is None
    assert "assignment_successor_transfer" not in _audit_actions()


@pytest.mark.asyncio
async def test_delete_without_successor_cancels_and_keeps_field_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """找不到接棒 → **取消配置 + 材料照常删除**（Phase 204 §B，不再 400）。

    `transferred_to` 仍必须是 `None`（**防误报**）：配置没有转走，只是被取消 ——
    前端不能弹「已转至〈材料名〉」。本用例原名 `test_delete_without_successor_blocks_before_response`
    （DR-001 的 400 口径，2026-10-13），2026-10-23 Phase 204 §B 推翻。
    """
    item = _item(ENTRY_ID, assignment_id=ASSIGNMENT_ID)
    archive = _archive()
    assignment = SimpleNamespace(
        id=ASSIGNMENT_ID,
        user_id=OWNER_ID,
        form_id=7,
        status="active",
        year=2026,
        term=1,
        deadline=None,
    )
    _patch_load(monkeypatch, item, archive)
    session = _session(
        monkeypatch, item=item, archive=archive, successor=None, assignment=assignment
    )

    result = await aes.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert result["transferred_to"] is None, "配置没转给别人，绝不能报「已转走」"
    assert item in session.deleted, "材料必须真的被删掉"
    assert assignment.status == "cancelled"
    actions = _audit_actions()
    assert "assignment_cancelled_material_deleted" in actions
    assert "assignment_successor_transfer" not in actions
