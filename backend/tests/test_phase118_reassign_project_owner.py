# -*- coding: utf-8 -*-
"""Phase 118 · 覆盖率补测：`maintenance_chain_service.reassign_project_owner`（两种改派模式）。

**只加测试，不改实现**（见 `docs/phase118-backend-coverage-closure.md` §4）。

`reassign_project_owner`（`:5179-5406`，约 69 条语句，Phase 51）比 `update_project` 多一层
**显式模式**，两者口径完全相反，是最容易串味的地方：

- `mode=reset` **重新指派**：原负责人未终态维护项 `cancelled`（记录保留），按原表单给新负责人
  **重建** `pending`；新负责人从零开始。
- `mode=keep_progress` **保留改派**：维护项 / 配置行**直接换人**，进度与内容原样保留。

两条模式都要照顾到三处历史修复（都在本函数里）：
① 「新负责人本来就是这个项目的协作人、已有同表项」→ **不能再建第二条**（2026-10-05）；
② 无表可见项（`form_id is None`）→ 交给 `_ensure_project_member_visibility_item` 补；
③ 改派后按实际维护项**重算双方 `assigned_scope`**（2026-10-05）。

桩法同 `test_phase118_update_project.py`：`_Session` 按队列喂 `scalars` / `scalar`，
`audit_repository` / `notification_repository` / `repo.*` / `_sync_member_scope` /
`_ensure_project_member_visibility_item` 全部换记账桩 → 零 DB。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive, ArchiveMember
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import TaskBatch
from app.models.user import User as SysUser
from app.services import maintenance_chain_service as mcs

COLLEGE = 1
DEPARTMENT = 3
ARCHIVE_ID = 7001
BATCH_ID = 5001
FROM_OWNER = 50
TO_OWNER = 60
DEADLINE = dt.date(2027, 1, 20)

ADMIN_PERM = "maintenance:project:config"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    *,
    user_id: int = 1,
    college_id: int | None = COLLEGE,
    department_id: int | None = None,
    is_super: bool = True,
    permissions: frozenset[str] = frozenset(),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=permissions,
        data_scope=DataScope.ALL if is_super else DataScope.COLLEGE,
        is_super=is_super,
    )


def _archive(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "deleted_at": None,
        "archive_type": ArchiveType.PROJECT,
        "project_id": BATCH_ID,
        "status": ArchiveStatus.DRAFT,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "name": "项目A",
        "description": None,
        "responsible_user_id": FROM_OWNER,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _batch(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {"id": BATCH_ID, "deadline": DEADLINE, "term": 2026, "created_by": 1}
    base.update(over)
    return SimpleNamespace(**base)


def _member(user_id: int, role: str) -> SimpleNamespace:
    return SimpleNamespace(
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        role=role,
        status="pending",
        assigned_scope=[],
    )


def _item(
    *,
    user_id: int = FROM_OWNER,
    status: str = "pending",
    form_id: int | None = 11,
    assignment_id: int | None = None,
    **over: Any,
) -> SimpleNamespace:
    base: dict[str, Any] = {
        "user_id": user_id,
        "status": status,
        "form_id": form_id,
        "assignment_id": assignment_id,
        "entry_id": None,
        "year": 2026,
        "term": 0,
        "deadline": DEADLINE,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "remark": None,
        "submitted_at": dt.datetime(2026, 5, 1),
        "reject_reason": "旧退回原因",
    }
    base.update(over)
    return SimpleNamespace(**base)


def _payload(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "user_id": TO_OWNER,
        "mode": "keep_progress",
        "reason": "原负责人调岗",
    }
    base.update(over)
    return SimpleNamespace(**base)


class _Scalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    def __init__(
        self,
        *,
        get_map: dict[tuple[Any, int], Any] | None = None,
        scalars_queue: list[list[Any]] | None = None,
        scalar_queue: list[Any] | None = None,
    ) -> None:
        self._get = dict(get_map or {})
        self._scalars = list(scalars_queue or [])
        self._scalar = list(scalar_queue or [])
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalars(self, stmt: Any) -> _Scalars:  # noqa: ARG002
        return _Scalars(self._scalars.pop(0) if self._scalars else [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar.pop(0) if self._scalar else None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


class _Probe:
    """记账桩集合：审计 / 通知 / 可见项补偿 / 成员 scope 重算 / repo 写路径。"""

    def __init__(self) -> None:
        self.audits: list[dict[str, Any]] = []
        self.notices: list[list[dict[str, Any]]] = []
        self.visibility_calls: list[dict[str, Any]] = []
        self.scope_calls: list[Any] = []
        self.repo_calls: list[dict[str, Any]] = []


def _patch(monkeypatch: pytest.MonkeyPatch, *, visibility_result: bool = True) -> _Probe:
    probe = _Probe()

    async def fake_audit(*_a: Any, **kw: Any) -> None:
        probe.audits.append(kw)

    async def fake_notify(_session: Any, rows: list[Any]) -> int:
        probe.notices.append(rows)
        return len(rows)

    async def fake_visibility(_session: Any, **kw: Any) -> bool:
        probe.visibility_calls.append(kw)
        return visibility_result

    async def fake_scope(_session: Any, *, archive_id: int, member: Any) -> None:
        probe.scope_calls.append(member)

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        probe.repo_calls.append({"fn": "assignment_create", **kw})
        return SimpleNamespace(id=900 + len(probe.repo_calls))

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        probe.repo_calls.append({"fn": "item_create", **kw})
        return SimpleNamespace(id=800)

    monkeypatch.setattr(mcs.audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(mcs.notification_repository, "create_many", fake_notify)
    monkeypatch.setattr(mcs, "_ensure_project_member_visibility_item", fake_visibility)
    monkeypatch.setattr(mcs, "_sync_member_scope", fake_scope)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    return probe


def _session(
    *,
    archive: Any | None = None,
    members: list[Any] | None = None,
    scalars_queue: list[list[Any]] | None = None,
    scalar_queue: list[Any] | None = None,
    get_map: dict[tuple[Any, int], Any] | None = None,
) -> _Session:
    base: dict[tuple[Any, int], Any] = {
        (Archive, ARCHIVE_ID): archive if archive is not None else _archive(),
        (TaskBatch, BATCH_ID): _batch(),
    }
    base.update(get_map or {})
    queue = list(scalars_queue or [])
    if members is not None:
        queue = [members, *queue]
    return _Session(get_map=base, scalars_queue=queue, scalar_queue=scalar_queue)


def _in_scope_user(user_id: int = TO_OWNER) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        deleted_at=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        real_name=f"教师{user_id}",
    )


async def _call(
    session: _Session, *, payload: Any, principal: Principal | None = None
) -> Any:
    return await mcs.reassign_project_owner(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        archive_id=ARCHIVE_ID,
        payload=payload,
        meta={},
    )


# =========================================================================== #
# §1 守卫链（零 DB）
# =========================================================================== #
@pytest.mark.parametrize(
    "status", [ArchiveStatus.SUBMITTED, ArchiveStatus.ARCHIVED, ArchiveStatus.VOID]
)
@pytest.mark.asyncio
async def test_reassign_blocked_status_400(status: ArchiveStatus) -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(_session(archive=_archive(status=status)), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "不能改派" in exc.value.message


@pytest.mark.asyncio
async def test_reassign_without_owner_400() -> None:
    """没有 OWNER 成员行 = 待配置项目 → 400，不能凭空改派。"""
    with pytest.raises(BusinessError) as exc:
        await _call(_session(members=[]), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "尚未指定负责人" in exc.value.message


@pytest.mark.asyncio
async def test_reassign_to_same_user_400() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(
            _session(members=[_member(FROM_OWNER, "OWNER")]),
            payload=_payload(user_id=FROM_OWNER),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "与当前负责人相同" in exc.value.message


@pytest.mark.asyncio
async def test_reassign_new_user_not_found_404() -> None:
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): None},
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload())
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "教师 60 不存在" in exc.value.message


@pytest.mark.asyncio
async def test_reassign_new_user_soft_deleted_404() -> None:
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): SimpleNamespace(id=TO_OWNER, deleted_at=dt.datetime(2026, 1, 1))},
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload())
    assert exc.value.code == int(ErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_reassign_new_user_out_of_scope_403() -> None:
    """教研室管理员改派 → 新负责人必须在本室。"""
    session = _session(
        archive=_archive(department_id=DEPARTMENT),
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={
            (SysUser, TO_OWNER): SimpleNamespace(
                id=TO_OWNER, deleted_at=None, college_id=COLLEGE, department_id=9
            )
        },
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(),
            principal=_principal(
                is_super=False,
                college_id=COLLEGE,
                department_id=DEPARTMENT,
                permissions=frozenset({ADMIN_PERM}),
            ),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能指定本教研室教师" in exc.value.message


# =========================================================================== #
# §2 `mode=reset` 重新指派
# =========================================================================== #
@pytest.mark.asyncio
async def test_reset_no_form_item_uses_visibility_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """`form_id is None` 的项交给 `_ensure_project_member_visibility_item`；补到则计数 +1。"""
    probe = _patch(monkeypatch, visibility_result=True)
    old_owner = _member(FROM_OWNER, "OWNER")
    no_form_item = _item(form_id=None, remark="说明")
    session = _session(
        members=[old_owner],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[
            [no_form_item],  # old_items
            [],  # 原负责人是否还有非取消项 → 没有 → 删成员行
        ],
    )
    out = await _call(session, payload=_payload(mode="reset"))

    assert len(probe.visibility_calls) == 1
    call = probe.visibility_calls[0]
    assert call["archive_id"] == ARCHIVE_ID
    assert call["fallback_college_id"] == COLLEGE
    assert call["fallback_department_id"] == DEPARTMENT
    assert call["remark"] == "说明" and call["remark_provided"] is True
    assert out["items_touched"] == 1
    assert no_form_item.status == "cancelled"


@pytest.mark.asyncio
async def test_reset_visibility_item_exists_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """补偿函数返回 False（已存在）→ **不计入** `items_touched`。"""
    probe = _patch(monkeypatch, visibility_result=False)
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[_item(form_id=None)], []],
    )
    out = await _call(session, payload=_payload(mode="reset"))

    assert out["items_touched"] == 0
    assert len(probe.visibility_calls) == 1


@pytest.mark.asyncio
async def test_reset_reuses_existing_new_owner_item(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-10-05 修复：新负责人已有同表项 → **重置该条**为 pending，绝不建第二条。"""
    probe = _patch(monkeypatch)
    existing = _item(user_id=TO_OWNER, form_id=11)
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[_item(form_id=11)], []],
        scalar_queue=[existing],
    )
    out = await _call(session, payload=_payload(mode="reset"))

    assert out["items_touched"] == 1
    assert existing.status == "pending"
    assert existing.submitted_at is None
    assert existing.reject_reason is None
    # 没有走 repo 建新项
    assert probe.repo_calls == []


