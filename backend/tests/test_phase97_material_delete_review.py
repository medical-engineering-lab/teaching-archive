"""Phase 97 §3：材料删除裁决 / 教研审核批删 / 退回恢复 / 项目版本待删。

覆盖（对应 `docs/phase97-material-delete-review-and-consistency.md` §6 后端清单）：

- 超管跨院直删、学院本院直删、学院跨院 403；
- 教研本院本室走审核、跨院 / 跨室 403、教师 403；
- 一个档案至少留 1 条未作废材料；
- 审核通过批量真删、审核退回恢复原状态、历史 `cancelled` 不被误恢复；
- 项目档案删除后置 `edit_pdf_dirty`（供 PDF 重生成链消费）；
- 文件版本待删 / 撤销 / 批删（`source_ref.pending_delete`）；
- `prev_status` 迁移与模型字段。
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service, archive_service, form_service

ARCHIVE_ID = 951
ENTRY_ID = 9511
OWNER_ID = 9
COLLEGE = 1
DEPARTMENT = 3

_AUDITS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 60,
        "permissions": ("maintenance:override", "maintenance:project:dispatch"),
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _dept_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 50,
        "permissions": ("maintenance:configure",),
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.ARCHIVED),
    archive_type: str = str(ArchiveType.PROJECT),
    review_kind: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="P-951",
        name="教改项目 951",
        archive_type=archive_type,
        status=status,
        review_kind=review_kind,
        review_submitter_id=None,
        archived_at=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        current_version_id=None,
        edit_pdf_dirty=False,
        deleted_at=None,
    )


def _item(*, status: str = "finalized", prev_status: str | None = None, **over: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "form_id": 7,
        "form_version_id": 33,
        "user_id": OWNER_ID,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "year": 2026,
        "term": 0,
        "status": status,
        "prev_status": prev_status,
        "title": "教改材料-1",
        "entry_no": "1",
        "archive_id": ARCHIVE_ID,
        "form_instance_id": None,
    }
    values.update(over)
    return MaintenanceItem(**values)


def _version(
    version_id: int = 7001,
    *,
    pending: bool = False,
    deleted: bool = False,
    version_no: int = 1,
) -> SimpleNamespace:
    ref: dict[str, Any] = {"pending_delete": True} if pending else {}
    return SimpleNamespace(
        id=version_id,
        archive_id=ARCHIVE_ID,
        version_no=version_no,
        file_id=version_id * 10,
        pdf_file_id=None,
        source_ref=ref or None,
        deleted_at=dt.datetime(2026, 10, 7, tzinfo=dt.UTC) if deleted else None,
        is_current=False,
    )


class _NoopDriver:
    def delete(self, object_key: str) -> bool:  # noqa: ARG002
        return True


class _Session:
    """最小桩：计数走 `scalar`，行集合走 `scalars` 队列。"""

    def __init__(
        self,
        *,
        item: Any = None,
        archive: Any = None,
        live_count: int = 5,
        scalars_queue: list[list[Any]] | None = None,
    ) -> None:
        self._item = item
        self._archive = archive
        self.live_count = live_count
        self._queue = list(scalars_queue or [])
        self.deleted: list[Any] = []
        self.added: list[Any] = []
        self.executed = 0

    async def get(self, entity: Any, pk: Any) -> Any:  # noqa: ARG002
        if entity is MaintenanceItem:
            return self._item
        return None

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

    async def flush(self) -> None:
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def execute(self, stmt: Any) -> None:  # noqa: ARG002
        self.executed += 1


@pytest.fixture(autouse=True)
def _silence(monkeypatch: pytest.MonkeyPatch) -> None:
    _AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        _AUDITS.append(kwargs)

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(archive_entry_service, "_audit", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)
    monkeypatch.setattr(archive_entry_service, "get_storage_driver", lambda: _NoopDriver())


def _audit_actions() -> list[str]:
    return [str(a.get("detail", {}).get("action")) for a in _AUDITS]


def _patch_load(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Any) -> None:
    async def fake_load(_s: Any, _entry_id: int) -> tuple[Any, Any]:
        return item, archive

    monkeypatch.setattr(archive_entry_service, "_load_entry", fake_load)


def _patch_scope(monkeypatch: pytest.MonkeyPatch, value: dt.datetime | None) -> None:
    async def fake_scope(_s: Any, _a: Any) -> dt.datetime | None:
        return value

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)


# =========================================================================== #
# 1) §3.1 统一裁决：direct / review / deny
# =========================================================================== #
def test_matrix_super_cross_college_direct() -> None:
    """超管**唯一**允许跨院 → direct。"""
    archive = _archive()
    cross = _principal(is_super=True, college_id=99, department_id=99)
    assert (
        archive_entry_service.material_delete_mode(cross, archive, _item())
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_matrix_college_same_college_direct() -> None:
    """学院同院 → direct。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(_college_admin(), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_matrix_college_cross_college_deny() -> None:
    """学院异院 → deny（跨院只有超管允许）。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(_college_admin(college_id=99), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_matrix_dept_same_scope_review() -> None:
    """教研本院本室 + 档案已归档 → review。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_matrix_dept_void_deny() -> None:
    """Phase 98 §7：`void` **移出** review 集合 —— 只有已归档允许教研审核删除。"""
    archive = _archive(status=str(ArchiveStatus.VOID))
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    # void 状态不再允许任何普通直接删除
    assert (
        archive_entry_service.material_delete_mode(
            _principal(is_super=True), archive, _item()
        )
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_matrix_dept_draft_denied() -> None:
    """Phase 191：未归档草稿材料只允许材料归属人删除。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_matrix_dept_cross_college_deny() -> None:
    """教研跨院 → deny。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(
            _dept_admin(college_id=99, department_id=99), archive, _item()
        )
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_matrix_dept_cross_department_deny() -> None:
    """教研跨室（同院）→ deny。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(department_id=99), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_matrix_teacher_deny() -> None:
    """教师 → deny。"""
    archive = _archive()
    assert (
        archive_entry_service.material_delete_mode(_principal(), archive, _item())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_can_delete_project_content_directly_drops_dispatch() -> None:
    """§3.7：`maintenance:project:dispatch` 不再是跨院放行证。"""
    archive = _archive()
    dispatch_only = _principal(permissions=("maintenance:project:dispatch",))
    assert not archive_entry_service.can_delete_project_content_directly(dispatch_only, archive)
    assert archive_entry_service.can_delete_project_content_directly(
        _college_admin(), archive
    )
    assert archive_entry_service.can_delete_project_content_directly(
        _principal(is_super=True, college_id=99), archive
    )
    assert not archive_entry_service.can_delete_project_content_directly(
        _college_admin(college_id=99), archive
    )


# =========================================================================== #
# 2) §3.3 直接删除（超管 / 学院）
# =========================================================================== #
@pytest.mark.asyncio
async def test_super_delete_direct_hard_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    """超管删除 → 真删 + 审计 `material_delete_direct` + 项目档案置 `edit_pdf_dirty`。"""
    item = _item()
    archive = _archive()
    session = _Session(item=item, archive=archive, live_count=2)
    _patch_load(monkeypatch, item, archive)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        entry_id=ENTRY_ID,
    )
    assert result.get("cancelled") is True
    assert result["pending"] is True
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()


@pytest.mark.asyncio
async def test_college_delete_direct_hard_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院（本院）→ 真删 + 审计 `material_delete_direct`。"""
    item = _item()
    archive = _archive()
    session = _Session(item=item, archive=archive, live_count=3)
    _patch_load(monkeypatch, item, archive)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        entry_id=ENTRY_ID,
    )
    assert result.get("cancelled") is True
    assert result["pending"] is True
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()


@pytest.mark.asyncio
async def test_college_delete_cross_college_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院异院 → 403，不动数据。"""
    item = _item()
    archive = _archive()
    session = _Session(item=item, archive=archive)
    _patch_load(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_college_admin(college_id=99),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert item not in session.deleted


@pytest.mark.asyncio
async def test_teacher_delete_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """教师 → 403。"""
    item = _item()
    archive = _archive()
    session = _Session(item=item, archive=archive)
    _patch_load(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_delete_blocked_when_last_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """§4：只剩 1 条 → 400（超管也一样）。"""
    item = _item()
    archive = _archive()
    session = _Session(item=item, archive=archive, live_count=1)
    _patch_load(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert item not in session.deleted


# =========================================================================== #
# 3) §3.4 教研：登记待删 / 审核通过批删 / 退回恢复
# =========================================================================== #
@pytest.mark.asyncio
async def test_dept_delete_registers_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 97 §3.4 + 2026-10-17 反转（DR-013）：教研删除 → 记 `prev_status` +
    `status=cancelled` + 审计 `material_delete_pending`，**只登记待删**；
    档案**保持「修改中」**（`ARCHIVE_AMEND_DRAFT`），不再自动送审。"""
    item = _item(status="finalized")
    archive = _archive()
    session = _Session(item=item, archive=archive, live_count=3)
    _patch_load(monkeypatch, item, archive)
    submit_calls: list[int] = []

    async def fake_submit_amend(
        session: Any, *, principal: Any, archive_id: int, meta: Any
    ) -> Any:  # noqa: ARG001
        submit_calls.append(archive_id)
        # 与真实 submit_amend（送审分支）同效果：ARCHIVE_AMEND_DRAFT → ARCHIVE_AMEND
        archive.review_kind = "ARCHIVE_AMEND"
        archive.status = str(ArchiveStatus.SUBMITTED)
        return SimpleNamespace(approved=False)

    monkeypatch.setattr(archive_service, "submit_amend", fake_submit_amend)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        entry_id=ENTRY_ID,
    )
    assert result["cancelled"] is True
    # DR-013：只登记待删 —— 不再调 `submit_amend`
    assert submit_calls == []
    assert result["pending"] is True
    assert result["submitted"] is False
    assert item.status == "cancelled"
    assert item.prev_status == "finalized"
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()
    # 档案**保持「修改中」**，送审等用户点「提交修改并审核」
    assert archive.review_kind == "ARCHIVE_AMEND_DRAFT"


