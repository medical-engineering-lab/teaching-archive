"""Phase 100（`docs/phase100-collaborator-scope-and-bundle-download.md`）后端契约。

六块：

1. **协作人身份单一真源** `archive_entry_service.project_member_read_scope()`
   —— 返回 `(member_role, member_confirmed)`；`member_confirmed` 只在
   `CONTRIBUTOR + status == ready` 时为真；**非项目档案零查询早退**；
2. **确认后锁自己**（§2）：`can_edit_maintenance_material` → `(False, member_confirmed)`；
   `material_delete_mode` → `deny`（超管不受限）；
3. **协作人不得看别人的材料**（§3）：`_entry_reads` 对「协作人 × 别人材料」
   关掉 `can_preview` / `can_download` / `can_edit` / `can_delete`，
   `readonly_reason = member_scope`；`form_service._assert_instance_visible` 读路径 403；
4. **取消确认**（§1）：`unconfirm_project_member()` 与能力位
   `can_unconfirm_member` / `unconfirm_blocked_reason` **同源**；
5. **整档下载闸**（§4）：`download_blocked_reason` / `can_download_archive`
   —— `draft` / `rejected` 拒绝，`submitted` / `archived` 放行；
6. **整档 ZIP**（§5）：目录结构、负责人第一组 + 协作人按姓名、只含当前版本 /
   当前附件、缺失文件进 `manifest.missing` 且**不阻断**。
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_entry_service as aes
from app.services import archive_service, maintenance_chain_service as mcs, preview_service

ARCHIVE_ID = 261
OWNER_ID = 9
CONTRIBUTOR_ID = 21
MEMBER_ID = 157
FORM_ID = 88


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = CONTRIBUTOR_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    scope: DataScope = DataScope.SELF,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(permissions),
        data_scope=scope,
        is_super=is_super,
    )


def _archive(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "archive_no": "P-261",
        "name": "教学活动",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.DRAFT),
        "series_key": None,
        "maintenance_item_id": None,
        "lifecycle_status": "active",
        "project_id": 55,
        "task_item_id": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _maint_archive(**over: Any) -> SimpleNamespace:
    return _archive(
        archive_type=str(ArchiveType.MAINTENANCE),
        series_key="MAINT:12:form=88",
        **over,
    )


def _item(*, item_id: int = 11, user_id: int = CONTRIBUTOR_ID, **over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": item_id,
        "archive_id": ARCHIVE_ID,
        "user_id": user_id,
        "form_id": FORM_ID,
        "form_instance_id": 195,
        "year": 2026,
        "term": 1,
        "status": "draft",
        "deadline": None,
        "remark": None,
        "title": f"材料{item_id}",
        "entry_no": None,
        "submitted_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _member(*, user_id: int = CONTRIBUTOR_ID, role: str = "CONTRIBUTOR", status: str = "ready"):
    return SimpleNamespace(
        id=MEMBER_ID,
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        role=role,
        status=status,
        assigned_scope=[{"form_id": FORM_ID}],
    )


class _Res:
    """最小结果桩：`.all()` / `.first()`。"""

    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_Res":
        return self

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _RaisingSession:
    """任何查询都炸 —— 用来钉「本路径不该查库」。"""

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本路径不应查库")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本路径不应查库")

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本路径不应查库")


class _QueueSession:
    """按调用顺序弹 `execute` 结果的极简 session。"""

    def __init__(self, results: list[Any]) -> None:
        self._queue = list(results)

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._queue:
            return _Res([])
        return self._queue.pop(0)


class _ScalarSession:
    """按调用顺序弹 `scalar` / `scalars` 结果（`_archive_capabilities` / ZIP 要用）。"""

    def __init__(self, scalars: list[Any], bulk: list[Any] | None = None) -> None:
        self._scalars = list(scalars)
        self._bulk = list(bulk or [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._scalars:
            raise AssertionError("scalar 队列已空：查询次数与预期不符")
        return self._scalars.pop(0)

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._bulk:
            raise AssertionError("scalars 队列已空：查询次数与预期不符")
        return _Res(self._bulk.pop(0))


# --------------------------------------------------------------------------- #
# 1) 协作人身份单一真源
# --------------------------------------------------------------------------- #
def test_member_scope_returns_none_for_non_project_archive_without_query() -> None:
    """维护档案没有 `archive_member` → 恒 `(None, False)`，且**一次库都不查**。"""
    role, confirmed = asyncio.run(
        aes.project_member_read_scope(_RaisingSession(), _principal(), _maint_archive())  # type: ignore[arg-type]
    )
    assert (role, confirmed) == (None, False)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (("CONTRIBUTOR", "ready"), ("CONTRIBUTOR", True)),
        (("CONTRIBUTOR", "draft"), ("CONTRIBUTOR", False)),
        (("CONTRIBUTOR", "pending"), ("CONTRIBUTOR", False)),
        (("OWNER", "ready"), ("OWNER", False)),
        (("OWNER", "pending"), ("OWNER", False)),
        (None, (None, False)),
    ],
)
def test_member_scope_matrix(row: Any, expected: tuple[Any, bool]) -> None:
    """`member_confirmed` **只**在 CONTRIBUTOR + ready 时为真（负责人 + 未确认恒假）。"""
    session = _QueueSession([_Res([row] if row is not None else [])])
    assert (
        asyncio.run(
            aes.project_member_read_scope(session, _principal(), _archive())  # type: ignore[arg-type]
        )
        == expected
    )


# --------------------------------------------------------------------------- #
# 2) 已确认 → 锁自己（编辑 / 删除）
# --------------------------------------------------------------------------- #
def test_confirmed_contributor_cannot_edit_own_material() -> None:
    """§2：协作人已确认 → 自己那部分材料不可编辑，原因码 `member_confirmed`。"""
    editable, reason = aes.can_edit_maintenance_material(
        _principal(),
        _item(),
        archive=_archive(),
        member_confirmed=True,
    )
    assert editable is False
    assert reason == aes.READONLY_MEMBER_CONFIRMED


def test_confirmed_contributor_edits_other_material_unchanged() -> None:
    """确认只锁**自己**的材料：别人的材料走原口径（这里档案未归档 + 非本人 → (False, None)）。"""
    editable, reason = aes.can_edit_maintenance_material(
        _principal(),
        _item(user_id=OWNER_ID),
        archive=_archive(),
        member_confirmed=True,
    )
    assert (editable, reason) == (False, None)


def test_confirmed_flag_ignored_on_maintenance_archive() -> None:
    """维护档案没有协作人概念 → `member_confirmed` 不生效（本人可改）。"""
    editable, reason = aes.can_edit_maintenance_material(
        _principal(),
        _item(),
        archive=_maint_archive(),
        member_confirmed=True,
    )
    assert (editable, reason) == (True, None)


def test_confirmed_contributor_delete_mode_deny() -> None:
    """§2：已确认 → 自己材料 `deny`（须先「取消确认」回收删除权）。"""
    assert (
        aes.material_delete_mode(
            _principal(), _archive(), _item(), member_confirmed=True
        )
        == aes.MATERIAL_DELETE_DENY
    )
    assert (
        aes.delete_mode_for_entry(_principal(), _item(), _archive(), member_confirmed=True)
        == aes.MATERIAL_DELETE_DENY
    )
    assert not aes.can_delete_maintenance_material(
        _principal(), _item(), archive=_archive(), member_confirmed=True
    )


def test_confirmed_flag_does_not_limit_super_admin() -> None:
    """超管不受「已确认」限制（`is_super` 判在确认闸之前）。"""
    assert (
        aes.material_delete_mode(
            _principal(1, is_super=True, scope=DataScope.ALL),
            _archive(),
            _item(),
            member_confirmed=True,
        )
        != aes.MATERIAL_DELETE_DIRECT
    )


def test_confirmed_flag_ignored_for_delete_on_non_project_archive() -> None:
    """维护档案 + `member_confirmed` → 仍走原档（本人草稿 `draft_direct`）。"""
    assert (
        aes.material_delete_mode(
            _principal(), _maint_archive(), _item(), member_confirmed=True
        )
        == aes.MATERIAL_DELETE_DRAFT_DIRECT
    )


# --------------------------------------------------------------------------- #
# 3) `_entry_reads` 逐行能力位（协作人 × 别人材料）
# --------------------------------------------------------------------------- #
def _wire_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_labels(session: Any, ids: Any) -> dict[int, tuple[str, str]]:
        return {OWNER_ID: ("owner", "王老师"), CONTRIBUTOR_ID: ("li", "李老师")}

    monkeypatch.setattr(aes.user_repository, "user_labels", fake_labels)


def _entry_reads_rows(monkeypatch: pytest.MonkeyPatch, *, arch: Any) -> list[dict[str, Any]]:
    """队列顺序：0) 成员身份 1) 版本计数 2) 最新版本 3) 附件计数 4) ArchiveMember 行。"""
    _wire_labels(monkeypatch)
    session = _QueueSession(
        [
            _Res([("CONTRIBUTOR", "ready")]),
            _Res([(11, 1), (12, 1)]),
            _Res([]),
            _Res([]),
            _Res([_member(), _member(user_id=OWNER_ID, role="OWNER", status="pending")]),
        ]
    )
    return asyncio.run(
        aes._entry_reads(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive=arch,
            items=[_item(item_id=11), _item(item_id=12, user_id=OWNER_ID)],
        )
    )


def test_entry_reads_confirmed_own_row_locked_but_previewable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自己那行：编辑 / 删除关掉（`member_confirmed`），但**预览 / 下载仍开**。"""
    own, _other = _entry_reads_rows(monkeypatch, arch=_archive())
    assert own["can_edit"] is False
    assert own["readonly_reason"] == aes.READONLY_MEMBER_CONFIRMED
    assert own["can_delete"] is False
    assert own["delete_mode"] == aes.MATERIAL_DELETE_DENY
    assert own["can_preview"] is True
    assert own["can_download"] is True


