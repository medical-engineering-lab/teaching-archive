"""单点登录（一账号只允许一个终端）回归测试。

只测不依赖数据库的纯逻辑：Access Token 的 sid 声明、Redis 会话比对与错误码。
"""

from __future__ import annotations

import pytest
from app.core import security, session_store
from app.core.errors import BusinessError, ErrorCode


def test_access_token_carries_session_id() -> None:
    token = security.create_access_token(
        user_id=42, password_version=1700000000, session_id="session-abc"
    )
    payload = security.decode_access_token(token)
    assert payload.session_id == "session-abc"

    legacy = security.create_access_token(user_id=42, password_version=0)
    assert security.decode_access_token(legacy).session_id is None


@pytest.mark.asyncio
async def test_old_session_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_current(user_id: int) -> str | None:
        assert user_id == 42
        return "new-session"

    monkeypatch.setattr(session_store, "current_session", fake_current)

    assert await session_store.check_session(42, "new-session") is True
    assert await session_store.check_session(42, "old-session") is False
    with pytest.raises(BusinessError) as exc:
        await session_store.require_session(42, "old-session")
    assert exc.value.code == ErrorCode.SESSION_REPLACED


@pytest.mark.asyncio
async def test_legacy_and_redis_outage_fail_open(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_none(user_id: int) -> str | None:
        return None

    monkeypatch.setattr(session_store, "current_session", fake_none)
    assert await session_store.check_session(42, None) is True  # 上线前旧令牌
    assert await session_store.check_session(42, "any") is True  # Redis 不可用/键过期
