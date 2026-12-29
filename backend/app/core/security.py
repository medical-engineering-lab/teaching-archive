"""认证安全原语：密码哈希、JWT、刷新令牌哈希与 CSRF。

所有令牌与哈希逻辑集中在此，禁止在 API 或 Service 层自行实现加密细节。
- 密码：Argon2id（argon2-cffi）。
- Access Token：JWT（HS256），短期有效，携带 sub 与密码版本声明。
- Refresh Token：不透明随机密钥，仅存储 SHA-256 哈希，支持轮换与撤销。
- CSRF：双提交令牌（可读 Cookie + 请求头），写请求校验一致性。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode

# Argon2id 参数：与文档要求一致，调优留给运维通过重哈希生效。
_PASSWORD_HASHER = PasswordHasher()

# Cookie 名称（集中定义，避免散落）。
REFRESH_COOKIE = "tams_refresh"
CSRF_COOKIE = "tams_csrf"

# Access Token 类型声明，便于区分访问令牌与其他 JWT。
_ACCESS_TOKEN_TYPE = "access"


@dataclass(frozen=True)
class TokenPayload:
    """已校验的 Access Token 载荷。"""

    sub: int
    jti: str
    token_type: str
    issued_at: int
    expires_at: int
    password_version: int
    #: 单点登录会话 id；旧令牌没有该声明时为 None（兼容灰度期）。
    session_id: str | None = None


def hash_password(password: str) -> str:
    """计算 Argon2id 哈希；永不出库明文。"""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """校验明文密码；哈希格式错误或被篡改时返回 False，不抛异常。"""
    if not password_hash:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, Exception):  # noqa: BLE001
        return False


def needs_rehash(password_hash: str) -> bool:
    """登录时判断是否需要重哈希（算法参数升级时触发）。"""
    try:
        return _PASSWORD_HASHER.check_needs_rehash(password_hash)
    except Exception:  # noqa: BLE001
        return False


def create_access_token(
    *,
    user_id: int,
    password_version: int,
    expires_in: int | None = None,
    session_id: str | None = None,
) -> str:
    """签发 Access Token。

    password_version 为用户 password_changed_at 的 epoch 秒；改密后旧令牌因版本不符被拒绝，
    从而实现无状态撤销其他会话。
    """
    settings = get_settings()
    now = int(time.time())
    ttl = expires_in if expires_in is not None else settings.ACCESS_TOKEN_EXPIRE
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "jti": uuid.uuid4().hex,
        "type": _ACCESS_TOKEN_TYPE,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now,
        "nbf": now,
        "exp": now + ttl,
        "pwd": password_version,
        "sid": session_id,
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> TokenPayload:
    """校验并解析 Access Token；无效或过期统一抛出 UNAUTHORIZED / TOKEN_EXPIRED。"""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
        )
    except jwt.ExpiredSignatureError as exc:
        raise BusinessError(
            ErrorCode.TOKEN_EXPIRED, "登录已过期，请重新登录", 401
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise BusinessError(
            ErrorCode.UNAUTHORIZED, "令牌无效或已被拒绝", 401
        ) from exc

    if payload.get("type") != _ACCESS_TOKEN_TYPE:
        raise BusinessError(ErrorCode.UNAUTHORIZED, "令牌类型不正确", 401)

    try:
        return TokenPayload(
            sub=int(payload["sub"]),
            jti=str(payload["jti"]),
            token_type=str(payload["type"]),
            issued_at=int(payload["iat"]),
            expires_at=int(payload["exp"]),
            password_version=int(payload.get("pwd", 0)),
            session_id=(str(payload["sid"]) if payload.get("sid") else None),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise BusinessError(ErrorCode.UNAUTHORIZED, "令牌载荷缺失", 401) from exc


def generate_refresh_secret() -> str:
    """生成不透明刷新密钥（URL 安全，约 48 字节熵）。"""
    return secrets.token_urlsafe(48)


def hash_refresh_token(secret: str) -> str:
    """刷新令牌仅保存 SHA-256 哈希，原始密钥只存在于 HttpOnly Cookie。"""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """生成 CSRF 双提交令牌。"""
    return secrets.token_urlsafe(32)


def verify_csrf_token(header_value: str | None, cookie_value: str | None) -> bool:
    """双提交校验：请求头令牌必须与可读 Cookie 令牌一致，且均非空。"""
    if not header_value or not cookie_value:
        return False
    try:
        return hmac.compare_digest(header_value, cookie_value)
    except Exception:  # noqa: BLE001
        return False


def set_auth_cookies(
    *,
    response: Any,
    refresh_secret: str,
    csrf_token: str,
    max_age: int,
) -> None:
    """写入 Refresh（HttpOnly）与 CSRF（可读）Cookie；Secure 在生产强制开启。"""
    settings = get_settings()
    # 生产默认强制 Secure；显式放行内网明文 HTTP 时（ALLOW_INSECURE_HTTP）退回 COOKIE_SECURE 的值
    secure = settings.COOKIE_SECURE or (
        settings.is_production and not settings.ALLOW_INSECURE_HTTP
    )
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=refresh_secret,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite="lax",
        path="/",
    )


def clear_auth_cookies(response: Any) -> None:
    """退出或改密后清除认证 Cookie。"""
    response.delete_cookie(key=REFRESH_COOKIE, path="/")
    response.delete_cookie(key=CSRF_COOKIE, path="/")
