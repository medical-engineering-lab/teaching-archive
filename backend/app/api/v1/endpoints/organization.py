"""组织管理端点：学院、教研室与组织树。

对应 `docs/api.md` 2.2 Organization（15 个）。权限码在路由依赖声明，数据范围在
Service 层判定；所有写请求经路由级 `enforce_write_security` 校验 Origin 与 CSRF。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_session, pagination_params
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, PagedResponse, paginated, success
from app.schemas.organization import (
    CollegeCreate,
    CollegeUpdate,
    OrgPositionRead,
    OrgPositionsUpdate,
    OrgRead,
    OrgSortUpdate,
    OrgStatusUpdate,
    OrgTreeNode,
    RoomCreate,
    RoomUpdate,
)
from app.services import organization_service

router = APIRouter(
    tags=["organization"],
    dependencies=[Depends(enforce_write_security)],
)

_view_checker = require_permissions("department:view")
_create_checker = require_permissions("department:create")
_update_checker = require_permissions("department:update")
_delete_checker = require_permissions("department:delete")


# --------------------------------------------------------------------------- #
# 学院
# --------------------------------------------------------------------------- #
@router.get(
    "/colleges",
    response_model=PagedResponse[OrgRead],
    summary="学院列表",
    description="分页与搜索学院，仅返回操作者数据范围内的学院。",
)
async def list_colleges(
    keyword: str | None = Query(None, max_length=100, description="名称或编码模糊搜索"),
    status: int | None = Query(None, ge=0, le=1, description="启用状态筛选"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await organization_service.list_colleges(
        session, principal=principal, keyword=keyword, status=status, page=page, page_size=page_size
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


@router.post(
    "/colleges",
    response_model=ApiResponse[OrgRead],
    summary="新增学院",
    description="创建学院；编码在活动数据内唯一。",
)
async def create_college(
    payload: CollegeCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await organization_service.create_college(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.get(
    "/colleges/{college_id}",
    response_model=ApiResponse[OrgRead],
    summary="学院详情",
)
async def get_college(
    college_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await organization_service.get_organization(
        session, principal=principal, org_id=college_id
    )
    return success(data.model_dump())


@router.put(
    "/colleges/{college_id}",
    response_model=ApiResponse[OrgRead],
    summary="编辑学院",
    description="仅更新提交的字段；学院管理员只能编辑本学院。",
)
async def update_college(
    college_id: int,
    payload: CollegeUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.update_college(
        session,
        principal=principal,
        college_id=college_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/colleges/{college_id}",
    response_model=ApiResponse[None],
    summary="软删除学院",
    description="存在教研室、用户、档案、任务或年度要求引用时拒绝删除。",
)
async def delete_college(
    college_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    await organization_service.delete_organization(
        session, principal=principal, org_id=college_id, meta=request_meta(request.scope)
    )
    return success(None)


@router.patch(
    "/colleges/{college_id}/status",
    response_model=ApiResponse[OrgRead],
    summary="启用/禁用学院",
)
async def set_college_status(
    college_id: int,
    payload: OrgStatusUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.set_status(
        session,
        principal=principal,
        org_id=college_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.patch(
    "/colleges/{college_id}/sort",
    response_model=ApiResponse[OrgRead],
    summary="学院排序",
)
async def set_college_sort(
    college_id: int,
    payload: OrgSortUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.set_sort_order(
        session,
        principal=principal,
        org_id=college_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


# --------------------------------------------------------------------------- #
# 教研室
# --------------------------------------------------------------------------- #
@router.get(
    "/rooms",
    response_model=PagedResponse[OrgRead],
    summary="教研室列表",
    description="分页与搜索教研室，可按学院筛选；结果受数据范围限制。",
)
async def list_rooms(
    keyword: str | None = Query(None, max_length=100, description="名称或编码模糊搜索"),
    status: int | None = Query(None, ge=0, le=1, description="启用状态筛选"),
    college_id: int | None = Query(None, ge=1, description="按学院筛选"),
    kind: str | None = Query(
        None,
        description="Phase 307：按机构类型筛（TEACHING 教研室 / FUNCTIONAL 职能部门）；不传 = 全部",
    ),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await organization_service.list_rooms(
        session,
        principal=principal,
        keyword=keyword,
        status=status,
        college_id=college_id,
        kind=kind,
        page=page,
        page_size=page_size,
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


@router.post(
    "/rooms",
    response_model=ApiResponse[OrgRead],
    summary="新增教研室",
    description="创建教研室；所属学院必须存在且启用。",
)
async def create_room(
    payload: RoomCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await organization_service.create_room(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.get(
    "/rooms/{room_id}",
    response_model=ApiResponse[OrgRead],
    summary="教研室详情",
)
async def get_room(
    room_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await organization_service.get_organization(
        session, principal=principal, org_id=room_id
    )
    return success(data.model_dump())


@router.put(
    "/rooms/{room_id}",
    response_model=ApiResponse[OrgRead],
    summary="编辑教研室",
    description="仅更新提交的字段；可调整所属学院。",
)
async def update_room(
    room_id: int,
    payload: RoomUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.update_room(
        session,
        principal=principal,
        room_id=room_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/rooms/{room_id}",
    response_model=ApiResponse[None],
    summary="软删除教研室",
    description="存在用户、档案、任务或年度要求引用时拒绝删除。",
)
async def delete_room(
    room_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    await organization_service.delete_organization(
        session, principal=principal, org_id=room_id, meta=request_meta(request.scope)
    )
    return success(None)


@router.patch(
    "/rooms/{room_id}/status",
    response_model=ApiResponse[OrgRead],
    summary="启用/禁用教研室",
)
async def set_room_status(
    room_id: int,
    payload: OrgStatusUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.set_status(
        session,
        principal=principal,
        org_id=room_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.patch(
    "/rooms/{room_id}/sort",
    response_model=ApiResponse[OrgRead],
    summary="教研室排序",
)
async def set_room_sort(
    room_id: int,
    payload: OrgSortUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await organization_service.set_sort_order(
        session,
        principal=principal,
        org_id=room_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


# --------------------------------------------------------------------------- #
# 组织树
# --------------------------------------------------------------------------- #
@router.get(
    "/departments/tree",
    response_model=ApiResponse[list[OrgTreeNode]],
    summary="组织树",
    description="按数据范围返回学院/教研室两级树。",
)
async def department_tree(
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    nodes = await organization_service.build_tree(session, principal=principal)
    return success([node.model_dump() for node in nodes])


# --------------------------------------------------------------------------- #
# 岗位（Phase 23 阶段四 4.2b）
# --------------------------------------------------------------------------- #
@router.get(
    "/departments/{org_id}/positions",
    response_model=ApiResponse[list[OrgPositionRead]],
    summary="组织岗位",
    description="该节点声明的填报人/初审人/复审人（声明性元数据；审核人实际来源仍是 review_grant）。",
)
async def list_positions(
    org_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await organization_service.get_positions(session, principal=principal, org_id=org_id)
    return success([item.model_dump() for item in items])


@router.put(
    "/departments/{org_id}/positions",
    response_model=ApiResponse[list[OrgPositionRead]],
    summary="替换组织岗位",
    description="整体替换岗位集合；同岗位同一用户去重，用户须存在且未删除。",
)
async def replace_positions(
    org_id: int,
    payload: OrgPositionsUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    items = await organization_service.replace_positions(
        session,
        principal=principal,
        org_id=org_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in items])
