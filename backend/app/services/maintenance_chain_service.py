"""教师档案维护链路服务（Phase 24）。

业务规则与数据范围判定集中在此；SQL 只出现在 `maintenance_repository`。

**边界（D5 拍板）**：新业务只写本模块的表，`archive_annual_task` 链路保持只读兼容，
维护项提交**不写 `archive_annual_task_item`**。
**审核不变**（D2）：维护项提交复用既有手工档案通道（迁移 0027），
最终由既有 `submit_archive` 走 `review_grant`，链空即免审直通。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.events import queue_event
from app.core.errors import BusinessError, ErrorCode, bad_request, forbidden, not_found
from app.core.logging import get_logger
from app.models.archive import (
    Archive,
    ArchiveMember,
    ArchiveRevision,
)
from app.models.review import ReviewRecord
from app.models.category import ArchiveCategory
from app.models.enums import (
    ArchiveMemberRole,
    ArchiveStatus,
    ArchiveType,
    DataScope,
    NotificationLevel,
    NotificationType,
    OperationType,
    ReviewRecordAction,
)
from app.models.log import OperationLog
from app.models.department import Department
from app.models.user import Role, User as SysUser, UserRole
from app.models.form import ArchiveForm, ArchiveFormAttachment, FormCatalogTopic
from app.models.maintenance import (
    DepartmentTask,
    FormEntry,
    MaintenanceAssignment,
    MaintenanceItem,
    TaskBatch,
)
from app.repositories import academic_year_repository
from app.repositories import audit_repository
from app.repositories import maintenance_repository as repo
from app.repositories import notification_repository
from app.services.maintenance_dedupe import (
    MaintenanceScopeHit,
    blocking_detail,
    config_option_state,
    is_blocking,
    is_healthy_in_progress,
    normalize_form_id,
    pick_blocking_hit,
)
from app.schemas.maintenance import (
    DepartmentTaskProgress,
    DepartmentTaskRead,
    FormEntryRead,
    MaintenanceEntryBrief,
    MaintenanceItemRead,
    MaintenanceSummary,
    TaskBatchRead,
    is_due_soon,
    is_overdue,
)

logger = get_logger(__name__)

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20


# --------------------------------------------------------------------------
# 内建工具
# --------------------------------------------------------------------------


def _paginate(page: int, page_size: int) -> tuple[int, int]:
    safe_page = max(page, 1)
    safe_size = min(max(page_size, 1), MAX_PAGE_SIZE)
    return (safe_page - 1) * safe_size, safe_size


async def _business_today(session: AsyncSession) -> dt.date:
    """服务端业务日期（按 `system.business_timezone`，非法时区回退 Asia/Shanghai）。"""
    from app.services import system_config_service

    return await system_config_service.business_today(session)


def _assert_admin(principal: Principal, code: str) -> None:
    """管理员动作统一按权限码守门（越权在端点层已被 require_permissions 挡一次，此处再兜底）。"""
    if not set(code.split("|")) <= set(principal.permissions):
        raise forbidden("无权限执行该操作", ErrorCode.FORBIDDEN)


# Phase 68：**删除 `_assert_within_deadline`** —— 截止日期不再锁定内容，
# 教师逾期仍可填写 / 保存 / 确认，界面只显示「已逾期」（截止仅用于提醒 / 排序 / 统计）。


# --------------------------------------------------------------------------
# form_entry（表库词条）
# --------------------------------------------------------------------------


def _entry_mode_flags(
    mode: str | None, allow_online_fill: bool, allow_attachment: bool
) -> tuple[bool, bool]:
    """维护方式 → 两个开关的唯一推导口径（Phase 30 §3.4，后端强校验，不接受任意组合）。

    ONLINE → 只在线填报；ATTACHMENT → 只传附件；MIXED → 两者都开。
    前端传什么都以这里为准，避免「方式=在线填报 却允许附件」的脏数据。
    """
    if mode == "ATTACHMENT":
        return False, True
    if mode == "MIXED":
        return True, True
    # None / ONLINE / 其它：默认给在线填报
    return True, allow_online_fill


async def _entry_ancestors(session: AsyncSession, entry_id: int) -> list[int]:
    """自底向上取祖先链 id（含起点），用于循环检测。"""
    chain: list[int] = []
    current: int | None = int(entry_id)
    seen: set[int] = set()
    while current is not None:
        if current in seen:  # 数据里已有环，提前止损
            return chain
        seen.add(current)
        chain.append(current)
        parent = await session.get(FormEntry, current)
        if parent is None:
            break
        current = parent.parent_entry_id
    return chain


async def _assert_valid_parent(session: AsyncSession, entry: FormEntry, parent_id: int | None) -> None:
    """父词条只能选别人，且不能形成环（Phase 30 §3.2）。"""
    if parent_id is None:
        return
    if int(parent_id) == int(entry.id):
        raise bad_request("父词条不能选择自己", ErrorCode.INVALID_PARAMETER)
    parent = await session.get(FormEntry, int(parent_id))
    if parent is None:
        raise bad_request("父词条不存在", ErrorCode.INVALID_PARAMETER)
    if int(entry.id) in await _entry_ancestors(session, int(parent_id)):
        raise bad_request("父子关系会形成循环", ErrorCode.INVALID_PARAMETER)


async def enrich_entry(session: AsyncSession, entry: FormEntry) -> FormEntryRead:
    """把 `archive_form` / 主题 / 父词条 / 引用数拼到词条上（Phase 30 §4）。

    前端因此不用再自己查表或拼 `#id`。
    """
    form: ArchiveForm | None = None
    if entry.form_id is not None:
        form = await session.get(ArchiveForm, int(entry.form_id))
    data = FormEntryRead.model_validate(entry).model_dump()
    if form is not None:
        data["form_no"] = form.form_no
        data["form_name"] = form.name
        data["form_type"] = form.form_type
        data["form_remark"] = form.remark
        if entry.frequency_override is None:
            data["effective_frequency"] = form.form_frequency
    else:
        data["effective_frequency"] = entry.frequency_override

    topic_id: int | None = None
    topic_name: str | None = None
    if form is not None:
        topic = (
            (
                await session.execute(
                    select(FormCatalogTopic.topic_id)
                    .where(FormCatalogTopic.form_id == form.id)
                    .order_by(FormCatalogTopic.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
        )
        if topic is not None:
            topic_id = int(topic)
            # 注意：不要复用 `topic`（上面它是 int），否则 mypy 会把变量推成 int，
            # 报 `"int" has no attribute "name"`（2026-10-06 门禁修复）。
            category = await session.get(ArchiveCategory, topic_id)
            if category is not None:
                topic_name = category.name
    data["topic_id"] = topic_id
    data["topic_name"] = topic_name

    if entry.parent_entry_id is not None:
        parent = await session.get(FormEntry, int(entry.parent_entry_id))
        if parent is not None:
            data["parent_entry_code"] = parent.entry_code
            data["parent_entry_title"] = parent.title

    data["ref_count"] = await repo.entry_ref_counts(session, int(entry.id))
    return FormEntryRead(**data)


async def list_entries(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    form_no: str | None = None,
    topic_id: int | None = None,
    owner_level: str | None = None,
    mode: str | None = None,
    frequency: str | None = None,
    active_only: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    offset, limit = _paginate(page, page_size)
    rows, total = await repo.entry_page(
        session,
        keyword=keyword,
        form_no=form_no,
        topic_id=topic_id,
        owner_level=owner_level,
        mode=mode,
        frequency=frequency,
        active_only=active_only,
        offset=offset,
        limit=limit,
    )
    return {"items": [await enrich_entry(session, r) for r in rows], "total": total}


async def list_entry_options(
    session: AsyncSession,
    *,
    owner_level: str | None = None,
    mode: str | None = None,
    active_only: bool = True,
) -> list[FormEntryRead]:
    """配置下拉（Phase 30 §3.5）：学院发布 / 教研室配置 / 学院直发个人共用同一套筛选口径。"""
    rows = await repo.entry_options(
        session, owner_level=owner_level, mode=mode, active_only=active_only
    )
    out: list[FormEntryRead] = []
    for row in rows:
        enriched = await enrich_entry(session, row)
        out.append(enriched)
    return out


async def get_entry(session: AsyncSession, entry_id: int) -> FormEntry:
    entry = await repo.entry_get(session, entry_id)
    if entry is None:
        raise not_found("表库词条不存在")
    return entry


async def create_entry(session: AsyncSession, payload: Any) -> FormEntry:
    code = payload.entry_code.strip()
    if await repo.entry_code_exists(session, code):
        raise bad_request("词条码已存在", ErrorCode.INVALID_PARAMETER)
    form = await session.get(ArchiveForm, int(payload.form_id))
    if form is None:
        raise bad_request("关联的表不存在", ErrorCode.INVALID_PARAMETER)

    entry = FormEntry(**payload.model_dump())
    entry.allow_online_fill, entry.allow_attachment = _entry_mode_flags(
        entry.maintenance_mode, entry.allow_online_fill, entry.allow_attachment
    )
    await repo.entry_create(session, entry=entry)
    # repo.entry_create 收对象，这里补一次落库前的父子校验（需要 entry.id）
    await _assert_valid_parent(session, entry, entry.parent_entry_id)
    await session.flush()
    return entry


async def update_entry(
    session: AsyncSession, entry: FormEntry, payload: Any
) -> FormEntry:
    fields = {
        k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None
    }
    if "form_id" in fields and fields["form_id"] is not None:
        form = await session.get(ArchiveForm, fields["form_id"])
        if form is None:
            raise bad_request("关联的表不存在", ErrorCode.INVALID_PARAMETER)
    if "parent_entry_id" in fields:
        await _assert_valid_parent(
            session, entry, int(fields["parent_entry_id"]) if fields["parent_entry_id"] else None
        )
    if fields.get("maintenance_mode") is not None:
        # 维护方式变了 → 两个开关按口径重推，前端传什么都不生效
        entry.allow_online_fill, entry.allow_attachment = _entry_mode_flags(
            fields["maintenance_mode"], entry.allow_online_fill, entry.allow_attachment
        )
        fields["allow_online_fill"] = entry.allow_online_fill
        fields["allow_attachment"] = entry.allow_attachment
    await repo.entry_update(session, entry, fields)
    await session.flush()
    return entry


async def delete_entry(session: AsyncSession, entry: FormEntry) -> None:
    """有引用的词条只能停用，不能硬删（Phase 30 §3.6 / 验收 #9）。"""
    counts = await repo.entry_ref_counts(session, int(entry.id))
    total = int(counts.get("assignment", 0)) + int(counts.get("item", 0))
    if total > 0:
        raise bad_request(
            f"该词条已被 {total} 条数据引用（维护配置 {counts.get('assignment', 0)} 条、"
            f"维护项 {counts.get('item', 0)} 条），只能停用不能删除",
            ErrorCode.INVALID_PARAMETER,
        )
    await repo.entry_delete(session, entry)


# --------------------------------------------------------------------------
# task_batch（学院任务）
# --------------------------------------------------------------------------


async def _assert_batch_scope(principal: Principal, batch: TaskBatch) -> None:
    """学院任务可见性：超管全平台，学院管理员限本院，其余（教研室）走承接关系。"""
    if principal.is_super:
        return
    if batch.college_id == principal.college_id:
        return
    raise forbidden("无权查看该学院任务", ErrorCode.DATA_SCOPE_DENIED)


async def create_batch(session: AsyncSession, *, principal: Principal, payload: Any) -> TaskBatch:
    batch_no = payload.batch_no.strip()
    if await repo.batch_no_exists(session, batch_no):
        raise bad_request("任务编号已存在", ErrorCode.INVALID_PARAMETER)
    batch = await repo.batch_create(
        session,
        batch_no=batch_no,
        title=payload.title,
        year=payload.year,
        term=payload.term,
        college_id=payload.college_id,
        deadline=payload.deadline,
        description=payload.description,
        status=payload.status if payload.status == "draft" else "draft",
        created_by=principal.user_id,
    )
    await session.flush()
    return batch


async def publish_batch(
    session: AsyncSession,
    *,
    principal: Principal,
    batch_id: int,
    department_ids: list[int] | None = None,
) -> dict[str, Any]:
    """发布学院任务 = 状态置 `published` + 给每个目标教研室生成一条 `department_task`。

    ★幂等：`uq_department_task(batch_id, department_id)` 保证重复下发不产生第二条（D5）。
    """
    batch = await repo.batch_get(session, batch_id)
    if batch is None:
        raise not_found("学院任务不存在")
    await _assert_batch_scope(principal, batch)
    if batch.status in ("published", "closed", "cancelled"):
        raise bad_request(f"当前状态（{batch.status}）不可发布", ErrorCode.INVALID_PARAMETER)

    created: list[int] = []
    for dept_id in department_ids or []:
        dept_id = int(dept_id)
        if not dept_id:
            continue
        if not await repo.dept_task_exists(session, batch_id=batch_id, department_id=dept_id):
            await repo.dept_task_create(
                session,
                batch_id=batch_id,
                college_id=batch.college_id,
                department_id=dept_id,
                status="pending",
                deadline=batch.deadline,
            )
            created.append(dept_id)
    await session.flush()
    batch = await repo.batch_update(session, batch, {"status": "published"})
    return {"batch_id": batch.id, "status": batch.status, "department_task_created": created}


async def list_batches(
    session: AsyncSession,
    *,
    principal: Principal,
    college_id: int | None = None,
    year: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """学院任务列表：学院管理员只能看本院；教研室管理员看不到学院任务列表（走承接任务）。"""
    scope_college = college_id
    if not principal.is_super and principal.college_id and principal.college_id != college_id:
        scope_college = principal.college_id
    offset, limit = _paginate(page, page_size)
    rows, total = await repo.batch_page(
        session,
        college_id=scope_college,
        year=year,
        status=status if (principal.is_super or principal.college_id) else None,
        keyword=keyword,
        offset=offset,
        limit=limit,
    )
    department_counts = await _batch_dept_counts(session, [r.id for r in rows])
    items = []
    for row in rows:
        items.append(TaskBatchRead.model_validate(row).model_dump())
        items[-1]["department_task_count"] = department_counts.get(row.id, 0)
    return {"items": items, "total": total}


async def _batch_dept_counts(session: AsyncSession, batch_ids: list[int]) -> dict[int, int]:
    if not batch_ids:
        return {}
    from sqlalchemy import func

    rows = (
        await session.execute(
            select(DepartmentTask.batch_id, func.count())
            .where(DepartmentTask.batch_id.in_(batch_ids))
            .group_by(DepartmentTask.batch_id)
        )
    ).all()
    return {int(b): int(c) for b, c in rows}


async def get_batch(session: AsyncSession, *, principal: Principal, batch_id: int) -> TaskBatch:
    batch = await repo.batch_get(session, batch_id)
    if batch is None:
        raise not_found("学院任务不存在")
    await _assert_batch_scope(principal, batch)
    return batch


async def batch_progress(
    session: AsyncSession, *, principal: Principal, batch_id: int
) -> dict[str, Any]:
    batch = await repo.batch_get(session, batch_id)
    if batch is None:
        raise not_found("学院任务不存在")
    await _assert_batch_scope(principal, batch)
    data = await repo.batch_progress(session, batch_id=batch_id, college_id=batch.college_id)
    by_dept: dict[str, Any] = {}
    for dept_id, buckets in (data.get("by_department") or {}).items():
        by_dept[str(dept_id)] = DepartmentTaskProgress.from_buckets(
            int(dept_id), buckets.get("status", "pending"), buckets
        ).model_dump()
    return {
        "batch_id": batch_id,
        "batch_no": batch.batch_no,
        "title": batch.title,
        "year": batch.year,
        "term": batch.term,
        "college_id": batch.college_id,
        "status": batch.status,
        "deadline": batch.deadline,
        "department_count": data["department_count"],
        "total_items": data["total_items"],
        "done_items": data["done_items"],
        "by_department": by_dept,
        "today": data["today"],
    }


# --------------------------------------------------------------------------
# department_task（教研室任务）
# --------------------------------------------------------------------------


async def list_department_tasks(
    session: AsyncSession,
    *,
    principal: Principal,
    batch_id: int | None = None,
    department_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """教研室管理员只看本教研室；学院管理员看本院全部；超管全平台。"""
    scope_dept = department_id
    scope_college = None
    if not principal.is_super:
        if principal.department_id:
            scope_dept = principal.department_id
        if principal.college_id:
            scope_college = principal.college_id
    offset, limit = _paginate(page, page_size)
    rows, total = await repo.dept_task_page(
        session,
        batch_id=batch_id,
        department_id=scope_dept,
        college_id=scope_college,
        status=status,
        offset=offset,
        limit=limit,
    )
    return {"items": [DepartmentTaskRead.model_validate(r) for r in rows], "total": total}


async def accept_department_task(
    session: AsyncSession, *, principal: Principal, task_id: int, payload: Any
) -> DepartmentTask:
    """教研室「接收」学院任务 —— 这就是教研室被保留的唯一入口动作。"""
    task = await repo.dept_task_get(session, task_id)
    if task is None:
        raise not_found("教研室任务不存在")
    if not principal.is_super and principal.department_id != task.department_id:
        raise forbidden("无权操作非本教研室的任务", ErrorCode.DATA_SCOPE_DENIED)
    if task.status != "pending":
        raise bad_request(f"当前状态（{task.status}）不可接收", ErrorCode.INVALID_PARAMETER)
    when = dt.datetime.now(tz=dt.UTC)
    task = await repo.dept_task_update(
        session,
        task,
        {
            "status": "accepted",
            "accepted_at": when,
            "accepted_by": principal.user_id,
            **({"deadline": payload.deadline} if payload.deadline else {}),
        },
    )
    await session.flush()
    return task


async def department_task_progress(
    session: AsyncSession, *, principal: Principal, task_id: int
) -> dict[str, Any]:
    task = await repo.dept_task_get(session, task_id)
    if task is None:
        raise not_found("教研室任务不存在")
    if not principal.is_super and principal.department_id != task.department_id:
        raise forbidden("无权查看非本教研室进度", ErrorCode.DATA_SCOPE_DENIED)
    buckets = await repo.dept_progress(
        session, department_task_id=task_id, department_id=task.department_id
    )
    return DepartmentTaskProgress.from_buckets(
        task.department_id, task.status, buckets
    ).model_dump()


# --------------------------------------------------------------------------
# maintenance_assignment / maintenance_item（教师维护）
# --------------------------------------------------------------------------


def _project_bound_assignment_ids() -> Any:
    """子查询：挂在**项目档案**上的维护配置 id。

    2026-10-05：项目配置与教研室自配都用 `department_task_id IS NULL`，
    必须靠档案类型区分，否则两边会互相误判为「已存在」。
    """
    return (
        select(MaintenanceItem.assignment_id)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            MaintenanceItem.assignment_id.is_not(None),
            Archive.archive_type == str(ArchiveType.PROJECT),
        )
    )


# -------------------------------------------------------------------------- #
# Phase 165B / 165E：维护范围的统一判重（查询 + 并发锁）
# -------------------------------------------------------------------------- #
#: 两个入口（学院/教研室下发、教师自建）**必须**用同一把锁 key，
#: 否则「同一范围两个入口同时配」照样能各自通过检查再各插一行。
_SCOPE_LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(hashtextextended("
    "'maint_scope:' || CAST(:teacher_id AS text) || ':' || CAST(:form_id AS text) || ':' "
    "|| CAST(:college_id AS text) || ':' || CAST(:department_id AS text), 0))"
)


class _NullSavepoint:
    """最小异步上下文：测试里的假 session 没有 `begin_nested()`。"""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: Any) -> bool:
        return False


def _savepoint(session: AsyncSession) -> Any:
    """真实的 SAVEPOINT；拿不到就退化成空上下文（只发生在测试桩上）。"""
    starter = getattr(session, "begin_nested", None)
    return starter() if callable(starter) else _NullSavepoint()


async def _lock_maintenance_scope(
    session: AsyncSession,
    *,
    teacher_id: int,
    form_id: int | None,
    college_id: int,
    department_id: int,
) -> None:
    """同一维护范围的「检查 + 创建」串行化（Phase 165E）。

    `pg_advisory_xact_lock` 是事务级锁：同一事务提交/回滚即释放，不需要手写解锁。
    加锁 → 查 scope → 建行 必须在**同一个事务**里，所以这里不加 `flush`、不提交。

    三个设计点：

    1. **key 拼在 SQL 里**（`hashtextextended`），不用 Python `hash()` —— 后者跨进程随机化，
       两台 worker 会算出不同的锁，等于没锁；
    2. `form_id` 先按 `normalize_form_id` 归一（`None` → `0`），否则「仅附件」在
       下发通道和自建通道会落到两把不同的锁上；
    3. 非 PostgreSQL 直接跳过（本机测试是 SQLite / 裸 session）；PG 上取锁失败也**不阻断**
       业务，但要留一条 warning —— 这里没有唯一索引兜底，静默失败等于悄悄退化成「只做
       应用层查重」，排障时必须能看见。用 SAVEPOINT 包住是为了失败后事务仍然可用
       （PG 里一条语句失败会 abort 整个事务，后续语句全废）。
    """
    get_bind = getattr(session, "get_bind", None)
    if not callable(get_bind):
        return
    try:
        bind = get_bind()
    except Exception:  # noqa: BLE001 - 拿不到连接信息就按「非 PG」处理
        return
    if bind is None or getattr(bind.dialect, "name", "") != "postgresql":
        return
    try:
        async with _savepoint(session):
            await session.execute(
                _SCOPE_LOCK_SQL,
                {
                    "teacher_id": int(teacher_id),
                    "form_id": normalize_form_id(form_id),
                    "college_id": int(college_id),
                    "department_id": int(department_id),
                },
            )
    except Exception as exc:  # noqa: BLE001 - 锁只是并发优化，不该把写路径带崩
        logger.warning(
            "maintenance_scope_lock_failed",
            extra={
                "teacher_id": int(teacher_id),
                "form_id": normalize_form_id(form_id),
                "college_id": int(college_id),
                "department_id": int(department_id),
                "reason": str(exc),
            },
        )


async def find_blocking_maintenance_scope(
    session: AsyncSession,
    *,
    teacher_id: int,
    form_id: int | None,
    college_id: int,
    department_id: int,
) -> MaintenanceScopeHit | None:
    """Phase 165B：这个维护范围下**挡路的那一条**；没有就 `None`。

    维护范围 = `(teacher_id, form_id, college_id, department_id)`，**不含** `year` / `term`；
    判据是**档案状态**，不是某条 `assignment` 是否 `cancelled`（详见 `maintenance_dedupe`）。

    候选行由 `repo.list_scope_candidates()` 捞（含已软删档案，交给纯函数放行）；
    这里只做两件事：把候选转成 `MaintenanceScopeHit`、交给 `pick_blocking_hit()`
    （Phase 171 起与批量配置器共用同一段挑选代码）。

    ⚠️ 调用方**不要**写 `if hit:` —— 返回 `None` 才是放行，但 `hit is not None` 在读代码时
    很容易被当成「拦住了」。统一走 `is_blocking(hit)` / `is_healthy_in_progress(hit)`。
    """
    rows = await repo.list_scope_candidates(
        session,
        teacher_id=int(teacher_id),
        form_id=form_id,
        college_id=int(college_id),
        department_id=int(department_id),
    )
    hits = [
        MaintenanceScopeHit(
            archive_id=row.archive_id,
            archive_status=row.archive_status,
            archive_no=row.archive_no,
            item_id=row.item_id,
            item_status=row.item_status,
            deadline=row.deadline,
            deleted=row.archive_deleted,
            assignment_status=row.assignment_status,
        )
        for row in rows
    ]
    # Phase 171：挑选逻辑抽到 `maintenance_dedupe.pick_blocking_hit()`，
    # 与批量配置器（`config_options`）共用同一段代码。
    return pick_blocking_hit(hits)


#: Phase 171：配置器「未归类」主题的占位编码（与前端 `__unclassified__` 对齐）。
UNCLASSIFIED_THEME_CODE = "__unclassified__"


def _hit_of_candidate(row: Any) -> MaintenanceScopeHit:
    """`ScopeCandidate` → 判据入参（两个入口共用，别各写一份字段映射）。"""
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


async def config_options(
    session: AsyncSession,
    *,
    principal: Principal,
    teacher_id: int,
    year: int | None = None,
    term: int = 0,
    target_department_id: int | None = None,
) -> Any:
    """单教师批量配置器的状态快照（Phase 171 V1）。

    一次返回该教师在某组织下的**全部启用表**及其可配置状态，供前端三栏配置器
    直接渲染，不再靠「提交后才报 skipped / blocked」。

    关键口径：

    - 判据复用 `maintenance_dedupe`（`config_option_state` → `pick_blocking_hit`
      → `blocking_scope_reason` / `hit_priority`），**不新写一套判重**；
    - 判重 scope = `(teacher_id, form_id, college_id, department_id)`，不含学年学期；
    - 只取 `archive_type = MAINTENANCE`（仓库层条件），项目档案上的同表配置不干扰；
    - 表集合与旧配置弹窗一致：`archive_form.status = 1`，按主题 `sort_order` +
      表内 `theme_seq` 排序；
    - 候选**一次捞回**（`list_scope_candidates_by_org`）后在 Python 里按 form 分组，
      不逐表查询（80+ 张表会变成 N+1）；
    - 权限与 `create_assignments` 同向：超管任意、学院只本院、教研室只本室；
    - `year` / `term` 只回显 —— 状态判定与它们无关（跨学年草稿是另一单）。
    """
    from app.models.enums import DepartmentType
    from app.repositories import organization_repository
    from app.schemas.maintenance import (
        MaintenanceConfigOption,
        MaintenanceConfigOptions,
        MaintenanceConfigTheme,
    )

    teacher = await session.get(SysUser, int(teacher_id))
    if teacher is None or teacher.deleted_at is not None:
        raise not_found("人员不存在")

    teacher_college_id = int(getattr(teacher, "college_id", None) or 0)
    teacher_department_id = int(getattr(teacher, "department_id", None) or 0)

    # 自维护必须与 create_self_assignments() 使用同一套 scope：
    # 学院管理员没有教研室时落到学院节点，而不是在“选表”阶段被提前拒绝。
    is_self_scope = (
        int(teacher_id) == int(principal.user_id) and target_department_id is None
    )
    if is_self_scope:
        college_id, department_id = _self_org(principal)
    elif target_department_id:
        target = await organization_repository.get_by_id(
            session, int(target_department_id)
        )
        if target is None or target.deleted_at is not None:
            raise bad_request("目标教研室不存在", ErrorCode.NOT_FOUND)
        if str(target.type) != str(DepartmentType.ROOM):
            raise bad_request(
                "只能按教研室查看维护配置状态", ErrorCode.INVALID_PARAMETER
            )
        college_id = int(target.parent_id or teacher_college_id or 0)
        department_id = int(target.id)
    else:
        college_id = teacher_college_id or int(principal.college_id or 0)
        department_id = teacher_department_id

    if not department_id:
        raise bad_request(
            f"人员「{teacher.real_name or teacher.username}」没有教研室归属，无法配置维护项",
            ErrorCode.INVALID_PARAMETER,
        )

    # 组织范围后端强制（与列表 / 下发同向，不靠前端隐藏）
    if not principal.is_super:
        if principal.department_id:
            if department_id != int(principal.department_id):
                raise forbidden(
                    "只能查看本教研室教师的维护配置状态", ErrorCode.DATA_SCOPE_DENIED
                )
        elif principal.college_id:
            if college_id != int(principal.college_id):
                raise forbidden(
                    "只能查看本院教师的维护配置状态", ErrorCode.DATA_SCOPE_DENIED
                )
        else:
            raise forbidden(
                "无权查看该教师的维护配置状态", ErrorCode.DATA_SCOPE_DENIED
            )

    # 1) 表目录：启用表 + 顶层主题（level=1），按主题 / 表内序号排序
    #
    # 主题归属以 `archive_form.theme_code` 为准（Phase 39 起每张表都有），
    # `archive_category` 只用来取**主题名**与排序 —— 因此对 `form_catalog_topic`
    # 用 LEFT JOIN：某张表若还没挂主题关系，也不能从配置器里消失。
    rows = (
        await session.execute(
            select(
                ArchiveForm.id,
                ArchiveForm.form_no,
                ArchiveForm.name,
                ArchiveForm.theme_code,
                ArchiveForm.theme_seq,
                ArchiveCategory.name,
                ArchiveCategory.sort_order,
            )
            .outerjoin(FormCatalogTopic, FormCatalogTopic.form_id == ArchiveForm.id)
            .outerjoin(
                ArchiveCategory,
                (ArchiveCategory.id == FormCatalogTopic.topic_id)
                & (ArchiveCategory.level == 1)
                & (ArchiveCategory.deleted_at.is_(None)),
            )
            .where(ArchiveForm.status == 1)
            .order_by(
                ArchiveCategory.sort_order.nulls_last(),
                ArchiveForm.theme_seq.asc(),
                ArchiveForm.id.asc(),
            )
        )
    ).all()

    # 一张表理论上只挂一个顶层主题；真挂了多个时取排序最前的一个（与 sort_order 同序）
    form_metas: list[dict[str, Any]] = []
    seen_forms: set[int] = set()
    theme_names: dict[str, str] = {}
    for form_id, form_no, form_name, theme_code, theme_seq, theme_name, _sort in rows:
        fid = int(form_id)
        if fid in seen_forms:
            continue
        seen_forms.add(fid)
        code = str(theme_code or "").strip() or UNCLASSIFIED_THEME_CODE
        theme_names.setdefault(
            code,
            str(theme_name or "").strip()
            or ("未归类" if code == UNCLASSIFIED_THEME_CODE else code),
        )
        tcode = str(theme_code).strip() if theme_code else None
        display_no = (
            f"{tcode}-{int(theme_seq)}"
            if tcode and theme_seq is not None
            else str(form_no or fid)
        )
        form_metas.append(
            {
                "form_id": fid,
                "display_no": display_no,
                "form_name": str(form_name or ""),
                "theme_code": tcode,
                "theme_name": theme_names[code],
                "theme_key": code,
            }
        )

    # 2) 候选一次捞回 → 按表分组（行按 item.id desc，组内保持「新的在前」）
    candidates = await repo.list_scope_candidates_by_org(
        session,
        teacher_id=int(teacher.id),
        college_id=college_id,
        department_id=department_id,
    )
    grouped: dict[int, list[MaintenanceScopeHit]] = {}
    latest_archive: dict[int, MaintenanceScopeHit] = {}
    for row in candidates:
        key = normalize_form_id(row.form_id)
        hit = _hit_of_candidate(row)
        grouped.setdefault(key, []).append(hit)
        # 仅在「没有挡路项」时用来看上一轮是否已归档 / 已作废；
        # 软删档案不算（判据也放行它，但显示上不该再提）。
        if hit.archive_id is not None and not hit.deleted:
            latest_archive.setdefault(key, hit)

    # 3) 逐表映射六态 + 主题计数
    forms_out: list[MaintenanceConfigOption] = []
    theme_totals: dict[str, int] = {}
    theme_blocked: dict[str, int] = {}
    for meta in form_metas:
        key = normalize_form_id(meta["form_id"])
        blocking = pick_blocking_hit(grouped.get(key, []))
        state = config_option_state(
            blocking=blocking, latest=latest_archive.get(key)
        )
        ref = blocking if blocking is not None else latest_archive.get(key)
        forms_out.append(
            MaintenanceConfigOption(
                form_id=meta["form_id"],
                display_no=meta["display_no"],
                form_name=meta["form_name"],
                theme_code=meta["theme_code"],
                theme_name=meta["theme_name"],
                status=state.status,
                can_select=state.can_select,
                blocked_reason=state.blocked_reason,
                existing_archive_id=ref.archive_id if ref is not None else None,
                existing_archive_status=(
                    ref.archive_status if ref is not None else None
                ),
                existing_item_status=ref.item_status if ref is not None else None,
                deadline=ref.deadline if ref is not None else None,
            )
        )
        theme_key = meta["theme_key"]
        theme_totals[theme_key] = theme_totals.get(theme_key, 0) + 1
        if not state.can_select:
            theme_blocked[theme_key] = theme_blocked.get(theme_key, 0) + 1

    themes_out = [
        MaintenanceConfigTheme(
            # 未归类的主题编码与前端约定一致（`__unclassified__`），前端直接按它分组
            theme_code=code,
            theme_name=theme_names[code],
            total=theme_totals[code],
            blocked=theme_blocked.get(code, 0),
        )
        for code in theme_names
        if theme_totals.get(code, 0) > 0
    ]

    return MaintenanceConfigOptions(
        teacher_id=int(teacher.id),
        teacher_name=teacher.real_name or teacher.username,
        college_id=college_id or None,
        department_id=department_id or None,
        year=int(year or dt.date.today().year),
        term=int(term or 0),
        themes=themes_out,
        forms=forms_out,
    )


#: 旧任务链路下的「插不进去」提示（scope 放行但唯一索引不让插）。
_REASON_TASK_CHANNEL_NO_CYCLE = (
    "旧任务链路不支持在同一任务下配置新周期，请新建任务后再配置"
)

#: 旧任务链路的唯一索引 —— 只有撞了它才算「同一任务下配不了第二个周期」（Phase 165H）
_UNIQUE_ASSIGNMENT_CONSTRAINT = "uq_maintenance_assignment"


def _is_assignment_unique_violation(exc: IntegrityError) -> bool:
    """`IntegrityError` 是不是撞了 `uq_maintenance_assignment`？

    `except IntegrityError` 过宽会把 FK / CHECK / 字段长度这些**真 bug** 一起吞成
    「旧任务链路不支持新周期」，排障方向全错。这里逐层往下找索引名：

    - 驱动给得出 `exc.orig.diag.constraint_name` → 精确比对（PostgreSQL 走这条）；
    - 拿不到（SQLite / 包装层）→ 退回看 `str(exc.orig)` 里有没有索引名；
    - 两者都没有 → 判「不是」，交给调用方原样抛出。
    """
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None)
    if name:
        return str(name) == _UNIQUE_ASSIGNMENT_CONSTRAINT
    return _UNIQUE_ASSIGNMENT_CONSTRAINT in str(orig if orig is not None else exc)


