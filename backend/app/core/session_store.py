"""单点登录会话注册表（2026-12-22 用户口径：一个账号只能一个终端登录）。

设计要点：

- Access Token 仍是无状态 JWT，但携带 `sid` 会话声明；服务端在 Redis 保存「当前有效 sid」。
- 新登录生成新 sid 并覆盖 Redis 键 → 旧终端的 Access Token 因 sid 不匹配立即 401。
- Refresh 令牌轮换时沿用同一个 sid（同一终端多标签页不会被互相踢掉），只更新 jti → sid 映射。
- Redis 不可用时**放行**（fail open）：不因为缓存故障把所有人踢下线；单点约束在 Redis 正常时生效。
- 旧令牌没有 `sid` 时同样放行，给上线前的会话一个自然过期窗口。
"""

from __future__ import annotations

import uuid

from app.core.errors import ErrorCode, unauthorized
from app.core.logging import get_logger
from app.core.redis import get_redis

logger = get_logger(__name__)

_ACTIVE_KEY = "tams:login:session:{user_id}"
_REFRESH_KEY = "tams:login:refresh:{jti}"


def new_session_id() -> str:
    return uuid.uuid4().hex


async def _get(key: str) -> str | None:
    try:
        value = await get_redis().get(key)
        return str(value) if value is not None else None
    except Exception as exc:  # noqa: BLE001 - Redis 仅是可信加速层
        logger.warning("session_read_failed", extra={"key": key, "error": type(exc).__name__})
        return None


async def _set(key: str, value: str, ttl: int) -> None:
    try:
        await get_redis().set(key, value, ex=max(1, int(ttl)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("session_write_failed", extra={"key": key, "error": type(exc).__name__})


async def _delete(key: str) -> None:
    try:
        await get_redis().delete(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("session_delete_failed", extra={"key": key, "error": type(exc).__name__})


async def current_session(user_id: int) -> str | None:
    return await _get(_ACTIVE_KEY.format(user_id=user_id))


async def bind_session(
    *, user_id: int, session_id: str, refresh_jti: str, ttl: int
) -> None:
    """登录成功后登记当前会话，并记下 Refresh jti → sid 的映射。"""
    await _set(_ACTIVE_KEY.format(user_id=user_id), session_id, ttl)
    await _set(_REFRESH_KEY.format(jti=refresh_jti), session_id, ttl)


async def bind_refresh_jti(*, refresh_jti: str, session_id: str, ttl: int) -> None:
    """Refresh 轮换后把新 jti 绑到同一个会话。"""
    await _set(_REFRESH_KEY.format(jti=refresh_jti), session_id, ttl)


async def session_of_refresh(refresh_jti: str) -> str | None:
    return await _get(_REFRESH_KEY.format(jti=refresh_jti))


async def touch_session(*, user_id: int, session_id: str, ttl: int) -> None:
    await _set(_ACTIVE_KEY.format(user_id=user_id), session_id, ttl)


async def clear_session(user_id: int) -> None:
    await _delete(_ACTIVE_KEY.format(user_id=user_id))


async def clear_refresh_jti(refresh_jti: str) -> None:
    await _delete(_REFRESH_KEY.format(jti=refresh_jti))


async def check_session(user_id: int, session_id: str | None) -> bool:
    """校验 Access Token 的 sid 是否仍是该用户当前会话。"""
    if not session_id:
        return True  # 上线前的旧令牌：等自然过期/刷新
    active = await current_session(user_id)
    if active is None:
        return True  # Redis 故障或键过期：放行，避免全站不可用
    return active == session_id


async def require_session(user_id: int, session_id: str | None) -> None:
    if not await check_session(user_id, session_id):
        raise unauthorized(
            "该账号已在其他终端登录，请重新登录", ErrorCode.SESSION_REPLACED
        )
