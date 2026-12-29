"""维护链路统计（Phase 27 方案第七章）。

统计从「任务中心」整体搬进「统计分析」，本模块只服务学院 / 教研室两级看板：
学院 → 教研室 → 教师 三层下钻；默认看学院与教研室汇总，教师明细按数据范围下钻。

口径说明：
- 维护项 `maintenance_item` 是唯一计数源（配置 `maintenance_assignment` 只算「已配置」，不算进度）；
- 「待审核」= `status='reviewing'`；「已归档」= `status='archived'`
  （沿用 Phase 24 维护项状态 CHECK，本轮不引入新状态）；
- 完成率 = 已完成（completed/archived）/ 维护项总数，与 `DepartmentTaskProgress` 分桶口径一致；
- 学院直发个人（`source_type='COLLEGE_DIRECT'`）**计入统计**，不因不挂教研室任务而漏算；
- 只读：本模块不写任何表，不参与审核与归档。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.models.department import Department
from app.models.enums import DataScope
from app.models.maintenance import (
    DepartmentTask,
    MaintenanceAssignment,
    MaintenanceItem,
    TaskBatch,
)
from app.models.user import User, User as SysUser

# 「已完成」分桶：completed（审核通过）与 archived（已落库）都算完成（业务口径第 5 条）
_DONE = ("completed", "archived")


def _rate(done: int, total: int) -> float:
    return round(done / total, 4) if total else 0.0


def _resolve_scope(principal: Principal, college_id: int | None) -> int | None:
    """超管可传 college_id 自由看；学院管理员锁本院；其余（无学院）返回 None。"""
    if principal.is_super:
        return college_id
    return principal.college_id


def _resolve_department(principal: Principal, department_id: int | None) -> int | None:
    """教研室管理员只能看本室；学院 / 超管可自由下钻到指定教研室。"""
    if principal.data_scope == DataScope.DEPARTMENT:
        return principal.department_id
    return department_id


def _bucket_expr():
    """按维护项状态分桶的聚合表达式（同源口径，避免各处重复实现）。"""
    return {
        "pending": func.sum(case((MaintenanceItem.status == "pending", 1), else_=0)),
        "submitted": func.sum(case((MaintenanceItem.status == "submitted", 1), else_=0)),
        "reviewing": func.sum(case((MaintenanceItem.status == "reviewing", 1), else_=0)),
        "rejected": func.sum(case((MaintenanceItem.status == "rejected", 1), else_=0)),
        "completed": func.sum(case((MaintenanceItem.status == "completed", 1), else_=0)),
        "archived": func.sum(case((MaintenanceItem.status == "archived", 1), else_=0)),
        "done": func.sum(case((MaintenanceItem.status.in_(_DONE), 1), else_=0)),
    }


def _normalize(raw: dict[str, Any] | None, total: int) -> dict[str, Any]:
    buckets = {k: int(v or 0) for k, v in (raw or {}).items()}
    done = sum(v for k, v in buckets.items() if k in _DONE)
    return {
        "total": total,
        "pending": buckets.get("pending", 0),
        "submitted": buckets.get("submitted", 0),
        "reviewing": buckets.get("reviewing", 0),
        "rejected": buckets.get("rejected", 0),
        "completed": buckets.get("completed", 0),
        "archived": buckets.get("archived", 0),
        "done": done,
        "completion_rate": _rate(done, total),
    }


async def _item_buckets(
    session: AsyncSession, *, college_id: int | None, department_id: int | None
) -> dict[str, Any]:
    """指定学院 / 教研室下的维护项分桶（含来源分布）。"""
    base = select(func.count()).select_from(MaintenanceItem)
    if college_id is not None:
        base = base.where(MaintenanceItem.college_id == college_id)
    if department_id is not None:
        base = base.where(MaintenanceItem.department_id == department_id)
    total = int(await session.scalar(base) or 0)

    out: dict[str, Any] = {}
    if total:
        exprs = _bucket_expr()
        stmt = select(
            exprs["pending"],
            exprs["submitted"],
            exprs["reviewing"],
            exprs["rejected"],
            exprs["completed"],
            exprs["archived"],
            exprs["done"],
        ).select_from(MaintenanceItem)
        if college_id is not None:
            stmt = stmt.where(MaintenanceItem.college_id == college_id)
        if department_id is not None:
            stmt = stmt.where(MaintenanceItem.department_id == department_id)
        row = (await session.execute(stmt)).one()
        keys = [
            "pending",
            "submitted",
            "reviewing",
            "rejected",
            "completed",
            "archived",
            "done",
        ]
        raw = dict(zip(keys, [int(v or 0) for v in row], strict=False))
        out = _normalize(raw, total)

        src_stmt = select(MaintenanceItem.source_type, func.count()).select_from(MaintenanceItem)
        if college_id is not None:
            src_stmt = src_stmt.where(MaintenanceItem.college_id == college_id)
        if department_id is not None:
            src_stmt = src_stmt.where(MaintenanceItem.department_id == department_id)
        src_stmt = src_stmt.group_by(MaintenanceItem.source_type)
        out["by_source"] = {str(s): int(c or 0) for s, c in (await session.execute(src_stmt)).all()}
    else:
        out = _normalize({}, 0)
        out["by_source"] = {}
    return out


async def _project_counts(session: AsyncSession, *, college_id: int | None) -> dict[str, Any]:
    stmt = select(TaskBatch.status, func.count()).select_from(TaskBatch)
    if college_id is not None:
        stmt = stmt.where(TaskBatch.college_id == college_id)
    stmt = stmt.group_by(TaskBatch.status)
    rows = {str(s): int(c or 0) for s, c in (await session.execute(stmt)).all()}
    keys = ["draft", "published", "in_progress", "partial", "completed", "cancelled"]
    return {
        "total": sum(rows.values()),
        **{k: rows.get(k, 0) for k in keys},
        "by_status": rows,
    }


async def college_overview(
    session: AsyncSession,
    *,
    principal: Principal,
    college_id: int | None = None,
    department_id: int | None = None,
) -> dict[str, Any]:
    """学院项目进度 / 各教研室接收情况 / 维护配置数量 / 教师维护完成率 / 待审核 / 已归档。

    教研室管理员（DataScope.DEPARTMENT）被强制锁到本室，只返回本室的汇总与来源分布。
    """
    scope = _resolve_scope(principal, college_id)
    dept_scope = _resolve_department(principal, department_id)
    projects = await _project_counts(session, college_id=scope)

    departments: list[dict[str, Any]] = []
    if scope is not None:
        dept_rows = (
            await session.execute(
                select(Department.id, Department.name)
                .where(
                    Department.deleted_at.is_(None),
                    Department.type == "DEPARTMENT",
                )
                .order_by(Department.id)
            )
        ).all()
        dept_names = {int(r[0]): r[1] for r in dept_rows}
        if dept_scope is not None:
            dept_names = {k: v for k, v in dept_names.items() if k == dept_scope}

        # 各教研室承接的学院项目数（department_task 才是「下发到本教研室」的口径）
        dept_task_counts = dict(
            (
                int(d), int(c or 0)
            )
            for d, c in (
                await session.execute(
                    select(DepartmentTask.department_id, func.count())
                    .select_from(DepartmentTask)
                    .where(DepartmentTask.college_id == scope)
                    .group_by(DepartmentTask.department_id)
                )
            ).all()
        ) or {}

        # 各教研室的「维护配置数量」（assignment 数，默认链路 = 教研室自己配的）
        configured_counts = dict(
            (
                int(d), int(c or 0)
            )
            for d, c in (
                await session.execute(
                    select(DepartmentTask.department_id, func.count())
                    .select_from(MaintenanceAssignment)
                    .join(DepartmentTask, DepartmentTask.id == MaintenanceAssignment.department_task_id)
                    .where(DepartmentTask.college_id == scope)
                    .group_by(DepartmentTask.department_id)
                )
            ).all()
        ) or {}
        # 学院直发个人的配置数（不挂教研室任务，按教师所属教研室归集；跨教研室专项时教师可能无教研室）
        direct_counts = dict(
            (
                int(d), int(c or 0)
            )
            for d, c in (
                await session.execute(
                    select(SysUser.department_id, func.count())
                    .select_from(MaintenanceAssignment)
                    .join(SysUser, SysUser.id == MaintenanceAssignment.user_id)
                    .where(
                        MaintenanceAssignment.source_type == "COLLEGE_DIRECT",
                        MaintenanceAssignment.department_task_id.is_(None),
                        SysUser.college_id == scope,
                    )
                    .group_by(SysUser.department_id)
                )
            ).all()
            if d is not None
        ) or {}

        for dept_id, dept_name in dept_names.items():
            buckets = await _item_buckets(session, college_id=scope, department_id=dept_id)
            departments.append(
                {
                    "department_id": dept_id,
                    "department_name": dept_name,
                    "department_task_count": dept_task_counts.get(dept_id, 0),
                    # 学院默认不逐个配教师 → 默认链路配置数；直发是例外，单列
                    "configured": configured_counts.get(dept_id, 0),
                    "direct_configured": direct_counts.get(dept_id, 0),
                    "items_total": buckets["total"],
                    "pending": buckets["pending"],
                    "submitted": buckets["submitted"],
                    "reviewing": buckets["reviewing"],
                    "rejected": buckets["rejected"],
                    "completed": buckets["completed"],
                    "archived": buckets["archived"],
                    "completion_rate": buckets["completion_rate"],
                }
            )

    college_items = await _item_buckets(session, college_id=scope, department_id=dept_scope)
    return {
        "college_id": scope,
        "projects": projects,
        "departments": departments,
        "review": {"reviewing": college_items["reviewing"], "archived": college_items["archived"]},
        "items": {
            "total": college_items["total"],
            "pending": college_items["pending"],
            "done": college_items["done"],
            "completion_rate": college_items["completion_rate"],
        },
        "sources": college_items.get("by_source", {}),
    }


async def teacher_rows(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "user_id",
    sort_order: str = "asc",
) -> dict[str, Any]:
    """教师维护明细（学院 → 教研室 → 教师下钻）。"""
    scope = _resolve_scope(principal, college_id)
    dept_scope = _resolve_department(principal, department_id)
    safe_page = max(page, 1)
    safe_size = min(max(page_size, 1), 100)

    exprs = _bucket_expr()
    # Phase 348：聚合表的排序白名单（键为前端列 prop，值为 SQL 表达式）
    sortable = {
        "user_id": User.id,
        "user_name": User.real_name,
        "department_name": Department.name,
        "items_total": func.count(MaintenanceItem.id),
        "done": exprs["done"],
        "reviewing": exprs["reviewing"],
        "archived": exprs["archived"],
    }
    column = sortable.get(sort_by, User.id)
    order = column.desc() if sort_order.lower() == "desc" else column.asc()
    stmt = (
        select(
            User.id,
            User.real_name,
            Department.id,
            Department.name,
            func.count(MaintenanceItem.id),
            exprs["done"],
            exprs["reviewing"],
            exprs["archived"],
        )
        .select_from(User)
        .join(MaintenanceItem, MaintenanceItem.user_id == User.id)
        .join(Department, Department.id == MaintenanceItem.department_id, isouter=True)
    )
    if scope is not None:
        stmt = stmt.where(MaintenanceItem.college_id == scope)
    if dept_scope is not None:
        stmt = stmt.where(MaintenanceItem.department_id == dept_scope)
    if year is not None:
        stmt = stmt.where(MaintenanceItem.year == year)
    if keyword:
        stmt = stmt.where(User.real_name.like(f"%{keyword}%"))
    stmt = stmt.group_by(User.id, User.real_name, Department.id, Department.name)

    total = int(await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        await session.execute(
            stmt.order_by(order, User.id.asc())
            .offset((safe_page - 1) * safe_size)
            .limit(safe_size)
        )
    ).all()

    items: list[dict[str, Any]] = []
    for user_id, real_name, dept_id, dept_name, count, done, reviewing, archived in rows:
        done_i = int(done or 0)
        count_i = int(count or 0)
        items.append(
            {
                "user_id": int(user_id),
                "user_name": real_name,
                "department_id": int(dept_id) if dept_id is not None else None,
                "department_name": dept_name,
                "items_total": count_i,
                "done": done_i,
                "completion_rate": _rate(done_i, count_i),
                "reviewing": int(reviewing or 0),
                "archived": int(archived or 0),
            }
        )
    return {"items": items, "total": total}
