"""Phase 101 测试：Spec A（「作废整个档案」）+ Spec B（amend 绕过闸门 / M- 编号 / 277 修复）。

覆盖：

**Spec A**
  - live=1 撤销 → 明确提示改用「作废整个档案」（文案唯一真源在配置链路）；
  - `void_maintenance_archive`：archive→void / lifecycle→closed / assignment→cancelled /
    未作废 item→cancelled；**不物理删除**；写审计；通知教师；
  - submitted / archived → 拒绝；void → 幂等；非本组织 → 403；
  - 列表能力位：live>1 → `can_cancel_assignment`；live==1 → `can_void_archive`；
    submitted/archived/void → `void_blocked_reason`。

**Spec B**
  - `can_submit_maintenance` 收紧矩阵（review_kind / submitted / archived / void / lifecycle）；
  - `submit_maintenance_archive` 前置 400 + 幂等只在 `archived 且 review_kind is None`；
  - `repair_amend_bypass_to_submitted.py`：dry-run 不写库 / apply 后状态正确 / 幂等 / 拒绝；
  - 新维护档案编号 `M-`、项目档案 `P-`、仅附件 `M-`、同 series_key 幂等、
    旧 `MAINT-` 不再由本链路产生。
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveType
from app.services import archive_code_service
from app.services import archive_entry_service as aes
from app.services import archive_service
from app.services import maintenance_chain_service as mcs

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "repair_amend_bypass_to_submitted.py"
)


@pytest.fixture(scope="module")
def repair_script() -> ModuleType:
    """按文件路径加载修复脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location("repair_amend_bypass", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- 工具


def _principal(
    *,
    user_id: int = 6,
    is_super: bool = False,
    permissions: tuple[str, ...] = ("maintenance:configure",),
    college_id: int | None = 1,
    department_id: int | None = 3,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(permissions),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": 277,
        "name": "维护档案（仅附件）",
        "archive_no": "M-1-3-S1-202500-6",
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": "draft",
        "lifecycle_status": "active",
        "college_id": 1,
        "department_id": 3,
        "responsible_user_id": 6,
        "uploader_id": 6,
        "review_kind": None,
        "review_submitter_id": None,
        "deleted_at": None,
        "project_id": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _item(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": 701,
        "archive_id": 277,
        "assignment_id": 55,
        "user_id": 6,
        "college_id": 1,
        "department_id": 3,
        "status": "draft",
        "submitted_at": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _assignment(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": 55,
        "user_id": 6,
        "status": "active",
        "year": 2025,
        "term": 0,
        "form_id": None,
        "deadline": None,
        "copies": 1,
        "required": True,
        "remark": None,
        "created_by": None,
        "source_type": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _async_ret(value: Any) -> Any:
    async def _f(*_args: Any, **_kwargs: Any) -> Any:
        return value

    return _f


def _record(sink: list[dict[str, Any]]) -> Any:
    async def _f(*args: Any, **kwargs: Any) -> int:
        sink.append({"args": args, "kwargs": kwargs})
        return 1

    return _f


class _AllRows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _VoidSession:
    """`void_maintenance_archive` 所需的最小会话：`get` / `scalars` / `scalar` / `flush`。"""

    def __init__(self, archive: Any, materials: list[Any], *, live_count: int = 1) -> None:
        self._archive = archive
        self._materials = materials
        self._live = live_count
        self.flushed = 0
        self.deleted: list[Any] = []

    async def get(self, model: Any, ident: Any) -> Any:
        return self._archive

    async def scalars(self, stmt: Any) -> _AllRows:  # noqa: ARG002
        return _AllRows(self._materials)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._live

    async def flush(self) -> None:
        self.flushed += 1

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


def _wire_void(
    monkeypatch: pytest.MonkeyPatch,
    *,
    assignment: Any,
    item: Any,
    audits: list[dict[str, Any]],
    notices: list[dict[str, Any]],
) -> None:
    monkeypatch.setattr(mcs.repo, "assignment_get", _async_ret(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", _async_ret(item))
    monkeypatch.setattr(mcs, "_config_audit", _record(audits))
    monkeypatch.setattr(mcs, "_notify_users", _record(notices))
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *_a, **_k: None)


# --------------------------------------------------------------------------- Spec A


@pytest.mark.asyncio
async def test_cancel_assignment_routes_to_unified_revoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 191：配置页撤销维护档案走统一 revoke，状态保留为 void。"""
    calls: list[dict[str, Any]] = []
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(),
        audits=[],
        notices=[],
    )

    async def fake_revoke(_s: Any, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {
            "archive_id": 277,
            "archive_no": "M-1-3-S1-202500-6",
            "status": "void",
            "revoked": True,
            "already_revoked": False,
            "assignments": 1,
            "materials": 1,
            "files_removed": 0,
        }

    monkeypatch.setattr(mcs, "revoke_archive", fake_revoke)
    archive = _archive(status="draft")
    session = _VoidSession(archive, [_item()], live_count=1)

    out = await mcs.cancel_assignment(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        assignment_id=55,
        reason="重复配置",
        meta={},
    )

    assert out["revoked"] is True
    assert len(calls) == 1
    assert calls[0]["archive_id"] == 277
    assert calls[0]["reason"] == "重复配置"


@pytest.mark.asyncio
async def test_cancel_self_routes_to_unified_revoke(monkeypatch: pytest.MonkeyPatch) -> None:
    """本人通道同样走统一 revoke。"""
    calls: list[dict[str, Any]] = []
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(),
        audits=[],
        notices=[],
    )

    async def fake_revoke(_s: Any, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"archive_id": 277, "status": "void", "revoked": True}

    monkeypatch.setattr(mcs, "revoke_archive", fake_revoke)
    session = _VoidSession(_archive(status="draft"), [_item()], live_count=0)

    out = await mcs.cancel_self_assignment(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        assignment_id=55,
        reason="不再维护",
        meta={},
    )

    assert out["revoked"] is True
    assert calls[0]["reason"] == "不再维护"


@pytest.mark.asyncio
async def test_cancel_self_denies_archive_with_others_materials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """档案含他人材料 → 403，不触发统一撤销。"""
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(),
        audits=[],
        notices=[],
    )
    calls: list[dict[str, Any]] = []

    async def fake_revoke(_s: Any, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"revoked": True}

    monkeypatch.setattr(mcs, "revoke_archive", fake_revoke)
    session = _VoidSession(_archive(status="draft"), [_item()], live_count=2)

    with pytest.raises(BusinessError) as exc:
        await mcs.cancel_self_assignment(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            assignment_id=55,
            reason="不再维护",
            meta={},
        )
    assert exc.value.status_code == 403
    assert "含他人材料" in exc.value.message
    assert calls == []


@pytest.mark.asyncio
async def test_void_archive_is_deprecated_alias_of_revoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """兼容别名返回 void 状态，不再声称 deleted。"""
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(),
        audits=[],
        notices=[],
    )

    async def fake_revoke(_s: Any, **kw: Any) -> dict[str, Any]:
        return {
            "archive_id": 277,
            "status": "void",
            "revoked": True,
            "already_revoked": False,
            "assignments": 1,
            "materials": 2,
            "files_removed": 0,
            "reason": kw["reason"],
        }

    monkeypatch.setattr(mcs, "revoke_archive", fake_revoke)
    session = _VoidSession(_archive(status="draft"), [_item(), _item(id=702)], live_count=1)

    out = await mcs.void_maintenance_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        assignment_id=55,
        reason="存量清理",
        meta={},
    )

    assert out["archive_status"] == "void"
    assert out["cancelled_materials"] == 2


@pytest.mark.asyncio
async def test_void_archive_without_archive_is_already_revoked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """档案已不在：只清理孤儿配置并返回 already_revoked。"""
    deleted: list[Any] = []
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(archive_id=None),
        audits=[],
        notices=[],
    )

    async def fake_delete(obj: Any) -> None:
        deleted.append(obj)

    session = _VoidSession(_archive(), [], live_count=0)
    session.delete = fake_delete  # type: ignore[method-assign]

    out = await mcs.cancel_assignment(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        assignment_id=55,
        reason="清理孤儿配置",
        meta={},
    )

    assert out["already_revoked"] is True
    assert out["archive_id"] is None
    assert len(deleted) == 2


@pytest.mark.asyncio
async def test_void_archive_rejects_out_of_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非本组织 → 403，撤销核心不被调用。"""
    audits: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    _wire_void(
        monkeypatch,
        assignment=_assignment(),
        item=_item(department_id=8),
        audits=audits,
        notices=notices,
    )
    session = _VoidSession(_archive(status="draft", department_id=8), [_item()])

    with pytest.raises(BusinessError) as exc:
        await mcs.void_maintenance_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(department_id=3),
            assignment_id=55,
            reason="越权测试",
            meta={},
        )
    assert exc.value.status_code == 403
    assert audits == []


@pytest.mark.asyncio
async def test_void_self_rejects_non_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """「我维护的档案」通道：非本人 → 拒绝（恒按本人收窄）。"""
    _wire_void(
        monkeypatch,
        assignment=_assignment(user_id=9),
        item=_item(user_id=9),
        audits=[],
        notices=[],
    )
    session = _VoidSession(_archive(), [_item()])
    with pytest.raises(BusinessError):
        await mcs.void_self_maintenance_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=6),
            assignment_id=55,
            reason=None,
            meta={},
        )


# ------------------------------------------------- 列表能力位（批量统计，无 N+1）


class _ExecRows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _ListSession:
    def __init__(self, *, exec_queue: list[Any], scalars_queue: list[Any]) -> None:
        self._exec = list(exec_queue)
        self._scalars = list(scalars_queue)

    async def execute(self, stmt: Any) -> _ExecRows:  # noqa: ARG002
        return self._exec.pop(0) if self._exec else _ExecRows([])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return 1

    async def scalars(self, stmt: Any) -> _AllRows:  # noqa: ARG002
        return _AllRows(self._scalars.pop(0) if self._scalars else [])


def _list_session(
    *,
    archive_type: str = "MAINTENANCE",
    archive_status: str = "draft",
    live: int,
    item_status: str = "draft",
) -> Any:
    assignment = _assignment()
    item = _item(status=item_status)
    return _ListSession(
        scalars_queue=[[SimpleNamespace(id=6, real_name="用户6")]],
        exec_queue=[
            _ExecRows([(assignment, item)]),  # 派发行
            _ExecRows([(277, archive_type, archive_status)]),  # 档案类型 + 状态
            _ExecRows([]),  # 成员角色
            _ExecRows([(277, "维护档案（仅附件）")]),  # 档案名
            _ExecRows([(277, live)]),  # 未作废材料数（批量）
        ],
    )


@pytest.mark.asyncio
async def test_row_caps_live_one_allows_cancel_that_voids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 148：live==1 → 撤销与整档作废都可用。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(live=1),  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["live_material_count"] == 1
    assert row["can_void_archive"] is True
    assert row["can_cancel_assignment"] is True
    assert row["void_blocked_reason"] is None


@pytest.mark.asyncio
async def test_row_caps_without_archive_allows_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未建档的待维护记录必须能撤销。

    这类行没有 archive_id，live_material_count=0，不能走 archive 的
    last-material 分支；但 cancel_assignment() 有 _revoke_orphan_assignment()
    清理维护项和配置。能力位必须与这条服务分支一致。
    """
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    assignment = _assignment(form_id=None)
    item = _item(archive_id=None, status="pending")
    session = _ListSession(
        scalars_queue=[[SimpleNamespace(id=6, real_name="用户6")]],
        exec_queue=[_ExecRows([(assignment, item)])],
    )
    result = await mcs.list_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["archive_id"] is None
    assert row["can_cancel_assignment"] is True
    assert row["cancel_blocked_reason"] is None


@pytest.mark.asyncio
async def test_row_caps_without_archive_finalized_stays_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无档案但材料已定稿时仍不能撤销，避免放开终态材料。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    assignment = _assignment(form_id=None)
    item = _item(archive_id=None, status="finalized")
    session = _ListSession(
        scalars_queue=[[SimpleNamespace(id=6, real_name="用户6")]],
        exec_queue=[_ExecRows([(assignment, item)])],
    )
    result = await mcs.list_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["can_cancel_assignment"] is False
    assert row["cancel_blocked_reason"] == "材料已提交或已归档，不能撤销"


@pytest.mark.asyncio
async def test_row_caps_live_more_than_one_prefers_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """live>1 → can_cancel_assignment=True / can_void_archive=False。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(live=3),  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["live_material_count"] == 3
    assert row["can_cancel_assignment"] is True
    assert row["can_void_archive"] is False


@pytest.mark.asyncio
async def test_row_caps_live_one_project_stays_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 148 只放开维护档：项目档最后一份仍不能借撤销作废。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(archive_type="PROJECT", live=1),  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["can_void_archive"] is False
    assert row["can_cancel_assignment"] is False


@pytest.mark.asyncio
async def test_row_caps_live_one_archived_stays_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已归档维护档的最后一份材料仍不能撤销。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(live=1, archive_status="archived"),  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["can_void_archive"] is False
    assert row["can_cancel_assignment"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "needle"),
    [
        ("submitted", "审核中"),
        ("archived", "已归档"),
        ("void", "已作废"),
    ],
)
async def test_row_caps_blocked_reason(
    monkeypatch: pytest.MonkeyPatch, status: str, needle: str
) -> None:
    """submitted / archived / void → 填 void_blocked_reason。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(live=1, archive_status=status),  # type: ignore[arg-type]
        principal=_principal(),
    )
    row = result["items"][0]
    assert row["can_void_archive"] is False
    assert needle in str(row["void_blocked_reason"])


@pytest.mark.asyncio
async def test_row_caps_project_archive_never_voidable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案不参与整档作废（只维护档案可作废）。"""
    monkeypatch.setattr(mcs, "_initiators_for_assignments", _async_ret({}))
    result = await mcs.list_assignments(
        _list_session(live=1, archive_type="PROJECT"),  # type: ignore[arg-type]
        principal=_principal(),
    )
    assert result["items"][0]["can_void_archive"] is False


# --------------------------------------------------------------------------- Spec B


def test_can_submit_maintenance_allows_draft_only() -> None:
    """草稿 + active + 超管 → True（正常路径未被收紧误伤）。"""
    assert aes.can_submit_maintenance(_principal(is_super=True), _archive(status="draft")) is True
    assert (
        aes.can_submit_maintenance(_principal(is_super=True), _archive(status="rejected")) is True
    )


@pytest.mark.parametrize(
    "archive",
    [
        _archive(status="draft", review_kind="ARCHIVE_AMEND"),
        _archive(status="submitted"),
        _archive(status="archived"),
        _archive(status="void"),
        _archive(status="draft", lifecycle_status="closed"),
        _archive(status="draft", archive_type="PROJECT"),
    ],
)
def test_can_submit_maintenance_blocks_bypass_paths(archive: Any) -> None:
    """review_kind / submitted / archived / void / closed / 非维护档案 → 一律 False。"""
    assert aes.can_submit_maintenance(_principal(is_super=True), archive) is False


class _GetSession:
    def __init__(self, archive: Any) -> None:
        self._archive = archive
        self.flushed = 0

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return self._archive

    async def flush(self) -> None:
        self.flushed += 1


@pytest.mark.asyncio
async def test_submit_maintenance_archive_blocks_amend_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """review_kind 非空 → 400「档案正在修改或审核中，不能整档提交」。"""
    session = _GetSession(_archive(status="archived", review_kind="ARCHIVE_AMEND"))
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=277,
        )
    assert "不能整档提交" in exc.value.message
    assert "修改或审核中" in exc.value.message


