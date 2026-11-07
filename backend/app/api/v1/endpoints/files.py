"""文件端点（Phase 10 转换状态 + Phase 11 内容流）。

- `GET /files/{file_id}/conversion`：转换状态与错误摘要（资源可见 + `archive:preview`）。
- `POST /files/{file_id}/conversion/retry`：手动重试（`archive:update` 或管理权限）。
- `GET /files/{file_id}/content`：内容流，双路径 —— 有效票据（无需登录）或
  `archive:download` 权限 + 资源可见；支持 Range（206/416）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, get_optional_principal, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.files import ConversionRetryResult, ConversionStatusRead
from app.services import conversion_service, preview_service

router = APIRouter(tags=["files"], dependencies=[Depends(enforce_write_security)])

_status_checker = require_permissions("archive:view", "archive:preview")
_retry_checker = require_permissions("archive:update")


@router.get(
    "/files/{file_id}/conversion",
    response_model=ApiResponse[ConversionStatusRead],
    summary="转换状态与错误摘要",
)
async def get_conversion_status(
    file_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_status_checker),
) -> dict:
    data = await conversion_service.get_conversion_status(
        session, principal=principal, file_id=file_id
    )
    return success(data.model_dump())


@router.post(
    "/files/{file_id}/conversion/retry",
    response_model=ApiResponse[ConversionRetryResult],
    summary="重试失败转换",
    description="队列不可用返回 503 DEPENDENCY_UNAVAILABLE；转换中返回 409。",
)
async def retry_conversion(
    file_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_retry_checker),
) -> dict:
    data = await conversion_service.retry_conversion(
        session,
        principal=principal,
        file_id=file_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get("/files/{file_id}/content", summary="流式读取文件内容（支持 Range）")
async def file_content(
    file_id: int,
    request: Request,
    ticket: str | None = Query(None, max_length=4096, description="预览/打印票据"),
    session=Depends(get_session),
    principal: Principal | None = Depends(get_optional_principal),
) -> Response:
    return await preview_service.stream_content(
        session,
        file_id=file_id,
        ticket=ticket,
        principal=principal,
        range_header=request.headers.get("range"),
    )