@pytest.mark.asyncio
async def test_reset_rebuilds_items_for_new_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """新负责人没有同表项 → `assignment_create` + `item_create` 各一次。"""
    probe = _patch(monkeypatch)
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[_item(form_id=11)], []],
        scalar_queue=[None],
    )
    out = await _call(session, payload=_payload(mode="reset"))

    assert out["items_touched"] == 1
    assert [c["fn"] for c in probe.repo_calls] == ["assignment_create", "item_create"]
    assign = probe.repo_calls[0]
    assert assign["user_id"] == TO_OWNER and assign["form_id"] == 11
    assert assign["source_reason"] == "项目档案改派（重新指派）"
    item = probe.repo_calls[1]
    assert item["user_id"] == TO_OWNER and item["archive_id"] == ARCHIVE_ID
    assert item["status"] == "pending"


@pytest.mark.asyncio
async def test_reset_keeps_old_owner_member_when_records_remain(monkeypatch: pytest.MonkeyPatch) -> None:
    """原负责人名下仍有非取消维护项 → **不删**成员行（审计留痕），且要重算其 scope。"""
    probe = _patch(monkeypatch)
    old_owner = _member(FROM_OWNER, "OWNER")
    session = _session(
        members=[old_owner],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[
            [],  # old_items
            [_item(user_id=FROM_OWNER)],  # 仍有非取消项
        ],
    )
    await _call(session, payload=_payload(mode="reset"))

    assert session.deleted == []
    assert old_owner.role == "CONTRIBUTOR"
    # 双方都要重算 scope（原负责人 + 新负责人）
    assert len(probe.scope_calls) == 2