@pytest.mark.asyncio
async def test_submit_maintenance_archive_blocks_submitted() -> None:
    """status=submitted → 400「档案正在审核中，不能整档提交」。"""
    session = _GetSession(_archive(status="submitted"))
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=277,
        )
    assert "正在审核中，不能整档提交" in exc.value.message


@pytest.mark.asyncio
async def test_submit_maintenance_archive_idempotent_only_when_archived_clean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """幂等**仅**发生在 `archived 且 review_kind is None`；已归档 + amend 仍 400。"""
    calls: list[int] = []

    async def fake_get_archive(session: Any, *, principal: Any, archive_id: int) -> Any:  # noqa: ARG001
        calls.append(archive_id)
        return {"id": archive_id, "status": "archived"}

    monkeypatch.setattr(archive_service, "get_archive", fake_get_archive)

    clean = _GetSession(_archive(status="archived", review_kind=None))
    out = await aes.submit_maintenance_archive(
        clean,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive_id=277,
    )
    assert out == {"id": 277, "status": "archived"}
    assert calls == [277]

    # 已归档 + amend（277 事故态）→ 400，**不**走幂等
    dirty = _GetSession(_archive(status="archived", review_kind="ARCHIVE_AMEND"))
    with pytest.raises(BusinessError):
        await aes.submit_maintenance_archive(
            dirty,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=277,
        )
    assert calls == [277]