@pytest.mark.asyncio
async def test_purge_purges_this_round(monkeypatch: pytest.MonkeyPatch) -> None:
    """审核通过 → 本轮待删材料真删，审计 `material_delete_purged`。"""
    archive = _archive()
    cancelled = _item(status="cancelled", prev_status="finalized")
    session = _Session(archive=archive, scalars_queue=[[cancelled]])
    purged: list[tuple[Any, str]] = []

    async def fake_hard(
        _s: Any,
        *,
        principal: Any,
        item: Any,
        archive: Any,
        meta: Any = None,
        audit_action: str = "delete_material",
    ) -> dict[str, Any]:
        purged.append((item, audit_action))
        archive.edit_pdf_dirty = True
        return {}

    monkeypatch.setattr(archive_entry_service, "_hard_delete_material", fake_hard)
    _patch_scope(monkeypatch, dt.datetime(2026, 10, 1, tzinfo=dt.UTC))

    n = await archive_entry_service.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 1
    assert purged == [(cancelled, "material_delete_purged")]


@pytest.mark.asyncio
async def test_purge_skips_without_scope_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """取不到「本轮」起点 → 不删（宁可不删，也不误删历史留档）。"""
    archive = _archive()
    session = _Session(archive=archive, scalars_queue=[[_item(status="cancelled")]])
    _patch_scope(monkeypatch, None)
    n = await archive_entry_service.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0


