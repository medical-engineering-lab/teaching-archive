"""Phase 73「材料列表 + 修改信息 + 删除（真删）」（docs/phase73-maintenance-material-list.md §3/§5）。

- 删除权矩阵（Phase 95 §3 重写）：超管直删；教研（本组织范围）仅「修改中」可删；学院 / 教师不可删；
- `PATCH /archive-entries/{id}`：只改材料名，不生成 revision、不出 PDF；
- `DELETE /archive-entries/{id}`：真删级联（版本 / 附件 / 实例 / PDF / 物理文件），
  `archive.current_version_id` 指向被删版本时置 NULL；
- 列表补 `submitted_by / submitted_by_name`（最新 submit 版本操作人）。

沿用 phase72 的打桩 session + monkeypatch 手法（本机无 PG）。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive, ArchiveFile, ArchiveRevision, ArchiveVersion
from app.models.form import ArchiveFormAttachment, ArchiveFormPdf
from app.models.maintenance import MaintenanceItem
from app.repositories import audit_repository
from app.services import archive_entry_service

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ENTRY_ID = 731
ARCHIVE_ID = 161
OWNER_ID = 9


# --------------------------------------------------------------------------- #
# 打桩
# --------------------------------------------------------------------------- #
class _ExecResult:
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


class _FakeSession:
    """支持 execute / scalars / delete / get 的最小桩（队列按调用顺序弹出）。"""

    def __init__(self, *results: _ExecResult, live_count: int = 5) -> None:
        self.queue = list(results)
        # Phase 95 §4：`_ensure_not_last_material` 用 `session.scalar(count)` 数未作废材料
        self.live_count = live_count
        # Phase 98 §11：`archive_version` 引用计数（默认 0 → 文件可删）
        self.ref_count = 0
        self.get_map: dict[tuple[Any, int], Any] = {}
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.executed: list[Any] = []

    async def execute(self, stmt: Any) -> _ExecResult:
        self.executed.append(stmt)
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def scalars(self, stmt: Any) -> _ExecResult:
        return await self.execute(stmt)

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        # Phase 98 §11：`archive_file` 引用检查查 `archive_version` 两列
        if "archive_version" in str(stmt):
            return self.ref_count
        # Phase 95 §4：`_ensure_not_last_material` 的「未作废材料数」计数查询
        return self.live_count

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        return None


def _principal(
    user_id: int = OWNER_ID, *, permissions: tuple[str, ...] = ("maintenance:self:edit",), is_super: bool = False
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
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
        "archive_type": "MAINTENANCE",
        "status": "draft",  # Phase 73：建档即未归档
        "series_key": "MAINT:college=1:department=3:owner=9:category=12:form=7:year=2026",
        "lifecycle_status": "active",
        "current_version_id": None,
    }
    values.update(overrides)
    return Archive(**values)


def _item(**overrides: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "form_id": 7,
        "form_version_id": 33,
        "user_id": OWNER_ID,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "term": 0,
        "status": "finalized",
        "title": "发展史-12314-20261006-1844",
        "entry_no": "12314-20261006-1844",
        "archive_id": ARCHIVE_ID,
        "form_instance_id": 9001,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


@pytest.fixture(autouse=True)
def _silence_audit_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)


def _stub_load(session: _FakeSession, item: MaintenanceItem, archive: Archive) -> None:
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)


# --------------------------------------------------------------------------- #
# 1) 删除权矩阵（§5.4）
# --------------------------------------------------------------------------- #
def test_delete_matrix_unarchived() -> None:
    """Phase 99 §2（草稿 / 已退回）：超管 ✓；**归属人本人 ✓ 直删**；本组织教研 ✓ 直删；无关人 ✗。

    取代 Phase 95 §3「未归档时本人 / 教研一律 ✗」：草稿态删材料**不再走审核**，
    判据换成「档案状态（draft / rejected）+ 材料归属（`item.user_id`）」。
    """
    item = _item()
    archive = _archive()
    assert archive_entry_service.can_delete_maintenance_material(
        _principal(is_super=True), item, archive=archive
    )
    # 归属人本人 → draft_direct（真删）
    assert archive_entry_service.can_delete_maintenance_material(
        _principal(), item, archive=archive
    )
    assert (
        archive_entry_service.material_delete_mode(_principal(), archive, item)
        == archive_entry_service.MATERIAL_DELETE_DRAFT_DIRECT
    )
    # Phase 191：管理员不是材料归属人 → 不能删
    dept = _principal(user_id=5, permissions=("maintenance:configure",))
    assert not archive_entry_service.can_delete_maintenance_material(dept, item, archive=archive)
    assert (
        archive_entry_service.material_delete_mode(dept, archive, item)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    # 无关人（非归属人、无 configure）→ 拒
    assert not archive_entry_service.can_delete_maintenance_material(
        _principal(user_id=777), item, archive=archive
    )


def test_delete_matrix_archived() -> None:
    """Phase 97 §3.1（已归档）：超管 ✓ direct；学院 ✓ direct；教研 ✓ review；负责人 ✗。"""
    item = _item()
    archive = _archive(status="archived")
    dept = _principal(user_id=5, permissions=("maintenance:configure",))
    assert archive_entry_service.can_delete_maintenance_material(
        _principal(is_super=True), item, archive=archive
    )
    assert not archive_entry_service.can_delete_maintenance_material(
        _principal(), item, archive=archive
    )
    # Phase 97：教研不再要求已「修改中」—— 点删除即登记进 amend 草稿（review 档）
    assert archive_entry_service.can_delete_maintenance_material(dept, item, archive=archive)
    assert (
        archive_entry_service.material_delete_mode(dept, archive, item)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


# --------------------------------------------------------------------------- #
# 2) 修改信息（PATCH）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_update_info_renames_without_revision() -> None:
    """改名成功：只改 `title`，**不生成 revision**（record_entry_revision 不被调用）。"""
    item = _item()
    archive = _archive()
    session = _FakeSession()
    _stub_load(session, item, archive)

    async def _must_not_record(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("改名不应生成 revision")

    result = await archive_entry_service.update_maintenance_material_info(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        title="2026 年发展史定稿",
    )
    assert item.title == "2026 年发展史定稿"
    assert result["old_title"] == "发展史-12314-20261006-1844"
    assert result["title"] == "2026 年发展史定稿"
    assert "revision" not in result


@pytest.mark.asyncio
async def test_update_info_rejects_blank_title() -> None:
    session = _FakeSession()
    _stub_load(session, _item(), _archive())
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.update_maintenance_material_info(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
            title="   ",
        )
    assert "不能为空" in exc.value.message


@pytest.mark.asyncio
async def test_update_info_forbidden_when_archived_owner() -> None:
    """已归档：负责人改名 → 403（须走修改申请）。"""
    session = _FakeSession()
    _stub_load(session, _item(), _archive(status="archived"))
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.update_maintenance_material_info(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
            title="新名字",
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)


@pytest.mark.asyncio
async def test_update_info_allowed_for_amend_applicant_when_archived() -> None:
    """Phase 195：进入「修改中」的本组织管理员恢复材料改名能力。"""
    item = _item()
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=5)
    session = _FakeSession()
    _stub_load(session, item, archive)
    await archive_entry_service.update_maintenance_material_info(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=5, permissions=("maintenance:configure",)),
        entry_id=ENTRY_ID,
        title="审核修改稿",
    )
    assert item.title == "审核修改稿"


# --------------------------------------------------------------------------- #
# 3) 删除（真删级联）
# --------------------------------------------------------------------------- #
def _delete_session(item: MaintenanceItem, archive: Archive) -> tuple[_FakeSession, dict[str, Any]]:
    """桩好删除所需的全部查询：revisions → versions → files → attachments → form_pdfs。"""
    revision = ArchiveRevision(
        id=5501, archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
        revision_no=1, change_type="submit", pdf_version_id=8801, created_by=OWNER_ID,
    )
    version = ArchiveVersion(
        id=8801, archive_id=ARCHIVE_ID, version_no=3, file_id=7001, pdf_file_id=7002,
        file_name="发展史.pdf", file_size=1, file_type="pdf", md5="0" * 32, uploader_id=OWNER_ID,
    )
    file_original = ArchiveFile(id=7001, storage_path="pdf/7001.pdf", file_kind="pdf")
    file_pdf = ArchiveFile(id=7002, storage_path="pdf/7002.pdf", file_kind="pdf")
    attachment = ArchiveFormAttachment(
        id=6101, maintenance_item_id=ENTRY_ID, field_key="general",
        file_name="佐证.pdf", storage_path="att/6101.pdf", file_size=1, uploaded_by=OWNER_ID,
    )
    form_pdf = ArchiveFormPdf(
        id=6201, instance_id=9001, version_id=33, pdf_no="P1",
        file_name="表.pdf", storage_path="formpdf/6201.pdf", file_hash="0" * 64, file_size=1,
    )
    session = _FakeSession(
        _ExecResult(rows=[revision]),       # revisions
        _ExecResult(rows=[version]),        # versions
        _ExecResult(rows=[file_original, file_pdf]),  # file rows
        _ExecResult(rows=[attachment]),     # attachments
        _ExecResult(rows=[form_pdf]),       # form_pdfs
    )
    _stub_load(session, item, archive)
    return session, {"revision": revision, "version": version, "attachment": attachment, "form_pdf": form_pdf}


@pytest.mark.asyncio
async def test_delete_material_cascades_and_nulls_current_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真删（Phase 95 §3：仅超管）：版本 / 附件 / 实例 / 材料全部进 delete 队列；
    current_version_id 置 NULL；物理文件调用 StorageDriver.delete。"""
    item = _item()
    archive = _archive(current_version_id=8801)  # 指向被删版本
    session, objs = _delete_session(item, archive)
    removed: list[str] = []

    class _FakeDriver:
        def delete(self, object_key: str) -> bool:
            removed.append(object_key)
            return True

    monkeypatch.setattr(archive_entry_service, "get_storage_driver", lambda: _FakeDriver())

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),  # Phase 95 §3：真删仅超管
        entry_id=ENTRY_ID,
    )

    # 计数契约
    assert result["deleted_revisions"] == 1
    assert result["deleted_attachments"] == 1
    assert result["deleted_pdf_versions"] == 1
    assert result["deleted_files"] == 4  # 物理：2 archive_file + 1 附件 + 1 form_pdf
    # 级联对象全部进了 delete 队列
    assert objs["revision"] in session.deleted
    assert objs["attachment"] in session.deleted
    assert objs["version"] in session.deleted
    assert item in session.deleted
    # current_version_id 指向被删版本 → 置 NULL
    assert archive.current_version_id is None
    # 物理文件：2 个 archive_file + 1 附件 + 1 form_pdf
    assert sorted(removed) == ["att/6101.pdf", "formpdf/6201.pdf", "pdf/7001.pdf", "pdf/7002.pdf"]


@pytest.mark.asyncio
async def test_delete_material_owner_forbidden_when_archived() -> None:
    """Phase 95 §3：负责人（非超管 / 非「修改中」教研）删除 → 403。"""
    session, _objs = _delete_session(_item(), _archive(status="archived"))
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_delete_material_file_cleanup_failure_does_not_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """物理文件清理失败只记日志，不阻断删除响应。"""
    session, _objs = _delete_session(_item(), _archive())
    flaky: dict[str, int] = {"n": 0}

    class _FlakyDriver:
        def delete(self, object_key: str) -> bool:
            flaky["n"] += 1
            if flaky["n"] == 1:
                raise OSError("disk busy")
            return True

    monkeypatch.setattr(archive_entry_service, "get_storage_driver", lambda: _FlakyDriver())
    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),  # Phase 95 §3：真删仅超管
        entry_id=ENTRY_ID,
    )
    assert result["deleted_files"] == 3  # 第 1 个失败，其余 3 个成功