# ----------------------------------------------------- 277 修复脚本（纯函数 + 两态）


def test_repair_evaluate_pending_for_277(repair_script: ModuleType) -> None:
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    action, notes = repair_script.evaluate(archive, has_amend_decision=False, archive_id=277)
    assert action == repair_script.ACTION_PENDING
    assert notes


def test_repair_compute_changes_only_touches_status(repair_script: ModuleType) -> None:
    """只改 status —— review_kind / review_submitter_id 保持不动（item/PDF/附件也不动）。"""
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    assert repair_script.compute_changes(archive) == {"status": "submitted"}


@pytest.mark.parametrize(
    ("over", "has_decision", "expected"),
    [
        ({"status": "draft"}, False, "refuse"),
        ({"status": "archived", "review_kind": None}, False, "refuse"),
        ({"status": "archived", "review_submitter_id": 9}, False, "refuse"),
        ({"status": "archived"}, True, "refuse"),
        ({"status": "submitted"}, False, "already"),
        ({"id": 999, "status": "archived"}, False, "refuse"),
    ],
)
def test_repair_evaluate_matrix(
    repair_script: ModuleType, over: dict[str, Any], has_decision: bool, expected: str
) -> None:
    base = {"status": "archived", "review_kind": "ARCHIVE_AMEND", "review_submitter_id": 6}
    base.update(over)
    base.setdefault("id", 277)
    archive = _archive(**base)
    action, _notes = repair_script.evaluate(
        archive, has_amend_decision=has_decision, archive_id=277
    )
    assert action == expected