def test_entry_reads_other_member_row_is_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """别人那行：只剩元数据（名字 / 编号 / 状态），四个内容能力位全关。"""
    _own, other = _entry_reads_rows(monkeypatch, arch=_archive())
    assert other["readonly_reason"] == "member_scope"
    assert other["can_edit"] is False
    assert other["can_delete"] is False
    assert other["delete_mode"] == aes.MATERIAL_DELETE_DENY
    assert other["can_preview"] is False
    assert other["can_download"] is False
    # 元数据仍在（列表行照常返回）
    assert other["title"] == "材料12"
    assert other["user_id"] == OWNER_ID
    assert other["member_id"] == MEMBER_ID


def test_contributor_cannot_open_other_members_instance() -> None:
    """§3：表单实例读路径对协作人 403（`form_service._assert_instance_visible`）。"""
    from app.services import form_service

    class _OneSession:
        async def get(self, entity: Any, pk: Any) -> Any:  # noqa: ARG002
            return _archive()

        async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
            return _member()

    instance = SimpleNamespace(
        id=187, archive_id=ARCHIVE_ID, task_item_id=None, form_id=FORM_ID, member_user_id=OWNER_ID
    )
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            form_service._assert_instance_visible(
                _OneSession(), principal=_principal(), instance=instance  # type: ignore[arg-type]
            )
        )
    assert "协作人" in exc.value.message
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 4) 取消确认（服务层 + 能力位）
# --------------------------------------------------------------------------- #
class _UnconfirmSession:
    def __init__(self, member: Any, items: list[Any]) -> None:
        self._member = member
        self._items = items
        self.flushed = 0

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._member

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return _Res(list(self._items))

    async def flush(self) -> None:
        self.flushed += 1


