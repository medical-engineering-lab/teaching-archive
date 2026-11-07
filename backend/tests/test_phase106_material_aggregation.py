"""Phase 106：**材料作为唯一聚合根** —— 后端契约。

口径见 `docs/phase106-material-as-aggregation-root.md`：

- §三.2：材料的**附件清单**同时包含「材料自己的附件」与「旧成员通道附件」；
- §四.3：旧 `archive_member_attachment` 行**只读**（不下发 `attachment_id`，避免与
  `archive_form_attachment.id` 串号误删）；成员附件**新上传落材料**，不再新写该表；
- §四.3：该成员没有材料行时，上传自动建一条**无表**材料（`form_id IS NULL`）；
- §五：`rejected` 保存后仍是 `rejected`（只有重新提交才转 `finalized`）。

本文件只做单测（假 Session），不连库。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.models.archive import Archive, ArchiveMemberAttachment
from app.models.form import ArchiveFormAttachment
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service, maintenance_chain_service

ARCHIVE_ID = 151
ENTRY_ID = 701
OWNER_ID = 9
MEMBER_ID = 77
YEAR = 2026


# --------------------------------------------------------------------------- #
# 打桩
# --------------------------------------------------------------------------- #
class _ExecResult:
    """`session.execute(...)` 的返回值：同时支持 scalar / scalars().all() 用法。"""

    def __init__(self, *, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = list(rows or [])

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalar_one(self) -> Any:
        return self._scalar

    def scalar(self) -> Any:
        return self._scalar

    def scalars(self) -> "_ExecResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, *results: _ExecResult) -> None:
        self.queue = list(results)
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0
        self.get_map: dict[tuple[Any, int], Any] = {}
        self.stmts: list[Any] = []
        self._next_id = 9000

    def queue_exec(self, result: _ExecResult) -> None:
        self.queue.append(result)

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    def sql_texts(self) -> list[str]:
        return [str(stmt.compile(dialect=postgresql.dialect())).lower() for stmt in self.stmts]

    async def execute(self, stmt: Any) -> _ExecResult:
        self.stmts.append(stmt)
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def scalars(self, stmt: Any) -> _ExecResult:
        """`session.scalars(...)`（部分服务用这个入口）—— 与 `execute` 共用队列。"""
        return await self.execute(stmt)

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            self._next_id += 1
            obj.id = self._next_id

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                self._next_id += 1
                obj.id = self._next_id

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        is_super=is_super,
        permissions=frozenset(permissions),
    )


def _archive(*, archive_type: str = "PROJECT", status: str = "draft") -> Archive:
    archive = Archive(
        id=ARCHIVE_ID,
        name="教学活动",
        archive_no="P-151",
        year=YEAR,
        college_id=1,
        department_id=3,
        status=status,
        archive_type=archive_type,
        lifecycle_status="active",
    )
    archive.deleted_at = None
    return archive


def _item(**overrides: Any) -> MaintenanceItem:
    item = MaintenanceItem(
        id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        user_id=OWNER_ID,
        college_id=1,
        department_id=3,
        year=YEAR,
        term=0,
        status="draft",
        form_instance_id=187,
    )
    for key, value in overrides.items():
        setattr(item, key, value)
    return item


def _material_attachment(attachment_id: int = 9001) -> ArchiveFormAttachment:
    row = ArchiveFormAttachment(
        id=attachment_id,
        instance_id=187,
        maintenance_item_id=ENTRY_ID,
        field_key="__general_attachment__",
        file_name="教案.pdf",
        storage_path="form-attachments/x.pdf",
        file_size=1024,
        uploaded_by=OWNER_ID,
        uploaded_at=dt.datetime(2026, 10, 5, tzinfo=dt.UTC),
    )
    row.deleted_at = None
    return row


def _legacy_attachment(attachment_id: int = 77) -> ArchiveMemberAttachment:
    row = ArchiveMemberAttachment(
        id=attachment_id,
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        file_id=501,
        original_name="旧通道.docx",
        file_size=2048,
        file_type="original",
        remark=None,
        uploaded_by=MEMBER_ID,
        created_at=dt.datetime(2026, 10, 4, tzinfo=dt.UTC),
    )
    row.deleted_at = None
    return row


async def _no_labels(session: Any, ids: Any) -> dict[int, tuple[Any, Any]]:  # noqa: ARG001
    return {int(i): (None, f"用户{i}") for i in ids}


# --------------------------------------------------------------------------- #
# 1) 材料的附件清单：材料附件 + 旧成员通道（只读）
# --------------------------------------------------------------------------- #













def _fake_load(archive: Any):
    async def _load(session: Any, archive_id: int) -> Any:  # noqa: ARG001
        return archive

    return _load


# --------------------------------------------------------------------------- #
# 2) 成员附件上传改为「落材料」
# --------------------------------------------------------------------------- #
class _FakeUpload:
    """`UploadFile` 的最小替身（`upload_member_attachment` 只用到这两个成员）。"""

    def __init__(self, filename: str, payload: bytes = b"hello") -> None:
        self.filename = filename
        self._payload = payload

    async def read(self) -> bytes:
        return self._payload


@pytest.mark.asyncio
async def test_upload_member_attachment_writes_material_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 154 已下线**：成员附件上传通道整体删除（行为由材料链路接替）。

    旧用例验的是「上传挂到成员材料的 `archive_form_attachment`」—— 现在建文件材料
    的唯一入口是 `POST /archives/{id}/entries/upload`（上传即建材料），
    该行为由 `test_phase154_attachment_only_project.py` 与
    `test_phase154_review_freeze.py` 覆盖。这里改成**反向守卫**：
    旧函数不许回来，且新的建材料入口存在。
    """
    assert not hasattr(maintenance_chain_service, "upload_member_attachment"), (
        "成员附件上传通道已随 Phase 154 下线，不要加回来"
    )
    # 新的唯一入口仍在
    from app.api.v1.endpoints import archive_entries as ep

    paths = {getattr(r, "path", "") for r in ep.router.routes}
    assert "/archives/{archive_id}/entries/upload" in paths
    assert "/archive-entries/{entry_id}/file" in paths


