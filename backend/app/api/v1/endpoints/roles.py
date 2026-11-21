"""角色与权限端点（8 个）。

角色为全局定义，不做组织数据范围裁剪；写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.roles import (
    PermissionRead,
    RoleCreate,
    RoleDetail,
    RolePermissionsUpdate,
    RoleRead,
    RoleUpdate,
)
from app.services import role_service

router = APIRouter(tags=["roles"], dependencies=[Depends(enforce_write_security)])

_view_checker = require_permissions("role:view")
# 2026-11-18：`role:view` 撤出学院管理员后，「分配角色」（user:assign_role）仍需读角色列表，
# 但不需要看角色权限矩阵 —— 所以 `/roles` 放行 `role:view` **或** `user:assign_role` 任一。
_list_checker = require_permissions("role:view", "user:assign_role", require_all=False)
_create_checker = require_permissions("role:create")
_update_checker = require_permissions("role:update")
_delete_checker = require_permissions("role:delete")
_assign_checker = require_permissions("role:assign_permission")


@router.get("/roles", response_model=ApiResponse[list[RoleRead]], summary="角色列表")
async def list_roles(
    keyword: str | None = Query(None, max_length=100),
    status: int | None = Query(None, ge=0, le=1),
    session=Depends(get_session),
    principal: Principal = Depends(_list_checker),
) -> dict:
    items = await role_service.list_roles(session, keyword=keyword, status=status)
    return success([item.model_dump() for item in items])


@router.post("/roles", response_model=ApiResponse[RoleDetail], summary="新增角色")
async def create_role(
    payload: RoleCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await role_service.create_role(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


# --- 权限目录：独立前缀，需早于 /roles/{role_id} 之外单独注册 -------------------- #
@router.get("/permissions", response_model=ApiResponse[list[PermissionRead]], summary="权限目录")
async def list_permissions(
    module: str | None = Query(None, max_length=50),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await role_service.list_permissions(session, module=module)
    return success([item.model_dump() for item in items])


@router.get("/roles/{role_id}", response_model=ApiResponse[RoleDetail], summary="角色详情")
async def get_role(
    role_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await role_service.get_role(session, role_id=role_id)
    return success(data.model_dump())


@router.put("/roles/{role_id}", response_model=ApiResponse[RoleDetail], summary="编辑角色")
async def update_role(
    role_id: int,
    payload: RoleUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await role_service.update_role(
        session,
        principal=principal,
        role_id=role_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete("/roles/{role_id}", response_model=ApiResponse[None], summary="删除角色")
async def delete_role(
    role_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    await role_service.delete_role(
        session, principal=principal, role_id=role_id, meta=request_meta(request.scope)
    )
    return success(None)


@router.get(
    "/roles/{role_id}/permissions",
    response_model=ApiResponse[list[str]],
    summary="查看角色权限（返回权限码字符串数组）",
)
async def get_role_permissions(
    role_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    # 2026-10-03：契约统一为「权限码字符串数组」。
    # 之前返回 PermissionRead 对象数组，前端 listRolePermissions 按 string[] 消费，
    # 会把对象当字符串比较 → 勾选态全丢 → 保存时 permission_ids 为空 → 清空角色权限。
    # 完整权限明细请改走 GET /roles/{role_id}（RoleDetail.permissions）。
    items = await role_service.get_role_permissions(session, role_id=role_id)
    return success([item.code for item in items])


@router.put(
    "/roles/{role_id}/permissions",
    response_model=ApiResponse[RoleDetail],
    summary="替换角色权限",
)
async def set_role_permissions(
    role_id: int,
    payload: RolePermissionsUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_assign_checker),
) -> dict:
    data = await role_service.set_role_permissions(
        session,
        principal=principal,
        role_id=role_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())
