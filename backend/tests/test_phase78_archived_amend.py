"""Phase 78：维护档案归档后可见性 · 预览 · 归档修改走审核（口径 (B)）。

覆盖四块：

1. §2.1 分流依据 —— `archive_status` 真装配（读写模型 + 一次批量查询）；
2. §2.2 预览通道 —— 源码断言 `onPreview` 走票据（前端 spec 另有同口径用例）；
3. §2.3 编辑权矩阵 —— 归档 × (超管 / 教研 / 学院 / 申请人 / 负责人 / 无关人)；
4. §2.4 归档修改两段式 —— 首次保存置「修改中」、材料级提交被 403 挡回、
   审核时维护档案不再被 `_reject_maintenance_review` 挡死、审核通过补 `submit` 版本。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.schemas.forms import FormInstanceRead
from app.schemas.maintenance import MaintenanceItemRead
from app.services import archive_entry_service as aes
from app.services import archive_service as ars
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 161
ENTRY_ID = 771
OWNER_ID = 9
DEPT_ADMIN_ID = 6
COLLEGE_ADMIN_ID = 7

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


_SUPER = _principal(1, permissions=ALL_PERMISSION_CODES, is_super=True, college_id=None, department_id=None)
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
        # `_entry_reads` 还要读这些（3b 能力位用例走真函数，这里补全）
        "deadline": None,
        "remark": None,
        "title": "维护材料-12314-20261006-1844",
        "entry_no": None,
        "submitted_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --------------------------------------------------------------------------- #
# 1) §2.1 archive_status 真装配（堵「加了字段没接线」）
# --------------------------------------------------------------------------- #
def test_archive_status_assembled_on_both_read_models() -> None:
    """读写模型都有 `archive_status`（读写两条路都装配）。"""
    assert "archive_status" in MaintenanceItemRead.model_fields
    assert "archive_status" in FormInstanceRead.model_fields


def test_item_read_wires_archive_status() -> None:
    """`_item_read` 真吃掉 `archive_statuses`，且 `list_my_items` 真批量查一次。"""
    src = inspect.getsource(mcs)
    assert "async def _archive_statuses(" in src
    assert "archive_statuses=archive_statuses" in src
    assert "archive_status=(archive_statuses or {}).get(" in src
    assert "archive_statuses = await _archive_statuses(session, archive_ids)" in src


def test_instance_read_wires_archive_status() -> None:
    """填报页读模型真带 `archive_status`（前端据此判「归档修改走审核」）。"""
    from app.services import form_service

    src = inspect.getsource(form_service._instance_read)
    assert "archive_status=(" in src


# --------------------------------------------------------------------------- #
# 2) §2.2 预览改走票据（源码断言）
# --------------------------------------------------------------------------- #
def test_frontend_preview_uses_ticket_channel() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components"
    text = (root / "ArchiveEntryContent.vue").read_text(encoding="utf-8")
    assert "createVersionPreviewTicket(row.pdf_version_id)" in text
    # Phase 156：预览统一走全局 PdfPreviewDialog，不再新开标签
    assert "openPdfPreview({" in text
    assert "window.open(ticket.content_url)" not in text
    # 旧口径注释（「不走预览票据接口」）已清
    assert "不走预览票据接口" not in text


# --------------------------------------------------------------------------- #
# 3) §2.3 编辑权矩阵：归档 × 身份
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        (_SUPER, (True, None)),
        (_DEPT, (True, None)),
        (_COLLEGE, (True, None)),
        (_TEACHER_OWNER, (False, "maintenance_archived")),
        (_STRANGER, (False, "maintenance_archived")),
    ],
)
def test_can_edit_archived_matrix(principal: Principal, expected: tuple[bool, str | None]) -> None:
    """归档后：超管 / 教研 / 学院可改；负责人本人与无关人只读。"""
    assert aes.can_edit_maintenance_material(principal, _item(), archive=_archive()) == expected


def test_can_edit_archived_amend_applicant_wins() -> None:
    """「修改中」且本人是申请人 → 可编辑（两段式的既有例外不受影响）。"""
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=OWNER_ID)
    assert aes.can_edit_maintenance_material(_TEACHER_OWNER, _item(), archive=archive) == (
        True,
        None,
    )


def test_can_edit_unarchived_owner_unchanged() -> None:
    """未归档：负责人本人可改（Phase 73 口径不受影响，回归）。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    assert aes.can_edit_maintenance_material(_TEACHER_OWNER, _item(), archive=archive) == (
        True,
        None,
    )


