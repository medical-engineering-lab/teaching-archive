"""Phase 154 第一批：**档案审核中（submitted / reviewing）→ 材料只读**。

背景（线上 BUG，archive 699）：`PROJECT + submitted + ARCHIVE_SUBMIT` 的项目档案
仍能被负责人直接改内容 —— 审核人看到的与落库的不是同一份。

本文件钉住四层：

1. **判据**：`can_edit_maintenance_material` 的 `archive_reviewing` 档，
   负责人 / 管理员 / **超管**一律只读；`rejected` 恢复编辑、`archived` 走原修改流程；
2. **前端只读原因**：`_archive_status_gate` 下发 `archive_reviewing`（不再混用
   `archive_status`），前端 `formReadonlyReason.ts` 有专属文案；
3. **服务层兜底**：`save_archive_entry` / `update_maintenance_material_info` /
   `add_archive_entry` / `submit_archive_entry` / `delete_maintenance_material` /
   `update_archive` 在审核中一律 403（只改能力位挡不住直连 API）；
4. **在线表格写闸**：`_ensure_archive_instance_editable` 在最前面挡审核中，
   且超管的 `_assert_instance_visible` 旁路也补齐。
"""

from __future__ import annotations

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
from app.schemas.archives import ArchiveUpdate
from app.services import archive_entry_service as aes
from app.services import archive_service
from app.services import form_service

ARCHIVE_ID = 699
ENTRY_ID = 1116
OWNER_ID = 9
DEPT_ADMIN_ID = 6
COLLEGE_ADMIN_ID = 7

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=None if is_super else 1,
        department_id=None if is_super else 3,
        permissions=frozenset(permissions),
        is_super=is_super,
        data_scope=data_scope,
    )


_SUPER = _principal(1, permissions=ALL_PERMISSION_CODES, is_super=True, data_scope=DataScope.ALL)
_DEPT = _principal(DEPT_ADMIN_ID, permissions=ROLE_PERMISSIONS["DEPARTMENT_ADMIN"])
_COLLEGE = _principal(
    COLLEGE_ADMIN_ID,
    permissions=ROLE_PERMISSIONS["COLLEGE_ADMIN"],
    data_scope=DataScope.COLLEGE,
)
_OWNER = _principal(OWNER_ID, permissions=ROLE_PERMISSIONS["TEACHER"])


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "699 项目档案",
        "archive_no": f"PROJ-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.SUBMITTED),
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
        "title": "新建 Word.docx",
        "entry_no": "12314-20261018-1443",
        "submitted_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _Session:
    """最小会话桩：只实现 `get` / `flush` / `scalar` / `execute`。"""

    def __init__(self, archive: Archive | None = None) -> None:
        self._archive = archive
        self.flushed = 0

    async def get(self, model: Any, pk: Any, **kwargs: Any) -> Any:
        if self._archive is not None and getattr(model, "__name__", "") == "Archive":
            return self._archive
        return None

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - 不应被调
        raise AssertionError("审核中闸门必须在查库 / 写库之前生效")

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover
        raise AssertionError("审核中闸门必须在查库之前生效")

    def add(self, obj: Any) -> None:  # pragma: no cover
        raise AssertionError("审核中闸门不得写入")


def _load_entry_patch(monkeypatch: pytest.MonkeyPatch, archive: Archive, item: Any) -> None:
    async def fake_load(session: Any, entry_id: int) -> tuple[Any, Archive]:
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)


# --------------------------------------------------------------------------- #
# 1) 判据矩阵：can_edit_maintenance_material
# --------------------------------------------------------------------------- #
def test_archive_in_review_reads_submitted_and_reviewing() -> None:
    assert aes.archive_in_review(_archive(status=str(ArchiveStatus.SUBMITTED))) is True
    assert aes.archive_in_review(_archive(status="reviewing")) is True
    assert aes.archive_in_review(_archive(status=str(ArchiveStatus.DRAFT))) is False
    assert aes.archive_in_review(None) is False


@pytest.mark.parametrize("status", [str(ArchiveStatus.SUBMITTED), "reviewing"])
@pytest.mark.parametrize(
    "principal",
    [_OWNER, _DEPT, _COLLEGE, _SUPER],
    ids=["owner", "dept_admin", "college_admin", "super"],
)
def test_can_edit_false_for_everyone_while_in_review(
    status: str, principal: Principal
) -> None:
    """审核中 → 负责人 / 教研 / 学院 / **超管** 全部只读，原因码统一。"""
    editable, reason = aes.can_edit_maintenance_material(
        principal, _item(), archive=_archive(status=status)
    )
    assert editable is False
    assert reason == aes.READONLY_ARCHIVE_REVIEWING == "archive_reviewing"


