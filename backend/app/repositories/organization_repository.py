"""组织仓储：学院与教研室的持久化与查询。

只做数据访问，不做权限与业务决策；数据范围过滤条件由 Service 计算后作为普通参数传入。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import Archive
from app.models.category import ArchiveCategoryAnnualRequirement
from app.models.department import Department, DepartmentPosition
from app.models.enums import DepartmentType
from app.models.task import ArchiveAnnualTask
from app.models.user import User


def _org_query(
    org_type: DepartmentType | str,
    *,
    keyword: str | None = None,
    status: int | None = None,
    parent_id: int | None = None,
    allowed_ids: list[int] | None = None,
    scope_org_ids: list[int] | None = None,
    kind: str | None = None,
) -> Select[tuple[Department]]:
    """构造组织查询：始终排除软删除。

    - `allowed_ids`：节点 id 白名单（学院列表/树）；
    - `scope_org_ids`：**数据范围例外**白名单，命中「节点本身」「其直接子节点」，
      以及「例外节点的父节点」（保证配置到具体教研室时，组织树仍能显示所属学院）。
      空列表表示范围为 0（不匹配任何行）。
    """
    stmt = select(Department).where(
        Department.deleted_at.is_(None),
        Department.type == str(org_type),
    )
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(Department.name.ilike(like), Department.code.ilike(like)))
    if status is not None:
        stmt = stmt.where(Department.status == status)
    if kind:
        # Phase 307：按机构类型筛（TEACHING 教研室 / FUNCTIONAL 职能部门）
        stmt = stmt.where(Department.kind == str(kind))
    if parent_id is not None:
        stmt = stmt.where(Department.parent_id == parent_id)
    if allowed_ids is not None:
        # 空列表表示范围为空：IN () 不匹配任何行，符合“无可访问组织”的语义。
        stmt = stmt.where(Department.id.in_(allowed_ids))
    if scope_org_ids is not None:
        parent_ids = select(Department.parent_id).where(
            Department.id.in_(scope_org_ids),
            Department.parent_id.is_not(None),
        )
        stmt = stmt.where(
            or_(
                Department.id.in_(scope_org_ids),
                Department.parent_id.in_(scope_org_ids),
                Department.id.in_(parent_ids),
            )
        )
    return stmt.order_by(Department.sort_order.asc(), Department.id.asc())


async def get_by_id(
    session: AsyncSession, org_id: int, *, include_deleted: bool = False
) -> Department | None:
    """按主键取组织；默认不含已软删除。"""
    stmt = select(Department).where(Department.id == org_id)
    if not include_deleted:
        stmt = stmt.where(Department.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_active_by_code(
    session: AsyncSession, code: str, *, exclude_id: int | None = None
) -> Department | None:
    """按编码取活动组织，用于唯一性校验；编辑时排除自身。"""
    stmt = select(Department).where(
        Department.code == code,
        Department.deleted_at.is_(None),
    )
    if exclude_id is not None:
        stmt = stmt.where(Department.id != exclude_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_organizations(
    session: AsyncSession,
    org_type: DepartmentType | str,
    *,
    keyword: str | None = None,
    status: int | None = None,
    parent_id: int | None = None,
    allowed_ids: list[int] | None = None,
    scope_org_ids: list[int] | None = None,
    kind: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Department], int]:
    """分页查询组织，返回 (items, total)。"""
    stmt = _org_query(
        org_type,
        keyword=keyword,
        status=status,
        parent_id=parent_id,
        allowed_ids=allowed_ids,
        scope_org_ids=scope_org_ids,
        kind=kind,
    )
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page_stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    result = await session.execute(page_stmt)
    return list(result.scalars().all()), int(total)


async def list_scoped(
    session: AsyncSession,
    org_type: DepartmentType | str,
    *,
    status: int | None = None,
    parent_id: int | None = None,
    allowed_ids: list[int] | None = None,
    scope_org_ids: list[int] | None = None,
) -> list[Department]:
    """查询范围内的全部组织（不分页），用于组织树构建。"""
    stmt = _org_query(
        org_type,
        status=status,
        parent_id=parent_id,
        allowed_ids=allowed_ids,
        scope_org_ids=scope_org_ids,
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_children(session: AsyncSession, parent_id: int) -> list[Department]:
    """列出某学院的子教研室（活动）。"""
    return await list_scoped(session, DepartmentType.ROOM, parent_id=parent_id)


async def create(session: AsyncSession, **fields: Any) -> Department:
    """创建组织记录并 flush 以获得主键。"""
    record = Department(**fields)
    session.add(record)
    await session.flush()
    return record


async def soft_delete(session: AsyncSession, record: Department) -> None:
    """软删除组织。"""
    record.deleted_at = datetime.now(tz=UTC)
    await session.flush()


async def count_references(session: AsyncSession, org_id: int) -> dict[str, int]:
    """统计引用该组织的活动数据，用于删除前的引用检查。"""
    children = await session.scalar(
        select(func.count())
        .select_from(Department)
        .where(Department.parent_id == org_id, Department.deleted_at.is_(None))
    )
    users = await session.scalar(
        select(func.count())
        .select_from(User)
        .where(
            or_(User.college_id == org_id, User.department_id == org_id),
            User.deleted_at.is_(None),
        )
    )
    archives = await session.scalar(
        select(func.count())
        .select_from(Archive)
        .where(
            or_(Archive.college_id == org_id, Archive.department_id == org_id),
            Archive.deleted_at.is_(None),
        )
    )
    tasks = await session.scalar(
        select(func.count())
        .select_from(ArchiveAnnualTask)
        .where(
            or_(ArchiveAnnualTask.college_id == org_id, ArchiveAnnualTask.department_id == org_id),
            ArchiveAnnualTask.deleted_at.is_(None),
        )
    )
    requirements = await session.scalar(
        select(func.count())
        .select_from(ArchiveCategoryAnnualRequirement)
        .where(
            or_(
                ArchiveCategoryAnnualRequirement.college_id == org_id,
                ArchiveCategoryAnnualRequirement.department_id == org_id,
            ),
            ArchiveCategoryAnnualRequirement.deleted_at.is_(None),
        )
    )
    return {
        "children": int(children or 0),
        "users": int(users or 0),
        "archives": int(archives or 0),
        "tasks": int(tasks or 0),
        "annual_requirements": int(requirements or 0),
    }


async def get_user_by_id(session: AsyncSession, user_id: int) -> User | None:
    """按主键取活动用户，供负责人合法性与数据范围校验。"""
    stmt = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_names(session: AsyncSession, org_ids: list[int]) -> dict[int, str]:
    """批量取组织名称（id → name），用于数据范围推导/例外的回显。"""
    if not org_ids:
        return {}
    stmt = select(Department.id, Department.name).where(Department.id.in_(org_ids))
    result = await session.execute(stmt)
    return {row[0]: row[1] for row in result.all()}


async def get_usernames(session: AsyncSession, user_ids: list[int]) -> dict[int, str]:
    """批量取用户展示名，用于 leader_name 填充。"""
    if not user_ids:
        return {}
    stmt = select(User.id, User.real_name).where(User.id.in_(user_ids))
    result = await session.execute(stmt)
    return {row[0]: row[1] for row in result.all()}


# --------------------------------------------------------------------------- #
# 组织节点岗位（Phase 23 阶段四 4.2b）
# --------------------------------------------------------------------------- #
async def list_positions(
    session: AsyncSession, department_id: int
) -> list[DepartmentPosition]:
    stmt = (
        select(DepartmentPosition)
        .where(
            DepartmentPosition.department_id == department_id,
            DepartmentPosition.deleted_at.is_(None),
        )
        .order_by(DepartmentPosition.position.asc(), DepartmentPosition.id.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def clear_positions(session: AsyncSession, department_id: int) -> None:
    """软删除该节点全部岗位（整体替换前调用）。"""
    await session.execute(
        update(DepartmentPosition)
        .where(
            DepartmentPosition.department_id == department_id,
            DepartmentPosition.deleted_at.is_(None),
        )
        .values(deleted_at=datetime.now(tz=UTC))
    )


async def add_position(
    session: AsyncSession,
    *,
    department_id: int,
    position: str,
    user_id: int,
    is_agent: bool = False,
    remark: str | None = None,
) -> DepartmentPosition:
    row = DepartmentPosition(
        department_id=department_id,
        position=position,
        user_id=user_id,
        is_agent=is_agent,
        remark=remark,
    )
    session.add(row)
    await session.flush()
    return row