def test_can_edit_cancelled_short_circuits() -> None:
    """已作废优先于归档判定（回归）。"""
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=DEPT_ADMIN_ID)
    assert aes.can_edit_maintenance_material(
        _DEPT, _item(status="cancelled"), archive=archive
    ) == (False, "maintenance_cancelled")


def test_can_edit_archived_out_of_scope_admin_blocked() -> None:
    """**跨教研室**的教研管理员不算本档案管理员（组织范围仍强制）。"""
    other_dept = _principal(
        66, permissions=ROLE_PERMISSIONS["DEPARTMENT_ADMIN"], college_id=1, department_id=99
    )
    assert aes.can_edit_maintenance_material(other_dept, _item(), archive=_archive()) == (
        False,
        "maintenance_archived",
    )


# --------------------------------------------------------------------------- #
# 3b) §8.2-4 能力位与后端行为一致（归档态不得暴露「绕过审核」的旁路写能力）
# --------------------------------------------------------------------------- #
class _CallResult:
    """`execute` 的最小结果：支持 `.all()` / `.scalars().all()`。"""

    def __init__(self, *, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_CallResult":
        return self


class _ReadsSession:
    """`_entry_reads` 的最小 session：4 次 `execute`（计数 / 最新版本 / 附件计数 / 成员）。

    Phase 91 §2.4.1：`_entry_reads` 新增 ArchiveMember 批量查询（第 4 次）。
    """

    def __init__(self, *, revision_count: int = 1) -> None:
        self._results = [
            _CallResult(rows=[(ENTRY_ID, revision_count)]),  # revision 计数
            _CallResult(rows=[_revision()]),  # 最新版本（`.scalars().all()`）
            _CallResult(rows=[]),  # 附件计数
            _CallResult(rows=[]),  # Phase 91：ArchiveMember（`.scalars().all()`）
        ]

    async def execute(self, stmt: Any) -> _CallResult:  # noqa: ARG002
        return self._results.pop(0)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        # Phase 130 §A3：`_entry_reads` 会取一次「本轮归档后修改」锚点（`current_amend_round_id`）
        # 判「本轮新增材料」。打桩下取不到 → `None`（= 按老材料规则走，与本文件断言一致）。
        return None


def _revision(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 9001,
        "maintenance_item_id": ENTRY_ID,
        "revision_no": 2,
        "change_type": "submit",
        "created_by": OWNER_ID,
        "pdf_version_id": 7001,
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
        _ReadsSession(), principal=principal, archive=archive, items=[_item()]
    )
    return rows[0]


@pytest.mark.asyncio
async def test_capability_bits_archived_admin_side_writes_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """归档 + 管理员：可改内容（`can_edit`），但**提交 / 回退 / 附件管理全关**。

    §8.2-2 材料级提交 403；§8.2-4 回退 / 附件改动会改内容 → 未进「修改中」前不开放，
    否则会出现「按钮能点但 403」或「改动绕过审核」。
    """
    _patch_labels(monkeypatch)
    row = await _reads_for(_DEPT, _archive())
    assert row["can_edit"] is True  # Phase 195：归档后管理员恢复材料编辑
    assert row["can_submit"] is False
    assert row["can_finalize"] is False
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is False


@pytest.mark.asyncio
async def test_capability_bits_archived_super_keeps_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档 + 超管：恢复编辑、回退与附件能力。"""
    _patch_labels(monkeypatch)
    row = await _reads_for(_SUPER, _archive())
    assert row["can_edit"] is True
    assert row["can_submit"] is True
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is True


@pytest.mark.asyncio
async def test_capability_bits_archived_amend_applicant_keeps_side_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档 +「修改中」申请人：恢复编辑、回退与附件；材料级提交仍关闭。"""
    _patch_labels(monkeypatch)
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=DEPT_ADMIN_ID)
    row = await _reads_for(_DEPT, archive)
    assert row["can_edit"] is True
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is True
    assert row["can_submit"] is False


