"""API 层公共依赖：配置、分页参数、数据库会话与 Redis。"""

from __future__ import annotations

from fastapi import Depends, Query

from app.core.config import Settings, get_settings
from app.core.database import get_session
from app.core.redis import get_redis
from app.repositories import system_config_repository

__all__ = ["get_settings_dep", "pagination_params", "get_session", "get_redis"]


def get_settings_dep() -> Settings:
    """供路由注入配置，避免直接调用单例造成的测试困难。"""
    return get_settings()


async def pagination_params(
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int | None = Query(None, ge=1, description="每页数量，上限读系统配置"),
    session=Depends(get_session),
) -> tuple[int, int]:
    """统一分页参数；默认值与上限读 system.default_page_size / system.max_page_size。"""
    values = await system_config_repository.get_many(
        session, ["system.default_page_size", "system.max_page_size"]
    )
    try:
        maximum = int(values.get("system.max_page_size") or 100)
    except (TypeError, ValueError):
        maximum = 100
    maximum = max(1, min(maximum, 500))
    try:
        default = int(values.get("system.default_page_size") or 20)
    except (TypeError, ValueError):
        default = 20
    default = max(1, min(default, maximum))
    return page, min(page_size or default, maximum)