async def create_assignments(
    session: AsyncSession, *, principal: Principal, payload: Any
) -> dict[str, Any]:
    """按配置批量生成 `maintenance_item`，并给每位教师发一条「新增维护项」通知。

    Phase 165C：判重改用**统一 scope 判据**（`maintenance_dedupe`）——
    `(教师, 表, 学院, 教研室)` × 档案状态，**不含** `year` / `term`，
    也**不看** `assignment.status` 是否 `cancelled`。

    每位教师三种结局：

    | 情形 | 结果 |
    |---|---|
    | 正常在办（草稿档案 + 未完成材料） | `skipped`（幂等，不重复建） |
    | 旧账已结束却有东西挡着（审核中 / 已归档但材料没做完 / 配置已撤销档案还在） | `blocked` + 原因 |
    | 上一轮真的结束了（档案 archived / void / 已删） | 新建配置 + 材料（新周期） |

    保留 `active` 配置但 `item` 缺失时的 Phase 98 §2 自愈（只补 item，不是复活）。
    **Phase 165H：判重跑在自愈之前** —— 同一 scope 下还有别的 open 档案时，光靠自愈
    就能补出一条重复材料（判重被绕过），所以顺序固定为「加锁 → 判重 → 自愈 → 新建」。
    **不再复活**：把已撤销的配置改回 active、把旧材料拉回 pending、把它从已归档档案上
    摘走（清 `archive_id`）这三类写法全部删除 —— 撤销已改成物理删除（Phase 163），
    下一次下发再把刚删掉的东西填回来是不可接受的。
    """
    from app.models.enums import DepartmentType  # 局部导入，避免顶部循环依赖
    from app.repositories import organization_repository

    task = None
    target_college_id = 0
    target_department_id = 0
    # 2026-10-05（需求）：学院端不再强制手选教研室 ——
    # 直接按所选教师（/教研室管理员）自身的教研室归属逐人推导。
    derive_department_from_user = False
    if payload.department_task_id:
        # 原链路：学院任务 → 教研室配置
        task = await repo.dept_task_get(session, int(payload.department_task_id))
        if task is None:
            raise not_found("教研室任务不存在")
        if not principal.is_super and principal.department_id != task.department_id:
            raise forbidden("只能为本教研室配置维护项", ErrorCode.DATA_SCOPE_DENIED)
        if task.status == "pending":
            raise bad_request("学院任务尚未接收，不能配置维护项", ErrorCode.INVALID_PARAMETER)
        target_college_id = int(task.college_id)
        target_department_id = int(task.department_id)
    else:
        # Phase 43「无任务直配」：维护档案配置不依赖学院任务。
        # 2026-10-05（需求）：学院端**不强制手选教研室** —— 缺省按所选教师
        # （/教研室管理员）自身的教研室归属逐人推导。
        target_department_id = int(payload.target_department_id or principal.department_id or 0)
        if not target_department_id:
            derive_department_from_user = True
            target_college_id = int(principal.college_id or 0)
        else:
            target = await organization_repository.get_by_id(session, target_department_id)
            if target is None or target.deleted_at is not None:
                raise bad_request("目标教研室不存在", ErrorCode.NOT_FOUND)
            if str(target.type) != str(DepartmentType.ROOM):
                raise bad_request(
                    "只能配置到教研室（学院配本院教研室、教研室配本室教师）",
                    ErrorCode.INVALID_PARAMETER,
                )
            # **只能向下配置**（后端强制，不只靠前端隐藏）：
            # 学院 → 本院下的教研室；教研室 → 本室（禁止同级 / 上级）。
            if not principal.is_super:
                if principal.college_id and int(target.parent_id or 0) != int(principal.college_id):
                    raise forbidden("只能配置本院下的教研室", ErrorCode.DATA_SCOPE_DENIED)
                if principal.department_id and target_department_id != int(principal.department_id):
                    raise forbidden("只能配置本教研室的教师", ErrorCode.DATA_SCOPE_DENIED)
            target_college_id = int(target.parent_id or principal.college_id or 0)

    # Phase 49：**表格不是必选** —— 不选即「仅附件」维护档案（教师只上传附件）
    form = None
    if payload.form_id:
        form = await session.get(ArchiveForm, payload.form_id)
        if form is None:
            raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
    entry = None
    if payload.entry_id:
        if form is None:
            raise bad_request("仅附件维护不挂词条，请去掉词条或选择表格", ErrorCode.INVALID_PARAMETER)
        entry = await repo.entry_get(session, payload.entry_id)
        if entry is None or entry.form_id != form.id:
            raise bad_request("词条与表不匹配", ErrorCode.INVALID_PARAMETER)
        # Phase 30 §3.5：词条停用 / 既不能在线填报也不能传附件，就不该生成维护项
        if not entry.active:
            raise bad_request("词条已停用，不能作为维护项来源", ErrorCode.INVALID_PARAMETER)
        if not (entry.allow_online_fill or entry.allow_attachment):
            raise bad_request(
                "该词条既不开放在线填报也不开放附件，教师无法维护",
                ErrorCode.INVALID_PARAMETER,
            )

    # Phase 49：截止日期留空 → 按学年周期取默认结束日期（**后端兜底**，不只靠前端）
    deadline = payload.deadline or await _deadline_default(session, payload.year, payload.term)

    created_ids: list[int] = []
    # Phase 98 §2：自愈补建的材料（**不是**复活，单独计数）
    repaired_ids: list[int] = []
    # Phase 163A：旧账已结束（终态 / 已撤销）→ 不动旧行，如实回报原因
    blocked_details: list[dict[str, Any]] = []
    skipped = 0
    # Phase 165I: 先按 user_id 排序再加事务级 advisory lock。
    # pg_advisory_xact_lock 持有到事务提交；两个批量请求若用户顺序相反，
    # 会形成 A 锁 1 等 2、B 锁 2 等 1 的死锁。排序后所有请求按同一顺序取锁。
    for user_id in sorted(dict.fromkeys(int(u) for u in payload.user_ids if int(u) > 0)):
        # 2026-10-05（需求）：学院端未选教研室时，按该人自身的教研室归属逐人推导。
        item_department_id = target_department_id
        item_college_id = target_college_id
        if derive_department_from_user:
            _target_user = await session.get(SysUser, user_id)
            if _target_user is None or _target_user.deleted_at is not None:
                raise not_found(f"人员 {user_id} 不存在")
            item_department_id = int(getattr(_target_user, "department_id", None) or 0)
            item_college_id = int(
                getattr(_target_user, "college_id", None) or principal.college_id or 0
            )
            if not item_department_id:
                raise bad_request(
                    f"人员「{_target_user.real_name or _target_user.username}」没有教研室归属，无法配置维护项",
                    ErrorCode.INVALID_PARAMETER,
                )
            if principal.college_id and item_college_id != int(principal.college_id):
                raise forbidden("只能配置本院的人员", ErrorCode.DATA_SCOPE_DENIED)
        # Phase 165E：同一维护范围的「检查 + 创建」串行化。
        # 必须加在**查 scope 之前** —— 否则两个请求可以同时读到「没有档案」再各插一行。
        # 非 PostgreSQL / 测试桩会自动跳过（见 `_lock_maintenance_scope`）。
        await _lock_maintenance_scope(
            session,
            teacher_id=user_id,
            form_id=payload.form_id,
            college_id=item_college_id,
            department_id=item_department_id,
        )

        # Phase 165C / 165H：统一判重（**在自愈之前**）—— 学院配置 / 教研室配置 /
        # 无任务直配三条路走同一份判据。
        #
        # 判的是「这位教师在这张表、这个组织下，有没有一份还能用的档案」：
        # - `year` / `term` 不进判据（跨学年草稿是另一单）；
        # - **不看** `assignment.status == "cancelled"`（撤销只改配置行状态、档案还在时，
        #   那份档案仍然是「手上有一份」）；
        # - 已软删的档案由纯函数放行，已归档 / 已作废的档案放行 = 可以开新周期。
        hit = await find_blocking_maintenance_scope(
            session,
            teacher_id=user_id,
            form_id=payload.form_id,
            college_id=item_college_id,
            department_id=item_department_id,
        )
        if is_blocking(hit):
            if is_healthy_in_progress(hit):
                # 正常在办 → 幂等跳过（前端提示「已有待维护的记录，未重复下发」）
                skipped += 1
            else:
                # 旧账已结束 / 坏账（已提交、已归档、审核中、含他人未完成材料…）→ 如实回报
                blocked_details.append(
                    blocking_detail(user_id=user_id, form_id=payload.form_id, hit=hit)
                )
            continue

        # Phase 98 §2：**active 配置但 item 缺失** → 自愈（只补 item，不算复活）。
        #
        # Phase 165H：这一步挪到 scope 判定**之后** —— 只有「这个 scope 确实没有别的
        # open 档案」时才会补 item，否则补出来的就是一条绕过判重的重复材料。
        # 这是本函数**唯一**还读 `existing` 的地方。
        existing = await session.scalar(
            select(MaintenanceAssignment).where(
                MaintenanceAssignment.user_id == user_id,
                (
                    MaintenanceAssignment.form_id.is_(None)
                    if payload.form_id is None
                    else MaintenanceAssignment.form_id == int(payload.form_id)
                ),
                (
                    MaintenanceAssignment.department_task_id.is_(None)
                    if payload.department_task_id is None
                    else MaintenanceAssignment.department_task_id
                    == int(payload.department_task_id)
                ),
                # 项目档案上的配置不算（同一教师可在项目里配同表，与本通道互不干扰）
                MaintenanceAssignment.id.not_in(_project_bound_assignment_ids()),
            )
        )
        if existing is not None:
            existing_item = await _assignment_item(session, int(existing.id))
            if str(existing.status) == "active" and existing_item is None:
                repaired_item = await repo.item_create(
                    session,
                    assignment_id=existing.id,
                    form_id=form.id if form is not None else None,
                    form_version_id=payload.form_version_id,
                    entry_id=entry.id if entry else None,
                    user_id=user_id,
                    college_id=item_college_id,
                    department_id=item_department_id,
                    year=payload.year,
                    term=payload.term,
                    status="pending",
                    deadline=deadline,
                )
                await session.flush()
                repaired_ids.append(int(repaired_item.id))
                continue

        # 无阻挡 → 新建配置 + 材料。
        #
        # 用 SAVEPOINT 包住：`uq_maintenance_assignment (department_task_id, user_id, form_id)`
        # 在 `department_task_id` 非空（旧任务链路）时挡住第二条配置 —— scope 放行了也插不进去。
        # 只回滚这一条用户的插入，不牵连同批其它人；整段回滚会把「本事务已建好的别人」一起废掉。
        try:
            async with _savepoint(session):
                assignment = await repo.assignment_create(
                    session,
                    department_task_id=payload.department_task_id,
                    user_id=user_id,
                    form_id=payload.form_id,
                    form_version_id=payload.form_version_id,
                    entry_id=payload.entry_id,
                    year=payload.year,
                    term=payload.term,
                    copies=payload.copies,
                    required=payload.required,
                    deadline=deadline,
                    effective_from=payload.effective_from,
                    effective_to=payload.effective_to,
                    status="active",
                    created_by=principal.user_id,
                    remark=getattr(payload, "remark", None),
                )
                await session.flush()
                item = await repo.item_create(
                    session,
                    assignment_id=assignment.id,
                    # Phase 49：仅附件维护项没有表格（form_id 为空）
                    form_id=form.id if form is not None else None,
                    form_version_id=payload.form_version_id,
                    entry_id=entry.id if entry else None,
                    user_id=user_id,
                    # Phase 43：有任务用任务的组织；无任务直配用解析出的目标教研室
                    college_id=item_college_id,
                    department_id=item_department_id,
                    year=payload.year,
                    term=payload.term,
                    status="pending",
                    deadline=deadline,
                )
                await session.flush()
        except IntegrityError as exc:
            # Phase 165H：**只认 `uq_maintenance_assignment`**。把所有 IntegrityError
            # 都翻成「旧任务链路不支持新周期」，会把 FK / CHECK / 字段超长这类真 bug
            # 一起吞掉，排障时方向全错。认不出来的一律原样抛出。
            if not _is_assignment_unique_violation(exc):
                raise
            blocked_details.append(
                {
                    "user_id": user_id,
                    "form_id": payload.form_id,
                    "reason": _REASON_TASK_CHANNEL_NO_CYCLE,
                }
            )
            continue
        created_ids.append(int(item.id))
        _emit_task_center(session, item, action="created")

    # Phase 29 第 2 轮：教师端不再保留通知体系（无菜单、无铃铛），「新增维护项」通知整体下线；
    # 待维护数量的展示改由工作台卡片与档案中心「待维护」页签承担。
    return {
        "created": len(created_ids),
        # Phase 163A：复活已移除 —— `revived` 恒 0，仅留字段给老前端读不炸。
        "revived": 0,
        "repaired": len(repaired_ids),
        "skipped": skipped,
        # 旧账已结束（已提交 / 已归档 / 已完成 / 已撤销）→ 一条都没动，
        # 逐条给出 user_id + form_id + reason，前端据此提示「未重复下发」。
        "blocked": len(blocked_details),
        "blocked_details": blocked_details,
        "items": created_ids + repaired_ids,
    }


# --------------------------------------------------------------------------
# Phase 49：维护档案配置闭环（撤销 / 改派 / 催办 / 修改配置 / 仅附件）
# --------------------------------------------------------------------------

_MAINTENANCE_MODULE = "maintenance"
_MAINTENANCE_TARGET = "maintenance_assignment"
# 催办/改派等不再需要教师动作的终态
_ASSIGN_TERMINAL_STATUSES = ("archived", "completed", "cancelled")
# Phase 98 §5.1：这些材料状态**禁止**被「撤销配置」取消（Phase 98 §5.1）
_ITEM_CANCEL_BLOCKED_STATUSES = ("finalized", "archived", "completed")


async def _assert_material_floor(session: AsyncSession, item: MaintenanceItem | None) -> None:
    """Phase 98 §5.3：改变「档案未作废材料数」前统一过「至少留 1 条」闸。

    `item` 为空抑或 `item.archive_id` 为空 → 直接返回（无档案维度，不适用该口径）。
    内部复用 `archive_entry_service._ensure_not_last_material`（单一真源，不重写判据）。
    """
    if item is None:
        return
    archive_id = getattr(item, "archive_id", None)
    if not archive_id:
        return
    from app.services import archive_entry_service

    archive = await session.get(Archive, int(archive_id))
    if archive is None:
        return
    try:
        await archive_entry_service._ensure_not_last_material(  # noqa: SLF001 - 单一真源
            session, item, archive
        )
    except BusinessError as exc:
        # Phase 101 §A：维护配置页「撤销」撞「至少留 1 条」保底闸 → 引导改用
        # 「作废整个档案」（删除 / 作废材料路径仍沿用原文案；保底判据不重写）。
        if "只剩一份材料" in str(getattr(exc, "message", "")):
            raise bad_request(
                "该档案必须至少保留一份材料，不能撤销最后一份材料",
                ErrorCode.INVALID_PARAMETER,
            ) from exc
        raise


async def _user_ids_by_role(
    session: AsyncSession,
    role_code: str,
    *,
    college_id: int | None = None,
    department_id: int | None = None,
) -> list[int]:
    """取持某角色的一批用户（`sys_user_role` + `sys_role`），可再按组织收窄。

    Phase 53：学院端「维护档案配置」只面向**本院教研室管理员**，
    故列表必须按角色过滤，而不是简单不传 `user_id`。
    """
    rows = (
        await session.execute(
            select(UserRole.user_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.code == str(role_code).upper())
        )
    ).all()
    ids = [int(r[0]) for r in rows]
    if not ids:
        return []
    if college_id is not None:
        ids = [
            int(u.id)
            for u in (
                await session.scalars(
                    select(SysUser).where(
                        SysUser.id.in_(ids), SysUser.college_id == int(college_id)
                    )
                )
            ).all()
        ]
    if department_id is not None:
        ids = [
            int(u.id)
            for u in (
                await session.scalars(
                    select(SysUser).where(
                        SysUser.id.in_(ids), SysUser.department_id == int(department_id)
                    )
                )
            ).all()
        ]
    return ids


def _config_scope(principal: Principal) -> tuple[str, int | None]:
    """管理员的**组织范围**（后端强制，不靠前端）：超管全量 / 学院本院 / 教研室本室。"""
    if principal.is_super:
        return "all", None
    if principal.department_id:
        return "department", int(principal.department_id)
    if principal.college_id:
        return "college", int(principal.college_id)
    raise forbidden("当前账号没有可管理的组织范围", ErrorCode.DATA_SCOPE_DENIED)


def _assert_in_scope(
    scope: tuple[str, int | None], *, college_id: Any, department_id: Any
) -> None:
    """目标（维护项）必须落在当前管理员范围内：上级可管下级，不能同级或向上。"""
    kind, scope_id = scope
    if kind == "all":
        return
    if kind == "college":
        if int(college_id or 0) != int(scope_id or 0):
            raise forbidden("只能操作本院范围的维护档案", ErrorCode.DATA_SCOPE_DENIED)
        return
    if int(department_id or 0) != int(scope_id or 0):
        raise forbidden("只能操作本教研室范围的维护档案", ErrorCode.DATA_SCOPE_DENIED)


async def _config_audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    *,
    assignment_id: int,
    action: str,
    detail: dict[str, Any],
    meta: dict[str, Any],
) -> None:
    """维护配置的审计流水（查看弹窗的「历史记录」就来自这里）。"""
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=_MAINTENANCE_MODULE,
        operation_type=operation_type,
        target_type=_MAINTENANCE_TARGET,
        target_id=assignment_id,
        target_name=f"维护配置#{assignment_id}",
        detail={"action": action, **detail},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


async def _assignment_item(
    session: AsyncSession, assignment_id: int
) -> MaintenanceItem | None:
    """配置对应的维护项（配置与维护项 1:1）。"""
    return await session.scalar(
        select(MaintenanceItem).where(MaintenanceItem.assignment_id == int(assignment_id))
    )


def _academic_end_date(academic: Any, term: int) -> dt.date | None:
    """学年结束日映射（**单一真源**）：第一/第二学期 → 对应学期末，其余 → 学年末。"""
    return {
        1: academic.term1_end_date,
        2: academic.term2_end_date,
    }.get(int(term), academic.end_date)


async def resolve_deadline(
    session: AsyncSession, year: int, term: int, *, strict: bool = False
) -> dt.date | None:
    """按 `(year, term)` 取学年结束日 —— **唯一实现**（Phase 77 §2.1 / Phase 110 收敛）。

    两种**有意保留**的失败策略，靠 `strict` 开关区分（同一规则、两处调用方）：

    - `strict=False`（默认）→ 学年不存在 / 缺对应结束日期一律 **返回 `None`**；
      补齐自动补建（打开详情）走这条，**绝不 400**（否则老档案连详情都打不开）。
    - `strict=True` → 取不到即 **400**，**报错文案与派发链路逐字一致**（行为不变）。

    Phase 110：原先「取不到就 400」那段逻辑在 `_deadline_default` 里**又抄了一遍**
    （自己 `get_by_start_year` + `_academic_end_date`）—— 两处实现就是两处漂移源。
    现收敛为本函数 + `strict` 开关，`_deadline_default` 退化为薄封装。
    """
    academic = await academic_year_repository.get_by_start_year(session, int(year))
    if academic is None:
        if strict:
            raise bad_request(
                f"该学年（{year}）未配置，请先在「配置中心 → 学年与周期」配置后再保存",
                ErrorCode.INVALID_PARAMETER,
            )
        return None
    end_date = _academic_end_date(academic, term)
    if end_date is None and strict:
        raise bad_request(
            f"该学年（{year}）未配置{'第一' if term == 1 else '第二' if term == 2 else ''}学期结束日期，"
            "请先在「配置中心 → 学年与周期」补齐后再保存",
            ErrorCode.INVALID_PARAMETER,
        )
    return end_date


async def _deadline_default(session: AsyncSession, year: int, term: int) -> dt.date:
    """截止日期留空时的**后端兜底**（派发链路）：`resolve_deadline(strict=True)` 的薄封装。

    - 第一学期 → `term1_end_date`；第二学期 → `term2_end_date`；全学年 → `end_date`；
    - 该学年不存在或对应结束日期缺失 → 400「请先配置学年与周期」（不静默放行）。

    Phase 110：本函数**不再自己查询 / 自己判断**（那是第二份实现），
    只负责把「取不到即 400」的严格语义钉在调用侧；文案仍由 `resolve_deadline` 产出。
    """
    end_date = await resolve_deadline(session, year, term, strict=True)
    if end_date is None:  # pragma: no cover - strict=True 时不可达（防线，不改行为）
        raise bad_request(
            f"该学年（{year}）未配置结束日期，请先在「配置中心 → 学年与周期」配置后再保存",
            ErrorCode.INVALID_PARAMETER,
        )
    return end_date


def _emit_task_center(session: AsyncSession, item: Any, *, action: str) -> None:
    """项目中心实时刷新信号（Phase 59）。

    只推「按组织范围的变更信号」：学院管理员收本院、教研室管理员收本室、超管收全部；
    具体数据仍由前端按自己的权限重新拉接口。行不存在（如刚删除）时静默跳过。
    """
    if item is None:
        return
    queue_event(
        session,
        topic="task-center",
        action=action,
        entity="maintenance_item",
        entity_id=getattr(item, "id", None),
        college_id=getattr(item, "college_id", None),
        department_id=getattr(item, "department_id", None),
    )


async def _notify_users(
    session: AsyncSession,
    rows: list[dict[str, Any]],
) -> int:
    """批量发站内通知（`dedup_key` 冲突自动忽略 —— 催办按天去重靠它）。"""
    if not rows:
        return 0
    return await notification_repository.create_many(session, rows)


def _clip_text(text: str, limit: int = 200) -> str:
    """通知正文裁剪（与 notification_service._clip 同口径，避免跨模块引用私有函数）。"""
    cleaned = (text or "").strip()
    return cleaned if len(cleaned) <= limit else f"{cleaned[: limit - 1]}…"


def _maintenance_notice_rows(
    *,
    user_ids: list[int],
    notice_type: NotificationType,
    title: str,
    message: str,
    ref_id: int | None,
    dedup_key: str,
) -> list[dict[str, Any]]:
    """给一批教师发同一条维护通知（每人一行，`dedup_key` 去重）。"""
    return [
        {
            "user_id": int(uid),
            "type": str(notice_type),
            "level": str(NotificationLevel.INFO),
            "title": title,
            "message": _clip_text(message),
            "ref_type": "maintenance_item",
            "ref_id": ref_id,
            "dedup_key": dedup_key,
        }
        for uid in dict.fromkeys(int(u) for u in user_ids)
    ]


async def _notify_deadline_changed(
    session: AsyncSession,
    *,
    archive: Any,
    item: Any,
    new_deadline: dt.date | None,
    dedup_key_prefix: str,
) -> int:
    """「截止日期已调整」通知 —— **唯一真源**（Phase 90 §2.10）。

    (A)、(B) 两条链**共用同一个函数**（禁止各写一份文案，否则必然漂移）：

    - (A) `update_assignment()`：传 `item`，收件人 = `item.user_id`（该材料归属教师）；
    - (B) `configure_project()`：传 `archive`、`item=None`，
      收件人 = `archive.responsible_user_id`（项目负责人，即「项目人」）。

    收件人**去重**（同一人既是负责人又是成员时只发一条）。`dedup_key_prefix` 由调用方给：
    (A) `assign:{assignment_id}:deadline`、(B) `project:{archive_id}:deadline` —— 前缀不同，
    两条链**互不顶掉**；末尾时间戳允许「同一天多次改截止」各发一条。
    """
    recipients: list[int] = []
    item_user_id = getattr(item, "user_id", None) if item is not None else None
    if item_user_id:
        recipients.append(int(item_user_id))
    elif archive is not None and getattr(archive, "responsible_user_id", None):
        recipients.append(int(archive.responsible_user_id))
    if not recipients:
        return 0
    return await _notify_users(
        session,
        _maintenance_notice_rows(
            user_ids=recipients,
            notice_type=NotificationType.ITEM_DUE,
            title="维护档案截止时间已调整",
            message=(
                f"你负责的维护档案截止时间调整为 "
                f"{new_deadline.isoformat() if new_deadline else '未设置'}，请留意。"
            ),
            ref_id=int(item.id) if item is not None else None,
            dedup_key=f"{dedup_key_prefix}:{int(dt.datetime.now(tz=dt.UTC).timestamp())}",
        ),
    )


async def update_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """「修改配置」：**只允许改 截止时间 + 说明**（Phase 49，防越权改教师/主题/表格）。

    - **只要截止时间变了就通知维护教师** —— Phase 90 §2.10 起**不再要求**「已有提交内容」
      （旧前提 `submitted_at is not None` 让「待维护」的行改截止日期静默无通知）；
    - 全程写审计流水（查看弹窗「历史记录」数据源）。
    """
    from app.schemas.maintenance import MaintenanceAssignmentRow

    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        raise not_found("维护配置不存在")
    item = await _assignment_item(session, assignment_id)
    scope = _config_scope(principal)
    _assert_in_scope(
        scope,
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )

    had_payload = dict(payload.model_dump(exclude_unset=True))
    if not had_payload:
        raise bad_request("没有需要修改的内容（只允许截止时间与说明）", ErrorCode.INVALID_PARAMETER)

    old_deadline = assignment.deadline
    old_remark = getattr(assignment, "remark", None)
    changed_deadline = False
    if payload.clear_deadline:
        # 改空 = 交回后端按学年周期取默认结束日期（同一套兜底）
        new_deadline = await _deadline_default(session, assignment.year, assignment.term)
        assignment.deadline = new_deadline
        changed_deadline = new_deadline != old_deadline
    elif payload.deadline is not None and payload.deadline != old_deadline:
        assignment.deadline = payload.deadline
        changed_deadline = True
    if payload.remark is not None:
        assignment.remark = payload.remark
    if item is not None and changed_deadline:
        item.deadline = assignment.deadline
    await session.flush()

    detail = {
        "deadline": str(assignment.deadline) if assignment.deadline else None,
        "old_deadline": str(old_deadline) if old_deadline else None,
        "remark": assignment.remark,
        "old_remark": old_remark,
    }
    await _config_audit(
        session,
        principal,
        OperationType.UPDATE,
        assignment_id=assignment_id,
        action="config_update",
        detail=detail,
        meta=meta,
    )

    if changed_deadline and item is not None:
        # Phase 90 §2.10：**去掉「已有提交内容」前提** —— 旧写法
        # `item.submitted_at is not None` 让「待维护」的行改截止日期静默无通知。
        # 收件人 / 文案 / dedup_key 口径逐字保留（走共用函数）。
        await _notify_deadline_changed(
            session,
            archive=None,
            item=item,
            new_deadline=assignment.deadline,
            dedup_key_prefix=f"assign:{assignment_id}:deadline",
        )

    _emit_task_center(session, item, action="updated")
    return MaintenanceAssignmentRow(
        assignment_id=int(assignment.id),
        item_id=int(item.id) if item is not None else None,
        item_status=item.status if item is not None else None,
        user_id=int(assignment.user_id),
        user_name=None,
        form_id=int(assignment.form_id) if assignment.form_id else None,
        year=int(assignment.year),
        term=int(assignment.term),
        deadline=assignment.deadline,
        copies=int(assignment.copies),
        required=bool(assignment.required),
        remark=assignment.remark,
        status=assignment.status,
        archive_id=int(item.archive_id) if item is not None and item.archive_id else None,
    ).model_dump()


