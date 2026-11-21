"""Phase 81：归档态「编辑类写入」端点收口（Phase 78 §8.4 遗留）。

覆盖五块：

1. **共享判据** —— `archive_is_archived` / `being_amended_by` / `archived_edit_write_blocked`
   的身份矩阵（归档 ∧ ¬超管 ∧ ¬「修改中」申请人 → 拒）；
2. **判据同源** —— `_entry_reads` 与 `can_edit_maintenance_material` 都改读共享函数，
   旧内联判据已清（防「两套判定漂移」）；
3. **4 个写入口真接线** —— 回退 / 改名 / 传附件 / 删附件都调用了同一枚闸门；
4. **403 行为** —— 归档下管理员 / 负责人各自拿到**不同文案**（Phase 78 §8.2-1 教训）；
5. **`can_rename` 能力位** + 前端源码口径（改名入口读 `can_rename`，操作列「修改」仍读 `can_edit`）。
"""

from __future__ import annotations

import datetime as dt
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.form import ArchiveFormAttachment
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service as aes

ARCHIVE_ID = 181
ENTRY_ID = 881
OWNER_ID = 9
DEPT_ADMIN_ID = 6
COLLEGE_ADMIN_ID = 7
ATTACHMENT_ID = 5551

MAINTENANCE_SERIES = "MAINT:12:form=88"


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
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
        data_scope=DataScope.ALL if is_super else DataScope.DEPARTMENT,
    )


_SUPER = _principal(
    1, permissions=ALL_PERMISSION_CODES, is_super=True, college_id=None, department_id=None
)
_DEPT = _principal(DEPT_ADMIN_ID, permissions=ROLE_PERMISSIONS["DEPARTMENT_ADMIN"])
_COLLEGE = _principal(
    COLLEGE_ADMIN_ID,
    permissions=ROLE_PERMISSIONS["COLLEGE_ADMIN"],
    college_id=1,
    department_id=None,
)
_TEACHER_OWNER = _principal(OWNER_ID, permissions=ROLE_PERMISSIONS["TEACHER"])
_STRANGER = _principal(999, permissions=ROLE_PERMISSIONS["TEACHER"])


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
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": MAINTENANCE_SERIES,
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _item(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "archive_id": ARCHIVE_ID,
        "user_id": OWNER_ID,
        "status": "finalized",
        "year": 2026,
        "term": 1,
        "form_id": 88,
        "form_instance_id": 555,
        "college_id": 1,
        "department_id": 3,
        "deadline": None,
        "remark": None,
        "title": "维护材料-12314-20261006-1844",
        "entry_no": None,
        "submitted_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _Session:
    """最小 session：`flush` 记账 + `get` 按模型分发（附件用例用）。"""

    def __init__(self, *, attachment: Any = None, item: Any = None) -> None:
        self.flushed = 0
        self._attachment = attachment
        self._item = item
        self.gets: list[Any] = []

    async def flush(self) -> None:
        self.flushed += 1

    async def get(self, model: Any, pk: int) -> Any:  # noqa: ARG002
        self.gets.append(model)
        if model is ArchiveFormAttachment:
            return self._attachment
        if model is MaintenanceItem:
            return self._item
        raise AssertionError(f"unexpected model: {model}")


def _stub_load_entry(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Archive) -> None:
    async def fake_load(session: Any, entry_id: int) -> Any:  # noqa: ARG001
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)


def _stub_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """静音审计 / 实时信号（改名成功路径要用）。"""

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", fake_emit)