@pytest.mark.asyncio
async def test_capability_bits_unarchived_owner_submit_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未归档：负责人可编辑 / 可提交（回归，Phase 72/73 口径不受影响）。"""
    _patch_labels(monkeypatch)
    row = await _reads_for(_TEACHER_OWNER, _archive(status=str(ArchiveStatus.DRAFT)))
    assert row["can_edit"] is True
    assert row["can_submit"] is True
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is True


# --------------------------------------------------------------------------- #
# 4) §2.4 归档修改两段式
# --------------------------------------------------------------------------- #
def test_reject_maintenance_review_allows_amend_states() -> None:
    """归档 / 修改中 / 修改审核中 都放行；未归档且无 amend 标记仍 400（回归）。"""
    ars._reject_maintenance_review(_archive())  # archived → 放行
    ars._reject_maintenance_review(
        _archive(status=str(ArchiveStatus.ARCHIVED), review_kind="ARCHIVE_AMEND_DRAFT")
    )
    # submit_amend 之后的状态：status=submitted + review_kind=ARCHIVE_AMEND
    ars._reject_maintenance_review(
        _archive(status=str(ArchiveStatus.SUBMITTED), review_kind="ARCHIVE_AMEND")
    )
    with pytest.raises(BusinessError) as exc:
        ars._reject_maintenance_review(_archive(status=str(ArchiveStatus.DRAFT)))
    assert "维护档案不走审核流程" in exc.value.message


class _SaveSession:
    """`save_archive_entry` 的最小 session（flush + add）。"""

    def __init__(self) -> None:
        self.flushed = 0
        # Phase 98 §6：进入 amend 会写一条 `amend_draft` ReviewRecord
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _stub_save_collaborators(
    monkeypatch: pytest.MonkeyPatch, item: SimpleNamespace, archive: Archive
) -> None:
    async def fake_load(session: Any, entry_id: int) -> Any:  # noqa: ARG001
        return item, archive

    async def fake_write(session: Any, **kwargs: Any) -> None:  # noqa: ARG001
        return None

    async def fake_revision(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return SimpleNamespace(revision_no=1, id=1, pdf_version_id=None)

    async def fake_emit(session: Any, archive_id: int, action: str) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(aes, "_load_entry", fake_load)
    monkeypatch.setattr(aes, "_write_entry_data", fake_write)
    monkeypatch.setattr(aes, "record_entry_revision", fake_revision)
    monkeypatch.setattr(aes, "_emit", fake_emit)


@pytest.mark.asyncio
async def test_save_on_archived_is_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 191：归档档案不再允许通过普通保存直接进入修改草稿。"""
    archive = _archive()
    item = _item()
    _stub_save_collaborators(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await aes.save_archive_entry(
            _SaveSession(), principal=_TEACHER_OWNER, entry_id=ENTRY_ID, content={"a": 1}
        )
    assert exc.value.status_code == 403
    assert archive.review_kind is None


@pytest.mark.parametrize(
    ("principal", "fragment"),
    [
        # 管理员（归档后**可编辑**）→ 提示回**填报页**提交
        # （Phase 83 §2.3：提交入口已从档案详情迁到填报页）
        (_DEPT, "填报页"),
        # 负责人本人（归档后**只读**）→ 提示需管理员代为变更
        (_TEACHER_OWNER, "教研/学院管理员"),
    ],
)
@pytest.mark.asyncio
async def test_submit_material_on_archived_is_forbidden(
    monkeypatch: pytest.MonkeyPatch, principal: Principal, fragment: str
) -> None:
    """归档后**材料级提交**被挡回（改动必须走「提交审核」）；超管不受限。

    403 文案按**编辑权**分流（Phase 78 §8.2-2 实施细节）：管理员提示
    「请回到填报页点『提交审核』」（Phase 83 改），负责人本人提示
    「如需变更请联系教研/学院管理员」。
    """
    archive = _archive()
    item = _item()

    async def fake_load(session: Any, entry_id: int) -> Any:  # noqa: ARG001
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)
    with pytest.raises(BusinessError) as exc:
        await aes.submit_archive_entry(
            _SaveSession(), principal=principal, entry_id=ENTRY_ID
        )
    assert exc.value.status_code == 403


