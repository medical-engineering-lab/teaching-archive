# -*- coding: utf-8 -*-
"""Phase 191：撤销保留只读记录，不再物理删除。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 700
ROOT = Path(__file__).resolve().parents[1]


def _principal(is_super: bool = True, user_id: int = 1) -> Principal:
    return Principal(
        user_id=user_id,
        username="admin",
        real_name="管理员",
        college_id=None,
        department_id=None,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=is_super,
    )


def _archive(*, archive_type: str = str(ArchiveType.MAINTENANCE), status: str = "draft") -> Any:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="M-1-3-S1-202500-6",
        name="维护档案",
        archive_type=archive_type,
        status=status,
        lifecycle_status="active",
        college_id=1,
        department_id=3,
        uploader_id=6,
        responsible_user_id=6,
        project_id=None,
        deleted_at=None,
        current_version_id=None,
        review_kind=None,
        review_submitter_id=None,
        prev_status=None,
    )


def _item(item_id: int, *, assignment_id: int | None, status: str = "draft") -> Any:
    return SimpleNamespace(
        id=item_id,
        assignment_id=assignment_id,
        user_id=6,
        college_id=1,
        department_id=3,
        status=status,
        archive_id=ARCHIVE_ID,
        title=f"材料{item_id}",
    )


def _assignment(assignment_id: int, *, status: str = "active") -> Any:
    return SimpleNamespace(id=assignment_id, status=status)


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _ArchiveSession:
    def __init__(self, archive: Any, *, items: list[Any], assignments: list[Any], members: list[int]) -> None:
        self.archive = archive
        self._rows = [items, assignments, members]
        self.flushed = 0
        self.deleted: list[Any] = []

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:  # noqa: ARG002
        return self.archive

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._rows.pop(0) if self._rows else [])

    async def flush(self) -> None:
        self.flushed += 1

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


@pytest.mark.asyncio
async def test_revoke_keeps_archive_and_cancels_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(status="draft")
    items = [_item(701, assignment_id=11), _item(702, assignment_id=12, status="cancelled")]
    assignments = [_assignment(11), _assignment(12)]
    session = _ArchiveSession(archive, items=items, assignments=assignments, members=[6, 8])
    notices: list[Any] = []
    audits: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []

    async def fake_notify(_s: Any, rows: list[Any]) -> int:
        notices.extend(rows)
        return len(rows)

    async def fake_audit(_s: Any, _p: Any, **kw: Any) -> None:
        audits.append(kw)

    def fake_queue(_s: Any, **kw: Any) -> None:
        events.append(kw)

    monkeypatch.setattr(mcs, "_notify_users", fake_notify)
    monkeypatch.setattr(mcs, "_project_audit", fake_audit)
    monkeypatch.setattr(mcs, "queue_event", fake_queue)
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *_a, **_kw: None)

    out = await mcs._apply_archive_revocation(  # noqa: SLF001
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=archive,
        reason="重复配置",
        meta={},
        source="archive",
    )

    assert out["status"] == "void"
    assert out["materials"] == 2
    assert out["assignments"] == 2
    assert archive.status == ArchiveStatus.VOID
    assert archive.lifecycle_status == "closed"
    assert [item.status for item in items] == ["cancelled", "cancelled"]
    assert [assignment.status for assignment in assignments] == ["cancelled", "cancelled"]
    assert session.deleted == []
    assert notices
    assert audits[0]["action"] == "revoke"
    assert audits[0]["detail"]["reason"] == "重复配置"
    assert events[0]["entity"] == "archive"


@pytest.mark.asyncio
async def test_revoke_maintenance_core_hard_deletes_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """撤销维护档案必须走整档物理删除，并同时清配置行。"""
    from app.services import archive_service

    archive = _archive(status="draft")
    seen: list[dict[str, Any]] = []

    async def fake_delete(_session: Any, **kw: Any) -> Any:
        seen.append(kw)
        return SimpleNamespace(materials=2, assignments=1, files_removed=4)

    monkeypatch.setattr(archive_service, "_discard_draft_core", fake_delete)
    out = await mcs.revoke_maintenance_archive_core(
        _ArchiveSession(archive, items=[], assignments=[], members=[]),  # type: ignore[arg-type]
        principal=_principal(),
        archive=archive,
        reason="重复调用",
        meta={},
        source="test",
    )
    assert out["status"] == "deleted"
    assert out["materials"] == 2
    assert out["assignments"] == 1
    assert out["files_removed"] == 4
    assert seen[0]["delete_assignments"] is True


@pytest.mark.asyncio
async def test_public_revoke_rejects_archived_before_apply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(status="archived")
    session = _ArchiveSession(archive, items=[], assignments=[], members=[])
    monkeypatch.setattr(
        mcs,
        "_apply_archive_revocation",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("不应执行")),
    )

    from app.services import archive_service

    async def fake_context(*_a: Any, **_kw: Any) -> Any:
        return SimpleNamespace(
            college_id=1,
            department_id=3,
            uploader_id=6,
            responsible_user_id=6,
            status="archived",
        )

    monkeypatch.setattr(archive_service, "_context_for", fake_context)

    with pytest.raises(BusinessError) as exc:
        await mcs.revoke_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            reason="重复配置",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_void_aliases_report_deleted_for_maintenance() -> None:
    import inspect

    for fn in (mcs.void_maintenance_archive, mcs.void_self_maintenance_archive):
        src = inspect.getsource(fn)
        assert "result.get(\"status\") or \"deleted\"" in src
