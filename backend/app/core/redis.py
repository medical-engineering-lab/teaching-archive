"""Redis 客户端：Celery Broker、结果后端、限速与短期缓存共用。"""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_client: Redis | None = None
# Phase 129：渲染产物缓存需要**二进制**通道 —— 默认客户端 `decode_responses=True`
# 会把 PDF 字节按 utf-8 解码后损坏（不可逆）。故单独持有 bytes 模式客户端，
# 仅供 `pdf_render_service` 读写渲染产物，与业务缓存（JSON）互不干扰。
_binary_client: Redis | None = None


def get_redis_bytes() -> Redis:
    """获取**二进制**模式的 Redis 客户端（`decode_responses=False`）。

    与 `get_redis()` 分开的原因：渲染产物是原始 PDF 字节，必须原样往返。
    """
    global _binary_client
    if _binary_client is None:
        settings = get_settings()
        # 注意：`encoding` 必须是 str（默认 utf-8）；传 None 会在
        # redis-py 的 encode() 里抛 TypeError，导致渲染缓存**静默失效**。
        # 二进制安全靠 `decode_responses=False`，不靠 `encoding=None`。
        _binary_client = Redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=False,
            health_check_interval=30,
        )
    return _binary_client


def reset_redis_clients() -> None:
    """测试用：丢弃缓存的两个客户端实例（下次取用时按当前 URL 重建）。"""
    global _client, _binary_client
    _client = None
    _binary_client = None


def get_redis() -> Redis:
    """获取全局 Redis 客户端，连接采用惰性建立。"""
    global _client
    if _client is None:
        settings = get_settings()
        _client = Redis.from_url(
            settings.REDIS_URL, encoding="utf-8", decode_responses=True, health_check_interval=30
        )
    return _client


def init_redis(url: str | None = None) -> Redis:
    """测试或自定义 URL 时使用。"""
    global _client
    settings = get_settings()
    _client = Redis.from_url(
        url or settings.REDIS_URL,
        encoding="utf-8",
        decode_responses=True,
        health_check_interval=30,
    )
    return _client


async def close_redis() -> None:
    global _client, _binary_client
    if _client is not None:
        await _client.aclose()
    if _binary_client is not None:
        await _binary_client.aclose()
    _client = None
    _binary_client = None


async def check_redis() -> tuple[bool, str | None]:
    """就绪检查：PING。Redis 不可用时转换任务应降级，不影响数据库事务。"""
    try:
        client = get_redis()
        await client.ping()
        return True, None
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis_unavailable", extra={"error": type(exc).__name__})
        return False, type(exc).__name__


async def cache_get_json(key: str) -> Any | None:
    """读取 JSON 缓存；Redis 不可用时返回 None，不阻断业务。"""
    try:
        import json

        raw = await get_redis().get(key)
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        logger.warning("cache_get_failed", extra={"key": key})
        return None


async def cache_set_json(key: str, value: Any, ttl: int) -> None:
    try:
        import json

        await get_redis().set(key, json.dumps(value, ensure_ascii=False, default=str), ex=ttl)
    except Exception:  # noqa: BLE001
        logger.warning("cache_set_failed", extra={"key": key})
