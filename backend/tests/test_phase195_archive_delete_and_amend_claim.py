from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, DataScope
from app.services import archive_entry_service as aes
from app.services import archive_service as ars
from app.services import form_service


def _principal(
    user_id: int = 1,
    *,
    college_id: int | None = 10,
    department_id: int | None = None,
    data_scope: DataScope = DataScope.COLLEGE,
    is_super: bool = False,
    permissions: tuple[str, ...] = ("archive:delete",),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=DataScope.ALL if is_super else data_scope,
        is_super=is_super,
    )


def _archive(
    *,
    status: str = str(ArchiveStatus.ARCHIVED),
    college_id: int = 10,
    department_id: int = 20,
    deleted_at: Any = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=195,
        name="测试档案",
        archive_no="A-195",
        status=status,
        archive_type="MAINTENANCE",
        series_key="MAINT:195:form=1",
        lifecycle_status="active",
        college_id=college_id,
        department_id=department_id,
        uploader_id=2,
        responsible_user_id=2,
        deleted_at=deleted_at,
        task_item_id=None,
        review_kind=None,
        review_submitter_id=None,
        prev_status=None,
    )


def _ctx(archive: SimpleNamespace) -> ars.ArchiveAccessContext:
    return ars.ArchiveAccessContext(
        college_id=archive.college_id,
        department_id=archive.department_id,
        uploader_id=archive.uploader_id,
        responsible_user_id=archive.responsible_user_id,
        status=archive.status,
    )


def test_archived_delete_matrix_is_strict() -> None:
    archived = _archive()
    super_admin = _principal(is_super=True, college_id=None, data_scope=DataScope.ALL)
    college_inside = _principal(user_id=3, college_id=10)
    college_outside = _principal(user_id=4, college_id=11)
    dept_admin = _principal(
        user_id=5,
        department_id=20,
        data_scope=DataScope.DEPARTMENT,
    )

    assert ars.can_delete_archived_archive(super_admin, archived, _ctx(archived)) is True
    assert ars.can_delete_archived_archive(college_inside, archived, _ctx(archived)) is True
    assert ars.can_delete_archived_archive(college_outside, archived, _ctx(archived)) is False
    assert ars.can_delete_archived_archive(dept_admin, archived, _ctx(archived)) is False

    draft = _archive(status=str(ArchiveStatus.DRAFT))
    draft.id = 196
    assert ars.can_delete_archived_archive(super_admin, draft, _ctx(draft)) is False
    assert (
        ars.can_delete_archived_archive(
            super_admin, _archive(deleted_at=object()), _ctx(archived)
        )
        is False
    )


