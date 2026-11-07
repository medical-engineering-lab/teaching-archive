"""年度任务仓储：任务汇总与任务项、有效档案计数与应用侧查询。

只做数据访问；完成率与状态派生由 Service 的纯函数决定。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import Archive, ArchiveVersion
from app.models.enums import TaskItemStatus
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem


def _task_query(
    *,
    year: int | None = None,
    term: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    topic_id: int | None = None,
    status: str | None = None,
    has_item_for_user: int | None = None,
    responsible_user_id: int | None = None,
    overdue_only: bool = False,
    needs_attention: bool = False,
    scope_org_ids: list[int] | None = None,
) -> Select[tuple[ArchiveAnnualTask]]:
    stmt = select(ArchiveAnnualTask).where(ArchiveAnnualTask.deleted_at.is_(None))
    if year is not None:
        stmt = stmt.where(ArchiveAnnualTask.year == year)
    if term is not None:
        stmt = stmt.where(ArchiveAnnualTask.term == term)
    # 2026-10-01 修复：**默认数据范围与「数据扩充」必须取 OR**。
    # 原实现把 college_id/department_id 的条件与例外条件分别 where（AND），
    # 于是只要配了扩充，本院和外院的条件互相矛盾 → 任务列表直接变空。
    scope_conditions: list[Any] = []
    if college_id is not None:
        scope_conditions.append(ArchiveAnnualTask.college_id == college_id)
    if department_id is not None:
        scope_conditions.append(ArchiveAnnualTask.department_id == department_id)
    if category_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.category_id == category_id)
    if topic_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.topic_id == topic_id)
    if status is not None:
        stmt = stmt.where(ArchiveAnnualTask.status == status)
    if has_item_for_user is not None:
        # 教师视角：任务是组织级的，只列出自己负责的任务项所属任务（与扩充取 OR）。
        scope_conditions.append(
            ArchiveAnnualTask.id.in_(
                select(ArchiveAnnualTaskItem.task_id).where(
                    ArchiveAnnualTaskItem.responsible_user_id == has_item_for_user,
                    ArchiveAnnualTaskItem.deleted_at.is_(None),
                )
            )
        )
    if responsible_user_id is not None:
        # 6.4 负责人筛选：含该负责人任务项的任务。
        stmt = stmt.where(
            ArchiveAnnualTask.id.in_(
                select(ArchiveAnnualTaskItem.task_id).where(
                    ArchiveAnnualTaskItem.responsible_user_id == responsible_user_id,
                    ArchiveAnnualTaskItem.deleted_at.is_(None),
                )
            )
        )
    if overdue_only:
        # 6.4 逾期筛选：重算领域标记的逾期任务（含逾期未提交项）。
        stmt = stmt.where(ArchiveAnnualTask.status == "overdue")
    if needs_attention:
        # 2026-10-01：只看需要处理的任务（有待审核 / 已退回 / 逾期）
        stmt = stmt.where(
            or_(
                ArchiveAnnualTask.reviewing_count > 0,
                ArchiveAnnualTask.rejected_count > 0,
                ArchiveAnnualTask.overdue_count > 0,
            )
        )
    if scope_org_ids:
        # 4.4 数据范围例外：任务所属学院或教研室命中例外节点即可见（OR 并入默认范围）。
        scope_conditions.append(ArchiveAnnualTask.college_id.in_(scope_org_ids))
        scope_conditions.append(ArchiveAnnualTask.department_id.in_(scope_org_ids))
    if scope_conditions:
        stmt = stmt.where(or_(*scope_conditions))
    return stmt.order_by(ArchiveAnnualTask.year.desc(), ArchiveAnnualTask.id.asc())


async def list_tasks(
    session: AsyncSession,
    *,
    year: int | None = None,
    term: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    topic_id: int | None = None,
    status: str | None = None,
    has_item_for_user: int | None = None,
    responsible_user_id: int | None = None,
    overdue_only: bool = False,
    needs_attention: bool = False,
    scope_org_ids: list[int] | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ArchiveAnnualTask], int]:
    stmt = _task_query(
        year=year,
        term=term,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        topic_id=topic_id,
        status=status,
        has_item_for_user=has_item_for_user,
        responsible_user_id=responsible_user_id,
        overdue_only=overdue_only,
        needs_attention=needs_attention,
        scope_org_ids=scope_org_ids,
    )
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    result = await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
    return list(result.scalars().all()), int(total)


async def list_all_tasks(
    session: AsyncSession,
    *,
    year: int | None = None,
    term: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    status: str | None = None,
    has_item_for_user: int | None = None,
    scope_org_ids: list[int] | None = None,
) -> list[ArchiveAnnualTask]:
    stmt = _task_query(
        year=year,
        term=term,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        status=status,
        has_item_for_user=has_item_for_user,
        scope_org_ids=scope_org_ids,
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_tasks_by_ids(
    session: AsyncSession, task_ids: list[int]
) -> dict[int, ArchiveAnnualTask]:
    """批量取未删除任务，供审核链可见性过滤避免 N+1。"""
    if not task_ids:
        return {}
    stmt = select(ArchiveAnnualTask).where(
        ArchiveAnnualTask.id.in_(task_ids),
        ArchiveAnnualTask.deleted_at.is_(None),
    )
    rows = (await session.execute(stmt)).scalars().all()
    return {int(row.id): row for row in rows}


async def get_task_by_id(session: AsyncSession, task_id: int) -> ArchiveAnnualTask | None:
    stmt = select(ArchiveAnnualTask).where(
        ArchiveAnnualTask.id == task_id, ArchiveAnnualTask.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_task_by_scope(
    session: AsyncSession,
    *,
    year: int,
    category_id: int,
    college_id: int,
    department_id: int,
    term: int = 0,
) -> ArchiveAnnualTask | None:
    stmt = select(ArchiveAnnualTask).where(
        ArchiveAnnualTask.year == year,
        ArchiveAnnualTask.term == term,
        ArchiveAnnualTask.category_id == category_id,
        ArchiveAnnualTask.college_id == college_id,
        ArchiveAnnualTask.department_id == department_id,
        ArchiveAnnualTask.deleted_at.is_(None),
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_task_by_topic_scope(
    session: AsyncSession,
    *,
    year: int,
    term: int,
    topic_id: int,
    college_id: int,
    department_id: int,
) -> ArchiveAnnualTask | None:
    """按「学年+学期+主题+组织」查任务（6.5 发布向导的幂等键）。"""
    stmt = (
        select(ArchiveAnnualTask)
        .where(
            ArchiveAnnualTask.year == year,
            ArchiveAnnualTask.term == term,
            ArchiveAnnualTask.topic_id == topic_id,
            ArchiveAnnualTask.college_id == college_id,
            ArchiveAnnualTask.department_id == department_id,
            ArchiveAnnualTask.deleted_at.is_(None),
        )
        # 2026-09-30 修复：幂等键相同的任务可能存在多条（历史上「生成任务」与
        # 「发布任务」两个入口各建过一次）。原用 scalar_one_or_none() 会抛
        # MultipleResultsFound → 发布任务接口 500。改为取最早的一条，保持幂等。
        .order_by(ArchiveAnnualTask.id.asc())
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalars().first()


async def kinds_for_items(session: AsyncSession, item_ids: list[int]) -> dict[int, str]:
    """任务项 id → 所属任务类型（ANNUAL / ADHOC），供档案列表「来源」细分使用。"""
    if not item_ids:
        return {}
    stmt = (
        select(ArchiveAnnualTaskItem.id, ArchiveAnnualTask.kind)
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .where(ArchiveAnnualTaskItem.id.in_(item_ids))
    )
    rows = (await session.execute(stmt)).all()
    return {int(item_id): str(kind or "ANNUAL") for item_id, kind in rows}


async def create_task(session: AsyncSession, **fields: Any) -> ArchiveAnnualTask:
    record = ArchiveAnnualTask(**fields)
    session.add(record)
    await session.flush()
    return record


async def list_items(
    session: AsyncSession, task_id: int, *, status: str | None = None
) -> list[ArchiveAnnualTaskItem]:
    stmt = select(ArchiveAnnualTaskItem).where(
        ArchiveAnnualTaskItem.task_id == task_id,
        ArchiveAnnualTaskItem.deleted_at.is_(None),
    )
    if status is not None:
        stmt = stmt.where(ArchiveAnnualTaskItem.status == status)
    stmt = stmt.order_by(ArchiveAnnualTaskItem.item_no.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_item(session: AsyncSession, item_id: int) -> ArchiveAnnualTaskItem | None:
    stmt = select(ArchiveAnnualTaskItem).where(
        ArchiveAnnualTaskItem.id == item_id, ArchiveAnnualTaskItem.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def items_by_ids(
    session: AsyncSession, item_ids: list[int]
) -> list[ArchiveAnnualTaskItem]:
    if not item_ids:
        return []
    stmt = select(ArchiveAnnualTaskItem).where(
        ArchiveAnnualTaskItem.id.in_(item_ids), ArchiveAnnualTaskItem.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def max_item_no(session: AsyncSession, task_id: int) -> int:
    """该任务已用过的最大 item_no（**含软删除行**）。

    P1 修复：唯一约束 `uq_task_item_no(task_id, item_no)` 是**全表唯一**，
    而原实现过滤了 `deleted_at IS NULL`。若某任务项被软删（如任务 4 的 item_no=1），
    max 会回落到 0，新项被分配同一个号 → UniqueViolationError → 接口 500。
    这里刻意不复用已删除的号：审计日志里「任务项 N」的引用不会产生歧义。
    """
    value = await session.scalar(
        select(func.max(ArchiveAnnualTaskItem.item_no)).where(
            ArchiveAnnualTaskItem.task_id == task_id,
        )
    )
    return int(value or 0)


async def create_item(session: AsyncSession, **fields: Any) -> ArchiveAnnualTaskItem:
    record = ArchiveAnnualTaskItem(**fields)
    session.add(record)
    await session.flush()
    return record


async def archive_counts_by_item(
    session: AsyncSession, item_ids: list[int]
) -> dict[int, int]:
    """统计每个任务项下的有效档案数。

    有效档案 = 未软删除、状态非 `void`，且至少有一个未删除版本。
    """
    if not item_ids:
        return {}
    has_version = (
        select(ArchiveVersion.id)
        .where(
            ArchiveVersion.archive_id == Archive.id,
            ArchiveVersion.deleted_at.is_(None),
        )
        .exists()
    )
    stmt = (
        select(Archive.task_item_id, func.count())
        .where(
            Archive.task_item_id.in_(item_ids),
            Archive.deleted_at.is_(None),
            Archive.status != "void",
            has_version,
        )
        .group_by(Archive.task_item_id)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


async def list_tasks_for_user(
    session: AsyncSession, user_id: int, *, year: int | None = None, status: str | None = None
) -> list[ArchiveAnnualTask]:
    """教师视角：列出自己负责任务项所属的组织级任务。"""
    return await list_all_tasks(
        session, year=year, status=status, has_item_for_user=user_id
    )


async def list_reviewable_items(
    session: AsyncSession,
    *,
    college_id: int | None = None,
    department_id: int | None = None,
    exclude_user_id: int | None = None,
    limit: int = 100,
    scope_org_ids: list[int] | None = None,
) -> list[ArchiveAnnualTaskItem]:
    """待我审核（Phase 23 A3 过渡实现）：数据范围内、处于 submitted/reviewing 的任务项。

    - 组织过滤由调用方按数据范围传入（任务为组织级，任务项随任务）；
    - `scope_org_ids`：**数据范围例外**节点（学院或教研室命中即可见，4.4）；
    - 排除本人负责项（服务端禁止自审），并按提交时间升序（先提交先审）。
    """
    stmt = (
        select(ArchiveAnnualTaskItem)
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .where(
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTask.deleted_at.is_(None),
            ArchiveAnnualTaskItem.status.in_(
                [str(TaskItemStatus.SUBMITTED), str(TaskItemStatus.REVIEWING)]
            ),
        )
    )
    if college_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.college_id == college_id)
    if department_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.department_id == department_id)
    if scope_org_ids:
        stmt = stmt.where(
            or_(
                ArchiveAnnualTask.college_id.in_(scope_org_ids),
                ArchiveAnnualTask.department_id.in_(scope_org_ids),
            )
        )
    if exclude_user_id is not None:
        stmt = stmt.where(ArchiveAnnualTaskItem.responsible_user_id != exclude_user_id)
    stmt = stmt.order_by(
        ArchiveAnnualTaskItem.submitted_at.asc().nulls_last(), ArchiveAnnualTaskItem.id.asc()
    ).limit(min(limit, 500))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_items_assigned_by(
    session: AsyncSession, user_id: int
) -> list[ArchiveAnnualTaskItem]:
    """列出某个用户发布的任务项，供「我发布的任务」板块使用。"""
    stmt = (
        select(ArchiveAnnualTaskItem)
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .where(
            ArchiveAnnualTaskItem.assigned_by == user_id,
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTask.deleted_at.is_(None),
        )
        .order_by(
            ArchiveAnnualTask.year.desc(),
            ArchiveAnnualTask.id.desc(),
            ArchiveAnnualTaskItem.item_no.asc(),
        )
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_items_for_user(
    session: AsyncSession, user_id: int, *, status: str | None = None
) -> list[ArchiveAnnualTaskItem]:
    stmt = select(ArchiveAnnualTaskItem).where(
        ArchiveAnnualTaskItem.responsible_user_id == user_id,
        ArchiveAnnualTaskItem.deleted_at.is_(None),
    )
    if status is not None:
        stmt = stmt.where(ArchiveAnnualTaskItem.status == status)
    stmt = stmt.order_by(ArchiveAnnualTaskItem.deadline.asc().nulls_last())
    result = await session.execute(stmt)
    return list(result.scalars().all())


# 「未完成任务项」= 排除 completed / waived / cancelled 的有效任务项（Phase 23 阶段四 4.1）
_UNFINISHED_ITEM_STATUSES = (
    str(TaskItemStatus.PENDING),
    str(TaskItemStatus.OVERDUE),
    str(TaskItemStatus.SUBMITTED),
    str(TaskItemStatus.REVIEWING),
    str(TaskItemStatus.REJECTED),
)


async def count_unfinished_items_for_user(session: AsyncSession, user_id: int) -> int:
    """某负责人名下未完成的任务项数（人员删除前的交接前置检查）。"""
    stmt = (
        select(func.count())
        .select_from(ArchiveAnnualTaskItem)
        .where(
            ArchiveAnnualTaskItem.responsible_user_id == user_id,
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTaskItem.status.in_(_UNFINISHED_ITEM_STATUSES),
        )
    )
    return int(await session.scalar(stmt) or 0)
