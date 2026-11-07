"""站内通知端点（5 个，Phase 16.6 提醒/催办）。

前四个端点是**个人资源**：服务层强制 `user_id = 当前用户`，因此只需认证、**不设权限码**；
`POST /notifications/remind` 是管理动作，复用 `task:manage`。

静态路径 `/notifications/unread-count`、`/notifications/read-all` 先于
`/notifications/{notification_id}/read` 注册。写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_session, pagination_params
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.request import request_meta
from app.core.response import ApiResponse, PagedResponse, paginated, success
from app.schemas.notifications import (
    ManualRemindRequest,
    ManualRemindResult,
    MarkAllReadResult,
    NotificationRead,
    UnreadCount,
)
from app.services import notification_service

router = APIRouter(tags=["notifications"], dependencies=[Depends(enforce_write_security)])

_manage_checker = require_permissions("task:manage")


@router.get(
    "/notifications",
    response_model=PagedResponse[NotificationRead],
    summary="我的通知",
    description="只返回当前用户的通知；未读优先、再按时间倒序。",
)
async def list_notifications(
    is_read: bool | None = Query(None, description="按已读状态过滤，缺省为全部"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    page, page_size = page_info
    items, total = await notification_service.list_for_user(
        session,
        user_id=principal.user_id,
        is_read=is_read,
        page=page,
        page_size=page_size,
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


@router.get(
    "/notifications/unread-count",
    response_model=ApiResponse[UnreadCount],
    summary="未读数",
    description="未读总数与按类型分布，供顶栏角标与分类入口使用。",
)
async def unread_count(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await notification_service.unread_count(session, user_id=principal.user_id)
    return success(data.model_dump())


@router.post(
    "/notifications/read-all",
    response_model=ApiResponse[MarkAllReadResult],
    summary="全部标记已读",
)
async def mark_all_read(
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    updated = await notification_service.mark_all_read(session, user_id=principal.user_id)
    return success(MarkAllReadResult(updated=updated).model_dump())


@router.post(
    "/notifications/{notification_id}/read",
    response_model=ApiResponse[NotificationRead],
    summary="标记已读",
    description="非本人通知返回 404（不泄露存在性）。",
)
async def mark_read(
    notification_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await notification_service.mark_read(
        session, user_id=principal.user_id, notification_id=notification_id
    )
    return success(data.model_dump())


@router.post(
    "/notifications/remind",
    response_model=ApiResponse[ManualRemindResult],
    summary="手动催办任务项",
    description=(
        "对指定任务项提醒其负责人；同一任务项同一天重复催办不产生第二条通知（幂等）。"
        "任务项必须落在操作者数据范围内，任一越权整体拒绝。"
    ),
)
async def manual_remind(
    payload: ManualRemindRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await notification_service.manual_remind(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())