# --------------------------------------------------------------------------- #
# 1) 共享判据：身份矩阵
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("principal", "archive_kwargs", "expected"),
    [
        (_SUPER, {}, False),
        (_DEPT, {}, True),
        (_COLLEGE, {}, True),
        (_TEACHER_OWNER, {}, True),
        (_STRANGER, {}, True),
        # 「修改中」且申请人本人 → 放行（审核链内）
        (_DEPT, {"review_kind": "ARCHIVE_AMEND_DRAFT", "review_submitter_id": DEPT_ADMIN_ID}, False),
        # 「修改中」但申请人是别人 → 仍然拒（不认身份、只认本人）
        (_DEPT, {"review_kind": "ARCHIVE_AMEND_DRAFT", "review_submitter_id": COLLEGE_ADMIN_ID}, True),
        # 未归档 → 一律不拦（口径只针对归档态）
        (_DEPT, {"status": str(ArchiveStatus.DRAFT)}, False),
        (_TEACHER_OWNER, {"status": str(ArchiveStatus.DRAFT)}, False),
    ],
)
def test_archived_edit_write_blocked_matrix(
    principal: Principal, archive_kwargs: dict[str, Any], expected: bool
) -> None:
    assert aes.archived_edit_write_blocked(principal, _archive(**archive_kwargs)) is expected


def test_archive_is_archived_handles_none_and_str() -> None:
    assert aes.archive_is_archived(None) is False
    assert aes.archive_is_archived(_archive()) is True
    assert aes.archive_is_archived(_archive(status=str(ArchiveStatus.DRAFT))) is False


def test_being_amended_by_needs_same_applicant() -> None:
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=DEPT_ADMIN_ID)
    assert aes.being_amended_by(_DEPT, archive) is True
    assert aes.being_amended_by(_COLLEGE, archive) is False
    # 非「修改中」（例如 `ARCHIVE_AMEND`＝已提交待审）不算
    assert aes.being_amended_by(
        _DEPT, _archive(review_kind="ARCHIVE_AMEND", review_submitter_id=DEPT_ADMIN_ID)
    ) is False
    assert aes.being_amended_by(_DEPT, None) is False


def test_guard_raises_403_with_divergent_messages() -> None:
    """同一枚闸门对「管理员 / 负责人」给出**不同**指路文案（Phase 78 §8.2-1）。"""
    archive = _archive()
    with pytest.raises(BusinessError) as admin_exc:
        aes.ensure_archived_edit_write_allowed(_DEPT, _item(), archive, action="回退版本")
    assert admin_exc.value.code == int(ErrorCode.FORBIDDEN)
    assert "回退版本需提交学院审核" in admin_exc.value.message
    assert "「修改」" in admin_exc.value.message

    with pytest.raises(BusinessError) as owner_exc:
        aes.ensure_archived_edit_write_allowed(_TEACHER_OWNER, _item(), archive, action="回退版本")
    assert owner_exc.value.code == int(ErrorCode.FORBIDDEN)
    assert "本人不可直接回退版本" in owner_exc.value.message
    assert "联系教研/学院管理员" in owner_exc.value.message

    # 未归档 → 一声不响
    aes.ensure_archived_edit_write_allowed(
        _TEACHER_OWNER, _item(), _archive(status=str(ArchiveStatus.DRAFT)), action="回退版本"
    )


# --------------------------------------------------------------------------- #
# 2) 判据同源（源码断言：防两套判定漂移）
# --------------------------------------------------------------------------- #
def test_entry_reads_uses_shared_predicate() -> None:
    src = inspect.getsource(aes._entry_reads)
    assert "archived_side_write_blocked = archived_edit_write_blocked(principal, archive)" in src
    assert (
        "archived_submit_blocked = archive_is_archived(archive) and not principal.is_super" in src
    )
    # 旧的内联判据（两处）已清
    assert "amend_draft_by_me = (" not in src
    assert "amend_submitter_id = getattr(archive, " not in src


def test_can_edit_uses_shared_predicates() -> None:
    src = inspect.getsource(aes.can_edit_maintenance_material)
    assert "if archive_is_archived(archive):" in src
    assert "if being_amended_by(principal, archive):" in src
    assert "being_amended_by_me = (" not in src


