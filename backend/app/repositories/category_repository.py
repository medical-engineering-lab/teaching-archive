"""档案栏目仓储：栏目树、年度要求与负责人的持久化与查询。

只做数据访问；循环检测、level 维护、解析优先级等由 Service 判定。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import Archive
from app.models.category import (
    ArchiveCategory,
    ArchiveCategoryAnnualRequirement,
    ArchiveResponsible,
)
from app.models.task import ArchiveAnnualTask


async def get_by_id(session: AsyncSession, category_id: int) -> ArchiveCategory | None:
    stmt = select(ArchiveCategory).where(
        ArchiveCategory.id == category_id, ArchiveCategory.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_by_code(
    session: AsyncSession, code: str, *, exclude_id: int | None = None
) -> ArchiveCategory | None:
    stmt = select(ArchiveCategory).where(
        ArchiveCategory.code == code, ArchiveCategory.deleted_at.is_(None)
    )
    if exclude_id is not None:
        stmt = stmt.where(ArchiveCategory.id != exclude_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_categories(
    session: AsyncSession,
    *,
    parent_id: int | None = None,
    roots_only: bool = False,
    status: int | None = None,
    keyword: str | None = None,
) -> list[ArchiveCategory]:
    stmt = select(ArchiveCategory).where(ArchiveCategory.deleted_at.is_(None))
    if roots_only:
        stmt = stmt.where(ArchiveCategory.parent_id.is_(None))
    elif parent_id is not None:
        stmt = stmt.where(ArchiveCategory.parent_id == parent_id)
    if status is not None:
        stmt = stmt.where(ArchiveCategory.status == status)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(ArchiveCategory.name.ilike(like), ArchiveCategory.code.ilike(like))
        )
    stmt = stmt.order_by(
        ArchiveCategory.level.asc(), ArchiveCategory.sort_order.asc(), ArchiveCategory.id.asc()
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_all(
    session: AsyncSession, *, status: int | None = None
) -> list[ArchiveCategory]:
    return await list_categories(session, status=status)


async def get_names(session: AsyncSession, ids: list[int]) -> dict[int, str]:
    """按 id 批量取栏目名，用于任务列表装配。"""
    valid = [i for i in ids if i]
    if not valid:
        return {}
    stmt = select(ArchiveCategory.id, ArchiveCategory.name).where(
        ArchiveCategory.id.in_(valid)
    )
    result = await session.execute(stmt)
    return {row[0]: row[1] for row in result.all()}


async def get_names_and_codes(session: AsyncSession, ids: list[int]) -> dict[int, tuple[str, str]]:
    """按 id 批量取 `(栏目名, 栏目编码)`（2026-11-19）。

    比 `get_names` 多要一个 `code`：档案列表行要把 `T02` 这类编码带给前端，
    前端才能下载该条目的 word 空白表模板（`GET /archive-categories/{code}/template`）。
    一次查询出两列，避免为了一个编码再打一次库。
    """
    valid = [i for i in ids if i]
    if not valid:
        return {}
    stmt = select(ArchiveCategory.id, ArchiveCategory.name, ArchiveCategory.code).where(
        ArchiveCategory.id.in_(valid)
    )
    result = await session.execute(stmt)
    return {row[0]: (row[1], row[2]) for row in result.all()}


async def list_brief(session: AsyncSession) -> list[tuple[int, int | None, str, str, int]]:
    """返回 `(id, parent_id, code, name, level)` 全量（不含已删），用于把栏目折算成顶层主题。

    2026-11-19（Phase 224）：表格的「主题」改为**由它所在栏目自动带出**（顶层分类 = level 1），
    不再逐张表手工勾。折算只需要 id/parent/level 与展示用的 code/name，所以一次查齐，
    调用方在内存里往上走父链即可，不必递归打库。
    """
    stmt = select(
        ArchiveCategory.id,
        ArchiveCategory.parent_id,
        ArchiveCategory.code,
        ArchiveCategory.name,
        ArchiveCategory.level,
    ).where(ArchiveCategory.deleted_at.is_(None))
    result = await session.execute(stmt)
    return [(row[0], row[1], row[2], row[3], row[4]) for row in result.all()]


async def list_id_parent(session: AsyncSession) -> list[tuple[int, int | None]]:
    """返回 (id, parent_id) 全量，用于循环检测与后代 level 计算。"""
    stmt = select(ArchiveCategory.id, ArchiveCategory.parent_id).where(
        ArchiveCategory.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return [(row[0], row[1]) for row in result.all()]


async def children(session: AsyncSession, parent_id: int) -> list[ArchiveCategory]:
    stmt = select(ArchiveCategory).where(
        ArchiveCategory.parent_id == parent_id, ArchiveCategory.deleted_at.is_(None)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def create(session: AsyncSession, **fields: Any) -> ArchiveCategory:
    record = ArchiveCategory(**fields)
    session.add(record)
    await session.flush()
    return record


async def soft_delete(session: AsyncSession, category: ArchiveCategory) -> None:
    category.deleted_at = datetime.now(tz=UTC)
    await session.flush()


async def count_references(session: AsyncSession, category_id: int) -> dict[str, int]:
    """统计引用该栏目的活动数据，用于删除前的引用检查。"""
    children = await session.scalar(
        select(func.count())
        .select_from(ArchiveCategory)
        .where(ArchiveCategory.parent_id == category_id, ArchiveCategory.deleted_at.is_(None))
    )
    archives = await session.scalar(
        select(func.count())
        .select_from(Archive)
        .where(Archive.category_id == category_id, Archive.deleted_at.is_(None))
    )
    tasks = await session.scalar(
        select(func.count())
        .select_from(ArchiveAnnualTask)
        .where(ArchiveAnnualTask.category_id == category_id, ArchiveAnnualTask.deleted_at.is_(None))
    )
    requirements = await session.scalar(
        select(func.count())
        .select_from(ArchiveCategoryAnnualRequirement)
        .where(
            ArchiveCategoryAnnualRequirement.category_id == category_id,
            ArchiveCategoryAnnualRequirement.deleted_at.is_(None),
        )
    )
    responsibles = await session.scalar(
        select(func.count())
        .select_from(ArchiveResponsible)
        .where(
            ArchiveResponsible.category_id == category_id,
            ArchiveResponsible.deleted_at.is_(None),
        )
    )
    return {
        "children": int(children or 0),
        "archives": int(archives or 0),
        "tasks": int(tasks or 0),
        "annual_requirements": int(requirements or 0),
        "responsibles": int(responsibles or 0),
    }


# --------------------------------------------------------------------------- #
# 负责人
# --------------------------------------------------------------------------- #
async def list_responsibles(
    session: AsyncSession, category_id: int
) -> list[ArchiveResponsible]:
    stmt = (
        select(ArchiveResponsible)
        .where(
            ArchiveResponsible.category_id == category_id,
            ArchiveResponsible.deleted_at.is_(None),
        )
        .order_by(ArchiveResponsible.is_primary.desc(), ArchiveResponsible.id.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def replace_responsibles(
    session: AsyncSession, category_id: int, items: list[dict[str, Any]]
) -> None:
    """替换栏目负责人（先软删现有后插入）。"""
    now = datetime.now(tz=UTC)
    existing = await list_responsibles(session, category_id)
    for record in existing:
        record.deleted_at = now
    for item in items:
        session.add(ArchiveResponsible(category_id=category_id, **item))
    await session.flush()


# --------------------------------------------------------------------------- #
# 年度要求
# --------------------------------------------------------------------------- #
async def list_requirements(
    session: AsyncSession, category_id: int, *, year: int | None = None
) -> list[ArchiveCategoryAnnualRequirement]:
    stmt = select(ArchiveCategoryAnnualRequirement).where(
        ArchiveCategoryAnnualRequirement.category_id == category_id,
        ArchiveCategoryAnnualRequirement.deleted_at.is_(None),
    )
    if year is not None:
        stmt = stmt.where(ArchiveCategoryAnnualRequirement.year == year)
    stmt = stmt.order_by(
        ArchiveCategoryAnnualRequirement.year.desc(),
        ArchiveCategoryAnnualRequirement.scope_type.asc(),
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_requirement(
    session: AsyncSession,
    *,
    category_id: int,
    year: int,
    scope_type: str,
    college_id: int | None,
    department_id: int | None,
) -> ArchiveCategoryAnnualRequirement | None:
    stmt = select(ArchiveCategoryAnnualRequirement).where(
        ArchiveCategoryAnnualRequirement.category_id == category_id,
        ArchiveCategoryAnnualRequirement.year == year,
        ArchiveCategoryAnnualRequirement.scope_type == scope_type,
        ArchiveCategoryAnnualRequirement.deleted_at.is_(None),
    )
    stmt = stmt.where(
        ArchiveCategoryAnnualRequirement.college_id.is_(None)
        if college_id is None
        else ArchiveCategoryAnnualRequirement.college_id == college_id
    )
    stmt = stmt.where(
        ArchiveCategoryAnnualRequirement.department_id.is_(None)
        if department_id is None
        else ArchiveCategoryAnnualRequirement.department_id == department_id
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_requirement(
    session: AsyncSession, **fields: Any
) -> ArchiveCategoryAnnualRequirement:
    record = ArchiveCategoryAnnualRequirement(**fields)
    session.add(record)
    await session.flush()
    return record
