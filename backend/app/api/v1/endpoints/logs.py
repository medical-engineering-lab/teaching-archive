"""审计日志端点（4 个，Phase 13）。

- `GET /operation-logs`：操作日志分页搜索（`log:view`）。
- `GET /operation-logs/{log_id}`：日志详情，含脱敏后变更摘要（`log:view`）。
- `GET /login-logs`：登录日志分页搜索（`log:view`）。
- `/logs/export`：导出 xlsx（操作日志 + 登录日志双 sheet，`log:export` 仅超管）。

日志查询不做行级数据范围过滤（Q22）：可见性由权限码控制；`detail` 已在
写入期脱敏，查询面再叠加读侧兜底过滤。只读端点不写操作日志（查询行为
本身不入审计，避免日志放大）。
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from io import BytesIO

from app.api.deps import get_session, pagination_params
from app.core.auth import Principal, require_permissions
from app.core.response import PagedResponse, paginated
from app.services import log_service

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(tags=["logs"])

_view_checker = require_permissions("log:view")
_export_checker = require_permissions("log:export")


@router.get("/operation-logs", response_model=PagedResponse[dict], summary="操作日志分页搜索")
async def list_operation_logs(
    username: str | None = Query(None, max_length=50, description="用户名模糊搜索"),
    module: str | None = Query(None, max_length=50),
    operation_type: str | None = Query(None, max_length=30),
    target_type: str | None = Query(None, max_length=50),
    target_id: int | None = Query(None, ge=1),
    result: str | None = Query(None, pattern="^(SUCCESS|FAILED)$"),
    request_id: str | None = Query(None, max_length=64),
    start_time: dt.datetime | None = Query(None),
    end_time: dt.datetime | None = Query(None),
    sort_by: str = Query("id", max_length=32, description="排序字段，见 log_repository.SORTABLE_OPERATION_COLUMNS"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await log_service.list_operation_logs(
        session,
        page=page,
        page_size=page_size,
        username=username,
        module=module,
        operation_type=operation_type,
        target_type=target_type,
        target_id=target_id,
        result=result,
        start_time=start_time,
        end_time=end_time,
        request_id=request_id,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return paginated(items, total, page, page_size)


@router.get("/operation-logs/{log_id}", response_model=dict, summary="操作日志详情")
async def get_operation_log(
    log_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    return await log_service.get_operation_log_detail(session, log_id=log_id)


@router.get("/login-logs", response_model=PagedResponse[dict], summary="登录日志分页搜索")
async def list_login_logs(
    username: str | None = Query(None, max_length=50, description="用户名模糊搜索"),
    event_type: str | None = Query(None, pattern="^(LOGIN|LOGOUT|REFRESH)$"),
    result: str | None = Query(None, pattern="^(SUCCESS|FAILED)$"),
    start_time: dt.datetime | None = Query(None),
    end_time: dt.datetime | None = Query(None),
    sort_by: str = Query("id", max_length=32, description="排序字段，见 log_repository.SORTABLE_LOGIN_COLUMNS"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await log_service.list_login_logs(
        session,
        page=page,
        page_size=page_size,
        username=username,
        event_type=event_type,
        result=result,
        start_time=start_time,
        end_time=end_time,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return paginated(items, total, page, page_size)


@router.get("/logs/export", summary="导出日志 xlsx")
async def export_logs(
    username: str | None = Query(None, max_length=50),
    module: str | None = Query(None, max_length=50),
    operation_type: str | None = Query(None, max_length=30),
    result: str | None = Query(None, pattern="^(SUCCESS|FAILED)$"),
    event_type: str | None = Query(None, pattern="^(LOGIN|LOGOUT|REFRESH)$"),
    start_time: dt.datetime | None = Query(None),
    end_time: dt.datetime | None = Query(None),
    session=Depends(get_session),
    principal: Principal = Depends(_export_checker),
) -> Response:
    operation_filters = {
        "username": username,
        "module": module,
        "operation_type": operation_type,
        "target_type": None,
        "target_id": None,
        "result": result,
        "start_time": start_time,
        "end_time": end_time,
        "request_id": None,
    }
    login_filters = {
        "username": username,
        "event_type": event_type,
        "result": result,
        "start_time": start_time,
        "end_time": end_time,
    }
    content, _, _ = await log_service.export_logs(
        session, operation_filters=operation_filters, login_filters=login_filters
    )
    stamp = dt.datetime.now(tz=dt.UTC).strftime("%Y%m%d%H%M%S")
    return StreamingResponse(
        BytesIO(content),
        media_type=_XLSX,
        headers={
            "Content-Disposition": (
                f"attachment; filename=logs-{stamp}.xlsx; "
                "filename*=UTF-8''logs-{stamp}.xlsx"
            )
        },
    )