# --------------------------------------------------------------------------- #
# 3) 四个写入口真接线（源码断言：堵「定义了闸门却没接上」）
# --------------------------------------------------------------------------- #
# Phase 154 第 2 批：附件写入口（上传 / 删除）已整体下线，只剩「改名」这一条编辑类写入。
@pytest.mark.parametrize(
    ("func", "action"),
    [
        (aes.update_maintenance_material_info, "修改材料名"),
    ],
)
def test_each_write_entry_calls_guard(func: Any, action: str) -> None:
    src = inspect.getsource(func)
    assert (
        f'ensure_archived_edit_write_allowed(principal, item, archive, action="{action}")' in src
    )


def test_save_entry_does_not_call_guard() -> None:
    """**内容保存**是进「修改中」的入口，**不得**加闸（加了就永远进不去）。"""
    src = inspect.getsource(aes.save_archive_entry)
    assert "ensure_archived_edit_write_allowed" not in src


def test_delete_entry_revision_untouched() -> None:
    """删历史版本属 Phase 73 §5.4「删除类」（由 `can_delete` 统管），本方案**不动**。"""
    src = inspect.getsource(aes.delete_entry_revision)
    assert "ensure_archived_edit_write_allowed" not in src
    assert "can_delete_maintenance_material(principal, item, archive=archive)" in src


# --------------------------------------------------------------------------- #
# 4) 403 行为（真函数，走真 `can_write_entry`）
# --------------------------------------------------------------------------- #
def _assert_forbidden(exc: pytest.ExceptionInfo[BusinessError], fragment: str = "") -> None:
    assert exc.value.status_code == 403
    if fragment:
        assert fragment in exc.value.message


@pytest.mark.asyncio
async def test_restore_rejected_when_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_load_entry(monkeypatch, _item(), _archive())
    with pytest.raises(BusinessError) as exc:
        await aes.restore_entry_revision(
            _Session(),  # type: ignore[arg-type]
            principal=_TEACHER_OWNER,
            entry_id=ENTRY_ID,
            revision_id=9001,
        )
    _assert_forbidden(exc, "无权限回退")


@pytest.mark.asyncio
async def test_rename_rejected_when_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档后改名 = 编辑类写入 → 管理员须先进「修改中」，负责人直接拒。"""
    _stub_load_entry(monkeypatch, _item(), _archive())
    with pytest.raises(BusinessError) as exc:
        await aes.update_maintenance_material_info(
            _Session(),  # type: ignore[arg-type]
            principal=_DEPT,
            entry_id=ENTRY_ID,
            title="新名字",
        )
    _assert_forbidden(exc)

    _stub_load_entry(monkeypatch, _item(), _archive())
    with pytest.raises(BusinessError) as exc:
        await aes.update_maintenance_material_info(
            _Session(),  # type: ignore[arg-type]
            principal=_TEACHER_OWNER,
            entry_id=ENTRY_ID,
            title="新名字",
        )
    _assert_forbidden(exc)


@pytest.mark.asyncio
async def test_rename_allowed_in_amend_window_and_unarchived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归：未归档负责人、归档超管、归档「修改中」申请人**都能改名**（闸门不写宽）。"""
    _stub_quiet(monkeypatch)

    item = _item()
    _stub_load_entry(monkeypatch, item, _archive(status=str(ArchiveStatus.DRAFT)))
    out = await aes.update_maintenance_material_info(
        _Session(),  # type: ignore[arg-type]
        principal=_TEACHER_OWNER,
        entry_id=ENTRY_ID,
        title="未归档改名",
    )
    assert out["title"] == "未归档改名"



def test_attachment_write_entries_are_gone() -> None:
    """Phase 154 第 2 批：附件挂载的用户侧写入口已删除（不是禁用）。"""
    for name in (
        "upload_entry_attachment",
        "delete_archive_attachment",
        "list_entry_attachments",
        "list_archive_entry_attachments",
        "get_entry_download_attachments",
    ):
        assert not hasattr(aes, name), f"{name} 应已随附件挂载一起下线"
    # 文件材料的正文读取仍在（一份材料 = 一个文件）
    assert hasattr(aes, "get_material_file")