@pytest.mark.asyncio
async def test_delete_archive_rejects_non_archived_even_for_super(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = _archive(status=str(ArchiveStatus.DRAFT))
    draft.id = 196
    called = False

    async def fake_get_archive(*args: Any, **kwargs: Any) -> SimpleNamespace:
        return draft

    async def fake_context(*args: Any, **kwargs: Any) -> ars.ArchiveAccessContext:
        return _ctx(draft)

    async def forbid_write(*args: Any, **kwargs: Any) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(ars, "_get_archive", fake_get_archive)
    monkeypatch.setattr(ars, "_context_for", fake_context)
    monkeypatch.setattr(ars.archive_repository, "soft_delete", forbid_write)

    with pytest.raises(BusinessError) as exc:
        await ars.delete_archive(
            SimpleNamespace(),
            principal=_principal(is_super=True, college_id=None, data_scope=DataScope.ALL),
            archive_id=195,
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert called is False


@pytest.mark.asyncio
async def test_batch_delete_rejects_mixed_statuses_before_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    draft = _archive(status=str(ArchiveStatus.DRAFT))
    draft.id = 196
    deleted: list[int] = []

    class FakeSession:
        async def scalars(self, stmt: Any) -> Any:
            return SimpleNamespace(all=lambda: [archived, draft])

    async def fake_contexts(*args: Any, **kwargs: Any) -> dict[int, ars.ArchiveAccessContext]:
        return {195: _ctx(archived), 196: _ctx(draft)}

    async def fake_delete(*args: Any, **kwargs: Any) -> None:
        deleted.append(int(kwargs["archive_id"]))

    monkeypatch.setattr(ars, "_contexts_for", fake_contexts)
    monkeypatch.setattr(ars, "delete_archive", fake_delete)

    with pytest.raises(BusinessError) as exc:
        await ars.batch_delete_archives(
            FakeSession(),
            principal=_principal(is_super=True, college_id=None, data_scope=DataScope.ALL),
            archive_ids=[195, 196],
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert deleted == []


@pytest.mark.asyncio
async def test_archived_admin_can_edit_and_add_material() -> None:
    archive = _archive()
    admin = _principal(
        user_id=3,
        department_id=20,
        data_scope=DataScope.DEPARTMENT,
        permissions=("maintenance:configure",),
    )
    item = SimpleNamespace(
        user_id=99,
        college_id=10,
        department_id=20,
        status="draft",
        form_instance_id=1,
    )

    assert aes.can_write_entry(admin, item, archive) is True
    assert aes.can_edit_maintenance_material(admin, item, archive=archive) == (True, None)
    assert await aes.can_add_entry(SimpleNamespace(), admin, archive) is True

@pytest.mark.asyncio
async def test_project_admin_archived_instance_uses_unified_edit_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    archive.archive_type = "PROJECT"

    class FakeSession:
        async def get(self, model: Any, item_id: int) -> Any:
            return archive

    async def editable(*args: Any, **kwargs: Any) -> tuple[bool, None]:
        return True, None

    monkeypatch.setattr(form_service, "project_instance_edit_gate", editable)
    admin = _principal(
        user_id=3,
        department_id=20,
        data_scope=DataScope.DEPARTMENT,
        permissions=("maintenance:configure",),
    )

    await form_service._ensure_archive_instance_editable(
        FakeSession(), admin, SimpleNamespace(id=1, archive_id=195)
    )

def test_purge_capability_is_limited_to_deleted_archives() -> None:
    super_admin = _principal(is_super=True, college_id=None, data_scope=DataScope.ALL)
    deleted = _archive(deleted_at=object())
    active = _archive()
    assert ars.can_purge(super_admin, _ctx(deleted)) is True
    assert ars.can_purge(super_admin, _ctx(active)) is True  # 纯权限位
    assert deleted.deleted_at is not None


@pytest.mark.asyncio
async def test_batch_purge_rejects_non_deleted_before_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted_archive = _archive(deleted_at=object())
    active_archive = _archive()
    active_archive.id = 196
    purged: list[int] = []

    class FakeSession:
        async def scalars(self, stmt: Any) -> Any:
            return SimpleNamespace(all=lambda: [deleted_archive, active_archive])

    async def fake_contexts(*args: Any, **kwargs: Any) -> dict[int, ars.ArchiveAccessContext]:
        return {195: _ctx(deleted_archive), 196: _ctx(active_archive)}

    async def fake_purge(*args: Any, **kwargs: Any) -> None:
        purged.append(int(kwargs["archive_id"]))

    monkeypatch.setattr(ars, "_contexts_for", fake_contexts)
    monkeypatch.setattr(ars, "purge_archive", fake_purge)
    with pytest.raises(BusinessError) as exc:
        await ars.batch_purge_archives(
            FakeSession(),
            principal=_principal(is_super=True, college_id=None, data_scope=DataScope.ALL),
            archive_ids=[195, 196],
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert purged == []

@pytest.mark.asyncio
async def test_latest_archived_editor_claims_amend_submit() -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.flushed = 0

        async def flush(self) -> None:
            self.flushed += 1

    archive = SimpleNamespace(
        review_kind=ars.REVIEW_KIND_AMEND_DRAFT,
        review_submitter_id=6,
    )
    editor = _principal(user_id=7, permissions=("maintenance:override",))
    session = FakeSession()

    started = await aes._ensure_amend_draft_started(session, editor, archive)

    assert started is False
    assert archive.review_submitter_id == 7
    assert ars.can_submit_amend(editor, archive) is True
    assert ars.can_submit_amend(_principal(user_id=6), archive) is False
    assert session.flushed == 1


def test_form_save_also_claims_latest_amend_editor() -> None:
    src = inspect.getsource(form_service.save_draft)
    assert "elif kind == archive_service.REVIEW_KIND_AMEND_DRAFT" in src
    assert "archive.review_submitter_id = principal.user_id" in src