def merge_rows_by_item(
    primary: list[dict[str, Any]],
    synthetic: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Phase 92 §I.3（候选 A）：合成行并入派发行，**同一 `item_id` 只保留一条**（纯函数）。

    先入者优先：`primary`（有派发行）在前、`synthetic`（无派发行）在后，
    故两路命中时保留**有派发行**的那条（§I.3.2「去重」口径）。
    `item_id` 为空的行（派发行无关联材料）不参与去重，原样保留。
    """
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for row in (*primary, *synthetic):
        item_id = row.get("item_id")
        if item_id is not None:
            key = int(item_id)
            if key in seen:
                continue
            seen.add(key)
        out.append(row)
    return out


async def list_member_project_materials(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    scope_college_id: int | None = None,
    scope_all: bool = False,
    archive_scope: str | None = None,
    status: str | None = None,
    year: int | None = None,
    term: int | None = None,
    include_archived: bool = False,
) -> list[tuple[MaintenanceItem, int, str, int | None]]:
    """Phase 92 §I.3（候选 A）：「我是成员的项目档案」下**未派发**的材料（只读）。

    返回 `[(item, archive_id, 我的角色, archive.responsible_user_id)]`。条件（写死，§I.3.2）：

    - 我是该档案的 `archive_member`（`role` ∈ {OWNER, CONTRIBUTOR}）；
    - 材料未派发（`maintenance_item.assignment_id IS NULL`）—— 派发过的走既有派发行；
    - 材料未作废（`maintenance_item.status != 'cancelled'`）；
    - 档案是**项目档案**、**未归档**（`archive.status != 'archived'`）、未软删；
    - 角色收敛：`OWNER` → 该档案**全部**材料；`CONTRIBUTOR` → **只收自己那条**
      （`item.user_id == 我`）。

    `include_archived=True`（Phase 239）：放开「未归档」这一条，给「维护档案」页的
    「已归档」状态卡用；其它调用方保持默认（排除归档）。

    `status` 过滤口径见 §I.3.2：请求 `cancelled` 直接空（合成行恒为非作废材料）；
    请求 `active`（「维护中」）收全部非作废材料；其它值按材料状态精确匹配。
    """
    if status == "cancelled":
        return []
    stmt = (
        select(
            MaintenanceItem,
            Archive.id,
            ArchiveMember.role,
            Archive.responsible_user_id,
        )
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .join(
            ArchiveMember,
            (ArchiveMember.archive_id == MaintenanceItem.archive_id)
            & (ArchiveMember.user_id == int(user_id or 0)),
            isouter=True,
        )
        .where(
            MaintenanceItem.archive_id.is_not(None),
            MaintenanceItem.assignment_id.is_(None),
            MaintenanceItem.status != "cancelled",
            Archive.archive_type == str(ArchiveType.PROJECT),
            Archive.deleted_at.is_(None),
        )
        .order_by(MaintenanceItem.id.desc())
    )
    # Phase 320：管理员口径 —— 按学院范围直接列**全部项目档案材料**（不要求是成员），
    # 这样院系管理员能在这里看到分给各职能部门 / 各教研室的档案。
    if archive_scope == "college":
        stmt = stmt.where(Archive.department_id == Archive.college_id)
    elif archive_scope == "department":
        stmt = stmt.where(Archive.department_id != Archive.college_id)
    if scope_all:
        pass
    elif scope_college_id is not None:
        stmt = stmt.where(Archive.college_id == int(scope_college_id))
    else:
        stmt = stmt.where(
            or_(
                ArchiveMember.role == str(ArchiveMemberRole.OWNER),
                MaintenanceItem.user_id == int(user_id or 0),
            )
        )
    if not include_archived:
        stmt = stmt.where(Archive.status != str(ArchiveStatus.ARCHIVED))
    if status and status != "active":
        stmt = stmt.where(MaintenanceItem.status == status)
    if year:
        stmt = stmt.where(MaintenanceItem.year == int(year))
    if term is not None:
        stmt = stmt.where(MaintenanceItem.term == int(term))
    rows = (await session.execute(stmt)).all()
    return [(r[0], int(r[1]), str(r[2] or "OWNER"), r[3]) for r in rows]


async def _member_material_rows(
    session: AsyncSession,
    member_rows: list[tuple[MaintenanceItem, int, str, int | None]],
) -> list[dict[str, Any]]:
    """把「我是成员的项目档案下未派发材料」组装成 `MaintenanceAssignmentRow`**同形**合成行。

    字段口径（§I.3.2）：`assignment_id = None`、`member_role` = `archive_member.role`、
    `owner_name` = `archive.responsible_user_id` 的姓名、`status`/`item_status` = 材料状态；
    立项人复用 `_initiators_for_items`（项目档案 → `task_batch.created_by`）。
    """
    if not member_rows:
        return []
    from app.schemas.maintenance import MaintenanceAssignmentRow

    items = [r[0] for r in member_rows]
    roles = {int(r[0].id): str(r[2]) for r in member_rows}
    archive_by_item = {int(r[0].id): int(r[1]) for r in member_rows}
    owner_by_archive = {int(r[1]): r[3] for r in member_rows}
    archive_ids = set(archive_by_item.values())
    form_ids = {int(i.form_id) for i in items if i.form_id}
    user_ids = {int(i.user_id) for i in items} | {
        int(o) for o in owner_by_archive.values() if o
    }

    form_names: dict[int, str] = {}
    theme_map: dict[int, tuple[str | None, str | None, str | None, str | None]] = {}
    if form_ids:
        form_names = {
            int(f.id): f.name
            for f in (
                await session.scalars(
                    select(ArchiveForm).where(ArchiveForm.id.in_(form_ids))
                )
            ).all()
        }
        for fid, tcode, tname, fname, tseq in (
            await session.execute(
                select(
                    FormCatalogTopic.form_id,
                    ArchiveForm.theme_code,
                    ArchiveCategory.name,
                    ArchiveForm.name,
                    ArchiveForm.theme_seq,
                )
                .join(ArchiveForm, ArchiveForm.id == FormCatalogTopic.form_id)
                .join(ArchiveCategory, ArchiveCategory.id == FormCatalogTopic.topic_id)
                .where(FormCatalogTopic.form_id.in_(form_ids))
                .order_by(FormCatalogTopic.id)
            )
        ).all():
            display = f"{tcode}-{tseq}" if tcode and tseq else fname
            theme_map.setdefault(int(fid), (tcode, tname, fname, display))
    archive_names = {
        int(aid): str(name)
        for aid, name in (
            await session.execute(
                select(Archive.id, Archive.name).where(Archive.id.in_(archive_ids))
            )
        ).all()
    }
    names = (
        {
            int(u.id): u.real_name
            for u in (
                await session.scalars(
                    select(SysUser).where(SysUser.id.in_(user_ids))
                )
            ).all()
        }
        if user_ids
        else {}
    )
    initiators = await _initiators_for_items(session, items)

    out: list[dict[str, Any]] = []
    for item in items:
        iid = int(item.id)
        archive_id = archive_by_item[iid]
        form_id = int(item.form_id) if item.form_id else None
        theme = theme_map.get(form_id) if form_id is not None else None
        tcode, tname, _fname, disp = (
            theme if theme is not None else (None, None, None, None)
        )
        owner_id = owner_by_archive.get(archive_id)
        out.append(
            MaintenanceAssignmentRow(
                assignment_id=None,
                item_id=iid,
                item_status=str(item.status),
                user_id=int(item.user_id),
                user_name=names.get(int(item.user_id)),
                theme_code=tcode,
                theme_name=tname,
                form_id=form_id,
                display_no=disp,
                form_name=form_names.get(form_id) if form_id else None,
                year=int(item.year),
                term=int(item.term),
                deadline=item.deadline,
                copies=1,
                required=False,
                remark=item.remark,
                status=str(item.status),
                archive_id=archive_id,
                archive_type=str(ArchiveType.PROJECT),
                member_role=roles.get(iid),
                project_name=archive_names.get(archive_id),
                owner_name=names.get(int(owner_id)) if owner_id else None,
                created_by=None,
                source_type=str(item.source_type) if item.source_type else None,
                **initiators.get(iid, {}),
            ).model_dump()
        )
    return out


async def list_assignments(
    session: AsyncSession,
    *,
    principal: Principal,
    department_task_id: int | None = None,
    user_id: int | None = None,
    status: str | None = None,
    year: int | None = None,
    term: int | None = None,
    role_code: str | None = None,
    force_user_id: int | None = None,
    maintenance_only: bool = False,
    include_archived: bool = False,
    include_all_users: bool = False,
    archive_scope: str | None = None,
    member_scope_college_id: int | None = None,
    member_scope_all: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """「目前维护中的档案」面板列表（Phase 49 建立，**组织范围后端强制**）。

    - 范围：超管全量 / 学院看本院（`item.college_id`）/ 教研室看本室（`item.department_id`）。
      无任务直配的配置不挂 `department_task`，旧按任务过滤会让管理员看不到自己配的；
    - Phase 53 **角色口径**：学院端只面向**本院教研室管理员**
      （`role_code`，缺省 `DEPARTMENT_ADMIN`；指定 `user_id` 时也校验该人持此角色）；
      教研室端只按本室范围，不叠加角色（本室教师即配置对象）；
    - `force_user_id`：Phase 53「我维护的档案」通道——跳过组织范围，只按本人过滤
      （学院管理员自己的维护项 `department_id` 为空，走组织范围会被漏掉）；
    - `maintenance_only`：Phase 171 配置面板专用——排除项目档案绑定的配置行，
      只留维护档案（未派发行保留，供修复 / 清理）；
    - `include_archived`：Phase 239「维护档案」页专用——把 Phase 150 排除掉的
      已归档行**放回来**（那页有「已归档」状态卡）。默认 False，其它入口不受影响；
    - 行：教师 / 主题 / 表格（无表 = 仅附件）/ 学年学期 / 截止时间 / 状态。
    """
    from sqlalchemy import func

    from app.schemas.maintenance import MaintenanceAssignmentRow

    scope_kind, scope_id = _config_scope(principal)
    conditions = []
    if scope_kind == "department":
        conditions.append(MaintenanceItem.department_id == int(scope_id or 0))
    elif scope_kind == "college":
        conditions.append(MaintenanceItem.college_id == int(scope_id or 0))
    if force_user_id:
        conditions = [MaintenanceAssignment.user_id == int(force_user_id)]
    elif include_all_users:
        # Phase 320（用户口径「院系管理员应该可以看到所有院系档案+教研室档案」）：
        # 管理员看**本院全部**维护行，不再只看"教研室管理员的配置行"。
        conditions = []
    else:
        if scope_kind == "college":
            # 学院端配置页只管**本院教研室管理员**：默认且强制该角色，不靠前端传参
            target_role = (role_code or "DEPARTMENT_ADMIN").upper()
            admin_ids = await _user_ids_by_role(
                session, target_role, college_id=int(scope_id or 0)
            )
            if user_id:
                if int(user_id) not in admin_ids:
                    raise forbidden(
                        "学院端只能查看本院教研室管理员的维护档案",
                        ErrorCode.DATA_SCOPE_DENIED,
                    )
                conditions.append(MaintenanceAssignment.user_id == int(user_id))
            else:
                conditions.append(
                    MaintenanceAssignment.user_id.in_(admin_ids or [0])
                )
        elif role_code:
            role_ids = await _user_ids_by_role(
                session,
                role_code,
                college_id=int(scope_id or 0) if scope_kind == "college" else None,
                department_id=int(scope_id or 0) if scope_kind == "department" else None,
            )
            conditions.append(MaintenanceAssignment.user_id.in_(role_ids or [0]))
    if department_task_id is not None:
        conditions.append(MaintenanceAssignment.department_task_id == int(department_task_id))
    if user_id is not None:
        conditions.append(MaintenanceAssignment.user_id == int(user_id))
    if status:
        conditions.append(MaintenanceAssignment.status == status)
    if year:
        conditions.append(MaintenanceAssignment.year == int(year))
    if term is not None:
        conditions.append(MaintenanceAssignment.term == int(term))

    # Phase 171：配置面板只展示**维护档案** —— 项目档案由项目页签独立管理。
    # 排除挂在项目档案上的配置行（`_project_bound_assignment_ids`），同时保留
    # 未派发行 / 尚未建档的行（它们是「修复 / 清理」入口，不能一起过滤掉）。
    # `/self/assignments`（「我维护的档案」）不传该参数，项目合成行行为不变。
    if maintenance_only:
        conditions.append(
            MaintenanceAssignment.id.not_in(_project_bound_assignment_ids())
        )
        conditions.append(
            or_(
                MaintenanceItem.id.is_(None),
                MaintenanceItem.archive_id.is_(None),
                Archive.archive_type == str(ArchiveType.MAINTENANCE),
            )
        )

    # Phase 150：已归档档案不再出现在「维护档案配置 / 我维护的档案」两处列表。
    # 未派发行（MaintenanceItem 为空）保留，供既有「修复」/清理入口处理；
    # 有材料但档案已归档 → 排除。项目合成行由 list_member_project_materials
    # 自行排除 archived，口径一致。
    #
    # Phase 239（2026-11-20 用户裁决）：「维护档案」页加了「已归档」状态卡，
    # 点了要能看到对应档案 ⇒ 该页必须能拿到归档行。做法是**加开关而不是改默认**：
    # `include_archived=True` 只在 `/maintenance/self/assignments` 由那一页传，
    # 「维护档案配置」等其它入口继续按 Phase 150 排除。
    visible_condition = or_(
        MaintenanceItem.archive_id.is_(None),
        Archive.status != str(ArchiveStatus.ARCHIVED),
    )
    base = (
        select(MaintenanceAssignment, MaintenanceItem)
        .join(
            MaintenanceItem,
            MaintenanceItem.assignment_id == MaintenanceAssignment.id,
            isouter=True,
        )
        .join(Archive, Archive.id == MaintenanceItem.archive_id, isouter=True)
        .where(*conditions)
    )
    if not include_archived:
        base = base.where(visible_condition)
    if archive_scope == "college":
        base = base.where(Archive.department_id == Archive.college_id)
    elif archive_scope == "department":
        base = base.where(Archive.department_id != Archive.college_id)
    offset, limit = _paginate(page, page_size)
    # Phase 92 §I.3（候选 A）：「我维护的档案」通道（`force_user_id`）除派发行外，还要
    # 并入「我是成员的项目档案下、未派发、未作废的材料」合成行。
    if force_user_id:
        member_rows = await list_member_project_materials(
            session,
            user_id=int(force_user_id),
            status=status,
            year=year,
            term=term,
            include_archived=include_archived,
            archive_scope=archive_scope,
        )
    elif member_scope_all or member_scope_college_id is not None:
        member_rows = await list_member_project_materials(
            session,
            scope_all=member_scope_all,
            scope_college_id=None if member_scope_all else int(member_scope_college_id or 0),
            status=status,
            year=year,
            term=term,
            include_archived=include_archived,
            archive_scope=archive_scope,
        )
    else:
        member_rows = []
    if member_rows:
        # 有合成行 → 必须取全量派发行，才能与合成行在 Python 侧统一分页（本通道 = 单人，量可控）
        rows = (
            await session.execute(base.order_by(MaintenanceAssignment.id.desc()))
        ).all()
        total = 0
    else:
        count_stmt = (
            select(MaintenanceAssignment.id)
            .join(
                MaintenanceItem,
                MaintenanceItem.assignment_id == MaintenanceAssignment.id,
                isouter=True,
            )
            .join(Archive, Archive.id == MaintenanceItem.archive_id, isouter=True)
            .where(*conditions)
        )
        # 与 `base` 同源：`include_archived` 时计数也不再排除归档行（否则「已归档」
        # 卡点开是空的、分页也算错）
        if not include_archived:
            count_stmt = count_stmt.where(visible_condition)
        total = int(
            await session.scalar(select(func.count()).select_from(count_stmt.subquery())) or 0
        )
        rows = (
            await session.execute(
                base.order_by(MaintenanceAssignment.id.desc()).offset(offset).limit(limit)
            )
        ).all()

    assignments = [r[0] for r in rows]
    items = {int(r[1].assignment_id): r[1] for r in rows if r[1] is not None}
    user_ids = {int(a.user_id) for a in assignments}
    user_names = {
        int(u.id): u.real_name
        for u in (await session.scalars(select(SysUser).where(SysUser.id.in_(user_ids)))).all()
    } if user_ids else {}
    form_ids = {int(a.form_id) for a in assignments if a.form_id}
    theme_map: dict[int, tuple[str | None, str | None, str | None, str | None]] = {}
    if form_ids:
        trows = (
            await session.execute(
                select(
                    FormCatalogTopic.form_id,
                    ArchiveForm.theme_code,
                    ArchiveCategory.name,
                    ArchiveForm.name,
                    ArchiveForm.theme_seq,
                )
                .join(ArchiveForm, ArchiveForm.id == FormCatalogTopic.form_id)
                .join(ArchiveCategory, ArchiveCategory.id == FormCatalogTopic.topic_id)
                .where(FormCatalogTopic.form_id.in_(form_ids))
                .order_by(FormCatalogTopic.id)
            )
        ).all()
        for fid, tcode, tname, fname, tseq in trows:
            display = f"{tcode}-{tseq}" if tcode and tseq else fname
            theme_map.setdefault(int(fid), (tcode, tname, fname, display))
    form_names = {
        int(f.id): f.name
        for f in (await session.scalars(select(ArchiveForm).where(ArchiveForm.id.in_(form_ids)))).all()
    } if form_ids else {}
    # 2026-10-05：补「档案类型 / 成员角色」，供「我维护的档案」分流：
    # 维护档案只填报（到期自动归档）；项目档案只有负责人能提交。
    archive_ids = {int(i.archive_id) for i in items.values() if i.archive_id}
    archive_types: dict[int, str] = {}
    archive_statuses: dict[int, str] = {}
    member_roles: dict[tuple[int, int], str] = {}
    if archive_ids:
        _archive_rows = (
            await session.execute(
                select(Archive.id, Archive.archive_type, Archive.status).where(
                    Archive.id.in_(archive_ids)
                )
            )
        ).all()
        archive_types = {int(aid): str(atype) for aid, atype, _st in _archive_rows}
        # Phase 101 §A：档案状态（draft/rejected 可作废；submitted/archived/void 填阻止原因）
        archive_statuses = {int(aid): str(_st) for aid, _atype, _st in _archive_rows}
        member_roles = {
            (int(aid), int(uid)): str(role)
            for aid, uid, role in (
                await session.execute(
                    select(
                        ArchiveMember.archive_id,
                        ArchiveMember.user_id,
                        ArchiveMember.role,
                    ).where(ArchiveMember.archive_id.in_(archive_ids))
                )
            ).all()
        }
        archive_names = {
            int(aid): str(name)
            for aid, name in (
                await session.execute(
                    select(Archive.id, Archive.name).where(Archive.id.in_(archive_ids))
                )
            ).all()
        }
        owner_by_archive = {
            int(aid): int(uid)
            for (aid, uid), role in member_roles.items()
            if role == "OWNER"
        }
        owner_user_ids = set(owner_by_archive.values()) - set(user_names)
        if owner_user_ids:
            user_names.update(
                {
                    int(u.id): u.real_name
                    for u in (
                        await session.scalars(
                            select(SysUser).where(SysUser.id.in_(owner_user_ids))
                        )
                    ).all()
                }
            )
    else:
        archive_names = {}
        archive_statuses = {}
        owner_by_archive = {}

    # Phase 101 §A：每个档案的「未作废材料数」—— 一次 GROUP BY 批量取，**禁止 N+1**。
    live_counts: dict[int, int] = {}
    if archive_ids:
        live_counts = {
            int(aid): int(cnt)
            for aid, cnt in (
                await session.execute(
                    select(MaintenanceItem.archive_id, func.count())
                    .where(
                        MaintenanceItem.archive_id.in_(archive_ids),
                        MaintenanceItem.status != "cancelled",
                    )
                    .group_by(MaintenanceItem.archive_id)
                )
            ).all()
        }

    # Phase 87 §2.1：立项人（批量解析，无 N+1）
    initiators = await _initiators_for_assignments(session, assignments, items)
    items_out: list[dict[str, Any]] = []
    for assignment in assignments:
        item = items.get(int(assignment.id))
        form_id = int(assignment.form_id) if assignment.form_id else None
        # Phase 101 §A：撤销 / 作废整个档案的能力位（后端唯一真源，前端只读）
        row_archive_id = int(item.archive_id) if item is not None and item.archive_id else None
        row_live_count = live_counts.get(row_archive_id, 0) if row_archive_id else 0
        row_archive_status = archive_statuses.get(row_archive_id) if row_archive_id else None
        row_item_status = str(item.status) if item is not None else None
        # Phase 148：最后一份材料也允许点「撤销」——命中时整档作废（不再形成死路）。
        last_material_voidable = bool(
            row_live_count == 1
            and row_archive_id is not None
            and archive_types.get(row_archive_id) == str(ArchiveType.MAINTENANCE)
            and row_archive_status in ("draft", "rejected")
        )
        # Phase 174：未建档（archive_id is NULL）的待维护记录也必须能撤销。
        # 这类记录没有 archive 行，不能用 live_count / last_material_voidable
        # 判断；cancel_assignment() 会走 _revoke_orphan_assignment() 删除
        # 维护项和配置。已提交/已归档的终态材料仍然禁止。
        orphan_cancellable = bool(
            row_archive_id is None
            and row_item_status not in _ITEM_CANCEL_BLOCKED_STATUSES
        )
        can_cancel_assignment = bool(
            item is not None
            and (orphan_cancellable or row_live_count > 1 or last_material_voidable)
            and row_item_status not in _ITEM_CANCEL_BLOCKED_STATUSES
            and str(assignment.status) not in _ASSIGN_TERMINAL_STATUSES
        )
        cancel_blocked_reason = None
        if not can_cancel_assignment:
            if item is None:
                cancel_blocked_reason = "没有可撤销的材料"
            elif str(assignment.status) in _ASSIGN_TERMINAL_STATUSES:
                cancel_blocked_reason = "配置已结束，不能撤销"
            elif row_item_status in _ITEM_CANCEL_BLOCKED_STATUSES:
                cancel_blocked_reason = "材料已提交或已归档，不能撤销"
            else:
                cancel_blocked_reason = "该档案必须至少保留一份材料，不能撤销最后一份材料"
        can_void_archive = last_material_voidable
        void_blocked_reason: str | None = None
        if not can_void_archive:
            if row_archive_status in ("submitted", "reviewing"):
                void_blocked_reason = "档案正在审核中，不能作废"
            elif row_archive_status == str(ArchiveStatus.ARCHIVED):
                void_blocked_reason = "档案已归档，不能作废"
            elif row_archive_status == str(ArchiveStatus.VOID):
                void_blocked_reason = "档案已作废"
        theme = theme_map.get(form_id) if form_id is not None else None
        tcode, tname, _fname, disp = theme if theme is not None else (None, None, None, None)
        items_out.append(
            MaintenanceAssignmentRow(
                assignment_id=int(assignment.id),
                item_id=int(item.id) if item is not None else None,
                item_status=item.status if item is not None else None,
                user_id=int(assignment.user_id),
                user_name=user_names.get(int(assignment.user_id)),
                theme_code=tcode,
                theme_name=tname,
                form_id=form_id,
                # Phase 49：无表格 = 仅附件（display_no 为空，前端显示「仅附件」）
                display_no=disp,
                form_name=form_names.get(form_id) if form_id else None,
                year=int(assignment.year),
                term=int(assignment.term),
                deadline=assignment.deadline,
                copies=int(assignment.copies),
                required=bool(assignment.required),
                remark=getattr(assignment, "remark", None),
                status=assignment.status,
                archive_id=int(item.archive_id) if item is not None and item.archive_id else None,
                archive_status=row_archive_status,
                can_delete_record=_can_delete_self_record(
                    principal,
                    archive_type=archive_types.get(row_archive_id) if row_archive_id else None,
                    archive_status=row_archive_status,
                    assignment_status=str(assignment.status),
                    item_status=str(row_item_status or ""),
                    has_assignment=True,
                    has_archive=bool(row_archive_id),
                ),
                # Phase 101 §A：撤销 / 作废整个档案（最后一条材料时的出路）能力位
                live_material_count=row_live_count,
                can_cancel_assignment=can_cancel_assignment,
                cancel_blocked_reason=cancel_blocked_reason,
                can_void_archive=can_void_archive,
                void_blocked_reason=void_blocked_reason,
                archive_type=(
                    archive_types.get(int(item.archive_id))
                    if item is not None and item.archive_id
                    else None
                ),
                member_role=(
                    member_roles.get((int(item.archive_id), int(assignment.user_id)))
                    if item is not None and item.archive_id
                    else None
                ),
                project_name=(
                    archive_names.get(int(item.archive_id))
                    if item is not None and item.archive_id
                    else None
                ),
                owner_name=(
                    user_names.get(owner_by_archive.get(int(item.archive_id), 0))
                    if item is not None and item.archive_id
                    else None
                ),
                created_by=(
                    int(assignment.created_by)
                    if getattr(assignment, "created_by", None)
                    else None
                ),
                source_type=str(getattr(assignment, "source_type", None) or "") or None,
                # Phase 87 §2.1：立项人（角色供前端渲染角色标签）
                **initiators.get(int(assignment.id), {}),
            ).model_dump()
        )
    if not member_rows:
        return {"items": items_out, "total": total}

    # Phase 104：项目档案是「一个档案挂多份材料」，列表必须按 archive_id 聚合。
    # 已有派发行的项目档案不再追加无派发合成行；没有派发行时，同一项目档案的多条
    # 无派发材料也只保留一行代表行。
    synthetic = await _member_material_rows(session, member_rows)
    primary_project_archives = {
        int(row["archive_id"])
        for row in items_out
        if row.get("archive_type") == str(ArchiveType.PROJECT) and row.get("archive_id")
    }
    synthetic = [
        row
        for row in synthetic
        if int(row.get("archive_id") or 0) not in primary_project_archives
    ]
    deduped_synthetic: list[dict[str, Any]] = []
    synthetic_by_archive: dict[int, dict[str, Any]] = {}
    for row in synthetic:
        archive_id = row.get("archive_id")
        if archive_id is None:
            deduped_synthetic.append(row)
            continue
        key = int(archive_id)
        current = synthetic_by_archive.get(key)
        if current is None:
            synthetic_by_archive[key] = row
            continue
        # 同一项目档案的多条无派发材料：优先展示可编辑的 draft，其次保留首条。
        if row.get("item_status") == "draft" and current.get("item_status") != "draft":
            synthetic_by_archive[key] = row
    deduped_synthetic.extend(synthetic_by_archive.values())
    merged = merge_rows_by_item(items_out, deduped_synthetic)
    return {"items": merged[offset : offset + limit], "total": len(merged)}


# --------------------------------------------------------------------------- #
# Phase 163：维护档案「撤销 = 全删」
# --------------------------------------------------------------------------- #
#: 撤销维护档案的审计动作（`detail.action`；`_discard_draft_core` 也用它）
_REVOKE_AUDIT_ACTION = "revoke_maintenance_archive"
#: 教师遇到「档案含他人材料」的拒绝文案（前端按原文案透出）
_REVOKE_OTHERS_MESSAGE = "该档案含他人材料，请联系管理员撤销"


async def _revoke_archive_of_item(
    session: AsyncSession, item: MaintenanceItem | None
) -> Archive | None:
    """取材料挂的档案（软删 / 不存在 → `None`）。"""
    archive_id = getattr(item, "archive_id", None) if item is not None else None
    if not archive_id:
        return None
    archive = await session.get(Archive, int(archive_id))
    if archive is None or getattr(archive, "deleted_at", None) is not None:
        return None
    return archive


async def _others_material_count(
    session: AsyncSession, *, archive_id: int, user_id: int
) -> int:
    """别人在这个档案里的材料条数（含已作废；撤销会统一转为 cancelled）。"""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == int(archive_id),
                MaintenanceItem.user_id != int(user_id),
            )
        )
        or 0
    )


async def _apply_archive_revocation(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    reason: str,
    meta: dict[str, Any],
    source: str,
) -> dict[str, Any]:
    """把档案转为只读 void，并同步维护项/配置；绝不删除业务记录。"""
    archive_status = str(getattr(archive.status, "value", archive.status))
    already_revoked = archive_status == str(ArchiveStatus.VOID)
    archive_id = int(archive.id)

    if not already_revoked:
        archive.status = ArchiveStatus.VOID
        archive.review_kind = None
        archive.review_submitter_id = None
        archive.prev_status = None
        if str(getattr(archive, "archive_type", "") or "") != str(ArchiveType.PROJECT):
            archive.lifecycle_status = "closed"

    items = list(
        (
            await session.scalars(
                select(MaintenanceItem).where(MaintenanceItem.archive_id == archive_id)
            )
        ).all()
    )
    assignment_ids = sorted(
        {
            int(assignment_id)
            for item in items
            if (assignment_id := getattr(item, "assignment_id", None)) is not None
        }
    )
    changed_items: list[MaintenanceItem] = []
    for item in items:
        if str(getattr(item, "status", "")) != "cancelled":
            item.status = "cancelled"
            changed_items.append(item)

    assignments: list[MaintenanceAssignment] = []
    if assignment_ids:
        assignments = list(
            (
                await session.scalars(
                    select(MaintenanceAssignment).where(
                        MaintenanceAssignment.id.in_(assignment_ids)
                    )
                )
            ).all()
        )
        for assignment in assignments:
            assignment.status = "cancelled"
    await session.flush()

    if not already_revoked:
        if changed_items:
            for item in changed_items:
                _emit_task_center(session, item, action="cancelled")
        member_ids = list(
            (
                await session.scalars(
                    select(ArchiveMember.user_id).where(ArchiveMember.archive_id == archive_id)
                )
            ).all()
        )
        user_ids = {
            int(uid)
            for uid in [
                getattr(archive, "responsible_user_id", None),
                getattr(archive, "uploader_id", None),
                *[getattr(item, "user_id", None) for item in items],
                *member_ids,
            ]
            if uid is not None
        }
        await _notify_users(
            session,
            _project_notice_rows(
                user_ids=sorted(user_ids),
                title="档案已撤销",
                message=f"档案「{archive.name}」已被撤销，相关维护项不再需要完成。",
                archive_id=archive_id,
            ),
        )
        await _project_audit(
            session,
            principal,
            archive=archive,
            action="revoke",
            detail={
                "reason": reason,
                "source": source,
                "materials_cancelled": len(changed_items),
                "assignments_cancelled": len(assignments),
                "status": str(archive.status),
            },
            meta=meta,
        )
        queue_event(
            session,
            topic="archives",
            action="updated",
            entity="archive",
            entity_id=archive_id,
            college_id=int(archive.college_id),
            department_id=int(archive.department_id),
        )

    return {
        "archive_id": archive_id,
        "archive_no": str(getattr(archive, "archive_no", "") or ""),
        "status": str(archive.status),
        "revoked": True,
        "already_revoked": already_revoked,
        "materials": len(items),
        "assignments": len(assignment_ids),
        "files_removed": 0,
        "source": source,
    }


async def revoke_maintenance_archive_core(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    reason: str | None,
    meta: dict[str, Any],
    source: str,
) -> dict[str, Any]:
    """撤销维护档案 = **整档物理删除**（配置 / 材料 / 文件 / 档案本体）。

    项目档案不走这里：项目“撤销配置”只撤指派，项目档案本体必须保留。
    """
    from app.services import archive_service

    archive_id = int(archive.id)
    archive_no = str(getattr(archive, "archive_no", "") or "")
    reason_text = (reason or "").strip() or "撤销维护档案"
    result = await archive_service._discard_draft_core(  # noqa: SLF001
        session,
        archive=archive,
        principal=principal,
        meta=meta,
        audit_action=_REVOKE_AUDIT_ACTION,
        audit_reason=reason_text,
        delete_assignments=True,
    )
    return {
        "archive_id": archive_id,
        "archive_no": archive_no,
        "status": "deleted",
        "revoked": True,
        "already_revoked": False,
        "materials": int(result.materials),
        "assignments": int(result.assignments),
        "files_removed": int(result.files_removed),
        "source": source,
    }


async def _revoke_orphan_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment: Any,
    item: MaintenanceItem | None,
    reason: str | None,
    source: str,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """档案已不在（被别人的链路删掉 / 从未建档）→ 只清配置与材料行，返回 `already_revoked`。

    Phase 163 §2.5：这种情形返回 **200**，不 404、不 500 —— 用户点的是「撤销」，目标状态
    （这条路继续存在）已经达成；剩下的孤儿配置顺手清掉，否则它会永远挂在列表里。
    """
    materials = 1 if item is not None else 0
    if item is not None:
        _emit_task_center(session, item, action="deleted")
        await session.delete(item)
    await session.delete(assignment)
    await session.flush()
    await _config_audit(
        session,
        principal,
        OperationType.DELETE,
        assignment_id=int(assignment.id),
        action=_REVOKE_AUDIT_ACTION,
        detail={
            "archive_id": None,
            "archive_no": None,
            "materials": materials,
            "assignments": 1,
            "files_removed": 0,
            "objects_pending": 0,
            "already_revoked": True,
            "reason": reason,
            "source": source,
        },
        meta=meta,
    )
    return {
        "archive_id": None,
        "archive_no": None,
        "revoked": True,
        "already_revoked": True,
        "assignments": 1,
        "materials": materials,
        "files_removed": 0,
        "source": source,
    }


async def _legacy_cancel(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment: Any,
    item: MaintenanceItem | None,
    audit_action: str,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """**项目档案**的「撤销配置」：行为与 Phase 162 完全一致（改状态、不动物业档案）。

    维护档案走 `revoke_maintenance_archive_core`（全删）；项目档案绝不能整档删 ——
    它承载的是项目下发的材料，删掉等于毁掉别人的项目档。所以 Phase 98 §5.1 / §5.3 的三道
    老护栏（终态配置 / 已提交材料 / 至少留一份材料）**原样保留在这条分支里**。
    """
    if str(assignment.status) in _ASSIGN_TERMINAL_STATUSES:
        raise bad_request(
            "该配置已结束（已归档/已完成/已撤销），无需重复撤销", ErrorCode.INVALID_PARAMETER
        )
    if item is not None and str(item.status) in _ITEM_CANCEL_BLOCKED_STATUSES:
        raise bad_request(
            "该材料已提交/已归档，不能撤销；如需变更请走归档后修改审核",
            ErrorCode.INVALID_PARAMETER,
        )
    await _assert_material_floor(session, item)
    assignment.status = "cancelled"
    if item is not None and item.status not in ("archived", "completed"):
        item.status = "cancelled"
    await session.flush()
    await _config_audit(
        session,
        principal,
        OperationType.UPDATE,
        assignment_id=int(assignment.id),
        action=audit_action,
        detail={"user_id": int(assignment.user_id), "item_status": item.status if item else None},
        meta=meta,
    )
    _emit_task_center(session, item, action="cancelled")
    return {"assignment_id": int(assignment.id), "status": "cancelled"}


async def _revoke_or_cancel(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment: Any,
    item: MaintenanceItem | None,
    reason: str | None,
    source: str,
    meta: dict[str, Any],
    deny_others: bool,
) -> dict[str, Any]:
    """四条撤销入口的共用分支：维护档案改 void，项目配置只撤配置，无档案配置清孤儿。

    deny_others：教师本人通道为 True；档案含他人材料时拒绝，避免连带撤销别人的内容。
    """
    archive = await _revoke_archive_of_item(session, item)
    if archive is not None and str(getattr(archive, "archive_type", "") or "") != str(
        ArchiveType.MAINTENANCE
    ):
        # 项目档案：不整档删（Phase 163 §5「项目档案 void 行为不变」）
        return await _legacy_cancel(
            session,
            principal=principal,
            assignment=assignment,
            item=item,
            audit_action="self_cancel" if source.startswith("self") else "cancel",
            meta=meta,
        )
    if archive is None:
        return await _revoke_orphan_assignment(
            session,
            principal=principal,
            assignment=assignment,
            item=item,
            reason=reason,
            source=source,
            meta=meta,
        )
    if deny_others and await _others_material_count(
        session, archive_id=int(archive.id), user_id=int(principal.user_id)
    ):
        raise forbidden(_REVOKE_OTHERS_MESSAGE, ErrorCode.PERMISSION_DENIED)
    reason_text = (reason or "").strip()
    if not reason_text:
        raise bad_request("请填写撤销原因", ErrorCode.INVALID_PARAMETER)
    return await revoke_archive(
        session,
        principal=principal,
        archive_id=int(archive.id),
        reason=reason_text,
        meta=meta,
        allow_config_admin=(source in {"config", "self"}),
    )


async def cancel_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    meta: dict[str, Any],
    reason: str | None = None,
) -> dict[str, Any]:
    """撤销维护配置：维护档案转 void，项目配置只撤该配置；组织范围由后端强制。
    """
    reason_text = (reason or "").strip()
    if not reason_text:
        raise bad_request("请填写撤销原因", ErrorCode.INVALID_PARAMETER)
    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        return {
            "archive_id": None,
            "already_revoked": True,
            "revoked": True,
            "assignments": 0,
            "materials": 0,
        }
    item = await _assignment_item(session, assignment_id)
    _assert_in_scope(
        _config_scope(principal),
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )
    return await _revoke_or_cancel(
        session,
        principal=principal,
        assignment=assignment,
        item=item,
        reason=reason_text,
        source="config",
        meta=meta,
        deny_others=False,
    )


async def void_maintenance_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    reason: str | None,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """兼容旧的作废入口：实际走撤销，档案状态保留为 void、记录不删除。
    """
    item = await _assignment_item(session, assignment_id)
    result = await cancel_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        meta=meta,
        reason=reason,
    )
    return {
        **result,
        "assignment_id": assignment_id,
        "archive_status": str(result.get("status") or "deleted"),
        "cancelled_materials": int(result.get("materials") or 0),
        "idempotent": bool(result.get("already_revoked")),
        "item_id": int(item.id) if item is not None else None,
    }


async def void_self_maintenance_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    reason: str | None,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """兼容旧入口：本人撤销维护档案，保留只读 void 与全部审计记录。"""
    item = await _assignment_item(session, assignment_id)
    result = await cancel_self_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        meta=meta,
        reason=reason,
    )
    return {
        **result,
        "assignment_id": assignment_id,
        "archive_status": str(result.get("status") or "deleted"),
        "cancelled_materials": int(result.get("materials") or 0),
        "idempotent": bool(result.get("already_revoked")),
        "item_id": int(item.id) if item is not None else None,
    }


async def delete_assignment_record(
    session: AsyncSession, *, principal: Principal, assignment_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """内部兼容：解除维护配置关联；普通业务入口已下线。"""
    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        raise not_found("维护配置不存在")
    item = await _assignment_item(session, assignment_id)
    _assert_in_scope(
        _config_scope(principal),
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )
    user_id = int(assignment.user_id)
    item_id = int(item.id) if item is not None else None
    archive_id = int(item.archive_id) if item is not None and item.archive_id else None
    item_kept = bool(item is not None and archive_id)
    _emit_task_center(session, item, action="deleted")
    if item is not None:
        if item_kept:
            item.assignment_id = None
        else:
            await session.delete(item)
    await session.delete(assignment)
    await session.flush()
    await _config_audit(
        session,
        principal,
        OperationType.DELETE,
        assignment_id=assignment_id,
        action="delete_record",
        detail={
            "user_id": user_id,
            "item_id": item_id,
            "archive_id": archive_id,
            "item_kept": item_kept,
            "unlinked": item_kept,
        },
        meta=meta,
    )
    return {
        "assignment_id": assignment_id,
        "deleted": True,
        "archive_kept": archive_id,
    }


async def remind_assignment(
    session: AsyncSession, *, principal: Principal, assignment_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """催办：通知未完成的维护教师；`dedup_key` 带**当天日期** → 同一天重复催办自动去重。"""
    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        raise not_found("维护配置不存在")
    item = await _assignment_item(session, assignment_id)
    _assert_in_scope(
        _config_scope(principal),
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )
    if item is None:
        raise bad_request("该配置没有对应维护项，无法催办", ErrorCode.INVALID_PARAMETER)
    if item.status in ("archived", "completed", "cancelled"):
        raise bad_request("该维护档案已完成或已撤销，无需催办", ErrorCode.INVALID_PARAMETER)

    today = await _business_today(session)
    sent = await _notify_users(
        session,
        _maintenance_notice_rows(
            user_ids=[int(item.user_id)],
            notice_type=NotificationType.MANUAL_REMIND,
            title="维护档案催办提醒",
            message=(
                f"你有一条维护档案尚未完成"
                f"{'（截止 ' + assignment.deadline.isoformat() + '）' if assignment.deadline else ''}，请尽快处理。"
            ),
            ref_id=int(item.id),
            dedup_key=f"assign:{assignment_id}:remind:{today.isoformat()}",
        ),
    )
    await _config_audit(
        session,
        principal,
        OperationType.UPDATE,
        assignment_id=assignment_id,
        action="remind",
        detail={"user_id": int(item.user_id), "item_status": item.status, "notified": sent},
        meta=meta,
    )
    return {
        "assignment_id": int(assignment.id),
        "notified": sent,
        # sent == 0 多为当天已催办过（dedup 命中），前端据此提示
        "deduplicated": sent == 0,
    }


async def reassign_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """改派（**两种模式显式区分**，方案 §六）：

    - `reset` 重新指派：原配置/维护项 `cancelled`（进度不带走），给新教师新建 `pending` 维护项；
    - `keep_progress` 保留改派：配置与维护项直接**换人**，原教师的进度与内容原样保留。

    两种模式都：写审计（detail 带 mode / from_user / to_user / reason）+ 通知新旧教师；
    新教师必须在当前管理员的组织范围内（后端校验，不靠前端）。
    """
    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        raise not_found("维护配置不存在")
    item = await _assignment_item(session, assignment_id)
    scope = _config_scope(principal)
    _assert_in_scope(
        scope,
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )
    if assignment.status in _ASSIGN_TERMINAL_STATUSES:
        raise bad_request("该配置已结束，不能改派", ErrorCode.INVALID_PARAMETER)

    new_user = await session.get(SysUser, int(payload.user_id))
    if new_user is None or new_user.deleted_at is not None:
        raise not_found("新维护教师不存在")
    if int(payload.user_id) == int(assignment.user_id):
        raise bad_request("新维护教师与当前教师相同", ErrorCode.INVALID_PARAMETER)
    # 新教师必须在同一组织范围（学院→本院 / 教研室→本室）
    if scope[0] == "department":
        if int(new_user.department_id or 0) != int(scope[1] or 0):
            raise forbidden("只能改派给本教研室教师", ErrorCode.DATA_SCOPE_DENIED)
    elif scope[0] == "college":
        if int(new_user.college_id or 0) != int(scope[1] or 0):
            raise forbidden("只能改派给本院教师", ErrorCode.DATA_SCOPE_DENIED)

    from_user = int(assignment.user_id)
    mode = str(payload.mode)
    if mode == "reset":
        # 重新指派：原配置/维护项 cancelled（记录保留），给新教师新建 pending 维护项
        assignment.status = "cancelled"
        if item is not None:
            item.status = "cancelled"
        new_assignment = await repo.assignment_create(
            session,
            department_task_id=assignment.department_task_id,
            user_id=int(payload.user_id),
            form_id=assignment.form_id,
            form_version_id=assignment.form_version_id,
            entry_id=assignment.entry_id,
            year=assignment.year,
            term=assignment.term,
            copies=assignment.copies,
            required=assignment.required,
            deadline=assignment.deadline,
            effective_from=assignment.effective_from,
            effective_to=assignment.effective_to,
            status="active",
            created_by=principal.user_id,
            remark=assignment.remark,
        )
        await session.flush()
        # Phase 54（同 create_project 的 IntegrityError 修复）：改派给没有教研室的人时
        # 不能再写 0 —— 没学院 → 明确 400；没教研室 → 归到学院节点本身。
        if item is not None:
            college_id = int(item.college_id)
            department_id = int(item.department_id)
        else:
            college_id = int(new_user.college_id) if new_user and new_user.college_id else 0
            if not college_id:
                raise bad_request(
                    f"新负责人「{getattr(new_user, 'real_name', None) or payload.user_id}」"
                    "未归属任何学院，无法改派",
                    ErrorCode.INVALID_PARAMETER,
                )
            department_id = (
                int(new_user.department_id) if new_user and new_user.department_id else college_id
            )
        new_item = await repo.item_create(
            session,
            assignment_id=new_assignment.id,
            form_id=assignment.form_id,
            form_version_id=assignment.form_version_id,
            entry_id=assignment.entry_id,
            user_id=int(payload.user_id),
            college_id=college_id,
            department_id=department_id,
            year=assignment.year,
            term=assignment.term,
            status="pending",
            deadline=assignment.deadline,
        )
        await session.flush()
        target_assignment_id = int(new_assignment.id)
        notify_item_id: int | None = int(new_item.id)
    else:
        # 保留改派：配置与维护项直接换人，进度/内容原样保留
        # Phase 98 §2.4：先校验并补建 item，再改配置的 user_id —— 校验失败直接 400，**不落半截状态**。
        if item is not None:
            item.user_id = int(payload.user_id)
        else:
            # Phase 98 §2.4：`keep_progress` 且维护项缺失 → **先补建 item**；
            # 禁止只改 `assignment.user_id`（否则配置与材料永久断链）。
            _college_id = int(new_user.college_id) if new_user.college_id else 0
            if not _college_id:
                raise bad_request(
                    f"新维护教师「{getattr(new_user, 'real_name', None) or payload.user_id}」"
                    "未归属任何学院，无法改派",
                    ErrorCode.INVALID_PARAMETER,
                )
            _department_id = (
                int(new_user.department_id) if new_user.department_id else _college_id
            )
            item = await repo.item_create(
                session,
                assignment_id=assignment.id,
                form_id=assignment.form_id,
                form_version_id=assignment.form_version_id,
                entry_id=assignment.entry_id,
                user_id=int(payload.user_id),
                college_id=_college_id,
                department_id=_department_id,
                year=assignment.year,
                term=assignment.term,
                status="pending",
                deadline=assignment.deadline,
            )
            await session.flush()
        assignment.user_id = int(payload.user_id)
        await session.flush()
        target_assignment_id = int(assignment.id)
        notify_item_id = int(item.id) if item is not None else None

    await _config_audit(
        session,
        principal,
        OperationType.UPDATE,
        assignment_id=assignment_id,
        action="reassign",
        detail={
            "mode": mode,
            "from_user": from_user,
            "to_user": int(payload.user_id),
            "reason": getattr(payload, "reason", None),
            "new_assignment_id": target_assignment_id,
        },
        meta=meta,
    )
    await _notify_users(
        session,
        _maintenance_notice_rows(
            user_ids=[from_user, int(payload.user_id)],
            notice_type=NotificationType.MAINTENANCE_ASSIGNED,
            title="维护档案改派" if mode == "reset" else "维护档案交接",
            message=(
                f"维护档案已{'重新指派（原进度不保留）' if mode == 'reset' else '改派给你（保留原进度）'}，"
                f"原因：{getattr(payload, 'reason', None) or '未填写'}。"
            ),
            ref_id=notify_item_id,
            dedup_key=f"assign:{assignment_id}:reassign:{int(dt.datetime.now(tz=dt.UTC).timestamp())}",
        ),
    )
    _emit_task_center(session, item, action="reassigned")
    return {
        "assignment_id": assignment_id,
        "new_assignment_id": target_assignment_id,
        "mode": mode,
        "from_user": from_user,
        "to_user": int(payload.user_id),
    }


async def _assignment_history(
    session: AsyncSession, assignment_id: int, limit: int = 50
) -> list[dict[str, Any]]:
    """维护配置的**历史记录**（撤销/改派/催办/修改配置的审计流水）。"""
    from app.schemas.maintenance import AssignmentHistoryRow

    logs = (
        await session.scalars(
            select(OperationLog)
            .where(
                OperationLog.module == _MAINTENANCE_MODULE,
                OperationLog.target_type == _MAINTENANCE_TARGET,
                OperationLog.target_id == int(assignment_id),
            )
            .order_by(OperationLog.id.desc())
            .limit(limit)
        )
    ).all()
    operator_ids = {int(log.user_id) for log in logs if log.user_id}
    names = {
        int(u.id): u.real_name
        for u in (await session.scalars(select(SysUser).where(SysUser.id.in_(operator_ids)))).all()
    } if operator_ids else {}
    return [
        AssignmentHistoryRow(
            log_id=int(log.id),
            action=str((log.detail or {}).get("action") or log.operation_type),
            operator_name=names.get(int(log.user_id)) if log.user_id else log.username,
            detail=log.detail,
            created_at=log.created_at,
        ).model_dump()
        for log in logs
    ]


async def get_assignment_detail(
    session: AsyncSession, *, principal: Principal, assignment_id: int
) -> dict[str, Any]:
    """查看维护档案配置详情（教师 / 主题 / 表格 / 学年学期 / 截止 / 状态 / 历史）。"""
    from app.schemas.maintenance import MaintenanceAssignmentRow

    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        raise not_found("维护配置不存在")
    item = await _assignment_item(session, assignment_id)
    _assert_in_scope(
        _config_scope(principal),
        college_id=getattr(item, "college_id", None) if item else None,
        department_id=getattr(item, "department_id", None) if item else None,
    )
    user = await session.get(SysUser, assignment.user_id)
    form = await session.get(ArchiveForm, assignment.form_id) if assignment.form_id else None
    theme_code = form.theme_code if form is not None else None
    theme_name = None
    if form is not None:
        trow = (
            await session.execute(
                select(ArchiveCategory.name)
                .join(FormCatalogTopic, FormCatalogTopic.topic_id == ArchiveCategory.id)
                .where(FormCatalogTopic.form_id == form.id)
                .order_by(FormCatalogTopic.id)
                .limit(1)
            )
        ).first()
        theme_name = trow[0] if trow else None

    row = MaintenanceAssignmentRow(
        assignment_id=int(assignment.id),
        item_id=int(item.id) if item is not None else None,
        item_status=item.status if item is not None else None,
        user_id=int(assignment.user_id),
        user_name=user.real_name if user is not None else None,
        theme_code=theme_code,
        theme_name=theme_name,
        form_id=int(assignment.form_id) if assignment.form_id else None,
        display_no=form.display_no if form is not None else None,
        form_name=form.name if form is not None else None,
        year=int(assignment.year),
        term=int(assignment.term),
        deadline=assignment.deadline,
        copies=int(assignment.copies),
        required=bool(assignment.required),
        remark=getattr(assignment, "remark", None),
        status=assignment.status,
        archive_id=int(item.archive_id) if item is not None and item.archive_id else None,
    )
    return {
        **row.model_dump(),
        "submitted_at": item.submitted_at if item is not None else None,
        "reject_reason": item.reject_reason if item is not None else None,
        "history": await _assignment_history(session, assignment_id),
    }


async def _form_labels(session: AsyncSession, form_ids: set[int]) -> dict[int, dict[str, Any]]:
    if not form_ids:
        return {}
    forms = (
        await session.execute(
            select(ArchiveForm).where(ArchiveForm.id.in_(form_ids))
        )
    ).scalars().all()
    entries = (
        await session.execute(
            select(FormEntry).where(FormEntry.form_id.in_(form_ids))
        )
    ).scalars().all()
    entry_map: dict[int, FormEntry] = {}
    for e in entries:
        entry_map[int(e.form_id or 0)] = e
    return {
        int(f.id): {
            "form_no": f.form_no,
            "form_name": f.name,
            "entry_code": entry_map[int(f.id)].entry_code
            if int(f.id) in entry_map
            else None,
        }
        for f in forms
    }


def build_initiator_sources(
    rows: list[tuple[int, int | None, int | None]],
    assignment_creators: dict[int, int],
    batch_creators: dict[int, int],
) -> dict[int, int]:
    """Phase 87 §2.1（**纯函数**）：`[(key, archive_id, assignment_id)]` → `{key: 立项人 user_id}`。

    优先级（「立项人」= 发起人，与「负责人」不同）：

    ```text
    项目档案（archive.project_id 指向批次的档案）→ task_batch.created_by     学院 / 教研室立项人
    其余维护档案                                → maintenance_assignment.created_by
                                                  （学院直发 / 教研室配置 / 本人新建都记在这列）
    ```

    两处都取不到（历史数据缺创建者）→ 该 key **不出现**，前端显示「—」，**不做历史回填**。
    """
    out: dict[int, int] = {}
    for key, archive_id, assignment_id in rows:
        if archive_id and int(archive_id) in batch_creators:
            out[int(key)] = int(batch_creators[int(archive_id)])
            continue
        uid = assignment_creators.get(int(assignment_id or 0))
        if uid:
            out[int(key)] = int(uid)
    return out


async def _assignment_creators(
    session: AsyncSession, assignment_ids: set[int]
) -> dict[int, int]:
    """批量取维护配置的创建人（`{assignment_id: created_by}`）。"""
    if not assignment_ids:
        return {}
    rows = (
        await session.execute(
            select(MaintenanceAssignment.id, MaintenanceAssignment.created_by).where(
                MaintenanceAssignment.id.in_(assignment_ids)
            )
        )
    ).all()
    return {int(aid): int(cb) for aid, cb in rows if cb}


async def _project_batch_creators(
    session: AsyncSession, archive_ids: set[int]
) -> dict[int, int]:
    """项目档案 → 立项批次创建人（`archive.project_id` → `task_batch.created_by`）。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, TaskBatch.created_by)
            .join(TaskBatch, TaskBatch.id == Archive.project_id)
            .where(Archive.id.in_(archive_ids), TaskBatch.created_by.is_not(None))
        )
    ).all()
    return {int(aid): int(cb) for aid, cb in rows}


async def _initiator_profiles(
    session: AsyncSession, uids_by_key: dict[int, int]
) -> dict[int, dict[str, Any]]:
    """把 `{key: user_id}` 批量解析成 `{key: {initiator_id, initiator_name, initiator_role}}`。

    姓名走 `SysUser.real_name`、角色走 `user_repository.primary_role_code`（全站统一口径），
    两次批量查询，**无 N+1**。
    """
    from app.repositories import user_repository

    user_ids = {int(uid) for uid in uids_by_key.values() if uid}
    if not user_ids:
        return {}
    names = {
        int(u.id): u.real_name
        for u in (await session.scalars(select(SysUser).where(SysUser.id.in_(user_ids)))).all()
    }
    roles = await user_repository.roles_for_users(session, list(user_ids))
    return {
        int(key): {
            "initiator_id": int(uid),
            "initiator_name": names.get(int(uid)),
            "initiator_role": user_repository.primary_role_code(roles.get(int(uid), [])),
        }
        for key, uid in uids_by_key.items()
        if uid
    }


async def _initiators_for_items(
    session: AsyncSession, items: list[MaintenanceItem]
) -> dict[int, dict[str, Any]]:
    """Phase 87 §2.1：维护项列表 → 立项人（键 = `item.id`）。"""
    if not items:
        return {}
    sources = build_initiator_sources(
        [
            (
                int(i.id),
                int(i.archive_id) if i.archive_id else None,
                int(i.assignment_id) if i.assignment_id else None,
            )
            for i in items
        ],
        await _assignment_creators(
            session, {int(i.assignment_id) for i in items if i.assignment_id}
        ),
        await _project_batch_creators(
            session, {int(i.archive_id) for i in items if i.archive_id}
        ),
    )
    return await _initiator_profiles(session, sources)


async def _initiators_for_assignments(
    session: AsyncSession,
    assignments: list[MaintenanceAssignment],
    items: dict[int, MaintenanceItem | None],
) -> dict[int, dict[str, Any]]:
    """Phase 87 §2.1：「我维护的档案」行 → 立项人（键 = `assignment.id`）。"""
    if not assignments:
        return {}
    rows: list[tuple[int, int | None, int | None]] = []
    for assignment in assignments:
        key = int(assignment.id)
        item = items.get(key)
        archive_id = int(item.archive_id) if item is not None and item.archive_id else None
        rows.append((key, archive_id, key))
    sources = build_initiator_sources(
        rows,
        await _assignment_creators(session, {int(a.id) for a in assignments}),
        await _project_batch_creators(
            session, {r[1] for r in rows if r[1] is not None}
        ),
    )
    return await _initiator_profiles(session, sources)


