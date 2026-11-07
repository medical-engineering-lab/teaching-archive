"""学年管理端点（5 个）。

学年列表对已登录用户只读开放；创建/编辑/设为当前/删除使用 `system:config` 权限。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_session
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.academic_years import (
    AcademicYearCreate,
    AcademicYearRead,
    AcademicYearUpdate,
)
from app.services import academic_year_service

router = APIRouter(tags=["academic-years"], dependencies=[Depends(enforce_write_security)])

_config_checker = require_permissions("system:config")


@router.get(
    "/academic-years",
    response_model=ApiResponse[list[AcademicYearRead]],
    summary="学年列表",
    description="已登录用户可读，含 is_current 标记。",
)
async def list_academic_years(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    items = await academic_year_service.list_years(session)
    return success([item.model_dump() for item in items])


@router.post(
    "/academic-years",
    response_model=ApiResponse[AcademicYearRead],
    summary="创建学年",
    description="end_year 固定为 start_year+1；is_current 为真时同一事务内清除其他当前标记。",
)
async def create_academic_year(
    payload: AcademicYearCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    data = await academic_year_service.create_year(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.put(
    "/academic-years/{year}",
    response_model=ApiResponse[AcademicYearRead],
    summary="编辑学年",
)
async def update_academic_year(
    year: int,
    payload: AcademicYearUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    data = await academic_year_service.update_year(
        session,
        principal=principal,
        start_year=year,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.patch(
    "/academic-years/{year}/current",
    response_model=ApiResponse[AcademicYearRead],
    summary="设为当前学年",
    description="事务内切换唯一当前标记。",
)
async def set_current_academic_year(
    year: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    data = await academic_year_service.set_current(
        session, principal=principal, start_year=year, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.delete(
    "/academic-years/{year}",
    response_model=ApiResponse[None],
    summary="删除学年",
    description="被年度要求、任务或档案引用时拒绝删除；当前学年不可删除。",
)
async def delete_academic_year(
    year: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    await academic_year_service.delete_year(
        session, principal=principal, start_year=year, meta=request_meta(request.scope)
    )
    return success(None)
