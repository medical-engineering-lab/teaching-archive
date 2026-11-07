# -*- coding: utf-8 -*-
"""Phase 165H：教师不能直连 API 自建 + 判重跑在自愈之前 + IntegrityError 只认一条索引。

三个洞，一条一条钉住：

1. **教师直连自建**：端点只校验 `maintenance:self:edit`，而教师角色本来就有这个码
   （填报 / 提交自己的材料要用）。UI 藏了入口，直接 `POST /maintenance/self/assignments`
   照样能建。所以服务层必须按**管理员权限码**（`maintenance:configure` /
   `maintenance:override`）再守一道。
2. **自愈跑在判重之前**：先补 item 再判重，同一 scope 下另有一条 open 档案时会先补出
   一条重复材料，等于从自愈分支绕过判重。顺序必须是「加锁 → 判重 → 自愈 → 新建」。
3. **`except IntegrityError` 过宽**：所有 IntegrityError 都被翻成「旧任务链路不支持新周期」，
   FK / CHECK / 字段超长这类真 bug 会被藏起来。只认 `uq_maintenance_assignment`。

零 DB：`session` 与 `repo.*` 全是桩。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, DepartmentType
from app.models.form import ArchiveForm
from app.repositories import maintenance_repository as repo_mod
from app.repositories import organization_repository
from app.services import maintenance_chain_service as mcs
from app.services.maintenance_dedupe import MaintenanceScopeHit

COLLEGE = 1
DEPARTMENT = 3
TEACHER = 9
FORM_ID = 7
DEADLINE = dt.date(2027, 1, 20)

_TEACHER_PERMS = (
    "maintenance:self:view",
    "maintenance:self:edit",
    "maintenance:self:submit",
)


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    *,
    user_id: int = TEACHER,
    permissions: tuple[str, ...] = _TEACHER_PERMS,
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _teacher() -> Principal:
    """教师：只有 `maintenance:self:*`（这就是线上真实权限面）。"""
    return _principal()


def _dept_admin() -> Principal:
    return _principal(
        user_id=50,
        permissions=("maintenance:configure", "maintenance:assign"),
        data_scope=DataScope.DEPARTMENT,
    )


def _college_admin() -> Principal:
    return _principal(
        user_id=60,
        permissions=("maintenance:override",),
        data_scope=DataScope.COLLEGE,
        department_id=None,
    )


def _super() -> Principal:
    return _principal(user_id=1, permissions=(), is_super=True, data_scope=DataScope.ALL)


def _self_payload(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "year": 2026,
        "term": 0,
        "form_ids": [FORM_ID],
        "deadline": None,
        "required": True,
        "remark": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _dept_payload(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "department_task_id": None,
        "target_department_id": DEPARTMENT,
        "form_id": FORM_ID,
        "entry_id": None,
        "deadline": DEADLINE,
        "year": 2026,
        "term": 0,
        "form_version_id": None,
        "copies": 1,
        "required": True,
        "effective_from": None,
        "effective_to": None,
        "user_ids": [TEACHER],
        "remark": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _form() -> SimpleNamespace:
    return SimpleNamespace(id=FORM_ID, name="教学活动表", category_id=12)


def _room() -> SimpleNamespace:
    return SimpleNamespace(
        id=DEPARTMENT,
        parent_id=COLLEGE,
        type=DepartmentType.ROOM,
        deleted_at=None,
        name="教研室",
    )


def _assignment(assignment_id: int = 400, *, status: str = "active") -> SimpleNamespace:
    return SimpleNamespace(
        id=assignment_id,
        status=status,
        user_id=TEACHER,
        year=2020,
        term=2,
        deadline=dt.date(2020, 12, 31),
        entry_id=None,
        remark="旧配置",
    )


def _item(item_id: int = 901, *, status: str = "draft", assignment_id: int | None = None) -> Any:
    return SimpleNamespace(
        id=item_id,
        status=status,
        assignment_id=assignment_id,
        archive_id=None,
        user_id=TEACHER,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        year=2026,
        term=0,
    )


def _scope_row(
    *,
    archive_id: int | None = 555,
    archive_status: str | None = "draft",
    item_status: str = "pending",
    assignment_status: str = "active",
) -> Any:
    return repo_mod.ScopeCandidate(
        item_id=800,
        item_status=item_status,
        deadline=dt.date(2026, 12, 31),
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no="M-2026-0088",
        archive_deleted=False,
        assignment_status=assignment_status,
    )


def _hit(row: Any) -> MaintenanceScopeHit:
    """`repo.list_scope_candidates()` 的一行 → 判据要的命中项。"""
    return MaintenanceScopeHit(
        archive_id=row.archive_id,
        archive_status=row.archive_status,
        archive_no=row.archive_no,
        item_id=row.item_id,
        item_status=row.item_status,
        deadline=row.deadline,
        deleted=row.archive_deleted,
        assignment_status=row.assignment_status,
    )


class _Session:
    """最小会话桩：`get` 按 (模型, 主键)、`scalar` 按队列，并记录调用次数。"""

    def __init__(
        self,
        *,
        get_map: dict[tuple[Any, int], Any] | None = None,
        scalar_queue: list[Any] | None = None,
    ) -> None:
        self._get = dict(get_map or {})
        self._scalar = list(scalar_queue or [])
        self.scalar_calls = 0
        self.flushed = 0

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        self.scalar_calls += 1
        return self._scalar.pop(0) if self._scalar else None

    async def flush(self) -> None:
        self.flushed += 1


class _Probe:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.assignments: list[dict[str, Any]] = []
        self.series: list[dict[str, Any]] = []
        self.audits: list[str] = []


# --------------------------------------------------------------------------- #
# 打桩：教师自建入口
# --------------------------------------------------------------------------- #
def _patch_self(
    monkeypatch: pytest.MonkeyPatch,
    probe: _Probe,
    *,
    scope_rows: list[Any] | None = None,
    existing: Any = None,
    item_of_assignment: Any = None,
) -> None:
    async def fake_scope(_session: Any, **_kw: Any) -> Any:
        return _hit(scope_rows[0]) if scope_rows else None

    async def fake_find_self(_session: Any, **_kw: Any) -> Any:
        return existing

    async def fake_item_of(_session: Any, _aid: int) -> Any:
        return item_of_assignment

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        probe.items.append(kw)
        return _item(901, status=str(kw.get("status")), assignment_id=kw.get("assignment_id"))

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        probe.assignments.append(kw)
        return _assignment(400)

    async def fake_series(_session: Any, **kw: Any) -> Any:
        probe.series.append(kw)
        return SimpleNamespace(id=999)

    async def fake_audit(*_a: Any, **kw: Any) -> None:
        probe.audits.append(str(kw.get("action")))

    async def fake_deadline(_session: Any, _year: int, _term: int) -> Any:
        return DEADLINE

    monkeypatch.setattr(mcs, "find_blocking_maintenance_scope", fake_scope)
    monkeypatch.setattr(mcs.repo, "assignment_find_self", fake_find_self)
    monkeypatch.setattr(mcs, "_assignment_item", fake_item_of)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs, "_get_or_create_item_series_archive", fake_series)
    monkeypatch.setattr(mcs, "_config_audit", fake_audit)
    monkeypatch.setattr(mcs, "_deadline_default", fake_deadline)


# --------------------------------------------------------------------------- #
# 打桩：学院 / 教研室下发入口
# --------------------------------------------------------------------------- #
def _patch_dept(
    monkeypatch: pytest.MonkeyPatch,
    probe: _Probe,
    *,
    scope_rows: list[Any] | None = None,
    item_error: BaseException | None = None,
) -> None:
    async def fake_org_get(_session: Any, _department_id: int) -> Any:
        return _room()

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        probe.assignments.append(kw)
        return _assignment(400)

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        if item_error is not None:
            raise item_error
        probe.items.append(kw)
        return _item(801, status=str(kw.get("status")), assignment_id=kw.get("assignment_id"))

    async def fake_scope_rows(_session: Any, **_kw: Any) -> list[Any]:
        return list(scope_rows or [])

    async def fake_deadline(_session: Any, _year: int, _term: int) -> Any:
        return DEADLINE

    def fake_queue_event(_session: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(organization_repository, "get_by_id", fake_org_get)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs.repo, "list_scope_candidates", fake_scope_rows)
    monkeypatch.setattr(mcs, "_deadline_default", fake_deadline)
    monkeypatch.setattr(mcs, "queue_event", fake_queue_event)


# =========================================================================== #
# §1 教师 guard：直连 API 自建必须 403
# =========================================================================== #
@pytest.mark.asyncio
async def test_teacher_direct_self_create_is_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """教师（只有 `maintenance:self:edit`）直连 → 403，且**一条库都没碰**。"""
    probe = _Probe()
    _patch_self(monkeypatch, probe)

    with pytest.raises(BusinessError) as exc:
        await mcs.create_self_assignments(
            None,  # type: ignore[arg-type]  guard 在取 session 之前
            principal=_teacher(),
            payload=_self_payload(),
            meta={},
        )

    assert exc.value.status_code == 403
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "教师不能自行新增维护档案" in exc.value.message
    assert "学院/教研室配置" in exc.value.message
    assert probe.items == [] and probe.assignments == [] and probe.series == []


@pytest.mark.asyncio
async def test_dept_admin_self_create_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研室管理员（`maintenance:configure`）→ 允许。"""
    probe = _Probe()
    _patch_self(monkeypatch, probe)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_self_payload(),
        meta={},
    )

    assert result["created"] == 1
    assert len(probe.items) == 1
    assert probe.assignments[0]["user_id"] == 50  # 建的是**本人**档案


