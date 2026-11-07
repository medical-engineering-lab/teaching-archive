"""Dashboard 端点（4 个）。

- `GET /dashboard/summary`：指标卡，按数据范围裁剪；教师不返回组织/人员数量。
- `GET /dashboard/todos`：本人待办 + 管理员组织级预警。
- `GET /dashboard/recent-activity`：最近活动；`log:view` 看全部，否则仅本人。
- `GET /dashboard/workbench`：工作台聚合（Phase 16.7）——指标 + 我的待办 +
  最近提交/退回/上传 + 最新通知，一次请求；列表走领域数据而非审计日志。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_session
from app.core.auth import Principal, get_current_principal
from app.core.response import ApiResponse, success
from app.schemas.statistics import (
    DashboardSummary,
    DashboardTodos,
    RecentActivity,
    Workbench,
)
from app.services import statistics_service

router = APIRouter(tags=["dashboard"])


@router.get(
    "/dashboard/summary",
    response_model=ApiResponse[DashboardSummary],
    summary="Dashboard 指标卡",
)
async def dashboard_summary(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await statistics_service.dashboard_summary(session, principal=principal)
    return success(data.model_dump())


@router.get(
    "/dashboard/todos",
    response_model=ApiResponse[DashboardTodos],
    summary="待办事项",
)
async def dashboard_todos(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await statistics_service.dashboard_todos(session, principal=principal)
    return success(data.model_dump())


@router.get(
    "/dashboard/recent-activity",
    response_model=ApiResponse[RecentActivity],
    summary="最近活动摘要",
    description="`log:view` 可见全部活动，否则仅返回本人活动。",
)
async def dashboard_recent_activity(
    limit: int = Query(10, ge=1, le=50),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await statistics_service.dashboard_recent_activity(
        session, principal=principal, limit=limit
    )
    return success(data.model_dump())


@router.get(
    "/dashboard/workbench",
    response_model=ApiResponse[Workbench],
    summary="工作台聚合",
    description=(
        "指标卡 + 即将到期计数 + 我的待办任务项 + 最近提交/退回/上传 + 最新通知，一次请求；"
        "列表走领域数据而非审计日志（教师无 log:view 也可用）。"
    ),
)
async def dashboard_workbench(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await statistics_service.workbench(session, principal=principal)
    return success(data.model_dump())
