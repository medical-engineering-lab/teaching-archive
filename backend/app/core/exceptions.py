"""全局异常处理：所有错误统一为 {code, message, data} 结构。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import BusinessError, ErrorCode, is_unique_violation
from app.core.logging import get_logger, request_id_var

logger = get_logger(__name__)

_HTTP_STATUS_TO_CODE: dict[int, ErrorCode] = {
    status.HTTP_400_BAD_REQUEST: ErrorCode.BAD_REQUEST,
    status.HTTP_401_UNAUTHORIZED: ErrorCode.UNAUTHORIZED,
    status.HTTP_403_FORBIDDEN: ErrorCode.FORBIDDEN,
    status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND,
    status.HTTP_405_METHOD_NOT_ALLOWED: ErrorCode.BAD_REQUEST,
    status.HTTP_409_CONFLICT: ErrorCode.CONFLICT,
    status.HTTP_413_CONTENT_TOO_LARGE: ErrorCode.FILE_TOO_LARGE,
    status.HTTP_422_UNPROCESSABLE_CONTENT: ErrorCode.VALIDATION_ERROR,
}


def error_body(code: int, message: str, data: Any = None) -> dict[str, Any]:
    return {"code": int(code), "message": message, "data": data}


def register_exception_handlers(app: FastAPI) -> None:
    """注册异常处理器，顺序不影响 FastAPI 按异常类型分派。"""

    @app.exception_handler(BusinessError)
    async def handle_business_error(request: Request, exc: BusinessError) -> JSONResponse:
        logger.warning(
            "business_error",
            extra={
                "code": exc.code,
                "status": exc.status_code,
                "route": request.url.path,
                "request_id": request_id_var.get(),
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message, exc.data),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in item.get("loc", ())[1:]),
                "message": item.get("msg", ""),
            }
            for item in exc.errors()
        ]
        logger.info(
            "validation_error",
            extra={"route": request.url.path, "errors": errors, "request_id": request_id_var.get()},
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=error_body(ErrorCode.VALIDATION_ERROR, "参数校验失败", {"errors": errors}),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _HTTP_STATUS_TO_CODE.get(exc.status_code, ErrorCode.BAD_REQUEST)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, str(exc.detail)),
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        """数据约束冲突（唯一键 / 外键 / CHECK）→ 409，**绝不回显数据库原文**。

        Phase 61 / P0-2：此前这类异常走 `handle_unexpected_error` → 500，并把
        SQLAlchemy/asyncpg 原文（含 SQL 语句与绑定参数）回给前端。现在：
        - `23505` unique_violation → 409 + `40901`（与人话文案）；
        - 其余约束冲突 → 409 + `40900`；
        - 细节（sqlstate / 完整堆栈）只进日志，按 request_id 关联。
        """
        # 驱动属性名不同：psycopg2 用 `pgcode`，本项目使用的 asyncpg 用 `sqlstate`
        # （实测 `asyncpg.exceptions.UniqueViolationError.sqlstate == "23505"` 且**没有** `pgcode`）。
        orig = getattr(exc, "orig", None)
        sqlstate = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
        logger.warning(
            "integrity_error",
            extra={
                "route": request.url.path,
                "sqlstate": sqlstate,
                "request_id": request_id_var.get(),
            },
            exc_info=True,
        )
        if is_unique_violation(exc):
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content=error_body(
                    ErrorCode.DUPLICATE_KEY, "数据已存在（唯一约束冲突），请刷新后重试"
                ),
            )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=error_body(ErrorCode.CONFLICT, "数据约束冲突，请检查后重试"),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "unhandled_error",
            extra={"route": request.url.path, "request_id": request_id_var.get()},
        )
        # Phase 61 / P0-2 + Phase 62：**任何环境下响应都不回显 `str(exc)`** —— 数据库驱动
        # 原文会带上 SQL 语句与绑定参数（曾把整条 UPDATE 与档案编号回给前端）。
        # 前端提示恒定给出异常类型名（能定位到「哪里炸了」），完整信息只进日志
        # （含 request_id 关联）；连 `data.detail` 也不再放原文，避免另开一条泄露口。
        message = f"服务内部错误（{type(exc).__name__}）"
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_body(ErrorCode.INTERNAL_ERROR, message),
        )