class _RepairSession:
    def __init__(self, archive: Any, *, decided: int = 0) -> None:
        self.archive = archive
        self.decided = decided
        self.commits = 0
        self.added: list[Any] = []

    async def __aenter__(self) -> "_RepairSession":
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        return False

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return self.archive

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.decided

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1


class _RepairFactory:
    def __init__(self, session: _RepairSession) -> None:
        self._session = session

    def __call__(self) -> _RepairSession:
        return self._session


def _patch_audit(monkeypatch: pytest.MonkeyPatch, repair_script: ModuleType) -> list[dict[str, Any]]:
    sink: list[dict[str, Any]] = []

    async def fake(session: Any, **kwargs: Any) -> None:
        sink.append(kwargs)
        session.add(SimpleNamespace(**kwargs))

    monkeypatch.setattr(repair_script.audit_repository, "create_operation_log", fake)
    return sink


def test_repair_apply_only_allowed_for_277(repair_script: ModuleType) -> None:
    """`--apply` 只允许 archive-id 277（其它 id 退出码 2，不碰库）。"""
    assert asyncio.run(repair_script.run(archive_id=100, apply=True, factory=None)) == 2


def test_repair_dry_run_does_not_write(
    repair_script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dry-run：只裁定，不 commit、状态不变。"""
    _patch_audit(monkeypatch, repair_script)
    session = _RepairSession(
        _archive(status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    )
    rc = asyncio.run(
        repair_script.run(archive_id=277, apply=False, factory=_RepairFactory(session))
    )
    assert rc == 0
    assert session.commits == 0
    assert session.archive.status == "archived"
    assert session.added == []


def test_repair_apply_sets_submitted_and_writes_log(
    repair_script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """apply：status→submitted、review_kind/submitter 不变、写 operation_log、commit 一次。"""
    sink = _patch_audit(monkeypatch, repair_script)
    session = _RepairSession(
        _archive(status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    )
    rc = asyncio.run(
        repair_script.run(archive_id=277, apply=True, factory=_RepairFactory(session))
    )
    assert rc == 0
    assert session.archive.status == "submitted"
    assert session.archive.review_kind == "ARCHIVE_AMEND"
    assert session.archive.review_submitter_id == 6
    assert session.commits == 1
    assert len(sink) == 1
    assert sink[0]["operation_type"] == repair_script.REPAIR_OPERATION
    assert sink[0]["detail"]["from_status"] == "archived"
    assert sink[0]["detail"]["to_status"] == "submitted"


def test_repair_apply_is_idempotent_when_already_submitted(
    repair_script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """已是 submitted → 幂等（不 commit、不写日志）。"""
    _patch_audit(monkeypatch, repair_script)
    session = _RepairSession(
        _archive(status="submitted", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    )
    rc = asyncio.run(
        repair_script.run(archive_id=277, apply=True, factory=_RepairFactory(session))
    )
    assert rc == 0
    assert session.commits == 0
    assert session.added == []


# --------------------------------------------------------------- 编号：M- / P-


class _SeriesSession:
    """`get_or_create_archive_series` 的最小会话。"""

    def __init__(self, existing: Any = None) -> None:
        self._existing = existing
        self.added: list[Any] = []
        self.flushed = 0
        self._next = 9000

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        existing = self._existing
        return SimpleNamespace(
            scalar_one_or_none=lambda: existing,
            scalars=lambda: self,
            all=lambda: [],
        )

    async def scalars(self, stmt: Any) -> _AllRows:  # noqa: ARG002
        return _AllRows([])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                self._next += 1
                obj.id = self._next


def _fake_number(seen: list[dict[str, Any]], value: str) -> Any:
    async def _f(session: Any, **kwargs: Any) -> str:  # noqa: ARG001
        seen.append(kwargs)
        return value

    return _f


@pytest.mark.asyncio
async def test_new_maintenance_archive_gets_m_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新维护档案编号 = `M-…`，且走唯一入口（allow_suffix=False / term=0 / owner 工号）。"""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        archive_code_service, "generate_archive_no", _fake_number(seen, "M-01-03-S1-202600-6")
    )
    session = _SeriesSession(existing=None)
    archive = await aes.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=6,
        category_id=12,
        form_id=7,
        year=2026,
        name="教学活动",
    )
    assert archive.archive_no == "M-01-03-S1-202600-6"
    assert archive.archive_no.startswith("M-")
    assert "MAINT-" not in archive.archive_no
    assert len(seen) == 1
    assert seen[0]["kind"] == archive_code_service.KIND_MAINTENANCE
    assert seen[0]["allow_suffix"] is False
    assert seen[0]["term"] == 0
    assert seen[0]["user_id"] == 6


