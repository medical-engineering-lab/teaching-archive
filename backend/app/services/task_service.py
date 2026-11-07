"""年度任务服务：生成、任务项管理、批量改派与重算领域。

统计口径（与 `docs/statistics.md` 一致）：
- 应提交 required = 有效任务项数，排除 `waived` / `cancelled`。
- 已提交 submitted = 有效任务项中关联了有效档案的数量；一个任务项挂多份档案只计 1 项，
  因此 `submitted <= required`，完成率恒不超过 100%。
- 待提交 pending = max(required - submitted, 0)。
- 完成率 = completed / required * 100 —— 分子是 **completed（审核通过）**，不是 submitted
  （「提交 ≠ 完成」，见 `completion_rate()`）；`required` 为 0 时记为 **0%**（不是 100%）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import (
    BusinessError,
    ErrorCode,
    bad_request,
    conflict,
    forbidden,
    not_found,
    safe_failure_text,
)
from app.models.archive import Archive
from app.models.department import Department
from app.models.form import ArchiveForm
from app.models.enums import (
    DataScope,
    OperationType,
    ReviewTargetType,
    TaskItemStatus,
    TaskStatus,
)
from app.models.task import (
    AnnualTaskPreset,
    AnnualTaskPresetForm,
    ArchiveAnnualTask,
    ArchiveAnnualTaskItem,
    TaskRequiredForm,
)
from app.repositories import (
    academic_year_repository,
    audit_repository,
    category_repository,
    system_config_repository,
    task_repository,
    user_repository,
)
from app.schemas.tasks import (
    AnnualTaskPresetCreate,
    AnnualTaskPresetFormRead,
    AnnualTaskPresetRead,
    AnnualTaskPresetUpdate,
    AssignRequest,
    AssignResult,
    MyTasksResult,
    PublishRequest,
    PublishResult,
    RequiredFormRead,
    TaskItemCreate,
    TaskItemRead,
    TaskItemUpdate,
    TaskRead,
    TaskReviewRequest,
    TaskUpdate,
)
from app.services import review_grant_service, system_config_service
from app.services.category_service import resolve_requirement

MODULE = "archive_task"
TARGET_TYPE = "archive_annual_task"

# 不计入 required 的终态
ITEM_TERMINAL = frozenset({"waived", "cancelled"})
# 已提交过（提交后、未被退回）：submitted/reviewing/completed
SUBMITTED_STATUSES = frozenset({"submitted", "reviewing", "completed"})
# 待审核：submitted（已提交待受理）/ reviewing（审核中）
REVIEWING_STATUSES = frozenset({"submitted", "reviewing"})
# 审核闭环状态——由显式动作驱动，重算不得改写
REVIEW_LOCKED_STATUSES = frozenset({"submitted", "reviewing", "rejected", "completed"})
# 允许「提交」动作的前置状态
SUBMITTABLE_STATUSES = frozenset({"pending", "overdue", "rejected"})
# 允许「审核（受理/通过/退回）」动作的前置状态
REVIEWABLE_STATUSES = frozenset({"submitted", "reviewing"})
# 未提交（待提交 / 逾期未提交）

EXPORT_HEADERS = [
    "学年",
    "学期",
    "栏目",
    "学院",
    "教研室",
    "应提交",
    "已提交",
    "待审核",
    "已退回",
    "已完成",
    "待提交",
    "逾期",
    "完成率(%)",
    "截止日期",
    "状态",
]


# --------------------------------------------------------------------------- #
# 纯函数（可单测）
# --------------------------------------------------------------------------- #
def derive_item_status(
    *, archive_count: int, deadline: date | None, today: date, current_status: str
) -> str:
    """重算派生任务项状态（Phase 16.4）。

    审核闭环引入后，**提交 ≠ 有档案**：`submitted/reviewing/rejected/completed` 由
    显式动作（提交/受理/通过/退回）驱动，重算**不得改写**；未提交项（pending）在
    截止日期过后标记为 `overdue`。`archive_count` 保留仅为兼容既有调用签名，
    不再决定状态（上传档案只是可提交的前提）。
    """
    if current_status in ITEM_TERMINAL or current_status in REVIEW_LOCKED_STATUSES:
        return current_status
    if deadline is not None and deadline < today:
        return "overdue"
    return "pending"


@dataclass(frozen=True)
class ItemCounts:
    """任务项状态计数：派生统计的单一来源（Phase 16.4 审核闭环）。

    各桶互斥且合计等于 `required`（排除 waived/cancelled）：
    `pending + overdue + reviewing + rejected + completed == required`。
    `submitted` 为"提交过且未被退回" = `reviewing + completed`（展示用，**不是**完成率分子）。
    """

    required: int
    submitted: int
    reviewing: int
    rejected: int
    completed: int
    pending: int
    overdue: int


def compute_counts(statuses: list[str]) -> ItemCounts:
    """按状态计数；required 排除 waived/cancelled，completed 为完成率分子。"""
    return ItemCounts(
        required=sum(1 for s in statuses if s not in ITEM_TERMINAL),
        submitted=sum(1 for s in statuses if s in SUBMITTED_STATUSES),
        reviewing=sum(1 for s in statuses if s in REVIEWING_STATUSES),
        rejected=sum(1 for s in statuses if s == "rejected"),
        completed=sum(1 for s in statuses if s == "completed"),
        pending=sum(1 for s in statuses if s == "pending"),
        overdue=sum(1 for s in statuses if s == "overdue"),
    )



def completion_rate(required: int, completed: int) -> Decimal:
    """完成率：分子是 **completed（审核通过）**，不是 submitted。

    Phase 23（整改方案 v3/v4 · B2）：**required 为 0 记为 0%**——
    此前记为 100% 会让"零数据的空任务"看起来全部完成，与首页 KPI 口径不符。
    正常情况仍为 100 * completed / required（提交 ≠ 完成）。
    """
    if required <= 0:
        return Decimal("0.00")
    rate = Decimal(completed) * Decimal(100) / Decimal(required)
    return rate.quantize(Decimal("0.01"))


@dataclass(frozen=True)
class ChecklistItemState:
    """清单口径的单元状态（6.8①：绑表任务完成率）。"""

    item_status: str
    deadline: date | None
    copies_sum: int  # Σcopies（清单为空时按 1 兜底）
    done_count: int  # 已完成份数（<= copies_sum）


def compute_counts_by_checklist(states: list[ChecklistItemState]) -> ItemCounts:
    """绑表口径（8.12）：应提交份数 = Σcopies × 有效任务项数；完成 = 清单已完成份数。

    桶互斥合计 = required（与任务项口径同构，只是单元从任务项变成份数）：
    每任务项的 done_count 计入 completed；未完成份数跟随任务项状态
    （submitted/reviewing→reviewing、rejected→rejected、逾期→overdue、其余→pending）。
    终态任务项（waived/cancelled）不计。
    """
    required = 0
    completed = 0
    reviewing = 0
    rejected = 0
    overdue = 0
    pending = 0
    for s in states:
        if s.item_status in ITEM_TERMINAL:
            continue
        total = max(s.copies_sum, 1)
        done = min(max(s.done_count, 0), total)
        remain = total - done
        required += total
        completed += done
        if s.item_status in REVIEWING_STATUSES:
            reviewing += remain
        elif s.item_status == "rejected":
            rejected += remain
        elif s.item_status == "overdue":
            overdue += remain
        else:
            pending += remain
    return ItemCounts(
        required=required,
        submitted=reviewing + completed,
        reviewing=reviewing,
        rejected=rejected,
        completed=completed,
        pending=pending,
        overdue=overdue,
    )


# --------------------------------------------------------------------------- #
# 填报周期 → 学期（方案 C 完整版）
# --------------------------------------------------------------------------- #
TERM_ALL = 0
TERM_FIRST = 1
TERM_SECOND = 2

TERM_NAMES: dict[int, str] = {
    TERM_ALL: "全学年",
    TERM_FIRST: "第一学期",
    TERM_SECOND: "第二学期",
}

SEMESTER_FREQUENCY = "semester"
# 不自动生成的周期：需在发布任务时单独建立（用户 2026-09-28 拍板）。
MANUAL_FREQUENCIES = frozenset({"on_change", "first"})


def term_name(term: int) -> str:
    """学期展示名；未知取值回退为全学年。"""
    return TERM_NAMES.get(term, TERM_NAMES[TERM_ALL])


def plan_terms(form_frequency: str | None) -> tuple[int, ...]:
    """填报周期 → 本学年**自动生成**的学期集合（纯函数）。

    - `semester` → 第一/第二学期各一条（各自独立计入年度分母）；
    - `annual` / `na` / 缺省 → 全学年一条；
    - `on_change` / `first` → **不自动生成**（返回空元组），需通过发布任务单独建立。
    """
    frequency = form_frequency or "annual"
    if frequency in MANUAL_FREQUENCIES:
        return ()
    if frequency == SEMESTER_FREQUENCY:
        return (TERM_FIRST, TERM_SECOND)
    return (TERM_ALL,)



def derive_task_status(
    *,
    required: int,
    completed: int,
    deadline: date | None,
    today: date,
    current_status: str,
) -> str:
    """由计数派生任务汇总状态；完成 = `completed`（审核通过）。

    管理员取消状态保持不变。提交/待审核不视为完成。
    """
    if current_status == "cancelled":
        return "cancelled"
    if required <= 0 or completed >= required:
        return "completed"
    if completed > 0:
        return "partial"
    if deadline is not None and deadline < today:
        return "overdue"
    return "pending"


# --------------------------------------------------------------------------- #
# 数据范围
# --------------------------------------------------------------------------- #
def task_scope_filter(principal: Principal) -> dict[str, Any]:
    """任务列表的数据范围过滤参数（只认默认范围，不接数据扩充）。"""
    if principal.data_scope == DataScope.ALL:
        return {}
    if principal.data_scope == DataScope.COLLEGE:
        return {"college_id": principal.college_id} if principal.college_id else {"college_id": -1}
    if principal.data_scope == DataScope.DEPARTMENT:
        return (
            {"department_id": principal.department_id}
            if principal.department_id
            else {"department_id": -1}
        )
    return {"has_item_for_user": principal.user_id}


async def _ensure_task_scope(
    session: AsyncSession, principal: Principal, task: ArchiveAnnualTask
) -> None:
    """任务可见性：组织范围；教师按“任务项负责人”判定。"""
    if principal.data_scope == DataScope.ALL:
        return
    if principal.data_scope == DataScope.COLLEGE and task.college_id == principal.college_id:
        return
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and task.department_id == principal.department_id
    ):
        return
    if principal.data_scope == DataScope.SELF:
        items = await task_repository.list_items(session, task.id)
        if any(i.responsible_user_id == principal.user_id for i in items):
            return
    raise forbidden("超出数据范围，无法操作该任务", ErrorCode.DATA_SCOPE_DENIED)


async def ensure_task_scope(
    session: AsyncSession, principal: Principal, task: ArchiveAnnualTask
) -> None:
    """任务数据范围校验的**公开入口**（供其他服务复用，避免各写一套判定）。"""
    await _ensure_task_scope(session, principal, task)


async def ensure_item_view_rights(
    session: AsyncSession,
    *,
    principal: Principal,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
) -> None:
    """查看任务项**填报内容**的权限（2026-10-01 审核端只读查看专用）。

    放行口径：负责人本人 → 超管 / 数据范围 ALL → 命中该任务项审核链的审核人 →
    具 `form:fill` 且数据范围覆盖该任务的管理员。
    """
    if item.responsible_user_id == principal.user_id:
        return
    if principal.has_permission("task:review") or principal.has_permission("task:manage"):
        if principal.data_scope == DataScope.ALL:
            return
        reviewers = await _reviewers_for_item(session, item=item, task=task)
        if principal.user_id in reviewers:
            return
    if principal.has_permission("form:fill"):
        await ensure_task_scope(session, principal, task)
        return
    raise forbidden("无权查看该任务项的填报内容", ErrorCode.DATA_SCOPE_DENIED)


async def _validate_assignee(
    session: AsyncSession, principal: Principal, user_id: int
) -> None:
    user = await user_repository.get_by_id(session, user_id)
    if user is None:
        raise bad_request("负责人不存在", ErrorCode.USER_NOT_FOUND)
    if user.status != 1:
        raise bad_request("负责人已被禁用", ErrorCode.RESOURCE_DISABLED)
    if principal.data_scope == DataScope.ALL:
        return
    if principal.data_scope == DataScope.COLLEGE and user.college_id == principal.college_id:
        return
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and user.department_id == principal.department_id
    ):
        return
    raise forbidden("负责人超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
async def _task_reads(
    session: AsyncSession, tasks: list[ArchiveAnnualTask]
) -> list[TaskRead]:
    if not tasks:
        return []
    cat_names = await category_repository.get_names(session, [t.category_id for t in tasks])
    topic_ids = [t.topic_id for t in tasks if t.topic_id is not None]
    topic_names = await category_repository.get_names(session, topic_ids)
    dept_names = await user_repository.names_for_departments(
        session, [i for t in tasks for i in (t.college_id, t.department_id)]
    )
    return [
        TaskRead(
            id=t.id,
            year=t.year,
            term=t.term,
            term_name=term_name(t.term),
            category_id=t.category_id,
            category_name=cat_names.get(t.category_id),
            topic_id=t.topic_id,
            topic_name=topic_names.get(t.topic_id) if t.topic_id is not None else None,
            kind=str(getattr(t, "kind", "ANNUAL") or "ANNUAL"),
            bind_mode=str(getattr(t, "bind_mode", "NONE") or "NONE"),
            allow_extra=bool(getattr(t, "allow_extra", True)),
            requirement=getattr(t, "requirement", None),
            college_id=t.college_id,
            college_name=dept_names.get(t.college_id),
            department_id=t.department_id,
            department_name=dept_names.get(t.department_id),
            required_count=t.required_count,
            submitted_count=t.submitted_count,
            completed_count=t.completed_count,
            reviewing_count=t.reviewing_count,
            rejected_count=t.rejected_count,
            overdue_count=t.overdue_count,
            pending_count=t.pending_count,
            completion_rate=float(t.completion_rate),
            deadline=t.deadline,
            status=TaskStatus(t.status),
        )
        for t in tasks
    ]


def _primary_role_code(roles: list[Any]) -> str | None:
    order = {
        "SUPER_ADMIN": 4,
        "COLLEGE_ADMIN": 3,
        "DEPARTMENT_ADMIN": 2,
        "TEACHER": 1,
    }
    if not roles:
        return None
    return max((str(role.code) for role in roles), key=lambda code: order.get(code, 0))


async def _item_reads(
    session: AsyncSession, items: list[ArchiveAnnualTaskItem]
) -> list[TaskItemRead]:
    if not items:
        return []
    user_ids = (
        [i.responsible_user_id for i in items]
        + [i.assigned_by for i in items if i.assigned_by is not None]
        + [i.reviewed_by for i in items if i.reviewed_by is not None]
    )
    labels = await user_repository.user_labels(session, user_ids)
    roles_map = await user_repository.roles_for_users(session, user_ids)
    task_map = await task_repository.get_tasks_by_ids(
        session, sorted({i.task_id for i in items})
    )
    forms_map = await _filled_forms_by_item(session, [i.id for i in items])
    return [
        TaskItemRead(
            id=i.id,
            task_id=i.task_id,
            item_no=i.item_no,
            title=i.title,
            responsible_user_id=i.responsible_user_id,
            responsible_name=labels.get(i.responsible_user_id, (None, None))[1],
            responsible_role=_primary_role_code(roles_map.get(i.responsible_user_id, [])),
            assigned_by=i.assigned_by,
            assigned_by_name=(
                labels.get(i.assigned_by, (None, None))[1] if i.assigned_by is not None else None
            ),
            assigned_by_role=(
                _primary_role_code(roles_map.get(i.assigned_by, []))
                if i.assigned_by is not None
                else None
            ),
            bind_mode=str(getattr(task_map.get(i.task_id), "bind_mode", "NONE") or "NONE"),
            status=TaskItemStatus(i.status),
            deadline=i.deadline,
            submitted_at=i.submitted_at,
            archive_count=i.archive_count,
            remark=i.remark,
            reviewed_by=i.reviewed_by,
            reviewer_name=(
                labels.get(i.reviewed_by, (None, None))[1] if i.reviewed_by is not None else None
            ),
            reviewer_role=(
                _primary_role_code(roles_map.get(i.reviewed_by, []))
                if i.reviewed_by is not None
                else None
            ),
            reviewed_at=i.reviewed_at,
            reject_reason=i.reject_reason,
            filled_forms=forms_map.get(i.id, []),
        )
        for i in items
    ]


async def _sync_task_intent(
    session: AsyncSession,
    *,
    task: ArchiveAnnualTask,
    payload: Any,
    deadline: Any,
    principal: Principal,
) -> None:
    """把本次「下发意图」同步到**已存在**的同键任务上（幂等）。

    2026-10-01 修复：一键派发年度任务预设时，若该 学年+学期+主题+组织 已有任务，
    原实现直接复用旧任务，于是预设里勾的表格、填的任务要求、截止日期全部不生效，
    教师端仍然要自己选表。现在按本次推送覆盖式同步：
    - `bind_mode=SPECIFIED` 时 → 任务改为指定表格，并覆盖式同步应提交清单（copies/sort）；
    - 任务要求 / 截止日期 / 年度或临时类型 → 有传值就同步；
    - `bind_mode=NONE` 时**不**把已指定表格的任务退回“不限表格”（避免误伤）。
    """
    from app.models.task import TaskRequiredForm

    changed = False
    if str(payload.bind_mode) == "SPECIFIED":
        if str(getattr(task, "bind_mode", "NONE") or "NONE") != "SPECIFIED":
            task.bind_mode = "SPECIFIED"
            changed = True
        if bool(getattr(task, "allow_extra", True)) != bool(payload.allow_extra):
            task.allow_extra = bool(payload.allow_extra)
            changed = True

        rows = (
            (
                await session.execute(
                    select(TaskRequiredForm).where(TaskRequiredForm.task_id == task.id)
                )
            )
            .scalars()
            .all()
        )
        existing = {int(r.form_id): r for r in rows}
        wanted = {int(rf.form_id): rf for rf in payload.required_forms}
        for form_id, row in existing.items():
            if form_id not in wanted:
                await session.delete(row)
                changed = True
        for form_id, rf in wanted.items():
            row = existing.get(form_id)
            if row is None:
                session.add(
                    TaskRequiredForm(
                        task_id=task.id,
                        form_id=form_id,
                        copies=rf.copies,
                        sort=rf.sort,
                        created_by=principal.user_id,
                    )
                )
                changed = True
            elif int(row.copies) != int(rf.copies) or int(row.sort) != int(rf.sort):
                row.copies = rf.copies
                row.sort = rf.sort
                changed = True

    if payload.requirement is not None and (task.requirement or None) != payload.requirement:
        task.requirement = payload.requirement
        changed = True
    if payload.deadline is not None and task.deadline != deadline:
        task.deadline = deadline
        changed = True
    if str(getattr(task, "kind", "") or "") != str(payload.task_kind):
        task.kind = str(payload.task_kind)
        changed = True
    if changed:
        task.updated_at = datetime.now(tz=UTC)
    await session.flush()


async def _filled_forms_by_item(
    session: AsyncSession, item_ids: list[int]
) -> dict[int, list[str]]:
    """任务项已填写的表格摘要：`表号 表名`（多份时带 ×n），用于列表展示。

    2026-10-01：不再用「绑表/不绑表」标签，改为在任务项上直接显示**实际提交的表格**。
    """
    if not item_ids:
        return {}
    from collections import Counter

    from app.models.form import ArchiveForm, ArchiveFormData, ArchiveFormInstance
    from app.services import form_service

    rows = (
        await session.execute(
            select(
                ArchiveFormInstance.task_item_id,
                ArchiveForm.form_no,
                ArchiveForm.name,
                ArchiveForm.form_type,
                ArchiveFormData.content,
            )
            .join(ArchiveForm, ArchiveForm.id == ArchiveFormInstance.form_id)
            .outerjoin(
                ArchiveFormData, ArchiveFormData.instance_id == ArchiveFormInstance.id
            )
            .where(ArchiveFormInstance.task_item_id.in_(item_ids))
            .order_by(
                ArchiveFormInstance.task_item_id.asc(),
                ArchiveForm.form_no.asc(),
                ArchiveFormInstance.seq.asc(),
            )
        )
    ).all()

    counters: dict[int, Counter[str]] = {}
    for item_id, form_no, form_name, form_type, content in rows:
        if not form_service.has_content(str(form_type), content):
            continue
        label = f"{form_no} {form_name}".strip()
        counters.setdefault(int(item_id), Counter())[label] += 1

    result: dict[int, list[str]] = {}
    for item_id, counter in counters.items():
        result[item_id] = [
            f"{label}×{count}" if count > 1 else label
            for label, count in sorted(counter.items())
        ]
    return result


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    *,
    target_id: int | None,
    target_name: str | None,
    detail: dict[str, Any] | None,
    meta: dict[str, Any],
) -> None:
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=operation_type,
        target_type=TARGET_TYPE,
        target_id=target_id,
        target_name=target_name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


# --------------------------------------------------------------------------- #
# 重算领域
# --------------------------------------------------------------------------- #
async def recalculate_task(session: AsyncSession, task: ArchiveAnnualTask) -> None:
    """幂等重算任务项 archive_count / 未提交项逾期标记，并重算任务汇总。

    审核闭环状态（submitted/reviewing/rejected/completed）由显式动作驱动，
    重算不改写；`submitted_at` 亦只在提交动作中写入。
    """
    items = await task_repository.list_items(session, task.id)
    counts = await task_repository.archive_counts_by_item(session, [i.id for i in items])
    today = await system_config_service.business_today(session)
    for item in items:
        item.archive_count = counts.get(item.id, 0)
        item.status = derive_item_status(
            archive_count=item.archive_count,
            deadline=item.deadline,
            today=today,
            current_status=item.status,
        )
    # 2026-10-01 口径统一：任务汇总**一律按「任务项个数」**统计
    # （应提交 = 有效任务项数：排除已取消/已豁免/已删除）。
    # 原先绑表任务按“份数”当分母，导致同一个「应提交」在不同任务上含义不同
    # （1 个任务项显示应提交 2），是「统计很怪」的主要原因。
    # 清单份数进度只在任务项内部展示（任务项 → 清单）。
    agg = compute_counts([i.status for i in items])
    task.required_count = agg.required
    task.submitted_count = agg.submitted
    task.completed_count = agg.completed
    task.reviewing_count = agg.reviewing
    task.rejected_count = agg.rejected
    task.overdue_count = agg.overdue
    task.pending_count = agg.pending
    task.completion_rate = completion_rate(agg.required, agg.completed)
    task.status = derive_task_status(
        required=agg.required,
        completed=agg.completed,
        deadline=task.deadline,
        today=today,
        current_status=task.status,
    )
    await session.flush()


async def _get_task(session: AsyncSession, task_id: int) -> ArchiveAnnualTask:
    task = await task_repository.get_task_by_id(session, task_id)
    if task is None:
        raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    return task


async def _get_item(session: AsyncSession, item_id: int) -> ArchiveAnnualTaskItem:
    item = await task_repository.get_item(session, item_id)
    if item is None:
        raise not_found("任务项不存在", ErrorCode.NOT_FOUND)
    return item


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
async def list_tasks(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    term: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    topic_id: int | None = None,
    responsible_user_id: int | None = None,
    overdue_only: bool = False,
    needs_attention: bool = False,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[TaskRead], int]:
    filters = task_scope_filter(principal)
    if college_id is not None:
        if "college_id" in filters and filters["college_id"] != college_id:
            return [], 0
        filters["college_id"] = college_id
    if department_id is not None:
        if "department_id" in filters and filters["department_id"] != department_id:
            return [], 0
        filters["department_id"] = department_id
    items, total = await task_repository.list_tasks(
        session,
        year=year,
        term=term,
        category_id=category_id,
        topic_id=topic_id,
        responsible_user_id=responsible_user_id,
        overdue_only=overdue_only,
        needs_attention=needs_attention,
        status=status,
        page=page,
        page_size=page_size,
        **filters,
    )
    return await _task_reads(session, items), total


async def _count_alive_items(session: AsyncSession, task_id: int) -> int:
    from app.models.task import ArchiveAnnualTaskItem

    return int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveAnnualTaskItem)
            .where(
                ArchiveAnnualTaskItem.task_id == task_id,
                ArchiveAnnualTaskItem.deleted_at.is_(None),
            )
        )
        or 0
    )


async def delete_task(
    session: AsyncSession, *, principal: Principal, task_id: int, meta: dict[str, Any]
) -> None:
    """删除**空任务**（组织级任务壳子）。

    2026-10-01：任务项记录可以删除，但任务本身没有删除入口，导致“界面上没有任务、
    组织却因为任务引用而删不掉”。现在允许删除**没有任何有效任务项**的任务；
    仍有任务项时拒绝，先删任务项记录。档案与任务项数据不受影响。
    """
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    alive = await _count_alive_items(session, task_id)
    if alive > 0:
        raise conflict(
            f"该任务下还有 {alive} 个任务项，请先删除任务项记录再删除任务",
            ErrorCode.CONFLICT,
        )
    task.deleted_at = datetime.now(tz=UTC)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=task.id,
        target_name=f"任务 {task.id}（{task.year} {task.term}）",
        detail={"empty_task": True},
        meta=meta,
    )


async def cleanup_empty_tasks(session: AsyncSession, *, principal: Principal, meta: dict[str, Any]) -> int:
    """批量清理空任务（无任何有效任务项），便于清理测试数据 / 释放组织引用。"""
    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem

    tasks = (
        (
            await session.execute(
                select(ArchiveAnnualTask).where(ArchiveAnnualTask.deleted_at.is_(None))
            )
        )
        .scalars()
        .all()
    )
    alive_subq = (
        select(ArchiveAnnualTaskItem.task_id)
        .where(
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTaskItem.task_id.is_not(None),
        )
        .distinct()
    )
    # 取所有“仍有有效任务项”的任务 id，其余即为空任务
    busy_ids = {int(row) for row in (await session.execute(alive_subq)).scalars().all()}
    now = datetime.now(tz=UTC)
    removed = 0
    for task in tasks:
        if int(task.id) in busy_ids:
            continue
        task.deleted_at = now
        removed += 1
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=None,
        target_name=f"清理空任务 {removed} 条",
        detail={"removed": removed},
        meta=meta,
    )
    return removed


async def recalculate_all_tasks(session: AsyncSession) -> int:
    """统计自检：把所有任务的汇总字段按任务项明细重算一遍（超管一次性修复）。"""
    from app.models.task import ArchiveAnnualTask

    tasks = (
        (
            await session.execute(
                select(ArchiveAnnualTask).where(ArchiveAnnualTask.deleted_at.is_(None))
            )
        )
        .scalars()
        .all()
    )
    for task in tasks:
        await recalculate_task(session, task)
    return len(tasks)


async def get_task(session: AsyncSession, *, principal: Principal, task_id: int) -> TaskRead:
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    reads = await _task_reads(session, [task])
    return reads[0]


async def list_task_items(
    session: AsyncSession, *, principal: Principal, task_id: int
) -> list[TaskItemRead]:
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    items = await task_repository.list_items(session, task_id)
    return await _item_reads(session, items)


async def my_tasks(
    session: AsyncSession, *, principal: Principal, year: int | None = None
) -> MyTasksResult:
    tasks = await task_repository.list_tasks_for_user(session, principal.user_id, year=year)
    items = await task_repository.list_items_for_user(session, principal.user_id)
    # 2026-10-01 修复：被退回（rejected）的任务项必须回到「我的任务项」重新提交；
    # 同时把已提交/待审核也列出，负责人能看到自己的件在谁手上（无可执行操作）。
    pending_items = [
        i
        for i in items
        if i.status in {"pending", "overdue", "rejected", "submitted", "reviewing"}
    ]
    status_order = {"rejected": 0, "overdue": 1, "pending": 2, "submitted": 3, "reviewing": 4}
    pending_items.sort(
        key=lambda i: (
            status_order.get(str(i.status), 9),
            i.deadline or date.max,
            i.id,
        )
    )
    if principal.has_permission("task:publish"):
        published_items = await task_repository.list_items_assigned_by(session, principal.user_id)
        published_tasks = await task_repository.get_tasks_by_ids(
            session, sorted({item.task_id for item in published_items})
        )
    else:
        published_items = []
        published_tasks = {}
    from app.services import archive_service

    grant_list = await review_grant_service.active_grants_for_user(
        session, user_id=principal.user_id
    )
    return MyTasksResult(
        tasks=await _task_reads(session, tasks),
        is_reviewer=bool(grant_list),
        items=await _item_reads(session, pending_items),
        published_items=await _item_reads(session, published_items),
        published_tasks=await _task_reads(session, list(published_tasks.values())),
        review_items=await _item_reads(session, await _reviewable_items(session, principal)),
        review_archives=await archive_service.list_reviewable_archives(
            session, principal=principal
        ),
    )


async def _roles_of_user(session: AsyncSession, user_id: int) -> list[str]:
    """用户角色码；无角色按教师层级处理（resolve_reviewers 的默认口径）。"""
    roles = await user_repository.roles_for_users(session, [user_id])
    return [str(role.code) for role in roles.get(user_id, [])]


async def _reviewers_for_item(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
    responsible_roles: list[str] | None = None,
) -> set[int]:
    """按负责人层级与 review_grant 解析实际审核人。

    不能按“当前登录人数据范围”直接放行，否则研究室管理员会看到学院/超管提交项。
    """
    roles = responsible_roles
    if roles is None:
        roles = await _roles_of_user(session, item.responsible_user_id)
    reviewers = await review_grant_service.resolve_reviewers(
        session,
        roles=roles,
        college_id=task.college_id,
        department_id=task.department_id,
        submitter_id=item.responsible_user_id,
        responsible_user_id=item.responsible_user_id,
        target_type=str(ReviewTargetType.TASK_ITEM),
    )
    return set(reviewers)


async def _reviewable_items(
    session: AsyncSession, principal: Principal
) -> list[ArchiveAnnualTaskItem]:
    """待我审核：只返回 review_grant 审核链真正解析给当前用户的项。

    规则与通知、审核动作完全共用 review_grant_service.resolve_reviewers：
    教师→教研室授权人；教研室管理员→学院授权人；学院管理员→超管池；超管→免审。
    因此下级审核人不会看到上级提交项。
    """
    # 2026-10-01：**审核权完全由「审核授权」决定**（与职务/角色/数据范围无关）：
    # 只要被超管指定为某学院/某教研室的审核人，就能进入待审队列（自审仍禁止）。
    grants = await review_grant_service.active_grants_for_user(
        session, user_id=principal.user_id
    )
    if not grants:
        return []
    college_ids = {
        int(g.org_id) for g in grants if str(g.scope_level or "") == "COLLEGE_ADMIN"
    }
    room_ids = {
        int(g.org_id) for g in grants if str(g.scope_level or "") == "ROOM_TEACHER"
    }
    if not college_ids and not room_ids:
        return []
    candidates = await task_repository.list_reviewable_items(
        session,
        exclude_user_id=principal.user_id,
        limit=300,
    )
    if not candidates:
        return []
    task_map = await task_repository.get_tasks_by_ids(
        session, list({item.task_id for item in candidates})
    )
    roles_map = await user_repository.roles_for_users(
        session, list({item.responsible_user_id for item in candidates})
    )
    reviewer_cache: dict[tuple[int, int, int], set[int]] = {}
    result: list[ArchiveAnnualTaskItem] = []
    for item in candidates:
        task = task_map.get(item.task_id)
        if task is None:
            continue
        # 只保留落在本人审核授权组织内的项：学院层级=整院，教研室层级=本教研室
        if int(task.college_id) not in college_ids and int(task.department_id) not in room_ids:
            continue
        cache_key = (item.responsible_user_id, int(task.college_id), int(task.department_id))
        if cache_key not in reviewer_cache:
            responsible_roles = [
                str(role.code) for role in roles_map.get(item.responsible_user_id, [])
            ]
            reviewer_cache[cache_key] = await _reviewers_for_item(
                session,
                item=item,
                task=task,
                responsible_roles=responsible_roles,
            )
        if principal.user_id in reviewer_cache[cache_key]:
            result.append(item)
            if len(result) >= 100:
                break
    return result


# --------------------------------------------------------------------------- #
# 任务属性与任务项
# --------------------------------------------------------------------------- #
async def update_task(
    session: AsyncSession,
    *,
    principal: Principal,
    task_id: int,
    payload: TaskUpdate,
    meta: dict[str, Any],
) -> TaskRead:
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        if key == "status" and value is not None:
            value = value.value if hasattr(value, "value") else value
        setattr(task, key, value)
    # 截止日期变化需要同步任务项重新判定逾期
    if "deadline" in data:
        for item in await task_repository.list_items(session, task.id):
            if item.deadline is None:
                item.deadline = task.deadline
    await session.flush()
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=task.id,
        target_name=f"任务 {task.id}",
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    reads = await _task_reads(session, [task])
    return reads[0]


async def recalculate(
    session: AsyncSession, *, principal: Principal, task_id: int, meta: dict[str, Any]
) -> TaskRead:
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=task.id,
        target_name=f"任务 {task.id}",
        detail={"recalculated": True},
        meta=meta,
    )
    reads = await _task_reads(session, [task])
    return reads[0]


async def create_item(
    session: AsyncSession,
    *,
    principal: Principal,
    task_id: int,
    payload: TaskItemCreate,
    meta: dict[str, Any],
) -> TaskItemRead:
    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    await _validate_assignee(session, principal, payload.responsible_user_id)
    item_no = await task_repository.max_item_no(session, task.id) + 1
    created = await task_repository.create_item(
        session,
        task_id=task.id,
        item_no=item_no,
        title=payload.title,
        responsible_user_id=payload.responsible_user_id,
        assigned_by=principal.user_id,
        assigned_at=datetime.now(tz=UTC),
        status="pending",
        deadline=payload.deadline or task.deadline,
        archive_count=0,
        remark=payload.remark,
    )
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        target_id=task.id,
        target_name=f"任务 {task.id}",
        detail={"item_no": item_no},
        meta=meta,
    )
    reads = await _item_reads(session, [created])
    return reads[0]


async def _ensure_submit_rights(
    session: AsyncSession,
    principal: Principal,
    task: ArchiveAnnualTask,
    item: ArchiveAnnualTaskItem,
) -> None:
    """提交权限：任务项负责人本人，或持有 `task:submit` 且在数据范围内的管理员。

    Phase 23 阶段四 4.3：从 `task:manage` 独立为 `task:submit`（授予教师）；
    非负责人仍须落在数据范围内（教师 SELF → 仅本人，等同负责人分支）。
    """
    if item.responsible_user_id == principal.user_id:
        return
    if "task:submit" in principal.permissions:
        await _ensure_task_scope(session, principal, task)
        return
    raise forbidden("只有负责人本人或具备提交权限的管理员可以提交", ErrorCode.PERMISSION_DENIED)


async def submit_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    meta: dict[str, Any],
) -> TaskItemRead:
    """提交任务项进入审核（Phase 16.4）。**提交 ≠ 完成**，通过审核才计入完成率。"""
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_submit_rights(session, principal, task, item)
    if item.status not in SUBMITTABLE_STATUSES:
        raise bad_request(
            f"当前状态（{item.status}）不可提交；仅待提交/逾期/已退回可提交",
            ErrorCode.INVALID_PARAMETER,
        )
    counts = await task_repository.archive_counts_by_item(session, [item.id])
    if counts.get(item.id, 0) <= 0:
        # Phase 18 放宽：无档案时允许走在线表单路径（内容必填完整即可）
        from app.services import form_service  # 延迟导入避免循环依赖

        reason = await form_service.submit_block_reason(session, task=task, item=item)
        if reason:
            raise bad_request(reason, ErrorCode.INVALID_PARAMETER)
    # 2026-10-01：提交时清理空表 —— 不绑表任务可以自选多张表，挑开没填的空表
    # 不应该出现在审核与归档里（有附件/成果 PDF 的实例保留）。
    from app.services import form_service as _form_service

    pruned_instance_ids = await _form_service.prune_empty_instances(
        session, task_item_id=item.id
    )
    submitted_at = datetime.now(tz=UTC)
    item.status = str(TaskItemStatus.SUBMITTED)
    if item.submitted_at is None:
        item.submitted_at = submitted_at
    responsible_roles = await _roles_of_user(session, item.responsible_user_id)
    reviewers = await _reviewers_for_item(
        session,
        item=item,
        task=task,
        responsible_roles=responsible_roles,
    )
    # 免审直通（审核链 v2）：解析不到审核人即视为无人审核 → 直接 completed；
    # 不进入审核池、不提醒下级审核人（覆盖超管/学院管理员/未配置授权三种情形）。
    auto_approved = not reviewers
    if auto_approved:
        item.status = str(TaskItemStatus.COMPLETED)
        item.reject_reason = None
        item.reviewed_by = item.responsible_user_id
        item.reviewed_at = submitted_at
    await recalculate_task(session, task)
    # 事件通知：提交进入审核 → 提醒数据范围覆盖该任务的审核人（Phase 16.6，与本事务同提交）
    from app.services import notification_service  # 延迟导入：notification_service 反向依赖本模块

    if auto_approved:
        # 免审直通仍需尽力生成 PDF / 归档；失败不回滚任务完成状态。
        try:
            _pdf_detail, pdfs = await _generate_pdf_on_approve(
                session, item=item, principal=principal
            )
            await _archive_on_approve(
                session,
                item=item,
                task=task,
                principal=principal,
                pdfs=pdfs,
                auto_archive=True,   # 免审直通：直接入库
            )
        except Exception:  # noqa: BLE001 - 与人工审核同口径，归档失败不阻断
            pass
    else:
        await notification_service.notify_submitted(
            session,
            item=item,
            task=task,
            submitted_at=submitted_at,
            actor_id=principal.user_id,
        )
    await _audit(
        session,
        principal,
        OperationType.SUBMIT,
        target_id=task.id,
        target_name=f"任务 {task.id} / 任务项 {item.item_no}",
        detail={
            "item_id": item.id,
            "item_no": item.item_no,
            "status": item.status,
            "auto_approved": auto_approved,
            "pruned_empty_instances": pruned_instance_ids,
        },
        meta=meta,
    )
    reads = await _item_reads(session, [item])
    return reads[0]


async def review_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    payload: TaskReviewRequest,
    meta: dict[str, Any],
) -> TaskItemRead:
    """审核任务项：受理(start) / 通过(approve) / 退回(reject)。SELF 不得自审。

    退回必须填写 `reject_reason`（schema 层校验）；通过后置 `completed` 并清空退回原因。
    通过后成果**自动归档入库**（8.9 流水线：档案 archived + PDF 主件入版本链；尽力而为不阻断）；
    退回时已归档成果拉回 draft。
    """
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    # 2026-10-01：不再要求角色权限码 / 组织数据范围——审核链命中即可审（与职务无关）
    if item.responsible_user_id == principal.user_id:
        raise forbidden("不能审核本人负责的任务项", ErrorCode.PERMISSION_DENIED)
    reviewers = await _reviewers_for_item(session, item=item, task=task)
    if principal.user_id not in reviewers:
        raise forbidden("该任务项不在你的审核授权范围", ErrorCode.PERMISSION_DENIED)
    if item.status not in REVIEWABLE_STATUSES:
        raise bad_request(
            f"当前状态（{item.status}）不可审核；仅已提交/待审核可审核",
            ErrorCode.INVALID_PARAMETER,
        )
    now = datetime.now(tz=UTC)
    pdf_detail: dict[str, Any] = {}
    if payload.action == "start":
        item.status = str(TaskItemStatus.REVIEWING)
    elif payload.action == "approve":
        item.status = str(TaskItemStatus.COMPLETED)
        item.reject_reason = None
        item.reviewed_by = principal.user_id
        item.reviewed_at = now
    else:
        item.status = str(TaskItemStatus.REJECTED)
        item.reject_reason = payload.reject_reason
        item.reviewed_by = principal.user_id
        item.reviewed_at = now
    await recalculate_task(session, task)
    if payload.action == "approve":
        # Phase 21：审核通过自动生成归档 PDF（尽力而为，不阻断审核）。
        # 有表单实例才生成；失败（如 LibreOffice 不可用）记入审计并可经生成端点幂等重试。
        pdf_detail, pdfs = await _generate_pdf_on_approve(
            session, item=item, principal=principal
        )
        # 6.7（8.9 流水线 ④）：成果自动归档入库（尽力而为；退回重提复用同一档案）
        try:
            pdf_detail.update(
                await _archive_on_approve(
                    session, item=item, task=task, principal=principal, pdfs=pdfs
                )
            )
        except Exception as exc:  # noqa: BLE001 - 归档失败不回滚审核事务
            # Phase 62：与 `pdf_error` 同口径 —— 只给安全文案，驱动/SQL 原文不进响应
            pdf_detail["archive_error"] = safe_failure_text(exc, subject="归档")
    if payload.action == "reject":
        # 6.7（8.9 流水线 ⑤）：退回时已归档成果拉回 draft（尽力而为）
        try:
            await _demote_archive_on_reject(session, item=item)
        except Exception:  # noqa: BLE001 - 不阻断退回
            pass
        # 事件通知：退回给负责人（含原因），与本事务同提交
        from app.services import notification_service  # 延迟导入避免循环依赖

        await notification_service.notify_rejected(
            session,
            item=item,
            task=task,
            reject_reason=item.reject_reason,
            reviewed_at=now,
        )
    await _audit(
        session,
        principal,
        OperationType.REVIEW,
        target_id=task.id,
        target_name=f"任务 {task.id} / 任务项 {item.item_no}",
        detail={
            "item_id": item.id,
            "item_no": item.item_no,
            "action": payload.action,
            "status": item.status,
            "reject_reason": payload.reject_reason,
            **pdf_detail,
        },
        meta=meta,
    )
    reads = await _item_reads(session, [item])
    return reads[0]


async def withdraw_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    meta: dict[str, Any],
) -> TaskItemRead:
    """撤回任务项（6.4 层级管理，管理动作 `task:manage`）：submitted/reviewing → pending。

    与审核退回的区别：退回是审核动作（`task:review`、必填原因、进 `rejected`）；
    撤回是管理动作（`task:manage`、无原因、回 `pending` 可重新填报提交）。
    `submitted_at` 保留（首提历史）；`completed` 不可撤回（成果已定）。
    """
    if not principal.has_permission("task:manage"):
        raise forbidden("仅 task:manage 可撤回任务项", ErrorCode.PERMISSION_DENIED)
    if principal.data_scope == DataScope.SELF:
        raise forbidden("SELF 数据范围不可撤回他人任务项", ErrorCode.PERMISSION_DENIED)
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    if item.status not in (str(TaskItemStatus.SUBMITTED), str(TaskItemStatus.REVIEWING)):
        raise bad_request(
            f"当前状态（{item.status}）不可撤回；仅已提交/待审核可撤回",
            ErrorCode.INVALID_PARAMETER,
        )
    previous = item.status
    item.status = str(TaskItemStatus.PENDING)
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=task.id,
        target_name=f"任务 {task.id} / 任务项 {item.item_no}",
        detail={"item_id": item.id, "action": "withdraw", "previous_status": previous},
        meta=meta,
    )
    reads = await _item_reads(session, [item])
    return reads[0]


async def publish_tasks(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: PublishRequest,
    meta: dict[str, Any],
) -> PublishResult:
    """发布任务（8.5 向导 / 阶段六 6.5）：每个「主题 × 组织」1 个任务，任务项按去重成员生成。

    - 主题必须为未停用的顶层栏目节点；成员须在操作者数据范围内（复用 `_validate_assignee`）；
    - 幂等键「学年+学期+主题+组织」：任务已存在则只补缺失成员的任务项；
    - 与旧「按栏目生成」并存：旧路径下线（6.8）后再收口 topic 唯一键。
    """
    from app.repositories import form_catalog_repository

    year_record = await academic_year_repository.get_by_start_year(session, payload.year)
    if year_record is None:
        raise bad_request("目标学年不存在，请先创建学年", ErrorCode.ACADEMIC_YEAR_NOT_FOUND)
    if year_record.status != 1:
        raise bad_request("目标学年已禁用", ErrorCode.RESOURCE_DISABLED)

    topics = await form_catalog_repository.get_categories_by_ids(session, payload.topic_ids)
    ordered_topic_ids = list(dict.fromkeys(payload.topic_ids))
    for tid in ordered_topic_ids:
        topic = topics.get(tid)
        if topic is None or topic.deleted_at is not None or topic.status != 1:
            raise bad_request(f"主题不存在或已停用：{tid}", ErrorCode.INVALID_PARAMETER)
        if topic.level != 1:
            raise bad_request(f"{topic.name} 不是顶层主题", ErrorCode.INVALID_PARAMETER)

    if payload.bind_mode == "SPECIFIED":
        if not payload.required_forms:
            raise bad_request("绑表模式须至少勾选一张表", ErrorCode.INVALID_PARAMETER)
        from app.models.form import ArchiveForm

        rids = {rf.form_id for rf in payload.required_forms}
        active = (
            await session.execute(
                select(ArchiveForm.id).where(ArchiveForm.id.in_(rids), ArchiveForm.status == 1)
            )
        ).scalars().all()
        if len(active) != len(rids):
            raise bad_request("存在无效或已停用的表单", ErrorCode.INVALID_PARAMETER)

    member_ids = list(dict.fromkeys(payload.member_ids))
    members = []
    skipped_details: list[dict[str, Any]] = []
    for uid in member_ids:
        try:
            await _validate_assignee(session, principal, uid)
        except BusinessError as exc:
            skipped_details.append(
                {"user_id": uid, "reason": str(exc.message) if hasattr(exc, "message") else str(exc)}
            )
            continue
        member = await user_repository.get_by_id(session, uid)
        if member is None:  # pragma: no cover - _validate_assignee 已保证
            skipped_details.append({"user_id": uid, "reason": "人员不存在"})
            continue
        members.append(member)

    # 成员按组织分组；未归属教研室者跳过（任务是组织级的）
    groups: dict[tuple[int, int], list[Any]] = {}
    for member in members:
        if member.department_id is None or member.college_id is None:
            skipped_details.append(
                {"user_id": member.id, "reason": "未归属学院/教研室，无法成组"}
            )
            continue
        groups.setdefault((int(member.college_id), int(member.department_id)), []).append(member)

    deadline = payload.deadline or year_record.end_date
    created_tasks = 0
    created_items = 0
    task_ids: list[int] = []

    # 审核链前置校验（与旧 generate 同款；task.require_reviewer 开启时拦截缺审核人的组织）
    org_pairs: list[tuple[Any, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    dept_ids = {k[1] for k in groups} | {k[0] for k in groups}
    all_depts = (
        await session.execute(
            select(Department).where(Department.id.in_(dept_ids or {0}))
        )
    ).scalars().all()
    dept_by_id = {int(d.id): d for d in all_depts}
    for (college_id, department_id), _group in groups.items():
        key = (int(college_id), int(department_id))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        room = dept_by_id.get(department_id)
        college = dept_by_id.get(college_id)
        if room is None or college is None or room.parent_id is None:
            continue
        org_pairs.append((college, room))
    await _review_chain_precheck(
        session,
        pairs=org_pairs,
        categories=[topics[tid] for tid in ordered_topic_ids],
        year=payload.year,
        requirement_cache={},
    )

    for topic_id in ordered_topic_ids:
        topic = topics[topic_id]
        for (college_id, department_id), group in groups.items():
            task = await task_repository.get_task_by_topic_scope(
                session,
                year=payload.year,
                term=payload.term,
                topic_id=topic_id,
                college_id=college_id,
                department_id=department_id,
            )
            if task is None:
                task = await task_repository.create_task(
                    session,
                    year=payload.year,
                    term=payload.term,
                    category_id=topic_id,
                    topic_id=topic_id,
                    college_id=college_id,
                    department_id=department_id,
                    required_count=0,
                    submitted_count=0,
                    pending_count=0,
                    completion_rate=Decimal("0"),
                    deadline=deadline,
                    status="pending",
                    kind=str(payload.task_kind),
                    bind_mode=str(payload.bind_mode),
                    allow_extra=payload.allow_extra,
                    requirement=payload.requirement,
                )
                created_tasks += 1
                if payload.bind_mode == "SPECIFIED":
                    for rf in payload.required_forms:
                        session.add(
                            TaskRequiredForm(
                                task_id=task.id,
                                form_id=rf.form_id,
                                copies=rf.copies,
                                sort=rf.sort,
                                created_by=principal.user_id,
                            )
                        )
            else:
                # 2026-10-01 修复：同「学年+学期+主题+组织」已存在任务时，原实现直接复用、
                # 不同步本次下发意图，导致年度任务预设里配好的「表格要求 / 任务要求 /
                # 截止日期」不生效——教师端点「在线填报」仍然被要求自己选表。
                await _sync_task_intent(
                    session,
                    task=task,
                    payload=payload,
                    deadline=deadline,
                    principal=principal,
                )
            if task.id not in task_ids:
                task_ids.append(task.id)
            existing = await task_repository.list_items(session, task.id)
            existing_uids = {i.responsible_user_id for i in existing}
            next_no = await task_repository.max_item_no(session, task.id)
            for member in group:
                if member.id in existing_uids and not payload.force_add:
                    skipped_details.append(
                        {"user_id": member.id, "reason": "目标主题下已有该成员任务项"}
                    )
                    continue
                next_no += 1
                created_items += 1
                await task_repository.create_item(
                    session,
                    task_id=task.id,
                    item_no=next_no,
                    title=payload.name or f"{topic.name}-{member.real_name}-{next_no}",
                    responsible_user_id=member.id,
                    assigned_by=principal.user_id,
                    assigned_at=datetime.now(tz=UTC),
                    status="pending",
                    deadline=deadline,
                    archive_count=0,
                    remark=None,
                )
            await recalculate_task(session, task)

    # 2026-10-01：跳过原因带人员姓名（原先只有 user_id，前端无法直接读）
    if skipped_details:
        skipped_ids = sorted({int(entry["user_id"]) for entry in skipped_details})
        skipped_labels = await user_repository.user_labels(session, skipped_ids)
        for entry in skipped_details:
            account, real = skipped_labels.get(int(entry["user_id"]), (None, None))
            entry["name"] = real or account

    await _audit(
        session,
        principal,
        OperationType.CREATE,
        target_id=None,
        target_name=f"{payload.year} 发布任务（{len(ordered_topic_ids)} 主题）",
        detail={
            "topic_ids": ordered_topic_ids,
            "member_ids": member_ids,
            "created_tasks": created_tasks,
            "created_items": created_items,
            "skipped_members": len(skipped_details),
            "skipped_details": skipped_details,
        },
        meta=meta,
    )
    from app.schemas.tasks import PublishResult

    return PublishResult(
        created_tasks=created_tasks,
        created_items=created_items,
        skipped_members=len(skipped_details),
        task_ids=task_ids,
        skipped_details=skipped_details,
    )


# --------------------------------------------------------------------------- #
# 6.6 应提交清单（8.12）
# --------------------------------------------------------------------------- #
async def _form_instance_done_count(
    session: AsyncSession, *, item_id: int, form_id: int
) -> int:
    """该任务项上此表**非空内容实例**的份数（8.12 增补：copies 严格校验的分子）。"""
    from app.models.form import ArchiveFormData, ArchiveFormInstance

    rows = (
        await session.execute(
            select(ArchiveFormData.content)
            .join(ArchiveFormInstance, ArchiveFormInstance.id == ArchiveFormData.instance_id)
            .where(
                ArchiveFormInstance.task_item_id == item_id,
                ArchiveFormInstance.form_id == form_id,
            )
        )
    ).all()
    count = 0
    for (content,) in rows:
        if content is None:
            continue
        if isinstance(content, dict):
            rows_ = content.get("rows")
            if isinstance(rows_, list):
                if len(rows_) > 0:
                    count += 1
            elif len(content) > 0:
                count += 1
        else:
            count += 1
    return count


async def _form_instance_done(session: AsyncSession, *, item_id: int, form_id: int) -> bool:
    """该任务项上此表是否已有非空内容实例（兼容旧判定：至少 1 份）。"""
    return await _form_instance_done_count(session, item_id=item_id, form_id=form_id) > 0


async def missing_required_forms(session: AsyncSession, *, item_id: int) -> list[str]:
    """绑表校验（8.12 提交规则 0）：返回未完成清单项的「表号 表名 (x/copies)」列表。

    done 判定 = 非空实例份数 >= copies（8.12 实施增补：copies>1 须交满）。
    """
    item = await _get_item(session, item_id)
    entries = (
        await session.execute(
            select(TaskRequiredForm, ArchiveForm)
            .join(ArchiveForm, ArchiveForm.id == TaskRequiredForm.form_id)
            .where(TaskRequiredForm.task_id == item.task_id)
            .order_by(TaskRequiredForm.sort.asc(), TaskRequiredForm.id.asc())
        )
    ).all()
    missing: list[str] = []
    for entry, form in entries:
        done = await _form_instance_done_count(session, item_id=item_id, form_id=form.id)
        if done < entry.copies:
            missing.append(f"{form.form_no} {form.name}（{done}/{entry.copies}）")
    return missing


async def list_required_forms(
    session: AsyncSession, *, principal: Principal, item_id: int
) -> list[RequiredFormRead]:
    """执行人视角的应提交清单（含每项完成状态）。"""
    from app.models.form import ArchiveForm

    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    entries = (
        await session.execute(
            select(TaskRequiredForm, ArchiveForm)
            .join(ArchiveForm, ArchiveForm.id == TaskRequiredForm.form_id)
            .where(TaskRequiredForm.task_id == item.task_id)
            .order_by(TaskRequiredForm.sort.asc(), TaskRequiredForm.id.asc())
        )
    ).all()
    out: list[RequiredFormRead] = []
    for entry, form in entries:
        done_count = await _form_instance_done_count(
            session, item_id=item.id, form_id=form.id
        )
        out.append(
            RequiredFormRead(
                form_id=form.id,
                form_no=form.form_no,
                form_name=form.name,
                copies=entry.copies,
                sort=entry.sort,
                done=done_count >= entry.copies,
                done_count=done_count,
            )
        )
    return out


async def replace_required_forms(
    session: AsyncSession,
    *,
    principal: Principal,
    task_id: int,
    items: list[Any],
    meta: dict[str, Any],
) -> list[RequiredFormRead]:
    """整体替换应提交清单（管理动作）。

    8.12 调整规则：已有实例的项**不可删除**（需先撤回对应提交）；可新增、可改份数。
    """
    from app.models.form import ArchiveForm, ArchiveFormInstance

    task = await _get_task(session, task_id)
    await _ensure_task_scope(session, principal, task)
    form_ids = list(dict.fromkeys(item.form_id for item in items))
    if len(form_ids) != len(items):
        # DR-003 点1（2026-10-14 裁决）：同一 form_id 出现两次 = 协议误用 → 400 拒绝；
        # 份数用 copies 表达。不隐式合并（会掩盖客户端 bug）、不加多行。
        raise bad_request(
            "同一张表只能出现一次，份数请用 copies 表达", ErrorCode.INVALID_PARAMETER
        )
    existing = (
        await session.execute(
            select(TaskRequiredForm).where(TaskRequiredForm.task_id == task_id)
        )
    ).scalars().all()
    # DR-003 点2（2026-10-14 裁决）：409 文案必须带「表号 表名」——查表集合扩为
    # 保留项 ∪ 现有项（被移除项也要取得到表单名）；但下方「不存在/停用 → 400」
    # 的校验循环仍只走 form_ids，不要跟着扩大。
    lookup_ids = list(dict.fromkeys(form_ids + [old.form_id for old in existing]))
    forms = {
        f.id: f
        for f in (
            await session.execute(
                select(ArchiveForm).where(
                    ArchiveForm.id.in_(lookup_ids), ArchiveForm.status == 1
                )
            )
        ).scalars()
    }
    for fid in form_ids:
        if fid not in forms:
            raise bad_request(f"表单不存在或已停用：{fid}", ErrorCode.INVALID_PARAMETER)

    new_ids = set(form_ids)
    removed_with_usage: list[str] = []
    task_item_ids = [
        i.id
        for i in await task_repository.list_items(session, task_id)
    ]
    for old in existing:
        if old.form_id in new_ids:
            continue
        used = (
            await session.execute(
                select(ArchiveFormInstance.id)
                .where(
                    ArchiveFormInstance.task_item_id.in_(task_item_ids or [0]),
                    ArchiveFormInstance.form_id == old.form_id,
                )
                .limit(1)
            )
        ).first()
        if used is not None:
            form = forms.get(old.form_id)
            form_label = f"{form.form_no} {form.name}" if form else str(old.form_id)
            removed_with_usage.append(form_label)
    if removed_with_usage:
        raise conflict(
            "以下清单项已有提交实例，不可删除（需先撤回对应提交）："
            + "、".join(removed_with_usage),
            ErrorCode.CONFLICT,
        )

    await session.execute(
        TaskRequiredForm.__table__.delete().where(TaskRequiredForm.task_id == task_id)
    )
    for item in sorted(items, key=lambda x: (x.sort, x.form_id)):
        session.add(
            TaskRequiredForm(
                task_id=task_id,
                form_id=item.form_id,
                copies=item.copies,
                sort=item.sort,
                created_by=principal.user_id,
            )
        )
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=task.id,
        target_name=f"任务 {task.id} 应提交清单",
        detail={"action": "required_forms_update", "form_ids": form_ids},
        meta=meta,
    )
    return await list_required_forms_for_task(session, task_id=task_id, item_id=None)


async def list_required_forms_for_task(
    session: AsyncSession, *, task_id: int, item_id: int | None
) -> list[RequiredFormRead]:
    """管理视角：任务的应提交清单（done 以 item_id 为准，可为 None → 全 False）。"""
    from app.models.form import ArchiveForm

    entries = (
        await session.execute(
            select(TaskRequiredForm, ArchiveForm)
            .join(ArchiveForm, ArchiveForm.id == TaskRequiredForm.form_id)
            .where(TaskRequiredForm.task_id == task_id)
            .order_by(TaskRequiredForm.sort.asc(), TaskRequiredForm.id.asc())
        )
    ).all()
    out: list[RequiredFormRead] = []
    for entry, form in entries:
        done = (
            await _form_instance_done(session, item_id=item_id, form_id=form.id)
            if item_id is not None
            else False
        )
        out.append(
            RequiredFormRead(
                form_id=form.id,
                form_no=form.form_no,
                form_name=form.name,
                copies=entry.copies,
                sort=entry.sort,
                done=done,
            )
        )
    return out


def archive_no_candidate(topic_code: str, year: int, org_code: str, seq: int) -> str:
    """纯函数：自动档案编号 {主题代码}-{学年}-{组织代码}-{流水号}（8.9）。"""
    return f"{topic_code}-{year}-{org_code}-{seq:03d}"


async def _archive_on_approve(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
    principal: Principal,
    pdfs: list[Any] | None = None,
    auto_archive: bool = False,
) -> dict[str, Any]:
    """6.7（8.9）：任务项审核通过 → 成果档案入库（**尽力而为，失败不阻断审核**）。

    - Phase 31 状态收口：**审核通过即归档完成，结果恒为 `archived`**，
      不再有「待归档」二次确认（原 `archive.auto_archive_on_task_approve`
      配置分支整体删除）；
    - 已有档案：draft/submitted → archived（退回重提复用同一档案）；
    - 无档案：创建 archive（元数据自任务继承 + 自动编号）；
    - **2026-10-01**：一次归档该任务项下**所有已填写表格**的 PDF（各占一个版本，
      第 1 个为当前版本），空表不生成 PDF、不入库；
    - 归档后重算任务（archive 计数变化）。
    """
    from app.core.storage_drivers import get_storage_driver
    from app.repositories import archive_file_repository, archive_repository

    topic_id = getattr(task, "topic_id", None)
    topic = None
    if topic_id is not None:
        from app.models.category import ArchiveCategory

        topic = (
            await session.execute(
                select(ArchiveCategory).where(ArchiveCategory.id == topic_id)
            )
        ).scalar_one_or_none()
    if topic is None:
        return {"archive_error": "任务未绑定主题，无法自动归档"}

    departments = (
        await session.execute(
            select(Department).where(
                Department.id.in_([task.college_id, task.department_id])
            )
        )
    ).scalars().all()
    dept_by_id = {int(d.id): d for d in departments}
    org = dept_by_id.get(int(task.department_id))
    org_code = org.code if org is not None else str(task.department_id)

    # Phase 31：审核通过 = 归档完成（不再落地「待归档」）
    # —— 参数 auto_archive 保留为向后兼容的入参（调用方免审直通传 True），
    #    但无论真假，结果都写 archived。
    target_status = "archived"

    existing = (
        await session.execute(
            select(Archive)
            .where(
                Archive.task_item_id == item.id,
                Archive.deleted_at.is_(None),
            )
            .order_by(Archive.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        changed = False
        if existing.status in ("draft", "submitted") and existing.status != target_status:
            existing.status = target_status
            changed = True
        detail = {
            "archive_id": existing.id,
            "archive_no": existing.archive_no,
            "archive_created": False,
            "archive_status": existing.status,
        }
        if changed:
            await recalculate_task(session, task)
        return detail

    prefix = f"{topic.code}-{task.year}-{org_code}"
    used = set(
        (
            await session.execute(
                select(Archive.archive_no).where(
                    Archive.archive_no.like(f"{prefix}-%"),
                    Archive.deleted_at.is_(None),
                )
            )
        ).scalars()
    )
    seq = 1
    archive_no = archive_no_candidate(topic.code, task.year, org_code, seq)
    while archive_no in used and seq < 999:
        seq += 1
        archive_no = archive_no_candidate(topic.code, task.year, org_code, seq)

    archive = await archive_repository.create(
        session,
        name=f"{topic.name}-{task.year}-{org.name if org is not None else org_code}-{item.item_no}",
        archive_no=archive_no,
        category_id=topic.id,
        college_id=task.college_id,
        department_id=task.department_id,
        year=task.year,
        responsible_user_id=item.responsible_user_id,
        uploader_id=item.responsible_user_id,
        task_item_id=item.id,
        status=target_status,
        description=f"来源任务：任务 {task.id} / 任务项 {item.id}（审核通过直接归档）",
    )
    detail: dict[str, Any] = {
        "archive_id": archive.id,
        "archive_no": archive.archive_no,
        "archive_created": True,
        "archive_status": archive.status,
    }
    for index, pdf in enumerate(pdfs or [], start=1):
        driver = get_storage_driver()
        file_record = await archive_file_repository.create_file(
            session,
            original_name=pdf.file_name,
            storage_name=pdf.file_name,
            storage_path=pdf.storage_path,
            storage_backend=driver.backend,
            file_kind="pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=pdf.file_size,
            md5="",
            sha256=pdf.file_hash,
            conversion_status="not_required",
            uploader_id=principal.user_id,
        )
        version = await archive_file_repository.create_version(
            session,
            archive_id=archive.id,
            version_no=index,
            file_id=file_record.id,
            file_name=pdf.file_name,
            file_size=pdf.file_size,
            file_type="pdf",
            md5="",
            uploader_id=principal.user_id,
            remark=f"任务审核通过自动归档（{pdf.pdf_no}）",
        )
        if index == 1:
            archive.current_version_id = version.id
        detail.setdefault("archive_version_ids", []).append(version.id)
        detail["archive_version_id"] = detail["archive_version_ids"][0]
    await session.flush()
    await recalculate_task(session, task)
    return detail


async def _demote_archive_on_reject(session: AsyncSession, *, item: ArchiveAnnualTaskItem) -> None:
    """6.7：任务项退回 → 已归档成果拉回 draft（8.9 流水线 ⑤；尽力而为）。"""
    stmt = (
        select(Archive)
        .where(
            Archive.task_item_id == item.id,
            Archive.deleted_at.is_(None),
            Archive.status == "archived",
        )
        .limit(1)
    )
    archive = (await session.execute(stmt)).scalar_one_or_none()
    if archive is not None:
        archive.status = "draft"


async def list_checklist_presets(
    session: AsyncSession,
    *,
    topic_id: int | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """清单预设（8.12 增补）：历史绑表任务按**整套清单**指纹聚合去重。

    分两步聚合（修复 BUG C）：先按任务聚合出其完整清单（有序 (form_id, copies) 集合），
    再对「整套清单」取指纹分组——一个绑 N 张表的任务只产出 1 个含 N 张表的预设。

    - **先过滤再分页**：topic_id（任务主题）、keyword（表号/表名，匹配预设内任一表）；
    - 排序 = 使用次数 DESC, 最近使用 DESC；
    - 返回 {items, total}；每项含 forms（表号/份数）、usage_count、last_used_at、topic。
    """
    from app.models.form import ArchiveForm

    rows = (
        await session.execute(
            select(TaskRequiredForm, ArchiveForm, ArchiveAnnualTask)
            .join(ArchiveForm, ArchiveForm.id == TaskRequiredForm.form_id)
            .join(ArchiveAnnualTask, ArchiveAnnualTask.id == TaskRequiredForm.task_id)
            .where(ArchiveAnnualTask.deleted_at.is_(None))
            .order_by(TaskRequiredForm.task_id.asc(), TaskRequiredForm.sort.asc())
        )
    ).all()

    # 第一步：按任务聚合出整套清单
    by_task: dict[int, dict[str, Any]] = {}
    for entry, form, task in rows:
        bucket = by_task.setdefault(
            int(task.id),
            {
                "items": {},
                "topic_id": getattr(task, "topic_id", None),
                "created_at": task.created_at,
            },
        )
        bucket["items"][(int(entry.form_id), int(entry.copies))] = {
            "form_id": int(entry.form_id),
            "copies": int(entry.copies),
            "form_no": form.form_no,
            "form_name": form.name,
        }

    # 第二步：对整套清单取指纹分组（同指纹 = 同一套清单，跨任务去重）
    grouped: dict[tuple[tuple[int, int], ...], dict[str, Any]] = {}
    for task_id, bucket in by_task.items():
        fingerprint_key = tuple(sorted(bucket["items"].keys()))
        preset = grouped.setdefault(
            fingerprint_key,
            {
                "fingerprint": "|".join(f"{a}:{b}" for a, b in fingerprint_key),
                "forms": {k: dict(v) for k, v in bucket["items"].items()},
                "task_ids": [],
                "topic_id": bucket["topic_id"],
                "last_used_at": None,
            },
        )
        preset["task_ids"].append(task_id)
        created = bucket["created_at"]
        if created is not None and (
            preset["last_used_at"] is None or created > preset["last_used_at"]
        ):
            preset["last_used_at"] = created
        if preset["topic_id"] is None:
            preset["topic_id"] = bucket["topic_id"]

    items: list[dict[str, Any]] = []
    for preset in grouped.values():
        forms = sorted(preset["forms"].values(), key=lambda f: (f["form_no"], f["form_id"]))
        if topic_id is not None and preset["topic_id"] != topic_id:
            continue
        if keyword:
            kw = keyword.strip().lower()
            if kw and not any(
                kw in str(f["form_no"]).lower() or kw in str(f["form_name"]).lower()
                for f in forms
            ):
                continue
        items.append(
            {
                "fingerprint": preset["fingerprint"],
                "forms": forms,
                "usage_count": len(preset["task_ids"]),
                "last_used_at": preset["last_used_at"].isoformat()
                if preset["last_used_at"] is not None
                else None,
                "topic_id": preset["topic_id"],
            }
        )
    # 排序：使用次数 DESC，其次最近使用 DESC（None 沉底）
    items.sort(key=lambda x: x["last_used_at"] or "0000", reverse=True)
    items.sort(key=lambda x: -x["usage_count"])

    total = len(items)
    start = (page - 1) * page_size
    return {"items": items[start : start + page_size], "total": total}


async def _generate_pdf_on_approve(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    principal: Principal,
) -> tuple[dict[str, Any], list[Any]]:
    """**Phase 129（DR-008）：已降级为无操作（no-op）。**

    原行为（Phase 21）：审核通过后**逐个已填实例生成归档 PDF**，写
    `archive_form_pdf` + 落存储对象，并回填 `pdf_generated` / `pdf_count` / `pdf_nos`。
    本批起「归档件」改为**按当前内容渲染的视图** —— 由读路径
    `form_pdf_service.render_instance_pdf` 即时渲染（Redis 缓存 + 并发闸），
    **提交与审核都不再产生 PDF 文件**。

    保留函数签名与返回形状（`pdf_generated=None` / `pdf_count=0` / 空 `pdfs`），
    使调用方（`submit_item` 免审直通 / `review_item`）与 `_archive_on_approve` 零改动，
    也便于回退。
    """
    _ = (session, item, principal)
    return {"pdf_generated": None, "pdf_count": 0}, []


async def _reassign_item(
    session: AsyncSession,
    item: ArchiveAnnualTaskItem,
    target_user_id: int,
) -> ArchiveAnnualTask | None:
    """把任务项改派给目标负责人；任务是组织级，无需跨任务移动。返回受影响任务。"""
    if item.responsible_user_id == target_user_id:
        return None
    item.responsible_user_id = target_user_id
    await session.flush()
    return await task_repository.get_task_by_id(session, item.task_id)


async def update_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    payload: TaskItemUpdate,
    meta: dict[str, Any],
) -> TaskItemRead:
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    data = payload.model_dump(exclude_unset=True)
    if "responsible_user_id" in data and data["responsible_user_id"] is not None:
        await _validate_assignee(session, principal, data["responsible_user_id"])
        await _reassign_item(session, item, data["responsible_user_id"])
    if "title" in data and data["title"] is not None:
        item.title = data["title"]
    if "deadline" in data:
        item.deadline = data["deadline"]
    if "remark" in data:
        item.remark = data["remark"]
    if "waived" in data and data["waived"] is not None:
        item.status = "waived" if data["waived"] else "pending"
    await session.flush()
    await recalculate_task(session, await _get_task(session, item.task_id))
    await _audit(
        session,
        principal,
        OperationType.ASSIGN if "responsible_user_id" in data else OperationType.UPDATE,
        target_id=item.id,
        target_name=item.title,
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    fresh = await _get_item(session, item_id)
    reads = await _item_reads(session, [fresh])
    return reads[0]


async def delete_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    force: bool,
    meta: dict[str, Any],
) -> None:
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    counts = await task_repository.archive_counts_by_item(session, [item.id])
    if counts.get(item.id, 0) > 0 and not force:
        raise BusinessError(
            ErrorCode.CONFLICT,
            "任务项已关联有效档案，需显式 force 才能删除",
            409,
            data={"archives": counts.get(item.id, 0)},
        )
    if counts.get(item.id, 0) > 0 and force:
        await session.execute(
            update(Archive).where(Archive.task_item_id == item.id).values(task_item_id=None)
        )
    item.deleted_at = datetime.now(tz=UTC)
    await session.flush()
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=item.id,
        target_name=item.title,
        detail={"force": force},
        meta=meta,
    )


# --------------------------------------------------------------------------- #
# 批量改派
# --------------------------------------------------------------------------- #
async def cancel_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    meta: dict[str, Any],
) -> TaskItemRead:
    """撤销已发布任务项：仅发布人/超管，未提交且未关联档案时置为 cancelled。"""
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    if item.assigned_by != principal.user_id and not principal.is_super:
        raise forbidden("只能撤销自己发布的任务项", ErrorCode.PERMISSION_DENIED)
    if item.status == str(TaskItemStatus.CANCELLED):
        return (await _item_reads(session, [item]))[0]
    if item.status not in {"pending", "overdue", "rejected"}:
        raise bad_request("已提交、审核中或已完成的任务项不能直接撤销", ErrorCode.INVALID_PARAMETER)
    counts = await task_repository.archive_counts_by_item(session, [item.id])
    if counts.get(item.id, 0) > 0:
        raise bad_request("任务项已关联档案，不能直接撤销，请先处理档案", ErrorCode.INVALID_PARAMETER)
    previous = item.status
    item.status = str(TaskItemStatus.CANCELLED)
    await session.flush()
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=item.id,
        target_name=item.title,
        detail={"action": "cancel", "previous_status": previous, "status": item.status},
        meta=meta,
    )
    return (await _item_reads(session, [item]))[0]


async def _annual_preset_reads(
    session: AsyncSession, presets: list[AnnualTaskPreset]
) -> list[AnnualTaskPresetRead]:
    if not presets:
        return []
    preset_ids = [item.id for item in presets]
    rows = (
        await session.execute(
            select(AnnualTaskPresetForm, ArchiveForm)
            .join(ArchiveForm, ArchiveForm.id == AnnualTaskPresetForm.form_id)
            .where(AnnualTaskPresetForm.preset_id.in_(preset_ids))
            .order_by(
                AnnualTaskPresetForm.preset_id.asc(),
                AnnualTaskPresetForm.sort.asc(),
                AnnualTaskPresetForm.id.asc(),
            )
        )
    ).all()
    forms_by_preset: dict[int, list[AnnualTaskPresetFormRead]] = {}
    for relation, form in rows:
        forms_by_preset.setdefault(relation.preset_id, []).append(
            AnnualTaskPresetFormRead(
                form_id=relation.form_id,
                copies=relation.copies,
                form_no=form.form_no,
                form_name=form.name,
            )
        )
    topic_names = await category_repository.get_names(
        session, [item.topic_id for item in presets]
    )
    return [
        AnnualTaskPresetRead(
            id=item.id,
            name=item.name,
            topic_id=item.topic_id,
            topic_name=topic_names.get(item.topic_id),
            owner_id=item.owner_id,
            forms=forms_by_preset.get(item.id, []),
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
        for item in presets
    ]


async def _seed_annual_presets(session: AsyncSession, principal: Principal) -> None:
    exists = await session.scalar(
        select(AnnualTaskPreset.id)
        .where(AnnualTaskPreset.owner_id == principal.user_id)
        .limit(1)
    )
    if exists is not None:
        return
    historical = await list_checklist_presets(session, page=1, page_size=100)
    for index, item in enumerate(historical.get("items", []), start=1):
        topic_id = item.get("topic_id")
        if topic_id is None:
            continue
        preset = AnnualTaskPreset(
            name=f"\u5386\u53f2\u9884\u8bbe {index}",
            topic_id=int(topic_id),
            owner_id=principal.user_id,
            college_id=principal.college_id,
            department_id=principal.department_id,
        )
        session.add(preset)
        await session.flush()
        for sort, form in enumerate(item.get("forms", [])):
            session.add(
                AnnualTaskPresetForm(
                    preset_id=preset.id,
                    form_id=int(form["form_id"]),
                    copies=max(1, int(form.get("copies") or 1)),
                    sort=sort,
                )
            )
    await session.flush()


async def list_annual_presets(
    session: AsyncSession, *, principal: Principal
) -> list[AnnualTaskPresetRead]:
    await _seed_annual_presets(session, principal)
    presets = list(
        (
            await session.execute(
                select(AnnualTaskPreset)
                .where(
                    AnnualTaskPreset.owner_id == principal.user_id,
                    AnnualTaskPreset.deleted_at.is_(None),
                )
                .order_by(AnnualTaskPreset.updated_at.desc(), AnnualTaskPreset.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return await _annual_preset_reads(session, presets)


async def _get_annual_preset(
    session: AsyncSession, *, principal: Principal, preset_id: int
) -> AnnualTaskPreset:
    preset = await session.get(AnnualTaskPreset, preset_id)
    if preset is None or preset.deleted_at is not None:
        raise not_found("\u5e74\u5ea6\u4efb\u52a1\u9884\u8bbe\u4e0d\u5b58\u5728", ErrorCode.NOT_FOUND)
    if preset.owner_id != principal.user_id and not principal.is_super:
        raise forbidden("\u65e0\u6743\u7ba1\u7406\u8be5\u9884\u8bbe", ErrorCode.DATA_SCOPE_DENIED)
    return preset


async def _replace_annual_preset_forms(
    session: AsyncSession, *, preset: AnnualTaskPreset, payload: AnnualTaskPresetCreate | AnnualTaskPresetUpdate
) -> None:
    topic = await category_repository.get_by_id(session, payload.topic_id)
    if topic is None or int(topic.level) != 1:
        raise bad_request("\u5e74\u5ea6\u4efb\u52a1\u5fc5\u987b\u9009\u62e9\u9876\u5c42\u4e3b\u9898", ErrorCode.INVALID_PARAMETER)
    form_ids = [item.form_id for item in payload.forms]
    if len(form_ids) != len(set(form_ids)):
        raise bad_request("\u8868\u5355\u4e0d\u80fd\u91cd\u590d", ErrorCode.INVALID_PARAMETER)
    found = set(
        (
            await session.execute(
                select(ArchiveForm.id).where(ArchiveForm.id.in_(form_ids))
            )
        )
        .scalars()
        .all()
    )
    if found != set(form_ids):
        raise bad_request("\u9884\u8bbe\u4e2d\u5305\u542b\u4e0d\u5b58\u5728\u7684\u8868\u5355", ErrorCode.INVALID_PARAMETER)
    preset.name = payload.name.strip()
    preset.topic_id = payload.topic_id
    await session.execute(
        delete(AnnualTaskPresetForm).where(AnnualTaskPresetForm.preset_id == preset.id)
    )
    for sort, item in enumerate(payload.forms):
        session.add(
            AnnualTaskPresetForm(
                preset_id=preset.id,
                form_id=item.form_id,
                copies=item.copies,
                sort=sort,
            )
        )


async def create_annual_preset(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: AnnualTaskPresetCreate,
    meta: dict[str, Any],
) -> AnnualTaskPresetRead:
    preset = AnnualTaskPreset(
        name=payload.name.strip(),
        topic_id=payload.topic_id,
        owner_id=principal.user_id,
        college_id=principal.college_id,
        department_id=principal.department_id,
    )
    session.add(preset)
    await session.flush()
    await _replace_annual_preset_forms(session, preset=preset, payload=payload)
    await session.flush()
    await session.refresh(preset)
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        target_id=preset.id,
        target_name=preset.name,
        detail={"scope": "annual_task_preset"},
        meta=meta,
    )
    return (await _annual_preset_reads(session, [preset]))[0]


async def update_annual_preset(
    session: AsyncSession,
    *,
    principal: Principal,
    preset_id: int,
    payload: AnnualTaskPresetUpdate,
    meta: dict[str, Any],
) -> AnnualTaskPresetRead:
    preset = await _get_annual_preset(session, principal=principal, preset_id=preset_id)
    await _replace_annual_preset_forms(session, preset=preset, payload=payload)
    await session.flush()
    await session.refresh(preset)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=preset.id,
        target_name=preset.name,
        detail={"scope": "annual_task_preset"},
        meta=meta,
    )
    return (await _annual_preset_reads(session, [preset]))[0]


async def delete_annual_preset(
    session: AsyncSession, *, principal: Principal, preset_id: int, meta: dict[str, Any]
) -> None:
    preset = await _get_annual_preset(session, principal=principal, preset_id=preset_id)
    preset.deleted_at = datetime.now(tz=UTC)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=preset.id,
        target_name=preset.name,
        detail={"scope": "annual_task_preset"},
        meta=meta,
    )


async def delete_published_record(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    meta: dict[str, Any],
) -> None:
    """删除我发布的任务记录：仅发布人/超管。

    2026-10-01：**不再限制状态**（原先「已提交/审核中」不允许删除，导致记录清不掉）。
    删除只做两件事：解除档案关联（档案保留）+ 软删任务项记录；
    在途审核项随之从审核队列消失，符合“发布人撤回记录”的语义。
    """
    item = await _get_item(session, item_id)
    task = await _get_task(session, item.task_id)
    await _ensure_task_scope(session, principal, task)
    if item.assigned_by != principal.user_id and not principal.is_super:
        raise forbidden("只能删除自己发布的任务记录", ErrorCode.PERMISSION_DENIED)
    counts = await task_repository.archive_counts_by_item(session, [item.id])
    archive_count = counts.get(item.id, 0)
    if archive_count > 0:
        # 删除任务记录时保留档案，只解除任务关联。
        await session.execute(
            update(Archive).where(Archive.task_item_id == item.id).values(task_item_id=None)
        )
    item.deleted_at = datetime.now(tz=UTC)
    await session.flush()
    await recalculate_task(session, task)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=item.id,
        target_name=item.title,
        detail={"scope": "published_record", "unlinked_archives": archive_count},
        meta=meta,
    )


async def assign_items(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: AssignRequest,
    meta: dict[str, Any],
) -> AssignResult:
    updated = 0
    skipped = 0
    conflicts = 0
    affected_task_ids: set[int] = set()
    # 2026-09-30：改派留痕 —— 记录每个被改动任务项的「从谁到谁」，便于事后追溯
    changes: list[dict[str, Any]] = []
    # 2026-09-30：改派通知对象（改派成功后给新负责人发站内通知）
    notify_pairs: list[tuple[Any, Any]] = []

    for target in payload.assignments:
        await _validate_assignee(session, principal, target.responsible_user_id)
        items = await task_repository.items_by_ids(session, target.item_ids)
        found = {i.id for i in items}
        skipped += len([i for i in target.item_ids if i not in found])
        for item in items:
            task = await task_repository.get_task_by_id(session, item.task_id)
            if task is None:
                skipped += 1
                continue
            try:
                await _ensure_task_scope(session, principal, task)
            except BusinessError:
                conflicts += 1
                continue
            # ★ 2026-09-30 修复：**任何模式**都不允许改派已提交/待审核/已完成的任务项。
            # 原实现只在 append 模式跳过，replace 模式可把 completed 的项改派给他人——
            # 等于把别人已完成的工作与考核归属静默转移（而 reviewed_by / reviewed_at
            # 仍指向原审核人，统计口径也被污染）。需要调整已完成项时应先退回。
            if item.status in SUBMITTED_STATUSES:
                skipped += 1
                continue
            if item.responsible_user_id == target.responsible_user_id:
                skipped += 1
                continue
            changes.append(
                {
                    "item_id": item.id,
                    "item_no": item.item_no,
                    "from_user_id": item.responsible_user_id,
                    "to_user_id": target.responsible_user_id,
                }
            )
            affected_task_ids.add(task.id)
            await _reassign_item(session, item, target.responsible_user_id)
            notify_pairs.append((item, task))
            updated += 1
    for task_id in affected_task_ids:
        task = await task_repository.get_task_by_id(session, task_id)
        if task is not None:
            await recalculate_task(session, task)
    # 2026-09-30：改派通知 —— 新负责人需要知道「多了一条任务、是谁给的」
    if notify_pairs:
        from app.services import notification_service  # 延迟导入避免循环依赖

        now = datetime.now(tz=UTC)
        for _item, _task in notify_pairs:
            await notification_service.notify_assigned(
                session,
                item=_item,
                task=_task,
                assigned_by=principal.user_id,
                assigned_at=now,
            )
    await _audit(
        session,
        principal,
        OperationType.ASSIGN,
        target_id=None,
        target_name=None,
        detail={
            "updated": updated,
            "skipped": skipped,
            "conflicts": conflicts,
            "changes": changes,
        },
        meta=meta,
    )
    return AssignResult(updated=updated, skipped=skipped, conflicts=conflicts)


# --------------------------------------------------------------------------- #
# 生成
# --------------------------------------------------------------------------- #

async def _review_chain_precheck(
    session: AsyncSession,
    *,
    pairs: list[tuple[Any, Any]],
    categories: list[Any],
    year: int,
    requirement_cache: dict[int, list[Any]],
) -> None:
    """任务生成前置校验（整改方案 v5 阶段二 / 验收 #8）。

    由配置 `task.require_reviewer` 控制开关（默认关）。
    开启时：扫描本次会真正生成任务的受影响组织（学年要求 required 且填报周期会自动生成），
    若其中任一组织未配置审核授权（`review_grant_service.missing_reviewer_orgs`），
    则**阻断生成**并列出缺失组织名称；全部覆盖则放行。
    """

    if not bool(await system_config_repository.get_effective(session, "task.require_reviewer")):
        return

    affected_org_ids: set[int] = set()
    for college, room in pairs:
        for category in categories:
            if category.id not in requirement_cache:
                requirement_cache[category.id] = await category_repository.list_requirements(
                    session, category.id, year=year
                )
            requirement = resolve_requirement(
                requirement_cache[category.id],
                college_id=college.id,
                department_id=room.id,
            )
            if requirement is None or not requirement.required:
                continue
            if not plan_terms(category.form_frequency):
                continue
            affected_org_ids.add(int(college.id))
            affected_org_ids.add(int(room.id))

    if not affected_org_ids:
        return

    missing = await review_grant_service.missing_reviewer_orgs(
        session, str(ReviewTargetType.TASK_ITEM)
    )
    blocked = [m for m in missing if int(m["org_id"]) in affected_org_ids]
    if blocked:
        names = "、".join(m["org_name"] for m in blocked)
        raise bad_request(
            f"以下组织尚未配置审核授权（task.require_reviewer 已开启），请先在「审核授权」页补齐：{names}",
            ErrorCode.INVALID_PARAMETER,
        )



async def export_tasks(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    status: str | None = None,
) -> bytes:
    filters: dict[str, Any] = dict(task_scope_filter(principal))
    if college_id is not None:
        filters["college_id"] = college_id
    if department_id is not None:
        filters["department_id"] = department_id
    tasks = await task_repository.list_all_tasks(
        session, year=year, category_id=category_id, status=status, **filters
    )
    reads = await _task_reads(session, tasks)
    wb = Workbook()
    ws = wb.active
    ws.title = "年度任务"
    ws.append(EXPORT_HEADERS)
    for r in reads:
        ws.append(
            [
                r.year,
                r.term_name,
                r.category_name or "",
                r.college_name or "",
                r.department_name or "",
                r.required_count,
                r.submitted_count,
                r.pending_count,
                r.completion_rate,
                r.deadline.isoformat() if r.deadline else "",
                r.status.value if hasattr(r.status, "value") else r.status,
            ]
        )
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
