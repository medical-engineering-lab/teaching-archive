"""Phase 75：维护档案「整档提交 + 按材料附件 + 删历史记录」。

口径见 `docs/phase75-maintenance-detail-v2.md`：

- `can_submit_maintenance`：负责人本人 / 管理员；**不设截止闸门**（与 `can_add_entry` 的关键差异）；
- `maintenance_submit_precheck`：**三布尔齐算** —— `has_form_materials` / `all_have_revision`
  / `has_attachments`；作废材料不参与；
- `submit_maintenance_archive`：独立端点（不复用 `PATCH /archives/{id}`）；**幂等**
  （已归档 → 200 + 当前详情，不重复生成）；审计 `action=submit_maintenance` + `archives` 事件；
- `list_archive_entry_attachments`：档案级聚合，带 `entry_id` / `entry_title`；
- `delete_entry_revision`：仅删**非当前版本**（当前版本 = 该材料最新 `revision_no`），
  连 `archive_version` + `archive_file` + 物理文件一起删；强制审计。

本机没有 PostgreSQL（`conftest.py` 指向不可用端口），全部用**按序出队**的打桩 session +
monkeypatch 验证服务层口径；pytest-asyncio 严格模式。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes
from app.services import archive_service, system_config_service

ARCHIVE_ID = 161
ENTRY_ID = 771
REVISION_ID = 5001
OWNER_ID = 9
OTHER_ID = 12

SELF_EDIT = ("maintenance:self:edit",)
_SENTINEL_DETAIL = object()


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
class _Res:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> _Res:
        return self


class _Session:
    """按调用顺序出队的 session 打桩（`scalars` / `execute` / `scalar` / `get`）。"""

    def __init__(
        self,
        *,
        scalars: list[Any] | None = None,
        execute: list[Any] | None = None,
        scalar: list[Any] | None = None,
        get_map: dict[tuple[Any, int], Any] | None = None,
    ) -> None:
        self._scalars = list(scalars or [])
        self._execute = list(execute or [])
        self._scalar = list(scalar or [])
        self._get_map = dict(get_map or {})
        self.deleted: list[Any] = []
        self.added: list[Any] = []
        self.flushes = 0

    async def scalars(self, stmt: Any) -> _Res:
        return _Res(self._scalars.pop(0) if self._scalars else [])

    async def execute(self, stmt: Any) -> _Res:
        return _Res(self._execute.pop(0) if self._execute else [])

    async def scalar(self, stmt: Any) -> Any:
        return self._scalar.pop(0) if self._scalar else None

    async def get(self, model: Any, pk: Any) -> Any:
        return self._get_map.get((model, int(pk)))

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1


class _Driver:
    def __init__(self) -> None:
        self.deleted_paths: list[str] = []

    def delete(self, path: str) -> bool:
        self.deleted_paths.append(path)
        return True


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = SELF_EDIT,
    is_super: bool = False,
    college_id: int | None = 1,
    department_id: int | None = 3,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        is_super=is_super,
    )


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "发展史",
        "archive_no": f"MAINT-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.DRAFT),
        "series_key": None,
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _item(item_id: int, **overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": item_id,
        "archive_id": ARCHIVE_ID,
        "year": 2026,
        "term": 1,
        "user_id": OWNER_ID,
        "form_id": 31,
        "form_instance_id": item_id * 10,
        "form_version_id": 7,
        "title": None,
        "entry_no": None,
        "status": aes.STATUS_DRAFT,
        "deadline": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --------------------------------------------------------------------------- #
# 1) can_submit_maintenance
# --------------------------------------------------------------------------- #
def test_super_can_submit() -> None:
    assert aes.can_submit_maintenance(_principal(is_super=True, permissions=()), _archive()) is True


def test_configure_in_scope_can_submit() -> None:
    p = _principal(permissions=("maintenance:configure",))
    assert aes.can_submit_maintenance(p, _archive()) is True


def test_owner_can_submit_without_deadline_gate() -> None:
    """**关键差异**：过截止仍可整档提交（`can_add_entry` 会拒，本函数不看 deadline）。"""
    archive = _archive()
    archive.deadline = None  # 占位，真正判据是函数不查 deadline
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert aes.can_submit_maintenance(p, archive) is True


def test_archived_denied() -> None:
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert aes.can_submit_maintenance(p, _archive(status=str(ArchiveStatus.ARCHIVED))) is False


def test_void_denied() -> None:
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert aes.can_submit_maintenance(p, _archive(status=str(ArchiveStatus.VOID))) is False


def test_lifecycle_closed_denied() -> None:
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert aes.can_submit_maintenance(p, _archive(lifecycle_status="closed")) is False


def test_non_owner_teacher_denied() -> None:
    p = _principal(permissions=SELF_EDIT, user_id=OTHER_ID)
    assert aes.can_submit_maintenance(p, _archive()) is False


def test_project_archive_denied() -> None:
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert aes.can_submit_maintenance(p, _archive(archive_type=str(ArchiveType.PROJECT))) is False


# --------------------------------------------------------------------------- #
# 2) 三布尔：_items_with_revision / _archive_has_attachments
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_items_with_revision_filters_zero() -> None:
    session = _Session(execute=[[(11, 3), (12, 0), (None, 4)]])
    got = await aes._items_with_revision(session, [11, 12, 13])  # noqa: SLF001
    assert got == {11}


@pytest.mark.asyncio
async def test_items_with_revision_empty_ids_short_circuits() -> None:
    session = _Session()
    assert await aes._items_with_revision(session, []) == set()  # noqa: SLF001


@pytest.mark.asyncio
async def test_archive_has_attachments_true() -> None:
    session = _Session(scalar=[2])
    assert await aes._archive_has_attachments(session, [_item(1)]) is True  # noqa: SLF001


@pytest.mark.asyncio
async def test_archive_has_attachments_false_and_no_items() -> None:
    assert await aes._archive_has_attachments(_Session(scalar=[0]), [_item(1)]) is False  # noqa: SLF001
    assert await aes._archive_has_attachments(_Session(), []) is False  # noqa: SLF001


# --------------------------------------------------------------------------- #
# 3) maintenance_submit_precheck：三布尔分类（含作废排除）
# --------------------------------------------------------------------------- #
async def _precheck(
    monkeypatch: pytest.MonkeyPatch,
    items: list[SimpleNamespace],
    *,
    have: set[int] | None = None,
    has_attachments: bool = False,
) -> dict[str, Any]:
    session = _Session(scalars=[items])

    async def fake_have(_session: Any, item_ids: list[int]) -> set[int]:
        return set(have or set())

    async def fake_att(_session: Any, _items: list[Any]) -> bool:
        return has_attachments

    monkeypatch.setattr(aes, "_items_with_revision", fake_have)
    monkeypatch.setattr(aes, "_archive_has_attachments", fake_att)
    return await aes.maintenance_submit_precheck(session, archive=_archive())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_precheck_form_materials_all_have_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = await _precheck(monkeypatch, [_item(1), _item(2)], have={1, 2})
    assert out["has_form_materials"] is True
    assert out["all_have_revision"] is True
    assert out["missing_revision_ids"] == []


@pytest.mark.asyncio
async def test_precheck_form_materials_missing_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = await _precheck(monkeypatch, [_item(1), _item(2)], have={1})
    assert out["all_have_revision"] is False
    assert out["missing_revision_ids"] == [2]


@pytest.mark.asyncio
async def test_precheck_attachment_only_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅附件型：无表格材料 + 有附件 → 放行。"""
    out = await _precheck(monkeypatch, [_item(1, form_id=None)], has_attachments=True)
    assert out["has_form_materials"] is False
    assert out["all_have_revision"] is False
    assert out["has_attachments"] is True


