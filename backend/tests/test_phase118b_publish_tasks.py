# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service.publish_tasks`（发布任务向导主路）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`publish_tasks`（`:1383-1601`，219 行 / 93 语句，起点 **1.1%**）是「主题 × 组织 → 任务 →
任务项」的唯一入口。本文件按**四段**覆盖，判据是「改这个函数时有网兜」：

1. **守卫链（零 DB）**：学年存在 / 启用 → 主题存在 / 未停用 / 顶层 → 绑表模式必选表 →
   表有效。这些是 400 的契约面。
2. **成员过滤与分组**：越权 / 不存在 / 已禁用 / 无组织归属 → `skipped_details`
   （带姓名，2026-10-01 修复）；按 (学院, 教研室) 分组。
3. **建任务 / 复用任务**：新任务走 `create_task`（含 `SPECIFIED` 时写清单行）；
   已存在同键任务走 `_sync_task_intent` 覆盖式同步。
4. **建任务项 + 重算 + 审计**：`max_item_no` 续号、`force_add`、默认标题、真实
   `recalculate_task`（应提交 = 有效任务项数）、审计返回体。

**桩纪律**（交办 §2）：桩只替**边界**（四个 repository + `system_config` +
`business_today` + 审核授权）；**不替业务判断** —— `_validate_assignee` /
`_sync_task_intent` / `recalculate_task` / `_audit` / `_review_chain_precheck`
一律跑**真实实现**，这是刻意的：它们才是回归时最该被网兜住的判断。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, OperationType
from app.models.task import TaskRequiredForm
from app.repositories import (
    academic_year_repository,
    audit_repository,
    category_repository,
    form_catalog_repository,
    system_config_repository,
    task_repository,
    user_repository,
)
from app.schemas.tasks import PublishRequest, RequiredFormItem
from app.services import review_grant_service, system_config_service, task_service

COLLEGE = 10
DEPARTMENT = 20
TOPIC = 7
YEAR = 2026
TODAY = dt.date(2026, 10, 1)
DEADLINE = dt.date(2027, 8, 31)
MEMBER_A = 101
MEMBER_B = 102


# --------------------------------------------------------------------------- #
# 主体 / 实体构造
# --------------------------------------------------------------------------- #
def _principal(
    *,
    scope: DataScope = DataScope.ALL,
    user_id: int = 1,
    college_id: int | None = None,
    department_id: int | None = None,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=scope,
        is_super=(scope == DataScope.ALL),
    )


def _year_record(*, status: int = 1, end_date: dt.date = DEADLINE) -> Any:
    return SimpleNamespace(id=1, start_year=YEAR, status=status, end_date=end_date)


def _topic(
    cid: int = TOPIC,
    *,
    name: str = "教学建设",
    level: int = 1,
    status: int = 1,
    deleted_at: dt.datetime | None = None,
    form_frequency: str = "annual",
) -> Any:
    return SimpleNamespace(
        id=cid,
        name=name,
        level=level,
        status=status,
        deleted_at=deleted_at,
        form_frequency=form_frequency,
    )


def _user(
    uid: int,
    *,
    college: int | None = COLLEGE,
    department: int | None = DEPARTMENT,
    status: int = 1,
    real_name: str = "张三",
) -> Any:
    return SimpleNamespace(
        id=uid,
        college_id=college,
        department_id=department,
        status=status,
        real_name=real_name,
        username=f"u{uid}",
    )


def _dept(did: int, *, parent_id: int | None = None, name: str | None = None) -> Any:
    return SimpleNamespace(id=did, parent_id=parent_id, name=name or f"部门{did}")