def _item_read(
    item: MaintenanceItem,
    labels: dict[int, dict[str, Any]],
    archive_types: dict[int, str] | None = None,
    member_ids: dict[int, int] | None = None,
    archive_names: dict[int, str] | None = None,
    member_meta: dict[int, dict[str, Any]] | None = None,
    remarks: dict[int, str | None] | None = None,
    # 关联档案编号：放在最后追加，保持既有位置参数顺序不变
    archive_nos: dict[int, str] | None = None,
    # Phase 64：同一逻辑档案下的年度记录（前端「一行 = 一个档案」聚合展示）
    entries_map: dict[int, list[Any]] | None = None,
    # Phase 78 §2.1：关联档案状态（`draft` / `archived` …）—— 教师端按它把维护档案
    # 分流到「我维护中 / 已归档」（提交归档后只出现在「已归档」一处）
    archive_statuses: dict[int, str] | None = None,
    archived_at_map: dict[int, dt.datetime | None] | None = None,
    # Phase 87 §2.1：立项人 `{item_id: {...}}`（批量解析，避免 N+1）
    initiators: dict[int, dict[str, Any]] | None = None,
    # Phase 168：档案级能力位 `{archive_id: {can_download, delete_mode, ...}}`
    # （由 `list_my_items` 批量装配；单条读取场景不传 → 全 False / None）
    capabilities: dict[int, dict[str, Any]] | None = None,
) -> MaintenanceItemRead:
    label = labels.get(int(item.form_id), {}) if item.form_id else {}
    # Phase 47：项目档案在教师端要能显示「项目名称 / 负责人 / 我在项目里的角色」
    meta = (member_meta or {}).get(int(item.archive_id or 0), {})
    entries = (entries_map or {}).get(int(item.archive_id or 0), []) if item.archive_id else []
    # Phase 87 §2.1：立项人（取不到 → 三个字段全 None，前端显示「—」）
    initiator = (initiators or {}).get(int(item.id), {})
    # Phase 168：档案级能力位（下载 / 删除）—— 无档案或未装配时保持默认（不下发按钮）
    cap = (capabilities or {}).get(int(item.archive_id or 0), {})
    return MaintenanceItemRead(
        id=item.id,
        assignment_id=item.assignment_id,
        form_id=item.form_id,
        form_version_id=item.form_version_id,
        entry_id=item.entry_id,
        user_id=item.user_id,
        year=item.year,
        term=item.term,
        status=item.status,
        deadline=item.deadline,
        submitted_at=item.submitted_at,
        reviewed_at=item.reviewed_at,
        reject_reason=item.reject_reason,
        archive_id=item.archive_id,
        archive_no=(archive_nos or {}).get(int(item.archive_id or 0)),
        archive_type=(archive_types or {}).get(int(item.archive_id or 0)),
        # Phase 78 §2.1：档案状态（维护档案归档后前端据此从「我维护中」移到「已归档」）
        archive_status=(archive_statuses or {}).get(int(item.archive_id or 0)),
        archived_at=(archived_at_map or {}).get(int(item.archive_id or 0)),
        member_id=(member_ids or {}).get(int(item.archive_id or 0) or -1) or None,
        form_instance_id=item.form_instance_id,
        due_soon=is_due_soon(item),
        overdue=is_overdue(item),
        form_no=label.get("form_no"),
        form_name=label.get("form_name"),
        entry_code=label.get("entry_code"),
        # Phase 47：项目档案补充展示字段（维护档案为 None，前端按类型决定是否显示）
        project_name=(archive_names or {}).get(int(item.archive_id or 0)),
        # 2026-12-23：材料标题（如「佐证材料」）—— 前端「我的档案」据此识别佐证行
        title=getattr(item, "title", None),
        member_role=meta.get("member_role"),
        owner_name=meta.get("owner_name"),
        initiator_id=initiator.get("initiator_id"),
        initiator_name=initiator.get("initiator_name"),
        initiator_role=initiator.get("initiator_role"),
        remark=(remarks or {}).get(int(item.assignment_id or 0))
        or getattr(item, "remark", None),
        entries=entries,
        current_entry_id=int(item.id),
        # Phase 168：档案级能力位（后端批量装配；前端只读，不拼角色）
        can_download=bool(cap.get("can_download", False)),
        download_blocked_reason=cap.get("download_blocked_reason"),
        can_delete=False,
        delete_mode="deny",
        delete_blocked_reason="档案只能撤销，不能直接删除",
        can_revoke_archive=bool(cap.get("can_revoke_archive", False)),
        revoke_blocked_reason=cap.get("revoke_blocked_reason"),
    )


async def list_my_items(
    session: AsyncSession,
    *,
    principal: Principal,
    status: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """教师「我的档案维护」：服务端强制 `user_id = 本人`，不返回任何他人维护项。"""
    offset, limit = _paginate(page, page_size)
    rows, total = await repo.item_page(
        session, user_id=principal.user_id, status=status, offset=offset, limit=limit
    )
    labels = await _form_labels(session, {int(r.form_id) for r in rows if r.form_id})
    archive_ids = {int(r.archive_id) for r in rows if r.archive_id}
    archive_types = await _archive_types(session, archive_ids)
    # 维护档案没有 archive_member，member_id 只对项目档案有意义（教师端按它「标记完成」）
    member_ids = await _member_ids(session, archive_ids, principal.user_id)
    # Phase 78 §2.1：档案状态（一次批量查询，无 N+1）—— 前端「我维护中 / 已归档」分流依据
    archive_statuses = await _archive_statuses(session, archive_ids)
    archive_times = await _archive_archived_at_map(session, archive_ids)
    # Phase 47：项目档案补充「项目名称 / 负责人 / 我的角色」，供教师端列表直接展示
    archive_names = await _archive_names(session, archive_ids)
    archive_nos = await _archive_nos(session, archive_ids)
    member_meta = await _project_member_meta(session, archive_ids, principal.user_id)
    remarks = await _assignment_remarks(
        session, {int(r.assignment_id) for r in rows if r.assignment_id}
    )
    # Phase 64：同一逻辑档案的年度记录（前端「一行 = 一个档案 + 年度切换」）
    entries_map = await _maintenance_entry_map(session, archive_ids)
    # Phase 87 §2.1：立项人（一次批量解析，无 N+1）
    initiators = await _initiators_for_items(session, list(rows))
    # Phase 168：**档案级能力位**（下载 / 删除）—— 按当前页 `archive_id` 集合
    # **一次批量**算完（`batch_archive_capabilities` 内部：上下文一次、审核人按
    # 「提交人 + 学院 + 教研室」缓存），不给每条材料单独查一次档案。
    capabilities = await _archive_capabilities_map(session, principal, archive_ids)
    items: list[MaintenanceItemRead] = [
        _item_read(
            r, labels, archive_types, member_ids, archive_names, member_meta, remarks,
            archive_nos=archive_nos,
            entries_map=entries_map,
            archive_statuses=archive_statuses,
            archived_at_map=archive_times,
            initiators=initiators,
            capabilities=capabilities,
        )
        for r in rows
    ]
    return {"items": items, "total": total}


async def _assignment_remarks(
    session: AsyncSession, assignment_ids: set[int]
) -> dict[int, str | None]:
    """批量取维护配置的说明（教师端列表展示）。"""
    if not assignment_ids:
        return {}
    rows = (
        await session.execute(
            select(MaintenanceAssignment.id, MaintenanceAssignment.remark).where(
                MaintenanceAssignment.id.in_(assignment_ids)
            )
        )
    ).all()
    return {int(aid): (str(remark) if remark else None) for aid, remark in rows}


async def _maintenance_entry_map(
    session: AsyncSession, archive_ids: set[int]
) -> dict[int, list[MaintenanceEntryBrief]]:
    """Phase 64：按**逻辑档案**聚合年度记录，供前端「一行 = 一个维护档案」展示。

    只聚合 `archive_type=MAINTENANCE` 的档案（项目档案不走年度记录模型）。
    """
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(MaintenanceItem.id, MaintenanceItem.archive_id, MaintenanceItem.year,
                   MaintenanceItem.term, MaintenanceItem.status)
            .join(Archive, Archive.id == MaintenanceItem.archive_id)
            .where(
                MaintenanceItem.archive_id.in_(archive_ids),
                Archive.archive_type == str(ArchiveType.MAINTENANCE),
            )
            .order_by(
                MaintenanceItem.year.asc(),
                MaintenanceItem.term.asc(),
                MaintenanceItem.id.asc(),
            )
        )
    ).all()
    if not rows:
        return {}
    item_ids = [int(r[0]) for r in rows]
    stats = {
        int(mid): (int(cnt or 0), int(mx) if mx is not None else None)
        for mid, cnt, mx in (
            await session.execute(
                select(
                    ArchiveRevision.maintenance_item_id,
                    func.count(ArchiveRevision.id),
                    func.max(ArchiveRevision.revision_no),
                )
                .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
                .group_by(ArchiveRevision.maintenance_item_id)
            )
        ).all()
    }
    from app.services import archive_entry_service

    result: dict[int, list[MaintenanceEntryBrief]] = {}
    for item_id, archive_id, year, term, status in rows:
        count, latest = stats.get(int(item_id), (0, None))
        result.setdefault(int(archive_id), []).append(
            MaintenanceEntryBrief(
                entry_id=int(item_id),
                year=int(year),
                term=int(term),
                status=archive_entry_service.normalize_status(status),
                revision_count=count,
                current_revision_no=latest,
            )
        )
    return result


async def _member_ids(
    session: AsyncSession, archive_ids: set[int], user_id: int
) -> dict[int, int]:
    """批量取「本人」在项目档案里的成员主键：archive_id → archive_member.id。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(ArchiveMember.id, ArchiveMember.archive_id).where(
                ArchiveMember.archive_id.in_(archive_ids),
                ArchiveMember.user_id == int(user_id),
            )
        )
    ).all()
    return {int(archive_id): int(member_id) for member_id, archive_id in rows}


async def _archive_types(session: AsyncSession, archive_ids: set[int]) -> dict[int, str]:
    """批量取档案类型：教师端据此区分「维护档案提交归档」与「项目档案标记完成」。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, Archive.archive_type).where(Archive.id.in_(archive_ids))
        )
    ).all()
    return {int(aid): str(atype) for aid, atype in rows}


async def _archive_statuses(session: AsyncSession, archive_ids: set[int]) -> dict[int, str]:
    """Phase 78 §2.1：批量取档案**状态**（`draft` / `submitted` / `archived` / `void`）。

    教师端「我维护中的档案 / 已归档」用它对维护档案分流 —— 材料提交归档后
    （`archive.status=archived`）只出现在「已归档」一处，不再卡在「我维护中」。
    """
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, Archive.status).where(Archive.id.in_(archive_ids))
        )
    ).all()
    return {int(aid): str(status) for aid, status in rows}


async def _archive_capabilities_map(
    session: AsyncSession, principal: Principal, archive_ids: set[int]
) -> dict[int, dict[str, Any]]:
    """Phase 168：教师端列表的**档案级能力位**（整档下载 / 删除模式），按当前页批量装配。

    一条查询取档案（`archive_repository.by_ids`，默认含已删除 —— 已删档案要给出
    「不可下载 / 不可删除」而不是让这行凭空消失），再交给
    `archive_service.batch_archive_capabilities()`：上下文一次装配、审核人按
    `(提交人, 学院, 教研室)` 缓存。**逐条材料查档案是本函数要避免的 N+1。**

    档案不存在（脏 `archive_id`）→ 该 key 缺失，`_item_read` 保持默认值（不下发按钮）。
    """
    if not archive_ids:
        return {}
    from app.repositories import archive_repository
    from app.services import archive_service

    archives = await archive_repository.by_ids(session, sorted(archive_ids))
    if not archives:
        return {}
    return await archive_service.batch_archive_capabilities(
        session, principal=principal, archives=archives
    )


async def _archive_archived_at_map(
    session: AsyncSession, archive_ids: set[int]
) -> dict[int, dt.datetime | None]:
    """批量读取档案实际归档时间，供教师档案列表展示。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, Archive.archived_at).where(Archive.id.in_(archive_ids))
        )
    ).all()
    return {int(aid): archived_at for aid, archived_at in rows}


async def _archive_names(session: AsyncSession, archive_ids: set[int]) -> dict[int, str]:
    """批量取档案名称（项目档案在教师端列表要显示「项目名称」而非只是表名）。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, Archive.name).where(Archive.id.in_(archive_ids))
        )
    ).all()
    return {int(aid): str(name) for aid, name in rows}


async def _archive_nos(session: AsyncSession, archive_ids: set[int]) -> dict[int, str]:
    """批量取档案编号（教师端「维护项详情 → 关联档案」显示编号而非数据库 id）。"""
    if not archive_ids:
        return {}
    rows = (
        await session.execute(
            select(Archive.id, Archive.archive_no).where(Archive.id.in_(archive_ids))
        )
    ).all()
    return {int(aid): str(no) for aid, no in rows if no}


async def _project_member_meta(
    session: AsyncSession, archive_ids: set[int], user_id: int
) -> dict[int, dict[str, Any]]:
    """批量取「我在项目里的角色 + 负责人姓名」：archive_id → {member_role, owner_name}。

    维护档案没有 `archive_member`，故只对项目档案有值；未加入的项目不出现在结果里。
    """
    if not archive_ids:
        return {}
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id.in_(archive_ids))
        )
    ).all()
    if not members:
        return {}
    owner_user_ids = {int(m.user_id) for m in members if m.role == "OWNER"}
    owner_names: dict[int, str | None] = {}
    if owner_user_ids:
        owner_names = {
            int(u.id): u.real_name
            for u in (
                await session.scalars(select(SysUser).where(SysUser.id.in_(owner_user_ids)))
            ).all()
        }
    owner_by_archive = {
        int(m.archive_id): int(m.user_id) for m in members if m.role == "OWNER"
    }
    meta: dict[int, dict[str, Any]] = {}
    for member in members:
        if int(member.user_id) != int(user_id):
            continue
        archive_id = int(member.archive_id)
        meta[archive_id] = {
            "member_role": member.role,
            "owner_name": owner_names.get(owner_by_archive.get(archive_id, 0)),
        }
    return meta


async def my_summary(session: AsyncSession, *, principal: Principal) -> MaintenanceSummary:
    rows, _ = await repo.item_page(
        session, user_id=principal.user_id, offset=0, limit=MAX_PAGE_SIZE
    )
    # 2026-10-31 修复：工作台「已提交 / 已归档」按**档案状态**判定。
    # 维护链路提交后 `item.status` 恒为 `finalized`（Phase 72），归档只改 `archive.status`；
    # 原 from_items 只看 item.status 的旧桶（submitted/…/archived）与真实状态脱节，
    # 导致两张指标卡永远是 0。现口径与教师端三页签一致：
    #   待维护 = 未提交（pending/draft/rejected）
    #   已提交 = finalized 且档案未归档
    #   已归档 = 档案已归档
    archive_ids = {int(r.archive_id) for r in rows if getattr(r, "archive_id", None)}
    archive_statuses = await _archive_statuses(session, archive_ids)
    summary = MaintenanceSummary()
    for item in rows:
        summary.total += 1
        raw = str(getattr(item, "status", "pending"))
        if raw == "cancelled":
            continue
        archive_id = getattr(item, "archive_id", None)
        archive_status = archive_statuses.get(int(archive_id)) if archive_id else None
        if raw == "archived" or archive_status == "archived":
            summary.archived += 1
        elif raw == "reviewing":
            summary.reviewing += 1
        elif raw == "rejected":
            summary.rejected += 1
        elif raw == "completed":
            summary.completed += 1
        elif raw in ("submitted", "finalized", "ready"):
            summary.submitted += 1
        else:  # pending / draft 等编辑中
            summary.pending += 1
        if is_due_soon(item):
            summary.due_soon += 1
        if is_overdue(item):
            summary.overdue += 1
    return summary


async def get_item(
    session: AsyncSession, *, principal: Principal, item_id: int
) -> MaintenanceItemRead:
    item = await _load_item_for_read(session, principal=principal, item_id=item_id)
    labels = await _form_labels(session, {int(item.form_id)} if item.form_id else set())
    archive_nos = await _archive_nos(
        session, {int(item.archive_id)} if item.archive_id else set()
    )
    initiators = await _initiators_for_items(session, [item])
    return _item_read(item, labels, archive_nos=archive_nos, initiators=initiators)


async def _load_item_for_read(
    session: AsyncSession, *, principal: Principal, item_id: int
) -> MaintenanceItem:
    item = await repo.item_get(session, item_id)
    if item is None:
        raise not_found("维护项不存在")
    if principal.is_super:
        return item
    if item.user_id == principal.user_id:
        return item
    if principal.department_id and principal.department_id == item.department_id:
        return item
    raise forbidden("无权查看该维护项", ErrorCode.DATA_SCOPE_DENIED)


async def _load_mine(
    session: AsyncSession, *, principal: Principal, item_id: int
) -> MaintenanceItem:
    """教师端取维护项：只能操作**分配给本人**的项。"""
    item = await _load_item_for_read(session, principal=principal, item_id=item_id)
    if item.user_id != principal.user_id:
        raise forbidden("只能提交分配给本人的维护项", ErrorCode.DATA_SCOPE_DENIED)
    return item


async def start_fill_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item_id: int,
    meta: dict[str, Any],
    form_id: int | None = None,
) -> dict[str, Any]:
    """维护项「填报」：按需建档（草稿）+ 当前用户自己的在线表格实例。

    Phase 87 §2.5：建档 + 开实例已抽到 `_ensure_item_archive_and_instance`（共享单源）。
    """
    item = await _load_mine(session, principal=principal, item_id=item_id)
    # Phase 64：维护档案年度记录用 draft/finalized/cancelled；
    # 旧值（submitted/reviewing/completed/archived）与项目协作人状态一并视为不可填报。
    # Phase 68：`finalized` **允许继续填报**（确认只是状态标记，随时可继续编辑）。
    if str(item.status) in (
        "submitted",
        "reviewing",
        "completed",
        "archived",
        "cancelled",
    ):
        raise bad_request(
            f"当前状态（{item.status}）不可填报", ErrorCode.INVALID_PARAMETER
        )

    target_form_id = int(form_id or item.form_id or 0) or None
    if target_form_id is None:
        return {"archive_id": item.archive_id, "form_instance_id": None, "created": False}

    form = await session.get(ArchiveForm, int(target_form_id))
    if form is None:
        raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
    # Phase 87 §2.5：建档 + 开实例抽成**共享单源** ——「列表孤儿补建」
    # （`ensure_archive_for_item`）走同一个函数，防两条路径各写一份而漂移。
    return await _ensure_item_archive_and_instance(
        session, principal=principal, item=item, form=form, meta=meta
    )


async def _ensure_item_archive_and_instance(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    form: ArchiveForm,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """给维护项补齐 `archive_id` + `form_instance_id`（幂等）—— 建档/开实例的**唯一真源**。

    - 建档走 `_create_archive_for_item` → `archive_entry_service.get_or_create_archive_series`，
      幂等靠 **`series_key`**（college/department/owner/category/form/year）去重
      —— 连调两次只会命中同一条 archive（phase72 老坑）；
    - 实例：先用材料自己那份（`item.form_instance_id`），没有则按「同档案 + 同表 + 本人」
      复用，再没有才新开空白实例（Phase 72：材料 = 一份独立实例）。
    """
    from app.models.form import ArchiveFormInstance

    if item.form_id is None:
        item.form_id = int(form.id)

    if item.archive_id is None:
        if form.category_id is None:
            raise bad_request(
                f"表「{form.name}」未绑定档案栏目，无法建档",
                ErrorCode.INVALID_PARAMETER,
            )
        created = await _create_archive_for_item(
            session, principal=principal, item=item, form=form, meta=meta
        )
        item.archive_id = int(created["archive_id"])
        await session.flush()

    # Phase 72：材料 = 一份独立实例 → 已有就直接用，不「取 seq 最大的复用」。
    if item.form_instance_id is not None:
        await session.flush()
        return {
            "archive_id": int(item.archive_id),
            "form_instance_id": int(item.form_instance_id),
            "created": False,
        }

    # 兜底（存量材料没有实例）：按「当前用户自己的那一份」复用，没有才新开空白实例。
    instance_id = await session.scalar(
        select(ArchiveFormInstance.id)
        .where(
            ArchiveFormInstance.archive_id == int(item.archive_id),
            ArchiveFormInstance.form_id == int(form.id),
            ArchiveFormInstance.member_user_id == int(item.user_id),
            ArchiveFormInstance.task_item_id.is_(None),
        )
        .order_by(ArchiveFormInstance.seq.desc(), ArchiveFormInstance.id.desc())
        .limit(1)
    )
    created_instance = False
    if instance_id is None:
        if form.category_id is None:
            raise bad_request(
                f"表「{form.name}」未绑定档案栏目，无法填报",
                ErrorCode.INVALID_PARAMETER,
            )
        from app.services import form_service as _form_service

        instance = await _form_service.open_manual_instance(
            session,
            archive_id=int(item.archive_id),
            form_id=int(form.id),
            year=int(item.year),
            term=int(item.term),
            college_id=item.college_id,
            department_id=item.department_id,
            created_by=int(principal.user_id),
            member_user_id=int(item.user_id),
        )
        instance_id = int(instance.id)
        created_instance = True

    if item.form_instance_id != int(instance_id):
        item.form_instance_id = int(instance_id)
    await session.flush()
    return {
        "archive_id": int(item.archive_id),
        "form_instance_id": int(instance_id),
        "created": created_instance,
    }


async def ensure_archive_for_item(
    session: AsyncSession, *, principal: Principal, item_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """Phase 87 §2.5：孤儿维护项**按需补建**档案（幂等）。

    列表点「材料/提交记录」而 `archive_id` 为空时先调它 —— 修掉「进不去 → 永远补不上」死锁。

    - 有表：补 `archive_id` + `form_instance_id`（后者不补，进去没表可填）；
    - 仅附件（`form_id is None`）：只补 `archive_id`（没有在线表格）；
    - 已建好：直接返回（幂等，不重复写库）；**不复用**列表里的能力判定，权限走 `_load_mine`
      （只允许本人的维护项）。
    """
    item = await _load_mine(session, principal=principal, item_id=item_id)
    if str(item.status) == "cancelled":
        raise bad_request("已作废的维护项不能补建档案", ErrorCode.INVALID_PARAMETER)

    if item.form_id is None:
        if item.archive_id is None:
            await _create_plain_archive_for_item(
                session, principal=principal, item=item, meta=meta
            )
            await session.flush()
        return {
            "archive_id": int(item.archive_id) if item.archive_id else None,
            "form_instance_id": item.form_instance_id,
            "created": False,
        }

    form = await session.get(ArchiveForm, int(item.form_id))
    if form is None:
        raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
    return await _ensure_item_archive_and_instance(
        session, principal=principal, item=item, form=form, meta=meta
    )


async def submit_item(
    session: AsyncSession, *, principal: Principal, item_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """提交维护档案材料（Phase 72 口径，替代原「提交即归档」）。

    维护档案**不走审核**：提交 = 落一条 `submit` 版本 + 生成归档 PDF，材料转 `finalized`。

    1. **不审核**：不解析审核人、不写 `review_kind` / `reviewed_at` / `reject_reason`；
    2. **可多次提交**（Phase 72 §4.2）：已 `finalized` 不再拦截，每次提交新增一条
       submit revision + 一份新 PDF，历史全留；
    3. `entry_no` / 材料名留空时自动生成（`{表名}-{工号}-{yyyyMMdd-HHmm}`）；
    4. 在线表格型 / 仅附件型都会确保材料挂到逻辑档案（`series_key` 复用同一个 archive）。
    """
    from app.services import archive_entry_service, system_config_service

    item = await _load_mine(session, principal=principal, item_id=item_id)
    status = archive_entry_service.entry_status(item)
    if status == "cancelled":
        raise bad_request(f"当前状态（{status}）不可确认", ErrorCode.INVALID_PARAMETER)

    if item.form_id is None:
        # Phase 54：仅附件维护项（没有在线表）**也要能确认** —— 挂到「仅附件」逻辑档案上。
        if not item.archive_id:
            created = await _create_plain_archive_for_item(
                session, principal=principal, item=item, meta=meta
            )
            item.archive_id = int(created["archive_id"])
            await session.flush()
    else:
        form = await session.get(ArchiveForm, item.form_id)
        if form is None:
            raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
        if form.category_id is None:
            raise bad_request(
                f"表「{form.name}」未绑定档案栏目，无法建档", ErrorCode.INVALID_PARAMETER
            )
        if not item.archive_id:
            created = await _create_archive_for_item(
                session, principal=principal, item=item, form=form, meta=meta
            )
            item.archive_id = int(created["archive_id"])
            await session.flush()
        if item.form_instance_id is None:
            from app.services import form_service

            instance = await form_service.open_manual_instance(
                session,
                archive_id=int(item.archive_id),
                form_id=int(form.id),
                year=int(item.year),
                term=int(item.term),
                college_id=int(item.college_id),
                department_id=int(item.department_id),
                created_by=int(principal.user_id),
                member_user_id=int(item.user_id),
            )
            item.form_instance_id = int(instance.id)
            item.form_version_id = int(instance.version_id)
            await session.flush()

    now = dt.datetime.now(tz=dt.UTC)
    archive = await session.get(Archive, int(item.archive_id))
    revision = None
    if archive is not None:
        # Phase 73 §5.1：提交**不再改档案状态**——建档即 draft（未归档），
        # 概览显示「进行中」；只有 auto_submit_due 到期才置 archived。
        # （Phase 64-72 的「status 恒为 archived」登记态口径就此废止。）
        #
        # 2026-11-19 修复：**项目档案不能在这里被改成维护档案**。
        # 项目成员的维护项挂在项目档案上（`maintenance_item.archive_id` = 项目档案），
        # 原来无条件赋值会把 `archive_type` 从 PROJECT 洗成 MAINTENANCE ——
        # 项目档案随即从「项目档案」页签消失、编号口径也变，且不可逆。
        if str(getattr(archive, "archive_type", "") or "") != str(ArchiveType.PROJECT):
            archive.archive_type = ArchiveType.MAINTENANCE
        await session.flush()
        # Phase 72：提交 = `submit` 版本 + 归档 PDF（可多次）；编号/材料名留空自动生成。
        # PDF 失败只写 note，不阻断提交。
        entry_no, final_title = await archive_entry_service.ensure_entry_submission_identity(
            session, item, at=await system_config_service.business_now(session)
        )
        item.title = final_title
        item.entry_no = entry_no
        await session.flush()
        revision = await archive_entry_service.record_entry_revision(
            session,
            principal=principal,
            item=item,
            archive=archive,
            content=None,
            change_type=archive_entry_service.CHANGE_SUBMIT,
            note="提交",
            title=final_title,
            entry_no=entry_no,
            pdf_name_hint=final_title,
            meta=meta,
        )

    item.status = "finalized"
    item.submitted_at = now
    await session.flush()

    _emit_task_center(session, item, action="submitted")
    return {
        "item_id": item.id,
        "archive_id": int(item.archive_id) if item.archive_id else None,
        "form_instance_id": item.form_instance_id,
        "status": item.status,
        "revision_no": int(revision.revision_no) if revision is not None else None,
        "entry_no": item.entry_no,
        "title": item.title,
        # Phase 73：提交不改档案状态，返回实际值（未归档=draft）
        "archive_status": str(
            getattr(archive.status, "value", archive.status)
        ) if archive is not None else None,
    }


async def _get_or_create_item_series_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    form: ArchiveForm | None,
    meta: dict[str, Any],
    category_id: int,
    name: str,
    form_version_id: int | None = None,
) -> Archive:
    """把一条材料挂到它的**逻辑档案**上（Phase 165F：三个入口共用这一份实现）。

    规则只有一条：**只复用 `draft` 档案**。

    - base 档案是 `draft` → 直接复用（同人 + 同栏目 + 同表 + 同年只有一条在办档案）；
    - 任何非 `draft`（archived / void / submitted / reviewing / rejected）→
      **不改旧档案**，另开一条**周期档案**：
      `series_key` 追 `:cycle=<item_id>`（对该 item 稳定，重复调用命中同一条）、
      `archive_no` 允许 `.I / .II`、状态由建档链路给 `draft`。

    为什么必须共用：这段逻辑原来散在 `_create_archive_for_item` /
    `_create_plain_archive_for_item` / `create_self_assignments._link_series` 三处，
    Phase 162 只补了第三处 —— 于是「下发/直配」建出来的材料仍会挂到已归档的旧档案下，
    表现为「新建成功但档案里看不到、也编辑不了」。现在三处只差传参。

    `college_id` / `department_id` / `year` 一律取 **item 自己的**值：
    配置行的组织可能被改派过，材料落哪条档案要跟着材料走。
    """
    from app.services import archive_entry_service

    # 两次调用共用同一份参数（抽成 dict，避免改一处漏一处）
    series_kwargs: dict[str, Any] = dict(
        principal=principal,
        college_id=int(item.college_id),
        department_id=int(item.department_id),
        owner_user_id=int(item.user_id),
        category_id=int(category_id),
        form_id=int(form.id) if form is not None else None,
        year=int(item.year),
        # Phase 101 §B：维护档案编号统一 `M-`，年度口径（term=0）
        term=0,
        name=name,
        meta=meta,
    )
    if form_version_id is not None:
        series_kwargs["form_version_id"] = int(form_version_id)

    try:
        archive = await archive_entry_service.get_or_create_archive_series(
            session, **series_kwargs
        )
    except BusinessError as exc:
        # 历史项目档案可能占用了同形 `M-...` 编号（archive_type=PROJECT 但旧流程
        # 写成了 M 前缀）。编号撞车不等于维护档案重复：判重已在调用方完成，
        # 此时按新周期开 `.I / .II`，不能把用户卡死在建号阶段。
        if exc.code != ErrorCode.DUPLICATE_KEY:
            raise
        logger.warning(
            "maintenance_series_number_collision",
            extra={"item_id": int(item.id), "archive_no_duplicate": True},
        )
        archive = await archive_entry_service.get_or_create_archive_series(
            session,
            **series_kwargs,
            series_suffix=f"cycle={int(item.id)}",
            allow_suffix=True,
        )
    else:
        if str(getattr(archive, "status", "")) != str(ArchiveStatus.DRAFT):
            # 旧档案已是终态 / 在审 → 不复活、不改状态、不改编号，另开一条周期档案
            archive = await archive_entry_service.get_or_create_archive_series(
                session,
                **series_kwargs,
                series_suffix=f"cycle={int(item.id)}",
                allow_suffix=True,
            )
    return archive


async def _create_plain_archive_for_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """仅附件维护项建档（Phase 54 / Phase 64 改造）：**没有在线表格**，只挂逻辑档案。

    Phase 64 起：不再「一 item 一 archive」——按 `series_key` 复用同一条逻辑档案
    （同负责人 + 同栏目 + 仅附件），只把年度记录挂上去。
    Phase 165F：周期判定统一走 `_get_or_create_item_series_archive`。
    """
    archive = await _get_or_create_item_series_archive(
        session,
        principal=principal,
        item=item,
        form=None,
        meta=meta,
        category_id=await _fallback_category(session),
        name="维护档案（仅附件）",
    )
    item.archive_id = int(archive.id)
    if str(item.status) not in ("draft", "finalized", "cancelled"):
        item.status = "draft"
    await session.flush()
    logger.info(
        "maintenance_item_plain_archive_linked",
        extra={"item_id": int(item.id), "archive_id": int(archive.id)},
    )
    return {"archive_id": int(archive.id), "form_instance_id": None}


async def _create_archive_for_item(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    form: ArchiveForm,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """在线表格维护项建档（Phase 64 改造）：按 `series_key` 复用逻辑档案。

    Phase 165F：上一轮已归档（或审核中 / 已作废）时，`_get_or_create_item_series_archive`
    会另开一条 `draft` 周期档案（`.I / .II`），旧档案一个字段都不动。
    """
    archive = await _get_or_create_item_series_archive(
        session,
        principal=principal,
        item=item,
        form=form,
        meta=meta,
        category_id=int(form.category_id or 0),
        name=form.name,
        form_version_id=item.form_version_id,
    )
    item.archive_id = int(archive.id)
    if str(item.status) not in ("draft", "finalized", "cancelled"):
        item.status = "draft"
    await session.flush()
    logger.info(
        "maintenance_item_archive_linked",
        extra={"item_id": int(item.id), "archive_id": int(archive.id)},
    )
    return {
        "archive_id": int(archive.id),
        "form_instance_id": item.form_instance_id,
    }


# --------------------------------------------------------------------------
# Phase 27：学院直发个人（方案第五章例外入口）
# --------------------------------------------------------------------------


async def _direct_notice_room(
    session: AsyncSession,
    *,
    college_id: int,
    department_id: int | None,
    user_name: str,
    form_name: str,
    deadline: dt.date | None,
    reason: str,
) -> list[int]:
    """通知所属教研室管理员：学院直发了一条教师维护项（可审计闭环）。"""
    from app.services.notification_service import load_config
    config = await load_config(session)
    if not config.enabled:
        return []
    deadline_text = f"，截止 {deadline.isoformat()}" if deadline else ""
    rows = []
    reviewer_ids = await notification_repository.reviewer_user_ids(
        session,
        permission_code="maintenance:configure",
        college_id=college_id,
        department_id=department_id,
        exclude_user_id=None,
    )
    for reviewer_id in reviewer_ids:
        rows.append(
            {
                "user_id": reviewer_id,
                "type": str(NotificationType.MAINTENANCE_ASSIGNED),
                "level": "WARNING",
                "title": "【学院直发维护项】",
                "message": (
                    f"学院直发给你所在教研室的 {user_name}「{form_name}」"
                    f"{deadline_text}，直发原因：{reason}。"
                ),
                "ref_type": "maintenance_item",
                "ref_id": None,
                "dedup_key": f"maintenance_college_direct:{reviewer_id}:{college_id}",
            }
        )
    if not rows:
        return []
    # create_many 只回插入条数（幂等键冲突会静默忽略），这里返回触发通知的人数
    await notification_repository.create_many(session, rows)
    return [int(r) for r in reviewer_ids]


async def create_college_direct(
    session: AsyncSession, *, principal: Principal, payload: Any, meta: dict[str, Any]
) -> dict[str, Any]:
    """学院「直发个人」—— 例外链路，不是默认流程。
    学院默认只管理到教研室（下发 department_task → 教研室自己配教师）；
    只有学院直属人员 / 跨教研室专项 / 临时专项 / 教研室管理员缺失 / 特殊兜底时才直发。
    约束（后端强制）：
    - 只能直发**本院**教师（超管不限院）；
    - 必须填直发原因（schema 层 `reason` min_length=1），落 `source_reason` 可审计；
    - 不产生 `department_task`（`department_task_id` 为 NULL，`source_type=COLLEGE_DIRECT`）；
    - 通知教师本人 + 通知所属教研室管理员。
    """
    from sqlalchemy import func
    from app.models.user import User as SysUser
    user = await session.get(SysUser, int(payload.user_id))
    if user is None or user.deleted_at is not None:
        raise not_found("教师不存在")
    if not principal.is_super:
        if principal.college_id != user.college_id:
            raise forbidden("只能直发本院教师", ErrorCode.DATA_SCOPE_DENIED)
    college_id = user.college_id or principal.college_id
    if not college_id:
        raise bad_request("该教师未归属学院，无法直发", ErrorCode.INVALID_PARAMETER)
    form = await session.get(ArchiveForm, int(payload.form_id))
    if form is None:
        raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
    if payload.batch_id:
        batch = await repo.batch_get(session, int(payload.batch_id))
        if batch is None:
            raise not_found("学院项目不存在")
        await _assert_batch_scope(principal, batch)
    elif not principal.is_super:
        batch = None
    else:
        batch = None
    reason = (payload.reason or "").strip()
    if not reason:
        raise bad_request("直发原因为必填", ErrorCode.INVALID_PARAMETER)
    existing = (
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceAssignment)
            .where(
                MaintenanceAssignment.user_id == user.id,
                MaintenanceAssignment.form_id == form.id,
                MaintenanceAssignment.year == payload.year,
                MaintenanceAssignment.term == payload.term,
                MaintenanceAssignment.source_type == "COLLEGE_DIRECT",
            )
        )
    ) or 0
    if existing:
        raise bad_request("该教师同表同学年学期的学院直发维护项已存在", ErrorCode.INVALID_PARAMETER)
    assignment = await repo.assignment_create(
        session,
        department_task_id=None,  # ★直发不挂教研室任务
        source_type="COLLEGE_DIRECT",
        source_reason=reason,
        user_id=user.id,
        form_id=form.id,
        form_version_id=payload.form_version_id,
        entry_id=payload.entry_id,
        year=payload.year,
        term=payload.term,
        copies=payload.copies or 1,
        required=payload.required,
        deadline=payload.deadline,
        effective_from=None,
        effective_to=None,
        status="active",
        created_by=principal.user_id,
    )
    await session.flush()
    item = await repo.item_create(
        session,
        assignment_id=assignment.id,
        form_id=form.id,
        form_version_id=payload.form_version_id,
        entry_id=payload.entry_id,
        user_id=user.id,
        college_id=college_id,
        department_id=user.department_id,
        year=payload.year,
        term=payload.term,
        status="pending",
        source_type="COLLEGE_DIRECT",
        deadline=payload.deadline,
    )
    await session.flush()
    notified_room = await _direct_notice_room(
        session,
        college_id=college_id,
        department_id=user.department_id,
        user_name=user.real_name,
        form_name=form.name,
        deadline=payload.deadline,
        reason=reason,
    )
    logger.info(
        "college_direct_assigned",
        extra={
            "item_id": int(item.id),
            "assignment_id": int(assignment.id),
            "user_id": int(user.id),
            "operator_id": int(principal.user_id),
            "reason": reason[:200],
        },
    )
    _emit_task_center(session, item, action="created")
    return {
        "assignment_id": int(assignment.id),
        "item_id": int(item.id),
        "college_id": int(college_id),
        "department_id": user.department_id,
        "source_type": "COLLEGE_DIRECT",
        "notified_user": int(user.id),
        "notified_department": notified_room,
        "department_task_created": False,
    }


# --------------------------------------------------------------------------
# Phase 34：维护档案管理员操作（延期 / 补交 / 重新开放，方案 §4.1）
# --------------------------------------------------------------------------

# Phase 68：只留 `extend`（延期）。
#   `makeup` 补交在旧代码里只写 `late_allowed=True`，而 `_assert_within_deadline` 并不读它
#   （存量空操作），且「截止不再锁内容」后补交无意义；`reopen`（重新开放）已由年度记录的
#   「撤销取消」取代（见 archive_entry_service.reopen_archive_entry）。
_OVERRIDE_ACTIONS = ("extend",)
_OVERRIDE_LABELS = {"extend": "延期"}


async def override_item(
    session: AsyncSession, *, principal: Principal, item_id: int, payload: Any, meta: dict[str, Any]
) -> dict[str, Any]:
    """管理员对维护档案执行**延期**（Phase 68 只保留这一种）：

    - `extend` 延期：重新设置截止时间（新日期必填）—— 仅用于提醒 / 排序 / 统计，
      不控制可编辑性（维护档案没有锁定）。

    权限：`maintenance:override`。
    """
    _assert_admin(principal, "maintenance:override")
    action = str((payload or {}).get("action") or "").strip()
    if action not in _OVERRIDE_ACTIONS:
        raise bad_request(f"action 只支持 {'/'.join(_OVERRIDE_ACTIONS)}", ErrorCode.INVALID_PARAMETER)

    item = await session.get(MaintenanceItem, int(item_id))
    if item is None:
        raise not_found("维护项不存在")

    new_deadline = (payload or {}).get("deadline") if action == "extend" else None

    if new_deadline is None:
        raise bad_request("延期必须指定新的截止时间", ErrorCode.INVALID_PARAMETER)
    if isinstance(new_deadline, str):
        new_deadline = dt.date.fromisoformat(new_deadline)
    item.deadline = new_deadline

    await session.flush()
    await _notify_item_override(
        session,
        item=item,
        action=action,
        new_deadline=new_deadline,
        operator_id=int(principal.user_id),
        principal=principal,
    )
    logger.info(
        "maintenance_item_override",
        extra={
            "item_id": int(item.id),
            "action": action,
            "operator_id": int(principal.user_id),
            "deadline": str(item.deadline),
        },
    )
    return {
        "item_id": int(item.id),
        "action": action,
        "status": item.status,
        "deadline": item.deadline.isoformat() if item.deadline else None,
        "late_allowed": bool(item.late_allowed),
    }


async def _notify_item_override(
    session: AsyncSession,
    *,
    item: MaintenanceItem,
    action: str,
    new_deadline: dt.date | None,
    operator_id: int,
    principal: Principal,
) -> None:
    """把管理员的**延期**通知到维护人本人 + 留一条操作日志。"""
    from app.models.user import User as SysUser
    from app.repositories import audit_repository

    user = await session.get(SysUser, item.user_id)
    if user is None:
        return
    form = await session.get(ArchiveForm, item.form_id) if item.form_id else None
    # Phase 49：仅附件维护项没有表格
    form_name = form.name if form is not None else "仅附件维护"
    deadline = new_deadline if new_deadline is not None else item.deadline
    deadline_text = f"，新截止日期 {deadline.isoformat()}" if deadline else ""
    await notification_repository.create_many(
        session,
        [
            {
                "user_id": int(item.user_id),
                "type": str(NotificationType.MAINTENANCE_ASSIGNED),
                "level": "INFO",
                "title": f"档案维护{_OVERRIDE_LABELS[action]}通知",
                "message": (
                    f"管理员对你维护的《{form_name}》执行了「{_OVERRIDE_LABELS[action]}」"
                    f"{deadline_text}，请及时处理。"
                ),
                "ref_type": "maintenance_item",
                "ref_id": int(item.id),
                "dedup_key": f"maintenance_override:{int(item.id)}:{action}",
            }
        ],
    )
    await audit_repository.create_operation_log(
        session,
        user_id=operator_id,
        username=principal.username,
        module="maintenance",
        operation_type=OperationType.CONFIG_CHANGE,
        target_type="maintenance_item",
        target_id=int(item.id),
        target_name=f"维护项{item.id}/{form_name}",
        detail={"action": action, "late_allowed": bool(item.late_allowed),
                "deadline": str(deadline)},
    )


# --------------------------------------------------------------------------
# Phase 34：项目档案（方案 §4.2）
# --------------------------------------------------------------------------


def _status_text(status: Any) -> str:
    """档案状态文本：枚举与裸 str 都能安全取到值（历史行可能为 str）。"""
    return str(getattr(status, "value", status))


# --------------------------------------------------------------------------
# Phase 47：项目档案模式（方案 docs/phase47-project-config-mode.md）
# --------------------------------------------------------------------------

ARCHIVE_MODES = ("FORM_ONLY", "ATTACHMENT_ONLY", "FORM_AND_ATTACHMENT")


def mode_flags(archive_mode: Any) -> tuple[bool, bool]:
    """档案模式 → `(allow_online_fill, allow_attachment)` 的**唯一推导口径**。

    刻意不用 `need_forms` + `allow_attachment` 两个布尔并存：两个真源会互相打架
    （改了模式忘了改布尔）。任何"能不能在线填 / 能不能传附件"的判断都走这里；
    未知值兜底为"两者都允许"（等价 `FORM_AND_ATTACHMENT`，与存量默认一致）。
    """
    mode = str(getattr(archive_mode, "value", archive_mode) or "")
    if mode == "FORM_ONLY":
        return True, False
    if mode == "ATTACHMENT_ONLY":
        return False, True
    return True, True


def _mode_or_default(archive_mode: Any) -> str:
    """归一化模式字符串，未知值落 `FORM_AND_ATTACHMENT`（存量默认）。"""
    mode = str(getattr(archive_mode, "value", archive_mode) or "").upper()
    return mode if mode in ARCHIVE_MODES else "FORM_AND_ATTACHMENT"


async def auto_archive_due(
    session: AsyncSession, *, today: dt.date | None = None
) -> dict[str, int]:
    """维护档案**到期自动提交**（Phase 72 §6.5；Celery 每日调用，任务名保留防调度漂移）。

    2026-10-05 修复保留：**以 maintenance_item 为驱动** —— 仅附件 / 从未填报的维护项
    没有 archive 行也要能被扫到，先补建档再提交。

    Phase 72 口径（**部分取代** Phase 68「到期不锁定」——到期不删内容，但本人过期后只读）：
    - 扫描 `status ∈ {pending, draft, rejected}`（读时归一都是「编辑中」）且
      `deadline < 今天` 且所属档案**非 PROJECT** 的材料；
    - 没有档案的：有在线表 → 按表建档；无表（仅附件）→ 挂「仅附件」逻辑档案；
    - 以**本人身份**调 `submit_archive_entry(by='auto')`：编号 / 材料名自动生成
      → 落一条 `submit` 版本 + 归档 PDF；`item.status → finalized`；
    - **并置 `archive.status = ARCHIVED`（Phase 73 §5.1：这是唯一把维护档案
      置为「已归档」的入口；归档后教研/学院修改必须走审核两段式）**；
    - 通知本人「已到截止时间，系统已自动提交」；
    - **幂等**：提交后 `finalized`，下轮扫描不再命中；通知按 dedup_key 按天去重；
    - 绝不：改无关材料、进审核链、删除内容。
    """
    from app.core.auth import build_principal
    from app.repositories import identity_repository
    from app.services import archive_entry_service

    business_today = today or await _business_today(session)
    items = (
        await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.deadline.is_not(None),
                MaintenanceItem.deadline < business_today,
                MaintenanceItem.status.in_(["pending", "draft", "rejected"]),
            )
        )
    ).all()
    now = dt.datetime.now(tz=dt.UTC)
    created_or_linked = 0
    auto_submitted = 0
    failed = 0
    notices: list[dict[str, Any]] = []
    # Phase 98 §9：按档案**分两阶段**收口 —— 先提交同档案全部到期材料，再置 archived
    touched: dict[int, Archive] = {}
    for item in items:
        archive = await session.get(Archive, int(item.archive_id)) if item.archive_id else None
        if archive is not None and str(getattr(archive, "archive_type", "")) == str(
            ArchiveType.PROJECT
        ):
            continue  # 项目档案走审核链路，不自动提交
        user = await identity_repository.get_user_with_roles_permissions(
            session, int(item.user_id)
        )
        if user is None:
            continue
        principal = build_principal(user)
        if archive is None:
            created: dict[str, Any] | None = None
            if item.form_id is not None:
                form = await session.get(ArchiveForm, int(item.form_id))
                if form is not None and form.category_id is not None:
                    created = await _create_archive_for_item(
                        session, principal=principal, item=item, form=form, meta={}
                    )
            else:
                created = await _create_plain_archive_for_item(
                    session, principal=principal, item=item, meta={}
                )
            if created is None:
                continue
            item.archive_id = int(created["archive_id"])
            archive = await session.get(Archive, int(item.archive_id))
            if archive is None:
                continue
            created_or_linked += 1
        # Phase 72：自动提交（by='auto' 跳过截止闸门；失败不阻断其余材料）
        try:
            await archive_entry_service.submit_archive_entry(
                session,
                principal=principal,
                entry_id=int(item.id),
                by="auto",
            )
        except BusinessError as exc:
            failed += 1
            logger.warning(
                "maintenance_auto_submit_failed",
                extra={"item_id": int(item.id), "reason": str(exc.message)},
            )
            continue
        auto_submitted += 1
        # Phase 98 §9：**不在循环内置归档** —— 只登记待收口档案；同档案下全部到期材料
        # 处理完后再统一置 archived（否则后续 item 会被归档写闸挡住）。
        touched[int(archive.id)] = archive
        notices.extend(
            _maintenance_notice_rows(
                user_ids=[int(item.user_id)],
                notice_type=NotificationType.MAINTENANCE_AUTO_SUBMITTED,
                title="材料已自动提交",
                message=f"已到截止时间（{business_today}），系统已自动提交该材料并生成归档 PDF；"
                "如需修改请联系教研室。",
                ref_id=int(item.id),
                dedup_key=f"auto_submitted:{int(item.id)}:{business_today}",
            )
        )
    # Phase 98 §9：阶段二 —— 逐档案收口为「已归档」
    for archive in touched.values():
        archive.status = str(ArchiveStatus.ARCHIVED)
        if archive.archived_at is None:
            archive.archived_at = now
    if notices:
        await _notify_users(session, notices)
    await session.flush()
    logger.info(
        "maintenance_due_auto_submitted",
        extra={
            "checked": len(items),
            "created_or_linked": created_or_linked,
            "auto_submitted": auto_submitted,
            "failed": failed,
            "date": str(business_today),
        },
    )
    return {
        "checked": len(items),
        "created_or_linked": created_or_linked,
        "auto_submitted": auto_submitted,
        "failed": failed,
    }