def _wire_unconfirm(monkeypatch: pytest.MonkeyPatch, archive: Any) -> dict[str, list[Any]]:
    captured: dict[str, list[Any]] = {"audit": [], "emitted": []}

    async def fake_for_member(session: Any, *, principal: Any, archive_id: int) -> Any:
        return archive

    def fake_emit(session: Any, item: Any, *, action: str) -> None:
        captured["emitted"].append(action)

    async def fake_audit(session: Any, principal: Any, **kwargs: Any) -> None:
        captured["audit"].append(kwargs)

    monkeypatch.setattr(mcs, "_project_archive_for_member", fake_for_member)
    monkeypatch.setattr(mcs, "_emit_task_center", fake_emit)
    monkeypatch.setattr(mcs, "_project_audit", fake_audit)
    return captured


def test_unconfirm_reverts_own_ready_items(monkeypatch: pytest.MonkeyPatch) -> None:
    """正例：本人已确认 → 自己 `ready` 的材料退回 `draft`（清 `submitted_at`）+ 审计 + 事件。"""
    archive = _archive()
    captured = _wire_unconfirm(monkeypatch, archive)
    member = _member(status="ready")
    ready_item = _item(item_id=11, status="ready", submitted_at="2026-10-01T00:00:00")
    other_item = _item(item_id=12, status="finalized")
    session = _UnconfirmSession(member, [ready_item, other_item])

    result = asyncio.run(
        mcs.unconfirm_project_member(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            member_id=MEMBER_ID,
            meta={},
        )
    )
    assert result == {
        "archive_id": ARCHIVE_ID,
        "member_id": MEMBER_ID,
        "status": "draft",
        "item_count": 1,
    }
    assert member.status == "draft"
    assert ready_item.status == "draft"
    assert ready_item.submitted_at is None
    assert other_item.status == "finalized"  # 非 ready 不动
    assert session.flushed == 1
    assert [a["action"] for a in captured["audit"]] == ["member_unconfirm"]
    assert captured["audit"][0]["detail"]["item_count"] == 1
    assert captured["emitted"] == ["draft"]