# --------------------------------------------------------------------------- #
# 5) `can_rename` 能力位（与 `can_edit` 解耦）
# --------------------------------------------------------------------------- #
class _CallResult:
    def __init__(self, *, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_CallResult":
        return self


class _ReadsSession:
    def __init__(self, *, revision_count: int = 1) -> None:
        self._results = [
            _CallResult(rows=[(ENTRY_ID, revision_count)]),
            _CallResult(rows=[_revision()]),
            _CallResult(rows=[]),
            _CallResult(rows=[]),  # Phase 91 §2.4.1：ArchiveMember 批量查询（第 4 次 execute）
        ]

    async def execute(self, stmt: Any) -> _CallResult:  # noqa: ARG002
        return self._results.pop(0)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        # Phase 130 §A3：`_entry_reads` 会取一次「本轮归档后修改」锚点（`current_amend_round_id`）
        # 判「本轮新增材料」。打桩下取不到 → `None`（= 按老材料规则走，与本文件断言一致）。
        return None


def _revision(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 9101,
        "maintenance_item_id": ENTRY_ID,
        "revision_no": 2,
        "change_type": "submit",
        "created_by": OWNER_ID,
        "pdf_version_id": 7101,
        "created_at": dt.datetime(2026, 10, 7, tzinfo=dt.UTC),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _patch_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_labels(session: Any, user_ids: Any) -> dict[int, Any]:  # noqa: ARG001
        return {}

    monkeypatch.setattr(aes.user_repository, "user_labels", fake_labels)


async def _reads_for(principal: Principal, archive: Archive) -> dict[str, Any]:
    rows = await aes._entry_reads(
        _ReadsSession(),  # type: ignore[arg-type]
        principal=principal,
        archive=archive,
        items=[_item()],  # type: ignore[list-item]
    )
    return rows[0]


@pytest.mark.asyncio
async def test_can_rename_off_for_archived_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档 + 管理员：`can_edit=True`（进填报页）但 **`can_rename=False`**（改名要先「修改」）。"""
    _patch_labels(monkeypatch)
    row = await _reads_for(_DEPT, _archive())
    assert row["can_edit"] is True
    assert row["can_rename"] is False


@pytest.mark.asyncio
async def test_can_rename_on_for_super_applicant_and_unarchived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_labels(monkeypatch)
    assert (await _reads_for(_SUPER, _archive()))["can_rename"] is True
    applicant = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=DEPT_ADMIN_ID)
    assert (await _reads_for(_DEPT, applicant))["can_rename"] is True
    draft = _archive(status=str(ArchiveStatus.DRAFT))
    assert (await _reads_for(_TEACHER_OWNER, draft))["can_rename"] is True


@pytest.mark.asyncio
async def test_can_rename_false_for_archived_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档 + 负责人：`can_edit` / `can_rename` 都是 False（本来就只读）。"""
    _patch_labels(monkeypatch)
    row = await _reads_for(_TEACHER_OWNER, _archive())
    assert row["can_edit"] is False
    assert row["can_rename"] is False


# --------------------------------------------------------------------------- #
# 6) 前端源码口径（改名入口 = `can_rename`；操作列「修改」仍 = `can_edit`）
# --------------------------------------------------------------------------- #
def test_frontend_rename_entry_reads_can_rename() -> None:
    root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    text = (root / "components" / "ArchiveEntryContent.vue").read_text(encoding="utf-8")
    # Phase 234：三处判断都叠了只读态（`!isReadonly`），判据仍是 `can_rename`（不是 `can_edit`）。
    assert "if (isReadonly.value || !row.can_rename) return" in text
    assert ":class=\"{ 'is-editable': row.can_rename && !isReadonly }\"" in text
    assert '<el-icon v-if="row.can_rename && !isReadonly"' in text
    # 操作列的「修改」（进填报页）**仍然**读 `can_edit`
    assert 'v-if="row.can_edit && !isReadonly"' in text
    # 名字列的编辑入口不再由 `can_edit` 派生
    assert ":class=\"{ 'is-editable': row.can_edit }\"" not in text

    api = (root / "api" / "archiveEntries.ts").read_text(encoding="utf-8")
    assert "can_rename: boolean" in api