# Phase 72：新名别名（调度配置与既有调用方继续用 `auto_archive_due`，不漂移）
auto_submit_due = auto_archive_due


async def _get_project_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> Archive:
    """取项目档案，并校验当前人至少是它的负责人或管理员（负责人提交权来自成员角色，不绑角色）。"""
    archive = await session.get(Archive, int(archive_id))
    if archive is None or archive.deleted_at is not None:
        raise not_found("项目档案不存在")
    if archive.archive_type != ArchiveType.PROJECT:
        raise bad_request("该档案不是项目档案", ErrorCode.INVALID_PARAMETER)
    if principal.is_super or set({"maintenance:override", "maintenance:configure"}) & set(
        principal.permissions
    ):
        return archive
    member = (
        await session.scalar(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == archive.id,
                ArchiveMember.user_id == principal.user_id,
                ArchiveMember.role == "OWNER",
            )
        )
    )
    if member is None:
        raise forbidden("只有项目负责人可以操作该档案", ErrorCode.FORBIDDEN)
    return archive


def _project_status(status: Any, *, has_owner: bool) -> str:
    """项目级**派生状态**（不改 archive.status 枚举，方案 §4）。

    待配置=下发了但没负责人；进行中=已配置；已提交=提交/审核中；
    已退回 / 已归档 / 已撤销（void）直接沿用档案状态。
    """
    text = str(status or "")
    if text == "draft":
        return "in_progress" if has_owner else "pending_config"
    if text in ("submitted", "reviewing"):
        return "submitted"
    if text == "void":
        return "cancelled"
    return text or "draft"


async def _project_admin_batch(
    session: AsyncSession, *, principal: Principal, archive: Archive
) -> TaskBatch | None:
    """取项目对应的 task_batch（立项记录）；手工上传的项目档案可能没有。"""
    if archive.project_id is None:
        return None
    return await session.get(TaskBatch, int(archive.project_id))


def _assert_project_admin(
    principal: Principal,
    *,
    archive: Archive,
    batch: TaskBatch | None,
) -> None:
    """项目档案**管理动作**的组织范围强制（后端校验，不靠前端隐藏，方案 §6）。

    - 超管：全量；
    - 教研室管理员：只能管本室承接的项目，或**本人立项**的项目（同级 / 向上一律 403）；
    - 学院管理员（无教研室维度）：只能管本院项目（上级可管下级）；
    - 持有任一项目管理权限码是前置门槛 —— 教师即使带组织维度也进不了管理端。
    """
    if principal.is_super:
        return
    admin_codes = {
        "maintenance:project:dispatch",
        "maintenance:project:config",
        "maintenance:override",
    }
    if not admin_codes & set(principal.permissions):
        raise forbidden("没有项目档案的管理权限", ErrorCode.DATA_SCOPE_DENIED)
    if principal.department_id:
        if int(archive.department_id or 0) == int(principal.department_id):
            return
        if batch is not None and int(batch.created_by or 0) == int(principal.user_id):
            return
        raise forbidden("只能管理本教研室承接或本人立项的项目", ErrorCode.DATA_SCOPE_DENIED)
    if principal.college_id and int(archive.college_id or 0) == int(principal.college_id):
        return
    raise forbidden("没有该项目档案的管理权限（组织范围不足）", ErrorCode.DATA_SCOPE_DENIED)


def _assert_member_in_scope(
    scope_kind: str,
    scope_id: int | None,
    *,
    user: SysUser,
    college_id: int | None,
) -> None:
    """新指定的负责人 / 协作人必须落在当前管理员的组织范围内。"""
    if scope_kind == "all":
        return
    if scope_kind == "department":
        if int(user.department_id or 0) != int(scope_id or 0):
            raise forbidden("只能指定本教研室教师", ErrorCode.DATA_SCOPE_DENIED)
        return
    if int(user.college_id or 0) != int(college_id or 0):
        raise forbidden("只能指定本院教师", ErrorCode.DATA_SCOPE_DENIED)


def _admin_scope(principal: Principal) -> tuple[str, int | None]:
    """项目档案管理动作的组织范围（超管 all / 教研室 department / 学院 college）。"""
    if principal.is_super:
        return "all", None
    if principal.department_id:
        return "department", int(principal.department_id)
    if principal.college_id:
        return "college", int(principal.college_id)
    raise forbidden("当前账号没有可管理的组织范围", ErrorCode.DATA_SCOPE_DENIED)


async def _department_director(session: AsyncSession, department_id: int) -> SysUser | None:
    """取教研室的**主任**（Phase 51）：持有 `DEPARTMENT_ADMIN` 角色且归属本室的用户。

    多人同持角色时取最早建号的一位（稳定口径）；没有则返回 None ——
    调用方（勾选「教研室主任为负责人」）必须**明确报错**，不允许静默跳过。
    """
    return await session.scalar(
        select(SysUser)
        .join(UserRole, UserRole.user_id == SysUser.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            SysUser.department_id == int(department_id),
            Role.code == "DEPARTMENT_ADMIN",
            SysUser.deleted_at.is_(None),
        )
        .order_by(SysUser.id)
        .limit(1)
    )


async def list_projects(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    keyword: str | None = None,
    status: str | None = None,
    published_by: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """项目档案列表（学院看本院、教研室看本室承接 + 本人立项）。

    数据范围：
    - 学院管理员：只看 `task_batch.college_id` 在本院范围内的项目；
    - 教研室管理员：本室承接的（department_task）**或本人立项**的（Phase 50：教研室可自建项目）；
    - 超管：全量。
    Phase 50：`published_by='me'` 只看本人发布（左栏）；`'others'` 只看范围内非本人发布（右栏）。
    """
    condition = [
        Archive.archive_type == ArchiveType.PROJECT,
        Archive.deleted_at.is_(None),
    ]
    if principal.is_super:
        pass
    elif principal.college_id:
        condition.append(TaskBatch.college_id == int(principal.college_id))
    if principal.department_id:
        # Phase 50：教研室自建项目没有 department_task，用「承接 OR 本人立项」并集
        condition.append(
            or_(
                DepartmentTask.department_id == int(principal.department_id),
                TaskBatch.created_by == int(principal.user_id),
            )
        )
    if published_by == "me":
        condition.append(TaskBatch.created_by == int(principal.user_id))
    elif published_by == "others":
        condition.append(TaskBatch.created_by != int(principal.user_id))
    if year:
        condition.append(Archive.year == int(year))
    if status:
        condition.append(Archive.status == status)
    if keyword:
        like = f"%{keyword.strip()}%"
        condition.append(Archive.name.like(like))

    from sqlalchemy import func

    # 截止日/学期/立项人挂在 task_batch 上（Archive 只有 year），故一并取出
    stmt = (
        select(
            Archive,
            TaskBatch.term,
            TaskBatch.deadline,
            TaskBatch.created_by,
            TaskBatch.form_ids,
        )
        .join(TaskBatch, TaskBatch.id == Archive.project_id)
        .outerjoin(DepartmentTask, DepartmentTask.batch_id == TaskBatch.id)
        .where(*condition)
        .order_by(Archive.id.desc())
        .distinct()
    )
    offset, limit = _paginate(page, page_size)
    total = (
        await session.scalar(
            select(func.count()).select_from(
                select(Archive.id)
                .join(TaskBatch, TaskBatch.id == Archive.project_id)
                .outerjoin(DepartmentTask, DepartmentTask.batch_id == TaskBatch.id)
                .where(*condition)
                .distinct()
                .subquery()
            )
        )
        or 0
    )
    rows = (await session.execute(stmt.offset(offset).limit(limit))).all()
    row_archive_ids = [int(r[0].id) for r in rows]
    owner_rows = (
        await session.execute(
            select(ArchiveMember.archive_id, ArchiveMember.user_id).where(
                ArchiveMember.archive_id.in_(row_archive_ids or [0]),
                ArchiveMember.role == "OWNER",
            )
        )
    ).all()
    owner_member_user_ids = {int(uid) for _aid, uid in owner_rows}
    owner_member_map = {int(aid): int(uid) for aid, uid in owner_rows}
    user_ids = {
        int(r[0].responsible_user_id)
        for r in rows
        if r[0].responsible_user_id
    } | {int(r[3]) for r in rows if r[3]} | owner_member_user_ids
    user_names = {
        int(u.id): u.real_name
        for u in (
            await session.scalars(
                select(SysUser).where(SysUser.id.in_(user_ids or [0]))
            )
        ).all()
    }
    creator_ids = {int(r[3]) for r in rows if r[3]}
    creator_roles: dict[int, set[str]] = {}
    if creator_ids:
        for uid, role_code in (
            await session.execute(
                select(UserRole.user_id, Role.code)
                .join(Role, Role.id == UserRole.role_id)
                .where(UserRole.user_id.in_(creator_ids))
            )
        ).all():
            creator_roles.setdefault(int(uid), set()).add(str(role_code))
    items: list[dict[str, Any]] = []
    for archive, term, deadline, created_by, batch_form_ids in rows:
        members = (
            await session.scalars(
                select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
            )
        ).all()
        member_count = len(members)
        ready_count = sum(1 for m in members if m.status == "ready")
        done_count = sum(1 for m in members if m.status == "archived")
        has_owner = any(m.role == "OWNER" for m in members)
        # `archive.responsible_user_id` 在未指定负责人时是创建人占位值，
        # 不能当作真实 OWNER 显示；列表只认 `archive_member.role == OWNER`。
        owner_user_id = owner_member_map.get(int(archive.id))
        items.append(
            {
                "archive_id": int(archive.id),
                "project_id": int(archive.project_id or 0),
                "title": archive.name,
                "archive_no": archive.archive_no,
                "year": archive.year,
                "term": term,
                "status": _status_text(archive.status),
                # Phase 47：项目档案模式（三态），前端据此显示"在线填表/仅附件/两者"
                "archive_mode": _mode_or_default(getattr(archive, "archive_mode", None)),
                "category_id": int(archive.category_id or 0) or None,
                "config_locked": bool(
                    creator_roles.get(int(created_by or 0), set())
                    & {"COLLEGE_ADMIN", "SUPER_ADMIN"}
                ),
                "form_ids": [int(f) for f in (batch_form_ids or [])],
                # 2026-10-05：教研室已选表（维护项上的 form_id）——仅用于回显，不代表学院锁定
                "selected_form_ids": await _selected_form_ids(session, int(archive.id)),
                # 2026-10-05：说明栏锁定 = 教研室**项目配置通道**已经生成过维护项。
                # （学院下发会把描述写进 remark，不能据此判"已配置" → 说明会被锁死）
                "remark_locked": await _project_config_locked(session, int(archive.id)),
                "deadline": str(deadline) if deadline else None,
                "owner_user_id": owner_user_id,
                "owner_name": user_names.get(owner_user_id) if owner_user_id else None,
                "config_status": str(getattr(archive, "config_status", None) or "pending_config"),
                "member_count": member_count,
                "ready_count": ready_count,
                "done_count": done_count,
                # ---- Phase 50：立项人 / 说明 / 派生状态 ----
                "created_by": int(created_by or 0) if created_by else None,
                "creator_name": user_names.get(int(created_by or 0)) if created_by else None,
                "description": archive.description,
                "config_remark": await _project_config_remark(session, int(archive.id)),
                "project_status": _project_status(archive.status, has_owner=has_owner),
                "can_delete_record": _can_delete_self_record(
                    principal,
                    archive_type=str(ArchiveType.PROJECT),
                    archive_status=str(archive.status),
                    assignment_status=None,
                    item_status=None,
                    has_assignment=False,
                    has_archive=True,
                ),
            }
        )
    return {"items": items, "total": int(total)}


async def _fallback_category(session: AsyncSession) -> int:
    """无表格项目档案的栏目兜底：取**第一个一级主题**（按 id 升序，与 S1 编号口径一致）。

    解析不到任何栏目时给明确业务错误，不让调用方拿到 0 去撞数据库约束。
    """
    from app.models.category import ArchiveCategory

    node_id = await session.scalar(
        select(ArchiveCategory.id)
        .where(ArchiveCategory.level == 1, ArchiveCategory.deleted_at.is_(None))
        .order_by(ArchiveCategory.id.asc())
        .limit(1)
    )
    if node_id is None:
        raise bad_request(
            "尚未配置档案栏目（主题），无法创建项目档案，请先在系统配置里建栏目",
            ErrorCode.INVALID_PARAMETER,
        )
    return int(node_id)


def _category_locked_by_college(archive: Archive) -> bool:
    """「档案类别」是否已被学院锁定（来源 COLLEGE/ADMIN/OVERRIDE）。

    2026-11-19：下发弹窗选「全部」时**不写** `category_id` 的来源，于是这里返回 False，
    教研室配置时可自由选表；选了具体类别才锁，只能在该类别子树里选。
    """
    entry = _config_sources(archive).get("category_id")
    if not isinstance(entry, dict):
        return False
    return str(entry.get("source") or "") in CONFIG_LOCKING_SOURCES


async def _allowed_form_ids_in_category(session: AsyncSession, category_id: int) -> set[int]:
    """某个档案类别（一级 S 或叶子栏目）下允许配置的**表格 id 集合**。

    项目档案挂的是**一级类别**（S1–S9），表格挂的是**叶子栏目**（T01–T85），
    两者不是同一个节点 —— 所以要按**子树**取，不能按 `category_id` 等值反查
    （等值反查在旧实现里恒为空，等于把所有表格都挡掉）。
    """
    node = await session.get(ArchiveCategory, int(category_id))
    if node is None:
        return set()
    ids = [int(node.id)]
    if int(getattr(node, "level", 1) or 1) == 1:
        children = await session.scalars(
            select(ArchiveCategory.id).where(
                ArchiveCategory.parent_id == int(node.id),
                ArchiveCategory.deleted_at.is_(None),
            )
        )
        ids.extend(int(c) for c in children.all())
    conds = [ArchiveForm.category_id.in_(ids)]
    code = str(getattr(node, "code", "") or "")
    if code:
        conds.append(ArchiveForm.theme_code == code)
    rows = await session.scalars(select(ArchiveForm.id).where(or_(*conds)))
    return {int(r) for r in rows.all()}


async def _ensure_project_member_visibility_item(
    session: AsyncSession,
    *,
    archive_id: int,
    user: SysUser,
    year: int,
    term: int,
    deadline: dt.date | None,
    created_by: int,
    fallback_college_id: int,
    fallback_department_id: int,
    remark: str | None = None,
    remark_provided: bool = False,
) -> bool:
    """确保项目成员在教师端至少有一条可见维护项。

    教研室直接新建项目时，表单默认只给负责人配置；协作人和仅附件模式成员
    不会自动生成维护项，导致教师端「我维护中的档案」看不到项目。这里为
    没有本项目条目的成员补一条“无表”维护项，后续可在线选表或上传附件。
    """
    existing = await session.scalar(
        select(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.user_id == int(user.id),
            MaintenanceItem.status != "cancelled",
        )
        .order_by(MaintenanceItem.id.asc())
        .limit(1)
    )
    if existing is not None:
        if remark_provided:
            existing.remark = remark
        return False
    # 2026-10-05 修复：可见性维护项也必须挂**自己**的配置行。
    # 旧实现 assignment_id=None，而「我维护的档案」是按配置行查询的 →
    # 下发给负责人/成员的项目永远不显示。配置行逐项目新建：
    # department_task_id 为 NULL 时唯一索引对 NULL 不去重，多条可并存。
    assignment = await repo.assignment_create(
        session,
        department_task_id=None,
        source_type="DEPARTMENT_CONFIG",
        source_reason="项目档案可见性维护项",
        user_id=int(user.id),
        form_id=None,
        form_version_id=None,
        entry_id=None,
        year=int(year),
        term=int(term),
        copies=1,
        required=False,
        deadline=deadline,
        effective_from=None,
        effective_to=None,
        status="active",
        created_by=int(created_by),
        remark=remark,
    )
    await session.flush()
    await repo.item_create(
        session,
        assignment_id=int(assignment.id),
        form_id=None,
        form_version_id=None,
        entry_id=None,
        user_id=int(user.id),
        college_id=int(user.college_id or fallback_college_id),
        department_id=int(user.department_id or fallback_department_id),
        year=int(year),
        term=int(term),
        status="pending",
        source_type="DEPARTMENT_CONFIG",
        deadline=deadline,
        remark=remark,
        archive_id=int(archive_id),
    )
    await session.flush()
    return True


async def _batch_created_by_college(
    session: AsyncSession, batch: TaskBatch | None
) -> bool:
    """项目是否由学院/超管立项；用于锁定学院已定的主题、模式和截止日期。"""
    if batch is None or not batch.created_by:
        return False
    roles = (
        await session.scalars(
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == int(batch.created_by))
        )
    ).all()
    return bool({str(code) for code in roles} & {"COLLEGE_ADMIN", "SUPER_ADMIN"})


async def _selected_form_ids(session: AsyncSession, archive_id: int) -> list[int]:
    """项目下非取消维护项已选的表 id（去重；用于配置页回显，不代表学院锁定）。"""
    rows = (
        await session.scalars(
            select(MaintenanceItem.form_id)
            .where(
                MaintenanceItem.archive_id == int(archive_id),
                MaintenanceItem.form_id.is_not(None),
                MaintenanceItem.status != "cancelled",
            )
            .distinct()
        )
    ).all()
    return [int(f) for f in rows if f is not None]


async def _project_config_remark(session: AsyncSession, archive_id: int) -> str | None:
    """项目配置说明（维护项说明优先，否则取关联配置说明）。"""
    from sqlalchemy import func

    remark_expr = func.coalesce(MaintenanceItem.remark, MaintenanceAssignment.remark)
    value = await session.scalar(
        select(remark_expr)
        .select_from(MaintenanceItem)
        .outerjoin(
            MaintenanceAssignment,
            MaintenanceAssignment.id == MaintenanceItem.assignment_id,
        )
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.status != "cancelled",
            remark_expr.is_not(None),
        )
        .order_by(MaintenanceItem.id.asc())
        .limit(1)
    )
    return str(value) if value else None


async def _project_config_locked(session: AsyncSession, archive_id: int) -> bool:
    """说明栏是否**已被教研室配置过**（锁定「给教师的说明」的判据）。

    2026-10-05 修复：旧口径是「该项目只要有说明就锁」——但学院下发时会把项目描述
    写进维护项 remark，导致教研室还没配过就被锁死、说明根本填不了。
    改为只看「是否存在走**项目配置通道**生成的维护项」。
    """
    from sqlalchemy import func

    count = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .join(MaintenanceAssignment, MaintenanceAssignment.id == MaintenanceItem.assignment_id)
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.status != "cancelled",
            MaintenanceAssignment.source_reason == "项目档案成员配置",
        )
    )
    return bool(count or 0)


async def _project_has_items(session: AsyncSession, archive_id: int) -> bool:
    from sqlalchemy import func

    count = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.status != "cancelled",
        )
    )
    return bool(count)


async def create_project(
    session: AsyncSession, *, principal: Principal, payload: Any, meta: dict[str, Any]
) -> dict[str, Any]:
    """新建项目档案：一条 `task_batch`（项目）+ 一条 `archive`（`archive_type=PROJECT`）+ 负责人成员。

    - 负责人可先不指定（配置阶段再定），但一旦指定必须唯一（成员表唯一约束 + 本函数校验）；
    - 项目档案**必须挂栏目**（`category_id`），否则落不了 archive 表。
    """
    from sqlalchemy import func

    title = str(getattr(payload, "title", "") or "").strip()
    if not title:
        raise bad_request("项目名称为必填", ErrorCode.INVALID_PARAMETER)
    # 学院不手填：优先取主数据里的学院；学院后台的可下发范围由后端的数据范围兜底
    college_id = principal.college_id or getattr(payload, "college_id", None)
    if not college_id:
        raise bad_request("项目必须归属一个学院", ErrorCode.INVALID_PARAMETER)
    college_id = int(college_id)
    year = int(getattr(payload, "year", 0) or 0)
    if year and not (2000 <= year <= 2100):
        raise bad_request("学年不合法", ErrorCode.INVALID_PARAMETER)
    category_id = int(getattr(payload, "category_id", 0) or 0)
    # 2026-11-19（用户口径）：下发弹窗的「档案类别」= 一级栏目（S1–S9）。
    # 传了就是**学院定了类别**（锁 category_id，教研室只能在该类别子树里选表）；
    # 不传 = 选了「全部」→ 不限类别，类别不锁，教研室可自由选表。
    # 与 `category_id` 分开是因为两者语义不同：前者是"类别（主题）"，后者是"落档栏目"。
    topic_id = int(getattr(payload, "topic_id", 0) or 0)
    if topic_id:
        topic = await session.get(ArchiveCategory, topic_id)
        if topic is None or topic.deleted_at is not None:
            raise not_found(f"档案类别 #{topic_id} 不存在")
        category_id = topic_id
    # 「学院是否明确选了类别」—— 决定下面锁不锁 category_id（全部 = 不锁）。
    explicit_category = bool(category_id)
    form_ids_early = [int(f) for f in (getattr(payload, "form_ids", None) or [])]
    if not category_id:
        # Phase 54：新增项目档案弹窗不再让用户选栏目 —— 后端自行解析：
        #   1) 表格模式：取所选第一张表绑定的栏目；
        #   2) 无表格模式：退到第一个一级主题（栏目）作为兜底；
        #   3) 都解析不出来 → 明确业务错误（400），绝不落 0 让数据库抛 IntegrityError/500。
        if form_ids_early:
            form0 = await session.get(ArchiveForm, form_ids_early[0])
            if form0 is None:
                raise not_found(f"表 {form_ids_early[0]} 不存在")
            if form0.category_id is None:
                raise bad_request(
                    f"表「{form0.name}」未绑定档案栏目，无法自动解析栏目，请先给该表绑定栏目",
                    ErrorCode.INVALID_PARAMETER,
                )
            category_id = int(form0.category_id)
        else:
            category_id = await _fallback_category(session)
    deadline = getattr(payload, "deadline", None)
    owner_id = getattr(payload, "owner_user_id", None)
    department_ids = [int(d) for d in (getattr(payload, "department_ids", None) or [])]

    # ---- Phase 50：直建通道载荷 ----
    term = int(getattr(payload, "term", 0) or 0)
    contributor_ids = [int(u) for u in (getattr(payload, "contributor_ids", None) or [])]
    form_ids = [int(f) for f in (getattr(payload, "form_ids", None) or [])]
    manual_archive_no = (getattr(payload, "archive_no", None) or "").strip() or None
    mode = _mode_or_default(getattr(payload, "archive_mode", None) or "FORM_ONLY")
    allow_fill, _allow_attachment = mode_flags(mode)

    # 完成形式校验：表格 ↔ 无表格 互斥（方案 §3 规则 1/2）
    if not allow_fill and form_ids:
        raise bad_request("无表格（仅附件）模式不能再选表格", ErrorCode.INVALID_PARAMETER)
    # Phase 80（用户口径）：**一个项目档案只能配置一张表格**；在线填表**必选一张**。
    # 「下发 / 新建」链路的 `form_ids` 语义收紧为「长度 0 或 1」（前端已改单选，
    # 这里做后端兜底 —— 前端可被绕过）。注意只对 `FORM_ONLY` 强制选表：
    # `FORM_AND_ATTACHMENT`（存量默认）仍允许先建项目、由教研室在「项目配置」选表。
    if len(form_ids) > 1:
        raise bad_request("一个项目档案只能配置一张表格", ErrorCode.INVALID_PARAMETER)
    if mode == "FORM_ONLY" and not form_ids:
        raise bad_request("在线填表模式必须选择一张表格", ErrorCode.INVALID_PARAMETER)
    # 2026-10-05（需求）：**不强求负责人** —— 负责人与表格互不依赖：
    # 学院下发时可以只勾表、也可以只勾「教研室主任为负责人」，
    # 缺的部分由教研室在「项目配置」里补齐（各表逐人 + 负责人）。
    # 仅保留硬规则：仅附件模式不能带表。

    # 截止日期兜底（Phase 51 规则）：**留空时按学年与周期自动取结束日期并写入项目**——
    # 第一学期 → term1_end_date；第二学期 → term2_end_date；全学年 → end_date；
    # 与维护配置 `_deadline_default` 同一套规则。学年未配置 / 结束日期缺失 → 明确 400（不静默放行）。
    if deadline is None:
        deadline = await _deadline_default(session, year, term)

    # 教研室自建：强制本院 + 本室（后端强制，不靠前端；前端也不给教研室选下发范围）
    if principal.department_id and not principal.is_super and not department_ids:
        department_ids = [int(principal.department_id)]

    # ---- Phase 51：勾选「教研室主任为负责人」→ 按室各建一份项目，各取各自主任 ----
    if getattr(payload, "use_director", False):
        if not department_ids:
            raise bad_request(
                "勾选「教研室主任为负责人」前请先选择下发教研室", ErrorCode.INVALID_PARAMETER
            )
        missing: list[str] = []
        directors: dict[int, SysUser] = {}
        for dept_id in department_ids:
            director = await _department_director(session, int(dept_id))
            if director is None:
                dept = await session.get(Department, int(dept_id))
                missing.append(dept.name if dept is not None else f"#{dept_id}")
            else:
                directors[int(dept_id)] = director
        if missing:
            # 不能静默跳过：明确列出没有主任的教研室
            raise bad_request(
                "以下教研室未设置主任（教研室管理员），请先补齐后再下发：" + "、".join(missing),
                ErrorCode.INVALID_PARAMETER,
            )
        results: list[dict[str, Any]] = []
        for dept_id, director in directors.items():
            # 逐室递归走单项目通道：同一学年/学期 → 截止默认同源同值，不逐室重复计算
            single = payload.model_copy(
                update={
                    "department_ids": [int(dept_id)],
                    "owner_user_id": int(director.id),
                    "use_director": False,
                }
            )
            row = await create_project(session, principal=principal, payload=single, meta=meta)
            results.append(
                {
                    "archive_id": int(row["archive_id"]),
                    "batch_id": int(row["batch_id"]),
                    "department_id": int(dept_id),
                    "owner_user_id": int(director.id),
                }
            )
        return {
            "count": len(results),
            "archives": results,
            # 兼容单项目调用方（取第一份）
            "archive_id": results[0]["archive_id"],
            "batch_id": results[0]["batch_id"],
            "owner_user_id": results[0]["owner_user_id"],
            "member_count": 1,
        }

    # 负责人 / 协作人必须在当前管理员的组织范围内（方案 §6）
    scope_kind, scope_id = _admin_scope(principal)
    for uid in [int(owner_id) if owner_id else None, *contributor_ids]:
        if uid is None:
            continue
        user = await session.get(SysUser, uid)
        if user is None or user.deleted_at is not None:
            raise not_found(f"教师 {uid} 不存在")
        _assert_member_in_scope(scope_kind, scope_id, user=user, college_id=college_id)

    batch = await repo.batch_create(
        session,
        batch_no=f"PRJ-{year}-{college_id}-{int(dt.datetime.now(tz=dt.UTC).timestamp())}",
        title=title,
        year=year or dt.date.today().year,
        term=int(getattr(payload, "term", 0) or 0),
        college_id=college_id,
        deadline=deadline,
        form_ids=list(form_ids),
        status="draft",
        description=getattr(payload, "description", None),
        created_by=principal.user_id,
    )
    await session.flush()
    if department_ids:
        for dept_id in department_ids:
            # 下发幂等：重复下发同一个项目不会产生第二条 department_task
            exists = (
                await session.scalar(
                    select(func.count())
                    .select_from(DepartmentTask)
                    .where(
                        DepartmentTask.batch_id == batch.id,
                        DepartmentTask.department_id == dept_id,
                    )
                )
                or 0
            )
            if not exists:
                session.add(
                    DepartmentTask(
                        batch_id=int(batch.id),
                        college_id=college_id,
                        department_id=dept_id,
                        status="pending",
                        deadline=deadline,
                    )
                )
        await session.flush()

    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service

    # Phase 44：学院端**不再指定负责人** —— 不传就**不建 OWNER 成员**，
    # 项目先落 DRAFT，负责人由教研室在「项目配置」阶段指定（configure_project 补 OWNER）。
    owner_id = int(owner_id) if owner_id else None
    # Phase 37：项目档案编号由后端统一生成（P-学院-教研-主题编号-学年编号-工号），
    # 不再用 `PRJ-{batch_id}` 临时号；有表格后由配置阶段补表格编号的场景留待后续 Phase。
    created = await archive_service.create_archive(
        session,
        principal=principal,
        payload=ArchiveCreate(
            name=title,
            # Phase 50：手填编号走 create_archive 既有「格式 + 唯一」校验通道；
            # 留空则由 archive_code_service 自动生成（P 前缀）
            archive_no=manual_archive_no,
            category_id=category_id,
            college_id=college_id,
            # 项目档案的教研室取首个下发教研室，未下发时退回学院（department_id 非必填）
            department_id=(department_ids[0] if department_ids else None) or college_id,
            year=year or dt.date.today().year,
        # `responsible_user_id` 是 NOT NULL：未指定负责人时先写创建人占位，
        # 教研室在 configure_project 指定负责人后会覆盖为真正的 OWNER。
        responsible_user_id=owner_id or principal.user_id,
        task_item_id=None,
        description=getattr(payload, "description", None) or "项目档案",
    ),
        file=None,
    meta=meta,
    form_id=None,
    term=int(getattr(payload, "term", 0) or 0),
    # 项目档案创建时还没有文件，表与人都等 `configure_project` 再挂（Phase 34 §3.1）
    allow_plain=True,
    code_kind="P",
    # Phase 47：新建项目档案默认「在线填表」（R6 拍板）；Phase 50 直建可指定 FORM_ONLY / ATTACHMENT_ONLY。
    archive_mode=mode,
)
    archive = await session.get(Archive, created.archive_id)
    if archive is not None:
        archive.archive_type = ArchiveType.PROJECT
        archive.project_id = int(batch.id)
        archive.status = ArchiveStatus.DRAFT
        # Phase 69：学院下发时把「学院已定」的字段记成来源（**锁**）。
        # 教研室自己建的项目（`maintenance:project:config`）由
        # `config_source_for_principal` 判定为 `DEPARTMENT` → 不锁。
        #
        # 2026-11-19：「档案类别」选「全部」时**不锁** —— 类别只是兜底落点，
        # 教研室可以按自己选的表格落到任意类别（配置页会把 category_id 写实）。
        # 锁不锁由这里是否传 `category_id` 决定，下游「主题闸门」读同一处来源。
        locked_updates: dict[str, Any] = {
            "archive_mode": mode,
            "form_ids": list(form_ids),
            "deadline": deadline,
            "owner_user_id": owner_id,
        }
        if explicit_category:
            # topic_id 有值 = 学院明确选了类别；payload 直接给 category_id 的
            # 老通道（直建）同样视为已定类别 —— 两者都要锁。
            # 选「全部」时 explicit_category 为 False，category_id 只是兜底落点，不锁。
            locked_updates["category_id"] = int(archive.category_id or 0) or None
        _write_config_sources(
            archive,
            updates=locked_updates,
            source=config_source_for_principal(principal),
            by=int(principal.user_id),
        )
        await session.flush()
    # Phase 44：未指定负责人时**不建 OWNER 成员** —— 项目先落 DRAFT，
    # 等教研室在「项目配置」里指定负责人时再补（configure_project 负责补 OWNER）。
    if owner_id:
        session.add(
            ArchiveMember(
                archive_id=archive.id if archive is not None else created.archive_id,
                user_id=owner_id,
                role="OWNER",
                status="pending",
                assigned_scope=[],
            )
        )
        await session.flush()

    # ---- Phase 50：协作人成员（CONTRIBUTOR，可多个） ----
    archive_id_final = int(archive.id) if archive is not None else int(created.archive_id)
    for uid in contributor_ids:
        if uid == owner_id:
            continue  # 负责人不重复建协作人行
        exists_member = (
            await session.scalar(
                select(func.count())
                .select_from(ArchiveMember)
                .where(ArchiveMember.archive_id == archive_id_final, ArchiveMember.user_id == uid)
            )
            or 0
        )
        if not exists_member:
            session.add(
                ArchiveMember(
                    archive_id=archive_id_final,
                    user_id=uid,
                    role="CONTRIBUTOR",
                    status="pending",
                    assigned_scope=[],
                )
            )
    await session.flush()

    # 项目绑定表默认发给**全部成员**，保证教师端直接进入填报。
    visibility_member_ids = list(
        dict.fromkeys(
            ([int(owner_id)] if owner_id else []) + [int(u) for u in contributor_ids]
        )
    )
    if allow_fill and form_ids and owner_id:
        form_scope = [{"form_id": int(fid), "entry_id": None} for fid in form_ids]
        for user_id in visibility_member_ids:
            member_user = await session.get(SysUser, int(user_id))
            if member_user is None or member_user.deleted_at is not None:
                continue
            member_college_id = int(member_user.college_id or college_id)
            member_department_id = int(member_user.department_id or member_college_id)
            for form_id in form_ids:
                form = await session.get(ArchiveForm, int(form_id))
                if form is None or form.category_id is None:
                    raise bad_request(
                        f"表 {form_id} 不存在或未绑定栏目", ErrorCode.INVALID_PARAMETER
                    )
                existing_item = await session.scalar(
                    select(MaintenanceItem.id)
                    .where(
                        MaintenanceItem.archive_id == archive_id_final,
                        MaintenanceItem.user_id == int(user_id),
                        MaintenanceItem.form_id == int(form_id),
                        MaintenanceItem.status != "cancelled",
                    )
                    .limit(1)
                )
                if existing_item is not None:
                    continue
                # 2026-10-05 修复：配置行**逐项目新建**，绝不复用别的项目的配置行。
                # 旧实现按 (user_id, form_id) 找历史配置行，item_create 的
                # 「一个配置行只能有一条维护项」会直接返回**别的项目**的维护项，
                # 新项目因此拿不到带表维护项 → 退化成「仅附件」且不进「我维护的档案」。
                assignment = await repo.assignment_create(
                    session,
                    department_task_id=None,
                    source_type="DEPARTMENT_CONFIG",
                    source_reason="项目档案下发（逐项目配置行）",
                    user_id=int(user_id),
                    form_id=int(form_id),
                    form_version_id=None,
                    entry_id=None,
                    year=year or dt.date.today().year,
                    term=int(getattr(payload, "term", 0) or 0),
                    copies=1,
                    required=False,
                    deadline=deadline,
                    effective_from=None,
                    effective_to=None,
                    status="active",
                    created_by=int(principal.user_id),
                    remark=getattr(payload, "description", None),
                )
                await session.flush()
                await repo.item_create(
                    session,
                    assignment_id=int(assignment.id),
                    form_id=int(form_id),
                    form_version_id=None,
                    entry_id=None,
                    user_id=int(user_id),
                    college_id=member_college_id,
                    department_id=member_department_id,
                    year=year or dt.date.today().year,
                    term=int(getattr(payload, "term", 0) or 0),
                    status="pending",
                    source_type="DEPARTMENT_CONFIG",
                    deadline=deadline,
                    archive_id=archive_id_final,
                )
                await session.flush()
            member = await session.scalar(
                select(ArchiveMember).where(
                    ArchiveMember.archive_id == archive_id_final,
                    ArchiveMember.user_id == int(user_id),
                )
            )
            if member is not None:
                member.assigned_scope = cast(Any, form_scope)
            await session.flush()

    # 2026-10-05：教研室自建项目必须让每个成员都“接到”项目。
    # 负责人已有表单维护项时跳过；协作人/仅附件成员补一条无表维护项。
    standard_department_id = int(department_ids[0]) if department_ids else int(college_id)
    for uid in visibility_member_ids:
        member_user = await session.get(SysUser, uid)
        if member_user is None or member_user.deleted_at is not None:
            continue
        await _ensure_project_member_visibility_item(
            session,
            archive_id=archive_id_final,
            user=member_user,
            year=year or dt.date.today().year,
            term=int(getattr(payload, "term", 0) or 0),
            deadline=deadline,
            created_by=int(principal.user_id),
            fallback_college_id=int(college_id),
            fallback_department_id=standard_department_id,
        )

    owner_count = int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveMember)
            .where(
                ArchiveMember.archive_id == created.archive_id,
                ArchiveMember.role == "OWNER",
            )
        )
        or 0
    )
    if owner_count > 1:  # 双保险：一个项目档案只允许一个负责人（Phase 50：协作人不再计入）
        raise bad_request("一个项目档案只能有一个负责人", ErrorCode.INVALID_PARAMETER)
    member_count = int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveMember)
            .where(ArchiveMember.archive_id == created.archive_id)
        )
        or 0
    )
    if department_ids and archive is not None:
        from app.services import notification_service

        await notification_service.notify_project_dispatched(
            session,
            archive=archive,
            department_ids=department_ids,
            owner_user_id=owner_id,
            actor_id=int(principal.user_id),
            dispatched_at=dt.datetime.now(tz=dt.UTC),
        )
    return {
        "batch_id": int(batch.id),
        "archive_id": int(created.archive_id),
        "owner_user_id": owner_id,
        "member_count": member_count,
    }