@pytest.mark.asyncio
async def test_college_admin_self_create_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院管理员（`maintenance:override`）→ 允许。"""
    probe = _Probe()
    _patch_self(monkeypatch, probe)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        payload=_self_payload(),
        meta={},
    )

    assert result["created"] == 1
    assert probe.assignments[0]["user_id"] == 60


@pytest.mark.asyncio
async def test_super_admin_self_create_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """超管 → 允许（`is_super` 不看权限码）。"""
    probe = _Probe()
    _patch_self(monkeypatch, probe)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_super(),
        payload=_self_payload(),
        meta={},
    )

    assert result["created"] == 1


def test_guard_checks_admin_codes_not_self_edit() -> None:
    """源码契约：guard 看的是 `maintenance:configure` / `override`，不是 `self:edit`。

    如果哪天有人把判据换成 `maintenance:self:edit`，教师立刻又有了自建权 ——
    这条测试就是为了让那次改动必须显式改测试。
    """
    src = inspect.getsource(mcs._assert_self_create_allowed)
    assert "maintenance:configure" in src
    assert "maintenance:override" in src
    assert "require_all=False" in src
    # 只在**代码段**里断言（文档里提它是为了解释「为什么不能用它」）
    code = src.split('"""')[2] if src.count('"""') >= 2 else src
    assert "maintenance:self:edit" not in code
    assert "is_super" in src
    # 服务层真正调用了它（放在最前面，先于任何库操作）
    body = inspect.getsource(mcs.create_self_assignments)
    guard_at = body.index("_assert_self_create_allowed(principal)")
    org_at = body.index("_self_org(principal)")
    assert guard_at < org_at


def test_endpoint_still_guarded_by_self_edit() -> None:
    """端点依赖保持不变 —— 教师仍要用 `maintenance:self:edit` 填 / 交自己的材料。

    这条与上一条合起来说明：「填报」与「自建」是两件事，guard 只能加在**创建**那条路上。
    """
    from app.api.v1.endpoints import maintenance as endpoints

    assert "_self_edit" in inspect.getsource(endpoints.create_self_assignments)
    assert '_self_edit = require_permissions("maintenance:self:edit")' in inspect.getsource(
        endpoints
    )


# =========================================================================== #
# §2 判重跑在自愈之前
# =========================================================================== #
@pytest.mark.asyncio
async def test_other_open_archive_blocks_instead_of_self_heal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """下发入口：同 scope 另有一条 open 档案 + active 配置缺 item → blocked，**不补 item**。"""
    probe = _Probe()
    _patch_dept(
        monkeypatch,
        probe,
        scope_rows=[_scope_row(archive_id=555, archive_status="submitted", item_status="draft")],
    )
    existing = _assignment(400)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()}, scalar_queue=[existing])

    result = await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_dept_payload(),
    )

    assert result["blocked"] == 1
    assert result["repaired"] == 0
    assert result["created"] == 0
    assert probe.items == []  # 没有补出重复材料
    assert session.scalar_calls == 0  # 自愈那段根本没被走到
    assert result["blocked_details"][0]["archive_no"] == "M-2026-0088"


@pytest.mark.asyncio
async def test_healthy_in_progress_is_skipped_not_repaired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """命中「正常在办」（草稿档案 + 未完成材料）→ skipped，同样**不补 item**。

    这一条与上一条一起把「自愈只在没阻挡时发生」钉死：无论挡路的是坏账还是正常在办，
    都不能先补出一条重复材料。
    """
    probe = _Probe()
    _patch_dept(
        monkeypatch,
        probe,
        scope_rows=[_scope_row(archive_id=555, archive_status="draft", item_status="pending")],
    )
    session = _Session(
        get_map={(ArchiveForm, FORM_ID): _form()}, scalar_queue=[_assignment(400)]
    )

    result = await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_dept_payload(),
    )

    assert result["skipped"] == 1
    assert result["repaired"] == 0
    assert result["blocked"] == 0
    assert probe.items == []
    assert session.scalar_calls == 0


@pytest.mark.asyncio
async def test_no_other_open_archive_still_self_heals(monkeypatch: pytest.MonkeyPatch) -> None:
    """下发入口：scope 无阻挡 + active 配置缺 item → 照旧自愈（只补 item）。"""
    probe = _Probe()
    _patch_dept(monkeypatch, probe, scope_rows=[])
    existing = _assignment(400)
    async def fake_item_of(_session: Any, _aid: int) -> Any:
        return None

    monkeypatch.setattr(mcs, "_assignment_item", fake_item_of)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()}, scalar_queue=[existing])

    result = await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_dept_payload(),
    )

    assert result["repaired"] == 1
    assert result["blocked"] == 0
    assert len(probe.items) == 1
    assert probe.items[0]["assignment_id"] == 400
    assert probe.assignments == []  # 自愈不新建配置


@pytest.mark.asyncio
async def test_self_open_archive_blocks_instead_of_self_heal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自建入口：同 scope 另有一条 open 档案 + active 配置缺 item → blocked，**不补 item**。"""
    probe = _Probe()
    _patch_self(
        monkeypatch,
        probe,
        scope_rows=[_scope_row(archive_id=555, archive_status="submitted", item_status="draft")],
        existing=_assignment(400),
        item_of_assignment=None,
    )
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_self_payload(),
        meta={},
    )

    assert result["blocked"] == 1
    assert result["repaired"] == 0
    assert result["created"] == 0
    assert probe.items == []
    assert probe.series == []  # 既没补材料，也没碰档案
    assert session.scalar_calls == 0  # 自愈里的「找候选」查询没被走到


