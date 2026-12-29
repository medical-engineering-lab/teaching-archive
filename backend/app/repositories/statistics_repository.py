"""统计聚合仓储：只做数据访问与 SQL，不做权限决策。

口径约定（与 `docs/statistics.md`、`docs/phase57-statistics-rework.md` 对齐）：

- 档案数量：未删除 + 非 `void`，并叠加档案可见性子句（`archive_repository.visibility_condition`）。
- 指标卡 / 维度聚合（Phase 57）：以 `maintenance_item` 为源，`required` 排除 `cancelled`，
  「已归档」= `status in ('finalized','archived')`（**维护档案终态是 `finalized`**，
  项目档案归档是 `archived`；2026-10-06 修复：此前只认 `archived`，导致维护档案完成率恒 0），
  并叠加**与档案完全相同的可见性子句**（`spec_clauses`），
  保证「档案数 ≥ 应提交」且三端满足 超管 ≥ 学院 ≥ 教研。
- 缺失明细 / 待办 / 即将到期（Phase 57 续）：同样以 `maintenance_item` 为源
  （`pending`/`draft` 视为未提交），按维护项归属裁剪数据范围。
- 遗留任务项查询（工作台「最近提交 / 最近退回」）：仍读 `archive_annual_task_item` 的持久化
  状态，由 `task_service.recalculate_task` 回写（Q21），数据范围用 `_item_scope` 裁剪。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from sqlalchemy import ColumnElement, Select, and_, case, false, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic_year import AcademicYear
from app.models.maintenance import MaintenanceItem
from app.models.archive import Archive, ArchiveFile, ArchiveVersion
from app.models.category import ArchiveCategory
from app.models.form import ArchiveForm
from app.models.department import Department
from app.models.enums import DataScope, TaskItemStatus
from app.models.log import OperationLog
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
from app.models.user import User
from app.repositories.archive_repository import VisibilityClause, visibility_condition

Dimension = Literal["year", "college", "department", "category", "responsible"]

REJECTED_ITEM_STATUS = str(TaskItemStatus.REJECTED)
# 2026-10-05：维护项口径的「未提交」——与 item_stats_total / item_stats_by_dimension 的
# 「待处理」完全同源（pending=待维护 / draft=草稿）。
PENDING_MAINTENANCE_STATUSES = ("pending", "draft")

DIMENSION_COLUMNS: dict[str, Any] = {
    "year": Archive.year,
    "college": Archive.college_id,
    "department": Archive.department_id,
    "category": Archive.category_id,
    "responsible": Archive.responsible_user_id,
}

# 2026-10-05：维护项统计改以 maintenance_item 为源 → 维度列也改为 archive 维度
ITEM_DIMENSION_COLUMNS: dict[str, Any] = {
    "year": Archive.year,
    "college": Archive.college_id,
    "department": Archive.department_id,
    "category": Archive.category_id,
    "responsible": MaintenanceItem.user_id,
}


# --------------------------------------------------------------------------- #
# 档案聚合（未删除 + 非 void + 可见性）
# --------------------------------------------------------------------------- #
def _archive_conditions(
    spec_clauses: tuple[VisibilityClause, ...] | None,
    *,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        Archive.deleted_at.is_(None),
        Archive.status != "void",
        # 2026-12-23 用户口径：停用栏目（如 T18-4）的存量档案在「各个端」隐藏 ——
        # 统计（工作台指标 / 统计页 / 缺失清单）与档案列表同一口径。
        Archive.category_id.in_(
            select(ArchiveCategory.id).where(
                ArchiveCategory.deleted_at.is_(None),
                ArchiveCategory.status == 1,
            )
        ),
    ]
    if spec_clauses is not None:
        conditions.append(visibility_condition(spec_clauses))
    if year is not None:
        conditions.append(Archive.year == year)
    if college_id is not None:
        conditions.append(Archive.college_id == college_id)
    if department_id is not None:
        conditions.append(Archive.department_id == department_id)
    if category_id is not None:
        conditions.append(Archive.category_id == category_id)
    return conditions


def _maintenance_scope(
    stmt: Select[Any],
    *,
    data_scope: DataScope,
    scope_college_id: int | None,
    scope_department_id: int | None,
    scope_user_id: int | None,
) -> Select[Any]:
    """维护项数据范围（与 `_scope_args` 对齐）：超管全校 / 学院本院 / 教研本室 / 教师本人。

    2026-10-05：缺失清单与待办迁到 `maintenance_item` 后，按维护项归属裁剪，
    不再走 `archive_annual_task*` 的任务范围。
    """
    if data_scope == DataScope.COLLEGE:
        stmt = stmt.where(MaintenanceItem.college_id == (scope_college_id or -1))
    elif data_scope == DataScope.DEPARTMENT:
        stmt = stmt.where(MaintenanceItem.department_id == (scope_department_id or -1))
    elif data_scope == DataScope.SELF:
        stmt = stmt.where(MaintenanceItem.user_id == (scope_user_id or -1))
    return stmt


async def count_archives(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> int:
    """范围内有效档案总数（未删除 + 非 void）。"""
    stmt = select(func.count()).select_from(Archive).where(
        *_archive_conditions(
            spec_clauses, year=year, college_id=college_id,
            department_id=department_id, category_id=category_id,
        )
    )
    return int(await session.scalar(stmt) or 0)


async def archive_counts(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    dimension: Dimension,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> dict[Any, int]:
    """按维度分组的有效档案计数。"""
    column = DIMENSION_COLUMNS[dimension]
    stmt = (
        select(column, func.count())
        .where(
            *_archive_conditions(
                spec_clauses, year=year, college_id=college_id,
                department_id=department_id, category_id=category_id,
            )
        )
        .group_by(column)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


# --------------------------------------------------------------------------- #
# 任务项聚合（读持久化状态）
# --------------------------------------------------------------------------- #
def _item_scope(
    stmt: Select[Any],
    *,
    data_scope: DataScope,
    scope_college_id: int | None,
    scope_department_id: int | None,
    scope_user_id: int | None,
    scope_org_ids: list[int] | None = None,
) -> Select[Any]:
    """任务项统计的数据范围过滤（4.4：例外节点按 OR 并入）。"""
    exception_condition: ColumnElement[bool] | None = None
    if scope_org_ids:
        exception_condition = or_(
            ArchiveAnnualTask.college_id.in_(scope_org_ids),
            ArchiveAnnualTask.department_id.in_(scope_org_ids),
        )

    def _merge(own: ColumnElement[bool]) -> ColumnElement[bool]:
        """把「数据扩充」节点按 OR 并入；**必须判 is not None**。

        2026-10-01 修复：原写法 `or_(own, exc) if exc else own` 把 SQLAlchemy 子句放进
        布尔上下文，配置了数据扩充（例外节点）后统计接口直接 500：
        `TypeError: Boolean value of this clause is not defined`。
        """
        if exception_condition is None:
            return own
        return or_(own, exception_condition)

    if data_scope == DataScope.COLLEGE:
        own = ArchiveAnnualTask.college_id == (scope_college_id if scope_college_id else -1)
        stmt = stmt.where(_merge(own))
    elif data_scope == DataScope.DEPARTMENT:
        own = ArchiveAnnualTask.department_id == (
            scope_department_id if scope_department_id else -1
        )
        stmt = stmt.where(_merge(own))
    elif data_scope == DataScope.SELF:
        own = ArchiveAnnualTaskItem.responsible_user_id == (
            scope_user_id if scope_user_id else -1
        )
        stmt = stmt.where(_merge(own))
    return stmt


def _item_conditions(
    *,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        ArchiveAnnualTaskItem.deleted_at.is_(None),
        ArchiveAnnualTask.deleted_at.is_(None),
    ]
    if year is not None:
        conditions.append(ArchiveAnnualTask.year == year)
    if college_id is not None:
        conditions.append(ArchiveAnnualTask.college_id == college_id)
    if department_id is not None:
        conditions.append(ArchiveAnnualTask.department_id == department_id)
    if category_id is not None:
        conditions.append(ArchiveAnnualTask.category_id == category_id)
    return conditions


def _join_task(stmt: Select[Any]) -> Select[Any]:
    return stmt.join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)


async def item_stats_by_dimension(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    dimension: Dimension,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> dict[Any, dict[str, int]]:
    """按维度聚合维护项（required / submitted / pending / overdue / completed / reviewing / rejected）。

    2026-10-05 重做：源表从 `archive_annual_task_item` 改为 **maintenance_item**，
    维度列改为 **archive** 维度，并用与档案相同的可见性条件过滤 —— 与指标卡同口径。
    """
    del data_scope, scope_college_id, scope_department_id, scope_user_id, scope_org_ids
    today = dt.date.today()
    column = ITEM_DIMENSION_COLUMNS[dimension]
    stmt = (
        select(
            column,
            func.count(
                case((MaintenanceItem.status != "cancelled", 1), else_=None)
            ).label("required"),
            func.count(
                case(
                    (MaintenanceItem.status.in_(("submitted", "reviewing", "archived")), 1),
                    else_=None,
                )
            ).label("submitted"),
            func.count(
                case((MaintenanceItem.status.in_(("pending", "draft")), 1), else_=None)
            ).label("pending"),
            func.count(
                case(
                    (
                        and_(
                            MaintenanceItem.status.in_(("pending", "draft")),
                            MaintenanceItem.deadline.is_not(None),
                            MaintenanceItem.deadline < today,
                        ),
                        1,
                    ),
                    else_=None,
                )
            ).label("overdue"),
            func.count(
                # 2026-10-06 修复：维护档案终态是 `finalized`（Phase 64/68 后不再产生
                # `archived`，读时归一为 finalized），项目档案归档才是 `archived`。
                # 只认 archived 会让维护档案的「已归档 / 完成率」恒为 0。
                case(
                    (MaintenanceItem.status.in_(("finalized", "archived")), 1),
                    else_=None,
                )
            ).label("completed"),
            func.count(
                case((MaintenanceItem.status.in_(("submitted", "reviewing")), 1), else_=None)
            ).label("reviewing"),
            func.count(
                case((MaintenanceItem.status == "rejected", 1), else_=None)
            ).label("rejected"),
        )
        .select_from(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            *_archive_conditions(
                spec_clauses,
                year=year,
                college_id=college_id,
                department_id=department_id,
                category_id=category_id,
            )
        )
        .group_by(column)
    )
    result = await session.execute(stmt)
    return {
        row[0]: {
            "required": int(row[1]),
            "submitted": int(row[2]),
            "pending": int(row[3]),
            "overdue": int(row[4]),
            "completed": int(row[5]),
            "reviewing": int(row[6]),
            "rejected": int(row[7]),
        }
        for row in result.all()
    }


async def item_stats_total(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> dict[str, int]:
    """全体维护项统计（不带维度）。

    2026-10-05 重做：改以 **maintenance_item** 为源（旧实现读 `archive_annual_task_item`，
    那条链路在 Phase 34 已下线，导致维护档案/项目档案根本没被统计），
    并用**与档案完全相同的可见性条件**（`spec_clauses`）过滤，保证
    `档案数 >= 应提交` 且三端满足 超管 >= 学院 >= 教研 的包含关系。
    """
    del data_scope, scope_college_id, scope_department_id, scope_user_id, scope_org_ids
    today = dt.date.today()
    stmt = (
        select(
            func.count(
                case((MaintenanceItem.status != "cancelled", 1), else_=None)
            ).label("required"),
            func.count(
                case((MaintenanceItem.status.in_(("submitted", "reviewing", "archived")), 1), else_=None)
            ).label("submitted"),
            func.count(
                case((MaintenanceItem.status.in_(("pending", "draft")), 1), else_=None)
            ).label("pending"),
            func.count(
                case(
                    (
                        and_(
                            MaintenanceItem.status.in_(("pending", "draft")),
                            MaintenanceItem.deadline.is_not(None),
                            MaintenanceItem.deadline < today,
                        ),
                        1,
                    ),
                    else_=None,
                )
            ).label("overdue"),
            func.count(
                # 2026-10-06 修复：维护档案终态是 `finalized`（Phase 64/68 后不再产生
                # `archived`，读时归一为 finalized），项目档案归档才是 `archived`。
                # 只认 archived 会让维护档案的「已归档 / 完成率」恒为 0。
                case(
                    (MaintenanceItem.status.in_(("finalized", "archived")), 1),
                    else_=None,
                )
            ).label("completed"),
            func.count(
                case((MaintenanceItem.status.in_(("submitted", "reviewing")), 1), else_=None)
            ).label("reviewing"),
            func.count(
                case((MaintenanceItem.status == "rejected", 1), else_=None)
            ).label("rejected"),
        )
        .select_from(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            *_archive_conditions(
                spec_clauses,
                year=year,
                college_id=college_id,
                department_id=department_id,
                category_id=category_id,
            )
        )
    )
    row = (await session.execute(stmt)).one()
    return {
        "required": int(row[0]),
        "submitted": int(row[1]),
        "pending": int(row[2]),
        "overdue": int(row[3]),
        "completed": int(row[4]),
        "reviewing": int(row[5]),
        "rejected": int(row[6]),
    }


# --------------------------------------------------------------------------- #
# 文件类型分布与转换状态
# --------------------------------------------------------------------------- #
def _current_version_file_join(
    spec_clauses: tuple[VisibilityClause, ...] | None,
    *,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> Select[Any]:
    conditions = _archive_conditions(
        spec_clauses, year=year, college_id=college_id,
        department_id=department_id, category_id=category_id,
    )
    conditions += [
        Archive.current_version_id.is_not(None),
        ArchiveVersion.deleted_at.is_(None),
        ArchiveFile.deleted_at.is_(None),
    ]
    return (
        select(Archive)
        .join(ArchiveVersion, ArchiveVersion.id == Archive.current_version_id)
        .join(ArchiveFile, ArchiveFile.id == ArchiveVersion.file_id)
        .where(*conditions)
    )


async def file_type_distribution(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> dict[str, int]:
    """按当前有效版本的 `file_type` 统计（历史版本不计入）。"""
    base = _current_version_file_join(
        spec_clauses, year=year, college_id=college_id,
        department_id=department_id, category_id=category_id,
    )
    # 2026-10-05 修复：原来 select_from(base.subquery()) 却没把 ArchiveFile 关联上，
    # 产生笛卡尔积（5 个档案 × 5 个文件 = 25），文件类型分布整体偏大。
    sub = base.subquery()
    stmt = (
        select(ArchiveFile.file_type, func.count())
        .select_from(sub)
        .join(ArchiveVersion, ArchiveVersion.id == sub.c.current_version_id)
        .join(ArchiveFile, ArchiveFile.id == ArchiveVersion.file_id)
        .group_by(ArchiveFile.file_type)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


async def conversion_status_counts(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
) -> dict[str, int]:
    """原文件转换状态计数（`success/(success+failed)`，不含 `not_required`）。"""
    conditions = _archive_conditions(spec_clauses) + [
        ArchiveFile.file_kind == "original",
        ArchiveFile.deleted_at.is_(None),
        ArchiveVersion.deleted_at.is_(None),
    ]
    stmt = (
        select(ArchiveFile.conversion_status, func.count())
        .select_from(ArchiveFile)
        .join(ArchiveVersion, ArchiveVersion.file_id == ArchiveFile.id)
        .join(Archive, Archive.id == ArchiveVersion.archive_id)
        .where(*conditions)
        .group_by(ArchiveFile.conversion_status)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


async def failed_conversion_files(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    limit: int = 5,
) -> list[tuple[int, str, int]]:
    """转换失败的原文件：[(file_id, original_name, archive_id)]，用于 Dashboard 待办。"""
    conditions = _archive_conditions(spec_clauses) + [
        ArchiveFile.file_kind == "original",
        ArchiveFile.deleted_at.is_(None),
        ArchiveFile.conversion_status == "failed",
        ArchiveVersion.deleted_at.is_(None),
    ]
    stmt = (
        select(ArchiveFile.id, ArchiveFile.original_name, Archive.id)
        .select_from(ArchiveFile)
        .join(ArchiveVersion, ArchiveVersion.file_id == ArchiveFile.id)
        .join(Archive, Archive.id == ArchiveVersion.archive_id)
        .where(*conditions)
        .order_by(ArchiveFile.id.desc())
        .limit(limit)
    )
    return [(int(r[0]), str(r[1]), int(r[2])) for r in (await session.execute(stmt)).all()]


async def archives_without_valid_version(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    limit: int = 5,
) -> list[tuple[int, str]]:
    """已关联任务项但没有任何有效版本的档案：[(archive_id, name)]。"""
    has_version = (
        select(ArchiveVersion.id)
        .where(
            ArchiveVersion.archive_id == Archive.id,
            ArchiveVersion.deleted_at.is_(None),
        )
        .exists()
    )
    conditions = _archive_conditions(spec_clauses) + [
        Archive.task_item_id.is_not(None),
        ~has_version,
    ]
    stmt = select(Archive.id, Archive.name).where(*conditions).order_by(Archive.id.desc()).limit(limit)
    return [(int(r[0]), str(r[1])) for r in (await session.execute(stmt)).all()]


# --------------------------------------------------------------------------- #
# 缺失明细
# --------------------------------------------------------------------------- #
async def missing_items(
    session: AsyncSession,
    *,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """未提交的维护项明细（`pending`/`draft`），供「缺失清单」与工作台待办使用。

    2026-10-05 重做：源表从 `archive_annual_task_item`（Phase 34 后不再产生新数据）
    改为 **`maintenance_item`**，与指标卡 / 维度表的「应提交 / 待处理」完全同源。
    数据范围按维护项归属裁剪（ALL=全校 / COLLEGE=本院 / DEPARTMENT=本室 / SELF=本人），
    并叠加与档案一致的「未删除 + 非 void」条件，保证 缺失清单 ⊆ 应提交。
    """
    del scope_org_ids  # 统计口径不看「数据扩充」，与 _scope_args 一致
    today = dt.date.today()
    title = func.coalesce(Archive.name, ArchiveForm.name, literal(""))
    stmt = (
        select(
            MaintenanceItem.id,
            MaintenanceItem.user_id,
            MaintenanceItem.deadline,
            MaintenanceItem.status,
            MaintenanceItem.year,
            MaintenanceItem.college_id,
            MaintenanceItem.department_id,
            Archive.id,
            Archive.category_id,
            ArchiveCategory.name,
            title,
        )
        .select_from(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .outerjoin(ArchiveForm, ArchiveForm.id == MaintenanceItem.form_id)
        .outerjoin(ArchiveCategory, ArchiveCategory.id == Archive.category_id)
        .where(
            *_archive_conditions(
                None,
                year=year,
                college_id=college_id,
                department_id=department_id,
                category_id=category_id,
            ),
            MaintenanceItem.status.in_(PENDING_MAINTENANCE_STATUSES),
        )
        .order_by(MaintenanceItem.deadline.asc().nulls_last(), MaintenanceItem.id.asc())
        .limit(limit)
    )
    stmt = _maintenance_scope(
        stmt,
        data_scope=data_scope,
        scope_college_id=scope_college_id,
        scope_department_id=scope_department_id,
        scope_user_id=scope_user_id,
    )
    rows: list[dict[str, Any]] = []
    for row in (await session.execute(stmt)).all():
        deadline = row[2]
        overdue_days = max((today - deadline).days, 0) if deadline else 0
        rows.append(
            {
                "item_id": int(row[0]),
                # 维护链路口径没有任务项 → 保持字段存在（兼容工作台 schema），值为 None
                "task_id": None,
                "title": str(row[10]) or f"维护项 #{int(row[0])}",
                "responsible_user_id": int(row[1]),
                "deadline": deadline,
                "status": str(row[3]),
                "year": int(row[4]),
                "college_id": int(row[5]),
                "department_id": int(row[6]),
                "archive_id": int(row[7]),
                "category_id": int(row[8]),
                "category_name": row[9],
                "overdue_days": overdue_days,
            }
        )
    return rows


async def due_soon_count(
    session: AsyncSession,
    *,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    year: int | None = None,
    days: int = 7,
    today: dt.date | None = None,
) -> int:
    """即将到期：`deadline` 落在 `[today, today+days]` 且仍未提交的维护项数。

    2026-10-05：与「缺失清单」同源（`maintenance_item` 的 pending/draft）；
    已逾期单独计数（`item_stats_total` 的 `overdue`），两者不重叠。
    """
    del scope_org_ids
    day = today or dt.date.today()
    end = day + dt.timedelta(days=days)
    stmt = (
        select(func.count())
        .select_from(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            *_archive_conditions(None, year=year),
            MaintenanceItem.status.in_(PENDING_MAINTENANCE_STATUSES),
            MaintenanceItem.deadline.is_not(None),
            MaintenanceItem.deadline >= day,
            MaintenanceItem.deadline <= end,
        )
    )
    stmt = _maintenance_scope(
        stmt,
        data_scope=data_scope,
        scope_college_id=scope_college_id,
        scope_department_id=scope_department_id,
        scope_user_id=scope_user_id,
    )
    return int(await session.scalar(stmt) or 0)


async def recent_item_activity(
    session: AsyncSession,
    *,
    kind: str,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """范围内最近流转的任务项（工作台用，**读持久化状态而非审计日志**）。

    - `kind="submitted"`：已提交过（`submitted_at` 非空）按提交时间倒序；
    - `kind="rejected"`：当前被退回（`status=rejected`）按审核时间倒序（含退回原因）。
    """
    conditions = list(_item_conditions())
    order_column: Any
    if kind == "submitted":
        conditions.append(ArchiveAnnualTaskItem.submitted_at.is_not(None))
        order_column = ArchiveAnnualTaskItem.submitted_at
    elif kind == "rejected":
        conditions.append(ArchiveAnnualTaskItem.status == REJECTED_ITEM_STATUS)
        conditions.append(ArchiveAnnualTaskItem.reviewed_at.is_not(None))
        order_column = ArchiveAnnualTaskItem.reviewed_at
    else:  # pragma: no cover - 调用方固定传 submitted/rejected
        raise ValueError(f"未知的任务项活动类型: {kind}")

    stmt = (
        select(
            ArchiveAnnualTaskItem.id,
            ArchiveAnnualTaskItem.task_id,
            ArchiveAnnualTaskItem.title,
            ArchiveAnnualTaskItem.status,
            ArchiveAnnualTaskItem.deadline,
            ArchiveAnnualTaskItem.submitted_at,
            ArchiveAnnualTaskItem.reviewed_at,
            ArchiveAnnualTaskItem.reject_reason,
            ArchiveAnnualTaskItem.responsible_user_id,
            ArchiveAnnualTask.year,
            ArchiveAnnualTask.category_id,
            ArchiveCategory.name,
        )
        .select_from(ArchiveAnnualTaskItem)
        .where(*conditions)
        .order_by(order_column.desc())
        .limit(limit)
    )
    stmt = _join_task(stmt)
    stmt = stmt.outerjoin(ArchiveCategory, ArchiveCategory.id == ArchiveAnnualTask.category_id)
    stmt = _item_scope(
        stmt,
        data_scope=data_scope,
        scope_college_id=scope_college_id,
        scope_department_id=scope_department_id,
        scope_user_id=scope_user_id,
        scope_org_ids=scope_org_ids,
    )
    return [
        {
            "item_id": int(row[0]),
            "task_id": int(row[1]),
            "title": str(row[2]),
            "status": str(row[3]),
            "deadline": row[4],
            "submitted_at": row[5],
            "reviewed_at": row[6],
            "reject_reason": row[7],
            "responsible_user_id": int(row[8]),
            "year": int(row[9]),
            "category_id": int(row[10]),
            "category_name": row[11],
        }
        for row in (await session.execute(stmt)).all()
    ]


async def recent_uploads(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """可见范围内最近上传的档案（工作台用；同一套可见性子句）。"""
    stmt = (
        select(
            Archive.id,
            Archive.name,
            Archive.archive_no,
            Archive.status,
            Archive.year,
            ArchiveCategory.name,
            Archive.created_at,
        )
        .outerjoin(ArchiveCategory, ArchiveCategory.id == Archive.category_id)
        .where(*_archive_conditions(spec_clauses))
        .order_by(Archive.created_at.desc(), Archive.id.desc())
        .limit(limit)
    )
    return [
        {
            "archive_id": int(row[0]),
            "name": str(row[1]),
            "archive_no": str(row[2]),
            "status": str(row[3]),
            "year": int(row[4]),
            "category_name": row[5],
            "created_at": row[6],
        }
        for row in (await session.execute(stmt)).all()
    ]


async def pending_task_summaries(
    session: AsyncSession,
    *,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """未提交维护项的「学年 + 栏目」汇总（供 Dashboard 待办文案）。

    2026-10-05：改按 `maintenance_item` 聚合，口径与缺失清单一致。
    """
    del scope_org_ids
    count_col = func.count(MaintenanceItem.id)
    stmt = (
        select(MaintenanceItem.year, Archive.category_id, count_col)
        .select_from(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            *_archive_conditions(None),
            MaintenanceItem.status.in_(PENDING_MAINTENANCE_STATUSES),
        )
        .group_by(MaintenanceItem.year, Archive.category_id)
        .order_by(count_col.desc())
        .limit(limit)
    )
    stmt = _maintenance_scope(
        stmt,
        data_scope=data_scope,
        scope_college_id=scope_college_id,
        scope_department_id=scope_department_id,
        scope_user_id=scope_user_id,
    )
    return [
        {"year": int(r[0]), "category_id": int(r[1]), "pending_count": int(r[2])}
        for r in (await session.execute(stmt)).all()
    ]


# --------------------------------------------------------------------------- #
# 组织 / 人员 / 学年
# --------------------------------------------------------------------------- #
async def organization_counts(
    session: AsyncSession,
    *,
    data_scope: DataScope,
    college_id: int | None,
    department_id: int | None,
    scope_org_ids: list[int] | None = None,
) -> dict[str, int | None]:
    """组织与人员数量；按数据范围裁剪，教师（SELF）不返回（None）。

    4.4：例外节点的人员/教研室按 OR 并入计数（college_count 保持结构语义 1）。
    """
    exceptions = scope_org_ids or []
    if data_scope == DataScope.SELF:
        return {"college_count": None, "department_count": None, "user_count": None}
    if data_scope == DataScope.COLLEGE:
        users = await session.scalar(
            select(func.count()).select_from(User).where(
                User.deleted_at.is_(None),
                or_(
                    User.college_id == (college_id or -1),
                    User.department_id.in_(exceptions) if exceptions else false(),
                    User.college_id.in_(exceptions) if exceptions else false(),
                ),
            )
        )
        rooms = await session.scalar(
            select(func.count()).select_from(Department).where(
                Department.deleted_at.is_(None),
                or_(
                    Department.parent_id == (college_id or -1),
                    Department.id.in_(exceptions) if exceptions else false(),
                ),
            )
        )
        return {
            "college_count": 1,
            "department_count": int(rooms or 0),
            "user_count": int(users or 0),
        }
    if data_scope == DataScope.DEPARTMENT:
        users = await session.scalar(
            select(func.count()).select_from(User).where(
                User.deleted_at.is_(None),
                or_(
                    User.department_id == (department_id or -1),
                    User.department_id.in_(exceptions) if exceptions else false(),
                ),
            )
        )
        return {"college_count": 1, "department_count": 1, "user_count": int(users or 0)}

    colleges = await session.scalar(
        select(func.count()).select_from(Department).where(
            Department.deleted_at.is_(None), Department.type == "COLLEGE"
        )
    )
    rooms = await session.scalar(
        select(func.count()).select_from(Department).where(
            Department.deleted_at.is_(None), Department.type == "ROOM"
        )
    )
    users = await session.scalar(
        select(func.count()).select_from(User).where(User.deleted_at.is_(None))
    )
    return {
        "college_count": int(colleges or 0),
        "department_count": int(rooms or 0),
        "user_count": int(users or 0),
    }


async def year_labels(session: AsyncSession) -> dict[int, str]:
    """学年 -> label 映射（趋势展示名）。"""
    stmt = select(AcademicYear.start_year, AcademicYear.label).where(
        AcademicYear.deleted_at.is_(None)
    )
    return {int(r[0]): str(r[1]) for r in (await session.execute(stmt)).all()}


async def trend_series(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    data_scope: DataScope = DataScope.ALL,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    scope_org_ids: list[int] | None = None,
    limit_years: int = 6,
) -> dict[int, dict[str, int]]:
    """按学年聚合档案数与任务项口径（年度趋势）。"""
    archive_counts_map = await archive_counts(
        session, spec_clauses=spec_clauses, dimension="year"
    )
    item_counts = await item_stats_by_dimension(
        session,
        spec_clauses=spec_clauses,
        dimension="year",
        data_scope=data_scope,
        scope_college_id=scope_college_id,
        scope_department_id=scope_department_id,
        scope_user_id=scope_user_id,
        scope_org_ids=scope_org_ids,
    )
    years = sorted(set(archive_counts_map) | set(item_counts), reverse=True)[:limit_years]
    return {
        year: {
            "archive_count": archive_counts_map.get(year, 0),
            **item_counts.get(
                year,
                {
                    "required": 0,
                    "submitted": 0,
                    "pending": 0,
                    "overdue": 0,
                    "completed": 0,
                    "reviewing": 0,
                    "rejected": 0,
                },
            ),
        }
        for year in years
    }


# --------------------------------------------------------------------------- #
# 最近活动（提前消费 Phase 3 起写入的 operation_log）
# --------------------------------------------------------------------------- #
async def recent_activities(
    session: AsyncSession, *, user_id: int | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    stmt = select(OperationLog)
    if user_id is not None:
        stmt = stmt.where(OperationLog.user_id == user_id)
    stmt = stmt.order_by(OperationLog.created_at.desc(), OperationLog.id.desc()).limit(limit)
    return [
        {
            "id": log.id,
            "username": log.username,
            "module": log.module,
            "operation_type": log.operation_type,
            "target_name": log.target_name,
            "result": log.result,
            "created_at": log.created_at,
        }
        for log in (await session.scalars(stmt)).all()
    ]