# --------------------------------------------------------------------------
# Phase 50：项目档案页面整改（详情 / 编辑与变更人员 / 撤销）
# --------------------------------------------------------------------------

# 编辑 / 变更人员被禁止的档案状态（已提交审核中只能走审核退回；终态不可再改）
_PROJECT_EDIT_BLOCKED_STATUSES = ("submitted", "reviewing", "archived", "void")


async def _load_project_for_admin(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> tuple[Archive, TaskBatch | None]:
    """取项目档案并做**管理端组织范围**强制校验（不通过一律 403）。"""
    archive = await session.get(Archive, int(archive_id))
    if archive is None or archive.deleted_at is not None:
        raise not_found("项目档案不存在")
    if archive.archive_type != ArchiveType.PROJECT:
        raise bad_request("该档案不是项目档案", ErrorCode.INVALID_PARAMETER)
    batch = await _project_admin_batch(session, principal=principal, archive=archive)
    _assert_project_admin(principal, archive=archive, batch=batch)
    return archive, batch


async def get_project_detail(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> dict[str, Any]:
    """项目档案详情（方案 §7）：列表行字段 + 全量成员维护状态（管理端）。"""
    archive, batch = await _load_project_for_admin(
        session, principal=principal, archive_id=archive_id
    )
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    user_ids = {int(m.user_id) for m in members}
    if archive.responsible_user_id:
        user_ids.add(int(archive.responsible_user_id))
    if batch is not None and batch.created_by:
        user_ids.add(int(batch.created_by))
    user_names = {
        int(u.id): u.real_name
        for u in (
            await session.scalars(select(SysUser).where(SysUser.id.in_(user_ids or [0])))
        ).all()
    }
    owner_member = next((m for m in members if m.role == "OWNER"), None)
    owner_user_id = int(owner_member.user_id) if owner_member is not None else None
    has_owner = owner_member is not None
    config_locked = await _batch_created_by_college(session, batch)
    detail_members = await list_project_members(
        session, principal=principal, archive_id=int(archive.id)
    )
    return {
        "archive_id": int(archive.id),
        "project_id": int(archive.project_id or 0),
        "title": archive.name,
        "archive_no": archive.archive_no,
        "year": int(archive.year),
        "term": int(batch.term) if batch is not None else 0,
        "status": _status_text(archive.status),
        "archive_mode": _mode_or_default(getattr(archive, "archive_mode", None)),
        "category_id": int(archive.category_id or 0) or None,
        "config_locked": config_locked,
        "form_ids": [int(f) for f in (batch.form_ids or [])] if batch is not None else [],
        "selected_form_ids": await _selected_form_ids(session, int(archive.id)),
        "deadline": str(batch.deadline) if batch is not None and batch.deadline else None,
        "owner_user_id": owner_user_id,
        "owner_name": user_names.get(owner_user_id) if owner_user_id else None,
        "config_status": str(getattr(archive, "config_status", None) or "pending_config"),
        "member_count": len(members),
        "ready_count": sum(1 for m in members if m.status == "ready"),
        "done_count": sum(1 for m in members if m.status == "archived"),
        "created_by": int(batch.created_by) if batch is not None and batch.created_by else None,
        "creator_name": (
            user_names.get(int(batch.created_by))
            if batch is not None and batch.created_by
            else None
        ),
        "description": archive.description,
        "config_remark": await _project_config_remark(session, int(archive.id)),
        "project_status": _project_status(archive.status, has_owner=has_owner),
        "members": detail_members,
    }


async def _project_audit(
    session: AsyncSession,
    principal: Principal,
    *,
    archive: Archive,
    action: str,
    detail: dict[str, Any],
    meta: dict[str, Any],
) -> None:
    """项目档案管理动作的审计流水（撤销 / 编辑 / 变更人员，方案 §5-6）。"""
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=_MAINTENANCE_MODULE,
        operation_type=OperationType.UPDATE,
        target_type="archive",
        target_id=int(archive.id),
        target_name=archive.name or f"项目档案#{archive.id}",
        detail={"action": action, **detail},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


def _project_notice_rows(
    *,
    user_ids: list[int],
    title: str,
    message: str,
    archive_id: int,
) -> list[dict[str, Any]]:
    """给项目成员发同一条通知（每人一行，dedup_key 带时间戳避免误去重）。"""
    return _maintenance_notice_rows(
        user_ids=user_ids,
        notice_type=NotificationType.MANUAL_REMIND,
        title=title,
        message=message,
        ref_id=None,
        dedup_key=(
            f"project:{archive_id}:{title}:{int(dt.datetime.now(tz=dt.UTC).timestamp())}"
        ),
    )


async def update_project(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """项目档案编辑 / 变更人员（方案 §5）：只允许改 人员 + 截止日期 + 说明。

    - 变更负责人：原 OWNER 降 CONTRIBUTOR（不在新协作人名单且名下无维护项则移除成员行）；
    - `keep_progress` 默认 True 保留进度；False 时原负责人**未提交**（pending）的维护项作废，
      并按原表单给新负责人重建 pending 维护项（前端必须二次确认后才允许传 False）；
    - 协作人全量替换：新名单建成员行；被移除者**名下有维护记录则保留成员行**（审计留痕）；
    - 全程写审计 + 通知原/新负责人与受影响协作人；组织范围由 `_load_project_for_admin` 强制。
    """
    archive, batch = await _load_project_for_admin(
        session, principal=principal, archive_id=archive_id
    )
    if archive.status in _PROJECT_EDIT_BLOCKED_STATUSES:
        raise bad_request(
            "已提交审核中 / 已归档 / 已撤销的项目不能再编辑或变更人员"
            "（审核中的请走审核退回流程）",
            ErrorCode.INVALID_PARAMETER,
        )
    scope_kind, scope_id = _admin_scope(principal)
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    old_owner = next((m for m in members if m.role == "OWNER"), None)
    changes: dict[str, Any] = {}
    notify_user_ids: list[int] = []

    # ---- 1) 负责人变更 ----
    new_owner_id = int(old_owner.user_id) if old_owner is not None else None
    if payload.owner_user_id:
        candidate = int(payload.owner_user_id)
        user = await session.get(SysUser, candidate)
        if user is None or user.deleted_at is not None:
            raise not_found(f"教师 {candidate} 不存在")
        _assert_member_in_scope(scope_kind, scope_id, user=user, college_id=archive.college_id)
        if old_owner is None or int(old_owner.user_id) != candidate:
            if old_owner is not None:
                from_uid = int(old_owner.user_id)
                old_owner.role = "CONTRIBUTOR"
                if not payload.keep_progress:
                    # 不保留进度：原负责人未提交的维护项作废，并按原表单给新负责人重建
                    old_items = (
                        await session.scalars(
                            select(MaintenanceItem).where(
                                MaintenanceItem.archive_id == archive.id,
                                MaintenanceItem.user_id == from_uid,
                                MaintenanceItem.status == "pending",
                            )
                        )
                    ).all()
                    rebuilt = 0
                    for item in old_items:
                        item.status = "cancelled"
                        assignment = await repo.assignment_create(
                            session,
                            department_task_id=None,
                            source_type="DEPARTMENT_CONFIG",
                            source_reason="项目档案变更人员（不保留进度）",
                            user_id=candidate,
                            form_id=item.form_id,
                            form_version_id=None,
                            entry_id=item.entry_id,
                            year=item.year,
                            term=item.term,
                            copies=1,
                            required=True,
                            deadline=item.deadline,
                            effective_from=None,
                            effective_to=None,
                            status="active",
                            created_by=principal.user_id,
                        )
                        await session.flush()
                        await repo.item_create(
                            session,
                            assignment_id=assignment.id,
                            form_id=item.form_id,
                            form_version_id=None,
                            entry_id=item.entry_id,
                            user_id=candidate,
                            college_id=item.college_id,
                            department_id=item.department_id,
                            year=item.year,
                            term=item.term,
                            status="pending",
                            source_type="DEPARTMENT_CONFIG",
                            deadline=item.deadline,
                            archive_id=int(archive.id),
                        )
                        rebuilt += 1
                    changes["rebuilt_items"] = rebuilt
                changes["owner"] = {"from": from_uid, "to": candidate}
                notify_user_ids += [from_uid, candidate]
            else:
                changes["owner"] = {"from": None, "to": candidate}
                notify_user_ids.append(candidate)
            new_owner_id = candidate
            # 新负责人成员行：已有则升 OWNER，没有则新建
            new_member = next(
                (m for m in members if int(m.user_id) == candidate), None
            )
            if new_member is None:
                new_member = ArchiveMember(
                    archive_id=int(archive.id),
                    user_id=candidate,
                    role="OWNER",
                    status="pending",
                    assigned_scope=[],
                )
                session.add(new_member)
            else:
                new_member.role = "OWNER"
            # 全局单 OWNER 双保险
            for other in members:
                if other.role == "OWNER" and int(other.user_id) != candidate:
                    other.role = "CONTRIBUTOR"
            if archive.responsible_user_id:
                archive.responsible_user_id = candidate
            await session.flush()
            members = (
                await session.scalars(
                    select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
                )
            ).all()

    # ---- 2) 协作人调整（全量替换语义） ----
    if payload.contributor_ids is not None:
        desired = {int(u) for u in payload.contributor_ids}
        desired.discard(int(new_owner_id or 0))
        existing_user_ids = {int(m.user_id) for m in members}
        added: list[int] = []
        removed: list[int] = []
        kept: list[int] = []
        for member in list(members):
            if member.role != "CONTRIBUTOR":
                continue
            if int(member.user_id) in desired:
                continue
            has_records = (
                await session.scalar(
                    select(MaintenanceItem.id).where(
                        MaintenanceItem.archive_id == archive.id,
                        MaintenanceItem.user_id == member.user_id,
                        MaintenanceItem.status != "cancelled",
                    )
                )
            )
            if has_records is None:
                await session.delete(member)
                removed.append(int(member.user_id))
            else:
                kept.append(int(member.user_id))  # 有维护记录：保留成员行，审计留痕
        for uid in sorted(desired - existing_user_ids):
            user = await session.get(SysUser, uid)
            if user is None or user.deleted_at is not None:
                raise not_found(f"教师 {uid} 不存在")
            _assert_member_in_scope(
                scope_kind, scope_id, user=user, college_id=archive.college_id
            )
            session.add(
                ArchiveMember(
                    archive_id=int(archive.id),
                    user_id=uid,
                    role="CONTRIBUTOR",
                    status="pending",
                    assigned_scope=[],
                )
            )
            added.append(uid)
        if added or removed or kept:
            changes["contributors"] = {"added": added, "removed": removed, "kept": kept}
            notify_user_ids += added + removed
        await session.flush()

    # ---- 3) 截止日期（挂在 task_batch 上；同步未提交维护项） ----
    if batch is not None:
        old_deadline = batch.deadline
        if payload.clear_deadline:
            batch.deadline = None
        elif payload.deadline is not None:
            batch.deadline = payload.deadline
        if batch.deadline != old_deadline:
            changes["deadline"] = (
                str(batch.deadline) if batch.deadline else None
            )
            if batch.deadline is not None:
                pending_items = (
                    await session.scalars(
                        select(MaintenanceItem).where(
                            MaintenanceItem.archive_id == archive.id,
                            MaintenanceItem.status == "pending",
                        )
                    )
                ).all()
                for item in pending_items:
                    item.deadline = batch.deadline
                notify_user_ids += [int(m.user_id) for m in members]

    # ---- 4) 说明 ----
    if payload.description is not None and payload.description != archive.description:
        archive.description = payload.description
        changes["description"] = True

    await session.flush()

    if changes:
        await _project_audit(
            session,
            principal,
            archive=archive,
            action="update",
            detail={
                **changes,
                "keep_progress": bool(payload.keep_progress),
                "reason": payload.reason,
            },
            meta=meta,
        )
        unique_notify = list(dict.fromkeys(int(u) for u in notify_user_ids))
        await _notify_users(
            session,
            _project_notice_rows(
                user_ids=unique_notify,
                title="项目档案已更新",
                message=f"项目「{archive.name}」的人员 / 截止 / 说明已被管理员调整，请查看最新安排。",
                archive_id=int(archive.id),
            ),
        )
    has_owner_now = any(
        m.role == "OWNER"
        for m in (
            await session.scalars(
                select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
            )
        ).all()
    )
    return {
        "archive_id": int(archive.id),
        "project_status": _project_status(archive.status, has_owner=has_owner_now),
        "changes": changes,
    }


async def _hard_delete_project_record(
    session: AsyncSession, *, principal: Principal, archive: Archive, meta: dict[str, Any]
) -> dict[str, Any]:
    """**永久删除**项目记录（不可恢复）。

    档案/版本/文件走 archive_service.purge_archive（allow_admin_scope：已由
    `_load_project_for_admin` 做过组织范围校验），残留的项目壳（维护项/配置行/
    批次/部门任务）在这里清掉。
    """
    from app.services import archive_service

    items = (
        await session.scalars(
            select(MaintenanceItem).where(MaintenanceItem.archive_id == archive.id)
        )
    ).all()
    item_ids = [int(i.id) for i in items]
    asg_ids = {int(i.assignment_id) for i in items if i.assignment_id}
    batch_id = int(archive.project_id or 0)
    name = str(archive.name)
    await archive_service.purge_archive(
        session,
        principal=principal,
        archive_id=int(archive.id),
        meta=meta,
        allow_admin_scope=True,
    )
    for iid in item_ids:
        item = await session.get(MaintenanceItem, iid)
        if item is not None:
            await session.delete(item)
    await session.flush()
    for aid in asg_ids:
        assignment = await session.get(MaintenanceAssignment, aid)
        if assignment is not None:
            await session.delete(assignment)
    await session.flush()
    if batch_id:
        for task in (
            await session.scalars(
                select(DepartmentTask).where(DepartmentTask.batch_id == batch_id)
            )
        ).all():
            await session.delete(task)
        await session.flush()
        batch = await session.get(TaskBatch, batch_id)
        if batch is not None:
            await session.delete(batch)
    await session.flush()
    return {"archive_id": int(archive.id), "name": name, "deleted": True}


async def delete_project_record(
    session: AsyncSession, *, principal: Principal, archive_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """手动删除**已归档 / 已撤销**的项目记录（永久删除，不可恢复）。"""
    archive, _batch = await _load_project_for_admin(
        session, principal=principal, archive_id=archive_id
    )
    current = str(getattr(archive, "status", ""))
    if current not in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
        raise bad_request(
            "只允许删除「已归档 / 已撤销」的项目记录", ErrorCode.INVALID_PARAMETER
        )
    await _project_audit(
        session,
        principal,
        archive=archive,
        action="delete_record",
        detail={"status": current, "hard_delete": True},
        meta=meta,
    )
    return await _hard_delete_project_record(
        session, principal=principal, archive=archive, meta=meta
    )


async def revoke_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    reason: str,
    meta: dict[str, Any],
    allow_config_admin: bool = False,
) -> dict[str, Any]:
    """管理员配置页撤销入口；档案页 / 教师自助页一律拒绝。

    `allow_config_admin=True` 只由维护配置 / 项目配置的服务层调用方传入。
    该标志不是权限本身，仍需校验配置管理权限码与默认组织范围。
    """
    from app.services import archive_service

    clean_reason = reason.strip()
    if not clean_reason:
        raise bad_request("请填写撤销原因", ErrorCode.INVALID_PARAMETER)

    archive = await session.get(Archive, int(archive_id))
    if archive is None or getattr(archive, "deleted_at", None) is not None:
        raise not_found("档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    status = str(getattr(archive.status, "value", archive.status))
    if status not in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)) or getattr(
        archive, "review_kind", None
    ):
        ctx = await archive_service._context_for(session, principal, archive)  # noqa: SLF001
        blocked = archive_service.revoke_blocked_reason(principal, archive, ctx)
        raise bad_request(blocked or "当前状态不能撤销", ErrorCode.INVALID_PARAMETER)
    if not allow_config_admin:
        raise forbidden(
            "撤销只能在维护配置中由管理员操作",
            ErrorCode.PERMISSION_DENIED,
        )
    config_permissions = {
        "maintenance:configure",
        "maintenance:override",
        "maintenance:project:dispatch",
        "maintenance:project:config",
    }
    if not principal.is_super and not (config_permissions & set(principal.permissions)):
        raise forbidden(
            "撤销只能在维护配置中由管理员操作",
            ErrorCode.PERMISSION_DENIED,
        )
    ctx = await archive_service._context_for(session, principal, archive)  # noqa: SLF001
    if not principal.is_super and not archive_service._in_default_org_range(  # noqa: SLF001
        principal, ctx
    ):
        raise forbidden("只能撤销管理范围内的档案", ErrorCode.DATA_SCOPE_DENIED)

    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.MAINTENANCE):
        return await revoke_maintenance_archive_core(
            session,
            principal=principal,
            archive=archive,
            reason=clean_reason,
            meta=meta,
            source="config",
        )
    # 项目档案可共享，撤销配置/档案不能物理删除；保持只读 void。
    return await _apply_archive_revocation(
        session,
        principal=principal,
        archive=archive,
        reason=clean_reason,
        meta=meta,
        source="config",
    )


async def cancel_project(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
    reason: str | None = None,
) -> dict[str, Any]:
    """撤销项目档案：唯一业务语义是状态改为只读 void，记录、材料与审计全保留。"""
    reason_text = (reason or "").strip()
    if not reason_text:
        raise bad_request("请填写撤销原因", ErrorCode.INVALID_PARAMETER)
    return await revoke_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        reason=reason_text,
        meta=meta,
        allow_config_admin=True,
    )


async def _sync_member_scope(
    session: AsyncSession, *, archive_id: int, member: ArchiveMember
) -> None:
    """按该成员在本档案下的**未取消维护项**重建 `assigned_scope`（表维度）。

    2026-10-05 修复：改派（keep_progress）只搬了维护项/配置行，没同步
    `archive_member.assigned_scope`，导致新负责人成员视图 items=0、旧负责人仍留旧表；
    reset 也会留下不一致的 scope。统一按实际维护项重算。
    """
    rows = (
        await session.scalars(
            select(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == int(archive_id),
                MaintenanceItem.user_id == int(member.user_id),
                MaintenanceItem.status != "cancelled",
                MaintenanceItem.form_id.is_not(None),
            )
            .order_by(MaintenanceItem.id)
        )
    ).all()
    member.assigned_scope = cast(
        Any,
        [
            {"form_id": int(i.form_id), "entry_id": i.entry_id}
            for i in rows
            if i.form_id is not None
        ],
    )


async def reassign_project_owner(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """项目档案改派负责人（Phase 51，与维护配置改派同口径的**两种显式模式**）。

    - `mode=reset` 重新指派：原负责人进度**不保留**——名下未终态维护项 `cancelled`（记录保留），
      按原表单给新负责人重建 `pending` 维护项，新负责人从 pending 开始；
    - `mode=keep_progress` 保留改派：维护项 / 配置直接**换到新负责人名下**，
      已完成的进度与内容原样保留，由新负责人继续维护。

    两种模式都：组织范围强制（新负责人须在范围内）+ 写审计（mode/from/to/reason）+ 通知新旧负责人；
    全局单 OWNER 双保险；已提交审核中 / 已归档 / 已撤销的项目不允许改派。
    """
    archive, _batch = await _load_project_for_admin(
        session, principal=principal, archive_id=archive_id
    )
    if archive.status in _PROJECT_EDIT_BLOCKED_STATUSES:
        raise bad_request(
            "已提交审核中 / 已归档 / 已撤销的项目不能改派（审核中的请走审核退回流程）",
            ErrorCode.INVALID_PARAMETER,
        )
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    old_owner = next((m for m in members if m.role == "OWNER"), None)
    if old_owner is None:
        raise bad_request(
            "该项目尚未指定负责人（待配置），请先在「项目配置」里指定",
            ErrorCode.INVALID_PARAMETER,
        )
    from_user_id = int(old_owner.user_id)
    to_user_id = int(payload.user_id)
    if to_user_id == from_user_id:
        raise bad_request("新负责人与当前负责人相同", ErrorCode.INVALID_PARAMETER)
    new_user = await session.get(SysUser, to_user_id)
    if new_user is None or new_user.deleted_at is not None:
        raise not_found(f"教师 {to_user_id} 不存在")
    scope_kind, scope_id = _admin_scope(principal)
    _assert_member_in_scope(scope_kind, scope_id, user=new_user, college_id=archive.college_id)

    mode = str(payload.mode)
    old_items = (
        await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.user_id == from_user_id,
                MaintenanceItem.status.notin_(("archived", "cancelled")),
            )
        )
    ).all()

    touched = 0
    if mode == "reset":
        # 重新指派：原负责人未终态维护项作废（记录保留），按原表单给新负责人重建 pending
        for item in old_items:
            item.status = "cancelled"
            if item.form_id is None:
                created = await _ensure_project_member_visibility_item(
                    session,
                    archive_id=int(archive.id),
                    user=new_user,
                    year=item.year,
                    term=item.term,
                    deadline=item.deadline,
                    created_by=int(principal.user_id),
                    fallback_college_id=int(new_user.college_id or archive.college_id or 0),
                    fallback_department_id=int(
                        new_user.department_id
                        or archive.department_id
                        or archive.college_id
                        or 0
                    ),
                    remark=item.remark,
                    remark_provided=item.remark is not None,
                )
                if created:
                    touched += 1
                continue
            # 2026-10-05 修复：新负责人可能本来就是这个项目的协作人、已有同表项，
            # 重新指派不能再建第二条（否则同一档案+同人+同表出现重复维护项）。
            existing_new_item = await session.scalar(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == archive.id,
                    MaintenanceItem.user_id == to_user_id,
                    MaintenanceItem.form_id == item.form_id,
                    MaintenanceItem.status != "cancelled",
                )
                .order_by(MaintenanceItem.id)
                .limit(1)
            )
            if existing_new_item is not None:
                existing_new_item.status = "pending"
                existing_new_item.submitted_at = None
                existing_new_item.reject_reason = None
                touched += 1
                continue
            assignment = await repo.assignment_create(
                session,
                department_task_id=None,
                source_type="DEPARTMENT_CONFIG",
                source_reason="项目档案改派（重新指派）",
                user_id=to_user_id,
                form_id=item.form_id,
                form_version_id=None,
                entry_id=item.entry_id,
                year=item.year,
                term=item.term,
                copies=1,
                required=True,
                deadline=item.deadline,
                effective_from=None,
                effective_to=None,
                status="active",
                created_by=principal.user_id,
                remark=item.remark,
            )
            await session.flush()
            await repo.item_create(
                session,
                assignment_id=assignment.id,
                form_id=item.form_id,
                form_version_id=None,
                entry_id=item.entry_id,
                user_id=to_user_id,
                college_id=item.college_id,
                department_id=item.department_id,
                year=item.year,
                term=item.term,
                status="pending",
                source_type="DEPARTMENT_CONFIG",
                deadline=item.deadline,
                remark=item.remark,
                archive_id=int(archive.id),
            )
            touched += 1
    else:
        # 保留改派：维护项 / 配置直接换人，进度与内容原样保留
        for item in old_items:
            item.user_id = to_user_id
            if item.assignment_id:
                old_assignment = await repo.assignment_get(session, int(item.assignment_id))
                if old_assignment is not None:
                    old_assignment.user_id = to_user_id
            touched += 1
    await session.flush()

    # 成员角色：原负责人降 CONTRIBUTOR（名下无维护记录则移除成员行），新负责人升 OWNER
    old_owner.role = "CONTRIBUTOR"
    old_owner_removed = False
    if mode == "reset" and not any(
        int(i.user_id) == from_user_id
        for i in (
            await session.scalars(
                select(MaintenanceItem).where(
                    MaintenanceItem.archive_id == archive.id,
                    MaintenanceItem.user_id == from_user_id,
                    MaintenanceItem.status != "cancelled",
                )
            )
        ).all()
    ):
        await session.delete(old_owner)
        old_owner_removed = True
    new_member = next((m for m in members if int(m.user_id) == to_user_id), None)
    if new_member is None:
        new_member = ArchiveMember(
            archive_id=int(archive.id),
            user_id=to_user_id,
            role="OWNER",
            status="pending",
            assigned_scope=[],
        )
        session.add(new_member)
    else:
        new_member.role = "OWNER"
    for other in members:
        if other.role == "OWNER" and int(other.user_id) != to_user_id:
            other.role = "CONTRIBUTOR"
    archive.responsible_user_id = to_user_id
    await session.flush()

    # 2026-10-05 修复：按实际维护项重建双方 assigned_scope（keep_progress 不同步的老问题）
    if not old_owner_removed:
        await _sync_member_scope(session, archive_id=int(archive.id), member=old_owner)
    await _sync_member_scope(session, archive_id=int(archive.id), member=new_member)
    await session.flush()

    await _project_audit(
        session,
        principal,
        archive=archive,
        action="reassign",
        detail={
            "mode": mode,
            "from": from_user_id,
            "to": to_user_id,
            "reason": payload.reason,
            "items_touched": touched,
        },
        meta=meta,
    )
    await _notify_users(
        session,
        _project_notice_rows(
            user_ids=[from_user_id, to_user_id],
            title="项目档案负责人已变更",
            message=(
                f"项目「{archive.name}」的负责人已由管理员改派"
                f"（{'保留进度' if mode == 'keep_progress' else '重新指派'}），请查看最新安排。"
            ),
            archive_id=int(archive.id),
        ),
    )
    return {
        "archive_id": int(archive.id),
        "mode": mode,
        "from_user_id": from_user_id,
        "to_user_id": to_user_id,
        "items_touched": touched,
    }


def _normalize_form_items(payload: Any, *, owner_id: int) -> list[dict[str, Any]]:
    """把项目配置的两种选表载荷**归一化为逐表逐人** `[{form_id,user_id,entry_id,required,copies}]`。

    - 新口径 `form_items`：逐条 `{form_id, user_id, ...}` 原样采用；
    - 旧口径 `form_ids × user_ids`：展开为笛卡尔（全员全表），并**并入负责人**（旧行为：负责人天然在本项目里）；
    - 二者都空 → 返回 `[]`（仅 `ATTACHMENT_ONLY` 合法，由调用方校验）。
    """
    items = getattr(payload, "form_items", None) or []
    if items:
        return [
            {
                "form_id": int(getattr(it, "form_id")),
                "user_id": int(getattr(it, "user_id")),
                "entry_id": getattr(it, "entry_id", None),
                "required": getattr(it, "required", None),
                "copies": getattr(it, "copies", None),
            }
            for it in items
        ]
    form_ids = [int(f) for f in (getattr(payload, "form_ids", None) or [])]
    user_ids = [int(u) for u in (getattr(payload, "user_ids", None) or [])]
    if not form_ids or not user_ids:
        return []
    if owner_id not in user_ids:
        user_ids.append(owner_id)  # 负责人天然在本项目里，避免其没有维护项可交
    entry_id = getattr(payload, "entry_id", None)
    return [
        {"form_id": form_id, "user_id": user_id, "entry_id": entry_id, "required": None, "copies": None}
        for form_id in form_ids
        for user_id in user_ids
    ]


# --------------------------------------------------------------------------
# Phase 69：项目档案「字段级配置」—— 字段来源（sources）与字段能力（capabilities）
#
# 定稿口径（docs/phase69-project-dispatch-field-config.md）：
#   学院设置了的，教研室不能覆盖；学院没设置的，教研室可以补。
# 真源落在 `archive.config_json`：
#   {"values": {...}, "sources": {字段: {"source": ..., "by": ..., "at": ...}}}
# 只记**有锁定语义**的 6 个字段；`form_items` / `member_ids` 是教研室专属、永不锁。
# --------------------------------------------------------------------------

#: 有锁定语义、需要记来源的字段
CONFIG_TRACKED_FIELDS: tuple[str, ...] = (
    "archive_mode",
    "category_id",
    "form_ids",
    "deadline",
    "owner_user_id",
    "remark",
)
#: 产生锁定的来源：这些来源写过的字段，非特权角色不能再改。
#: `DEPARTMENT` / `SYSTEM` **不锁**（`SYSTEM` = 系统兜底值，视为「未配置」）。
CONFIG_LOCKING_SOURCES = frozenset({"COLLEGE", "ADMIN", "OVERRIDE"})
CONFIG_STATUSES: tuple[str, ...] = ("pending_config", "configuring", "configured")


def _config_payload(archive: Archive) -> dict[str, Any]:
    raw = getattr(archive, "config_json", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _config_sources(archive: Archive) -> dict[str, Any]:
    sources = _config_payload(archive).get("sources")
    return dict(sources) if isinstance(sources, dict) else {}


def config_field_source(archive: Archive, field: str) -> str | None:
    """取某字段的来源（`COLLEGE` / `DEPARTMENT` / `ADMIN` / `OVERRIDE` / `SYSTEM` / None）。"""
    entry = _config_sources(archive).get(field)
    if isinstance(entry, dict):
        return str(entry.get("source") or "") or None
    return None


def _write_config_sources(
    archive: Archive,
    *,
    updates: dict[str, Any],
    source: str,
    by: int,
) -> None:
    """写字段来源。

    - **只处理调用方显式传入的字段**（未传入的字段来源原样保留），否则教研室保存一次
      就会把学院锁定的 `owner_user_id` 来源冲掉；
    - 显式传**空值**（清空配置）→ 一并撤掉来源，免得空值还锁着；
    - 已锁定字段不会被 `DEPARTMENT` 覆盖（调用方应已先 403）。
    """
    payload = _config_payload(archive)
    sources = _config_sources(archive)
    stamp = dt.datetime.now(tz=dt.UTC).isoformat()
    for field, value in updates.items():
        if field not in CONFIG_TRACKED_FIELDS:
            continue
        if value in (None, "", [], {}):
            sources.pop(field, None)
            continue
        current = sources.get(field)
        if (
            isinstance(current, dict)
            and str(current.get("source") or "") in CONFIG_LOCKING_SOURCES
            and source == "DEPARTMENT"
        ):
            continue
        sources[field] = {"source": source, "by": int(by), "at": stamp}
    payload["sources"] = sources
    # JSONB 不做原地变更追踪 —— 必须换一个新对象才会被标脏
    archive.config_json = payload


def config_source_for_principal(principal: Principal) -> str:
    """按操作者身份判定写入来源（Phase 90 §2.6.2：与 `_can_override_config` **同源**）。

    - 超管 / 学院（`maintenance:project:dispatch`）→ `ADMIN`（**锁定**来源）；
    - 其余（教研 `maintenance:project:config` / `maintenance:override`，及教师）→ `DEPARTMENT`
      （**不锁**）。

    2026-10-07 变更：**移除 `maintenance:override` 的「管理员来源」判定**。它同时发给了
    学院管理员与教研室管理员，若仍算 `ADMIN`，教研**自己写的**字段会被记成锁定来源 →
    首次保存即自锁（能力位 false + 二次修改 403）。这与本模块既有的两处口径本来就是
    一致的（上面「学院下发」段落的注释 + `_write_config_sources` 的 `DEPARTMENT` 不覆盖
    分支），此前是**实现与注释反向**。
    """
    if principal.is_super or "maintenance:project:dispatch" in set(principal.permissions):
        return "ADMIN"
    return "DEPARTMENT"


def _can_override_config(principal: Principal) -> bool:
    """谁能覆盖**学院锁定的配置字段** —— 只认学院与超管（Phase 90 §2.6.1）。

    2026-10-07：**移除 `maintenance:override`**。该校验的本意是「教研室可越权处理
    **本室维护项**」（那条链在 `can_administer_maintenance`，不受本函数影响），而
    「推翻学院已下发的项目配置」是另一件事；两者共用一个位，正是「学院锁了、教研照样
    能改」的根因（`docs/phase86-override-vs-college-lock.md`）。
    """
    return bool(
        principal.is_super
        or "maintenance:project:dispatch" in set(principal.permissions)
    )


def _assert_field_writable(
    archive: Archive, principal: Principal, *, field: str, label: str
) -> None:
    """字段级锁定闸门（方案 §5.2）：已锁定的字段被非特权角色修改 → **403**。"""
    if _can_override_config(principal):
        return
    if config_field_source(archive, field) in CONFIG_LOCKING_SOURCES:
        raise forbidden(f"{label}已由学院设置，不能修改", ErrorCode.FORBIDDEN)


# --------------------------------------------------------------------------
# Phase 80：字段级锁定的**触发条件**（纯函数，便于直测）
#
# 旧口径把「是否需要过闸门」写成 `A and B and C` 的合取，其中若干项依赖**业务对象是否存在**
# （`current_owner_member is not None` / `project_batch is not None`）——
# 对象还没建出来时整项为假 → **闸门根本不进**（「该锁没锁」的真因）。
# 现在统一为「**值是否变**」：变化即过闸门，闸门本体再按**字段来源**决定放行 / 403。
# --------------------------------------------------------------------------


def _owner_value_changed(*, current_owner_user_id: int | None, requested_owner_id: int) -> bool:
    """负责人取值是否变化（Phase 80）。

    `current_owner_user_id is None` 表示**还没有 OWNER 成员行** —— 旧口径在这里漏判，
    让「首次指定负责人」整个绕过闸门；现在按「变化」处理，交闸门按来源判定。
    """
    if current_owner_user_id is None:
        return True
    return int(requested_owner_id) != int(current_owner_user_id)


def _deadline_value_changed(
    *, requested_deadline: Any, batch_exists: bool, batch_deadline: Any
) -> bool:
    """截止日期取值是否变化（Phase 80）。

    `batch_exists=False`（`archive.project_id` 为空 / 批次不存在）时**视为变化**：
    旧口径要求 `project_batch is not None` 才进闸门，batch 缺失即静默失效。
    """
    if requested_deadline is None:
        return False
    return (not batch_exists) or requested_deadline != batch_deadline


def _project_deadline_needs_write_back(
    *, project_batch: Any, requested_deadline: Any
) -> bool:
    """配置里显式提交的截止日期与批次现值不同 → 需要落库（Phase 90 §2.10-B）。

    刻意**不同于**闸门判据 `_deadline_value_changed`：后者在「批次缺失」时也算「变化」
    （防的是「学院锁静默失效」）；本判据只问「**有没有可写对象、且值真的变了**」——
    没有批次就没有可写对象（`archive.project_id` 为空仅见于旧数据）。
    """
    if project_batch is None or requested_deadline is None:
        return False
    return requested_deadline != getattr(project_batch, "deadline", None)


def _form_scope_needs_gate(
    *, locked_form_ids: list[int], requested_form_ids: set[int], sent_form_ids: list[int]
) -> bool:
    """表格范围是否需要过闸门（Phase 80）。

    - 有学院固定表（`locked_form_ids` 非空）→ 请求值与之**不同**才需要（原来如此）；
    - **没有**固定表（batch 缺失 / `form_ids` 为空）→ 只要调用方**显式带了表格范围**
      （`sent_form_ids`）就需要 —— 这正是旧口径 `if locked_form_ids:` 的直接漏锁点。

    刻意**不把 `form_items` 算进来**：逐表逐人分配是教研室专属，不属于「表格范围」变更。
    """
    if locked_form_ids:
        return bool(requested_form_ids) and requested_form_ids != set(locked_form_ids)
    return bool(sent_form_ids)


async def project_config_capabilities(
    session: AsyncSession, *, principal: Principal, archive: Archive
) -> dict[str, bool]:
    """字段级能力（方案 §6.1）。前端**只按这些位**决定显隐，不再拼角色 / 拼锁。

    两道闸门：
    1. **流程闸门**：已提交 / 审核中 / 已归档 → 普通角色一律不可配置（方案 §9）；
    2. **来源闸门**：字段来源 ∈ {`COLLEGE`,`ADMIN`,`OVERRIDE`} → 非特权角色不可改。
       `SYSTEM`（系统兜底 deadline）视为「未配置」，**可以补**。
    """
    del session  # 能力位只依赖档案与身份，不需要查库
    privileged = _can_override_config(principal)
    _fields = (
        "can_edit_mode",
        "can_edit_category",
        "can_edit_form_scope",
        "can_edit_form_assignment",
        "can_edit_owner",
        "can_edit_members",
        "can_edit_deadline",
        "can_edit_remark",
    )
    if str(archive.status) in ("submitted", "reviewing", "archived") and not privileged:
        return {field: False for field in _fields}
    can_write = bool(privileged or {"maintenance:project:config"} & set(principal.permissions))

    def _editable(field: str) -> bool:
        if not can_write:
            return False
        if privileged:
            return True
        return config_field_source(archive, field) not in CONFIG_LOCKING_SOURCES

    return {
        "can_edit_mode": _editable("archive_mode"),
        "can_edit_category": _editable("category_id"),
        "can_edit_form_scope": _editable("form_ids"),
        # 逐表负责人与协作人是**教研室专属**，永不锁（只受写权限与流程闸门约束）
        "can_edit_form_assignment": can_write,
        "can_edit_owner": _editable("owner_user_id"),
        "can_edit_members": can_write,
        "can_edit_deadline": _editable("deadline"),
        "can_edit_remark": _editable("remark"),
    }


async def _sync_project_config_status(session: AsyncSession, *, archive: Archive) -> str:
    """按齐全度刷新 `config_status`（方案 §6.2）。

    齐全 = 模式 + 负责人 + 表格范围（`ATTACHMENT_ONLY` 允许无表）+ **非系统兜底**的截止日期。
    `SYSTEM` 来源的 deadline 不算已配置 —— 老项目多半是系统兜底，否则会被全部误判成已配置。
    """
    sources = _config_sources(archive)
    mode = str(getattr(archive, "archive_mode", "") or "")
    owner = await session.scalar(
        select(ArchiveMember.user_id).where(
            ArchiveMember.archive_id == archive.id, ArchiveMember.role == "OWNER"
        )
    )
    form_count = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == archive.id,
            MaintenanceItem.status != "cancelled",
            MaintenanceItem.form_id.is_not(None),
        )
    )
    batch = await session.get(TaskBatch, int(archive.project_id)) if archive.project_id else None
    deadline = getattr(batch, "deadline", None) if batch is not None else None
    deadline_source = str((sources.get("deadline") or {}).get("source") or "")
    complete = bool(
        mode
        and owner is not None
        and (mode == "ATTACHMENT_ONLY" or int(form_count or 0) > 0)
        and deadline is not None
        and deadline_source != "SYSTEM"
    )
    archive.config_status = "configured" if complete else "configuring"
    return str(archive.config_status)