def test_unconfirm_rejects_other_peoples_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """只能取消**自己**的确认 → 别人 403。"""
    _wire_unconfirm(monkeypatch, _archive())
    session = _UnconfirmSession(_member(user_id=OWNER_ID), [])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            mcs.unconfirm_project_member(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                archive_id=ARCHIVE_ID,
                member_id=MEMBER_ID,
                meta={},
            )
        )
    assert "只能取消自己的确认" in exc.value.message
    assert exc.value.code == int(ErrorCode.FORBIDDEN)


def test_unconfirm_rejects_owner_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """负责人不参与确认 → 400。"""
    _wire_unconfirm(monkeypatch, _archive())
    session = _UnconfirmSession(_member(role="OWNER"), [])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            mcs.unconfirm_project_member(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                archive_id=ARCHIVE_ID,
                member_id=MEMBER_ID,
                meta={},
            )
        )
    assert "负责人不参与确认" in exc.value.message


@pytest.mark.parametrize("status", ["submitted", "archived"])
def test_unconfirm_rejects_after_submit(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    """已提交 / 已归档 → 不能自己取消确认（400）。"""
    _wire_unconfirm(monkeypatch, _archive(status=status))
    session = _UnconfirmSession(_member(status="ready"), [])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            mcs.unconfirm_project_member(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                archive_id=ARCHIVE_ID,
                member_id=MEMBER_ID,
                meta={},
            )
        )
    assert "不允许取消确认" in exc.value.message


def test_unconfirm_rejects_member_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """没确认过就没有可取消的东西（400）。"""
    _wire_unconfirm(monkeypatch, _archive())
    session = _UnconfirmSession(_member(status="draft"), [])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            mcs.unconfirm_project_member(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                archive_id=ARCHIVE_ID,
                member_id=MEMBER_ID,
                meta={},
            )
        )
    assert "只有已确认的成员" in exc.value.message


def test_unconfirm_rejects_unknown_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """成员不存在 → 404。"""
    _wire_unconfirm(monkeypatch, _archive())
    session = _UnconfirmSession(None, [])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            mcs.unconfirm_project_member(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                archive_id=ARCHIVE_ID,
                member_id=MEMBER_ID,
                meta={},
            )
        )
    assert exc.value.status_code == 404


