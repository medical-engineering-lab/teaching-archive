"""认证端点：登录、刷新、退出、当前用户、改密。

安全约定：Access Token 走 Bearer；Refresh Token 走 HttpOnly Cookie 并轮换；
写请求校验 Origin 与双提交 CSRF；密码与令牌原始密钥不进入响应体（除登录瞬时返回）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import get_session
from app.core.auth import (
    Principal,
    get_current_principal,
    verify_csrf,
    verify_origin,
    verify_refresh_cookie,
)
from app.core.config import get_settings
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.core.security import clear_auth_cookies, set_auth_cookies
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    MeResponse,
    RefreshResponse,
    UserSummary,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=ApiResponse[LoginResponse],
    summary="用户名密码登录",
    description="返回 Access Token 与用户摘要；Refresh Token 通过 HttpOnly Cookie 下发。",
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session=Depends(get_session),
) -> dict:
    verify_origin(request)
    result = await auth_service.authenticate(
        session,
        username=payload.username,
        password=payload.password,
        request_scope=request_meta(request.scope),
        device_id=request.headers.get("X-Device-Id"),
    )
    set_auth_cookies(
        response=response,
        refresh_secret=result.refresh_secret,
        csrf_token=result.csrf_token,
        max_age=get_settings().REFRESH_TOKEN_EXPIRE,
    )
    data = LoginResponse(
        access_token=result.access_token,
        token_type=result.token_type,
        expires_in=result.expires_in,
        user=UserSummary(
            id=result.principal.user_id,
            username=result.principal.username,
            real_name=result.principal.real_name,
        ),
        roles=list(result.principal.roles),
        permissions=sorted(result.principal.permissions),
        data_scope=result.principal.data_scope,
    )
    return success(data.model_dump())


@router.post(
    "/refresh",
    response_model=ApiResponse[RefreshResponse],
    summary="轮换 Refresh 令牌",
    description="校验 Refresh Cookie 后签发新 Access 令牌并轮换 Refresh。",
)
async def refresh(
    request: Request,
    response: Response,
    session=Depends(get_session),
    refresh_secret: str = Depends(verify_refresh_cookie),
) -> dict:
    verify_origin(request)
    result = await auth_service.refresh(
        session,
        refresh_secret=refresh_secret,
        request_scope=request_meta(request.scope),
        device_id=request.headers.get("X-Device-Id"),
    )
    set_auth_cookies(
        response=response,
        refresh_secret=result.refresh_secret,
        csrf_token=result.csrf_token,
        max_age=get_settings().REFRESH_TOKEN_EXPIRE,
    )
    data = RefreshResponse(
        access_token=result.access_token,
        token_type=result.token_type,
        expires_in=result.expires_in,
    )
    return success(data.model_dump())


@router.post(
    "/logout",
    response_model=ApiResponse[None],
    summary="退出登录",
    description="撤销当前 Refresh 令牌并清除认证 Cookie。",
)
async def logout(
    request: Request,
    response: Response,
    session=Depends(get_session),
    refresh_secret: str = Depends(verify_refresh_cookie),
) -> dict:
    await auth_service.logout(
        session,
        refresh_secret=refresh_secret,
        request_scope=request_meta(request.scope),
    )
    clear_auth_cookies(response)
    return success(None)


@router.get(
    "/me",
    response_model=ApiResponse[MeResponse],
    summary="当前用户",
    description="返回当前用户、组织、角色、权限与数据范围。",
)
async def me(
    principal: Principal = Depends(get_current_principal),
    session=Depends(get_session),
) -> dict:
    # Phase 94：装配所属组织名（复用 user_repository 的取组织名 helper，不在端点裸查）
    from app.repositories import user_repository as _users

    # Phase 94：组织名是**展示增强**，查不到（含数据库不可用）时降级为 None，
    # 绝不让 /auth/me 因 DB 抖动而失败（本接口此前不依赖 DB）。
    _names: dict[int, str] = {}
    try:
        _names = await _users.names_for_departments(
            session, [int(principal.college_id or 0), int(principal.department_id or 0)]
        )
    except Exception:  # noqa: BLE001 - 展示增强失败不影响 /me
        _names = {}
    data = MeResponse(
        id=principal.user_id,
        username=principal.username,
        real_name=principal.real_name,
        college_id=principal.college_id,
        department_id=principal.department_id,
        college_name=_names.get(int(principal.college_id or 0)),
        department_name=_names.get(int(principal.department_id or 0)),
        roles=list(principal.roles),
        permissions=sorted(principal.permissions),
        data_scope=principal.data_scope,
        is_super=principal.is_super,
        must_change_password=principal.must_change_password,
    )
    return success(data.model_dump())


@router.put(
    "/password",
    response_model=ApiResponse[None],
    summary="修改本人密码",
    description="校验旧密码后重哈希，并撤销全部会话强制重新登录。",
)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    verify_origin(request)
    verify_csrf(request)
    await auth_service.change_password(
        session,
        principal=principal,
        old_password=payload.old_password,
        new_password=payload.new_password,
    )
    clear_auth_cookies(response)
    return success(None)
