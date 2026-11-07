# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service.assign_items`（批量改派任务项负责人）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`assign_items`（`:2540-2624`，85 行 / 44 语句，起点 **2.3%**）是「管理者把任务项批量改派」
的入口。本文件按**四段**覆盖：

1. **守卫面**：改派对象必须在操作者数据范围内 —— 且**整批中止**（不是逐条跳过）。
2. **计数面**：`updated` / `skipped` / `conflicts` 三个计数器各自的成因。
3. **改派主路**：换 `responsible_user_id` + 通知新负责人 + 审计留痕（「从谁到谁」）。
4. **重算面**：受影响任务按 **`set` 去重**后各重算一次。

**桩纪律**（交办 §2）：`_validate_assignee` / `_ensure_task_scope` / `_reassign_item` /
`recalculate_task` / `_audit` 全部跑**真实实现**，只换 repository、
`system_config_service.business_today`、`notification_service.notify_assigned` 这些**边界**。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, OperationType
from app.repositories import audit_repository, task_repository, user_repository
from app.schemas.tasks import AssignRequest, AssignTarget
from app.services import notification_service, system_config_service, task_service

COLLEGE = 10
DEPARTMENT = 20
OTHER_DEPT = 77
TASK_ID = 5
MEMBER = 101
TARGET = 202
OUTSIDER = 999
TODAY = dt.date(2026, 10, 1)
DEADLINE = dt.date(2027, 8, 31)


# --------------------------------------------------------------------------- #
# 主体 / 实体
# --------------------------------------------------------------------------- #
def _principal(*, scope: DataScope = DataScope.DEPARTMENT, department_id: int = DEPARTMENT) -> Principal:
    return Principal(
        user_id=1,
        username="admin",
        real_name="管理员",
        college_id=COLLEGE,
        department_id=department_id,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(),
        data_scope=scope,
        is_super=False,
    )


def _user(uid: int, *, department: int = DEPARTMENT, status: int = 1) -> Any:
    return SimpleNamespace(
        id=uid,
        college_id=COLLEGE,
        department_id=department,
        status=status,
        real_name=f"用户{uid}",
        username=f"u{uid}",
    )


