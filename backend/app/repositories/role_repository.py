"""角色与权限仓储：角色查询、权限替换与权限目录。

只做数据访问；系统角色保护等业务规则由 Service 判定。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import Permission, Role, RolePermission, User, UserRole


async def list_roles(
    session: AsyncSession, *, keyword: str | None = None, status: int | None = None
) -> list[Role]:
    stmt = select(Role).where(Role.deleted_at.is_(None))
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(Role.name.ilike(like), Role.code.ilike(like)))
    if status is not None:
        stmt = stmt.where(Role.status == status)
    stmt = stmt.order_by(Role.is_system.desc(), Role.id.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_by_id(session: AsyncSession, role_id: int) -> Role | None:
    stmt = select(Role).where(Role.id == role_id, Role.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_by_code(
    session: AsyncSession, code: str, *, exclude_id: int | None = None
) -> Role | None:
    stmt = select(Role).where(Role.code == code, Role.deleted_at.is_(None))
    if exclude_id is not None:
        stmt = stmt.where(Role.id != exclude_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_role(session: AsyncSession, **fields: Any) -> Role:
    record = Role(**fields)
    session.add(record)
    await session.flush()
    return record


async def soft_delete(session: AsyncSession, role: Role) -> None:
    role.deleted_at = datetime.now(tz=UTC)
    await session.flush()


async def set_permissions(
    session: AsyncSession, role_id: int, permission_ids: list[int]
) -> None:
    """替换角色权限集合（先清后插）。"""
    await session.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
    for permission_id in dict.fromkeys(permission_ids):
        session.add(RolePermission(role_id=role_id, permission_id=permission_id))
    await session.flush()


async def list_permissions(
    session: AsyncSession, *, module: str | None = None
) -> list[Permission]:
    stmt = select(Permission)
    if module:
        stmt = stmt.where(Permission.module == module)
    stmt = stmt.order_by(Permission.module.asc(), Permission.id.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_permissions_by_ids(
    session: AsyncSession, permission_ids: list[int]
) -> list[Permission]:
    if not permission_ids:
        return []
    stmt = select(Permission).where(Permission.id.in_(permission_ids))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_roles_by_ids(session: AsyncSession, role_ids: list[int]) -> list[Role]:
    """按 id 批量取活动角色，用于角色分配的合法性校验。"""
    if not role_ids:
        return []
    stmt = select(Role).where(Role.id.in_(role_ids), Role.deleted_at.is_(None))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def permissions_for_role(session: AsyncSession, role_id: int) -> list[Permission]:
    stmt = (
        select(Permission)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
        .order_by(Permission.module.asc(), Permission.id.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def permission_counts_for_roles(
    session: AsyncSession, role_ids: list[int]
) -> dict[int, int]:
    if not role_ids:
        return {}
    stmt = (
        select(RolePermission.role_id, func.count())
        .where(RolePermission.role_id.in_(role_ids))
        .group_by(RolePermission.role_id)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


async def role_user_count(session: AsyncSession, role_id: int) -> int:
    """统计**在用**该角色的用户数，用于删除前的引用检查。

    P1 修正：原实现只数 `sys_user_role` 关联行，未 JOIN 用户表也未过滤
    停用/软删——导致「角色仍被用户使用」在用户已停用或已删除后**永远**成立，
    角色再也删不掉（用户软删时不会清理关联，`UserRole` 也无 deleted_at）。
    """
    count = await session.scalar(
        select(func.count())
        .select_from(UserRole)
        .join(User, User.id == UserRole.user_id)
        .where(
            UserRole.role_id == role_id,
            User.deleted_at.is_(None),
            User.status == 1,
        )
    )
    return int(count or 0)
