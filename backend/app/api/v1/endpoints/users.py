"""人员管理端点（11 个）。

静态路径 `/users/import`、`/users/import/template`、`/users/export` 必须先于
`/users/{user_id}` 注册，避免路径参数吞掉静态段。写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.api.deps import get_session, pagination_params
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.errors import ErrorCode, forbidden
from app.core.request import request_meta
from app.core.response import ApiResponse, PagedResponse, paginated, success
from app.models.enums import DepartmentType
from app.repositories import organization_repository, role_repository
from app.schemas.users import (
    EffectivePermissionsRead,
    PasswordResetRequest,
    ResolvedDataScopeRead,
    UserCreate,
    UserImportResult,
    UserRead,
    UserRolesUpdate,
    UserScopesUpdate,
    UserStatusUpdate,
    UserUpdate,
)
from app.services import user_service

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(tags=["users"], dependencies=[Depends(enforce_write_security)])

_view_checker = require_permissions("user:view")
_create_checker = require_permissions("user:create")
_update_checker = require_permissions("user:update")
_delete_checker = require_permissions("user:delete")
_import_checker = require_permissions("user:import")
_export_checker = require_permissions("user:export")
_role_checker = require_permissions("user:assign_role")
_reset_checker = require_permissions("user:reset_password")


async def _view_or_self_checker(
    user_id: int,
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    """人员**详情**专用：`user:view` 之外额外放行「查本人」（Phase 65）。

    教师端撤 `user:view` 后仍要能读回自己的 `college_name` / `department_name`
    （「基础信息」页的组织名回显走 `GET /users/{本人}`）。
    查他人一律仍需 `user:view`；数据范围由服务层 `user_scope_filter` 再兜一层
    （SELF 主体只会命中 `user_id = 本人`）。
    """
    if int(user_id) == int(principal.user_id) or principal.has_permission("user:view"):
        return principal
    raise forbidden("无权限查看该人员", ErrorCode.PERMISSION_DENIED)


@router.get("/users", response_model=PagedResponse[UserRead], summary="人员列表")
async def list_users(
    keyword: str | None = Query(None, max_length=100, description="姓名/工号/用户名模糊搜索"),
    status: int | None = Query(None, ge=0, le=1),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    role_id: int | None = Query(None, ge=1),
    role_code: str | None = Query(None, max_length=64, description="角色编码过滤，如 COLLEGE_ADMIN"),
    sort_by: str = Query("id", max_length=32, description="排序字段，见 user_repository.SORTABLE_USER_COLUMNS"),
    sort_order: str = Query("asc", pattern="^(asc|desc)$"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await user_service.list_users(
        session,
        principal=principal,
        keyword=keyword,
        status=status,
        college_id=college_id,
        department_id=department_id,
        role_id=role_id,
        role_code=role_code,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


@router.post("/users", response_model=ApiResponse[UserRead], summary="新增人员")
async def create_user(
    payload: UserCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await user_service.create_user(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


# --- 静态路径：必须早于 /users/{user_id} ------------------------------------- #
@router.post("/users/import", response_model=ApiResponse[UserImportResult], summary="Excel 导入人员")
async def import_users(
    request: Request,
    file: UploadFile = File(..., description="xlsx 文件"),
    default_password: str = Form(..., min_length=1, description="导入用户的统一初始密码"),
    dry_run: bool = Query(True, description="true 仅校验预览，false 确认导入"),
    session=Depends(get_session),
    principal: Principal = Depends(_import_checker),
) -> dict:
    content = await file.read()
    result = await user_service.import_users(
        session,
        principal=principal,
        content=content,
        default_password=default_password,
        dry_run=dry_run,
        meta=request_meta(request.scope),
    )
    return success(result.model_dump())


@router.get("/users/import/template", summary="下载导入模板")
async def download_import_template(
    session=Depends(get_session),
    principal: Principal = Depends(_import_checker),
) -> StreamingResponse:
    # Phase 181：5 列模板的「归属 / 角色」要有下拉候选，候选必须查库 ——
    # 模板渲染本身仍是同步纯函数（`build_template`），这里只负责把数据喂进去。
    roles = await role_repository.list_roles(session)
    colleges = await organization_repository.list_scoped(session, DepartmentType.COLLEGE)
    rooms = await organization_repository.list_scoped(session, DepartmentType.ROOM)
    content = user_service.build_template(
        principal,
        roles=roles,
        colleges=colleges,
        rooms=rooms,
        assignable_role_ids=await user_service.assignable_role_ids_for(
            session, principal, roles
        ),
    )
    buffer = BytesIO(content)
    return StreamingResponse(
        buffer,
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="user_import_template.xlsx"'},
    )


@router.get("/users/export", summary="导出人员")
async def export_users(
    keyword: str | None = Query(None, max_length=100),
    status: int | None = Query(None, ge=0, le=1),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    role_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_export_checker),
) -> StreamingResponse:
    """导出人员清单（Phase 186：列随数据范围变，文件名由后端给）。

    `Content-Disposition` 用 RFC 5987 的 `filename*=UTF-8''…` 形式 —— 中文文件名
    不 percent-encode 会让浏览器拿到乱码甚至报错（前端 `fileNameFromHeader`
    优先读这一种）。
    """
    content, filename = await user_service.export_users(
        session,
        principal=principal,
        keyword=keyword,
        status=status,
        college_id=college_id,
        department_id=department_id,
        role_id=role_id,
    )
    return StreamingResponse(
        BytesIO(content),
        media_type=_XLSX,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# --- 动态路径 -------------------------------------------------------------- #
@router.get("/users/{user_id}", response_model=ApiResponse[UserRead], summary="人员详情")
async def get_user(
    user_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_or_self_checker),
) -> dict:
    data = await user_service.get_user(session, principal=principal, user_id=user_id)
    return success(data.model_dump())


@router.put("/users/{user_id}", response_model=ApiResponse[UserRead], summary="编辑人员")
async def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await user_service.update_user(
        session,
        principal=principal,
        user_id=user_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete("/users/{user_id}", response_model=ApiResponse[None], summary="软删除人员")
async def delete_user(
    user_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    await user_service.delete_user(
        session, principal=principal, user_id=user_id, meta=request_meta(request.scope)
    )
    return success(None)


@router.patch("/users/{user_id}/status", response_model=ApiResponse[UserRead], summary="启用/禁用人员")
async def set_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await user_service.set_status(
        session,
        principal=principal,
        user_id=user_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.put("/users/{user_id}/roles", response_model=ApiResponse[UserRead], summary="替换用户角色")
async def set_user_roles(
    user_id: int,
    payload: UserRolesUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_role_checker),
) -> dict:
    data = await user_service.set_roles(
        session,
        principal=principal,
        user_id=user_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/users/{user_id}/password/reset",
    response_model=ApiResponse[None],
    summary="管理员重置密码",
)
async def reset_user_password(
    user_id: int,
    payload: PasswordResetRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_reset_checker),
) -> dict:
    await user_service.reset_password(
        session,
        principal=principal,
        user_id=user_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(None)


@router.get(
    "/users/{user_id}/effective-permissions",
    response_model=ApiResponse[EffectivePermissionsRead],
    summary="有效权限预览",
    description="多角色合并后的有效权限（并集）+ 数据范围 + 有效审核授权；仅可预览管理范围内人员。",
)
async def effective_permissions(
    user_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await user_service.effective_permissions(
        session, principal=principal, user_id=user_id
    )
    return success(data.model_dump())


@router.get(
    "/users/{user_id}/scopes",
    response_model=ApiResponse[ResolvedDataScopeRead],
    summary="数据范围（推导 + 例外）",
    description="默认范围由组织节点自动推导；例外单独列出并高亮。Phase 23 阶段四 4.4。",
)
async def get_user_scopes(
    user_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await user_service.get_scopes(session, principal=principal, user_id=user_id)
    return success(data.model_dump())


@router.put(
    "/users/{user_id}/scopes",
    response_model=ApiResponse[ResolvedDataScopeRead],
    summary="替换数据范围例外",
    description="整体替换该用户的数据范围例外集合。Phase 23 阶段四 4.4。",
)
async def replace_user_scopes(
    user_id: int,
    payload: UserScopesUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await user_service.replace_scopes(
        session,
        principal=principal,
        user_id=user_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())