def test_can_edit_true_after_rejected_for_owner() -> None:
    """退回（rejected）→ 负责人恢复编辑（退回就是为了让人改）。"""
    editable, reason = aes.can_edit_maintenance_material(
        _OWNER, _item(), archive=_archive(status=str(ArchiveStatus.REJECTED))
    )
    assert editable is True
    assert reason is None


def test_can_edit_true_for_draft_owner() -> None:
    editable, reason = aes.can_edit_maintenance_material(
        _OWNER, _item(), archive=_archive(status=str(ArchiveStatus.DRAFT))
    )
    assert editable is True
    assert reason is None


def test_archived_amend_flow_unchanged_for_admin() -> None:
    """已归档：管理员仍走「直接改 → 提交审核」流程（Phase 78 §2.3(B) 不回归）。"""
    editable, reason = aes.can_edit_maintenance_material(
        _COLLEGE, _item(), archive=_archive(status=str(ArchiveStatus.ARCHIVED))
    )
    assert editable is True
    assert reason is None


def test_archived_owner_still_readonly() -> None:
    editable, reason = aes.can_edit_maintenance_material(
        _OWNER, _item(), archive=_archive(status=str(ArchiveStatus.ARCHIVED))
    )
    assert editable is False
    assert reason == "maintenance_archived"


def test_cancelled_material_reason_wins_over_reviewing() -> None:
    """材料已作废时先报作废原因（更具体），不被审核中盖掉。"""
    editable, reason = aes.can_edit_maintenance_material(
        _OWNER, _item(status="cancelled"), archive=_archive(status=str(ArchiveStatus.SUBMITTED))
    )
    assert editable is False
    assert reason == "maintenance_cancelled"


# --------------------------------------------------------------------------- #
# 2) 在线表格读闸：_archive_status_gate
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("status", [str(ArchiveStatus.SUBMITTED), "reviewing"])
def test_archive_status_gate_returns_archive_reviewing(status: str) -> None:
    editable, reason = form_service._archive_status_gate(_archive(status=status), _SUPER)
    assert editable is False
    # 超管也不例外 —— 审核期间内容必须冻结
    assert reason == "archive_reviewing"


def test_archive_status_gate_archived_keeps_old_reason() -> None:
    editable, reason = form_service._archive_status_gate(
        _archive(status=str(ArchiveStatus.ARCHIVED)), _OWNER
    )
    assert editable is False
    assert reason == "archive_status"


# --------------------------------------------------------------------------- #
# 3) 在线表格写闸：_ensure_archive_instance_editable
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_instance_write_gate_blocks_submitted_for_owner() -> None:
    session = _Session(_archive(status=str(ArchiveStatus.SUBMITTED)))
    instance = SimpleNamespace(id=555, archive_id=ARCHIVE_ID)
    with pytest.raises(BusinessError) as exc:
        await form_service._ensure_archive_instance_editable(session, _OWNER, instance)
    assert exc.value.status_code == 403
    assert "审核中" in str(exc.value)


