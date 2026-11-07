"""统计与 Dashboard 服务。

口径单一来源（Q21）：任务项的 required/submitted 直接读取重算领域
（`task_service.recalculate_task`）写入的持久化状态；档案数量排除 `void` 并叠加
档案可见性子句；完成率复用 `task_service.completion_rate`（required=0 记 100%）。
"""

from __future__ import annotations

import datetime as dt
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.models.enums import DataScope
from app.repositories import (
    academic_year_repository,
    category_repository,
    notification_repository,
    statistics_repository,
    user_repository,
)
from app.repositories.archive_repository import VisibilityClause
from app.schemas.statistics import (
    ActivityRow,
    DashboardSummary,
    DashboardTodo,
    DashboardTodos,
    DimensionStatRow,
    DimensionStats,
    FileTypeSlice,
    FileTypeStats,
    MissingItemRow,
    MissingReport,
    OverviewStats,
    RecentActivity,
    TrendPoint,
    TrendSeries,
    Workbench,
    WorkbenchArchiveRow,
    WorkbenchNotificationRow,
    WorkbenchTaskItem,
)
from app.services.task_service import completion_rate

MODULE = "statistics"

DimensionFilter = (
    "year | college | department | category | responsible"
)

_TODOS_PER_TYPE = 5

# 任务项计数缺省值（无数据的维度分组）：与 statistics_repository 的聚合键对齐
_EMPTY_ITEM_STATS: dict[str, int] = {
    "required": 0,
    "submitted": 0,
    "pending": 0,
    "overdue": 0,
    "completed": 0,
    "reviewing": 0,
    "rejected": 0,
}


def _now() -> dt.datetime:
    return dt.datetime.now(tz=dt.UTC)


def _clauses(principal: Principal) -> tuple[VisibilityClause, ...]:
    """统计专用的档案可见性子句。

    2026-10-01：**剔除「数据扩充」节点（exception_org）** —— 统计只按职务默认范围
    （超管=全校 / 学院管理员=本院 / 教研室管理员=本教研室 / 教师=本人），
    扩充范围只用于档案/任务列表的只读查看，不参与统计口径。
    """
    from app.services import archive_service

    return tuple(
        clause
        for clause in archive_service.visibility_clauses(principal)
        if getattr(clause, "kind", None) != "exception_org"
    )


def _scope_args(principal: Principal) -> dict[str, Any]:
    """统计口径的数据范围：**只按职务默认范围**（超管=全校 / 学院管理员=本院 /
    教研室管理员=本教研室 / 教师=本人）。

    2026-10-01：统计**不受「数据扩充」影响** —— 数据扩充只用于看其它组织的业务数据
    （如学院管理员查看其它学院档案），统计仍然只统计本院（本教研室），
    避免出现「因为扩充了外院，本院统计被混入其它学院数据」。
    """
    return {
        "data_scope": principal.data_scope,
        "scope_college_id": principal.college_id,
        "scope_department_id": principal.department_id,
        "scope_user_id": principal.user_id,
        "scope_org_ids": None,
    }


def build_dimension_rows(
    *,
    dimension: str,
    archive_counts: dict[Any, int],
    item_stats: dict[Any, dict[str, int]],
    names: dict[Any, str | None],
) -> list[DimensionStatRow]:
    """纯函数：合并档案计数与任务项口径为维度行（测试可直接驱动）。"""
    keys = sorted(
        set(archive_counts) | set(item_stats),
        key=lambda key: (str(key)),
    )
    rows: list[DimensionStatRow] = []
    for key in keys:
        archives = int(archive_counts.get(key, 0))
        stats = item_stats.get(key, _EMPTY_ITEM_STATS)
        name = names.get(key)
        if dimension == "year" and name is None and isinstance(key, int):
            name = f"{key}-{key + 1}"
        rows.append(
            DimensionStatRow(
                key_id=int(key) if isinstance(key, int) else None,
                name=name,
                archive_count=archives,
                required_count=int(stats["required"]),
                submitted_count=int(stats["submitted"]),
                completed_count=int(stats["completed"]),
                reviewing_count=int(stats["reviewing"]),
                rejected_count=int(stats["rejected"]),
                pending_count=int(stats["pending"]),
                overdue_count=int(stats["overdue"]),
                # 完成率分子 = 审核通过（Phase 16.4：提交 ≠ 完成）
                completion_rate=float(
                    completion_rate(int(stats["required"]), int(stats["completed"]))
                ),
            )
        )
    rows.sort(
        key=lambda row: (
            -row.archive_count,
            -row.required_count,
            row.key_id if row.key_id is not None else 0,
        )
    )
    return rows