def _caps(
    monkeypatch: pytest.MonkeyPatch,
    archive: Any,
    *,
    scalars: list[Any],
    principal: Principal | None = None,
) -> dict[str, Any]:
    async def fake_add_entry(session: Any, principal_: Any, archive_: Any) -> bool:
        return False

    async def fake_discard(session: Any, principal_: Any, archive_: Any) -> bool:
        return False

    monkeypatch.setattr(aes, "can_add_entry", fake_add_entry)
    monkeypatch.setattr(archive_service, "_can_discard_draft", fake_discard)
    principal = principal or _principal()
    ctx = archive_service.ArchiveAccessContext(
        college_id=1,
        department_id=3,
        # 让「当前人」就是上传人 —— 整档下载能力位要看数据范围，这对齐生产装配
        # （`_contexts_for` 用档案真实的 uploader / responsible）。
        uploader_id=int(principal.user_id),
        responsible_user_id=int(archive.responsible_user_id),
        status=str(getattr(archive.status, "value", archive.status)),
    )
    return asyncio.run(
        archive_service._archive_capabilities(
            _ScalarSession(scalars),  # type: ignore[arg-type]
            principal=principal,
            ctx=ctx,
            archive=archive,
        )
    )


def test_capability_offers_unconfirm_when_ready_and_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已确认 + 档案 `draft` → 给「取消确认」入口 + 下发 member_id。"""
    caps = _caps(monkeypatch, _archive(), scalars=[OWNER_ID, None, MEMBER_ID])
    assert caps["can_unconfirm_member"] is True
    assert caps["unconfirm_member_id"] == MEMBER_ID
    assert caps["unconfirm_blocked_reason"] is None


def test_capability_blocks_unconfirm_when_archive_submitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已确认但档案已提交 → 入口置灰 + 原因下发（不再「点了才 400」）。"""
    caps = _caps(
        monkeypatch,
        _archive(status=str(ArchiveStatus.SUBMITTED)),
        scalars=[OWNER_ID, None, MEMBER_ID],
    )
    assert caps["can_unconfirm_member"] is False
    assert caps["unconfirm_member_id"] is None
    assert caps["unconfirm_blocked_reason"] == "当前档案状态不允许取消确认"