def _item(iid: int, **kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": iid,
        "task_id": 1,
        "item_no": 1,
        "responsible_user_id": MEMBER_A,
        "status": "pending",
        "deadline": None,
        "title": f"项{iid}",
        "archive_count": 0,
        "assigned_by": None,
        "assigned_at": None,
        "remark": None,
        "submitted_at": None,
        "reject_reason": None,
        "reviewed_by": None,
        "reviewed_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _task(tid: int, **kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": tid,
        "year": YEAR,
        "term": 0,
        "category_id": TOPIC,
        "topic_id": TOPIC,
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


def _payload(**over: Any) -> PublishRequest:
    """用**真实** `PublishRequest` —— 契约面由 schema 兜底，改了字段这里会先炸。"""
    base: dict[str, Any] = {"year": YEAR, "topic_ids": [TOPIC], "member_ids": [MEMBER_A]}
    base.update(over)
    return PublishRequest(**base)


def _requirement(*, required: bool = True, scope: str = "GLOBAL") -> Any:
    return SimpleNamespace(scope_type=scope, required=required, college_id=None, department_id=None)


# --------------------------------------------------------------------------- #
# 会话桩：`execute` 按队列吐行；写出口只记账
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    def __init__(self, exec_queue: list[list[Any]] | None = None) -> None:
        self._exec = [list(q) for q in (exec_queue or [])]
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushes = 0
        self.exec_calls = 0

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        self.exec_calls += 1
        rows = self._exec.pop(0) if self._exec else []
        return _Result(rows)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushes += 1


class _Ctx:
    def __init__(self) -> None:
        self.year_record: Any = _year_record()
        self.topics: dict[int, Any] = {TOPIC: _topic()}
        self.users: dict[int, Any] = {MEMBER_A: _user(MEMBER_A)}
        self.depts: list[Any] = [
            _dept(COLLEGE, name="示范学院"),
            _dept(DEPARTMENT, parent_id=COLLEGE, name="教研室A"),
        ]
        self.existing_task: Any = None
        self.req_form_rows: list[Any] = []
        self.items_by_task: dict[int, list[Any]] = {}
        self.labels: dict[int, tuple[str, str]] = {}
        self.audits: list[dict[str, Any]] = []
        self.require_reviewer: Any = None
        self.requirements: list[Any] = []
        self.missing_orgs: list[dict[str, Any]] = []
        self.created_tasks: list[Any] = []
        self.created_items: list[Any] = []
        self._next_task_id = 100
        self._next_item_id = 1000

    def task_by_id(self, tid: int) -> Any:
        for task in self.created_tasks:
            if task.id == tid:
                return task
        if self.existing_task is not None and self.existing_task.id == tid:
            return self.existing_task
        return None


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _get_year(session: Any, start_year: int) -> Any:  # noqa: ARG001
        return ctx.year_record

    async def _get_topics(session: Any, ids: list[int]) -> dict[int, Any]:  # noqa: ARG001
        return {int(i): ctx.topics[int(i)] for i in ids if int(i) in ctx.topics}

    async def _get_user(session: Any, uid: int) -> Any:  # noqa: ARG001
        return ctx.users.get(int(uid))

    async def _labels(session: Any, uids: list[int]) -> dict[int, tuple[str, str]]:  # noqa: ARG001
        return {int(u): ctx.labels[int(u)] for u in uids if int(u) in ctx.labels}

    async def _audit_log(session: Any, **kw: Any) -> None:  # noqa: ARG001
        ctx.audits.append(kw)

    async def _get_effective(session: Any, key: str) -> Any:  # noqa: ARG001
        return ctx.require_reviewer

    async def _business_today(session: Any) -> dt.date:  # noqa: ARG001
        return TODAY

    async def _get_by_topic(session: Any, **kw: Any) -> Any:  # noqa: ARG001
        return ctx.existing_task

    async def _create_task(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        ctx._next_task_id += 1
        task = _task(ctx._next_task_id, **fields)
        ctx.created_tasks.append(task)
        ctx.items_by_task.setdefault(task.id, [])
        return task

    async def _list_items(session: Any, task_id: int) -> list[Any]:  # noqa: ARG001
        return list(ctx.items_by_task.get(int(task_id), []))

    async def _max_no(session: Any, task_id: int) -> int:  # noqa: ARG001
        rows = ctx.items_by_task.get(int(task_id), [])
        return max((int(i.item_no) for i in rows), default=0)

    async def _create_item(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        ctx._next_item_id += 1
        item = _item(ctx._next_item_id, **fields)
        ctx.created_items.append(item)
        ctx.items_by_task.setdefault(int(item.task_id), []).append(item)
        return item

    async def _counts(session: Any, item_ids: list[int]) -> dict[int, int]:  # noqa: ARG001
        return {}

    async def _list_reqs(session: Any, category_id: int, year: int | None = None) -> list[Any]:  # noqa: ARG001
        return ctx.requirements

    async def _missing(session: Any, target_type: str = "task_item") -> list[dict[str, Any]]:  # noqa: ARG001
        return ctx.missing_orgs

    monkeypatch.setattr(academic_year_repository, "get_by_start_year", _get_year)
    monkeypatch.setattr(form_catalog_repository, "get_categories_by_ids", _get_topics)
    monkeypatch.setattr(user_repository, "get_by_id", _get_user)
    monkeypatch.setattr(user_repository, "user_labels", _labels)
    monkeypatch.setattr(audit_repository, "create_operation_log", _audit_log)
    monkeypatch.setattr(system_config_repository, "get_effective", _get_effective)
    monkeypatch.setattr(system_config_service, "business_today", _business_today)
    monkeypatch.setattr(task_repository, "get_task_by_topic_scope", _get_by_topic)
    monkeypatch.setattr(task_repository, "create_task", _create_task)
    monkeypatch.setattr(task_repository, "list_items", _list_items)
    monkeypatch.setattr(task_repository, "max_item_no", _max_no)
    monkeypatch.setattr(task_repository, "create_item", _create_item)
    monkeypatch.setattr(task_repository, "archive_counts_by_item", _counts)
    async def _task_by_id(session: Any, tid: int) -> Any:  # noqa: ARG001
        return ctx.task_by_id(tid)

    monkeypatch.setattr(task_repository, "get_task_by_id", _task_by_id)
    monkeypatch.setattr(category_repository, "list_requirements", _list_reqs)
    monkeypatch.setattr(review_grant_service, "missing_reviewer_orgs", _missing)
    return ctx


async def _call(
    session: _Session,
    *,
    payload: PublishRequest,
    principal: Principal | None = None,
    meta: dict[str, Any] | None = None,
) -> Any:
    return await task_service.publish_tasks(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        payload=payload,
        meta=meta if meta is not None else {},
    )


# =========================================================================== #
# §1 守卫链（零 DB）
# =========================================================================== #
@pytest.mark.asyncio
async def test_year_missing_400(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    ctx.year_record = None
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.ACADEMIC_YEAR_NOT_FOUND)
    assert "学年不存在" in exc.value.message


@pytest.mark.asyncio
async def test_year_disabled_400(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    ctx.year_record = _year_record(status=0)
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.RESOURCE_DISABLED)
    assert "已禁用" in exc.value.message


@pytest.mark.parametrize("broken", ["missing", "deleted", "disabled"])
@pytest.mark.asyncio
async def test_topic_invalid_400(monkeypatch: pytest.MonkeyPatch, broken: str) -> None:
    """主题必须存在、未软删、未停用 —— 三种都拦在 400。"""
    ctx = _patch(monkeypatch)
    if broken == "missing":
        ctx.topics = {}
    elif broken == "deleted":
        ctx.topics[TOPIC] = _topic(deleted_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
    else:
        ctx.topics[TOPIC] = _topic(status=0)
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "主题不存在或已停用" in exc.value.message


@pytest.mark.asyncio
async def test_topic_must_be_top_level(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    ctx.topics[TOPIC] = _topic(level=2, name="二级栏目")
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "二级栏目 不是顶层主题" in exc.value.message


@pytest.mark.asyncio
async def test_specified_bind_mode_requires_forms(monkeypatch: pytest.MonkeyPatch) -> None:
    """绑表模式必须至少勾一张表（否则任务发下去教师还得自己选）。"""
    _patch(monkeypatch)
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(bind_mode="SPECIFIED"))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "至少勾选一张表" in exc.value.message


@pytest.mark.asyncio
async def test_specified_bind_mode_rejects_inactive_form(monkeypatch: pytest.MonkeyPatch) -> None:
    """勾了两张表、只有一张启用 → 400（按 id 集合数量比对，不是「至少一张活着」）。"""
    _patch(monkeypatch)
    payload = _payload(
        bind_mode="SPECIFIED",
        required_forms=[RequiredFormItem(form_id=1), RequiredFormItem(form_id=2)],
    )
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(exec_queue=[[1]]), payload=payload)
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "无效或已停用的表单" in exc.value.message


# =========================================================================== #
# §2 成员过滤与分组
# =========================================================================== #
@pytest.mark.asyncio
async def test_out_of_scope_member_is_skipped_with_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """越权成员跳过但**不中断**；跳过明细带姓名（2026-10-01 修复：原先只有 user_id）。"""
    ctx = _patch(monkeypatch)
    ctx.users = {MEMBER_A: _user(MEMBER_A)}
    ctx.labels = {MEMBER_A: ("u101", "张三")}
    principal = _principal(scope=DataScope.DEPARTMENT, college_id=COLLEGE, department_id=999)

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload(), principal=principal)

    assert out.created_items == 0
    assert out.created_tasks == 0
    assert out.skipped_members == 1
    entry = out.skipped_details[0]
    assert entry["user_id"] == MEMBER_A
    assert "超出数据范围" in entry["reason"]
    assert entry["name"] == "张三"
    assert ctx.audits[0]["detail"]["skipped_members"] == 1
    assert ctx.audits[0]["detail"]["skipped_details"] == out.skipped_details


@pytest.mark.parametrize(
    ("member", "reason"),
    [
        (None, "负责人不存在"),
        (_user(MEMBER_A, status=0), "负责人已被禁用"),
    ],
)
@pytest.mark.asyncio
async def test_bad_member_is_skipped(
    monkeypatch: pytest.MonkeyPatch, member: Any, reason: str
) -> None:
    """`_validate_assignee`（真实实现）的两条 400 分支：查无此人 / 已禁用。"""
    ctx = _patch(monkeypatch)
    ctx.users = {} if member is None else {MEMBER_A: member}

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload())

    assert out.skipped_members == 1
    assert out.skipped_details[0]["reason"] == reason


@pytest.mark.asyncio
async def test_member_without_org_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务是组织级的：未归属学院/教研室的成员无法成组 → 跳过。"""
    ctx = _patch(monkeypatch)
    ctx.users = {MEMBER_A: _user(MEMBER_A, college=None, department=None)}

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload())

    assert out.created_tasks == 0
    assert out.skipped_details[0]["reason"] == "未归属学院/教研室，无法成组"


@pytest.mark.parametrize(
    ("scope", "dept"),
    [(DataScope.COLLEGE, None), (DataScope.DEPARTMENT, DEPARTMENT)],
)
@pytest.mark.asyncio
async def test_in_scope_member_is_assigned(
    monkeypatch: pytest.MonkeyPatch, scope: DataScope, dept: int | None
) -> None:
    """`_validate_assignee`（真实实现）的 COLLEGE / DEPARTMENT 两条**放行**分支。"""
    ctx = _patch(monkeypatch)
    principal = _principal(scope=scope, college_id=COLLEGE, department_id=dept)

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload(), principal=principal)

    assert out.created_items == 1
    assert out.skipped_members == 0


# =========================================================================== #
# §3 建任务 / 复用任务
# =========================================================================== #
@pytest.mark.asyncio
async def test_creates_one_task_per_topic_and_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """核心口径：每个「主题 × 组织」1 个任务，成员各 1 条任务项；重复 topic_id 不重复建。"""
    ctx = _patch(monkeypatch)
    ctx.users = {MEMBER_A: _user(MEMBER_A), MEMBER_B: _user(MEMBER_B, real_name="李四")}
    payload = _payload(topic_ids=[TOPIC, TOPIC], member_ids=[MEMBER_A, MEMBER_B])

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=payload)

    assert out.created_tasks == 1  # topic_id 去重后只 1 个主题
    assert out.created_items == 2
    assert out.skipped_members == 0
    assert out.task_ids == [101]

    task = ctx.created_tasks[0]
    assert (task.college_id, task.department_id, task.topic_id, task.category_id) == (
        COLLEGE,
        DEPARTMENT,
        TOPIC,
        TOPIC,
    )
    # 真实 `recalculate_task` 跑过：应提交 = 有效任务项个数（不是份数）
    assert task.required_count == 2
    assert task.pending_count == 2
    assert task.completion_rate == 0.0

    # 默认标题 = 主题名-姓名-序号
    assert [i.title for i in ctx.created_items] == ["教学建设-张三-1", "教学建设-李四-2"]
    # 审计 target_id 为空（批量），主题数写进 target_name
    audit = ctx.audits[0]
    assert audit["operation_type"] == OperationType.CREATE
    assert audit["target_id"] is None
    assert audit["target_name"] == f"{YEAR} 发布任务（1 主题）"
    assert audit["detail"]["created_tasks"] == 1
    assert audit["detail"]["created_items"] == 2
    assert audit["detail"]["member_ids"] == [MEMBER_A, MEMBER_B]


@pytest.mark.asyncio
async def test_payload_name_overrides_item_title(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _patch(monkeypatch)
    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload(name="统一任务名"))
    assert out.created_items == 1
    assert ctx.created_items[0].title == "统一任务名"


@pytest.mark.asyncio
async def test_specified_bind_mode_writes_required_form_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """新建任务 + 绑表 → 逐条写 `TaskRequiredForm`（含 copies/sort/created_by）。"""
    ctx = _patch(monkeypatch)
    payload = _payload(
        bind_mode="SPECIFIED",
        required_forms=[RequiredFormItem(form_id=1, copies=2, sort=1), RequiredFormItem(form_id=3)],
    )

    session = _Session(exec_queue=[[1, 3], ctx.depts])
    out = await _call(session, payload=payload)

    assert out.created_tasks == 1
    forms = [a for a in session.added if isinstance(a, TaskRequiredForm)]
    assert [f.form_id for f in forms] == [1, 3]
    assert [f.copies for f in forms] == [2, 1]
    assert [f.sort for f in forms] == [1, 0]
    assert [f.task_id for f in forms] == [101, 101]
    assert [f.created_by for f in forms] == [1, 1]


@pytest.mark.asyncio
async def test_existing_task_syncs_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    """已存在同键任务 → **真实** `_sync_task_intent` 覆盖式同步清单/要求/截止/类型。

    2026-10-01 修复的回归网兜：原实现直接复用旧任务，预设里的表格与要求全部不生效。
    """
    ctx = _patch(monkeypatch)
    existing = _task(50, bind_mode="NONE", allow_extra=False, requirement=None, kind="ADHOC")
    ctx.existing_task = existing
    ctx.req_form_rows = [
        SimpleNamespace(id=1, task_id=50, form_id=1, copies=5, sort=0),  # 要改
        SimpleNamespace(id=2, task_id=50, form_id=9, copies=1, sort=1),  # 要删
    ]
    payload = _payload(
        bind_mode="SPECIFIED",
        required_forms=[RequiredFormItem(form_id=1, copies=2, sort=3), RequiredFormItem(form_id=2)],
        requirement="请于月底前完成",
        deadline=dt.date(2027, 1, 31),
        task_kind="ANNUAL",
    )
    session = _Session(exec_queue=[[1, 2], ctx.depts, ctx.req_form_rows])

    out = await _call(session, payload=payload)

    assert out.created_tasks == 0
    assert out.task_ids == [50]
    assert existing.bind_mode == "SPECIFIED"
    assert existing.allow_extra is True
    assert existing.requirement == "请于月底前完成"
    assert existing.deadline == dt.date(2027, 1, 31)
    assert existing.kind == "ANNUAL"
    assert existing.updated_at is not None
    # 不在新名单里的清单行被删
    assert [r.form_id for r in session.deleted] == [9]
    # 命中的行就地改 copies/sort；新增的行 add
    assert (ctx.req_form_rows[0].copies, ctx.req_form_rows[0].sort) == (2, 3)
    added_forms = [a for a in session.added if isinstance(a, TaskRequiredForm)]
    assert [a.form_id for a in added_forms] == [2]
    assert added_forms[0].created_by == 1


@pytest.mark.asyncio
async def test_none_bind_mode_does_not_downgrade_specified_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`bind_mode=NONE` **不**把已指定表格的任务退回「不限表格」（避免误伤）。"""
    ctx = _patch(monkeypatch)
    existing = _task(50, bind_mode="SPECIFIED", allow_extra=False, requirement="旧要求")
    ctx.existing_task = existing

    await _call(_Session(exec_queue=[ctx.depts]), payload=_payload(bind_mode="NONE"))

    assert existing.bind_mode == "SPECIFIED"
    assert existing.allow_extra is False
    assert existing.requirement == "旧要求"


# =========================================================================== #
# §4 任务项续号 / force_add
# =========================================================================== #
@pytest.mark.asyncio
async def test_existing_member_item_skipped_unless_force_add(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认幂等：已有该成员任务项就跳过；`force_add=True` 才续号追加（`max_item_no`）。"""
    ctx = _patch(monkeypatch)
    ctx.existing_task = _task(50)
    ctx.items_by_task[50] = [_item(1, task_id=50, item_no=1, responsible_user_id=MEMBER_A)]

    session = _Session(exec_queue=[ctx.depts])
    out = await _call(session, payload=_payload())
    assert out.created_items == 0
    assert out.skipped_details[0]["reason"] == "目标主题下已有该成员任务项"

    ctx2 = _patch(monkeypatch)
    ctx2.existing_task = _task(50)
    ctx2.items_by_task[50] = [_item(1, task_id=50, item_no=1, responsible_user_id=MEMBER_A)]
    out2 = await _call(_Session(exec_queue=[ctx2.depts]), payload=_payload(force_add=True))
    assert out2.created_items == 1
    assert ctx2.created_items[0].item_no == 2  # 从 max_item_no 续号


# =========================================================================== #
# §5 审核链前置校验（真实 `_review_chain_precheck`）
# =========================================================================== #
@pytest.mark.asyncio
async def test_review_precheck_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """`task.require_reviewer` 默认关 → 不阻断（且不查授权表）。"""
    ctx = _patch(monkeypatch)
    ctx.require_reviewer = None
    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload())
    assert out.created_tasks == 1


@pytest.mark.parametrize("reason", ["org-missing", "no-parent", "not-required", "manual-frequency"])
@pytest.mark.asyncio
async def test_review_precheck_no_affected_orgs_passes(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """开关开启但**没有**受影响的组织 → 放行。四种「不受影响」的成因各一条。"""
    ctx = _patch(monkeypatch)
    ctx.require_reviewer = True
    ctx.requirements = [_requirement(required=True)]
    if reason == "org-missing":
        ctx.depts = [_dept(COLLEGE, name="示范学院")]  # 教研室行缺失
    elif reason == "no-parent":
        ctx.depts = [_dept(COLLEGE, name="示范学院"), _dept(DEPARTMENT, parent_id=None)]
    elif reason == "not-required":
        ctx.requirements = [_requirement(required=False)]
    else:
        ctx.topics[TOPIC] = _topic(form_frequency="on_change")  # 不自动生成

    out = await _call(_Session(exec_queue=[ctx.depts]), payload=_payload())
    assert out.created_tasks == 1


@pytest.mark.asyncio
async def test_review_precheck_blocks_when_reviewer_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """开关开启 + 受影响组织缺审核授权 → 阻断生成并列出组织名（验收 #8）。"""
    ctx = _patch(monkeypatch)
    ctx.require_reviewer = True
    ctx.requirements = [_requirement(required=True)]
    ctx.missing_orgs = [
        {"org_id": DEPARTMENT, "org_name": "教研室A"},
        {"org_id": 999, "org_name": "不相干的组织"},  # 不在受影响集合里，不应出现
    ]
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(exec_queue=[ctx.depts]), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "尚未配置审核授权" in exc.value.message
    assert "教研室A" in exc.value.message
    assert "不相干的组织" not in exc.value.message
