"""系统健康与运行参数端点。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.database import check_database
from app.core.redis import check_redis
from app.core.response import ApiResponse, success
from app.core.storage import check_storage
from app.schemas.health import HealthOut

router = APIRouter(prefix="/system", tags=["system"])


@router.get(
    "/health",
    response_model=ApiResponse[HealthOut],
    summary="就绪检查",
    description="返回数据库、Redis 与存储可用性；匿名访问不返回连接串、路径等内部细节。",
)
async def health(settings: Settings = Depends(get_settings)) -> dict:
    postgres_ok, postgres_error = await check_database()
    redis_ok, redis_error = await check_redis()
    storage_ok, storage_error = check_storage()

    status = "ready" if (postgres_ok and redis_ok and storage_ok) else "degraded"
    payload = {
        "status": status,
        "environment": settings.ENVIRONMENT,
        "version": settings.APP_VERSION,
        "time": datetime.now(tz=UTC).isoformat(),
        "dependencies": {
            "postgres": postgres_ok,
            "redis": redis_ok,
            "storage": storage_ok,
        },
    }
    if settings.DEBUG:
        payload["errors"] = {
            "postgres": postgres_error or "",
            "redis": redis_error or "",
            "storage": storage_error or "",
        }
    return success(payload)
