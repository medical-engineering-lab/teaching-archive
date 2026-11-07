# -*- coding: utf-8 -*-
"""Phase 118 · 覆盖率补测：`maintenance_chain_service.create_assignments`（批量建维护项）。

**只加测试，不改实现**（见 `docs/phase118-backend-coverage-closure.md` §4）。

`create_assignments`（`:573-794`，约 107 条语句）是**最老也最绕**的一条写路径：它同时承载
三种组织口径（学院任务 / 无任务直配指定教研室 / 无任务直配**按人推导**教研室）、
表格与词条的四道校验、截止日期兜底，以及一段**幂等复活**逻辑。这段复活逻辑是 2026-10-05
的修复重点：

- 同一 `(任务, 教师, 表)` 受 `uq_maintenance_assignment` 唯一约束 —— 撤销 / 归档后
  **不能再插新行**；旧实现直接静默跳过 → 「提示配置成功、教师却没有档案」。
- 现在：命中已有行就**复用并重新激活**，把维护项重置为 `pending`（`revived`）；
  只有当「配置已 active **且** 维护项本就待维护」时才计 `skipped`（真幂等）。

桩法：`_Session`（`get` 按 (模型, 主键)、`scalar` 按队列）+ `repo.dept_task_get` /
`repo.entry_get` / `organization_repository.get_by_id` / `repo.assignment_create` /
`repo.item_create` / `_deadline_default` / `queue_event` 全部换记账桩 → 零 DB。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, DepartmentType
from app.models.form import ArchiveForm
from app.models.user import User as SysUser
from app.repositories import organization_repository
from app.repositories import maintenance_repository as repo_mod
from app.services import maintenance_dedupe as dedupe
from app.services import maintenance_chain_service as mcs

COLLEGE = 1
DEPARTMENT = 3
OTHER_ROOM = 4
USER_A = 50
USER_B = 51
DEADLINE = dt.date(2027, 1, 20)
DEFAULT_DEADLINE = dt.date(2027, 6, 30)
TASK_ID = 9001


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    *,
    user_id: int = 1,
    college_id: int | None = COLLEGE,
    department_id: int | None = None,
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(),
        data_scope=DataScope.ALL if is_super else DataScope.COLLEGE,
        is_super=is_super,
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


def _form(form_id: int = 11) -> SimpleNamespace:
    return SimpleNamespace(id=form_id, name=f"表{form_id}")


def _entry(
    *,
    form_id: int = 11,
    active: bool = True,
    allow_online_fill: bool = True,
    allow_attachment: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=77,
        form_id=form_id,
        active=active,
        allow_online_fill=allow_online_fill,
        allow_attachment=allow_attachment,
    )


def _room(department_id: int = DEPARTMENT, *, parent_id: int | None = COLLEGE) -> SimpleNamespace:
    return SimpleNamespace(
        id=department_id,
        parent_id=parent_id,
        type=DepartmentType.ROOM,
        deleted_at=None,
        name=f"教研室{department_id}",
    )


def _sys_user(
    user_id: int = USER_A,
    *,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        college_id=college_id,
        department_id=department_id,
        deleted_at=None,
        real_name=f"教师{user_id}",
        username=f"t{user_id}",
    )


def _assignment(assignment_id: int = 900, status: str = "active") -> SimpleNamespace:
    """旧配置桩：字段取「与本次 payload 明显不同」的值，便于断言「一个都没被改」。"""
    return SimpleNamespace(
        id=assignment_id,
        status=status,
        user_id=USER_A,
        year=2020,
        term=2,
        copies=3,
        required=False,
    )


def _item(item_id: int = 800, status: str = "pending") -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id,
        status=status,
        archive_id=1,
        form_instance_id=5,
        submitted_at=dt.datetime(2026, 5, 1),
        reviewed_at=dt.datetime(2026, 5, 2),
        reject_reason="旧原因",
        deadline=dt.date(2026, 1, 1),
        year=2020,
        term=2,
        college_id=9,
        department_id=9,
    )


class _Session:
    def __init__(
        self,
        *,
        get_map: dict[tuple[Any, int], Any] | None = None,
        scalar_queue: list[Any] | None = None,
    ) -> None:
        self._get = dict(get_map or {})
        self._scalar = list(scalar_queue or [])
        self.added: list[Any] = []
        self.flushed = 0

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar.pop(0) if self._scalar else None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


class _Probe:
    def __init__(self) -> None:
        self.dept_task: Any = None
        self.entry: Any = None
        # 缺省给一个合法教研室：绝大多数用例的靶点是 form / entry / 幂等，
        # 不该被「目标教研室」这道前置门挡掉；需要它缺失的用例自行置 None。
        self.org_target: Any = _room()
        self.repo_calls: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.deadline_calls: list[tuple[int, int]] = []
        #: Phase 165B：`repo.list_scope_candidates()` 返回什么，按 teacher_id 分组。
        #: 判重（skipped / blocked）现在由它决定，不再由 `assignment_find_self` 决定。
        self.scope_rows: dict[int, list[Any]] = {}


def _patch(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe = _Probe()

    async def fake_dept_task(_session: Any, _task_id: int) -> Any:
        return probe.dept_task

    async def fake_entry(_session: Any, _entry_id: int) -> Any:
        return probe.entry

    async def fake_org_get(_session: Any, _department_id: int) -> Any:
        return probe.org_target

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        probe.repo_calls.append({"fn": "assignment_create", **kw})
        return _assignment(900)

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        probe.repo_calls.append({"fn": "item_create", **kw})
        return _item(801)

    async def fake_deadline_default(_session: Any, year: int, term: int) -> Any:
        probe.deadline_calls.append((int(year), int(term)))
        return DEFAULT_DEADLINE

    def fake_queue_event(_session: Any, **kw: Any) -> None:
        probe.events.append(kw)

    async def fake_scope(_session: Any, *, teacher_id: int, **_kw: Any) -> list[Any]:
        return list(probe.scope_rows.get(int(teacher_id), []))

    monkeypatch.setattr(mcs.repo, "dept_task_get", fake_dept_task)
    monkeypatch.setattr(mcs.repo, "entry_get", fake_entry)
    monkeypatch.setattr(organization_repository, "get_by_id", fake_org_get)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs, "_deadline_default", fake_deadline_default)
    monkeypatch.setattr(mcs, "queue_event", fake_queue_event)
    monkeypatch.setattr(mcs.repo, "list_scope_candidates", fake_scope)
    return probe


def _scope_row(
    *,
    archive_id: int | None,
    archive_status: str | None,
    item_status: str,
    assignment_status: str = "active",
) -> Any:
    """`repo.list_scope_candidates()` 的一行。"""
    return repo_mod.ScopeCandidate(
        item_id=800,
        item_status=item_status,
        deadline=None,
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no=None,
        archive_deleted=False,
        assignment_status=assignment_status,
    )


async def _call(
    session: _Session, *, payload: Any, principal: Principal | None = None
) -> Any:
    return await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        payload=payload,
    )


# =========================================================================== #
# §1 学院任务通道（`department_task_id`）
# =========================================================================== #
@pytest.mark.asyncio
async def test_task_not_found_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch)
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(department_task_id=TASK_ID))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "教研室任务不存在" in exc.value.message


@pytest.mark.asyncio
async def test_task_other_department_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研室管理员不能拿**别的教研室**的任务来配置（后端强制）。"""
    probe = _patch(monkeypatch)
    probe.dept_task = SimpleNamespace(
        id=TASK_ID, college_id=COLLEGE, department_id=9, status="accepted"
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(department_task_id=TASK_ID),
            principal=_principal(department_id=DEPARTMENT),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能为本教研室配置维护项" in exc.value.message


@pytest.mark.asyncio
async def test_task_not_accepted_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院任务还是 pending（没被教研室接收）→ 400。"""
    probe = _patch(monkeypatch)
    probe.dept_task = SimpleNamespace(
        id=TASK_ID, college_id=COLLEGE, department_id=DEPARTMENT, status="pending"
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(department_task_id=TASK_ID),
            principal=_principal(department_id=DEPARTMENT),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "尚未接收" in exc.value.message


@pytest.mark.asyncio
async def test_task_channel_builds_item_with_task_org(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """任务通道：组织范围取自**任务**（college/department），不看 payload。"""
    probe = _patch(monkeypatch)
    probe.dept_task = SimpleNamespace(
        id=TASK_ID, college_id=COLLEGE, department_id=OTHER_ROOM, status="accepted"
    )
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    out = await _call(
        session,
        payload=_payload(department_task_id=TASK_ID),
        principal=_principal(department_id=OTHER_ROOM),
    )

    assert out == {
        "created": 1,
        "revived": 0,
        "repaired": 0,
        "skipped": 0,
        "blocked": 0,
        "blocked_details": [],
        "items": [801],
    }
    assign = probe.repo_calls[0]
    assert assign["fn"] == "assignment_create"
    assert assign["department_task_id"] == TASK_ID
    item = probe.repo_calls[1]
    assert item["fn"] == "item_create"
    assert item["college_id"] == COLLEGE
    assert item["department_id"] == OTHER_ROOM
    assert item["form_id"] == 11
    assert item["deadline"] == DEADLINE
    # 建完要推项目中心刷新信号
    assert probe.events[0]["action"] == "created"
    assert probe.events[0]["entity"] == "maintenance_item"


@pytest.mark.asyncio
async def test_task_channel_requires_owning_department(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**契约**：任务通道只有「该教研室的管理员」能走。

    学院管理员 `department_id is None` → `None != task.department_id` → 403，
    不是漏判而是设计：学院下发任务、教研室自行配置（学院不越位替教研室配人）。
    """
    probe = _patch(monkeypatch)
    probe.dept_task = SimpleNamespace(
        id=TASK_ID, college_id=COLLEGE, department_id=DEPARTMENT, status="accepted"
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(department_task_id=TASK_ID),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能为本教研室配置维护项" in exc.value.message


# =========================================================================== #
# §2 无任务直配：指定教研室
# =========================================================================== #
@pytest.mark.asyncio
async def test_target_department_missing_400(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(monkeypatch)
    probe.org_target = None
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "目标教研室不存在" in exc.value.message


@pytest.mark.asyncio
async def test_target_department_soft_deleted_400(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(monkeypatch)
    target = _room()
    target.deleted_at = dt.datetime(2026, 1, 1)
    probe.org_target = target
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_target_not_a_room_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """只能配到**教研室**（配到学院 → 400）。"""
    probe = _patch(monkeypatch)
    probe.org_target = SimpleNamespace(
        id=COLLEGE, parent_id=None, type=DepartmentType.COLLEGE, deleted_at=None, name="学院"
    )
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "只能配置到教研室" in exc.value.message


@pytest.mark.asyncio
async def test_college_admin_cross_college_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院管理员只能配**本院下**的教研室（`target.parent_id` 必须是自己）。"""
    probe = _patch(monkeypatch)
    probe.org_target = _room(parent_id=9)
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能配置本院下的教研室" in exc.value.message


@pytest.mark.asyncio
async def test_department_admin_other_room_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研室管理员只能配**本室**（同级 / 上级一律 403）。"""
    probe = _patch(monkeypatch)
    probe.org_target = _room(OTHER_ROOM, parent_id=COLLEGE)
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(target_department_id=OTHER_ROOM),
            principal=_principal(college_id=COLLEGE, department_id=DEPARTMENT),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能配置本教研室的教师" in exc.value.message


@pytest.mark.asyncio
async def test_explicit_room_uses_its_parent_as_college(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = _patch(monkeypatch)
    probe.org_target = _room(DEPARTMENT, parent_id=COLLEGE)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    await _call(session, payload=_payload())

    item = probe.repo_calls[1]
    assert item["college_id"] == COLLEGE  # 取自 target.parent_id
    assert item["department_id"] == DEPARTMENT


# =========================================================================== #
# §3 无任务直配：按人推导教研室（学院端不选教研室）
# =========================================================================== #
@pytest.mark.asyncio
async def test_derive_user_not_found_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(target_department_id=0),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "人员 50 不存在" in exc.value.message


@pytest.mark.asyncio
async def test_derive_user_without_department_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """人没有教研室归属 → 400，且文案带姓名（不能静默配成 0）。"""
    _patch(monkeypatch)
    session = _Session(
        get_map={(ArchiveForm, 11): _form(), (SysUser, USER_A): _sys_user(department_id=None)}
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(target_department_id=0),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "教师50" in exc.value.message
    assert "没有教研室归属" in exc.value.message


@pytest.mark.asyncio
async def test_derive_user_other_college_403(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch)
    session = _Session(
        get_map={(ArchiveForm, 11): _form(), (SysUser, USER_A): _sys_user(college_id=9)}
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(target_department_id=0),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能配置本院的人员" in exc.value.message


@pytest.mark.asyncio
async def test_derive_success_uses_user_org(monkeypatch: pytest.MonkeyPatch) -> None:
    """逐人推导：维护项落在**该人自己**的教研室 / 学院上。"""
    probe = _patch(monkeypatch)
    session = _Session(
        get_map={
            (ArchiveForm, 11): _form(),
            (SysUser, USER_A): _sys_user(college_id=COLLEGE, department_id=OTHER_ROOM),
        }
    )
    out = await _call(
        session,
        payload=_payload(target_department_id=0),
        principal=_principal(college_id=COLLEGE, department_id=None),
    )

    assert out["created"] == 1
    item = probe.repo_calls[1]
    assert item["department_id"] == OTHER_ROOM
    assert item["college_id"] == COLLEGE
    assert item["user_id"] == USER_A


# =========================================================================== #
# §4 表格 / 词条校验（Phase 49 / 30）
# =========================================================================== #
@pytest.mark.asyncio
async def test_form_not_found_400(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch)
    session = _Session(get_map={(ArchiveForm, 11): None})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "维护的表不存在" in exc.value.message


@pytest.mark.asyncio
async def test_entry_without_form_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅附件维护不挂词条。"""
    _patch(monkeypatch)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(form_id=None, entry_id=77))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "仅附件维护不挂词条" in exc.value.message


@pytest.mark.asyncio
async def test_entry_form_mismatch_400(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(monkeypatch)
    probe.entry = _entry(form_id=99)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(entry_id=77))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "词条与表不匹配" in exc.value.message


@pytest.mark.asyncio
async def test_entry_missing_400(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch)  # probe.entry 缺省 None
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(entry_id=77))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "词条与表不匹配" in exc.value.message


@pytest.mark.asyncio
async def test_entry_inactive_400(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _patch(monkeypatch)
    probe.entry = _entry(active=False)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(entry_id=77))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "词条已停用" in exc.value.message


@pytest.mark.asyncio
async def test_entry_not_open_for_teacher_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """既不开在线填报也不开附件 → 教师无从维护，400。"""
    probe = _patch(monkeypatch)
    probe.entry = _entry(allow_online_fill=False, allow_attachment=False)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(entry_id=77))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "无法维护" in exc.value.message


@pytest.mark.asyncio
async def test_attachment_only_item_has_no_form(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 49：不选表 = 仅附件维护项（`form_id` 为 None）。"""
    probe = _patch(monkeypatch)
    session = _Session()
    out = await _call(session, payload=_payload(form_id=None))

    assert out["created"] == 1
    assign = probe.repo_calls[0]
    assert assign["form_id"] is None
    item = probe.repo_calls[1]
    assert item["form_id"] is None


# =========================================================================== #
# §5 幂等 / 复用复活 / 新建
# =========================================================================== #
@pytest.mark.asyncio
async def test_existing_active_and_pending_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真幂等：配置已 active **且** 维护项本就待维护 → `skipped`，不动任何行。"""
    probe = _patch(monkeypatch)
    # Phase 165B：判重看的是「这个 scope 下有没有开着的档案」——候选行由这里给出
    probe.scope_rows[USER_A] = [
        _scope_row(archive_id=700, archive_status="draft", item_status="pending")
    ]
    session = _Session(
        get_map={(ArchiveForm, 11): _form()},
        scalar_queue=[_assignment(status="active"), _item(status="pending")],
    )
    out = await _call(session, payload=_payload())

    assert out == {
        "created": 0,
        "revived": 0,
        "repaired": 0,
        "skipped": 1,
        "blocked": 0,
        "blocked_details": [],
        "items": [],
    }
    assert probe.repo_calls == []
    assert probe.events == []


@pytest.mark.asyncio
async def test_cancelled_assignment_is_blocked_not_revived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 163A 推翻 2026-10-05 的「撤销后复活」**：已撤销的配置只读，记 `blocked`。

    老行为是「复用复活」：把配置改回 `active`、把材料重置成 `pending` 并清掉
    `archive_id / submitted_at / reviewed_at / form_instance_id`。撤销改成整档物理删除
    之后，这条分支等于「刚删掉的账被下一次下发填回来」，所以整条移除。

    为什么现在不需要复活：`uq_maintenance_assignment` 对无任务直配的
    `department_task_id` 是 NULL，PG 唯一索引不判 NULL 重复 → 想要新周期就是**新建**
    一行，不必借道旧行。
    """
    probe = _patch(monkeypatch)
    # 撤销了但**没有档案**（`archive_id is None`）→ 判据报「已有未完成的维护配置」
    probe.scope_rows[USER_A] = [
        _scope_row(archive_id=None, archive_status=None, item_status="draft", assignment_status="cancelled")
    ]
    existing = _assignment(status="cancelled")
    existing_item = _item(status="draft")
    session = _Session(
        get_map={(ArchiveForm, 11): _form()},
        scalar_queue=[existing, existing_item],
    )
    before = (existing.status, existing.year, existing.term, existing.copies, existing.required)
    item_before = (
        existing_item.status,
        existing_item.archive_id,
        existing_item.form_instance_id,
        existing_item.submitted_at,
        existing_item.reviewed_at,
    )

    out = await _call(session, payload=_payload())

    assert out["created"] == 0
    assert out["revived"] == 0
    assert out["blocked"] == 1
    assert out["items"] == []
    assert out["blocked_details"][0]["user_id"] == USER_A
    # 文案由 `maintenance_dedupe` 统一给（这里只钉住「有档案 id 字段 + 有原因」）
    assert out["blocked_details"][0]["archive_id"] is None
    assert out["blocked_details"][0]["reason"] == dedupe.REASON_NO_ARCHIVE
    # 旧配置 / 旧材料一个字段都没动
    assert (existing.status, existing.year, existing.term, existing.copies, existing.required) == (
        before
    )
    assert (
        existing_item.status,
        existing_item.archive_id,
        existing_item.form_instance_id,
        existing_item.submitted_at,
        existing_item.reviewed_at,
    ) == item_before
    # 没有建新行，也不推任何信号
    assert probe.repo_calls == []
    assert probe.events == []


@pytest.mark.asyncio
async def test_missing_item_is_repaired_not_revived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配置 active、维护项被删了 → Phase 98 §2 **自愈**：只补建材料，配置不改。

    Phase 163A：「补建」与「复活」彻底分开 —— 配置本来就是 active，补的是本该有的
    那一行，记 `repaired`；`revived` 恒 0。
    """
    probe = _patch(monkeypatch)
    existing = _assignment(status="active")
    before = (existing.status, existing.year, existing.term, existing.copies, existing.required)
    session = _Session(
        get_map={(ArchiveForm, 11): _form()},
        scalar_queue=[existing, None],
    )
    out = await _call(session, payload=_payload())

    assert out["repaired"] == 1
    assert out["revived"] == 0
    assert out["created"] == 0
    assert [c["fn"] for c in probe.repo_calls] == ["item_create"]
    assert probe.repo_calls[0]["assignment_id"] == existing.id
    # 自愈不顺手改配置
    assert (existing.status, existing.year, existing.term, existing.copies, existing.required) == (
        before
    )


@pytest.mark.asyncio
async def test_duplicate_user_ids_are_deduped(monkeypatch: pytest.MonkeyPatch) -> None:
    """`user_ids` 去重（`dict.fromkeys`）且**过滤非正数**。"""
    probe = _patch(monkeypatch)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    out = await _call(session, payload=_payload(user_ids=[USER_A, USER_A, 0, -1]))

    assert out["created"] == 1
    creates = [c for c in probe.repo_calls if c["fn"] == "assignment_create"]
    assert len(creates) == 1


@pytest.mark.asyncio
async def test_two_users_one_skipped_one_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """多人混合：A 幂等跳过、B 新建 —— 返回体三项计数各自独立。"""
    probe = _patch(monkeypatch)
    probe.scope_rows[USER_A] = [
        _scope_row(archive_id=700, archive_status="draft", item_status="pending")
    ]
    session = _Session(
        get_map={(ArchiveForm, 11): _form()},
        scalar_queue=[
            _assignment(status="active"),  # A 的配置
            _item(status="pending"),  # A 的维护项（待维护）
            None,  # B 没有配置
        ],
    )
    out = await _call(session, payload=_payload(user_ids=[USER_A, USER_B]))

    assert out["skipped"] == 1
    assert out["created"] == 1
    assert out["items"] == [801]


# =========================================================================== #
# §6 截止日期兜底
# =========================================================================== #
@pytest.mark.asyncio
async def test_deadline_fallback_when_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 49：留空 → 后端按学年周期兜底（**不只靠前端**）。"""
    probe = _patch(monkeypatch)
    session = _Session(get_map={(ArchiveForm, 11): _form()})
    await _call(session, payload=_payload(deadline=None, year=2026, term=2))

    assert probe.deadline_calls == [(2026, 2)]
    item = probe.repo_calls[1]
    assert item["deadline"] == DEFAULT_DEADLINE