@pytest.mark.asyncio
async def test_instance_write_gate_blocks_submitted_for_super() -> None:
    """超管的 `_assert_instance_visible` 以前直接 return —— 这条旁路已补。"""
    session = _Session(_archive(status=str(ArchiveStatus.SUBMITTED)))
    instance = SimpleNamespace(id=555, archive_id=ARCHIVE_ID, member_user_id=None, task_item_id=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session, principal=_SUPER, instance=instance, for_write=True
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_instance_write_gate_blocks_reviewing() -> None:
    session = _Session(_archive(status="reviewing"))
    instance = SimpleNamespace(id=555, archive_id=ARCHIVE_ID)
    with pytest.raises(BusinessError) as exc:
        await form_service._ensure_archive_instance_editable(session, _OWNER, instance)
    assert exc.value.status_code == 403


# --------------------------------------------------------------------------- #
# 4) 服务层入口兜底（直连 API 也必须 403）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_save_archive_entry_forbidden_while_in_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load_entry_patch(monkeypatch, _archive(), _item())
    with pytest.raises(BusinessError) as exc:
        await aes.save_archive_entry(
            _Session(), principal=_OWNER, entry_id=ENTRY_ID, content={"a": 1}
        )
    assert exc.value.status_code == 403
    assert "审核中" in str(exc.value)


@pytest.mark.asyncio
async def test_save_archive_entry_forbidden_for_super(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load_entry_patch(monkeypatch, _archive(), _item())
    with pytest.raises(BusinessError) as exc:
        await aes.save_archive_entry(
            _Session(), principal=_SUPER, entry_id=ENTRY_ID, content={"a": 1}
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_rename_forbidden_while_in_review(monkeypatch: pytest.MonkeyPatch) -> None:
    _load_entry_patch(monkeypatch, _archive(), _item())
    with pytest.raises(BusinessError) as exc:
        await aes.update_maintenance_material_info(
            _Session(), principal=_OWNER, entry_id=ENTRY_ID, title="新名字"
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_delete_material_forbidden_while_in_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load_entry_patch(monkeypatch, _archive(), _item())
    with pytest.raises(BusinessError) as exc:
        await aes.delete_maintenance_material(_Session(), principal=_SUPER, entry_id=ENTRY_ID)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_submit_entry_forbidden_while_in_review(monkeypatch: pytest.MonkeyPatch) -> None:
    maint = _archive(
        status=str(ArchiveStatus.SUBMITTED), archive_type=str(ArchiveType.MAINTENANCE)
    )
    _load_entry_patch(monkeypatch, maint, _item())
    with pytest.raises(BusinessError) as exc:
        await aes.submit_archive_entry(_Session(), principal=_OWNER, entry_id=ENTRY_ID)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_add_entry_forbidden_while_in_review(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_load_archive(session: Any, archive_id: int) -> Archive:
        return _archive()

    monkeypatch.setattr(aes, "_load_archive", fake_load_archive)
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(_Session(), principal=_SUPER, archive_id=ARCHIVE_ID)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_update_archive_forbidden_while_in_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()

    async def fake_get(session: Any, archive_id: int, **kwargs: Any) -> Archive:
        return archive

    async def fake_ctx(session: Any, principal: Principal, row: Any) -> Any:
        return archive_service.ArchiveAccessContext(
            college_id=1,
            department_id=3,
            uploader_id=OWNER_ID,
            responsible_user_id=OWNER_ID,
            status=str(ArchiveStatus.SUBMITTED),
        )

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    with pytest.raises(BusinessError) as exc:
        await archive_service.update_archive(
            _Session(),
            principal=_SUPER,
            archive_id=ARCHIVE_ID,
            payload=ArchiveUpdate(),
            meta={},
        )
    assert exc.value.status_code == 403
    assert "审核中" in str(exc.value)


@pytest.mark.asyncio
async def test_replace_material_file_forbidden_while_in_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """补充单 §3：审核中**替换文件材料**也必须 403（新入口不能绕开冻结）。"""
    _load_entry_patch(monkeypatch, _archive(), _item(form_id=None, form_instance_id=None))
    with pytest.raises(BusinessError) as exc:
        await aes.replace_material_file(
            _Session(),
            principal=_OWNER,
            entry_id=ENTRY_ID,
            file_name="新版.pdf",
            data=b"x",
        )
    assert exc.value.status_code == 403
    assert "审核中" in str(exc.value)


@pytest.mark.asyncio
async def test_replace_material_file_rejects_form_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在线表格材料没有正文文件 —— 先 400，不落到写库。"""
    _load_entry_patch(monkeypatch, _archive(status=str(ArchiveStatus.DRAFT)), _item())
    with pytest.raises(BusinessError) as exc:
        await aes.replace_material_file(
            _Session(),
            principal=_OWNER,
            entry_id=ENTRY_ID,
            file_name="新版.pdf",
            data=b"x",
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert "在线表格材料" in str(exc.value)


# --------------------------------------------------------------------------- #
# 5) 能力位：can_add_entry / 档案级 can_* 在审核中关闭
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_can_add_entry_false_while_in_review() -> None:
    assert await aes.can_add_entry(_Session(), _SUPER, _archive()) is False


def test_capabilities_source_has_in_review_gate() -> None:
    """档案级能力位源码口径：can_edit_metadata / can_submit_project 都吃 `_in_review`。"""
    raw = inspect.getsource(archive_service._archive_capabilities)
    assert '_in_review = status in (str(ArchiveStatus.SUBMITTED), "reviewing")' in raw
    assert "and not _in_review" in raw


# --------------------------------------------------------------------------- #
# 6) 前端口径：只读原因映射 + 专属文案
# --------------------------------------------------------------------------- #
def test_frontend_readonly_reason_has_archive_reviewing() -> None:
    text = (FRONTEND / "utils" / "formReadonlyReason.ts").read_text(encoding="utf-8")
    assert "archive_reviewing:" in text
    assert "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改。" in text