@pytest.mark.asyncio
async def test_precheck_empty_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """空档案：无材料 + 无附件 → 两布尔全假（服务层据此 400）。"""
    out = await _precheck(monkeypatch, [])
    assert out["has_form_materials"] is False
    assert out["has_attachments"] is False


@pytest.mark.asyncio
async def test_precheck_excludes_cancelled_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """作废材料不参与「每份都要有内容」判定。"""
    items = [_item(1), _item(2, status=aes.STATUS_CANCELLED)]
    out = await _precheck(monkeypatch, items, have={1})
    assert [i.id for i in out["items"]] == [1]
    assert out["all_have_revision"] is True


# --------------------------------------------------------------------------- #
# 4) submit_maintenance_archive
# --------------------------------------------------------------------------- #
def _stub_submit_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: Archive,
    precheck: dict[str, Any],
    detail: Any = _SENTINEL_DETAIL,
) -> dict[str, list[Any]]:
    """打桩整档提交的全部外部依赖，返回调用记录。"""
    log: dict[str, list[Any]] = {"revisions": [], "audits": [], "emits": [], "get_archive": []}

    async def fake_load(_session: Any, _archive_id: int) -> Archive:
        return archive

    async def fake_precheck(_session: Any, *, archive: Archive) -> dict[str, Any]:  # noqa: ARG001
        return precheck

    async def fake_ident(_session: Any, item: Any, *, at: Any = None, title: Any = None) -> tuple[str, str]:  # noqa: ARG001
        return f"NO-{item.id}", f"材料{item.id}"

    async def fake_revision(_session: Any, **kwargs: Any) -> Any:
        log["revisions"].append(kwargs)
        return SimpleNamespace(id=REVISION_ID, revision_no=len(log["revisions"]) + 1, pdf_version_id=1)

    async def fake_audit(_session: Any, _principal: Any, _op: Any, **kwargs: Any) -> None:
        log["audits"].append(kwargs)

    async def fake_emit(_session: Any, archive_id: int, action: str) -> None:
        log["emits"].append((archive_id, action))

    async def fake_get_archive(_session: Any, *, principal: Any, archive_id: int) -> Any:  # noqa: ARG001
        log["get_archive"].append(archive_id)
        return detail

    async def fake_business_now(_session: Any) -> dt.datetime:
        return dt.datetime(2026, 10, 7, tzinfo=dt.UTC)

    monkeypatch.setattr(aes, "_load_archive", fake_load)
    monkeypatch.setattr(aes, "maintenance_submit_precheck", fake_precheck)
    monkeypatch.setattr(aes, "ensure_entry_submission_identity", fake_ident)
    monkeypatch.setattr(aes, "record_entry_revision", fake_revision)
    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(archive_service, "get_archive", fake_get_archive)
    monkeypatch.setattr(system_config_service, "business_now", fake_business_now)
    return log


