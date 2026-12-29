"""统计端点（9 个，Phase 12）。

权限：`statistics:view`（概览/趋势/维度/文件类型/完成率/缺失），导出另需 `statistics:export`。
数据范围在 Service 层统一裁剪：档案聚合叠加可见性子句，任务口径按任务组织范围 +
教师按任务项负责人。口径直接读取重算领域的持久化汇总（Q21），不在统计里重复判定。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from io import BytesIO

from app.api.deps import get_session
from app.core.auth import Principal, require_permissions
from app.core.response import ApiResponse, success
from app.schemas.statistics import (
    DimensionStats,
    FileTypeStats,
    MissingReport,
    OverviewStats,
    TrendSeries,
)
from app.services import maintenance_stats_service, statistics_service

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(tags=["statistics"])

_view_checker = require_permissions("statistics:view")
_export_checker = require_permissions("statistics:view", "statistics:export")


@router.get(
    "/statistics/overview",
    response_model=ApiResponse[OverviewStats],
    summary="核心指标卡",
)
async def statistics_overview(
    year: int | None = Query(None, ge=2000, le=2100, description="学年起始年，缺省取当前学年"),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.overview(session, principal=principal, year=year)
    return success(data.model_dump())


@router.get(
    "/statistics/trends",
    response_model=ApiResponse[TrendSeries],
    summary="年度趋势",
)
async def statistics_trends(
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.trends(session, principal=principal)
    return success(data.model_dump())


@router.get(
    "/statistics/colleges",
    response_model=ApiResponse[DimensionStats],
    summary="学院档案数量与完成率",
)
async def statistics_colleges(
    year: int | None = Query(None, ge=2000, le=2100),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.dimension_stats(
        session, principal=principal, dimension="college", year=year
    )
    return success(data.model_dump())


@router.get(
    "/statistics/departments",
    response_model=ApiResponse[DimensionStats],
    summary="教研室档案数量与完成率",
)
async def statistics_departments(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.dimension_stats(
        session, principal=principal, dimension="department", year=year, college_id=college_id
    )
    return success(data.model_dump())


@router.get(
    "/statistics/categories",
    response_model=ApiResponse[DimensionStats],
    summary="栏目档案数量与完成率",
)
async def statistics_categories(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.dimension_stats(
        session,
        principal=principal,
        dimension="category",
        year=year,
        college_id=college_id,
        department_id=department_id,
    )
    return success(data.model_dump())


@router.get(
    "/statistics/file-types",
    response_model=ApiResponse[FileTypeStats],
    summary="文件类型分布与转换成功率",
)
async def statistics_file_types(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.file_types(
        session,
        principal=principal,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    return success(data.model_dump())


@router.get(
    "/statistics/completion",
    response_model=ApiResponse[DimensionStats],
    summary="按维度完成率",
)
async def statistics_completion(
    dimension: str = Query(
        "college",
        pattern="^(year|college|department|category|responsible)$",
        description="统计维度",
    ),
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.dimension_stats(
        session,
        principal=principal,
        dimension=dimension,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    return success(data.model_dump())


@router.get(
    "/statistics/missing",
    response_model=ApiResponse[MissingReport],
    summary="缺失档案明细",
    description="未提交任务项明细；教师只看到本人任务。",
)
async def statistics_missing(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    limit: int = Query(200, ge=1, le=500),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await statistics_service.missing(
        session,
        principal=principal,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        limit=limit,
    )
    return success(data.model_dump())


@router.get(
    "/statistics/maintenance/overview",
    response_model=ApiResponse[dict[str, Any]],
    summary="维护链路学院看板（项目进度 / 教研室接收 / 配置数 / 完成率）",
    description="Phase 27：学院维护统计从任务中心整体移入统计分析（方案第七章）。",
)
async def maintenance_overview(
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await maintenance_stats_service.college_overview(
        session, principal=principal, college_id=college_id, department_id=department_id
    )
    return success(data)


@router.get(
    "/statistics/maintenance/teachers",
    response_model=ApiResponse[dict[str, Any]],
    summary="教师维护明细（学院 → 教研室 → 教师下钻）",
)
async def maintenance_teachers(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    keyword: str | None = Query(None, max_length=50),
    sort_by: str = Query("user_id", max_length=32),
    sort_order: str = Query("asc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await maintenance_stats_service.teacher_rows(
        session,
        principal=principal,
        year=year,
        college_id=college_id,
        department_id=department_id,
        keyword=keyword,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return success(data)


@router.get("/statistics/export", summary="导出统计数据集")
async def statistics_export(
    year: int | None = Query(None, ge=2000, le=2100),
    session=Depends(get_session),
    principal: Principal = Depends(_export_checker),
) -> StreamingResponse:
    content = await statistics_service.export_dataset(session, principal=principal, year=year)
    return StreamingResponse(
        BytesIO(content),
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="statistics.xlsx"'},
    )
