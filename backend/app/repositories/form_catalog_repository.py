"""表目录主题仓储（Phase 23 阶段六 6.1）：`archive_form` ↔ 顶层主题多对多。

只做数据访问；主题合法性（level==1、未删）由 Service 校验。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import bindparam, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.category import ArchiveCategory
from app.models.form import FormCatalogTopic


async def topics_for_forms(
    session: AsyncSession, form_ids: list[int]
) -> dict[int, list[ArchiveCategory]]:
    """批量取多张表的主题（join 栏目取元数据），按 form_id 分组。"""
    if not form_ids:
        return {}
    stmt = (
        select(FormCatalogTopic.form_id, ArchiveCategory)
        .join(ArchiveCategory, ArchiveCategory.id == FormCatalogTopic.topic_id)
        .where(
            FormCatalogTopic.form_id.in_(form_ids),
            ArchiveCategory.deleted_at.is_(None),
        )
        .order_by(ArchiveCategory.code.asc())
    )
    result = await session.execute(stmt)
    grouped: dict[int, list[ArchiveCategory]] = {}
    for form_id, category in result.all():
        grouped.setdefault(int(form_id), []).append(category)
    return grouped


async def list_topics_for_form(
    session: AsyncSession, form_id: int
) -> list[ArchiveCategory]:
    grouped = await topics_for_forms(session, [form_id])
    return grouped.get(form_id, [])


async def replace_topics(
    session: AsyncSession, form_id: int, topic_ids: list[int]
) -> None:
    """全量替换某表的主题集合（同一事务内先删后插）。"""
    await session.execute(delete(FormCatalogTopic).where(FormCatalogTopic.form_id == form_id))
    for topic_id in dict.fromkeys(topic_ids):  # 去重保序
        session.add(FormCatalogTopic(form_id=form_id, topic_id=topic_id))
    await session.flush()


async def get_categories_by_ids(
    session: AsyncSession, ids: list[int]
) -> dict[int, ArchiveCategory]:
    """按 id 批量取栏目（含已删，供 Service 校验报错）。"""
    if not ids:
        return {}
    stmt = select(ArchiveCategory).where(ArchiveCategory.id.in_(ids))
    rows = (await session.execute(stmt)).scalars().all()
    return {int(c.id): c for c in rows}


async def get_form(session: AsyncSession, form_id: int) -> Any:
    """按 id 取表目录行（未过滤软删——表目录无软删），不存在返回 None。"""
    from app.models.form import ArchiveForm

    stmt = select(ArchiveForm).where(ArchiveForm.id == form_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def form_exists(session: AsyncSession, form_id: int) -> bool:
    return await get_form(session, form_id) is not None


async def root_topic_ids(
    session: AsyncSession, category_ids: list[int]
) -> dict[int, int]:
    """批量求栏目 → 顶层祖先主题（递归 CTE）；用于任务/表绑定主题（6.1/6.2）。"""
    if not category_ids:
        return {}
    stmt = text(
        """
        WITH RECURSIVE chain(node_id, root_id) AS (
            SELECT id, id FROM archive_category
             WHERE parent_id IS NULL AND deleted_at IS NULL
            UNION ALL
            SELECT c.id, chain.root_id
              FROM archive_category c
              JOIN chain ON c.parent_id = chain.node_id
        )
        SELECT node_id, root_id FROM chain WHERE node_id IN :ids
        """
    ).bindparams(bindparam("ids", expanding=True))
    result = await session.execute(stmt, {"ids": list(set(category_ids))})
    return {int(row[0]): int(row[1]) for row in result.all()}