async def _names_for_dimension(
    session: AsyncSession, dimension: str, keys: list[Any]
) -> dict[Any, str | None]:
    if not keys:
        return {}
    if dimension in ("college", "department"):
        return {
            key: name
            for key, name in (
                await user_repository.names_for_departments(session, [k for k in keys if k])
            ).items()
        }
    if dimension == "category":
        return {
            key: name
            for key, name in (
                await category_repository.get_names(session, [k for k in keys if k])
            ).items()
        }
    if dimension == "responsible":
        labels = await user_repository.user_labels(session, [k for k in keys if k])
        return {key: value[1] for key, value in labels.items()}
    return {}


# --------------------------------------------------------------------------- #
# 统计端点
# --------------------------------------------------------------------------- #
async def overview(
    session: AsyncSession, *, principal: Principal, year: int | None = None
) -> OverviewStats:
    """核心指标卡；`year` 缺省取当前学年。"""
    clauses = _clauses(principal)
    if year is None:
        current = await academic_year_repository.get_current(session)
        year = current.start_year if current else None

    total = await statistics_repository.count_archives(session, spec_clauses=clauses)
    year_total = (
        await statistics_repository.count_archives(session, spec_clauses=clauses, year=year)
        if year is not None
        else 0
    )
    items = await statistics_repository.item_stats_total(
        session, spec_clauses=clauses, year=year
    )
    conversion = await statistics_repository.conversion_status_counts(session, spec_clauses=clauses)
    success = conversion.get("success", 0)
    failed = conversion.get("failed", 0)
    rate = float(success) / float(success + failed) * 100 if (success + failed) > 0 else None

    return OverviewStats(
        year=year,
        total_archives=total,
        year_archives=year_total,
        required_count=items["required"],
        submitted_count=items["submitted"],
        completed_count=items["completed"],
        reviewing_count=items["reviewing"],
        rejected_count=items["rejected"],
        pending_count=items["pending"],
        overdue_count=items["overdue"],
        completion_rate=float(completion_rate(items["required"], items["completed"])),
        conversion_success_rate=round(rate, 2) if rate is not None else None,
        generated_at=_now(),
    )