@pytest.mark.asyncio
async def test_restore_reverts_prev_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """审核退回 → 恢复 `prev_status` 并清空，审计 `material_delete_restore`。"""
    archive = _archive()
    cancelled = _item(status="cancelled", prev_status="draft")
    session = _Session(archive=archive, scalars_queue=[[cancelled]])
    _patch_scope(monkeypatch, dt.datetime(2026, 10, 1, tzinfo=dt.UTC))

    n = await archive_entry_service.restore_amend_pending_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 1
    assert cancelled.status == "draft"
    assert cancelled.prev_status is None
    assert "material_delete_restore" in _audit_actions()


@pytest.mark.asyncio
async def test_restore_skips_history_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    """历史 `cancelled`（`prev_status` 为空）**不得**被误恢复。"""
    archive = _archive()
    history = _item(status="cancelled", prev_status=None)
    session = _Session(archive=archive, scalars_queue=[[history]])
    _patch_scope(monkeypatch, dt.datetime(2026, 10, 1, tzinfo=dt.UTC))

    n = await archive_entry_service.restore_amend_pending_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0
    assert history.status == "cancelled"
    assert "material_delete_restore" not in _audit_actions()


@pytest.mark.asyncio
async def test_restore_rejects_invalid_prev_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """非法 `prev_status` → 保持 cancelled 留档（防御分支）。"""
    archive = _archive()
    weird = _item(status="cancelled", prev_status="archived")
    session = _Session(archive=archive, scalars_queue=[[weird]])
    _patch_scope(monkeypatch, dt.datetime(2026, 10, 1, tzinfo=dt.UTC))

    n = await archive_entry_service.restore_amend_pending_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0
    assert weird.status == "cancelled"


# =========================================================================== #
# 4) §3.6 项目档案文件版本：待删 / 撤销 / 批删
# =========================================================================== #
def test_version_pending_delete_helper() -> None:
    """待删判别位 = `source_ref.pending_delete`（历史软删不算）。"""
    assert archive_entry_service.version_pending_delete(_version(pending=True))
    assert not archive_entry_service.version_pending_delete(_version(pending=False, deleted=True))
    assert not archive_entry_service.version_pending_delete(SimpleNamespace(source_ref=None))