def test_capability_no_unconfirm_for_unconfirmed_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没确认过 → 一个字段都不下发。"""
    caps = _caps(monkeypatch, _archive(), scalars=[OWNER_ID, None, None])
    assert caps["can_unconfirm_member"] is False
    assert caps["unconfirm_member_id"] is None
    assert caps["unconfirm_blocked_reason"] is None


# --------------------------------------------------------------------------- #
# 5) 整档下载闸
# --------------------------------------------------------------------------- #
# Phase 200：`rejected` 不再是业务状态（首次提交退回 → `draft`），挡板只剩「填报中」。
@pytest.mark.parametrize("status", ["draft"])
def test_download_blocked_while_filling(status: str) -> None:
    assert archive_service.download_blocked_reason(_archive(status=status)) == "download_while_filling"


@pytest.mark.parametrize("status", ["submitted", "archived", "void"])
def test_download_allowed_after_submit(status: str) -> None:
    assert archive_service.download_blocked_reason(_archive(status=status)) is None


def test_download_blocked_reason_for_missing_archive() -> None:
    assert archive_service.download_blocked_reason(None) == "archive_not_found"


def test_can_download_archive_rejects_filling_status_without_query() -> None:
    """状态闸在最前 —— 填报中直接拒，**不查库**。"""
    allowed, reason = asyncio.run(
        archive_service.can_download_archive(
            _RaisingSession(),  # type: ignore[arg-type]
            principal=_principal(is_super=True, scope=DataScope.ALL),
            archive=_archive(status=str(ArchiveStatus.DRAFT)),
        )
    )
    assert allowed is False
    assert reason is not None and "填报中" in reason


def test_can_download_archive_allows_uploader_after_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_ctx(session: Any, principal: Any, archive: Any) -> Any:
        return archive_service.ArchiveAccessContext(
            college_id=1,
            department_id=3,
            uploader_id=CONTRIBUTOR_ID,
            responsible_user_id=OWNER_ID,
            status=str(ArchiveStatus.SUBMITTED),
        )

    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    allowed, reason = asyncio.run(
        archive_service.can_download_archive(
            None,  # type: ignore[arg-type] - `_context_for` 已打桩
            principal=_principal(),
            archive=_archive(status=str(ArchiveStatus.SUBMITTED)),
        )
    )
    assert (allowed, reason) == (True, None)


def test_can_download_archive_denies_out_of_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_ctx(session: Any, principal: Any, archive: Any) -> Any:
        return archive_service.ArchiveAccessContext(
            college_id=99,  # 异院
            department_id=99,
            uploader_id=OWNER_ID,
            responsible_user_id=OWNER_ID,
            status=str(ArchiveStatus.SUBMITTED),
        )

    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    allowed, reason = asyncio.run(
        archive_service.can_download_archive(
            None,  # type: ignore[arg-type]
            principal=_principal(),
            archive=_archive(status=str(ArchiveStatus.SUBMITTED)),
        )
    )
    assert allowed is False
    assert reason == "无权下载该档案"


def test_capability_download_bit_follows_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """能力位同源：填报中 → False + 原因；已提交 + 本人上传 → True + 无原因。"""
    filling = _caps(monkeypatch, _archive(), scalars=[OWNER_ID, None, None])
    assert filling["can_download"] is False
    assert "填报中" in str(filling["download_blocked_reason"])

    ready = _caps(
        monkeypatch,
        _archive(status=str(ArchiveStatus.ARCHIVED)),
        scalars=[OWNER_ID, None, None],
    )
    assert ready["can_download"] is True
    assert ready["download_blocked_reason"] is None


# --------------------------------------------------------------------------- #
# 6) 整档 ZIP
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("archive_only", [False, True])
def test_build_archive_bundle_zip_structure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, archive_only: bool
) -> None:
    """目录结构 + 分组顺序 + 缺失进 manifest 不阻断。

    **Phase 167 起改为材料平铺**（`docs/phase167-bundle-download-layout.md`）：
    组目录 = `用户名_角色`，一份材料 = 组目录下一个文件；不再有 `材料名/` 与 `attachments/`。
    旧断言（`负责人_王老师/材料A/current.pdf`）已按新口径改向，不是删掉。
    """
    archive = _archive(current_version_id=55 if archive_only else None)
    root = preview_service.sanitize_zip_name(f"{archive.archive_no}_{archive.name}")
    owner_item = _item(item_id=11, user_id=OWNER_ID, title="材料A")
    collab_item = _item(item_id=12, user_id=CONTRIBUTOR_ID, title="材料B")

    pdf_file = tmp_path / "pdf55.bin"
    pdf_file.write_bytes(b"%PDF-fake")
    att_file = tmp_path / "att501.bin"
    att_file.write_bytes(b"attachment-body")

    async def fake_get_archive(session: Any, archive_id: int) -> Any:
        return archive

    async def fake_gate(session: Any, *, principal: Any, archive: Any) -> tuple[bool, None]:
        return True, None

    async def fake_labels(session: Any, ids: Any) -> dict[int, tuple[str, str]]:
        return {OWNER_ID: ("owner", "王老师"), CONTRIBUTOR_ID: ("li", "李老师")}

    async def fake_files(session: Any, file_ids: list[int]) -> dict[int, Any]:
        return {77: SimpleNamespace(storage_path="obj/pdf55", original_name="整档.pdf")}

    async def fake_audit(session: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
    monkeypatch.setattr(archive_service, "can_download_archive", fake_gate)
    monkeypatch.setattr(
        preview_service.archive_file_repository, "files_by_ids", fake_files
    )
    monkeypatch.setattr(preview_service.audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(preview_service.file_service, "object_exists", lambda key: True)
    monkeypatch.setattr(
        preview_service.file_service,
        "open_object_path",
        lambda key: {"obj/pdf55": pdf_file, "obj/att501": att_file}[key],
    )

    import app.repositories.user_repository as user_repo_module

    monkeypatch.setattr(user_repo_module, "user_labels", fake_labels)

    attachment = SimpleNamespace(
        id=501,
        maintenance_item_id=11,
        file_name="附件一.pdf",
        storage_path="obj/att501",
        deleted_at=None,
    )
    revision = SimpleNamespace(
        id=91,
        maintenance_item_id=11,
        revision_no=2,
        change_type="submit",
        pdf_version_id=55,
    )
    version = SimpleNamespace(id=55, file_id=77)

    async def fake_version(session: Any, version_id: int) -> Any:
        return version

    monkeypatch.setattr(preview_service.archive_file_repository, "get_version", fake_version)

    session = _ScalarSession(
        scalars=[OWNER_ID],
        bulk=(
            [[owner_item, collab_item], [], []]
            if archive_only
            else [[owner_item, collab_item], [attachment], [revision], [version]]
        ),
    )

    payload, filename = asyncio.run(
        preview_service.build_archive_bundle_zip(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True, scope=DataScope.ALL),
            archive_id=ARCHIVE_ID,
        )
    )
    assert filename == f"{root}.zip"

    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        names = bundle.namelist()
        manifest = json.loads(bundle.read(f"{root}/manifest.json").decode("utf-8"))

    if archive_only:
        # Phase 200 §2C：`档案文件/` 那一层取消；这是**有材料组**的档案级 PDF
        # ⇒ 它是全档汇总件，落 `整档归档件/`
        aggregate = f"{root}/整档归档件/整档.pdf"
        assert aggregate in names
        assert manifest["current_archive_file"] == aggregate
        assert manifest["archive_file"] == aggregate
        assert manifest["archive_file_is_aggregate"] is True
        assert manifest["layout"]["aggregate_dir"] == "整档归档件"
        assert manifest["layout"]["people_dirs"] == "root_level"
        assert manifest["layout"]["removed_dirs"] == ["档案文件"]
        assert not any("档案文件/" in n for n in names)
        assert len(names) == 2
        return
    assert manifest["schema_version"] == 4
    owner_pdf = f"{root}/王老师_负责人/材料A.pdf"
    # 历史数据里表格材料的附件**平铺**在组目录下，不进 `attachments/`
    owner_att = f"{root}/王老师_负责人/材料A_附件_附件一.pdf"
    assert owner_pdf in names
    assert owner_att in names
    assert f"{root}/manifest.json" in names
    assert not any("attachments/" in n for n in names)
    assert not any(n.startswith(f"{root}/材料A/") for n in names)
    assert names.index(owner_pdf) < names.index(owner_att)

    groups = manifest["groups"]
    assert [g["user_id"] for g in groups] == [OWNER_ID, CONTRIBUTOR_ID]
    assert [g["folder"] for g in groups] == ["王老师_负责人", "李老师_协作人"]
    assert [g["role"] for g in groups] == ["OWNER", "COLLABORATOR"]
    assert groups[0]["materials"][0]["file"] == "王老师_负责人/材料A.pdf"
    assert groups[0]["materials"][0]["source"] == "LEGACY_PDF"
    # 协作人材料没有当前版本 → 只进 manifest，不阻断别人的文件
    assert groups[1]["materials"] == []
    assert manifest["missing"] == [
        {"material_id": 12, "kind": "FORM", "reason": "无 submit/save revision，无法渲染 PDF"}
    ]


def test_build_archive_bundle_zip_rejects_filling_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 1 关 = 整档下载闸：填报中 → 403（与 download / batch-download 同源）。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))

    async def fake_get_archive(session: Any, archive_id: int) -> Any:
        return archive

    monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            preview_service.build_archive_bundle_zip(
                _RaisingSession(),  # type: ignore[arg-type]
                principal=_principal(is_super=True, scope=DataScope.ALL),
                archive_id=ARCHIVE_ID,
            )
        )
    assert "填报中" in exc.value.message
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 7) 端点装配（源码级，堵「文档写了、路由没挂」）
# --------------------------------------------------------------------------- #
def test_unconfirm_endpoint_is_registered() -> None:
    from app.api.v1.endpoints import maintenance as maintenance_ep

    src = inspect.getsource(maintenance_ep)
    assert '"/projects/{archive_id}/members/{member_id}/unconfirm"' in src
    assert "service.unconfirm_project_member" in src


def test_bundle_download_endpoint_is_registered() -> None:
    from app.api.v1.endpoints import archives as archives_ep

    src = inspect.getsource(archives_ep)
    assert '"/archives/{archive_id}/bundle-download"' in src
    assert "preview_service.build_archive_bundle_zip" in src
    assert "application/zip" in src


def test_unconfirm_route_and_service_signatures_agree() -> None:
    """服务层签名与端点调用一致（`archive_id` / `member_id` / `meta`）。"""
    params = inspect.signature(mcs.unconfirm_project_member).parameters
    assert list(params) == ["session", "principal", "archive_id", "member_id", "meta"]
    assert params["principal"].kind is inspect.Parameter.KEYWORD_ONLY
