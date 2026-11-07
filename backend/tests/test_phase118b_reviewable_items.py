# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service._reviewable_items`（待我审核池可见性）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`_reviewable_items`（`:972-1033`，30 语句，起点 **36.7%**）是「待我审核」的可见性判定：
只返回 **review_grant 审核链真正解析给当前用户**的任务项。核心规则（2026-10-01）：

- 审核权**完全由「审核授权」决定**（与职务/角色/数据范围无关）；
- 学院层级授权 = 整院可见；教研室层级授权 = 本教研室可见；
- 自审仍禁止（`exclude_user_id=principal.user_id`）；
- 单次最多返回 100 条。

本文件按**四段**覆盖：

1. **空池面**：无授权 / 授权但非学院非教研室 / 无候选 → 空列表（早退）。
2. **组织过滤面**：`college_ids` / `room_ids` 各自放行、跨组织跳过。
3. **审核人解析面**：`_reviewers_for_item`（真实跑）用 `resolve_reviewers` 的返回判定命中；
   缓存 `(responsible, college, department)` 去重。
4. **截断面**：`>= 100` 提前 break。

**桩纪律**（交办 §2）：`_reviewers_for_item` 跑**真实实现**，只换
`review_grant_service.active_grants_for_user` / `resolve_reviewers`、
`task_repository.list_reviewable_items` / `get_tasks_by_ids`、
`user_repository.roles_for_users` 这些**边界**。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import DataScope
from app.repositories import task_repository, user_repository
from app.services import review_grant_service, task_service

COLLEGE = 10
DEPARTMENT = 20
OTHER_COLLEGE = 99
OTHER_ROOM = 88
REVIEWER = 1  # 当前登录审核人
MEMBER = 101  # 任务项负责人


# --------------------------------------------------------------------------- #
# 主体 / 实体
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    return Principal(
        user_id=REVIEWER,
        username="admin",
        real_name="审核人",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=False,
    )


def _grant(org_id: int, scope_level: str) -> Any:
    return SimpleNamespace(org_id=org_id, scope_level=scope_level)


def _item(iid: int, *, task_id: int = 1, responsible: int = MEMBER) -> Any:
    return SimpleNamespace(
        id=iid,
        task_id=task_id,
        responsible_user_id=responsible,
    )


def _task(tid: int = 1, *, college: int = COLLEGE, department: int = DEPARTMENT) -> Any:
    return SimpleNamespace(
        id=tid,
        college_id=college,
        department_id=department,
    )


# --------------------------------------------------------------------------- #
# 桩上下文
# --------------------------------------------------------------------------- #
class _Ctx:
    def __init__(self) -> None:
        self.grants: list[Any] = [_grant(COLLEGE, "COLLEGE_ADMIN")]
        self.candidates: list[Any] = [_item(1), _item(2)]
        self.tasks: dict[int, Any] = {1: _task(), 2: _task()}
        self.roles: dict[int, list[Any]] = {MEMBER: [SimpleNamespace(code="TEACHER")]}
        # resolve_reviewers 返回：key = responsible_user_id → 审核人集合
        self.reviewer_map: dict[int, list[int]] = {MEMBER: [REVIEWER]}


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _active_grants(session: Any, *, user_id: int) -> list[Any]:  # noqa: ARG001
        return ctx.grants

    async def _resolve_reviewers(session: Any, **kw: Any) -> list[int]:  # noqa: ARG001
        # 按负责人解析审核人（真实签名由 task_service._reviewers_for_item 传入）
        return list(ctx.reviewer_map.get(int(kw["responsible_user_id"]), []))

    async def _list_reviewable(session: Any, *, exclude_user_id: int, limit: int) -> list[Any]:  # noqa: ARG001
        return ctx.candidates

    async def _get_tasks_by_ids(session: Any, ids: list[int]) -> dict[int, Any]:  # noqa: ARG001
        return {tid: t for tid, t in ctx.tasks.items() if tid in ids}

    async def _roles_for_users(session: Any, user_ids: list[int]) -> dict[int, list[Any]]:  # noqa: ARG001
        return {uid: ctx.roles.get(uid, []) for uid in user_ids}

    monkeypatch.setattr(review_grant_service, "active_grants_for_user", _active_grants)
    monkeypatch.setattr(review_grant_service, "resolve_reviewers", _resolve_reviewers)
    monkeypatch.setattr(task_repository, "list_reviewable_items", _list_reviewable)
    monkeypatch.setattr(task_repository, "get_tasks_by_ids", _get_tasks_by_ids)
    monkeypatch.setattr(user_repository, "roles_for_users", _roles_for_users)
    return ctx


async def _call(principal: Principal | None = None) -> list[Any]:
    # _reviewable_items 只用一个哑 session（全部边界已换桩，session 不被真实调用）
    return await task_service._reviewable_items(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        principal=principal or _principal(),
    )


# =========================================================================== #
# §1 空池早退
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_grants_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    ctx.grants = []

    out = await _call()

    assert out == []


@pytest.mark.asyncio
async def test_grants_without_college_or_room_scope_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """授权存在但不是学院/教研室层级 → 不进入待审池。"""
    ctx = _patch(monkeypatch)
    ctx.grants = [_grant(COLLEGE, "OTHER_SCOPE")]

    out = await _call()

    assert out == []


@pytest.mark.asyncio
async def test_no_candidates_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    ctx.candidates = []

    out = await _call()

    assert out == []


