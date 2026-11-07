"""Phase 155 回归：渲染缓存的二进制 Redis 客户端不能传 `encoding=None`。

`redis-py` 的 `encode()` 要求 encoding 是 str；传 None 会抛 TypeError，
`pdf_render_cache` 会把它吞成 warning，表现为「预览永远 cache_hit=False」。
"""

from __future__ import annotations

from app.core import redis as redis_core


def test_binary_redis_client_uses_str_encoding(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    class FakeRedis:
        @staticmethod
        def from_url(url: str, **kwargs):
            calls.append((url, kwargs))
            return object()

    monkeypatch.setattr(redis_core.Redis, "from_url", FakeRedis.from_url)
    redis_core.reset_redis_clients()
    try:
        redis_core.get_redis_bytes()
    finally:
        redis_core.reset_redis_clients()

    assert len(calls) == 1
    _url, kwargs = calls[0]
    assert kwargs["decode_responses"] is False
    assert kwargs.get("encoding") == "utf-8"
    assert kwargs.get("encoding") is not None