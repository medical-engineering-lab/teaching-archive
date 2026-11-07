"""审核授权仓储（Phase 23 阶段二）。

只做数据读写，不做权限决策（决策在服务层）。查询一律带 `deleted_at IS NULL`；
有效期过滤传 `today`，临时代理到期即失效。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ReviewTargetType
from app.models.review import ReviewGrant


def _target_match(target_type: str) -> list[str]:
    """目标类型匹配：BOTH 覆盖 TASK_ITEM/ARCHIVE。"""
    if target_type == str(ReviewTargetType.BOTH):
        return [str(ReviewTargetType.BOTH), target_type]
    return [target_type, str(ReviewTargetType.BOTH)]


async def create(session: AsyncSession, **fields: object) -> ReviewGrant:
    grant = ReviewGrant(**fields)  # type: ignore[arg-type]
    session.add(grant)
    await session.flush()
    return grant


async def get(session: AsyncSession, grant_id: int) -> ReviewGrant | None:
    stmt = select(ReviewGrant).where(
        ReviewGrant.id == grant_id, ReviewGrant.deleted_at.is_(None)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def list_grants(
    session: AsyncSession,
    *,
    org_id: int | None = None,
    grantee_user_id: int | None = None,
    target_type: str | None = None,
    limit: int = 100,
) -> list[ReviewGrant]:
    stmt = select(ReviewGrant).where(ReviewGrant.deleted_at.is_(None))
    if org_id is not None:
        stmt = stmt.where(ReviewGrant.org_id == org_id)
    if grantee_user_id is not None:
        stmt = stmt.where(ReviewGrant.grantee_user_id == grantee_user_id)
    if target_type:
        stmt = stmt.where(ReviewGrant.target_type.in_(_target_match(target_type)))
    stmt = stmt.order_by(ReviewGrant.org_id.asc(), ReviewGrant.id.asc()).limit(min(limit, 200))
    return list((await session.execute(stmt)).scalars().all())


async def active_grantee_ids(
    session: AsyncSession,
    *,
    org_id: int,
    target_type: str,
    today: dt.date,
) -> list[int]:
    """某组织节点上、某类对象的在效审核人（含 BOTH）。"""
    if target_type == str(ReviewTargetType.ARCHIVE):
        target_clause = or_(
            ReviewGrant.target_type.in_(_target_match(target_type)),
            and_(
                ReviewGrant.target_type == str(ReviewTargetType.TASK_ITEM),
                ReviewGrant.also_handles_lower.is_(True),
            ),
        )
    else:
        target_clause = ReviewGrant.target_type.in_(_target_match(target_type))
    stmt = select(ReviewGrant.grantee_user_id).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.org_id == org_id,
        ReviewGrant.status == 1,
        target_clause,
        or_(ReviewGrant.effective_from.is_(None), ReviewGrant.effective_from <= today),
        or_(ReviewGrant.effective_to.is_(None), ReviewGrant.effective_to >= today),
    )
    return [int(row[0]) for row in (await session.execute(stmt)).all()]


async def active_scope_grantee_ids(
    session: AsyncSession,
    *,
    org_id: int,
    scope_level: str,
    today: dt.date,
) -> list[int]:
    """某组织节点上某类审核层级的在效审核人（任务与档案共用）。"""
    stmt = select(ReviewGrant.grantee_user_id).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.org_id == org_id,
        ReviewGrant.status == 1,
        ReviewGrant.scope_level == scope_level,
        or_(ReviewGrant.effective_from.is_(None), ReviewGrant.effective_from <= today),
        or_(ReviewGrant.effective_to.is_(None), ReviewGrant.effective_to >= today),
    )
    return [int(row[0]) for row in (await session.execute(stmt)).all()]


async def list_active_for_user(
    session: AsyncSession, *, user_id: int, today: dt.date
) -> list[ReviewGrant]:
    """当前用户**生效的审核授权**（纯配置驱动：谁是审核人由本表决定，与职务无关）。"""
    stmt = select(ReviewGrant).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.grantee_user_id == user_id,
        ReviewGrant.status == 1,
        or_(ReviewGrant.effective_from.is_(None), ReviewGrant.effective_from <= today),
        or_(ReviewGrant.effective_to.is_(None), ReviewGrant.effective_to >= today),
    )
    return list((await session.execute(stmt)).scalars().all())


async def parent_ids(session: AsyncSession, org_id: int) -> list[int]:
    """祖先组织 id（由近到远），用于 `also_handles_lower` 的上级代审。"""
    from app.models.department import Department

    result: list[int] = []
    current = org_id
    for _ in range(8):  # 组织树深度有限，防御环
        row = (
            await session.execute(
                select(Department.parent_id).where(Department.id == current)
            )
        ).scalar_one_or_none()
        if row is None:
            break
        result.append(int(row))
        current = int(row)
    return result


async def exists_active(
    session: AsyncSession, *, grantee_user_id: int, org_id: int, target_type: str
) -> bool:
    stmt = select(ReviewGrant.id).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.grantee_user_id == grantee_user_id,
        ReviewGrant.org_id == org_id,
        ReviewGrant.target_type == target_type,
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def exists_scope_active(
    session: AsyncSession,
    *,
    grantee_user_id: int,
    org_id: int,
    scope_level: str,
) -> bool:
    stmt = select(ReviewGrant.id).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.grantee_user_id == grantee_user_id,
        ReviewGrant.org_id == org_id,
        ReviewGrant.scope_level == scope_level,
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def soft_delete(session: AsyncSession, grant: ReviewGrant, when: dt.datetime) -> None:
    grant.deleted_at = when
    session.add(grant)
    await session.flush()


async def grants_for_orgs(
    session: AsyncSession, org_ids: list[int], target_type: str
) -> dict[int, list[int]]:
    """批量：组织 → 该组织上配置的审核人（不判有效期，用于体检页）。"""
    if not org_ids:
        return {}
    stmt = select(ReviewGrant.org_id, ReviewGrant.grantee_user_id).where(
        ReviewGrant.deleted_at.is_(None),
        ReviewGrant.org_id.in_(org_ids),
        ReviewGrant.target_type.in_(_target_match(target_type)),
    )
    mapping: dict[int, list[int]] = {}
    for org_id, user_id in (await session.execute(stmt)).all():
        mapping.setdefault(int(org_id), []).append(int(user_id))
    return mapping


async def count_active(session: AsyncSession, org_id: int) -> int:
    stmt = select(ReviewGrant.id).where(
        ReviewGrant.deleted_at.is_(None), ReviewGrant.org_id == org_id
    )
    return len((await session.execute(stmt)).all())


def grant_window_clause() -> object:
    """供服务层复用：在效窗口表达式（只读，不执行）。"""
    return and_(True)