# =========================================================================== #
# §2 组织过滤
# =========================================================================== #
@pytest.mark.asyncio
async def test_college_scope_sees_college_items(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院层级授权：`task.college_id` 命中 `college_ids` → 放行（无论教研室）。"""
    ctx = _patch(monkeypatch)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(1, task_id=1)]
    ctx.tasks = {1: _task(1, college=COLLEGE, department=OTHER_ROOM)}
    ctx.reviewer_map = {MEMBER: [REVIEWER]}

    out = await _call()

    assert [i.id for i in out] == [1]


@pytest.mark.asyncio
async def test_room_scope_sees_room_items(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研室层级授权：`task.department_id` 命中 `room_ids` → 放行。"""
    ctx = _patch(monkeypatch)
    ctx.grants = [_grant(DEPARTMENT, "ROOM_TEACHER")]
    ctx.candidates = [_item(1, task_id=1)]
    ctx.tasks = {1: _task(1, college=OTHER_COLLEGE, department=DEPARTMENT)}
    ctx.reviewer_map = {MEMBER: [REVIEWER]}

    out = await _call()

    assert [i.id for i in out] == [1]


@pytest.mark.asyncio
async def test_item_outside_granted_orgs_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务项学院不在 college_ids 且教研室不在 room_ids → 跳过（不进入待审池）。"""
    ctx = _patch(monkeypatch)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(1, task_id=1)]
    ctx.tasks = {1: _task(1, college=OTHER_COLLEGE, department=OTHER_ROOM)}

    out = await _call()

    assert out == []


# =========================================================================== #
# §3 审核人解析与缓存
# =========================================================================== #
@pytest.mark.asyncio
async def test_resolver_miss_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务项在授权组织内，但 `resolve_reviewers` 没把当前用户解析成审核人 → 跳过。"""
    ctx = _patch(monkeypatch)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(1, task_id=1)]
    ctx.tasks = {1: _task()}
    ctx.reviewer_map = {MEMBER: [999]}  # 解析给的是别人

    out = await _call()

    assert out == []


@pytest.mark.asyncio
async def test_task_missing_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """候选任务项的所属任务已不存在 → 跳过（不崩）。"""
    ctx = _patch(monkeypatch)
    ctx.candidates = [_item(1, task_id=1)]
    ctx.tasks = {}  # 查无此任务

    out = await _call()

    assert out == []


@pytest.mark.asyncio
async def test_reviewer_cache_dedup_by_org_and_responsible(monkeypatch: pytest.MonkeyPatch) -> None:
    """缓存键 = (responsible, college, department)：同负责人同组织不重复解析。

    用计数器断言 `resolve_reviewers` 只被调 **1** 次（两条候选同负责人同组织）。
    """
    ctx = _patch(monkeypatch)
    calls: list[int] = []

    async def _resolve_reviewers(session: Any, **kw: Any) -> list[int]:  # noqa: ARG001
        calls.append(int(kw["responsible_user_id"]))
        return [REVIEWER]

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", _resolve_reviewers)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(1, task_id=1), _item(2, task_id=2)]
    ctx.tasks = {1: _task(), 2: _task()}

    out = await _call()

    assert [i.id for i in out] == [1, 2]
    assert len(calls) == 1  # 两条候选同负责人同组织 → 缓存命中，只解析一次


@pytest.mark.asyncio
async def test_different_org_reparses(monkeypatch: pytest.MonkeyPatch) -> None:
    """不同组织（即使同负责人）→ 缓存键不同 → 重新解析。"""
    ctx = _patch(monkeypatch)
    calls: list[tuple[int, int]] = []

    async def _resolve_reviewers(session: Any, **kw: Any) -> list[int]:  # noqa: ARG001
        calls.append((int(kw["responsible_user_id"]), int(kw["college_id"])))
        return [REVIEWER]

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", _resolve_reviewers)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN"), _grant(OTHER_COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(1, task_id=1), _item(2, task_id=2)]
    ctx.tasks = {
        1: _task(1, college=COLLEGE),
        2: _task(2, college=OTHER_COLLEGE),
    }

    out = await _call()

    assert [i.id for i in out] == [1, 2]
    assert len(calls) == 2  # 不同组织 → 两次解析


# =========================================================================== #
# §4 截断
# =========================================================================== #
@pytest.mark.asyncio
async def test_caps_at_100(monkeypatch: pytest.MonkeyPatch) -> None:
    """单次最多返回 100 条：命中满 100 立即 break，不再解析后面的候选。

    每个候选用**不同负责人**（缓存键不同），保证每条都触发一次解析，
    从而验证「满 100 即停」——第 101 条不会进 `resolve_reviewers`。
    """
    ctx = _patch(monkeypatch)
    calls: list[int] = []

    async def _resolve_reviewers(session: Any, **kw: Any) -> list[int]:  # noqa: ARG001
        calls.append(int(kw["responsible_user_id"]))
        return [REVIEWER]

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", _resolve_reviewers)
    ctx.grants = [_grant(COLLEGE, "COLLEGE_ADMIN")]
    ctx.candidates = [_item(i, task_id=i, responsible=1000 + i) for i in range(1, 200)]
    ctx.tasks = {i: _task(i) for i in range(1, 200)}
    # 每个负责人都有角色（roles_map 由桩按 user_ids 返回空也 OK，此处不依赖）

    out = await _call()

    assert len(out) == 100
    assert len(calls) == 100  # 满 100 即停，不解析第 101 条