# =========================================================================== #
# §3 `mode=keep_progress` 保留改派
# =========================================================================== #
@pytest.mark.asyncio
async def test_keep_progress_moves_items_to_new_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """保留改派：维护项 + 其 `assignment` 行一起换 `user_id`，进度不动。"""
    _patch(monkeypatch)
    assignment = SimpleNamespace(id=77, user_id=FROM_OWNER)
    with_assignment = _item(assignment_id=77, status="submitted")
    without_assignment = _item(assignment_id=None)

    async def fake_get(_session: Any, assignment_id: int) -> Any:  # noqa: ARG001
        return assignment

    monkeypatch.setattr(mcs.repo, "assignment_get", fake_get)

    new_member = _member(TO_OWNER, "CONTRIBUTOR")
    session = _session(
        members=[_member(FROM_OWNER, "OWNER"), new_member],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[with_assignment, without_assignment]],
    )
    out = await _call(session, payload=_payload(mode="keep_progress"))

    assert out["items_touched"] == 2
    assert with_assignment.user_id == TO_OWNER
    assert without_assignment.user_id == TO_OWNER
    assert assignment.user_id == TO_OWNER
    # 状态不动（保留进度）
    assert with_assignment.status == "submitted"
    # 新负责人已在成员表 → 升级 OWNER，不新建
    assert new_member.role == "OWNER"
    assert session.added == []


