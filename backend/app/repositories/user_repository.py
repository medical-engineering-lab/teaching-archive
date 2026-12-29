"""人员仓储：用户查询、唯一性、角色替换与展示信息装配。

只做数据访问；数据范围过滤条件由 Service 计算成普通参数后传入。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.department import Department
from app.models.user import Role, User, UserRole, UserScope

# Phase 348：人员列表服务端排序白名单（禁止把用户输入直接拼进 ORDER BY）
SORTABLE_USER_COLUMNS: dict[str, Any] = {
    "id": User.id,
    "real_name": User.real_name,
    "username": User.username,
    "employee_no": User.employee_no,
    "status": User.status,
    "created_at": User.created_at,
    "last_login_at": User.last_login_at,
}


def _user_query(
    *,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    user_id: int | None = None,
    role_id: int | None = None,
    role_code: str | None = None,
    scope_org_ids: list[int] | None = None,
    sort_by: str = "id",
    sort_order: str = "asc",
):  # noqa: ANN202 - 返回 SQLAlchemy Select
    stmt = select(User).where(User.deleted_at.is_(None))
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                User.username.ilike(like),
                User.employee_no.ilike(like),
                User.real_name.ilike(like),
            )
        )
    if status is not None:
        stmt = stmt.where(User.status == status)
    if college_id is not None:
        stmt = stmt.where(User.college_id == college_id)
    if department_id is not None:
        stmt = stmt.where(User.department_id == department_id)
    if user_id is not None:
        stmt = stmt.where(User.id == user_id)
    if scope_org_ids is not None:
        stmt = stmt.where(
            or_(
                User.college_id.in_(scope_org_ids),
                User.department_id.in_(scope_org_ids),
            )
        )
    if role_id is not None:
        stmt = stmt.where(
            User.id.in_(select(UserRole.user_id).where(UserRole.role_id == role_id))
        )
    if role_code:
        stmt = stmt.where(
            User.id.in_(
                select(UserRole.user_id)
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.code == role_code, Role.deleted_at.is_(None))
            )
        )
    column = SORTABLE_USER_COLUMNS.get(sort_by, User.id)
    order = column.desc() if sort_order.lower() == "desc" else column.asc()
    return stmt.order_by(order, User.id.asc())


async def list_users(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    user_id: int | None = None,
    role_id: int | None = None,
    role_code: str | None = None,
    scope_org_ids: list[int] | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "id",
    sort_order: str = "asc",
) -> tuple[list[User], int]:
    """分页查询用户，返回 (items, total)。"""
    stmt = _user_query(
        keyword=keyword,
        status=status,
        college_id=college_id,
        department_id=department_id,
        user_id=user_id,
        role_id=role_id,
        role_code=role_code,
        scope_org_ids=scope_org_ids,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    result = await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
    return list(result.scalars().all()), int(total)


async def list_all_users(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    role_id: int | None = None,
    role_code: str | None = None,
    scope_org_ids: list[int] | None = None,
) -> list[User]:
    """按筛选返回全部用户（不分页），用于导出。"""
    stmt = _user_query(
        keyword=keyword,
        status=status,
        college_id=college_id,
        department_id=department_id,
        role_id=role_id,
        role_code=role_code,
        scope_org_ids=scope_org_ids,
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_by_id(
    session: AsyncSession, user_id: int, *, include_deleted: bool = False
) -> User | None:
    stmt = select(User).where(User.id == user_id)
    if not include_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_active_by_username(session: AsyncSession, username: str) -> User | None:
    stmt = select(User).where(User.username == username, User.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_active_by_department(
    session: AsyncSession, department_id: int
) -> list[User]:
    """某教研室下全部启用、未删除的用户，用于 `PER_RESPONSIBLE` 逐人拆项。"""
    stmt = (
        select(User)
        .where(
            User.department_id == department_id,
            User.deleted_at.is_(None),
            User.status == 1,
        )
        .order_by(User.id.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_active_by_employee_no(
    session: AsyncSession, employee_no: str, *, exclude_id: int | None = None
) -> User | None:
    stmt = select(User).where(User.employee_no == employee_no, User.deleted_at.is_(None))
    if exclude_id is not None:
        stmt = stmt.where(User.id != exclude_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_user(session: AsyncSession, **fields: Any) -> User:
    record = User(**fields)
    session.add(record)
    await session.flush()
    return record


async def soft_delete(session: AsyncSession, user: User) -> None:
    user.deleted_at = datetime.now(tz=UTC)
    await session.flush()


async def set_roles(session: AsyncSession, user_id: int, role_ids: list[int]) -> None:
    """替换用户角色集合（先清后插，同一事务内完成）。"""
    await session.execute(delete(UserRole).where(UserRole.user_id == user_id))
    for role_id in dict.fromkeys(role_ids):
        session.add(UserRole(user_id=user_id, role_id=role_id))
    await session.flush()


_ROLE_ORDER = {"SUPER_ADMIN": 4, "COLLEGE_ADMIN": 3, "DEPARTMENT_ADMIN": 2, "TEACHER": 1}


def primary_role_code(roles: list[Role] | None) -> str | None:
    """同一人多角色时取权级最高的角色码（全站人员标签统一口径）。

    2026-10-01：任务/档案/统计/审核配置等所有「显示人物」的位置都用它标注权限方框。
    """
    if not roles:
        return None
    return max((str(role.code) for role in roles), key=lambda code: _ROLE_ORDER.get(code, 0))


async def roles_for_users(session: AsyncSession, user_ids: list[int]) -> dict[int, list[Role]]:
    """批量取用户角色，用于列表装配。"""
    if not user_ids:
        return {}
    stmt = (
        select(UserRole.user_id, Role)
        .join(Role, Role.id == UserRole.role_id)
        .where(UserRole.user_id.in_(user_ids), Role.deleted_at.is_(None))
    )
    result = await session.execute(stmt)
    mapping: dict[int, list[Role]] = {}
    for user_id, role in result.all():
        mapping.setdefault(user_id, []).append(role)
    return mapping


async def names_for_departments(session: AsyncSession, ids: list[int]) -> dict[int, str]:
    """取组织名称，用于 college_name / department_name 装配。"""
    valid = [i for i in ids if i]
    if not valid:
        return {}
    stmt = select(Department.id, Department.name).where(Department.id.in_(valid))
    result = await session.execute(stmt)
    return {row[0]: row[1] for row in result.all()}


async def user_labels(session: AsyncSession, user_ids: list[int]) -> dict[int, tuple[str, str]]:
    """返回 user_id -> (username, real_name)，用于负责人等展示装配。"""
    valid = [i for i in user_ids if i]
    if not valid:
        return {}
    stmt = select(User.id, User.username, User.real_name).where(User.id.in_(valid))
    result = await session.execute(stmt)
    return {row[0]: (row[1], row[2]) for row in result.all()}


async def existing_usernames(session: AsyncSession) -> set[str]:
    """全部活动用户名集合，用于导入去重。"""
    result = await session.execute(select(User.username).where(User.deleted_at.is_(None)))
    return {row[0] for row in result.all()}


async def existing_employee_nos(session: AsyncSession) -> set[str]:
    """全部活动工号集合，用于导入去重。"""
    result = await session.execute(select(User.employee_no).where(User.deleted_at.is_(None)))
    return {row[0] for row in result.all()}


# --------------------------------------------------------------------------- #
# 数据范围例外（Phase 23 阶段四 4.4）
# --------------------------------------------------------------------------- #
async def list_scopes(session: AsyncSession, user_id: int) -> list[UserScope]:
    stmt = (
        select(UserScope)
        .where(UserScope.user_id == user_id, UserScope.deleted_at.is_(None))
        .order_by(UserScope.org_id.asc(), UserScope.id.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def clear_scopes(session: AsyncSession, user_id: int) -> None:
    """软删除该用户全部例外（整体替换前调用）。"""
    await session.execute(
        update(UserScope)
        .where(UserScope.user_id == user_id, UserScope.deleted_at.is_(None))
        .values(deleted_at=datetime.now(tz=UTC))
    )


async def add_scope(
    session: AsyncSession,
    *,
    user_id: int,
    org_id: int,
    include_descendants: bool = True,
    access: str = "READ",
    remark: str | None = None,
) -> UserScope:
    row = UserScope(
        user_id=user_id,
        org_id=org_id,
        include_descendants=include_descendants,
        access=access,
        remark=remark,
    )
    session.add(row)
    await session.flush()
    return row
