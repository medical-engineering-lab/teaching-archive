"""FastAPI 应用工厂。

启动顺序：配置校验 -> 日志 -> 中间件 -> 异常处理 -> 路由注册。
中间件顺序：RequestContext 在最外层，负责 request_id 与请求体大小前置拦截。
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import dispose_engine
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.core.redis import close_redis
from app.core.request import RequestContextMiddleware
from app.core.response import success
from app.core.storage import ensure_storage_dirs

logger = get_logger("tams")


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN201 - FastAPI 要求的签名
    settings = get_settings()
    ensure_storage_dirs()
    logger.info(
        "app_started",
        extra={"environment": settings.ENVIRONMENT, "version": settings.APP_VERSION},
    )
    try:
        yield
    finally:
        await dispose_engine()
        await close_redis()
        logger.info("app_stopped")


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Teaching Archive Management System API",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=settings.cors_origin_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-CSRF-Token"],
        # Phase 186：下载类接口靠 `Content-Disposition` 把规范文件名交给前端
        # （人员导出 / 档案原文件 / 整档 ZIP）。跨域部署时浏览器默认**不暴露**
        # 这个响应头，前端就只能退回落写的文件名 —— 所以必须显式放行。
        expose_headers=["X-Request-ID", "Content-Disposition"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health", tags=["system"], summary="存活探针")
    async def liveness() -> dict:
        return success({"status": "alive"})

    return app


app = create_app()
