# -*- coding: utf-8 -*-
"""Phase 163A + 165C：**彻底移除「复活」**，旧账只读，判重只认 scope × 档案状态。

为什么单独一批（用户 2026-10-19 裁决，Phase 163 的追加项）
----------------------------------------------------------
撤销已改成**整档物理删除**（Phase 163）。而「复活」分支会把旧行改回 active、把旧材料
拉回 pending 并清掉 `archive_id / submitted_at / reviewed_at / form_instance_id` ——

- 对**终态**材料（`finalized / archived / completed`）而言，这等于把已归档的产物
  从旧档案上摘走，旧档案变空壳；
- 对**已撤销**配置而言，撤销刚删掉的东西会被下一次下发「填回来」，删除动作形同虚设。

所以两条通道（学院/任务下发 `create_assignments`、教师自建 `create_self_assignments`）
统一成：**旧账只读，想要新周期就新建**。

Phase 165C 之后的判据（本文件 §1–§3 就按它断言）
------------------------------------------------
判重不再看 `assignment.status`，而是走统一入口
`find_blocking_maintenance_scope()` + `is_blocking()` / `is_healthy_in_progress()`：

| scope 命中 | 结果 |
|---|---|
| 档案 `draft/submitted/reviewing/rejected` | `blocked`（坏账 / 已在路上） |
| 档案 `draft` + 材料 `pending/draft/rejected` | `skipped`（正常在办，真幂等） |
| 配置 `cancelled` 但档案还开着 | `blocked`（历史坏账，不是「正常在办」） |
| 档案 `archived/void` + 材料没做完 | `blocked`（异常组合，先修复） |
| 档案 `archived/void` + 材料已结束 | 放行 → 新建（新周期） |
| 档案已软删 | 放行 → 新建 |
| 有配置没建档（`archive_id is None`）+ 材料在办 | `skipped` |
| 无任何命中 | 放行 → 新建 |

§1–§3 把 scope 查询桩成「给定 hit」，只测 `create_assignments` 自己的行为；
查询本身（SQL / 优先级）由 `test_phase165_scope_dedupe.py` 与 165B 的用例覆盖。

⚠️ 学院任务通道的已知限制：`uq_maintenance_assignment (department_task_id, user_id, form_id)`
是普通唯一索引，三列都非空时插不进第二行；按裁决**不用** `department_task_id=NULL` 绕过
（那会让新配置脱离学院任务），也不改旧行 —— 记 `blocked` 并给出原因。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import DataScope, DepartmentType
from app.models.form import ArchiveForm
from app.repositories import organization_repository
from app.services import maintenance_chain_service as mcs
from app.services.maintenance_dedupe import (
    REASON_CLOSED_BUT_UNFINISHED,
    REASON_OPEN_ARCHIVE,
    MaintenanceScopeHit,
)

COLLEGE = 1
DEPARTMENT = 3
USER_A = 50
USER_B = 51
TASK_ID = 9001
DEADLINE = dt.date(2027, 1, 20)


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="admin",
        real_name="管理员",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset(),
        data_scope=DataScope.COLLEGE,
        is_super=False,
    )


def _payload(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "department_task_id": None,
        "target_department_id": DEPARTMENT,
        "form_id": 11,
        "entry_id": None,
        "deadline": DEADLINE,
        "year": 2026,
        "term": 0,
        "form_version_id": None,
        "copies": 1,
        "required": True,
        "effective_from": None,
        "effective_to": None,
        "user_ids": [USER_A],
        "remark": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _room() -> SimpleNamespace:
    return SimpleNamespace(
        id=DEPARTMENT,
        parent_id=COLLEGE,
        type=DepartmentType.ROOM,
        deleted_at=None,
        name=f"教研室{DEPARTMENT}",
    )


def _assignment(status: str = "active") -> SimpleNamespace:
    """旧配置：**带全字段**，用例据此断言它一个都没被改。"""
    return SimpleNamespace(
        id=900,
        status=status,
        user_id=USER_A,
        year=2024,
        term=2,
        copies=3,
        required=False,
        deadline=dt.date(2025, 1, 1),
        effective_from=dt.date(2024, 9, 1),
        effective_to=dt.date(2025, 7, 1),
        created_by=7,
        remark="旧说明",
        form_version_id=31,
        entry_id=44,
    )


def _item(status: str) -> SimpleNamespace:
    """旧材料：同样带全字段，用来钉「旧 item 只读」。"""
    return SimpleNamespace(
        id=800,
        status=status,
        archive_id=555,
        form_instance_id=77,
        submitted_at=dt.datetime(2026, 5, 1, tzinfo=dt.UTC),
        reviewed_at=dt.datetime(2026, 5, 2, tzinfo=dt.UTC),
        reject_reason="旧原因",
        deadline=dt.date(2026, 1, 1),
        year=2024,
        term=2,
        college_id=9,
        department_id=9,
    )


def _hit(
    *,
    archive_id: int | None = 555,
    archive_status: str | None = "draft",
    item_status: str | None = "draft",
    deleted: bool = False,
    assignment_status: str | None = "active",
) -> MaintenanceScopeHit:
    return MaintenanceScopeHit(
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no="M-2026-0001" if archive_id is not None else None,
        item_id=800,
        item_status=item_status,
        deadline=dt.date(2026, 12, 31),
        deleted=deleted,
        assignment_status=assignment_status,
    )


class _Session:
    def __init__(self, *, get_map: dict[Any, Any], scalar_queue: list[Any]) -> None:
        self._get = dict(get_map)
        self._scalar = list(scalar_queue)
        self.flushed = 0
        self.deleted: list[Any] = []

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar.pop(0) if self._scalar else None

    async def flush(self) -> None:
        self.flushed += 1

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


class _Probe:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.dept_task: Any = None
        self.scope_calls: list[dict[str, Any]] = []


def _patch(
    monkeypatch: pytest.MonkeyPatch, *, hits: list[MaintenanceScopeHit | None] | None = None
) -> _Probe:
    """打桩：仓库写入 + 建档 + 审计 + **scope 查询**。

    `hits` 按调用顺序依次返回（用完则一直返回 `None` = 放行）。
    """
    probe = _Probe()
    queue: list[MaintenanceScopeHit | None] = list(hits or [])

    async def fake_dept_task(_session: Any, _task_id: int) -> Any:
        return probe.dept_task

    async def fake_org_get(_session: Any, _department_id: int) -> Any:
        return _room()

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        probe.calls.append({"fn": "assignment_create", **kw})
        return SimpleNamespace(id=901)

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        probe.calls.append({"fn": "item_create", **kw})
        return SimpleNamespace(id=801, status=kw.get("status"), archive_id=None)

    async def fake_scope(_session: Any, **kw: Any) -> Any:
        probe.scope_calls.append(kw)
        return queue.pop(0) if queue else None

    def fake_queue_event(_session: Any, **kw: Any) -> None:
        probe.events.append(kw)

    monkeypatch.setattr(mcs.repo, "dept_task_get", fake_dept_task)
    monkeypatch.setattr(organization_repository, "get_by_id", fake_org_get)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs, "find_blocking_maintenance_scope", fake_scope)
    monkeypatch.setattr(mcs, "queue_event", fake_queue_event)
    return probe


async def _call(session: _Session, *, payload: Any) -> Any:
    return await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        payload=payload,
    )


def _session(assignment: Any = None, item: Any = None) -> _Session:
    queue = [x for x in (assignment, item) if x is not None]
    if assignment is None:
        queue = [None]
    return _Session(
        get_map={(ArchiveForm, 11): SimpleNamespace(id=11, name="表11")},
        scalar_queue=queue,
    )


def _snapshot(assignment: Any, item: Any) -> tuple[Any, ...]:
    """旧配置 + 旧材料的**全部**字段快照（用于「一个都没动」断言）。"""
    return (
        assignment.status,
        assignment.year,
        assignment.term,
        assignment.copies,
        assignment.required,
        assignment.deadline,
        assignment.effective_from,
        assignment.effective_to,
        assignment.created_by,
        assignment.remark,
        assignment.form_version_id,
        assignment.entry_id,
        item.status,
        item.archive_id,
        item.form_instance_id,
        item.submitted_at,
        item.reviewed_at,
        item.reject_reason,
        item.deadline,
        item.year,
        item.term,
        item.college_id,
        item.department_id,
    )


# =========================================================================== #
# §1 scope 挡住的三种情形 → blocked，且旧账一个字段都不动
# =========================================================================== #
@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["finalized", "archived", "completed"])
async def test_terminal_item_with_open_archive_is_blocked(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """档案还开着 + 材料已终态 → `blocked`（不是 skipped：这单不是「正常在办」）。"""
    probe = _patch(monkeypatch, hits=[_hit(archive_status="draft", item_status=status)])
    existing, old_item = _assignment("active"), _item(status)
    session = _session(existing, old_item)
    before = _snapshot(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["created"] == 0
    assert result["revived"] == 0
    assert result["skipped"] == 0
    assert result["blocked"] == 1
    assert result["items"] == []
    detail = result["blocked_details"][0]
    assert detail["user_id"] == USER_A
    assert detail["form_id"] == 11
    assert detail["reason"] == REASON_OPEN_ARCHIVE
    assert detail["archive_status"] == "draft"
    assert detail["deadline"] == "2026-12-31"
    # 零写入：既有 assignment 与 item 一个字段都没变，也没有新建
    assert _snapshot(existing, old_item) == before
    assert probe.calls == []


@pytest.mark.asyncio
async def test_cancelled_assignment_with_open_archive_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配置已撤销但档案还在 `draft` → **blocked**，不是 skipped（历史坏账）。

    这条钉的是「不以 assignment.status 判放行」：只看配置行会以为没人管了，
    实际上档案还开在那儿，再配一份会变成两条同表待办。
    """
    probe = _patch(
        monkeypatch,
        hits=[_hit(archive_status="draft", item_status="draft", assignment_status="cancelled")],
    )
    existing, old_item = _assignment("cancelled"), _item("draft")
    session = _session(existing, old_item)
    before = _snapshot(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["blocked"] == 1
    assert result["skipped"] == 0
    assert result["created"] == 0
    assert _snapshot(existing, old_item) == before
    assert probe.calls == []


@pytest.mark.asyncio
async def test_archived_archive_with_unfinished_item_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """档案已归档但材料还没做完（异常组合）→ blocked，不放过去造两条待办。"""
    probe = _patch(
        monkeypatch, hits=[_hit(archive_status="archived", item_status="draft")]
    )
    existing, old_item = _assignment("active"), _item("draft")
    session = _session(existing, old_item)
    before = _snapshot(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["blocked"] == 1
    assert result["blocked_details"][0]["reason"] == REASON_CLOSED_BUT_UNFINISHED
    assert result["created"] == 0
    assert _snapshot(existing, old_item) == before
    assert probe.calls == []


# =========================================================================== #
# §2 放行 / skipped / 自愈
# =========================================================================== #
@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "draft", "rejected"])
async def test_live_item_still_skipped(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """档案 draft + 材料在办 → 正常在办 → `skipped`（真幂等）。"""
    probe = _patch(monkeypatch, hits=[_hit(archive_status="draft", item_status=status)])
    existing, old_item = _assignment("active"), _item(status)
    session = _session(existing, old_item)
    before = _snapshot(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["skipped"] == 1
    assert result["created"] == 0
    assert result["blocked"] == 0
    assert _snapshot(existing, old_item) == before
    assert probe.calls == []


@pytest.mark.asyncio
async def test_unbuilt_config_with_live_item_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有配置还没建档（`archive_id is None`）+ 材料在办 → 也算正常在办。"""
    probe = _patch(
        monkeypatch, hits=[_hit(archive_id=None, archive_status=None, item_status="pending")]
    )
    existing, old_item = _assignment("active"), _item("pending")
    session = _session(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["skipped"] == 1
    assert result["blocked"] == 0
    assert result["created"] == 0
    assert probe.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["archived", "void"])
async def test_closed_archive_opens_new_cycle(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """档案已归档 / 已作废 + 材料已结束 → **放行**，新建配置 + 材料（新周期）。"""
    probe = _patch(
        monkeypatch, hits=[_hit(archive_status=status, item_status="finalized")]
    )
    existing, old_item = _assignment("active"), _item("finalized")
    session = _session(existing, old_item)
    before = _snapshot(existing, old_item)

    result = await _call(session, payload=_payload())

    assert result["created"] == 1
    assert result["blocked"] == 0
    assert result["skipped"] == 0
    assert [c["fn"] for c in probe.calls] == ["assignment_create", "item_create"]
    # 旧账只读：一个字段都没动，也没有第二个 assignment 被「复用」
    assert _snapshot(existing, old_item) == before
    assert probe.calls[0]["user_id"] == USER_A
    assert probe.calls[0]["status"] == "active"


@pytest.mark.asyncio
async def test_soft_deleted_archive_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """档案已软删 → 纯函数放行，照样新建（那份档案不算数了）。"""
    probe = _patch(
        monkeypatch, hits=[_hit(archive_status="archived", item_status="finalized", deleted=True)]
    )
    session = _session(_assignment("active"), _item("finalized"))

    result = await _call(session, payload=_payload())

    assert result["created"] == 1
    assert result["blocked"] == 0
    assert [c["fn"] for c in probe.calls] == ["assignment_create", "item_create"]


@pytest.mark.asyncio
async def test_missing_item_is_repaired_not_revived(monkeypatch: pytest.MonkeyPatch) -> None:
    """`active` 但没有材料行 → Phase 98 §2 自愈：只补一条 pending，算 `repaired`。

    Phase 165H：自愈挪到 scope 判重**之后** —— 先确认「这个 scope 没有别的档案挡着」，
    再补材料。所以这里既要求 `repaired == 1`，也要求判重**真的被问过一次**。
    """
    probe = _patch(monkeypatch)
    existing = _assignment("active")
    session = _session(existing)
    before = _snapshot(existing, _item("draft"))[:12]

    result = await _call(session, payload=_payload())

    assert result["repaired"] == 1
    assert result["revived"] == 0
    assert result["created"] == 0
    assert result["skipped"] == 0
    assert result["blocked"] == 0
    # 只补 item，不新建 assignment
    assert [c["fn"] for c in probe.calls] == ["item_create"]
    assert probe.calls[0]["assignment_id"] == existing.id
    assert probe.calls[0]["status"] == "pending"
    # 自愈**之前**必须已经问过 scope（放行了才补），且只问一次
    assert len(probe.scope_calls) == 1
    assert probe.scope_calls[0]["teacher_id"] == USER_A
    # 旧配置一个字段都没改（自愈不该顺手把配置改成这次 payload 的值）
    assert _snapshot(existing, _item("draft"))[:12] == before


# =========================================================================== #
# §3 批量：blocked 与 created 各自计数，互不影响
# =========================================================================== #
@pytest.mark.asyncio
async def test_batch_mixes_blocked_and_created(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(
        monkeypatch,
        hits=[
            # 第 1 个用户：档案还开着 → blocked
            _hit(archive_status="draft", item_status="archived"),
            # 第 2 个用户：上一轮已归档 → 放行
            _hit(archive_status="archived", item_status="finalized"),
        ],
    )
    existing_a, item_a = _assignment("active"), _item("archived")
    session = _Session(
        get_map={(ArchiveForm, 11): SimpleNamespace(id=11, name="表11")},
        scalar_queue=[existing_a, item_a, None],
    )

    result = await _call(session, payload=_payload(user_ids=[USER_A, USER_B]))

    assert result["blocked"] == 1
    assert result["blocked_details"][0]["user_id"] == USER_A
    assert result["created"] == 1
    assert len(result["items"]) == 1
    # 只为第二个人建了 assignment + item
    assert [c["fn"] for c in probe.calls] == ["assignment_create", "item_create"]
    assert probe.calls[0]["user_id"] == USER_B


# =========================================================================== #
# §4 源码守卫：两条通道里都不许再出现「复活」的写法；判重只认一个入口
# =========================================================================== #
def test_no_revive_left_in_either_channel() -> None:
    """任何一条通道都不许再把旧行「重新激活」。

    钉的是**写法**，不是行为 —— 行为可以靠桩蒙过去，写法改不回去。
    """
    forbidden = (
        "self_revive",  # 审计动作名（复活分支的指纹）
        'existing.status = "active"',  # 把已撤销的配置改回 active
        'existing_item.status = "pending"',  # 把终态材料拉回待维护
        "existing_item.archive_id = None",  # 把材料从已归档档案上摘走
        "revived_ids",  # 复活的计数器
    )
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        for pattern in forbidden:
            assert pattern not in src, f"{fn.__name__} 仍含复活写法：{pattern}"


def test_both_channels_report_revived_zero() -> None:
    """返回值保留 `revived` 字段（老前端读得到），但恒为 0。"""
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        assert '"revived": 0' in src, fn.__name__


def test_both_channels_use_the_one_dedupe_entry() -> None:
    """两条通道都必须走同一个判重入口 —— 各写一套迟早就漂。"""
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        assert "find_blocking_maintenance_scope(" in src, fn.__name__
        assert "is_blocking(" in src, fn.__name__
        assert "is_healthy_in_progress(" in src, fn.__name__


def test_hit_is_not_none_is_never_used_as_blocking() -> None:
    """`hit is not None` ≠ 拦住（命中一条已归档档案是放行）→ 一律走 `is_blocking`。"""
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        assert "if hit:" not in src, fn.__name__
        assert "if hit is not None:" not in src, fn.__name__


def test_lock_happens_before_scope_check() -> None:
    """advisory lock 必须在查 scope **之前** —— 否则两个请求可以同时读到「没有档案」。

    锁在 `create_assignments` 里是显式调的；`create_self_assignments` 同样。
    """
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        lock_at = src.find("_lock_maintenance_scope(")
        scope_at = src.find("find_blocking_maintenance_scope(")
        assert lock_at > -1, fn.__name__
        assert scope_at > -1, fn.__name__
        assert lock_at < scope_at, f"{fn.__name__}: 加锁必须在判重之前"