async def dimension_stats(
    session: AsyncSession,
    *,
    principal: Principal,
    dimension: str,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> DimensionStats:
    """学院/教研室/栏目/负责人/年度 维度统计。"""
    clauses = _clauses(principal)
    archive_counts = await statistics_repository.archive_counts(
        session,
        spec_clauses=clauses,
        dimension=dimension,  # type: ignore[arg-type]
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    item_stats = await statistics_repository.item_stats_by_dimension(
        session,
        spec_clauses=clauses,
        dimension=dimension,  # type: ignore[arg-type]
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    names = await _names_for_dimension(
        session, dimension, list(set(archive_counts) | set(item_stats))
    )
    rows = build_dimension_rows(
        dimension=dimension, archive_counts=archive_counts, item_stats=item_stats, names=names
    )
    return DimensionStats(
        dimension=dimension,
        year=year,
        rows=rows,
        total_archives=sum(row.archive_count for row in rows),
        generated_at=_now(),
    )


async def trends(session: AsyncSession, *, principal: Principal) -> TrendSeries:
    """年度趋势（按学年，展示名使用 label）。"""
    clauses = _clauses(principal)
    data = await statistics_repository.trend_series(
        session, spec_clauses=clauses, **_scope_args(principal)
    )
    labels = await statistics_repository.year_labels(session)
    points = [
        TrendPoint(
            year=year,
            label=labels.get(year, f"{year}-{year + 1}"),
            archive_count=stats["archive_count"],
            required_count=stats["required"],
            submitted_count=stats["submitted"],
            completed_count=stats["completed"],
            pending_count=stats["pending"],
            completion_rate=float(completion_rate(stats["required"], stats["completed"])),
        )
        for year, stats in sorted(data.items(), key=lambda kv: kv[0])
    ]
    return TrendSeries(points=points, generated_at=_now())


async def file_types(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> FileTypeStats:
    """文件类型分布（当前有效版本）+ 转换成功率。"""
    clauses = _clauses(principal)
    distribution = await statistics_repository.file_type_distribution(
        session, spec_clauses=clauses, year=year,
        college_id=college_id, department_id=department_id, category_id=category_id,
    )
    conversion = await statistics_repository.conversion_status_counts(session, spec_clauses=clauses)
    success = conversion.get("success", 0)
    failed = conversion.get("failed", 0)
    rate = float(success) / float(success + failed) * 100 if (success + failed) > 0 else None
    slices = [
        FileTypeSlice(file_type=str(key), count=count)
        for key, count in sorted(distribution.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return FileTypeStats(
        slices=slices,
        total=sum(slice_.count for slice_ in slices),
        conversion_success_rate=round(rate, 2) if rate is not None else None,
        generated_at=_now(),
    )


async def missing(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    limit: int = 200,
) -> MissingReport:
    """缺失明细：范围内未提交的维护项（`pending`/`draft`）；教师只看到本人维护项。"""
    rows = await statistics_repository.missing_items(
        session,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        limit=max(min(limit, 500), 1),
        **_scope_args(principal),
    )
    user_ids = [row["responsible_user_id"] for row in rows]
    dept_ids = [row["college_id"] for row in rows] + [row["department_id"] for row in rows]
    labels = await user_repository.user_labels(session, user_ids)
    roles_map = await user_repository.roles_for_users(session, user_ids)
    dept_names = await user_repository.names_for_departments(session, dept_ids)
    cat_names = await category_repository.get_names(session, [row["category_id"] for row in rows])

    items = [
        MissingItemRow(
            item_id=row["item_id"],
            task_id=row["task_id"],
            title=row["title"],
            responsible_user_id=row["responsible_user_id"],
            responsible_name=labels.get(row["responsible_user_id"], (None, None))[1],
            responsible_role=user_repository.primary_role_code(
                roles_map.get(row["responsible_user_id"], [])
            ),
            college_id=row["college_id"],
            college_name=dept_names.get(row["college_id"]),
            department_id=row["department_id"],
            department_name=dept_names.get(row["department_id"]),
            category_id=row["category_id"],
            category_name=cat_names.get(row["category_id"]),
            year=row["year"],
            deadline=row["deadline"],
            overdue_days=row["overdue_days"],
            status=row["status"],
        )
        for row in rows
    ]
    return MissingReport(year=year, rows=items, total=len(items), generated_at=_now())


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
async def export_dataset(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
) -> bytes:
    """导出统计数据集：概览 + 学院 + 教研室 + 栏目 + 缺失明细（均受数据范围限制）。"""
    overview_data = await overview(session, principal=principal, year=year)
    colleges = await dimension_stats(session, principal=principal, dimension="college", year=year)
    departments = await dimension_stats(
        session, principal=principal, dimension="department", year=year
    )
    categories = await dimension_stats(session, principal=principal, dimension="category", year=year)
    missing_data = await missing(session, principal=principal, year=year)

    workbook = Workbook()
    summary_sheet = workbook.active
    summary_sheet.title = "概览"
    summary_sheet.append(["指标", "数值"])
    summary_sheet.append(["学年", overview_data.year or ""])
    summary_sheet.append(["档案总数", overview_data.total_archives])
    summary_sheet.append(["本学年档案", overview_data.year_archives])
    summary_sheet.append(["应提交", overview_data.required_count])
    summary_sheet.append(["已提交", overview_data.submitted_count])
    summary_sheet.append(["待审核", overview_data.reviewing_count])
    summary_sheet.append(["已退回", overview_data.rejected_count])
    summary_sheet.append(["已完成", overview_data.completed_count])
    summary_sheet.append(["待提交", overview_data.pending_count])
    summary_sheet.append(["逾期", overview_data.overdue_count])
    summary_sheet.append(["完成率(%)", overview_data.completion_rate])
    summary_sheet.append(["转换成功率(%)", overview_data.conversion_success_rate or ""])
    summary_sheet.append(["截至", overview_data.generated_at.strftime("%Y-%m-%d %H:%M:%S")])

    dimension_headers = [
        "ID",
        "名称",
        "档案数",
        "应提交",
        "已提交",
        "待审核",
        "已退回",
        "已完成",
        "待提交",
        "逾期",
        "完成率(%)",
    ]
    for title, stats in (
        ("学院", colleges),
        ("教研室", departments),
        ("栏目", categories),
    ):
        sheet = workbook.create_sheet(title)
        sheet.append(dimension_headers)
        for row in stats.rows:
            sheet.append(
                [
                    row.key_id or "",
                    row.name or "",
                    row.archive_count,
                    row.required_count,
                    row.submitted_count,
                    row.reviewing_count,
                    row.rejected_count,
                    row.completed_count,
                    row.pending_count,
                    row.overdue_count,
                    row.completion_rate,
                ]
            )

    missing_sheet = workbook.create_sheet("缺失明细")
    missing_sheet.append(
        ["任务项", "标题", "负责人", "学院", "教研室", "栏目", "学年", "截止日期", "逾期天数", "状态"]
    )
    for miss_row in missing_data.rows:
        missing_sheet.append(
            [
                miss_row.item_id,
                miss_row.title,
                miss_row.responsible_name or "",
                miss_row.college_name or "",
                miss_row.department_name or "",
                miss_row.category_name or "",
                miss_row.year,
                miss_row.deadline.isoformat() if miss_row.deadline else "",
                miss_row.overdue_days,
                miss_row.status,
            ]
        )

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
async def dashboard_summary(session: AsyncSession, *, principal: Principal) -> DashboardSummary:
    """指标卡：按数据范围裁剪；教师不返回组织/人员数量。"""
    clauses = _clauses(principal)
    current = await academic_year_repository.get_current(session)
    year = current.start_year if current else None

    total = await statistics_repository.count_archives(session, spec_clauses=clauses)
    year_total = (
        await statistics_repository.count_archives(session, spec_clauses=clauses, year=year)
        if year is not None
        else 0
    )
    items = await statistics_repository.item_stats_total(
        session, spec_clauses=clauses, year=year, **_scope_args(principal)
    )
    org_counts = await statistics_repository.organization_counts(
        session,
        data_scope=principal.data_scope,
        college_id=principal.college_id,
        department_id=principal.department_id,
        scope_org_ids=None,  # 同 _scope_args：统计不受数据扩充影响
    )
    return DashboardSummary(
        total_archives=total,
        year_archives=year_total,
        # Phase 31：pending_archives 撤掉（与 pending_count 重复，见 archive-status-rework.md）
        required_count=items["required"],
        submitted_count=items["submitted"],
        completed_count=items["completed"],
        reviewing_count=items["reviewing"],
        rejected_count=items["rejected"],
        pending_count=items["pending"],
        overdue_count=items["overdue"],
        completion_rate=float(completion_rate(items["required"], items["completed"])),
        year=year,
        college_count=org_counts["college_count"],
        department_count=org_counts["department_count"],
        user_count=org_counts["user_count"],
        generated_at=_now(),
    )


async def dashboard_todos(session: AsyncSession, *, principal: Principal) -> DashboardTodos:
    """待办：本人到期/逾期任务项、未完成任务汇总、转换失败、无有效版本档案。"""
    clauses = _clauses(principal)
    items: list[DashboardTodo] = []

    my_rows = await statistics_repository.missing_items(
        session,
        data_scope=DataScope.SELF,
        scope_user_id=principal.user_id,
        limit=_TODOS_PER_TYPE,
    )
    for row in my_rows:
        if row["overdue_days"] > 0 and row["deadline"]:
            message = f"{row['title']} 已逾期 {row['overdue_days']} 天"
            todo_type = "item_overdue"
        else:
            deadline = row["deadline"].isoformat() if row["deadline"] else "未设截止"
            message = f"{row['title']} 将于 {deadline} 到期"
            todo_type = "item_due"
        items.append(
            DashboardTodo(
                type=todo_type,
                message=message,
                ref_type="maintenance_item",
                ref_id=row["item_id"],
                deadline=row["deadline"],
            )
        )

    if principal.data_scope in (DataScope.ALL, DataScope.COLLEGE, DataScope.DEPARTMENT):
        summaries = await statistics_repository.pending_task_summaries(
            session, **_scope_args(principal), limit=_TODOS_PER_TYPE
        )
        if summaries:
            cat_names = await category_repository.get_names(
                session, [s["category_id"] for s in summaries]
            )
        for summary in summaries:
            name = cat_names.get(summary["category_id"]) or f"栏目 {summary['category_id']}"
            items.append(
                DashboardTodo(
                    type="task_pending",
                    message=(
                        f"{summary['year']}年度 {name} 还有 {summary['pending_count']} 项未提交"
                    ),
                    ref_type="archive_annual_task",
                    ref_id=None,
                )
            )

    failed_files = await statistics_repository.failed_conversion_files(
        session, spec_clauses=clauses, limit=_TODOS_PER_TYPE
    )
    for file_id, name, archive_id in failed_files:
        items.append(
            DashboardTodo(
                type="conversion_failed",
                message=f"{name} PDF 转换失败，可重试",
                ref_type="archive_file",
                ref_id=file_id,
            )
        )

    no_version = await statistics_repository.archives_without_valid_version(
        session, spec_clauses=clauses, limit=_TODOS_PER_TYPE
    )
    for archive_id, name in no_version:
        items.append(
            DashboardTodo(
                type="archive_no_version",
                message=f"{name} 已关联任务项但尚无有效版本",
                ref_type="archive",
                ref_id=archive_id,
            )
        )

    return DashboardTodos(items=items, generated_at=_now())


async def dashboard_recent_activity(
    session: AsyncSession, *, principal: Principal, limit: int = 10
) -> RecentActivity:
    """最近活动：`log:view` 看全部，否则仅本人活动（log:view 权限属 Phase 13 端点）。"""
    has_log_view = principal.has_permission("log:view")
    rows = await statistics_repository.recent_activities(
        session,
        user_id=None if has_log_view else principal.user_id,
        limit=max(min(limit, 50), 1),
    )
    return RecentActivity(
        rows=[
            ActivityRow(
                id=row["id"],
                username=row["username"],
                module=row["module"],
                operation_type=row["operation_type"],
                target_name=row["target_name"],
                result=row["result"],
                created_at=row["created_at"],
            )
            for row in rows
        ],
        scope="all" if has_log_view else "self",
        generated_at=_now(),
    )


# --------------------------------------------------------------------------- #
# 工作台聚合（Phase 16.7）
# --------------------------------------------------------------------------- #
WORKBENCH_DUE_SOON_DAYS = 7
WORKBENCH_LIST_LIMIT = 8
WORKBENCH_NOTIFICATION_LIMIT = 5


def _task_item_rows(rows: list[dict[str, Any]]) -> list[WorkbenchTaskItem]:
    """行 -> 展示模型。`task_id` 只有遗留任务项链路才有，维护项口径给 `None`。"""
    return [
        WorkbenchTaskItem(
            item_id=int(row["item_id"]),
            task_id=int(row["task_id"]) if row.get("task_id") is not None else None,
            title=str(row["title"]),
            status=str(row["status"]),
            year=int(row["year"]),
            deadline=row.get("deadline"),
            category_name=row.get("category_name"),
            responsible_user_id=row.get("responsible_user_id"),
            submitted_at=row.get("submitted_at"),
            reviewed_at=row.get("reviewed_at"),
            reject_reason=row.get("reject_reason"),
        )
        for row in rows
    ]


async def workbench(session: AsyncSession, *, principal: Principal) -> Workbench:
    """首页工作台聚合：指标 + 我的待办 + 最近提交/退回/上传 + 最新通知。

    列表一律走**领域数据**而非审计日志（教师无 `log:view`）：
    提交/退回读任务项持久化状态，上传复用档案可见性，通知读本人记录。
    """
    metrics = await dashboard_summary(session, principal=principal)
    clauses = _clauses(principal)

    due_soon = await statistics_repository.due_soon_count(
        session, year=metrics.year, days=WORKBENCH_DUE_SOON_DAYS, **_scope_args(principal)
    )
    my_rows = await statistics_repository.missing_items(
        session, data_scope=DataScope.SELF, scope_user_id=principal.user_id,
        year=metrics.year, limit=WORKBENCH_LIST_LIMIT,
    )
    submitted_rows = await statistics_repository.recent_item_activity(
        session, kind="submitted", limit=WORKBENCH_LIST_LIMIT, **_scope_args(principal)
    )
    rejected_rows = await statistics_repository.recent_item_activity(
        session, kind="rejected", limit=WORKBENCH_LIST_LIMIT, **_scope_args(principal)
    )
    upload_rows = await statistics_repository.recent_uploads(
        session, spec_clauses=clauses, limit=WORKBENCH_LIST_LIMIT
    )
    notification_rows, _ = await notification_repository.list_for_user(
        session, user_id=principal.user_id, page=1, page_size=WORKBENCH_NOTIFICATION_LIMIT
    )

    return Workbench(
        metrics=metrics,
        due_soon_count=due_soon,
        my_items=_task_item_rows(my_rows),
        recent_submissions=_task_item_rows(submitted_rows),
        recent_rejections=_task_item_rows(rejected_rows),
        recent_uploads=[
            WorkbenchArchiveRow(
                archive_id=int(row["archive_id"]),
                name=str(row["name"]),
                archive_no=str(row["archive_no"]),
                status=str(row["status"]),
                year=int(row["year"]),
                category_name=row.get("category_name"),
                created_at=row.get("created_at"),
            )
            for row in upload_rows
        ],
        notifications=[
            WorkbenchNotificationRow(
                id=int(record.id),
                type=str(record.type),
                level=str(record.level),
                title=record.title,
                message=record.message,
                is_read=record.is_read,
                created_at=record.created_at,
            )
            for record in notification_rows
        ],
        generated_at=_now(),
    )