def _fake_return(value: Any):
    async def _ret(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return value

    return _ret


def test_upload_member_attachment_source_has_no_legacy_constructor() -> None:
    """反向守卫：旧上传函数与旧能力位判定函数都不存在（Phase 154 下线）。

    旧断言查的是 `upload_member_attachment` 源码里没有 `ArchiveMemberAttachment(`，
    函数本身已删除 → 改成「函数不存在」，守住同样的边界。
    """
    assert not hasattr(maintenance_chain_service, "upload_member_attachment")
    assert not hasattr(maintenance_chain_service, "_member_upload_admin_tier")
    assert not hasattr(maintenance_chain_service, "_member_attachment_counts")
    # 旧通道模型仍然保留（不删表），但**不得**再被材料链路作为计数来源
    from app.services import maintenance_chain_service as mcs

    counter = __import__("inspect").getsource(mcs._member_file_material_counts)
    assert "ArchiveMemberAttachment" not in counter


# --------------------------------------------------------------------------- #
# 3) 找/建该成员的材料
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_member_material_reuses_empty_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """有**空材料** → 直接复用它（顺带补材料名），不新建。"""
    archive = _archive(archive_type="PROJECT")
    empty = _item(form_id=None, title=None)
    session = _FakeSession(_ExecResult(rows=[empty]))

    material = await archive_entry_service.find_or_create_member_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=archive,
        member_user_id=OWNER_ID,
        title="上传件.pdf",
    )

    assert material is empty
    assert material.title == "上传件.pdf"
    assert not session.added


@pytest.mark.asyncio
async def test_member_material_falls_back_to_existing(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有空材料 → 复用该成员**最早**的未作废材料（有表项目档案的常态）。"""
    archive = _archive(archive_type="PROJECT")
    existing = _item(form_id=7, form_instance_id=187)
    # 第 1 次 = 空材料查询（空）；第 2 次 = 该成员最早材料
    session = _FakeSession(_ExecResult(rows=[]), _ExecResult(rows=[existing]))

    material = await archive_entry_service.find_or_create_member_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=archive,
        member_user_id=OWNER_ID,
    )

    assert material is existing
    assert not session.added


@pytest.mark.asyncio
async def test_member_material_creates_formless_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没有材料行 → **新建一条无表材料**（`form_id IS NULL`，§四.3）。"""
    archive = _archive(archive_type="PROJECT")
    session = _FakeSession(_ExecResult(rows=[]), _ExecResult(rows=[]))

    async def _no_deadline(sess: Any, arch: Any, *, year: int, term: int) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(archive_entry_service, "_entry_deadline_default", _no_deadline)
    monkeypatch.setattr(archive_entry_service, "_audit", _noop)

    material = await archive_entry_service.find_or_create_member_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=archive,
        member_user_id=OWNER_ID,
    )

    assert material.form_id is None
    assert material.user_id == OWNER_ID
    assert material.archive_id == ARCHIVE_ID
    assert material.term == 0


async def _noop(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
    return None


# --------------------------------------------------------------------------- #
# 4) rejected 保存后仍是 rejected
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_save_entry_keeps_rejected_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """`rejected` 材料保存后**仍是** `rejected`（只有重新提交才转 `finalized`）。"""
    item = _item(status="rejected")
    archive = _archive(archive_type="PROJECT", status="rejected")
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    revision = archive_entry_service.ArchiveRevision(
        id=1, maintenance_item_id=ENTRY_ID, revision_no=2, change_type="save"
    )

    async def fake_record(sess: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return revision

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)
    monkeypatch.setattr(archive_entry_service, "_write_entry_data", _noop)
    monkeypatch.setattr(archive_entry_service, "_audit", _noop)
    monkeypatch.setattr(archive_entry_service, "_emit", _noop)

    await archive_entry_service.save_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        content={"a": 1},
    )

    assert item.status == "rejected"
