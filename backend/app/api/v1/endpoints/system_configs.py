"""系统配置端点（3 个，Phase 15 收尾，api.md §2.14）。

- `GET /system/configs`：分组配置列表（生效值 + 默认值 + 覆盖标记）。
- `PUT /system/configs/{config_key}`：修改单项配置。
- `PUT /system/configs`：事务批量修改（任一键非法整体拒绝）。

权限均为 `system:config`（仅超管角色持有）；写请求经路由级 Origin + CSRF
校验；敏感值（密钥/连接串）禁止进入配置表——未知键直接 404（Q24）。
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
from app.schemas.system_configs import ConfigBatchUpdate, ConfigUpdateResult
from app.services import system_config_service

router = APIRouter(tags=["system"], dependencies=[Depends(enforce_write_security)])

_config_checker = require_permissions("system:config")


@router.get(
    "/system/password-policy",
    response_model=ApiResponse[dict],
    summary="密码策略（所有登录用户可读）",
)
async def password_policy(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    _ = principal
    value = await system_config_service.password_min_length(session)
    return success({"password_min_length": value})


@router.get("/system/configs", response_model=ApiResponse[list], summary="分组配置列表")
async def list_configs(
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    data = await system_config_service.list_configs(session)
    return success(data)


@router.put("/system/configs/{config_key}", response_model=ApiResponse[dict], summary="修改单项配置")
async def update_config(
    config_key: str,
    payload: dict,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    if "value" not in payload:
        from app.core.errors import bad_request, ErrorCode

        raise bad_request("请求体必须包含 value 字段", ErrorCode.INVALID_PARAMETER)
    data = await system_config_service.update_one(
        session,
        principal=principal,
        config_key=config_key,
        value=payload["value"],
        meta=request_meta(request.scope),
    )
    return success(data)


@router.put("/system/configs", response_model=ApiResponse[ConfigUpdateResult], summary="事务批量修改配置")
async def update_configs_batch(
    payload: ConfigBatchUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    result = await system_config_service.update_many(
        session,
        principal=principal,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result.model_dump())


@router.delete(
    "/system/configs/{config_key}",
    response_model=ApiResponse[dict],
    summary="恢复默认配置",
    description="删除覆盖行，生效值回落到种子默认（8.16 体验项 6）；写审计。",
)
async def reset_config(
    config_key: str,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_config_checker),
) -> dict:
    data = await system_config_service.reset_one(
        session,
        principal=principal,
        config_key=config_key,
        meta=request_meta(request.scope),
    )
    return success(data)