@pytest.mark.asyncio
async def test_submit_idempotent_when_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    """**幂等**：已归档 → 返回当前详情，**不重复生成** submit 版本。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    log = _stub_submit_env(
        monkeypatch, archive=archive, precheck={"items": [], "missing_revision_ids": []}
    )
    out = await aes.submit_maintenance_archive(
        _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
    )
    assert out is _SENTINEL_DETAIL
    assert log["revisions"] == []
    assert log["get_archive"] == [ARCHIVE_ID]


@pytest.mark.asyncio
async def test_submit_rejects_project_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(archive_type=str(ArchiveType.PROJECT))
    _stub_submit_env(monkeypatch, archive=archive, precheck={})
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_submit_forbidden_for_non_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_submit_env(monkeypatch, archive=_archive(), precheck={})
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(user_id=OTHER_ID),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_submit_rejects_missing_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    """有表格材料但任一份无内容版本 → 400「还有 N 份材料未填写，无法提交」（Phase 107 文案）。"""
    _stub_submit_env(
        monkeypatch,
        archive=_archive(),
        precheck={
            "items": [_item(1)],
            "has_form_materials": True,
            "all_have_revision": False,
            "has_attachments": False,
            "missing_revision_ids": [2, 3],
        },
    )
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    # Phase 107：文案由 `submit_maintenance_blocked_reason()` 唯一产出
    assert "还有 2 份材料未填写，无法提交" in str(exc.value)


@pytest.mark.asyncio
async def test_submit_rejects_empty_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """空档案（无材料且无附件）→ 400「还没有材料，无法提交」（Phase 107 文案）。"""
    _stub_submit_env(
        monkeypatch,
        archive=_archive(),
        precheck={
            "items": [],
            "has_form_materials": False,
            "all_have_revision": False,
            "has_attachments": False,
            "missing_revision_ids": [],
        },
    )
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
        )
    assert "还没有材料，无法提交" in str(exc.value)


@pytest.mark.asyncio
async def test_submit_attachment_only_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅附件型（无表格材料 + 有附件）→ 放行，逐条材料生成 submit 版本。"""
    archive = _archive()
    log = _stub_submit_env(
        monkeypatch,
        archive=archive,
        precheck={
            "items": [_item(1, form_id=None)],
            "has_form_materials": False,
            "all_have_revision": False,
            "has_attachments": True,
            "missing_revision_ids": [],
        },
    )
    await aes.submit_maintenance_archive(
        _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
    )
    assert len(log["revisions"]) == 1
    assert log["revisions"][0]["change_type"] == aes.CHANGE_SUBMIT
    assert log["revisions"][0]["generate_pdf"] is True
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert archive.archived_at is not None