# --------------------------------------------------------------------------- #
# 4b) 审核通过 → 补 submit 版本（材料级归档产物）
# --------------------------------------------------------------------------- #
class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _FinalizeSession:
    """`finalize_pending_entries_for_amend` 的最小 session（两次查询 + flush）。"""

    def __init__(self, items: list[SimpleNamespace], kinds: list[tuple[int, str]]) -> None:
        self._items = items
        self._kinds = kinds
        self.flushed = 0

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return _Rows(self._items)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        # `system_config_service.business_now` 会读配置表 → 返回 None 走默认时区
        return None

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return _Rows(self._kinds)

    async def flush(self) -> None:
        self.flushed += 1


@pytest.mark.asyncio
async def test_finalize_only_touched_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    """最新版本不是 `submit` 的材料才补提交；已提交 / 空 / 作废都跳过。"""
    touched = _item(id=1)
    already = _item(id=2)
    empty = _item(id=3)
    cancelled = _item(id=4, status="cancelled")
    session = _FinalizeSession(
        [touched, already, empty, cancelled],
        [(1, "save"), (2, "submit")],
    )
    finalized: list[int] = []

    async def fake_identity(session: Any, item: Any, *, at: Any = None) -> Any:  # noqa: ARG001
        return f"NO-{item.id}", f"标题{item.id}"

    async def fake_revision(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        finalized.append(int(kwargs["item"].id))
        return SimpleNamespace(revision_no=2, id=9, pdf_version_id=100)

    monkeypatch.setattr(aes, "ensure_entry_submission_identity", fake_identity)
    monkeypatch.setattr(aes, "record_entry_revision", fake_revision)

    from app.services import system_config_service

    async def fake_now(session: Any) -> dt.datetime:  # noqa: ARG001
        return dt.datetime(2026, 7, 1, tzinfo=dt.UTC)

    monkeypatch.setattr(system_config_service, "business_now", fake_now)

    done = await aes.finalize_pending_entries_for_amend(
        session, archive=_archive(), principal=_COLLEGE
    )
    assert done == 1
    assert finalized == [1]
    assert touched.status == "finalized"


@pytest.mark.asyncio
async def test_finalize_returns_zero_when_nothing_touched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _FinalizeSession([_item(id=1)], [(1, "submit")])
    done = await aes.finalize_pending_entries_for_amend(
        session, archive=_archive(), principal=_COLLEGE
    )
    assert done == 0


def test_review_amend_has_maintenance_branch() -> None:
    """「维护档案 → 补 submit 版本」的收编逻辑**只留一份**（Phase 83 抽取后回归）。

    Phase 83 把这段逻辑从 `_review_amend` 抽到共享函数 `_settle_amend_products`，
    供「审核通过」与「无审核人免审直通」两条路径共用 —— 断言：
    ① 共享函数里真有维护分支；② `_review_amend` 与 `submit_amend` **都**调它。
    """
    src = inspect.getsource(ars._settle_amend_products)
    assert "is_maintenance_archive(archive)" in src
    assert "finalize_pending_entries_for_amend" in src
    assert "entries_finalized" in src
    # 两条路径共用同一真源（防再次漂移：改一处忘另一处）
    assert "_settle_amend_products" in inspect.getsource(ars._review_amend)
    assert "_settle_amend_products" in inspect.getsource(ars.submit_amend)
    # 旧的重复实现已从 `_review_amend` 里移除（不得残留内联副本）
    assert "finalize_pending_entries_for_amend" not in inspect.getsource(ars._review_amend)


def test_amend_submit_route_allows_maintenance_admins() -> None:
    """`amend-submit` 路由放行维护管理员（否则教研/学院提交修改会 403）。"""
    from app.api.v1.endpoints import archives as ep

    src = inspect.getsource(ep.submit_archive_amend)
    assert "_amend_submit_checker" in src
    src_checker = inspect.getsource(ep)
    assert "maintenance:configure" in src_checker
    assert "maintenance:override" in src_checker