def _item(iid: int, **kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": iid,
        "task_id": TASK_ID,
        "item_no": iid,
        "title": f"项{iid}",
        "status": "pending",
        "responsible_user_id": MEMBER,
        "deadline": DEADLINE,
        "archive_count": 0,
        "submitted_at": None,
        "reject_reason": None,
        "reviewed_by": None,
        "reviewed_at": None,
        "assigned_by": None,
        "remark": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _task(tid: int = TASK_ID, **kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": tid,
        "year": 2026,
        "term": 0,
        "category_id": 7,
        "topic_id": 7,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "status": "pending",
        "kind": "ANNUAL",
        "bind_mode": "NONE",
        "allow_extra": True,
        "requirement": None,
        "deadline": DEADLINE,
        "required_count": 0,
        "submitted_count": 0,
        "completed_count": 0,
        "reviewing_count": 0,
        "rejected_count": 0,
        "overdue_count": 0,
        "pending_count": 0,
        "completion_rate": Decimal("0"),
        "updated_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _payload(
    *,
    item_ids: list[int],
    responsible_user_id: int = TARGET,
    mode: str = "append",
) -> AssignRequest:
    return AssignRequest(
        year=2026,
        assignments=[AssignTarget(item_ids=item_ids, responsible_user_id=responsible_user_id)],
        mode=mode,  # type: ignore[arg-type]
    )


# --------------------------------------------------------------------------- #
# 会话桩
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class _Session:
    def __init__(self) -> None:
        self.flushes = 0

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        return _Result([])

    def add(self, obj: Any) -> None:  # noqa: ARG002
        return None

    async def delete(self, obj: Any) -> None:  # noqa: ARG002
        return None

    async def flush(self) -> None:
        self.flushes += 1


class _Ctx:
    def __init__(self) -> None:
        self.users: dict[int, Any] = {TARGET: _user(TARGET), MEMBER: _user(MEMBER)}
        self.items: list[Any] = [_item(1), _item(2)]
        self.tasks: dict[int, Any] = {TASK_ID: _task()}
        self.items_by_task: dict[int, list[Any]] = {TASK_ID: list(self.items)}
        self.audits: list[dict[str, Any]] = []
        self.assigned_notices: list[dict[str, Any]] = []
        self.items_by_ids_calls = 0
        self.list_items_calls = 0


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _get_user(session: Any, uid: int) -> Any:  # noqa: ARG001
        return ctx.users.get(int(uid))

    async def _items_by_ids(session: Any, item_ids: list[int]) -> list[Any]:  # noqa: ARG001
        ctx.items_by_ids_calls += 1
        wanted = {int(i) for i in item_ids}
        return [i for i in ctx.items if i.id in wanted]

    async def _get_task(session: Any, tid: int) -> Any:  # noqa: ARG001
        return ctx.tasks.get(int(tid))

    async def _list_items(session: Any, tid: int) -> list[Any]:  # noqa: ARG001
        ctx.list_items_calls += 1
        return list(ctx.items_by_task.get(int(tid), []))

    async def _counts(session: Any, item_ids: list[int]) -> dict[int, int]:  # noqa: ARG001
        return {}

    async def _business_today(session: Any) -> dt.date:  # noqa: ARG001
        return TODAY

    async def _audit_log(session: Any, **kw: Any) -> None:  # noqa: ARG001
        ctx.audits.append(kw)

    async def _notify_assigned(session: Any, **kw: Any) -> int:  # noqa: ARG001
        ctx.assigned_notices.append(kw)
        return 1

    monkeypatch.setattr(user_repository, "get_by_id", _get_user)
    monkeypatch.setattr(task_repository, "items_by_ids", _items_by_ids)
    monkeypatch.setattr(task_repository, "get_task_by_id", _get_task)
    monkeypatch.setattr(task_repository, "list_items", _list_items)
    monkeypatch.setattr(task_repository, "archive_counts_by_item", _counts)
    monkeypatch.setattr(system_config_service, "business_today", _business_today)
    monkeypatch.setattr(audit_repository, "create_operation_log", _audit_log)
    monkeypatch.setattr(notification_service, "notify_assigned", _notify_assigned)
    return ctx


async def _call(
    session: _Session,
    *,
    payload: AssignRequest,
    principal: Principal | None = None,
) -> Any:
    return await task_service.assign_items(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        payload=payload,
        meta={},
    )


# =========================================================================== #
# §1 守卫面（真实 `_validate_assignee`）
# =========================================================================== #
@pytest.mark.asyncio
async def test_out_of_scope_assignee_aborts_whole_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    """改派对象越权 → **整批 403 中止**，且**一条都不查**。

    这是有意的「先校验、后动手」：逐条跳过会让调用方误以为「部分成功」，
    而改派是归属变更，半途而废比整批失败更难收拾。
    """
    ctx = _patch(monkeypatch)
    ctx.users[TARGET] = _user(TARGET, department=OTHER_DEPT)

    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "负责人超出数据范围" in exc.value.message
    assert ctx.items_by_ids_calls == 0  # 校验没过，根本没查任务项
    assert ctx.assigned_notices == []
    assert ctx.items[0].responsible_user_id == MEMBER  # 未被改动


@pytest.mark.asyncio
async def test_assignee_not_found_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """改派对象查无此人 → 400（`_validate_assignee` 的第一道）。"""
    ctx = _patch(monkeypatch)
    ctx.users = {}  # TARGET 不存在

    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(item_ids=[1]))

    assert exc.value.code == int(ErrorCode.USER_NOT_FOUND)
    assert "负责人不存在" in exc.value.message


# =========================================================================== #
# §2 计数面
# =========================================================================== #
@pytest.mark.asyncio
async def test_missing_item_ids_counted_as_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """`item_ids` 里查不到的 id 逐个计入 `skipped`，其余照常改派。"""
    ctx = _patch(monkeypatch)

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2, 3]))

    assert (out.updated, out.skipped, out.conflicts) == (2, 1, 0)
    assert ctx.items[0].responsible_user_id == TARGET
    assert ctx.items[1].responsible_user_id == TARGET


@pytest.mark.asyncio
async def test_task_missing_counts_as_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务项所属任务已不存在 → 计入 `skipped`（不是 `conflicts`）。"""
    ctx = _patch(monkeypatch)
    ctx.tasks = {}

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert (out.updated, out.skipped, out.conflicts) == (0, 2, 0)
    assert ctx.items[0].responsible_user_id == MEMBER


@pytest.mark.asyncio
async def test_out_of_scope_task_counts_as_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务项在操作者数据范围之外 → 计入 `conflicts`（**不是** 403 整批失败）。"""
    ctx = _patch(monkeypatch)
    ctx.tasks[TASK_ID] = _task(department_id=OTHER_DEPT)

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert (out.updated, out.skipped, out.conflicts) == (0, 0, 2)
    assert ctx.items[0].responsible_user_id == MEMBER


