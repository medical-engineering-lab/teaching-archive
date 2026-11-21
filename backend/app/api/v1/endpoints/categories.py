"""档案栏目端点（13 个）。

静态路径 `/archive-categories/tree` 必须先于 `/archive-categories/{category_id}` 注册。
写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.core.errors import not_found
from app.schemas.categories import (
    AnnualRequirementRead,
    AnnualRequirementUpsert,
    CategoryCreate,
    CategoryMove,
    CategoryRead,
    CategorySort,
    CategoryStatus,
    CategoryTreeNode,
    CategoryUpdate,
    ResponsibleRead,
    ResponsibleUpdate,
)
from app.services import category_service, category_template_service

router = APIRouter(
    tags=["archive-categories"], dependencies=[Depends(enforce_write_security)]
)

_view_checker = require_permissions("archive_category:view")
_create_checker = require_permissions("archive_category:create")
_update_checker = require_permissions("archive_category:update")
_delete_checker = require_permissions("archive_category:delete")
_move_checker = require_permissions("archive_category:move")
_responsible_checker = require_permissions("archive_category:assign_responsible")


# --- 静态路径 --------------------------------------------------------------- #
@router.get(
    "/archive-categories/tree",
    response_model=ApiResponse[list[CategoryTreeNode]],
    summary="档案栏目树",
)
async def category_tree(
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    nodes = await category_service.build_tree(session)
    return success([node.model_dump() for node in nodes])


@router.get(
    "/archive-categories/{code}/template",
    summary="下载栏目空白表模板（Word）",
    description=(
        "2026-11-19：每个档案条目（T01…T85-2）都有一份**空白表** word 模板，"
        "内容取自权威 85 表 docx（表号行 + 标题 + 原表格，版式不动）。"
        "「文件上传」类栏目靠它下发模板，老师填好再上传；「表格」类用它作为版式依据。"
        "T39 教学任务书是附件型条目，源文档没有独立物理表 → 404。"
    ),
    response_class=FileResponse,
)
async def download_category_template(
    code: str,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> FileResponse:
    normalized = code.strip().upper()
    path = category_template_service.path_of(normalized)
    if path is None:
        raise not_found(f"栏目 {normalized} 还没有空白表模板")
    category = await category_service.get_by_code(session, normalized)
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=category_template_service.download_name(
            normalized, getattr(category, "name", None)
        ),
    )


@router.get(
    "/archive-categories",
    response_model=ApiResponse[list[CategoryRead]],
    summary="栏目平铺列表",
    description="可按父节点、根节点与状态筛选。",
)
async def list_categories(
    parent_id: int | None = Query(None, ge=1),
    roots_only: bool = Query(False, description="仅返回根栏目"),
    status: int | None = Query(None, ge=0, le=1),
    keyword: str | None = Query(None, max_length=100),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await category_service.list_flat(
        session,
        parent_id=parent_id,
        roots_only=roots_only,
        status=status,
        keyword=keyword,
    )
    return success([item.model_dump() for item in items])


@router.post("/archive-categories", response_model=ApiResponse[CategoryRead], summary="新增栏目")
async def create_category(
    payload: CategoryCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await category_service.create_category(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


# --- 动态路径 --------------------------------------------------------------- #
@router.get(
    "/archive-categories/{category_id}",
    response_model=ApiResponse[CategoryRead],
    summary="栏目详情",
)
async def get_category(
    category_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await category_service.get_category(session, category_id=category_id)
    return success(data.model_dump())


@router.put(
    "/archive-categories/{category_id}",
    response_model=ApiResponse[CategoryRead],
    summary="编辑栏目",
)
async def update_category(
    category_id: int,
    payload: CategoryUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await category_service.update_category(
        session,
        principal=principal,
        category_id=category_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/archive-categories/{category_id}",
    response_model=ApiResponse[None],
    summary="软删除栏目",
    description="存在子栏目、档案、任务、年度要求或负责人时拒绝删除。",
)
async def delete_category(
    category_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    await category_service.delete_category(
        session, principal=principal, category_id=category_id, meta=request_meta(request.scope)
    )
    return success(None)


@router.patch(
    "/archive-categories/{category_id}/move",
    response_model=ApiResponse[CategoryRead],
    summary="移动栏目",
    description="移动后递归更新后代层级；移动到自身或后代将被拒绝。",
)
async def move_category(
    category_id: int,
    payload: CategoryMove,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_move_checker),
) -> dict:
    data = await category_service.move_category(
        session,
        principal=principal,
        category_id=category_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.patch(
    "/archive-categories/{category_id}/sort",
    response_model=ApiResponse[CategoryRead],
    summary="栏目同层排序",
)
async def sort_category(
    category_id: int,
    payload: CategorySort,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await category_service.set_sort(
        session,
        principal=principal,
        category_id=category_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.patch(
    "/archive-categories/{category_id}/status",
    response_model=ApiResponse[CategoryRead],
    summary="启用/禁用栏目",
)
async def set_category_status(
    category_id: int,
    payload: CategoryStatus,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await category_service.set_status(
        session,
        principal=principal,
        category_id=category_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/archive-categories/{category_id}/responsibles",
    response_model=ApiResponse[list[ResponsibleRead]],
    summary="查看栏目负责人",
)
async def list_category_responsibles(
    category_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await category_service.list_responsibles(session, category_id=category_id)
    return success([item.model_dump() for item in items])


@router.put(
    "/archive-categories/{category_id}/responsibles",
    response_model=ApiResponse[list[ResponsibleRead]],
    summary="替换栏目负责人",
    description="一个栏目最多一个主负责人；负责人必须存在于操作者数据范围内。",
)
async def replace_category_responsibles(
    category_id: int,
    payload: ResponsibleUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_responsible_checker),
) -> dict:
    items = await category_service.replace_responsibles(
        session,
        principal=principal,
        category_id=category_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in items])


@router.get(
    "/archive-categories/{category_id}/annual-requirements",
    response_model=ApiResponse[list[AnnualRequirementRead]],
    summary="查看年度要求",
)
async def list_annual_requirements(
    category_id: int,
    year: int | None = Query(None, ge=2000, le=2100, description="学年起始年"),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await category_service.list_requirements(session, category_id=category_id, year=year)
    return success([item.model_dump() for item in items])


@router.put(
    "/archive-categories/{category_id}/annual-requirements/{year}",
    response_model=ApiResponse[AnnualRequirementRead],
    summary="创建/更新年度要求",
    description="按 category+year+scope 唯一键 upsert；范围必须落在操作者数据范围内。",
)
async def upsert_annual_requirement(
    category_id: int,
    year: int,
    payload: AnnualRequirementUpsert,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await category_service.upsert_requirement(
        session,
        principal=principal,
        category_id=category_id,
        year=year,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())