@pytest.mark.asyncio
async def test_self_no_blocking_hit_still_self_heals(monkeypatch: pytest.MonkeyPatch) -> None:
    """自建入口：scope 无阻挡 + active 配置缺 item → 照旧自愈（补 item 并挂档案）。"""
    probe = _Probe()
    _patch_self(
        monkeypatch,
        probe,
        scope_rows=[],
        existing=_assignment(400),
        item_of_assignment=None,
    )
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()}, scalar_queue=[])

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_self_payload(),
        meta={},
    )

    assert result["repaired"] == 1
    assert result["created"] == 0
    assert len(probe.items) == 1
    assert probe.items[0]["assignment_id"] == 400
    assert "self_repair" in probe.audits
    assert len(probe.series) == 1  # 自愈仍会挂到逻辑档案上


def test_scope_check_precedes_self_heal_in_both_entrypoints() -> None:
    """源码契约：两个入口里 `find_blocking_maintenance_scope` 都必须在自愈之前。"""
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        scope_at = src.index("find_blocking_maintenance_scope(")
        heal_at = src.index("repaired_ids.append(")
        assert scope_at < heal_at, fn.__name__


# =========================================================================== #
# §3 IntegrityError：只认 uq_maintenance_assignment
# =========================================================================== #
def _integrity(constraint: str | None, text: str = "duplicate key") -> IntegrityError:
    orig: Any = (
        SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
        if constraint is not None
        else RuntimeError(text)
    )
    return IntegrityError("INSERT INTO maintenance_assignment ...", {}, orig)