@pytest.mark.asyncio
async def test_submit_writes_audit_and_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """审计 `action=submit_maintenance` + `materials/submitted/rejected` 计数；事件已推。"""
    archive = _archive()
    log = _stub_submit_env(
        monkeypatch,
        archive=archive,
        precheck={
            "items": [_item(1), _item(2)],
            "has_form_materials": True,
            "all_have_revision": True,
            "has_attachments": False,
            "missing_revision_ids": [],
        },
    )
    await aes.submit_maintenance_archive(
        _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
    )
    assert len(log["revisions"]) == 2  # 每条材料一条 submit 版本
    assert len(log["audits"]) == 1
    detail = log["audits"][0]["detail"]
    assert detail["action"] == "submit_maintenance"
    assert detail["materials"] == 2
    assert detail["submitted"] == 2
    assert detail["rejected"] == 0
    assert log["emits"] == [(ARCHIVE_ID, "maintenance_submitted")]


# --------------------------------------------------------------------------- #
# 5) list_archive_entry_attachments
# --------------------------------------------------------------------------- #





def _stub_delete_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    item: Any,
    archive: Archive,
    revision: Any,
    current_no: int,
    allowed: bool = True,
    version: Any = None,
    driver: _Driver | None = None,
    ref_counts: list[int] | None = None,
    file_map: dict[int, Any] | None = None,
) -> tuple[dict[str, list[Any]], _Session]:
    """Phase 92 §1：`scalar` 队列 = [current_no, *ref_counts]（ref_counts 为逐 file 的
    「仍被 archive_version 引用数」）；`file_map` 注册 `session.get(ArchiveFile, fid)`。"""
    log: dict[str, list[Any]] = {"audits": [], "emits": []}
    d = driver or _Driver()
    get_map: dict[tuple[Any, int], Any] = {}
    if revision is not None:
        get_map[(aes.ArchiveRevision, int(REVISION_ID))] = revision
    if version is not None:
        get_map[(aes.ArchiveVersion, int(version.id))] = version
    for fid, row in (file_map or {}).items():
        get_map[(aes.ArchiveFile, int(fid))] = row

    async def fake_load(_s: Any, _entry_id: int) -> tuple[Any, Archive]:
        return item, archive

    def fake_can_delete(_p: Any, _i: Any, archive: Any = None) -> bool:  # noqa: ARG001
        return allowed

    async def fake_audit(_s: Any, _p: Any, _op: Any, **kwargs: Any) -> None:
        log["audits"].append(kwargs)

    async def fake_emit(_s: Any, archive_id: int, action: str) -> None:
        log["emits"].append((archive_id, action))

    monkeypatch.setattr(aes, "_load_entry", fake_load)
    monkeypatch.setattr(aes, "can_delete_maintenance_material", fake_can_delete)
    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "get_storage_driver", lambda: d)

    session = _Session(
        scalar=[current_no, *(ref_counts or [])],
        get_map=get_map,
    )
    return log, session


def _revision(revision_no: int, *, pdf_version_id: int | None = None) -> Any:
    return SimpleNamespace(
        id=REVISION_ID, maintenance_item_id=ENTRY_ID, revision_no=revision_no,
        pdf_version_id=pdf_version_id,
    )


@pytest.mark.asyncio
async def test_delete_revision_non_current_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive()
    item = _item(ENTRY_ID)
    version = SimpleNamespace(id=77, file_id=700, pdf_file_id=701)
    log, session = _stub_delete_env(
        monkeypatch, item=item, archive=archive, revision=_revision(2, pdf_version_id=77),
        current_no=3, version=version,
        ref_counts=[0, 0],
        file_map={
            700: SimpleNamespace(id=700, storage_path="p/700"),
            701: SimpleNamespace(id=701, storage_path="p/701"),
        },
    )
    out = await aes.delete_entry_revision(
        session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
    )
    assert out["revision_no"] == 2
    assert out["deleted_files"] == 2
    assert out["file_deleted"] is True
    assert out["files_kept"] == []
    assert out["current_revision_no"] == 3
    assert log["audits"][0]["detail"]["action"] == "delete_entry_revision"
    assert log["audits"][0]["detail"]["file_deleted"] is True
    assert log["emits"] == [(ARCHIVE_ID, "entry_revision_deleted")]