@pytest.mark.asyncio
async def test_keep_progress_creates_new_owner_member(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(monkeypatch)
    old_owner = _member(FROM_OWNER, "OWNER")
    session = _session(
        members=[old_owner],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[]],  # old_items 空
    )
    out = await _call(session, payload=_payload(mode="keep_progress"))

    assert out["items_touched"] == 0
    assert len(session.added) == 1
    assert isinstance(session.added[0], ArchiveMember)
    assert session.added[0].role == "OWNER"
    # keep_progress 不会删原负责人行
    assert session.deleted == []
    assert old_owner.role == "CONTRIBUTOR"
    # 原负责人未移除 → 双方都重算 scope
    assert len(probe.scope_calls) == 2


@pytest.mark.asyncio
async def test_stray_second_owner_demoted(monkeypatch: pytest.MonkeyPatch) -> None:
    """脏数据兜底：成员表里另有 OWNER → 一并降级（全局单 OWNER）。"""
    _patch(monkeypatch)
    stray = _member(51, "OWNER")
    session = _session(
        members=[_member(FROM_OWNER, "OWNER"), stray],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[]],
    )
    await _call(session, payload=_payload(mode="keep_progress"))

    assert stray.role == "CONTRIBUTOR"


# =========================================================================== #
# §4 审计 / 通知 / 返回体
# =========================================================================== #
@pytest.mark.asyncio
async def test_audit_notice_and_return_keep_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = _patch(monkeypatch)
    archive = _archive(responsible_user_id=FROM_OWNER)
    old_owner = _member(FROM_OWNER, "OWNER")
    session = _session(
        archive=archive,
        members=[old_owner],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[_item(assignment_id=None)]],
    )
    out = await _call(session, payload=_payload(mode="keep_progress", reason="调岗"))

    assert out == {
        "archive_id": ARCHIVE_ID,
        "mode": "keep_progress",
        "from_user_id": FROM_OWNER,
        "to_user_id": TO_OWNER,
        "items_touched": 1,
    }
    assert archive.responsible_user_id == TO_OWNER

    assert len(probe.audits) == 1
    audit = probe.audits[0]
    # `_project_audit` 把 action 折进 detail 一起落 OperationLog
    assert audit["detail"] == {
        "action": "reassign",
        "mode": "keep_progress",
        "from": FROM_OWNER,
        "to": TO_OWNER,
        "reason": "调岗",
        "items_touched": 1,
    }
    assert audit["target_type"] == "archive"
    assert audit["target_id"] == ARCHIVE_ID
    assert audit["target_name"] == "项目A"

    assert len(probe.notices) == 1
    rows = probe.notices[0]
    assert {r["user_id"] for r in rows} == {FROM_OWNER, TO_OWNER}
    # 文案区分两种模式
    assert "保留进度" in rows[0]["message"]
    assert "项目A" in rows[0]["message"]


@pytest.mark.asyncio
async def test_notice_message_says_reset_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """`reset` 的通知文案要说「重新指派」，不能串成「保留进度」。"""
    probe = _patch(monkeypatch)
    session = _session(
        members=[_member(FROM_OWNER, "OWNER")],
        get_map={(SysUser, TO_OWNER): _in_scope_user()},
        scalars_queue=[[], []],
    )
    await _call(session, payload=_payload(mode="reset"))

    assert probe.notices[0][0]["message"].count("重新指派") == 1
    assert "保留进度" not in probe.notices[0][0]["message"]