@pytest.mark.asyncio
async def test_attachment_only_maintenance_archive_gets_m_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """仅附件维护档案（form_id=None）→ 用 theme_code，编号仍是 `M-`。"""
    seen: list[dict[str, Any]] = []

    async def fake_theme(session: Any, category_id: Any) -> str:  # noqa: ARG001
        return "S1"

    monkeypatch.setattr(archive_code_service, "theme_code_for_category", fake_theme)
    monkeypatch.setattr(
        archive_code_service, "generate_archive_no", _fake_number(seen, "M-01-03-S1-202600-6")
    )
    session = _SeriesSession(existing=None)
    archive = await aes.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=6,
        category_id=12,
        form_id=None,
        year=2026,
        name="维护档案（仅附件）",
    )
    assert archive.archive_no.startswith("M-")
    assert seen[0]["form_id"] is None
    assert seen[0]["theme_code"] == "S1"


@pytest.mark.asyncio
async def test_series_reuse_does_not_generate_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同 series_key 幂等：命中已有档案 → 不生成编号、不新建。"""

    def _boom(*_a: Any, **_k: Any) -> str:
        raise AssertionError("命中已有档案时不应生成编号")

    monkeypatch.setattr(archive_code_service, "generate_archive_no", _boom)
    existing = _archive()
    session = _SeriesSession(existing=existing)
    out = await aes.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=6,
        category_id=12,
        form_id=7,
        year=2026,
        name="教学活动",
    )
    assert out is existing
    assert session.added == []


@pytest.mark.asyncio
async def test_archive_code_service_keeps_p_prefix_for_project() -> None:
    """项目档案仍走 `P-`（`kind` 前缀契约不变）。"""
    session = _SeriesSession()
    maintenance = await archive_code_service.generate_archive_no(
        session,  # type: ignore[arg-type]
        kind=archive_code_service.KIND_MAINTENANCE,
        college_id=1,
        department_id=3,
        year=2026,
        term=0,
        user_id=6,
        form_id=None,
        category_id=12,
        theme_code="S1",
    )
    project = await archive_code_service.generate_archive_no(
        session,  # type: ignore[arg-type]
        kind=archive_code_service.KIND_PROJECT,
        college_id=1,
        department_id=3,
        year=2026,
        term=0,
        user_id=6,
        form_id=None,
        category_id=12,
        theme_code="S1",
    )
    assert maintenance.startswith("M-")
    assert project.startswith("P-")


@pytest.mark.asyncio
async def test_cycle_series_appends_suffix_and_allows_dot_roman(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 162：周期档案 = `series_key` 追 `:cycle=N` + 编号允许 `.I/.II`，状态仍是 draft。"""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        archive_code_service, "generate_archive_no", _fake_number(seen, "M-01-03-S1-202600-6.I")
    )
    session = _SeriesSession(existing=None)
    archive = await aes.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=6,
        category_id=12,
        form_id=7,
        year=2026,
        name="教学活动",
        series_suffix="cycle=9901",
        allow_suffix=True,
    )
    assert len(seen) == 1
    assert seen[0]["allow_suffix"] is True
    assert str(archive.series_key).endswith(":cycle=9901")
    assert str(archive.series_key).startswith("MAINT:")
    assert str(archive.status) == "draft"
    # 表单解析不受周期后缀影响
    assert aes.parse_series_form_id(archive.series_key) == 7