async def get_project_config(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> dict[str, Any]:
    """`GET /maintenance/projects/{archive_id}/config`（Phase 69）。

    `form_items` / `member_ids` **实时聚合**——真源在 `maintenance_item` / `archive_member`，
    刻意不落 `config_json`（维护项可被改派 / 作废，存一份必然漂移）。
    """
    archive = await _get_project_archive(session, principal=principal, archive_id=archive_id)
    batch = await _project_admin_batch(session, principal=principal, archive=archive)
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    owner = next((m for m in members if m.role == "OWNER"), None)
    items = (
        await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.status != "cancelled",
            )
        )
    ).all()
    form_items = [
        {"form_id": int(i.form_id), "user_id": int(i.user_id)}
        for i in items
        if i.form_id is not None and i.user_id is not None
    ]
    locked_form_ids = [int(f) for f in (getattr(batch, "form_ids", None) or [])]
    form_ids = locked_form_ids or sorted(
        {int(i.form_id) for i in items if i.form_id is not None}
    )
    return {
        "archive_id": int(archive.id),
        "archive_mode": _mode_or_default(getattr(archive, "archive_mode", None)),
        "category_id": int(archive.category_id or 0) or None,
        "form_ids": form_ids,
        "form_items": form_items,
        "owner_user_id": int(owner.user_id) if owner is not None else None,
        "member_ids": [int(m.user_id) for m in members],
        "deadline": str(batch.deadline) if batch is not None and batch.deadline else None,
        "remark": await _project_config_remark(session, int(archive.id)),
        "config_status": str(getattr(archive, "config_status", None) or "pending_config"),
        "config_sources": _config_sources(archive),
        "capabilities": await project_config_capabilities(
            session, principal=principal, archive=archive
        ),
    }


async def patch_project_config(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """`PATCH /maintenance/projects/{archive_id}/config`（Phase 69）：**只更新实际提交的字段**。

    与旧 `POST` **共用同一个 service**（`configure_project`）—— 本函数只多一道
    「逐字段可写性」前置校验（锁定 → 403），随后原样委托。
    POST 因为没传的字段是默认值，天然不会触发 `configure_project` 里的差异校验，
    所以两者行为一致。
    """
    archive = await _get_project_archive(session, principal=principal, archive_id=archive_id)
    sent = set(getattr(payload, "model_fields_set", set()) or set())
    labels = {
        "archive_mode": "档案模式",
        "category_id": "档案主题",
        "form_ids": "表格范围",
        "form_items": "表格范围",
        "deadline": "截止日期",
        "owner_user_id": "项目负责人",
        "member_ids": "协作人",
        "remark": "项目说明",
    }
    for field, label in labels.items():
        if field in sent:
            tracked = "form_ids" if field == "form_items" else field
            if tracked in CONFIG_TRACKED_FIELDS:
                _assert_field_writable(archive, principal, field=tracked, label=label)
    return await configure_project(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=meta,
    )


async def configure_project(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """项目配置（Phase 47）：模式 + 负责人 + 协作人 + **逐表逐人**分配。

    - **模式三态**：`FORM_ONLY`（只能在线填表）/ `ATTACHMENT_ONLY`（只能传附件）/
      `FORM_AND_ATTACHMENT`（两者都允许）；缺省沿用档案当前值。**仅 `ATTACHMENT_ONLY`
      允许"一张表都不选"**（其余模式必须至少分配一张表）。
    - **负责人**：`payload.owner_user_id` 优先，缺省沿用现有 OWNER；本次指定的负责人**补写/提升**为 `OWNER`，
      原 OWNER 若另有其人则降为 `CONTRIBUTOR`。一个项目档案**只能有一个 OWNER**。
    - **协作人**：`payload.member_ids` → `CONTRIBUTOR`，只能维护 `assigned_scope` 里分给自己的表。
    - **逐表逐人**：`form_items[{form_id,user_id}]` 按人归组生成 `maintenance_assignment` + `maintenance_item`；
      旧口径 `form_ids × user_ids`（笛卡尔）兼容展开。
    - **幂等**：`assignment_exists(department_task_id=None, …)` 命中即**跳过**，重复保存不重复生成。
    """
    archive = await _get_project_archive(session, principal=principal, archive_id=archive_id)
    # Phase 269（2026-12-03 用户报的问题）：「撤销了项目也能正常配表、配人」——
    # 原来这里只挡 submitted / archived / rejected，**漏了 void**：
    # 撤销（`cancel_project` → `revoke_archive` → status=void）之后，
    # 教研室仍然能调 PATCH/POST config 改模式、换人、加维护项，等于撤销形同虚设。
    if archive.status in (
        ArchiveStatus.SUBMITTED,
        ArchiveStatus.ARCHIVED,
        ArchiveStatus.REJECTED,
        ArchiveStatus.VOID,
    ):
        raise bad_request(
            f"当前状态（{archive.status}）不再允许改配置（已撤销的项目只能查看；退回后由负责人重新开放）",
            ErrorCode.INVALID_PARAMETER,
        )

    # 1) 模式（本次传入优先，否则沿用档案现值）
    current_mode = _mode_or_default(getattr(archive, "archive_mode", None))
    requested_mode = getattr(payload, "archive_mode", None)
    mode = _mode_or_default(requested_mode or current_mode)
    archive.archive_mode = mode
    allow_fill, _allow_attachment = mode_flags(mode)

    # 2) 负责人（payload 优先；缺省沿用现有 OWNER）
    current_owner_member = await session.scalar(
        select(ArchiveMember).where(
            ArchiveMember.archive_id == archive.id,
            ArchiveMember.role == "OWNER",
        )
    )
    owner_id = int(getattr(payload, "owner_user_id", None) or 0)
    if not owner_id:
        owner_id = int(
            getattr(current_owner_member, "user_id", 0) or 0
        )
    if not owner_id:
        raise bad_request("请先指定项目负责人", ErrorCode.INVALID_PARAMETER)
    # Phase 69：改用**字段级来源**判定 —— 学院下发（含 `use_director`）时把
    # `owner_user_id` 的来源记为 `COLLEGE`，此处对非特权角色 403；
    # 教研室自己发布的项目（来源 `DEPARTMENT` 或无来源）仍可自由改派 / 重选负责人。
    # Phase 80：闸门触发**不再依赖「已有 OWNER 行」**。
    # 旧条件 `current_owner_member is not None and ...` 让「**首次**指定负责人」整个绕过闸门
    # （学院 / 管理员已把 `owner_user_id` 记成锁定来源的项目，只要还没有 OWNER 行就能被改）。
    # 触发条件抽成纯函数 `_owner_value_changed` —— 「当前无 OWNER 行」也算变化；
    # 来源未锁（`DEPARTMENT` / 无来源）时 `_assert_field_writable` 内部直接放行，不会锁过头。
    if _owner_value_changed(
        current_owner_user_id=(
            int(current_owner_member.user_id) if current_owner_member is not None else None
        ),
        requested_owner_id=owner_id,
    ):
        _assert_field_writable(
            archive, principal, field="owner_user_id", label="该项目负责人"
        )
    # 2026-10-05：成员表是负责人的唯一真源；同步档案负责人，避免项目进度仍显示占位创建人。
    archive.responsible_user_id = int(owner_id)

    # 3) 逐表逐人分配：学院/立项时已固定表格则锁定；教研室首次配置则写回项目。
    project_batch = (
        await session.get(TaskBatch, int(archive.project_id))
        if archive.project_id
        else None
    )
    # Phase 69：`college_locked` 只保留给下方的「主题范围校验」；
    # 锁定判断统一走**字段级来源**（`_assert_field_writable`，冲突 → 403）。
    college_locked = await _batch_created_by_college(session, project_batch)
    if requested_mode and _mode_or_default(requested_mode) != current_mode:
        _assert_field_writable(archive, principal, field="archive_mode", label="档案模式")
    # Phase 80：截止日期 / 表格范围的触发条件同样抽成纯函数 —— `project_batch` 只作
    # 「学院下发的固定值」来源，**缺失不再让锁静默失效**（旧口径 `and project_batch is not None`
    # 在 `archive.project_id` 为空时整个跳过闸门）。
    requested_deadline = getattr(payload, "deadline", None)
    if _deadline_value_changed(
        requested_deadline=requested_deadline,
        batch_exists=project_batch is not None,
        batch_deadline=getattr(project_batch, "deadline", None),
    ):
        _assert_field_writable(archive, principal, field="deadline", label="截止日期")
    # Phase 90 §2.10-B：显式提交的截止日期**真的变了就落库**。旧口径只用它建维护项
    # （`deadline=` 三处）→ 改了不落库，`GET /config` 刷新即回退到旧值。
    # 判据与上面的**闸门**刻意不同（那里「批次缺失」也算变化，防的是锁静默失效）。
    old_batch_deadline: dt.date | None = getattr(project_batch, "deadline", None)
    deadline_changed = _project_deadline_needs_write_back(
        project_batch=project_batch, requested_deadline=requested_deadline
    )
    if deadline_changed and project_batch is not None:
        project_batch.deadline = requested_deadline
    locked_form_ids = [
        int(f) for f in (getattr(project_batch, "form_ids", None) or [])
    ]
    payload_form_ids = [
        int(f) for f in (getattr(payload, "form_ids", None) or []) if int(f) > 0
    ]
    requested_form_ids = set(payload_form_ids)
    requested_form_ids.update(
        int(item.form_id) for item in (getattr(payload, "form_items", None) or [])
    )
    if _form_scope_needs_gate(
        locked_form_ids=locked_form_ids,
        requested_form_ids=requested_form_ids,
        sent_form_ids=payload_form_ids,
    ):
        # Phase 69：400 → 403（「学院已固定」是权限问题，不是参数问题）
        _assert_field_writable(archive, principal, field="form_ids", label="表格范围")
    if locked_form_ids:
        effective_form_ids = locked_form_ids
    else:
        effective_form_ids = list(dict.fromkeys(payload_form_ids))
        # Phase 69：删掉「学院只定主题 → 教研室最多选 1 张表」的限制。
        # 它是「拼锁」时代的产物；字段级锁定后由 `can_edit_form_scope` 自然表达
        # （有表格范围字段来源才锁，没有就能自由选）。
        # 2026-10-05 修复：**不再**把教研室的选择写回 `task_batch.form_ids`。
        # 该字段只代表「学院下发的固定表」；一旦写回，下次打开就被当成学院锁定，
        # 教研室自己选过的表也改不动了（且下拉只剩那一张）。
        # 教研室的选择落在维护项 (maintenance_item.form_id) 上，列表回显用 selected_form_ids。
    # 项目绑定表默认发给**全部成员**；只有旧版显式 form_items 才保留逐表逐人口径。
    explicit_form_items = list(getattr(payload, "form_items", None) or [])
    requested_member_ids: list[int] = []
    for raw in [owner_id, *(getattr(payload, "member_ids", None) or [])]:
        uid = int(raw)
        if uid not in requested_member_ids:
            requested_member_ids.append(uid)
    for item in explicit_form_items:
        uid = int(getattr(item, "user_id"))
        if uid not in requested_member_ids:
            requested_member_ids.append(uid)

    # 2026-11-19（用户口径）：「档案类别」闸门。
    #
    # 语义：学院下发放手时**只有明确选了类别**才限制表格范围（`category_id` 的来源是
    # COLLEGE/ADMIN/OVERRIDE 即视为锁定）；选「全部」= 不限，教研室里可自由选表。
    # 旧实现有两个坑：
    #   ① 只看 `archive.category_id` 有没有值 —— 而它永远有值（NOT NULL + 兜底到 S1），
    #      于是「仅文件下发」的项目在配置阶段选任何表都被 400 挡死；
    #   ② 用 `ArchiveForm.category_id == 档案栏目` 精确反查 —— 而项目档案挂的是
    #      **一级类别**（S1–S9），没有任何表直接挂在 S1 上，反查必然为空 → 同上 400。
    # 现在改为：类别未锁 → 直接放开；类别已锁 → 允许该类别**子树**下的全部表格。
    if (
        college_locked
        and archive.category_id
        and effective_form_ids
        and not locked_form_ids
        and _category_locked_by_college(archive)
    ):
        allowed_ids = await _allowed_form_ids_in_category(session, int(archive.category_id))
        if not set(effective_form_ids) <= allowed_ids:
            raise bad_request(
                "学院已确定档案类别，只能选择该类别下的表格",
                ErrorCode.INVALID_PARAMETER,
            )

    normalize_payload = payload
    if hasattr(payload, "model_copy"):
        update: dict[str, Any] = {"form_ids": effective_form_ids}
        if effective_form_ids and not explicit_form_items:
            update["user_ids"] = requested_member_ids
        normalize_payload = payload.model_copy(update=update)
    assignments_in = _normalize_form_items(normalize_payload, owner_id=owner_id)
    # 2026-10-05（需求）：配置只需**负责人 + 协作人**，
    # 不再要求预先选好表格/份数 —— 具体填哪些表、补几份，
    # 由填报人在填报页「新增表格」里自行补充（只能选预设表）。
    if not allow_fill and assignments_in:
        raise bad_request(
            "仅附件模式不能再挂表格，请改模式或清空表格", ErrorCode.INVALID_PARAMETER
        )

    # 2026-11-19：「档案类别」选「全部」时，档案先按首个类别兜底（S1）；
    # 教研室一旦定了表格，就把档案归到**该表格所在栏目**，否则会出现
    # 「档案类别=基本建设、里面填的却是教学制度类表格」的错位。
    # 只在类别**未被学院锁定**时归位 —— 学院选了具体类别就该听学院的。
    if assignments_in and not _category_locked_by_college(archive):
        first_form = await session.get(ArchiveForm, int(assignments_in[0]["form_id"]))
        if (
            first_form is not None
            and first_form.category_id is not None
            and int(first_form.category_id) != int(getattr(archive, "category_id", 0) or 0)
        ):
            archive.category_id = int(first_form.category_id)
            await session.flush()

    # Archive 表没有 term 列（学年是主维度、学期是子维度，由配置阶段传入），故只取 payload
    year = int(getattr(payload, "year", 0) or archive.year)
    term = int(getattr(payload, "term", 0) or 0)
    # 2026-10-05（需求）：配置端不再填截止日期 —— 优先沿用**项目本身的截止日期**，
    # 其次按学年周期兜底，避免生成「未设置截止日期」的维护项。
    deadline = getattr(payload, "deadline", None) or await session.scalar(
        select(TaskBatch.deadline).where(TaskBatch.id == archive.project_id)
    )
    if deadline is None:
        deadline = await _deadline_default(
            session, int(archive.year), int(getattr(payload, "term", 0) or 0)
        )
    default_required = bool(getattr(payload, "required", False))
    default_copies = int(getattr(payload, "copies", 1) or 1)
    existing_config_remark = await _project_config_remark(session, int(archive.id))
    remark_was_sent = "remark" in getattr(payload, "model_fields_set", set())
    # 2026-10-05 修复：只有**说明栏已配置过**才锁；用 _project_has_items 会把
    # 学院「主任为负责人」预置的无表维护项当成"已配置"，教研室第一次保存就被拒/被锁死。
    # 2026-10-05（需求）：只有**学院下发**的项目才锁说明；教研室自己发布的项目随时可改。
    # Phase 69：只有**来源为 COLLEGE / ADMIN / OVERRIDE** 的说明才锁；
    # 教研室自己写的说明随时可改（不再按「学院创建」一刀切）。
    # 显式声明：两个分支分别给 str / Any|None，不声明 mypy 会按第一个分支推成 str
    config_remark: str | None
    if existing_config_remark is not None and (
        config_field_source(archive, "remark") in CONFIG_LOCKING_SOURCES
    ):
        if remark_was_sent and getattr(payload, "remark", None) != existing_config_remark:
            _assert_field_writable(archive, principal, field="remark", label="项目说明")
        config_remark = existing_config_remark
        remark_provided = False
    else:
        config_remark = getattr(payload, "remark", None)
        remark_provided = remark_was_sent

    # 4) 成员集合 = 负责人 + 协作人 + 被分配的教师
    member_ids: list[int] = []
    for raw in [owner_id, *(getattr(payload, "member_ids", None) or [])]:
        uid = int(raw)
        if uid not in member_ids:
            member_ids.append(uid)
    for item in assignments_in:
        if item["user_id"] not in member_ids:
            member_ids.append(item["user_id"])

    # 2026-10-05（按人隔离）：项目固定表不再在这里预开“共享实例”。
    # 每位成员点「在线填报」时由 start_fill_item 按
    # (archive_id, form_id, member_user_id) 找回/新建自己的空白实例。
    by_user: dict[int, list[dict[str, Any]]] = {}
    for item in assignments_in:
        by_user.setdefault(int(item["user_id"]), []).append(item)

    created_items = 0
    skipped_items = 0
    for user_id in member_ids:
        user = await session.get(SysUser, user_id)
        if user is None or user.deleted_at is not None:
            raise not_found(f"教师 {user_id} 不存在")
        scope: list[dict[str, Any]] = []
        for item in by_user.get(user_id, []):
            form_id = int(item["form_id"])
            entry_id = item.get("entry_id")
            required = default_required if item.get("required") is None else bool(item["required"])
            copies = default_copies if item.get("copies") is None else int(item["copies"])
            scope.append({"form_id": form_id, "entry_id": entry_id})
            # 幂等：判重必须**按本项目档案**（archive_id + 人 + 表）。
            # 2026-10-05 修复：原来只按 (user_id, form_id) 判重 —— 同一教师在
            # 别的项目里配过同一张表时会被误判为「已存在」而静默跳过，
            # 导致新项目不生成维护项、教师端看不到该项目。
            existing_item = await session.scalar(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.user_id == int(user_id),
                    MaintenanceItem.form_id == int(form_id),
                    MaintenanceItem.status != "cancelled",
                )
                .order_by(MaintenanceItem.id.desc())
                .limit(1)
            )
            if existing_item is not None:
                if remark_provided and existing_item.remark != config_remark:
                    existing_item.remark = config_remark
                skipped_items += 1
                continue
            form = await session.get(ArchiveForm, form_id)
            if form is None or form.category_id is None:
                raise bad_request(
                    f"表 {form_id} 不存在或未绑定栏目", ErrorCode.INVALID_PARAMETER
                )
            assignment = await repo.assignment_create(
                session,
                department_task_id=None,
                source_type="DEPARTMENT_CONFIG",
                source_reason="项目档案成员配置",
                user_id=user_id,
                form_id=form_id,
                form_version_id=None,
                entry_id=entry_id,
                year=year,
                term=term,
                copies=copies,
                required=required,
                deadline=deadline,
                effective_from=None,
                effective_to=None,
                status="active",
                created_by=principal.user_id,
                remark=config_remark,
            )
            await session.flush()
            await repo.item_create(
                session,
                assignment_id=assignment.id,
                form_id=form_id,
                form_version_id=None,
                entry_id=entry_id,
                user_id=user_id,
                college_id=user.college_id or archive.college_id,
                department_id=user.department_id or archive.department_id,
                year=year,
                term=term,
                status="pending",
                source_type="DEPARTMENT_CONFIG",
                deadline=deadline,
                # 挂到项目档案上：教师端才能知道自己这份属于哪个项目（协作人「标记完成」要按装档找成员）
                archive_id=int(archive.id),
            )
            await session.flush()
            created_items += 1
        # 2026-10-05（需求）：成员**没有被分配任何表**（仅附件项目 / 尚未配表）时，
        # 也要给一条「无表」维护项 —— 否则教师端「我维护中的档案」看不到这个项目。
        if not by_user.get(user_id):
            created_visibility = await _ensure_project_member_visibility_item(
                session,
                archive_id=int(archive.id),
                user=user,
                year=year,
                term=term,
                deadline=deadline,
                created_by=int(principal.user_id),
                fallback_college_id=int(archive.college_id or user.college_id or 0),
                fallback_department_id=int(
                    archive.department_id
                    or user.department_id
                    or archive.college_id
                    or 0
                ),
                remark=config_remark,
                remark_provided=remark_provided,
            )
            if created_visibility:
                created_items += 1
        member = await _upsert_member(
            session, archive_id=int(archive.id), user_id=user_id, scope=scope
        )
        member.role = "OWNER" if user_id == owner_id else "CONTRIBUTOR"
        await session.flush()

    # 5) 保证全局只有一名 OWNER：改派时把原 OWNER 降为 CONTRIBUTOR
    for other in (
        await session.scalars(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == archive.id,
                ArchiveMember.role == "OWNER",
                ArchiveMember.user_id != owner_id,
            )
        )
    ).all():
        other.role = "CONTRIBUTOR"
    await session.flush()

    # ---- Phase 69：写入字段来源（只写**本次实际提交**的字段）+ 刷新配置状态 ----
    sent_fields = set(getattr(payload, "model_fields_set", set()) or set())
    source_updates: dict[str, Any] = {}
    if "archive_mode" in sent_fields:
        source_updates["archive_mode"] = mode
    if "form_ids" in sent_fields or "form_items" in sent_fields:
        source_updates["form_ids"] = effective_form_ids
    if "deadline" in sent_fields:
        source_updates["deadline"] = deadline
    if "owner_user_id" in sent_fields:
        source_updates["owner_user_id"] = owner_id
    if remark_was_sent:
        source_updates["remark"] = config_remark
    _write_config_sources(
        archive,
        updates=source_updates,
        source=config_source_for_principal(principal),
        by=int(principal.user_id),
    )
    config_status = await _sync_project_config_status(session, archive=archive)
    await session.flush()

    if deadline_changed:
        # Phase 90 §2.10-B：截止日期变更 → 审计（带 old / new）+ 通知**项目负责人**。
        # 通知与 (A) 维护档案配置**共用同一个函数**（`_notify_deadline_changed`），
        # 避免两条链各写一份文案而漂移。
        await _project_audit(
            session,
            principal,
            archive=archive,
            action="config_deadline",
            detail={
                "old_deadline": old_batch_deadline.isoformat() if old_batch_deadline else None,
                "new_deadline": requested_deadline.isoformat() if requested_deadline else None,
            },
            meta=meta,
        )
        await _notify_deadline_changed(
            session,
            archive=archive,
            item=None,
            new_deadline=requested_deadline,
            dedup_key_prefix=f"project:{int(archive.id)}:deadline",
        )

    logger.info(
        "project_configured",
        extra={
            "config_status": config_status,
            "archive_id": int(archive.id),
            "batch_id": archive.project_id,
            "archive_mode": mode,
            "forms": len({int(i["form_id"]) for i in assignments_in}),
            "users": len(member_ids),
            "items": created_items,
            "skipped": skipped_items,
            "operator_id": int(principal.user_id),
        },
    )
    return {
        "archive_id": int(archive.id),
        "archive_mode": mode,
        "config_status": config_status,
        "form_count": len({int(i["form_id"]) for i in assignments_in}),
        "user_count": len(member_ids),
        "item_count": created_items,
        "skipped_count": skipped_items,
    }


async def _upsert_member(
    session: AsyncSession, *, archive_id: int, user_id: int, scope: list[dict[str, Any]]
) -> ArchiveMember:
    """同步成员行与其负责范围（幂等：同项目同人只保留一条）。"""
    member = (
        await session.scalar(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == archive_id, ArchiveMember.user_id == user_id
            )
        )
    )
    if member is None:
        member = ArchiveMember(
            archive_id=archive_id, user_id=user_id, role="CONTRIBUTOR", status="pending", assigned_scope=scope
        )
        session.add(member)
        await session.flush()
        return member
    member.assigned_scope = cast(Any, scope)
    if member.status == "pending":
        member.status = "draft"
    return member


async def list_project_members(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> list[dict[str, Any]]:
    """查看项目档案的成员与各自维护状态（负责人可看全部，协作人只看自己）。"""
    archive = await _project_archive_for_member(
        session, principal=principal, archive_id=archive_id
    )
    members = (
        await session.scalars(
            select(ArchiveMember)
            .where(ArchiveMember.archive_id == archive.id)
            .order_by(ArchiveMember.role, ArchiveMember.id)
        )
    ).all()
    result: list[dict[str, Any]] = []
    is_owner = any(m.user_id == principal.user_id and m.role == "OWNER" for m in members)
    # Phase 50 修复：管理员（超管 / 学院 / 教研室）查看成员状态不再被"只看自己"过滤挡住
    is_admin = principal.is_super or bool(
        set(_ATTACHMENT_ADMIN_PERMISSIONS) & set(principal.permissions)
    )
    # Phase 47 → Phase 154：文件模式下「成员交没交东西」看**文件材料**数
    attach_counts = await _member_file_material_counts(
        session, archive_id=int(archive.id), member_ids=[int(m.id) for m in members]
    )
    for member in members:
        if not is_owner and not is_admin and member.user_id != principal.user_id:
            continue  # 协作人只看自己
        items = (
            await session.scalars(
                select(MaintenanceItem).where(
                    # 2026-10-05 修复：按本档案限定，避免把同一(人,表)在别的项目里的项算进来。
                    MaintenanceItem.archive_id == archive.id,
                    MaintenanceItem.user_id == member.user_id,
                    MaintenanceItem.form_id.in_(
                        [int(f.get("form_id")) for f in (member.assigned_scope or [])] or [0]
                    ),
                )
            )
        ).all()
        user = await session.get(SysUser, member.user_id)
        result.append(
            {
                "member_id": int(member.id),
                "user_id": int(member.user_id),
                "name": user.real_name if user is not None else None,
                "role": member.role,
                "status": member.status,
                "assigned_scope": member.assigned_scope or [],
                # 管理端「延期 / 补交 / 重新开放」要按维护项批量下发，故回带 item_ids
                "item_ids": [int(i.id) for i in items],
                "item_count": len(items),
                "ready_count": sum(1 for i in items if i.status == "ready"),
                "archived_count": sum(1 for i in items if i.status == "archived"),
                # Phase 47：附件模式下自己交了几份（前端据此显示"已传/未传"）
                "attachment_count": attach_counts.get(int(member.id), 0),
            }
        )
    return result


# --------------------------------------------------------------------------
# Phase 47：项目档案「成员维度附件」（方案 docs/phase47-project-config-mode.md）
# --------------------------------------------------------------------------

# 有权"看全部成员附件"的管理端权限（与 `_get_project_archive` 的管理端旁路一致）
_ATTACHMENT_ADMIN_PERMISSIONS = (
    "maintenance:override",
    "maintenance:configure",
    "maintenance:project:config",
)


async def _member_file_material_counts(
    session: AsyncSession, *, archive_id: int, member_ids: list[int]
) -> dict[int, int]:
    """每个成员在本档案下的**有效文件材料**数（Phase 154 第 2 批）。

    口径（方案 `docs/phase154-file-material-downstream.md` §2.2）：

    - 材料侧：`maintenance_item` 限**本档案** + **本人** + `form_id IS NULL` + `status != 'cancelled'`；
    - 文件侧：该材料存在**未软删**的 `archive_form_attachment`（`deleted_at IS NULL`）；
    - 返回 `{member_id: 份数}`，没有的成员不出现在结果里（调用方按 0 处理）。

    为什么不再用 `archive_member_attachment`：Phase 106 起上传写的是**材料维度**的
    `archive_form_attachment`，旧成员通道自 Phase 154 起只读、生产 0 行 ——
    继续按旧表统计会恒为 0（协作人「确认」恒 400、负责人提交恒 400）。
    """
    if not member_ids:
        return {}
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.id.in_([int(i) for i in member_ids]))
        )
    ).all()
    if not members:
        return {}
    rows = await session.execute(
        select(MaintenanceItem.user_id, func.count(func.distinct(MaintenanceItem.id)))
        .join(
            ArchiveFormAttachment,
            ArchiveFormAttachment.maintenance_item_id == MaintenanceItem.id,
        )
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.user_id.in_({int(m.user_id) for m in members}),
            MaintenanceItem.form_id.is_(None),
            MaintenanceItem.status != "cancelled",
            ArchiveFormAttachment.deleted_at.is_(None),
        )
        .group_by(MaintenanceItem.user_id)
    )
    by_user = {int(uid): int(count) for uid, count in rows.all()}
    return {int(m.id): by_user.get(int(m.user_id), 0) for m in members}


async def demote_member_ready_without_file(
    session: AsyncSession, *, archive_id: int, user_id: int
) -> dict[str, Any]:
    """文件材料被删 / 作废后，把**已确认但已无有效文件**的成员退回 `pending`。

    Phase 154 §2.2 第 6 条：不这么做会出现「成员 `ready`、材料却没了」的假状态
    —— 看板显示已完成、负责人提交前也看不出问题（虽然 `submit_archive` 会实时兜住）。

    只在 `ATTACHMENT_ONLY` 档案里调用（调用方判模式）：`FORM_ONLY` 的 `ready`
    依据是表格，不能因为「文件材料 0 份」被误降级。
    """
    member = (
        await session.scalars(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == int(archive_id),
                ArchiveMember.user_id == int(user_id),
                ArchiveMember.role == "CONTRIBUTOR",
                ArchiveMember.status == "ready",
            )
        )
    ).first()
    if member is None:
        return {"demoted": False, "member_id": None}
    # 先把删除 / 作废落进当前事务，再按「当前有效文件材料」数一遍。
    await session.flush()
    counts = await _member_file_material_counts(
        session, archive_id=int(archive_id), member_ids=[int(member.id)]
    )
    if counts.get(int(member.id)):
        return {"demoted": False, "member_id": int(member.id)}
    member.status = "pending"
    await session.flush()
    return {"demoted": True, "member_id": int(member.id)}





