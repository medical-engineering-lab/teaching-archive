"""实时事件端点（Phase 59）：一次性票据 + SSE 长连接。

为什么用「票据」而不是直接用 Access Token：

- `EventSource` **不能自定义请求头**，没法带 `Authorization: Bearer`；
- 把 Access Token 放进 query string 会进 nginx access log，等于泄露会话；
- 所以走常见的**一次性票据**：`GET /events/ticket`（Bearer 鉴权）签发 60s 有效的随机票，
  再 `GET /events/stream?ticket=...` 核销（用后即焚）。

长连接**不持有数据库会话**：票据核销后用短会话加载主体、立刻关闭，再开始推流，
避免「依赖注入的 Session 被长连接拖着不放」。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.core.auth import Principal, get_current_principal
from app.core.database import get_session_factory
from app.core.events import TICKET_TTL_SECONDS, consume_ticket, create_ticket, event_stream
from app.core.errors import unauthorized
from app.core.response import ApiResponse, success
from app.repositories import identity_repository

router = APIRouter(tags=["events"])


@router.get(
    "/events/ticket",
    response_model=ApiResponse[dict],
    summary="签发实时通道票据（60s 内有效、用后即焚）",
)
async def realtime_ticket(
    principal: Principal = Depends(get_current_principal),
) -> dict:
    ticket = await create_ticket(
        principal.user_id, password_version=int(principal.password_version or 0)
    )
    return success({"ticket": ticket, "expires_in": TICKET_TTL_SECONDS})


@router.get(
    "/events/stream",
    summary="实时事件流（SSE）",
    description=(
        "服务端只推「变更信号」；前端按自己的权限重新拉 REST。"
        "非超管只会收到本人 / 本院 / 本室（含数据扩充组织）相关事件。"
    ),
)
async def realtime_stream(
    request: Request,
    ticket: str = Query("", max_length=200, description="GET /events/ticket 签发的票据"),
) -> StreamingResponse:
    consumed = await consume_ticket(ticket)
    if consumed is None:
        raise unauthorized("实时通道票据无效或已过期，请重新连接")
    user_id, password_version = consumed

    # 短会话加载主体后立即关闭，长连接期间不再占用数据库连接
    factory = get_session_factory()
    async with factory() as session:
        principal = await identity_repository.load_principal(session, user_id, password_version)

    return StreamingResponse(
        event_stream(principal),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            # 让中间层（nginx / 网关）不要缓冲
            "X-Accel-Buffering": "no",
        },
    )