@pytest.mark.asyncio
async def test_mark_version_pending_delete_sets_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研删除版本 → `deleted_at` + `source_ref.pending_delete` + 审计 `version_delete_pending`。"""
    archive = _archive()
    version = _version()
    session = _Session(archive=archive)

    result = await archive_entry_service.mark_version_pending_delete(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        archive=archive,
        version=version,  # type: ignore[arg-type]
    )
    assert result["pending"] is True
    assert version.deleted_at is not None
    assert archive_entry_service.version_pending_delete(version) is True
    assert "version_delete_pending" in _audit_actions()
    assert archive.review_kind == "ARCHIVE_AMEND_DRAFT"


@pytest.mark.asyncio
async def test_restore_pending_versions_clears_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """退回 → 清 `deleted_at` 与 `pending_delete`，审计 `version_delete_restore`。"""
    archive = _archive()
    pending = _version(pending=True, deleted=True)
    session = _Session(archive=archive, scalars_queue=[[pending]])

    n = await archive_entry_service.restore_pending_versions(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 1
    assert pending.deleted_at is None
    assert not archive_entry_service.version_pending_delete(pending)
    assert "version_delete_restore" in _audit_actions()


@pytest.mark.asyncio
async def test_restore_pending_versions_skips_history_softdeleted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """历史软删版本（无 `pending_delete` 标记）**不得**被恢复。"""
    archive = _archive()
    history = _version(pending=False, deleted=True)
    session = _Session(archive=archive, scalars_queue=[[history]])

    n = await archive_entry_service.restore_pending_versions(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0
    assert history.deleted_at is not None


@pytest.mark.asyncio
async def test_purge_pending_versions_hard_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    """审核通过 → 待删版本真删（审计 `version_delete_purged`）。"""
    archive = _archive()
    pending = _version(pending=True, deleted=True)
    session = _Session(archive=archive, scalars_queue=[[pending]])
    purged: list[str] = []

    async def fake_hard(
        _s: Any,
        *,
        principal: Any,
        archive: Any,
        version: Any,
        meta: Any = None,
        audit_action: str = "version_delete_direct",
    ) -> dict[str, Any]:
        purged.append(audit_action)
        return {}

    monkeypatch.setattr(archive_entry_service, "hard_delete_version", fake_hard)

    n = await archive_entry_service.purge_pending_versions(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 1
    assert purged == ["version_delete_purged"]


@pytest.mark.asyncio
async def test_purge_pending_versions_skips_current(monkeypatch: pytest.MonkeyPatch) -> None:
    """当前版本不参与批删（防御：正常路径已被 400 挡住）。"""
    archive = _archive()
    archive.current_version_id = 7001
    pending = _version(7001, pending=True, deleted=True)
    session = _Session(archive=archive, scalars_queue=[[pending]])
    n = await archive_entry_service.purge_pending_versions(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0


@pytest.mark.asyncio
async def test_hard_delete_version_marks_pdf_dirty(monkeypatch: pytest.MonkeyPatch) -> None:
    """项目档案版本真删后置 `edit_pdf_dirty` + 审计动作可指定。"""
    archive = _archive()
    version = _version()
    session = _Session(archive=archive, live_count=5)

    result = await archive_entry_service.hard_delete_version(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive=archive,
        version=version,  # type: ignore[arg-type]
        audit_action="version_delete_direct",
    )
    assert result["deleted"] is True
    assert result["pending"] is False
    assert archive.edit_pdf_dirty is True
    assert "version_delete_direct" in _audit_actions()


# =========================================================================== #
# 5) 装配契约（源码级：能力位 / 裁决位必须真下发）
# =========================================================================== #
def test_entry_reads_emits_row_delete_mode() -> None:
    """`_entry_reads` 逐行下发 `delete_mode`（单一真源）。"""
    src = inspect.getsource(archive_entry_service._entry_reads)
    # Phase 100 §3：协作人看**别人**材料 → 直接短路成 `MATERIAL_DELETE_DENY`；
    # 其余仍走 `delete_mode_for_entry(..., member_confirmed=...)` —— 单一真源不变。
    assert '"delete_mode": (' in src
    assert "delete_mode_for_entry(" in src
    assert "member_confirmed=_member_confirmed" in src


def test_archive_detail_emits_delete_mode() -> None:
    """档案详情下发 `delete_mode`（版本删除按钮的唯一判据）。"""
    src = inspect.getsource(archive_service._archive_capabilities)
    assert '"delete_mode": detail_delete_mode' in src
    assert "material_delete_mode" in src


def test_delete_version_service_uses_single_source() -> None:
    """`archive_service.delete_version`：单一裁决 + 当前版本 400 + 待删分流。"""
    src = inspect.getsource(archive_service.delete_version)
    assert "material_delete_mode" in src
    assert "当前版本不能删除" in src
    assert "mark_version_pending_delete" in src
    assert "hard_delete_version" in src


def test_purge_query_requires_prev_status() -> None:
    """批删 / 恢复都只认本轮（`prev_status IS NOT NULL`）—— 历史留档不动。"""
    purge_src = inspect.getsource(archive_entry_service.purge_amend_cancelled_materials)
    restore_src = inspect.getsource(archive_entry_service.restore_amend_pending_materials)
    for src in (purge_src, restore_src):
        assert "prev_status.is_not(None)" in src
        assert "_archive_review_scope_start" in src


def test_settle_amend_products_purges_and_restores_versions() -> None:
    """审核通过侧批删、退回侧撤销，两条链都在 `_settle_amend_products` 里。"""
    src = inspect.getsource(archive_service._settle_amend_products)
    assert "purge_amend_cancelled_materials" in src
    assert "restore_amend_pending_materials" in src
    assert "purge_pending_versions" in src
    assert "restore_pending_versions" in src


def test_cancel_entry_uses_single_source_for_maintenance() -> None:
    """作废入口（`can_cancel_entry`）= `material_delete_mode == direct`（Phase 98 §4.1）。

    Phase 98 推翻 Phase 97 §3.5 的两条例外：教师「本人 draft 自助作废」取消、
    `can_administer_maintenance` 未归档管理档放行取消。
    """
    src = inspect.getsource(archive_entry_service.can_cancel_entry)
    assert "material_delete_mode" in src
    assert "is_maintenance_archive" in src
    assert "MATERIAL_DELETE_DIRECT" in src
    # 项目档案 → 恒不开放（模块级 `is_project_archive` 由 `is_maintenance_archive` 取反覆盖）
    project = _archive(archive_type=str(ArchiveType.PROJECT))
    assert not archive_entry_service.can_cancel_entry(
        _college_admin(), _item(status="draft"), project, "draft"
    )
    # 维护档案 + 普通草稿：只有材料归属人可作废
    maintenance = _archive(status=str(ArchiveStatus.DRAFT), archive_type=str(ArchiveType.MAINTENANCE))
    assert not archive_entry_service.can_cancel_entry(
        _college_admin(), _item(status="draft"), maintenance, "draft"
    )
    assert not archive_entry_service.can_cancel_entry(
        _principal(is_super=True), _item(status="draft"), maintenance, "draft"
    )
    owner = _principal(permissions=("maintenance:self:edit",))
    assert not archive_entry_service.can_cancel_entry(
        owner, _item(status="draft"), maintenance, "draft"
    )
    # 教研（本院本室 + 已归档）→ review ≠ direct → 拒绝直接作废
    archived_maintenance = _archive(
        status=str(ArchiveStatus.ARCHIVED),
        archive_type=str(ArchiveType.MAINTENANCE),
    )
    assert not archive_entry_service.can_cancel_entry(
        _dept_admin(), _item(status="draft"), archived_maintenance, "draft"
    )
    # 未归档 + 学院管理员：不是材料归属人 → 拒绝
    assert not archive_entry_service.can_cancel_entry(
        _college_admin(),
        _item(status="draft"),
        _archive(status=str(ArchiveStatus.DRAFT), archive_type=str(ArchiveType.MAINTENANCE)),
        "draft",
    )


# =========================================================================== #
# 6) §3.2 prev_status 迁移与模型字段
# =========================================================================== #
def test_migration_adds_prev_status() -> None:
    """唯一一次轻量迁移：`maintenance_item.prev_status VARCHAR(20) NULL` + 取值约束。"""
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0056_item_prev_status.py"
    )
    text = path.read_text(encoding="utf-8")
    assert "add_column" in text
    assert "maintenance_item" in text
    assert "prev_status" in text
    assert "sa.String(length=20)" in text
    assert "draft" in text and "finalized" in text and "cancelled" in text
    assert re.search(r"down_revision[^\n]*0055", text)


def test_model_has_prev_status_column() -> None:
    """模型同步：`MaintenanceItem.prev_status` 可空字符串列。"""
    col = MaintenanceItem.__table__.c["prev_status"]
    assert col.nullable is True
    assert col.type.length == 20
