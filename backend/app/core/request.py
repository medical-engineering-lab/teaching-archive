"""请求上下文中间件。

职责：生成/透传 request_id、请求体大小前置拦截、安全响应头、访问日志。
采用纯 ASGI 实现，不读取请求体，避免影响后续流式上传。
"""

from __future__ import annotations

import time
import uuid
from re import compile as _compile
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.errors import ErrorCode
from app.core.logging import get_logger, request_id_var

logger = get_logger(__name__)

_JSON_RESPONSE_HEADERS = [
    (b"content-type", b"application/json"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]

# multipart 边界与表单字段带来的额外开销
_MULTIPART_OVERHEAD = 8192


class RequestContextMiddleware:
    """为每个 HTTP 请求绑定 request_id，并记录访问日志。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        headers = dict(scope.get("headers") or {})
        request_id = _decode(headers.get(b"x-request-id")) or uuid.uuid4().hex
        token = request_id_var.set(request_id)

        method = scope.get("method", "-")
        path = scope.get("path", "-")
        start = time.perf_counter()

        content_length = _safe_int(_decode(headers.get(b"content-length")))
        limit = settings.MAX_FILE_SIZE + _MULTIPART_OVERHEAD
        if content_length and content_length > limit:
            await _send_json_error(send, 413, ErrorCode.FILE_TOO_LARGE, "上传文件超过大小限制")
            logger.warning(
                "request_rejected_file_too_large",
                extra={"method": method, "route": path, "content_length": content_length},
            )
            request_id_var.reset(token)
            return

        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
                mutable["X-Content-Type-Options"] = "nosniff"
                # 2026-10-05：预览用的**文件内容**必须允许同源 iframe（PdfViewer 对非 PDF 走
                # iframe 兜底），否则页面直接报「拒绝连接」；其余响应仍保持 DENY 防点劫持。
                mutable["X-Frame-Options"] = (
                    "SAMEORIGIN" if _is_preview_content_path(path) else "DENY"
                )
                mutable["Referrer-Policy"] = "no-referrer"
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "access",
                extra={
                    "method": method,
                    "route": path,
                    "status": status_code,
                    "latency_ms": latency_ms,
                    "request_id": request_id,
                },
            )
            request_id_var.reset(token)


def _is_preview_content_path(path: str) -> bool:
    """`/api/v1/files/<id>/content`（预览/下载票据通道）——允许同源 iframe。"""
    return bool(_CONTENT_PATH_RE.match(path))


_CONTENT_PATH_RE = _compile(r"^/api/v1/files/\d+/content$")


def _decode(value: bytes | None) -> str | None:
    if value is None:
        return None
    return value.decode("latin-1")


def _safe_int(value: str | None) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


async def _send_json_error(send: Send, status_code: int, code: ErrorCode, message: str) -> None:
    import json

    body = json.dumps(
        {"code": int(code), "message": message, "data": None}, ensure_ascii=False
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": _JSON_RESPONSE_HEADERS + [(b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


def get_request_id() -> str:
    """供 Service 与审计日志读取当前请求 ID。"""
    return request_id_var.get()


def client_ip(scope: Scope) -> str:
    """优先使用反向代理透传的真实 IP，避免日志只记录网关地址。"""
    headers = dict(scope.get("headers") or {})
    forwarded = _decode(headers.get(b"x-forwarded-for"))
    if forwarded:
        return forwarded.split(",")[0].strip()
    if scope.get("client"):
        return str(scope["client"][0])
    return ""


def user_agent(scope: Scope) -> str:
    headers = dict(scope.get("headers") or {})
    return _decode(headers.get(b"user-agent")) or ""


def request_meta(scope: Scope) -> dict[str, Any]:
    return {"request_ip": client_ip(scope), "user_agent": user_agent(scope)}
