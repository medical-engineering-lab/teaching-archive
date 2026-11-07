"""学年仓储：学年列表、唯一性与引用检查。

只做数据访问；学年被引用时不允许删除的规则由 Service 判定。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic_year import AcademicYear
from app.models.archive import Archive
from app.models.category import ArchiveCategoryAnnualRequirement
from app.models.task import ArchiveAnnualTask


async def list_years(
    session: AsyncSession, *, status: int | None = None
) -> list[AcademicYear]:
    stmt = select(AcademicYear).where(AcademicYear.deleted_at.is_(None))
    if status is not None:
        stmt = stmt.where(AcademicYear.status == status)
    stmt = stmt.order_by(AcademicYear.start_year.desc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_by_start_year(session: AsyncSession, start_year: int) -> AcademicYear | None:
    stmt = select(AcademicYear).where(
        AcademicYear.start_year == start_year, AcademicYear.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_by_label(
    session: AsyncSession, label: str, *, exclude_id: int | None = None
) -> AcademicYear | None:
    stmt = select(AcademicYear).where(
        AcademicYear.label == label, AcademicYear.deleted_at.is_(None)
    )
    if exclude_id is not None:
        stmt = stmt.where(AcademicYear.id != exclude_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_current(session: AsyncSession) -> AcademicYear | None:
    stmt = select(AcademicYear).where(
        AcademicYear.is_current.is_(True), AcademicYear.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create(session: AsyncSession, **fields: Any) -> AcademicYear:
    record = AcademicYear(**fields)
    session.add(record)
    await session.flush()
    return record


async def clear_current(session: AsyncSession, *, except_id: int | None = None) -> None:
    """清空其他学年的当前标记（切换当前学年在同一事务内完成）。"""
    stmt = update(AcademicYear).where(
        AcademicYear.is_current.is_(True), AcademicYear.deleted_at.is_(None)
    )
    if except_id is not None:
        stmt = stmt.where(AcademicYear.id != except_id)
    await session.execute(stmt.values(is_current=False))
    await session.flush()


async def soft_delete(session: AsyncSession, year: AcademicYear) -> None:
    year.deleted_at = datetime.now(tz=UTC)
    await session.flush()


async def count_references(session: AsyncSession, start_year: int) -> dict[str, int]:
    """统计引用该学年的业务数据，用于删除前的引用检查。"""
    tasks = await session.scalar(
        select(func.count())
        .select_from(ArchiveAnnualTask)
        .where(
            ArchiveAnnualTask.year == start_year,
            ArchiveAnnualTask.deleted_at.is_(None),
        )
    )
    archives = await session.scalar(
        select(func.count())
        .select_from(Archive)
        .where(Archive.year == start_year, Archive.deleted_at.is_(None))
    )
    requirements = await session.scalar(
        select(func.count())
        .select_from(ArchiveCategoryAnnualRequirement)
        .where(
            ArchiveCategoryAnnualRequirement.year == start_year,
            ArchiveCategoryAnnualRequirement.deleted_at.is_(None),
        )
    )
    return {
        "tasks": int(tasks or 0),
        "archives": int(archives or 0),
        "annual_requirements": int(requirements or 0),
    }