@pytest.mark.asyncio
async def test_delete_revision_current_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """当前版本（最新 `revision_no`）拒删。"""
    _log, session = _stub_delete_env(
        monkeypatch, item=_item(ENTRY_ID), archive=_archive(),
        revision=_revision(3), current_no=3,
    )
    with pytest.raises(BusinessError) as exc:
        await aes.delete_entry_revision(
            session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_delete_revision_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _log, session = _stub_delete_env(
        monkeypatch, item=_item(ENTRY_ID), archive=_archive(), revision=None, current_no=3
    )
    with pytest.raises(BusinessError) as exc:
        await aes.delete_entry_revision(
            session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.VERSION_NOT_FOUND)


@pytest.mark.asyncio
async def test_delete_revision_foreign_entry_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    other = SimpleNamespace(id=REVISION_ID, maintenance_item_id=999, revision_no=2, pdf_version_id=None)
    _log, session = _stub_delete_env(
        monkeypatch, item=_item(ENTRY_ID), archive=_archive(), revision=other, current_no=3
    )
    with pytest.raises(BusinessError) as exc:
        await aes.delete_entry_revision(
            session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.VERSION_NOT_FOUND)


@pytest.mark.asyncio
async def test_delete_revision_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    _log, session = _stub_delete_env(
        monkeypatch, item=_item(ENTRY_ID), archive=_archive(),
        revision=_revision(2), current_no=3, allowed=False,
    )
    with pytest.raises(BusinessError) as exc:
        await aes.delete_entry_revision(
            session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_delete_revision_current_file_version_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 92 §1.2-2：被删版本恰是档案「当前文件版本」（current_version_id）→ 400。"""
    archive = _archive(current_version_id=77)
    version = SimpleNamespace(id=77, file_id=700, pdf_file_id=None)
    log, session = _stub_delete_env(
        monkeypatch, item=_item(ENTRY_ID), archive=archive,
        revision=_revision(2, pdf_version_id=77), current_no=3, version=version,
    )
    with pytest.raises(BusinessError) as exc:
        await aes.delete_entry_revision(
            session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "当前版本" in exc.value.message
    assert log["emits"] == []


@pytest.mark.asyncio
async def test_delete_revision_shared_file_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 92 §1.2-4：同一 file 仍被另一条 archive_version 引用 → 只删 revision，保留文件。"""
    archive = _archive()
    item = _item(ENTRY_ID)
    version = SimpleNamespace(id=77, file_id=700, pdf_file_id=701)
    log, session = _stub_delete_env(
        monkeypatch, item=item, archive=archive, revision=_revision(2, pdf_version_id=77),
        current_no=3, version=version,
        ref_counts=[1, 0],  # 700 仍被引用；701 无引用
        file_map={701: SimpleNamespace(id=701, storage_path="p/701")},
    )
    out = await aes.delete_entry_revision(
        session, principal=_principal(), entry_id=ENTRY_ID, revision_id=REVISION_ID  # type: ignore[arg-type]
    )
    assert out["deleted_files"] == 1
    assert out["file_deleted"] is True
    assert out["files_kept"] == [700]
    assert log["audits"][0]["detail"]["files_kept"] == [700]
    assert log["audits"][0]["detail"]["file_deleted"] is True


# --------------------------------------------------------------------------- #
# 7) 导出契约
# --------------------------------------------------------------------------- #
def test_phase75_symbols_exported() -> None:
    for name in (
        "can_submit_maintenance",
        "maintenance_submit_precheck",
        "submit_maintenance_archive",
        # Phase 154：`list_archive_entry_attachments` 已随附件挂载下线，
        # 文件材料的正文读取改为 `get_material_file`。
        "get_material_file",
        "delete_entry_revision",
    ):
        assert name in aes.__all__, name


def test_all_is_sorted_case_sensitive() -> None:
    """`__all__` 保持字典序（ruff 未开 RUF022，但仓库约定如此）。"""
    assert aes.__all__ == sorted(aes.__all__)