@pytest.mark.parametrize("status", ["submitted", "reviewing", "completed"])
@pytest.mark.asyncio
async def test_submitted_item_never_reassigned(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """★ 2026-09-30 修复的回归网兜：**任何模式**都不许改派已提交/待审核/已完成的任务项。

    原实现只在 `append` 模式跳过，`replace` 模式会把 `completed` 的项改派给他人 ——
    等于把别人已完成的工作与考核归属**静默转移**（`reviewed_by` / `reviewed_at`
    却仍指向原审核人，统计口径一并被污染）。
    """
    ctx = _patch(monkeypatch)
    ctx.items = [_item(1, status=status), _item(2, status=status)]
    ctx.items_by_task[TASK_ID] = list(ctx.items)

    for mode in ("append", "replace"):
        ctx.items[0].responsible_user_id = MEMBER
        out = await _call(_Session(), payload=_payload(item_ids=[1, 2], mode=mode))
        assert (out.updated, out.skipped) == (0, 2), f"mode={mode} 不该动 {status} 项"
        assert ctx.items[0].responsible_user_id == MEMBER


@pytest.mark.asyncio
async def test_same_assignee_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """目标负责人 = 现负责人 → `skipped`（幂等：重复点改派不会重复发通知）。"""
    ctx = _patch(monkeypatch)
    ctx.items = [_item(1, responsible_user_id=TARGET), _item(2)]
    ctx.items_by_task[TASK_ID] = list(ctx.items)

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert (out.updated, out.skipped) == (1, 1)
    assert len(ctx.assigned_notices) == 1  # 只给真被改的那条发


# =========================================================================== #
# §3 改派主路：换人 + 通知 + 审计留痕
# =========================================================================== #
@pytest.mark.asyncio
async def test_reassign_updates_owner_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    """改派 → 换 `responsible_user_id`、通知**新**负责人、审计记「从谁到谁」。"""
    ctx = _patch(monkeypatch)

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert (out.updated, out.skipped, out.conflicts) == (2, 0, 0)
    assert [i.responsible_user_id for i in ctx.items] == [TARGET, TARGET]

    assert len(ctx.assigned_notices) == 2
    first = ctx.assigned_notices[0]
    assert first["assigned_by"] == 1  # principal.user_id
    assert first["assigned_at"] is not None
    assert first["item"].id == 1

    audit = ctx.audits[0]
    assert audit["operation_type"] == OperationType.ASSIGN
    assert audit["target_id"] is None
    assert audit["target_name"] is None
    assert audit["detail"] == {
        "updated": 2,
        "skipped": 0,
        "conflicts": 0,
        "changes": [
            {"item_id": 1, "item_no": 1, "from_user_id": MEMBER, "to_user_id": TARGET},
            {"item_id": 2, "item_no": 2, "from_user_id": MEMBER, "to_user_id": TARGET},
        ],
    }


@pytest.mark.asyncio
async def test_multiple_items_on_one_task_recalc_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """同一任务下改派多条 → 受影响任务按 **`set` 去重**，只重算一次。

    改派是批量动作，一条任务挂几十个任务项是常态；不去重就是几十次全量重算。
    """
    ctx = _patch(monkeypatch)

    out = await _call(_Session(), payload=_payload(item_ids=[1, 2]))

    assert out.updated == 2
    assert ctx.list_items_calls == 1  # `recalculate_task` 只跑了一次
    task = ctx.tasks[TASK_ID]
    assert task.required_count == 2  # 真实重算生效
    assert task.pending_count == 2


@pytest.mark.asyncio
async def test_nothing_changed_still_audits(monkeypatch: pytest.MonkeyPatch) -> None:
    """一条都没动（全 skipped）→ **仍然写审计**：`assign` 动作发生过就要留痕。"""
    ctx = _patch(monkeypatch)
    ctx.items = [_item(1, responsible_user_id=TARGET)]
    ctx.items_by_task[TASK_ID] = list(ctx.items)

    out = await _call(_Session(), payload=_payload(item_ids=[1]))

    assert (out.updated, out.skipped) == (0, 1)
    assert ctx.assigned_notices == []
    assert ctx.list_items_calls == 0  # 无受影响任务 → 不重算
    assert ctx.audits[0]["detail"]["changes"] == []