async def _project_archive_for_member(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> Archive:
    """取项目档案，允许**任何成员**（OWNER / CONTRIBUTOR）访问 —— 成员维护通道专用。

    与 `_get_project_archive`（只放负责人/管理员）不同：协作人必须能上传/查看**自己**的附件，
    故这里放宽到"是该项目成员即可"；管理端仍按权限码旁路。
    """
    archive = await session.get(Archive, int(archive_id))
    if archive is None or archive.deleted_at is not None:
        raise not_found("项目档案不存在")
    if archive.archive_type != ArchiveType.PROJECT:
        raise bad_request("该档案不是项目档案", ErrorCode.INVALID_PARAMETER)
    if principal.is_super or set(_ATTACHMENT_ADMIN_PERMISSIONS) & set(principal.permissions) or (
        "maintenance:project:view" in set(principal.permissions)
    ):
        return archive
    member = await session.scalar(
        select(ArchiveMember).where(
            ArchiveMember.archive_id == archive.id,
            ArchiveMember.user_id == principal.user_id,
        )
    )
    if member is None:
        raise forbidden("你不是该项目档案的成员", ErrorCode.DATA_SCOPE_DENIED)
    return archive

















async def mark_member_ready(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    member_id: int,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """协作人标记完成：把自己那部分的维护项推到 `ready`，**不能提交审核**（只有负责人能提交）。"""
    # 2026-10-05 修复：协作人（非负责人）也必须能「标记完成」。
    # `_get_project_archive` 只放负责人/管理员，会把协作人 403；改用成员通道
    # （紧接着仍校验 member.user_id == 当前人，越权照样拦截）。
    archive = await _project_archive_for_member(
        session, principal=principal, archive_id=archive_id
    )
    member = await session.get(ArchiveMember, int(member_id))
    if member is None or member.archive_id != archive.id:
        raise not_found("项目成员不存在")
    if member.user_id != principal.user_id:
        raise forbidden("只能标记自己负责的部分", ErrorCode.FORBIDDEN)
    # 2026-10-05（需求）：**负责人不要「标记完成」** —— 负责人是直接提交，不是标记完成。
    if str(getattr(member, "role", "")) == "OWNER":
        raise bad_request(
            "负责人无需「标记完成」，请直接提交项目档案", ErrorCode.INVALID_PARAMETER
        )
    if archive.status not in (ArchiveStatus.DRAFT, ArchiveStatus.REJECTED):
        raise bad_request(
            f"当前状态（{archive.status}）不允许维护", ErrorCode.INVALID_PARAMETER
        )
    form_ids = [int(f.get("form_id")) for f in (member.assigned_scope or [])]
    # Phase 154 第 2 批：**无表材料（文件材料）也要纳入** —— `ATTACHMENT_ONLY` 项目里
    # 成员名下只有一条 `form_id IS NULL` 的可见性材料，旧查询只按 `assigned_scope`
    # 取表，永远取不到它，于是「确认」恒走 `if not items` 分支并 400。
    items = (
        await session.scalars(
            select(MaintenanceItem).where(
                # 2026-10-05 修复：必须限定本档案，否则同一(人,表)在多个项目里
                # 会被一起标记完成（跨项目串档）。
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.user_id == member.user_id,
                # Phase 154 收口：**已作废的材料不能复活** —— 下面循环会把取到的行
                # 一律置 `ready`，若不排除 `cancelled`，「删文件材料 → 成员退回 pending
                # → 再确认」会把已作废的材料重新算成一份完成材料（附件若还在，
                # `_member_file_material_counts` 又会把它算成有效文件）。
                MaintenanceItem.status != "cancelled",
                or_(
                    MaintenanceItem.form_id.in_(form_ids or [0]),
                    MaintenanceItem.form_id.is_(None),
                ),
            )
        )
    ).all()
    if items and any(i.status in ("archived", "ready") for i in items):
        raise bad_request("该成员的部分已完成，如需修改请联系负责人重新开放", ErrorCode.INVALID_PARAMETER)
    # Phase 92 §3：**材料缺少可填写实例**（`form_id` 非空、`form_instance_id` 为空）时，
    # 该表在填报页根本打不开 —— 让它「标记完成」等于放行一份永远填不了的材料。
    # 与能力位 `confirm_blocked_reason` 的新档**同口径**（同一句文案）：
    # 前端据此置灰 + tooltip 说真话，后端这里拒绝，杜绝「能点但一点 400 / 能点却什么都没填」。
    if items and any(
        i.form_id is not None and i.form_instance_id is None for i in items
    ):
        raise bad_request(
            "该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员",
            ErrorCode.INVALID_PARAMETER,
        )
    # Phase 47 → **Phase 154 第 2 批**：文件模式（无表格）—— 自己至少交过**一份文件材料**
    # 才算「我这部分搞定了」。判据改到材料维度（见 `_member_file_material_counts`）。
    if not items:
        raise bad_request(
            "该成员名下没有可维护的材料，请联系负责人确认项目配置",
            ErrorCode.INVALID_PARAMETER,
        )
    if not any(i.form_id is not None for i in items):
        counts = await _member_file_material_counts(
            session, archive_id=int(archive.id), member_ids=[int(member.id)]
        )
        if not counts.get(int(member.id)):
            raise bad_request(
                "请先上传文件材料再确认", ErrorCode.INVALID_PARAMETER
            )
    now = dt.datetime.now(tz=dt.UTC)
    for item in items:
        item.status = "ready"
        item.submitted_at = now
    member.status = "ready"
    await session.flush()
    for item in items:
        _emit_task_center(session, item, action="ready")
    return {"member_id": int(member.id), "status": member.status, "item_count": len(items)}


async def unconfirm_project_member(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    member_id: int,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """协作人**取消确认**（Phase 100 §1）：把「已确认」退回「未确认」。

    与 `mark_member_ready()` 严格对称 —— 同样是**本人**对自己那部分的操作：

    1. 成员必须存在、属于本档案、是 `CONTRIBUTOR`、且 `user_id == 当前人`；
    2. 档案必须 `draft` / `rejected`（已提交 / 已归档后不可自行取消）；
    3. 成员必须 `ready`（没确认过就没有可取消的东西）；
    4. 自己名下、`assigned_scope` 覆盖的、状态为 `ready` 的材料 → 退回 `draft`
       （`submitted_at` 清空）；
    5. `member.status = "draft"`；
    6. 写审计（`member_unconfirm`）+ 推任务中心事件。

    取消后本人材料恢复「可编辑 / 可删除」——`_entry_reads` 不再下发
    `member_confirmed`，`can_edit_maintenance_material` / `material_delete_mode`
    自然回到未确认档。
    """
    archive = await _project_archive_for_member(
        session, principal=principal, archive_id=archive_id
    )
    member = await session.get(ArchiveMember, int(member_id))
    if member is None or member.archive_id != archive.id:
        raise not_found("项目成员不存在")
    if member.user_id != principal.user_id:
        raise forbidden("只能取消自己的确认", ErrorCode.FORBIDDEN)
    if str(getattr(member, "role", "")) != "CONTRIBUTOR":
        raise bad_request(
            "负责人不参与确认，无需取消确认", ErrorCode.INVALID_PARAMETER
        )
    if archive.status not in (ArchiveStatus.DRAFT, ArchiveStatus.REJECTED):
        raise bad_request(
            f"当前状态（{archive.status}）不允许取消确认", ErrorCode.INVALID_PARAMETER
        )
    if str(member.status) != "ready":
        raise bad_request(
            "只有已确认的成员才能取消确认", ErrorCode.INVALID_PARAMETER
        )
    form_ids = [int(f.get("form_id")) for f in (member.assigned_scope or [])]
    # Phase 154 第 2 批：与 `mark_member_ready()` **对称**带上 `form_id IS NULL`
    # —— 文件模式（ATTACHMENT_ONLY）成员名下只有无表材料，只按 `assigned_scope`
    # 取表会把它们漏掉，取消确认后材料仍停在 `ready`。
    items = (
        await session.scalars(
            select(MaintenanceItem).where(
                # 与 mark_member_ready() 同款：必须限定本档案，避免串改别的项目。
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.user_id == member.user_id,
                # Phase 154 收口：与 mark_member_ready() 对称排除已作废材料 ——
                # 作废材料本来就不是「可退回 draft 的东西」，也不该被计入 item_count。
                MaintenanceItem.status != "cancelled",
                or_(
                    MaintenanceItem.form_id.in_(form_ids or [0]),
                    MaintenanceItem.form_id.is_(None),
                ),
            )
        )
    ).all()
    reverted = 0
    for item in items:
        if item.status == "ready":
            item.status = "draft"
            item.submitted_at = None
            reverted += 1
    member.status = "draft"
    await session.flush()
    for item in items:
        if item.status == "draft":
            _emit_task_center(session, item, action="draft")
    await _project_audit(
        session,
        principal,
        archive=archive,
        action="member_unconfirm",
        detail={
            "member_id": int(member.id),
            "user_id": int(member.user_id),
            "item_count": reverted,
        },
        meta=meta,
    )
    return {
        "archive_id": int(archive.id),
        "member_id": int(member.id),
        "status": member.status,
        "item_count": reverted,
    }


async def owner_submit_project(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """负责人**最终提交**：只审最终成果，不逐个审成员。

    提交前校验（方案 §4.2）：
    1. 必填成员部分全部 `ready`；
    2. 非必填未完成 → 允许提交，但返回 `pending_optional` 让前端二次确认；
    3. 没有有效审核人 → **免审直通、直接归档**（2026-10-17 用户裁决 / DR-010 修订；
       原「禁止提交」已废止，与 `archive_service.submit_archive` 同口径）。
    """
    from app.services import archive_service

    archive = await _get_project_archive(session, principal=principal, archive_id=archive_id)
    is_owner = await session.scalar(
        select(ArchiveMember.user_id).where(
            ArchiveMember.archive_id == archive.id,
            ArchiveMember.user_id == principal.user_id,
            ArchiveMember.role == "OWNER",
        )
    )
    if not is_owner:
        raise forbidden("只有项目负责人可以提交审核", ErrorCode.FORBIDDEN)
    if archive.status not in (ArchiveStatus.DRAFT, ArchiveStatus.REJECTED):
        raise bad_request(f"当前状态（{archive.status}）不可重复提交", ErrorCode.INVALID_PARAMETER)

    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    # Phase 47：附件模式下，协作人必须**人人至少交一份附件**才算齐活（硬拦，不给二次确认）
    if _mode_or_default(getattr(archive, "archive_mode", None)) == "ATTACHMENT_ONLY":
        counts = await _member_file_material_counts(
            session, archive_id=int(archive.id), member_ids=[int(m.id) for m in members]
        )
        missing = [m for m in members if m.role != "OWNER" and not counts.get(int(m.id))]
        if missing:
            labels = {
                int(u.id): u.real_name
                for u in (
                    await session.scalars(
                        select(SysUser).where(SysUser.id.in_({int(m.user_id) for m in missing}))
                    )
                ).all()
            }
            names = "、".join(labels.get(int(m.user_id)) or f"#{m.user_id}" for m in missing)
            raise bad_request(
                f"以下成员尚未上传文件材料：{names}", ErrorCode.INVALID_PARAMETER
            )
    # 负责人自己不参与「标记完成」，只看协作人（非 OWNER）是否都 ready
    pending = [m for m in members if m.role != "OWNER" and m.status != "ready"]
    if pending:
        # 2026-10-05（需求）：**协作人没做完就不允许提交** —— 取消「二次确认放行」。
        # 前端拿到 400 的明确文案（含未完成人员姓名），先催办/等协作人完成再提交。
        pending_names = {
            int(u.id): u.real_name
            for u in (
                await session.scalars(
                    select(SysUser).where(SysUser.id.in_({int(m.user_id) for m in pending}))
                )
            ).all()
        }
        names = "、".join(
            pending_names.get(int(m.user_id)) or f"#{m.user_id}" for m in pending
        )
        raise bad_request(
            f"还有 {len(pending)} 位协作人未完成，暂不能提交：{names}",
            ErrorCode.INVALID_PARAMETER,
        )

    # 2026-10-05 修复：审核人必须按**实际提交人（项目负责人）**解析。
    # 旧实现先解析审核人、后写 review_submitter_id，导致按 `archive.uploader_id`
    # （学院立项人）判层级：学院下发的项目 uploader=学院管理员 → 免审层级 → 返回空
    # → 触发提交闸门，负责人永远提交不了（该闸门 2026-10-17 已随 DR-010 修订删除）。
    # 无论如何，先把提交人落到档案上，再解析。
    archive.responsible_user_id = principal.user_id
    archive.review_submitter_id = principal.user_id
    await session.flush()

    # 2026-10-17 用户裁决（DR-010 修订）：空审核人集**不再 400** —— 直接委托
    # `submit_archive`，由它按「空集 = 免审直通」归档（与 A 通道同一条口径）。
    # 这里仍解析一次，只为返回体里的 `reviewer_count`（**不再**参与任何闸门）。
    reviewers = await archive_service._archive_reviewers(session, archive)

    # 2026-10-05 修复：统一委托 `submit_archive` 完成「生成 PDF 版本 → 置审核态 → 通知审核人」。
    # 旧实现先把档案手动置成 submitted，再仅对 confirm 分支调用 submit_archive，
    # 后者会校验「当前状态（submitted）不可重复提交」→ 二次确认提交必 400，
    # 协作人未完成时负责人永远提交不了。
    await archive_service.submit_archive(
        session, principal=principal, archive_id=int(archive.id), meta=meta
    )

    # 所有成员随之锁定，不能继续编辑
    for member in members:
        if member.status in ("draft", "returned", "pending"):
            member.status = "pending"
    await session.flush()

    latest: Archive | None = await session.get(Archive, int(archive.id))
    latest_status = (
        str(getattr(latest.status, "value", latest.status)) if latest is not None else "submitted"
    )
    return {
        "archive_id": int(archive.id),
        "status": latest_status,
        "archived": latest_status == "archived",
        "reviewer_count": len(reviewers),
    }


async def reopen_project_members(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """审核退回后负责人重新开放协作人的维护权限（成员 `returned` → 可继续编辑）。

    退回动作本身在 `archive_service.review_archive`（reject）里统一把成员置 `returned` 并写
    `review_record`，本函数只负责**重新开放**（可指定成员，缺省全部）。
    """
    archive = await _get_project_archive(session, principal=principal, archive_id=archive_id)
    is_owner = await session.scalar(
        select(ArchiveMember.user_id).where(
            ArchiveMember.archive_id == archive.id,
            ArchiveMember.user_id == principal.user_id,
            ArchiveMember.role == "OWNER",
        )
    )
    if not is_owner:
        raise forbidden("只有项目负责人可以重新开放", ErrorCode.FORBIDDEN)
    if archive.status not in (ArchiveStatus.REJECTED, ArchiveStatus.DRAFT):
        raise bad_request(f"当前状态（{archive.status}）不可重新开放", ErrorCode.INVALID_PARAMETER)

    wanted = [int(m) for m in ((payload.member_ids if getattr(payload, "member_ids", None) else None) or [])]
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    reopened: list[int] = []
    for member in members:
        if wanted and member.id not in wanted:
            continue
        if member.role == "OWNER" or member.status not in ("returned", "ready", "pending"):
            continue
        member.status = "draft"
        reopened.append(int(member.id))
        for item in (
            await session.scalars(
                select(MaintenanceItem).where(
                    # 2026-10-05 修复：必须限定本档案，否则重新开放会串改
                    # 同一(人,表)在别的项目里的维护项。
                    MaintenanceItem.archive_id == archive.id,
                    MaintenanceItem.user_id == member.user_id,
                    MaintenanceItem.form_id.in_(
                        [int(f.get("form_id")) for f in (member.assigned_scope or [])] or [0]
                    ),
                )
            )
        ).all():
            if item.status == "ready":
                item.status = "pending"
    await session.flush()
    session.add(
        ReviewRecord(
            archive_id=int(archive.id),
            reviewer_id=int(principal.user_id),
            action=ReviewRecordAction.REOPEN,
            from_status=str(_status_text(archive.status)),
            to_status=str(_status_text(archive.status)),
            reason=(getattr(payload, "reason", None) or "负责人重新开放协作人"),
        )
    )
    await session.flush()
    return {"archive_id": int(archive.id), "reopened_members": reopened}


# --------------------------------------------------------------------------
# Phase 53：「我维护的档案」—— 学院 / 教研室管理员配置**自己**的维护档案
#
# 与「维护档案配置」（配下级）严格分离：目标用户恒为当前登录人，
# 请求体没有 user 字段，后端 `_self_org` 按本人组织归属落 college/department。
# --------------------------------------------------------------------------


def _self_org(principal: Principal) -> tuple[int, int]:
    """本人维护档案的组织归属（**两个值都必须非空**）。

    - 学院管理员：`college_id = 本院`，`department_id = 本院节点`（学院管理员不属于任何教研室，
      归到学院节点本身 —— 与档案建档同一套兜底，避免 `department_id` 落空撞 NOT NULL）；
    - 教研室管理员：`college_id = 本院`，`department_id = 本室`。

    Phase 54 修复：旧实现学院端返回 `department_id=None`，`maintenance_item.department_id`
    是 NOT NULL → 学院管理员建自己的维护档案必抛 IntegrityError（页面只剩「请求失败」）。
    """
    college_id = int(principal.college_id or 0)
    if not college_id:
        raise bad_request("当前账号未归属任何学院，不能配置维护档案", ErrorCode.INVALID_PARAMETER)
    department_id = int(principal.department_id) if principal.department_id else college_id
    return college_id, department_id


def _assert_self_assignment(principal: Principal, assignment: Any) -> Any:
    """后端强制：只能操作**自己**的维护档案（不靠前端隐藏入口）。

    通过校验后原样返回配置（便于调用方继续取字段，类型由调用方保证）。
    """
    if assignment is None:
        raise not_found("维护配置不存在")
    if int(assignment.user_id) != int(principal.user_id):
        raise forbidden("只能操作自己的维护档案", ErrorCode.DATA_SCOPE_DENIED)
    return assignment


async def list_self_assignments(
    session: AsyncSession,
    *,
    principal: Principal,
    status: str | None = None,
    year: int | None = None,
    term: int | None = None,
    include_archived: bool = False,
    archive_scope: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """「维护档案」列表：服务端强制 `user_id = 本人`。

    `archive_scope`（Phase 322）：`college` 只看院系档案（`department_id == college_id`）、
    `department` 只看教研室档案；不传 = 全部。

    Phase 239：`include_archived` 由该页的四张状态卡决定（要看到「已归档」那一桶）。
    """
    # Phase 320（用户口径「院系管理员应该可以看到所有院系档案+教研室档案」）：
    # 学院管理员 / 超管走**学院范围**通道（不要求"我是成员"、不限负责人），
    # 这样分给各职能部门 / 各教研室的档案也能看到；教师与教研室主任仍只看"我维护的"。
    if principal.data_scope in (DataScope.COLLEGE, DataScope.ALL) or principal.is_super:
        return await list_assignments(
            session,
            principal=principal,
            status=status,
            year=year,
            term=term,
            force_user_id=None,
            include_archived=include_archived,
            member_scope_all=principal.is_super or principal.college_id is None,
            member_scope_college_id=None if principal.is_super else principal.college_id,
            archive_scope=archive_scope,
            page=page,
            page_size=page_size,
        )
    return await list_assignments(
        session,
        principal=principal,
        status=status,
        year=year,
        term=term,
        force_user_id=int(principal.user_id),
        include_archived=include_archived,
        archive_scope=archive_scope,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# Phase 157：工作台页签计数汇总（`GET /maintenance/workbench-summary`）
#
# 为什么要有它：`TaskCenterView` 的页签要显示「待我处理」的红点，但之前只能靠各子面板
# `load()` 完再回调、或者各拉一次全量列表来数。页签一多就是 N 次全量请求，而且计数口径
# 容易和列表本身漂（列表分了组、去了重、排了已归档）。这里**一次算齐**，不新增权限码。
#
# ⚠️ 只输出「需要我动手」的计数 —— 红点 0 一律不显示是前端的事，后端只给真实数字。
# ---------------------------------------------------------------------------

# 「还需要我动手」的材料状态：待维护（没开始）/ 草稿（填了一半）/ 被退回（要改）。
# 已提交（在审或已归档）是等别人，不算待办；已作废更不算。
# 与前端 `utils/maintenanceStatus.ts::isPendingMaintenanceStatus` **同口径**。
_PENDING_ITEM_STATUSES = ("pending", "draft", "rejected")

# 配置记录里「已撤销」的那一种（`maintenance_assignment.status`，与档案状态无关）
_CANCELLED_ASSIGNMENT_STATUS = "cancelled"


def _is_pending_item_status(status: Any) -> bool:
    """`None` 也算待办 —— 配置了但还没生成材料的行，前端 `maintenanceCardState`
    同样把它判成 `pending`（待维护）。两边都漏掉 `None` 时红点会少算这类行。"""
    text = str(status or "").strip().lower()
    return text == "" or text in _PENDING_ITEM_STATUSES


async def count_my_pending_items(session: AsyncSession, *, principal: Principal) -> int:
    """本人「待我处理」的维护材料条数（服务端强制 `user_id = 本人`）。

    与「我维护的档案」列表**同一批数据**（同 `list_assignments` 的 `force_user_id` 通道），
    只是不取行、只数数：
    - 已归档档案下的材料不算（列表里也不出现，`visible_condition` 同源）；
    - 已撤销的配置不算（撤销 ≠ 待办）；
    - 只数 `pending / draft / rejected`（已提交是等别人）。
    - 再并入「我是成员的项目档案下、未派发的材料」合成行（Phase 92 §I.3，列表里也有）。
    """
    visible_condition = or_(
        MaintenanceItem.archive_id.is_(None),
        Archive.status != str(ArchiveStatus.ARCHIVED),
    )
    statuses = (
        await session.execute(
            select(MaintenanceItem.status)
            .select_from(MaintenanceAssignment)
            .join(
                MaintenanceItem,
                MaintenanceItem.assignment_id == MaintenanceAssignment.id,
                isouter=True,
            )
            .join(Archive, Archive.id == MaintenanceItem.archive_id, isouter=True)
            .where(
                MaintenanceAssignment.user_id == int(principal.user_id),
                MaintenanceAssignment.status != _CANCELLED_ASSIGNMENT_STATUS,
                visible_condition,
            )
        )
    ).scalars().all()
    count = sum(1 for status in statuses if _is_pending_item_status(status))
    # 合成行：元组是 `(item, archive_id, 我的角色, responsible_user_id)`
    member_rows = await list_member_project_materials(session, user_id=int(principal.user_id))
    count += sum(1 for row in member_rows if _is_pending_item_status(row[0].status))
    return count


async def count_pending_config_projects(session: AsyncSession, *, principal: Principal) -> int:
    """当前角色可见范围内、仍「待配置」的项目档案数（= 下发了但没有负责人）。

    语义与 `list_projects` 派生的 `project_status == 'pending_config'` **同源**
    （`_project_status`：`archive.status == draft` 且无 `owner_user_id`）。
    数据范围**直接复用 `list_projects`**（学院看本院 / 教研室看本室承接或本人立项 /
    超管全量），不在这里另写一套条件 —— 两套范围必然漂。
    """
    page_size = 100  # 后端 `/projects` 的分页上限
    first = await list_projects(session, principal=principal, page=1, page_size=page_size)
    total = int(first.get("total") or 0)
    items = list(first.get("items") or [])
    def _needs_config(row: dict[str, Any]) -> bool:
        project_status = str(row.get("project_status") or "")
        if project_status not in {"pending_config", "in_progress"}:
            return False
        return str(row.get("config_status") or "pending_config") != "configured"

    count = sum(1 for row in items if _needs_config(row))
    pages = min((total + page_size - 1) // page_size, 20)  # 兜底：最多数 2000 个项目
    for page in range(2, pages + 1):
        result = await list_projects(
            session, principal=principal, page=page, page_size=page_size
        )
        batch = result.get("items") or []
        if not batch:
            break
        count += sum(1 for row in batch if _needs_config(row))
    return count


async def workbench_summary(
    session: AsyncSession, *, principal: Principal
) -> dict[str, int]:
    """页签红点汇总（Phase 157）—— 三项**各自独立**，不要合并成一个「总数」。

    - `pending_review`：待我审核（口径在 `business.list_my_tasks`，端点层复用同一函数填，
      本服务不重复算，避免第二套审核范围）；
    - `pending_config`：项目档案里「待配置」的数量（教研「项目档案」页签用）；
    - `my_pending`：我在维护、且需要我动手的材料数量（「我维护的档案」页签用）。

    每项都是**当前调用者可见范围**内的真实数字，不含权限判断之外的口径调整。
    """
    return {
        "pending_review": 0,  # 端点层填（见 `workbench_summary` 端点）
        "pending_config": await count_pending_config_projects(session, principal=principal),
        "my_pending": await count_my_pending_items(session, principal=principal),
    }


_SELF_RECORD_DELETE_PERMISSIONS = frozenset({"maintenance:configure", "maintenance:override"})
_PROJECT_RECORD_DELETE_PERMISSIONS = frozenset(
    {"maintenance:project:dispatch", "maintenance:project:config", "maintenance:override"}
)
_TERMINAL_RECORD_STATUSES = frozenset({"archived", "void", "completed", "cancelled"})


def _can_delete_self_record(
    principal: Principal,
    *,
    archive_type: str | None,
    archive_status: str | None,
    assignment_status: str | None,
    item_status: str | None,
    has_assignment: bool,
    has_archive: bool,
) -> bool:
    """终态记录清理能力位（服务端唯一真源）。

    - 项目档案：`PROJECT` 且档案已归档 / 已撤销，调用项目记录永久删除；
    - 维护档案：配置已撤销或档案已归档 / 已撤销，调用本人配置记录删除；
    - 教师即使持 `maintenance:self:*` 也不放行，只给配置型管理员。
    """
    if principal.is_super:
        pass
    elif archive_type == str(ArchiveType.PROJECT):
        if not principal.has_permission(*_PROJECT_RECORD_DELETE_PERMISSIONS, require_all=False):
            return False
    elif not principal.has_permission(*_SELF_RECORD_DELETE_PERMISSIONS, require_all=False):
        return False

    terminal = any(
        str(value or "") in _TERMINAL_RECORD_STATUSES
        for value in (archive_status, assignment_status, item_status)
    )
    if not terminal:
        return False
    if archive_type == str(ArchiveType.PROJECT):
        return has_archive
    return has_assignment


def _assert_self_create_allowed(principal: Principal) -> None:
    """Phase 165H：**教师不能自建维护档案** —— 只有能配下级的角色可以。

    为什么不在端点层靠权限码解决：`maintenance:self:edit` 是教师「填报自己的材料」
    （保存 / 提交 / 撤销）用的，教师角色天然就有；拿它当自建开关，等于前端藏了入口、
    直连 `POST /maintenance/self/assignments` 照样能建。口径是「教师没有自建权」，
    所以按**管理员权限码**守门（与配置面板同一对码），不看 `data_scope`。

    允许：超管 / `maintenance:configure`（教研室管理员）/ `maintenance:override`（学院管理员）。
    """
    if principal.is_super or principal.has_permission(
        "maintenance:configure", "maintenance:override", require_all=False
    ):
        return
    raise forbidden(
        "教师不能自行新增维护档案，请由学院/教研室配置",
        ErrorCode.PERMISSION_DENIED,
    )


async def create_self_assignments(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """新增**本人**维护档案：主题下的表格可多选，留空 = 仅附件（只上传附件）。

    判重（Phase 165D）与配置页**同一份**：`(教师, 表, 学院, 教研室)` × 档案状态。

    | 情形 | 结果 |
    |---|---|
    | 正常在办（草稿档案 + 未完成材料） | `skipped` |
    | 审核中 / 已归档但材料没做完 / 配置已撤销档案还在 | `blocked` + 原因 |
    | 上一轮已结束（档案 archived / void / 已删） | 新建 —— 由 `_link_series` 另开 `draft` 周期档案 |

    Phase 64：创建时即把材料挂到**逻辑档案**，所以「我的档案」里立刻能看到。
    Phase 163A / 165D：**没有「复活」** —— 旧配置、旧材料、旧档案一个字段都不改。
    Phase 165H：**教师没有自建权** —— 只有超管 / `maintenance:configure` /
    `maintenance:override` 能调（服务层 guard，见 `_assert_self_create_allowed`）。
    """
    # Phase 165H：端点只校验 `maintenance:self:edit`（教师本来就有），必须在这里兜住
    # 「教师直连 API 自建」这条口子。
    _assert_self_create_allowed(principal)
    college_id, department_id = _self_org(principal)
    form_ids = [int(f) for f in (getattr(payload, "form_ids", None) or []) if int(f) > 0]
    # 截止留空 → 与配置页同一套兜底（学年/学期结束日期），缺配置直接 400
    deadline = getattr(payload, "deadline", None) or await _deadline_default(
        session, int(payload.year), int(getattr(payload, "term", 0) or 0)
    )

    async def _link_series(target: MaintenanceItem, form_obj: ArchiveForm | None) -> None:
        """把材料挂到 series 档案上（Phase 165F：与另两个建档入口共用同一份周期逻辑）。

        旧档案已归档 / 已作废 / 审核中 → 另开 `draft` 周期档案（`series_key` 追
        `:cycle=<item_id>`、编号 `.I / .II`），旧档案只读。
        """
        category_id = (
            int(form_obj.category_id)
            if form_obj is not None and form_obj.category_id
            else await _fallback_category(session)
        )
        archive = await _get_or_create_item_series_archive(
            session,
            principal=principal,
            item=target,
            form=form_obj,
            meta=meta,
            category_id=category_id,
            name=form_obj.name if form_obj is not None else "维护档案（仅附件）",
        )
        target.archive_id = int(archive.id)
        # Phase 68：维护档案年度记录只有三态（无 `locked`）
        if str(target.status) not in ("draft", "finalized", "cancelled"):
            target.status = "draft"
        await session.flush()

    created_ids: list[int] = []
    repaired_ids: list[int] = []
    #: Phase 165D：挡路的旧账（已提交 / 审核中 / 归档但材料没做完…），逐条给原因
    blocked_details: list[dict[str, Any]] = []
    skipped = 0
    # Phase 165I: 表格顺序也必须确定，否则两个多选请求反序取 scope 锁会死锁。
    ordered_form_ids: list[int | None] = [
        int(f) for f in sorted(dict.fromkeys(form_ids))
    ]
    for form_id in ordered_form_ids or [None]:
        form = None
        if form_id is not None:
            form = await session.get(ArchiveForm, form_id)
            if form is None:
                raise bad_request("维护的表不存在", ErrorCode.INVALID_PARAMETER)
        target_form_id = form.id if form is not None else None
        # Phase 165E：同一维护范围的「检查 + 创建」串行化（与配置页同一把锁、同一个 key）
        await _lock_maintenance_scope(
            session,
            teacher_id=int(principal.user_id),
            form_id=target_form_id,
            college_id=college_id,
            department_id=department_id,
        )

        # Phase 165D / 165H：与配置页**同一份**判据（不是各写一套），且**在自愈之前**。
        # 已撤销的配置 / 已归档的旧档案都不再特殊对待：判据只看「这个范围下还有没有能用的档案」。
        hit = await find_blocking_maintenance_scope(
            session,
            teacher_id=int(principal.user_id),
            form_id=target_form_id,
            college_id=college_id,
            department_id=department_id,
        )
        if is_blocking(hit):
            if is_healthy_in_progress(hit):
                # 正常在办 → 幂等跳过
                skipped += 1
            else:
                blocked_details.append(
                    blocking_detail(
                        user_id=int(principal.user_id),
                        form_id=target_form_id,
                        hit=hit,
                    )
                )
            continue

        existing = await repo.assignment_find_self(
            session, user_id=int(principal.user_id), form_id=target_form_id
        )
        if existing is not None:
            existing_item = await _assignment_item(session, int(existing.id))
            # Phase 98 §2：**active 配置但 item 缺失** → 自愈（先回填、再补建），不算复活。
            # Phase 165H：挪到 scope 判定之后 —— 有别的 open 档案时不再走这里，
            # 否则会补出一条绕过判重的重复材料。这是本函数唯一还读 `existing` 的地方。
            if str(existing.status) == "active" and existing_item is None:
                target_year = int(payload.year)
                target_term = int(getattr(payload, "term", 0) or 0)
                candidate = await session.scalar(
                    select(MaintenanceItem)
                    .where(
                        MaintenanceItem.user_id == int(principal.user_id),
                        (
                            MaintenanceItem.form_id.is_(None)
                            if target_form_id is None
                            else MaintenanceItem.form_id == int(target_form_id)
                        ),
                        MaintenanceItem.year == target_year,
                        MaintenanceItem.assignment_id.is_(None),
                        MaintenanceItem.status != "cancelled",
                    )
                    .order_by(MaintenanceItem.id.desc())
                    .limit(1)
                )
                existing.year = target_year
                existing.term = target_term
                existing.deadline = deadline
                if candidate is not None:
                    candidate.assignment_id = int(existing.id)
                    candidate.term = target_term
                    candidate.deadline = deadline
                    repaired_item = candidate
                else:
                    repaired_item = await repo.item_create(
                        session,
                        assignment_id=existing.id,
                        form_id=target_form_id,
                        form_version_id=None,
                        entry_id=existing.entry_id,
                        user_id=int(principal.user_id),
                        college_id=college_id,
                        department_id=department_id,
                        year=target_year,
                        term=target_term,
                        status="draft",
                        deadline=deadline,
                    )
                await session.flush()
                await _link_series(repaired_item, form)
                repaired_ids.append(int(repaired_item.id))
                await _config_audit(
                    session,
                    principal,
                    OperationType.UPDATE,
                    assignment_id=int(existing.id),
                    action="self_repair",
                    detail={
                        "form_id": target_form_id,
                        "year": target_year,
                        "term": target_term,
                        "deadline": str(deadline) if deadline else None,
                        "repaired_item_id": int(repaired_item.id),
                        "repaired_by": "backfill" if candidate is not None else "create_item",
                    },
                    meta=meta,
                )
                continue

        # 无阻挡 → 新建配置 + 材料；`_link_series` 负责「上一轮已结束就另开周期档案」。

        assignment = await repo.assignment_create(
            session,
            department_task_id=None,
            user_id=int(principal.user_id),
            form_id=form.id if form is not None else None,
            form_version_id=None,
            entry_id=None,
            year=int(payload.year),
            term=int(getattr(payload, "term", 0) or 0),
            copies=int(getattr(payload, "copies", 1) or 1),
            required=bool(getattr(payload, "required", True)),
            deadline=deadline,
            effective_from=None,
            effective_to=None,
            status="active",
            created_by=int(principal.user_id),
            remark=getattr(payload, "remark", None),
        )
        await session.flush()
        item = await repo.item_create(
            session,
            assignment_id=assignment.id,
            form_id=form.id if form is not None else None,
            form_version_id=None,
            entry_id=None,
            user_id=int(principal.user_id),
            college_id=college_id,
            department_id=department_id,
            year=int(payload.year),
            term=int(getattr(payload, "term", 0) or 0),
            # Phase 64：维护档案年度记录直接以 `draft` 起（不再走 pending→submitted 旧链路）
            status="draft",
            deadline=deadline,
        )
        await session.flush()
        await _link_series(item, form)
        created_ids.append(int(item.id))
        await _config_audit(
            session,
            principal,
            OperationType.CREATE,
            assignment_id=int(assignment.id),
            action="self_create",
            detail={
                "form_id": form.id if form is not None else None,
                "year": int(payload.year),
                "term": int(getattr(payload, "term", 0) or 0),
                "deadline": str(deadline) if deadline else None,
            },
            meta=meta,
        )
    return {
        "created": len(created_ids),
        # Phase 163A：复活彻底移除 —— `revived` 恒 0，仅留字段给老前端读不炸。
        # 自愈条目单列 `repaired`（Phase 98 §2：自愈**不是**复活，也不是 skipped）。
        "revived": 0,
        "repaired": len(repaired_ids),
        "skipped": skipped,
        # Phase 165D：与配置页同一口径 —— 正常在办记 skipped，旧账挡路记 blocked + 原因
        "blocked": len(blocked_details),
        "blocked_details": blocked_details,
        "items": created_ids + repaired_ids,
    }


async def get_self_assignment_detail(
    session: AsyncSession, *, principal: Principal, assignment_id: int
) -> dict[str, Any]:
    """本人维护档案详情（含审计历史）；非本人 403。"""
    assignment = _assert_self_assignment(
        principal, await repo.assignment_get(session, assignment_id)
    )
    item = await _assignment_item(session, assignment_id)
    user = await session.get(SysUser, int(assignment.user_id))
    form = await session.get(ArchiveForm, assignment.form_id) if assignment.form_id else None
    theme_name = None
    if form is not None:
        trow = (
            await session.execute(
                select(ArchiveCategory.name)
                .join(FormCatalogTopic, FormCatalogTopic.topic_id == ArchiveCategory.id)
                .where(FormCatalogTopic.form_id == form.id)
                .order_by(FormCatalogTopic.id)
                .limit(1)
            )
        ).first()
        theme_name = trow[0] if trow else None
    from app.schemas.maintenance import MaintenanceAssignmentRow

    row = MaintenanceAssignmentRow(
        assignment_id=int(assignment.id),
        item_id=int(item.id) if item is not None else None,
        item_status=item.status if item is not None else None,
        user_id=int(assignment.user_id),
        user_name=user.real_name if user is not None else None,
        theme_code=form.theme_code if form is not None else None,
        theme_name=theme_name,
        form_id=int(assignment.form_id) if assignment.form_id else None,
        display_no=form.display_no if form is not None else None,
        form_name=form.name if form is not None else None,
        year=int(assignment.year),
        term=int(assignment.term),
        deadline=assignment.deadline,
        copies=int(assignment.copies),
        required=bool(assignment.required),
        remark=getattr(assignment, "remark", None),
        status=assignment.status,
        archive_id=int(item.archive_id) if item is not None and item.archive_id else None,
    )
    return {
        **row.model_dump(),
        "submitted_at": item.submitted_at if item is not None else None,
        "reject_reason": item.reject_reason if item is not None else None,
        "history": await _assignment_history(session, assignment_id),
    }


async def update_self_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    payload: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """改**本人**维护档案的截止时间 / 说明（其余字段不可改）。"""
    assignment = _assert_self_assignment(
        principal, await repo.assignment_get(session, assignment_id)
    )
    item = await _assignment_item(session, assignment_id)

    had_payload = dict(payload.model_dump(exclude_unset=True))
    if not had_payload:
        raise bad_request("没有需要修改的内容（只允许截止时间与说明）", ErrorCode.INVALID_PARAMETER)
    old_deadline = assignment.deadline
    changed_deadline = False
    if getattr(payload, "clear_deadline", False):
        new_deadline = await _deadline_default(session, int(assignment.year), int(assignment.term))
        assignment.deadline = new_deadline
        changed_deadline = new_deadline != old_deadline
    elif payload.deadline is not None and payload.deadline != old_deadline:
        assignment.deadline = payload.deadline
        changed_deadline = True
    if payload.remark is not None:
        assignment.remark = payload.remark
    if item is not None and changed_deadline:
        item.deadline = assignment.deadline
    await session.flush()

    await _config_audit(
        session,
        principal,
        OperationType.UPDATE,
        assignment_id=assignment_id,
        action="self_config_update",
        detail={
            "deadline": str(assignment.deadline) if assignment.deadline else None,
            "old_deadline": str(old_deadline) if old_deadline else None,
            "remark": assignment.remark,
        },
        meta=meta,
    )
    return {
        "assignment_id": int(assignment.id),
        "deadline": str(assignment.deadline) if assignment.deadline else None,
        "remark": assignment.remark,
    }


async def cancel_self_assignment(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    meta: dict[str, Any],
    reason: str | None = None,
) -> dict[str, Any]:
    """撤销**本人**维护档案 = **整档全删**（Phase 163）。

    与配置页通道共用 `_revoke_or_cancel`，只多两道本人向的闸：

    1. 学院下发的项目配置，教研职权不能撤销（2026-10-05 既有口径，原样保留）；
    2. 档案里只要有**一份别人的材料**就 403 —— 默认不让教师连带删别人的东西。
       管理员按组织范围放行（`cancel_assignment`）。

    维护档案**不再**受「已提交 / 已归档不能撤销」「至少留一份材料」限制：撤销现在就是
    物理删除，那两条（Phase 98 §5.1 / §5.3）只在项目档案分支（`_legacy_cancel`）里保留。
    幂等：档案已不在 → 200 `already_revoked`。
    """
    reason_text = (reason or "").strip()
    if not reason_text:
        raise bad_request("请填写撤销原因", ErrorCode.INVALID_PARAMETER)
    assignment = await repo.assignment_get(session, assignment_id)
    if assignment is None:
        # Phase 163 §2.5：配置已不在 = 目标状态已达成 → 200，不 404、不 500。
        # 不泄露信息（不存在的 id 与「已删掉的自己的 id」返回一样）。
        return {
            "archive_id": None,
            "archive_no": None,
            "already_revoked": True,
            "revoked": True,
            "assignments": 0,
            "materials": 0,
            "files_removed": 0,
            "source": "self",
        }
    _assert_self_assignment(principal, assignment)
    item = await _assignment_item(session, assignment_id)
    # 2026-10-05（需求）：**学院下发的项目配置，教研职权不能撤销**（只能学院/超管处理）。
    if item is not None and getattr(item, "archive_id", None) and not principal.is_super:
        _archive = await session.get(Archive, int(getattr(item, "archive_id")))
        _batch = (
            await session.get(TaskBatch, int(_archive.project_id))
            if _archive is not None and _archive.project_id
            else None
        )
        if (
            _archive is not None
            and str(_archive.archive_type) == str(ArchiveType.PROJECT)
            and await _batch_created_by_college(session, _batch)
        ):
            raise forbidden(
                "该项目由学院下发，教研室不能撤销（请联系学院处理）",
                ErrorCode.PERMISSION_DENIED,
            )
    return await _revoke_or_cancel(
        session,
        principal=principal,
        assignment=assignment,
        item=item,
        reason=reason_text,
        source="self",
        meta=meta,
        deny_others=True,
    )


async def delete_self_assignment_record(
    session: AsyncSession,
    *,
    principal: Principal,
    assignment_id: int,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """删除**本人**维护档案的**记录**（只删记录，不动已归档档案）。

    2026-10-05（需求）：撤销只是把状态改成 `cancelled`，记录仍留在「我维护的档案」列表里，
    教师需要一个手动清理入口；删除只解除与档案的关联（FK `ON DELETE SET NULL`），
    档案本体完整保留。仅已撤销 / 已归档 / 已完成的记录可删，不可恢复。
    """
    _assert_self_create_allowed(principal)
    assignment = _assert_self_assignment(
        principal, await repo.assignment_get(session, assignment_id)
    )
    item = await _assignment_item(session, assignment_id)
    status = str(item.status) if item is not None else str(assignment.status)
    if status not in ("cancelled", "archived", "completed"):
        raise bad_request(
            "只有已撤销 / 已归档的记录可以删除；进行中的请先撤销",
            ErrorCode.INVALID_PARAMETER,
        )
    archive_id = int(item.archive_id) if item is not None and item.archive_id else None
    # Phase 98 §5.2：材料已有档案 → **不删材料**，只解链；无档案才连材料一起删
    item_kept = bool(item is not None and archive_id)
    _emit_task_center(session, item, action="deleted")
    if item is not None:
        if item_kept:
            item.assignment_id = None
        else:
            await session.delete(item)
    await session.delete(assignment)
    await session.flush()
    await _config_audit(
        session,
        principal,
        OperationType.DELETE,
        assignment_id=assignment_id,
        action="self_delete_record",
        detail={
            "user_id": int(principal.user_id),
            "archive_id": archive_id,
            "item_kept": item_kept,
            "unlinked": item_kept,
        },
        meta=meta,
    )
    return {"assignment_id": assignment_id, "deleted": True, "archive_kept": archive_id}


__all__ = [
    "ARCHIVE_MODES",
    "demote_member_ready_without_file",
    "mode_flags",
    "cancel_assignment",
    "cancel_self_assignment",
    "revoke_archive",
    "revoke_maintenance_archive_core",
    "void_maintenance_archive",
    "void_self_maintenance_archive",
    "delete_assignment_record",
    "delete_self_assignment_record",
    "remind_assignment",
    "reassign_assignment",
    "get_assignment_detail",
    "list_entries",
    "get_entry",
    "create_entry",
    "update_entry",
    "delete_entry",
    "create_batch",
    "publish_batch",
    "list_batches",
    "get_batch",
    "batch_progress",
    "list_department_tasks",
    "accept_department_task",
    "department_task_progress",
    "create_assignments",
    # Phase 165B：维护范围的统一判重（两个入口共用；判据在 `maintenance_dedupe`）
    "find_blocking_maintenance_scope",
    "update_assignment",
    "list_assignments",
    # Phase 53：「我维护的档案」（本人自服务）与配置页角色范围
    "list_self_assignments",
    "create_self_assignments",
    "get_self_assignment_detail",
    "update_self_assignment",
    "cancel_self_assignment",
    "list_my_items",
    "my_summary",
    "start_fill_item",
    "ensure_archive_for_item",
    "submit_item",
    "create_college_direct",
    # Phase 34：档案体系重构（维护档案管理员操作 + 项目档案）
    "override_item",
    "list_projects",
    "create_project",
    "configure_project",
    "get_project_config",
    "patch_project_config",
    "project_config_capabilities",
    "CONFIG_TRACKED_FIELDS",
    "CONFIG_LOCKING_SOURCES",
    "CONFIG_STATUSES",
    # Phase 37：维护档案到期自动归档（Celery 每日任务）
    "auto_archive_due",
    "auto_submit_due",
    "list_project_members",
    "mark_member_ready",
    "owner_submit_project",
    "reopen_project_members",
]