@pytest.mark.asyncio
async def test_series_suffix_rejects_arbitrary_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`series_suffix` 只放行内部生成的 `cycle=<数字>`（键有唯一索引，不能被外部拼坏）。"""
    monkeypatch.setattr(archive_code_service, "generate_archive_no", _fake_number([], "M-x"))
    session = _SeriesSession(existing=None)
    for bad in ("cycle=abc", "foo=1", "cycle=1:inject", "cycle=", "cycle=1x"):
        with pytest.raises(BusinessError) as exc:
            await aes.get_or_create_archive_series(
                session,  # type: ignore[arg-type]
                principal=_principal(),
                college_id=1,
                department_id=3,
                owner_user_id=6,
                category_id=12,
                form_id=7,
                year=2026,
                name="教学活动",
                series_suffix=bad,
            )
        assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_old_maint_prefix_not_generated_anymore() -> None:
    """旧 `MAINT-{id}` 赋值已从建档链路移除（存量 `MAINT-*` 保留兼容，不回填）。"""
    src = inspect.getsource(aes.get_or_create_archive_series)
    assert 'f"MAINT-{archive.id}"' not in src
    helper = inspect.getsource(aes._generate_maintenance_archive_no)
    # Phase 162：默认仍 False（首次建档撞号 400），只是显式参数化了
    assert "allow_suffix: bool = False" in helper
    assert "allow_suffix=allow_suffix" in helper
    assert "KIND_MAINTENANCE" in helper
