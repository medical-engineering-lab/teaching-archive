"""站内通知仓储（Phase 16.6）。

只做数据访问，不做权限决策：所有「限本人」的过滤由调用方（Service）通过 `user_id` 参数传入。

写入统一走 `create_many`：使用 PostgreSQL `INSERT ... ON CONFLICT DO NOTHING`，
配合 `(user_id, dedup_key)` 部分唯一索引实现**幂等**——扫描任务重复执行、
审核事件重复触发都不会产生重复通知。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

from sqlalchemy import CursorResult, and_, delete, distinct, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.category import ArchiveCategory
from app.models.enums import TaskItemStatus
from app.core.events import queue_event
from app.models.notification import Notification
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
from app.models.user import Permission, Role, RolePermission, User, UserRole

# 扫描候选：尚未提交（未提交/逾期）的任务项；已提交及之后的状态由审核流程负责提醒
_REMINDABLE_ITEM_STATUSES = (str(TaskItemStatus.PENDING), str(TaskItemStatus.OVERDUE))


def _rowcount(result: Any) -> int:
    """DML 影响行数：把 AsyncSession.execute 的 Result 收窄为 CursorResult。"""
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def create_many(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """批量插入通知，冲突（同接收人 + 同幂等键）直接忽略。返回实际插入条数。"""
    if not rows:
        return 0
    stmt = pg_insert(Notification).values(rows).on_conflict_do_nothing()
    result = await session.execute(stmt)
    await session.flush()
    inserted = _rowcount(result)
    if inserted:
        # Phase 59：通知是「有人动了数据」的统一信号 —— 写库后挂一条实时事件，
        # 事务 `after_commit` 才真正 publish（回滚自动丢弃），前端据此刷新铃铛/待办/待审。
        user_ids = {
            int(row["user_id"]) for row in rows if row.get("user_id") is not None
        }
        if user_ids:
            queue_event(
                session,
                topic="notifications",
                action="created",
                entity="notification",
                user_ids=frozenset(user_ids),
            )
    return inserted


async def list_for_user(
    session: AsyncSession,
    *,
    user_id: int,
    is_read: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Notification], int]:
    """个人通知分页：未读优先，再按时间倒序。"""
    conditions = [Notification.user_id == user_id]
    if is_read is not None:
        conditions.append(Notification.is_read.is_(is_read))
    total = int(
        (await session.execute(select(func.count()).select_from(Notification).where(*conditions)))
        .scalar_one()
    )
    stmt = (
        select(Notification)
        .where(*conditions)
        .order_by(Notification.is_read.asc(), Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list((await session.execute(stmt)).scalars().all())
    return items, total


async def count_unread(session: AsyncSession, *, user_id: int) -> int:
    stmt = select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id, Notification.is_read.is_(False)
    )
    return int((await session.execute(stmt)).scalar_one())


async def count_unread_by_type(session: AsyncSession, *, user_id: int) -> dict[str, int]:
    stmt = (
        select(Notification.type, func.count())
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .group_by(Notification.type)
    )
    return {str(row[0]): int(row[1]) for row in (await session.execute(stmt)).all()}


async def get_owned(
    session: AsyncSession, *, notification_id: int, user_id: int
) -> Notification | None:
    """按 id 取本人通知；非本人返回 None（调用方转 404，不泄露存在性）。"""
    stmt = select(Notification).where(
        Notification.id == notification_id, Notification.user_id == user_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def mark_all_read(session: AsyncSession, *, user_id: int, read_at: dt.datetime) -> int:
    stmt = (
        update(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=read_at)
    )
    result = await session.execute(stmt)
    await session.flush()
    return _rowcount(result)


async def existing_dedup_keys(
    session: AsyncSession, *, user_id: int, keys: list[str]
) -> set[str]:
    """批量查询已存在的幂等键（用于构造插入行前先过滤，减少无效写入）。"""
    if not keys:
        return set()
    stmt = select(Notification.dedup_key).where(
        Notification.user_id == user_id,
        Notification.dedup_key.in_(keys),
    )
    return {str(v) for v in (await session.execute(stmt)).scalars().all() if v}


async def reminder_candidates(
    session: AsyncSession,
    *,
    before: dt.date,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """待提醒任务项：未删除、负责人非空、状态未提交、截止日不晚于 `before`。"""
    stmt = (
        select(
            ArchiveAnnualTaskItem.id.label("item_id"),
            ArchiveAnnualTaskItem.title.label("title"),
            ArchiveAnnualTaskItem.item_no.label("item_no"),
            ArchiveAnnualTaskItem.deadline.label("deadline"),
            ArchiveAnnualTaskItem.status.label("status"),
            ArchiveAnnualTaskItem.responsible_user_id.label("responsible_user_id"),
            ArchiveAnnualTask.category_id.label("category_id"),
            ArchiveCategory.name.label("category_name"),
            ArchiveAnnualTask.year.label("year"),
            ArchiveAnnualTask.term.label("term"),
            ArchiveAnnualTask.college_id.label("college_id"),
            ArchiveAnnualTask.department_id.label("department_id"),
        )
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .outerjoin(ArchiveCategory, ArchiveCategory.id == ArchiveAnnualTask.category_id)
        .where(
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTask.deleted_at.is_(None),
            ArchiveAnnualTaskItem.responsible_user_id.is_not(None),
            ArchiveAnnualTaskItem.status.in_(_REMINDABLE_ITEM_STATUSES),
            ArchiveAnnualTaskItem.deadline.is_not(None),
            ArchiveAnnualTaskItem.deadline <= before,
        )
        .order_by(ArchiveAnnualTaskItem.deadline.asc(), ArchiveAnnualTaskItem.id.asc())
        .limit(limit)
    )
    return [dict(row._mapping) for row in (await session.execute(stmt)).all()]


async def items_with_task(
    session: AsyncSession, *, item_ids: list[int]
) -> list[dict[str, Any]]:
    """手动催办用：取任务项及其所属任务的组织信息（供数据范围校验）。"""
    if not item_ids:
        return []
    stmt = (
        select(
            ArchiveAnnualTaskItem.id.label("item_id"),
            ArchiveAnnualTaskItem.title.label("title"),
            ArchiveAnnualTaskItem.item_no.label("item_no"),
            ArchiveAnnualTaskItem.deadline.label("deadline"),
            ArchiveAnnualTaskItem.status.label("status"),
            ArchiveAnnualTaskItem.responsible_user_id.label("responsible_user_id"),
            ArchiveAnnualTask.id.label("task_id"),
            ArchiveAnnualTask.category_id.label("category_id"),
            ArchiveAnnualTask.year.label("year"),
            ArchiveAnnualTask.college_id.label("college_id"),
            ArchiveAnnualTask.department_id.label("department_id"),
        )
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .where(
            ArchiveAnnualTaskItem.id.in_(item_ids),
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTask.deleted_at.is_(None),
        )
    )
    return [dict(row._mapping) for row in (await session.execute(stmt)).all()]


async def reviewer_user_ids(
    session: AsyncSession,
    *,
    permission_code: str,
    college_id: int | None,
    department_id: int | None,
    exclude_user_id: int | None = None,
) -> list[int]:
    """持有指定权限码、且数据范围覆盖该任务组织、状态启用的用户 id。

    范围规则与 `task_service._ensure_task_scope` 对齐：ALL 全覆盖；
    COLLEGE 需用户 `college_id` 相同；DEPARTMENT 需用户 `department_id` 相同。
    """
    stmt = (
        select(distinct(User.id))
        .join(UserRole, UserRole.user_id == User.id)
        .join(
            Role,
            and_(
                Role.id == UserRole.role_id,
                Role.deleted_at.is_(None),
                Role.status == 1,
            ),
        )
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(
            Permission.code == permission_code,
            User.deleted_at.is_(None),
            User.status == 1,
            or_(
                Role.data_scope == "ALL",
                and_(Role.data_scope == "COLLEGE", User.college_id == college_id),
                and_(Role.data_scope == "DEPARTMENT", User.department_id == department_id),
            ),
        )
    )
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    return [int(v) for v in (await session.execute(stmt)).scalars().all()]


async def purge_read_before(session: AsyncSession, *, cutoff: dt.datetime) -> int:
    """删除 `cutoff` 之前**已读**的通知；未读通知永不自动删除。"""
    stmt = delete(Notification).where(
        Notification.is_read.is_(True), Notification.created_at < cutoff
    )
    result = await session.execute(stmt)
    await session.flush()
    return _rowcount(result)


__all__ = [
    "count_unread",
    "count_unread_by_type",
    "create_many",
    "existing_dedup_keys",
    "get_owned",
    "items_with_task",
    "list_for_user",
    "mark_all_read",
    "purge_read_before",
    "reminder_candidates",
    "reviewer_user_ids",
]