@pytest.mark.asyncio
async def test_unique_violation_becomes_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """撞 `uq_maintenance_assignment` → 转成 blocked + 「旧任务链路」提示。"""
    probe = _Probe()
    _patch_dept(
        monkeypatch,
        probe,
        scope_rows=[],
        item_error=_integrity("uq_maintenance_assignment"),
    )
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_dept_payload(),
    )

    assert result["blocked"] == 1
    assert result["created"] == 0
    assert result["blocked_details"][0]["reason"] == mcs._REASON_TASK_CHANNEL_NO_CYCLE


@pytest.mark.asyncio
async def test_other_constraint_is_reraised(monkeypatch: pytest.MonkeyPatch) -> None:
    """别的约束（FK / CHECK / 字段超长）→ 原样抛，不能被吞成「任务链路不支持」。"""
    probe = _Probe()
    _patch_dept(monkeypatch, probe, scope_rows=[], item_error=_integrity("fk_item_archive"))
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    with pytest.raises(IntegrityError):
        await mcs.create_assignments(
            session,  # type: ignore[arg-type]
            principal=_dept_admin(),
            payload=_dept_payload(),
        )


def test_constraint_name_wins_over_message_text() -> None:
    """有 `constraint_name` 就按名字精确比对 —— 别被消息里的字符串带偏。"""
    exc = IntegrityError(
        "INSERT ...",
        {},
        SimpleNamespace(
            diag=SimpleNamespace(constraint_name="fk_item_archive"),
        ),
    )
    assert mcs._is_assignment_unique_violation(exc) is False


