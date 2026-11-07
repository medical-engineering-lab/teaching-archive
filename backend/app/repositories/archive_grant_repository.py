"""档案级授权仓储：只做数据访问，不做权限决策。"""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import ArchiveViewGrant


def _rowcount(result: Any) -> int:
    """DML 影响行数：把 AsyncSession.execute 的 Result 收窄为 CursorResult。"""
    return int(cast(CursorResult[Any], result).rowcount or 0)


def valid_grant_condition(
    *, user_id: int, now: dt.datetime | None = None
) -> ColumnElement[bool]:
    """有效授权判定：未软删且未过期。

    列表可见性子句与单条授权级别查询共用同一谓词，保证「能查出来」与「能打开/能下载」
    口径一致；过期或已删除的授权必须立刻失效。
    """
    moment = now or dt.datetime.now(tz=dt.UTC)
    return and_(
        ArchiveViewGrant.user_id == user_id,
        ArchiveViewGrant.deleted_at.is_(None),
        or_(
            ArchiveViewGrant.expires_at.is_(None),
            ArchiveViewGrant.expires_at > moment,
        ),
    )


async def list_grants(
    session: AsyncSession, archive_id: int, *, include_deleted: bool = False
) -> list[ArchiveViewGrant]:
    stmt = select(ArchiveViewGrant).where(ArchiveViewGrant.archive_id == archive_id)
    if not include_deleted:
        stmt = stmt.where(ArchiveViewGrant.deleted_at.is_(None))
    stmt = stmt.order_by(ArchiveViewGrant.id.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_by_user(
    session: AsyncSession, archive_id: int, user_id: int, *, include_deleted: bool = False
) -> ArchiveViewGrant | None:
    stmt = select(ArchiveViewGrant).where(
        ArchiveViewGrant.archive_id == archive_id,
        ArchiveViewGrant.user_id == user_id,
    )
    if not include_deleted:
        stmt = stmt.where(ArchiveViewGrant.deleted_at.is_(None))
    result = await session.execute(stmt.limit(1))
    return result.scalar_one_or_none()


async def valid_levels_for_user(
    session: AsyncSession,
    user_id: int,
    archive_ids: list[int],
    *,
    now: dt.datetime | None = None,
) -> dict[int, str]:
    """返回用户在给定档案上的有效授权级别（未过期、未删除）。"""
    if not archive_ids:
        return {}
    stmt = select(ArchiveViewGrant.archive_id, ArchiveViewGrant.access_level).where(
        valid_grant_condition(user_id=user_id, now=now),
        ArchiveViewGrant.archive_id.in_(archive_ids),
    )
    result = await session.execute(stmt)
    return {row[0]: row[1] for row in result.all()}


async def create(session: AsyncSession, **fields: Any) -> ArchiveViewGrant:
    record = ArchiveViewGrant(**fields)
    session.add(record)
    await session.flush()
    return record


async def revive_or_update(
    session: AsyncSession,
    record: ArchiveViewGrant,
    *,
    access_level: str,
    expires_at: dt.datetime | None,
    granted_by: int,
    when: dt.datetime,
) -> None:
    record.access_level = access_level
    record.expires_at = expires_at
    record.granted_by = granted_by
    record.deleted_at = None
    record.updated_at = when
    await session.flush()


async def soft_delete_since(
    session: AsyncSession, archive_id: int, keep_user_ids: list[int], *, when: dt.datetime
) -> int:
    """把不在保留集合中的有效授权软删除。"""
    stmt = update(ArchiveViewGrant).where(
        ArchiveViewGrant.archive_id == archive_id,
        ArchiveViewGrant.deleted_at.is_(None),
    )
    if keep_user_ids:
        stmt = stmt.where(ArchiveViewGrant.user_id.not_in(keep_user_ids))
    result = await session.execute(stmt.values(deleted_at=when, updated_at=when))
    await session.flush()
    return _rowcount(result)


async def delete_for_archive(session: AsyncSession, archive_id: int) -> int:
    result = await session.execute(
        delete(ArchiveViewGrant).where(ArchiveViewGrant.archive_id == archive_id)
    )
    await session.flush()
    return _rowcount(result)


async def soft_delete_for_archives(
    session: AsyncSession, archive_ids: list[int], *, when: dt.datetime
) -> int:
    if not archive_ids:
        return 0
    stmt = (
        update(ArchiveViewGrant)
        .where(
            ArchiveViewGrant.archive_id.in_(archive_ids),
            ArchiveViewGrant.deleted_at.is_(None),
        )
        .values(deleted_at=when, updated_at=when)
    )
    result = await session.execute(stmt)
    await session.flush()
    return _rowcount(result)
