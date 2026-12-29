"""审计日志查询仓储（Phase 13）。

只读查询面：日志由各服务在业务事务内写入（`audit_repository`），本模块
不做任何写入。过滤条件全部命中既有索引：

- `ix_operation_module_time`（module/operation_type/created_at）
- `ix_operation_user_time`（user_id/created_at）
- `ix_login_log_username_time`、`ix_login_log_event_time`
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.log import OperationLog
from app.models.user import LoginLog

# 导出单次行数上限：超限由服务层拒绝并提示收窄条件（Q22）
EXPORT_ROW_LIMIT = 5000

# Phase 348：日志列表服务端排序白名单（禁止把用户输入直接拼进 ORDER BY）
SORTABLE_OPERATION_COLUMNS: dict[str, Any] = {
    "id": OperationLog.id,
    "created_at": OperationLog.created_at,
    "username": OperationLog.username,
    "module": OperationLog.module,
    "operation_type": OperationLog.operation_type,
    "result": OperationLog.result,
    "duration_ms": OperationLog.duration_ms,
}
SORTABLE_LOGIN_COLUMNS: dict[str, Any] = {
    "id": LoginLog.id,
    "created_at": LoginLog.created_at,
    "username": LoginLog.username,
    "event_type": LoginLog.event_type,
    "result": LoginLog.result,
}

OperationFilters = dict[str, Any]
LoginFilters = dict[str, Any]


def _operation_conditions(
    *,
    username: str | None,
    module: str | None,
    operation_type: str | None,
    target_type: str | None,
    target_id: int | None,
    result: str | None,
    start_time: dt.datetime | None,
    end_time: dt.datetime | None,
    request_id: str | None,
) -> list[Any]:
    conditions: list[Any] = []
    if username:
        conditions.append(OperationLog.username.ilike(f"%{username}%"))
    if module:
        conditions.append(OperationLog.module == module)
    if operation_type:
        conditions.append(OperationLog.operation_type == operation_type)
    if target_type:
        conditions.append(OperationLog.target_type == target_type)
    if target_id is not None:
        conditions.append(OperationLog.target_id == target_id)
    if result:
        conditions.append(OperationLog.result == result)
    if request_id:
        conditions.append(OperationLog.request_id == request_id)
    if start_time is not None:
        conditions.append(OperationLog.created_at >= start_time)
    if end_time is not None:
        conditions.append(OperationLog.created_at <= end_time)
    return conditions


def _login_conditions(
    *,
    username: str | None,
    event_type: str | None,
    result: str | None,
    start_time: dt.datetime | None,
    end_time: dt.datetime | None,
) -> list[Any]:
    conditions: list[Any] = []
    if username:
        conditions.append(LoginLog.username.ilike(f"%{username}%"))
    if event_type:
        conditions.append(LoginLog.event_type == event_type)
    if result:
        conditions.append(LoginLog.result == result)
    if start_time is not None:
        conditions.append(LoginLog.created_at >= start_time)
    if end_time is not None:
        conditions.append(LoginLog.created_at <= end_time)
    return conditions


async def count_operations(session: AsyncSession, filters: OperationFilters) -> int:
    conditions = _operation_conditions(**filters)
    stmt = select(func.count()).select_from(OperationLog)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return int(await session.scalar(stmt) or 0)


async def search_operations(
    session: AsyncSession,
    filters: OperationFilters,
    *,
    page: int,
    page_size: int,
    sort_by: str = "id",
    sort_order: str = "desc",
) -> list[OperationLog]:
    """分页查询操作日志，默认按 id 倒序（新日志在前）。"""
    conditions = _operation_conditions(**filters)
    stmt = select(OperationLog)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    column = SORTABLE_OPERATION_COLUMNS.get(sort_by, OperationLog.id)
    order = column.desc() if sort_order.lower() == "desc" else column.asc()
    stmt = stmt.order_by(order, OperationLog.id.desc()).limit(page_size).offset(
        (page - 1) * page_size
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_operation_log(session: AsyncSession, log_id: int) -> OperationLog | None:
    result = await session.execute(select(OperationLog).where(OperationLog.id == log_id))
    return result.scalar_one_or_none()


async def count_logins(session: AsyncSession, filters: LoginFilters) -> int:
    conditions = _login_conditions(**filters)
    stmt = select(func.count()).select_from(LoginLog)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return int(await session.scalar(stmt) or 0)


async def search_logins(
    session: AsyncSession,
    filters: LoginFilters,
    *,
    page: int,
    page_size: int,
    sort_by: str = "id",
    sort_order: str = "desc",
) -> list[LoginLog]:
    conditions = _login_conditions(**filters)
    stmt = select(LoginLog)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    column = SORTABLE_LOGIN_COLUMNS.get(sort_by, LoginLog.id)
    order = column.desc() if sort_order.lower() == "desc" else column.asc()
    stmt = stmt.order_by(order, LoginLog.id.desc()).limit(page_size).offset(
        (page - 1) * page_size
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def fetch_operations_for_export(
    session: AsyncSession, filters: OperationFilters
) -> list[OperationLog]:
    """导出用：最多 `EXPORT_ROW_LIMIT` 行，超限由服务层先校验总数。"""
    conditions = _operation_conditions(**filters)
    stmt = select(OperationLog).order_by(OperationLog.id.desc()).limit(EXPORT_ROW_LIMIT)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def fetch_logins_for_export(session: AsyncSession, filters: LoginFilters) -> list[LoginLog]:
    conditions = _login_conditions(**filters)
    stmt = select(LoginLog).order_by(LoginLog.id.desc()).limit(EXPORT_ROW_LIMIT)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    result = await session.execute(stmt)
    return list(result.scalars().all())


__all__ = [
    "EXPORT_ROW_LIMIT",
    "count_logins",
    "count_operations",
    "fetch_logins_for_export",
    "fetch_operations_for_export",
    "get_operation_log",
    "search_logins",
    "search_operations",
]