def test_falls_back_to_message_when_no_diag() -> None:
    """拿不到 `diag`（SQLite / 包装层）→ 退回看原文里有没有索引名。"""
    hit = _integrity(
        None,
        'duplicate key value violates unique constraint "uq_maintenance_assignment"',
    )
    assert mcs._is_assignment_unique_violation(hit) is True
    miss = _integrity(None, "FOREIGN KEY constraint failed")
    assert mcs._is_assignment_unique_violation(miss) is False



# =========================================================================== #
# §4 Phase 165I：事务级 advisory lock 必须按确定顺序获取
# =========================================================================== #
@pytest.mark.asyncio
async def test_create_assignments_locks_users_in_sorted_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """批量配置按 user_id 升序取锁 —— 反向输入也不能形成锁环。"""
    probe = _Probe()
    _patch_dept(monkeypatch, probe, scope_rows=[])
    locks: list[tuple[int, int | None]] = []

    async def fake_lock(
        _session: Any,
        *,
        teacher_id: int,
        form_id: int | None,
        college_id: int,
        department_id: int,
    ) -> None:
        locks.append((int(teacher_id), form_id))

    monkeypatch.setattr(mcs, "_lock_maintenance_scope", fake_lock)
    session = _Session(get_map={(ArchiveForm, FORM_ID): _form()})

    result = await mcs.create_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_dept_payload(user_ids=[2, 1]),
    )

    assert [user_id for user_id, _ in locks] == [1, 2]
    assert result["created"] == 2


@pytest.mark.asyncio
async def test_create_self_assignments_locks_forms_in_sorted_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """多选表格按 form_id 升序取锁 —— 选择顺序不同也不能形成锁环。"""
    probe = _Probe()
    _patch_self(monkeypatch, probe, scope_rows=[])
    locks: list[tuple[int, int | None]] = []

    async def fake_lock(
        _session: Any,
        *,
        teacher_id: int,
        form_id: int | None,
        college_id: int,
        department_id: int,
    ) -> None:
        locks.append((int(teacher_id), form_id))

    def form_with_id(form_id: int) -> SimpleNamespace:
        return SimpleNamespace(id=form_id, name=f"表{form_id}", category_id=12)

    monkeypatch.setattr(mcs, "_lock_maintenance_scope", fake_lock)
    session = _Session(
        get_map={
            (ArchiveForm, 1): form_with_id(1),
            (ArchiveForm, 2): form_with_id(2),
        }
    )

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        payload=_self_payload(form_ids=[2, 1]),
        meta={},
    )

    assert [form_id for _, form_id in locks] == [1, 2]
    assert result["created"] == 2


def test_lock_order_is_deterministic_in_source() -> None:
    """源码契约：两个入口都在加锁循环前排序，别把 sorted 删回去。"""
    assert "for user_id in sorted(dict.fromkeys(" in inspect.getsource(
        mcs.create_assignments
    )
    assert "sorted(dict.fromkeys(form_ids))" in inspect.getsource(
        mcs.create_self_assignments
    )
