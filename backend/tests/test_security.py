"""安全原语单元测试：密码哈希、JWT、刷新令牌哈希、CSRF 与 Cookie。

不依赖数据库，直接验证 core.security 的密码学行为与 Cookie 写入。
"""

from __future__ import annotations

import time

import jwt
import pytest
from app.core import security
from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode
from starlette.responses import Response

settings = get_settings()


def test_password_hash_roundtrip() -> None:
    h = security.hash_password("S3cret-strong")
    assert h != "S3cret-strong"
    assert security.verify_password("S3cret-strong", h) is True
    assert security.verify_password("wrong-password", h) is False


def test_verify_password_empty_hash() -> None:
    assert security.verify_password("anything", "") is False
    assert security.verify_password("anything", None) is False  # type: ignore[arg-type]


def test_access_token_roundtrip() -> None:
    token = security.create_access_token(user_id=42, password_version=1700000000)
    payload = security.decode_access_token(token)
    assert payload.sub == 42
    assert payload.password_version == 1700000000
    assert payload.token_type == "access"


def test_access_token_expired() -> None:
    token = security.create_access_token(user_id=42, password_version=0, expires_in=-1)
    with pytest.raises(BusinessError) as exc:
        security.decode_access_token(token)
    assert exc.value.code == ErrorCode.TOKEN_EXPIRED
    assert exc.value.status_code == 401


def test_access_token_tampered() -> None:
    token = security.create_access_token(user_id=42, password_version=0)
    bad = token + "x"
    with pytest.raises(BusinessError) as exc:
        security.decode_access_token(bad)
    assert exc.value.code == ErrorCode.UNAUTHORIZED


def test_access_token_wrong_type() -> None:
    s = get_settings()
    token = jwt.encode(
        {
            "sub": 42,
            "jti": "abc",
            "type": "refresh",
            "iss": s.JWT_ISSUER,
            "aud": s.JWT_AUDIENCE,
            "iat": int(time.time()),
            "exp": int(time.time()) + 100,
            "pwd": 0,
        },
        s.JWT_SECRET,
        algorithm=s.JWT_ALGORITHM,
    )
    with pytest.raises(BusinessError) as exc:
        security.decode_access_token(token)
    assert exc.value.code == ErrorCode.UNAUTHORIZED


def test_refresh_secret_unique_and_hash_stable() -> None:
    a = security.generate_refresh_secret()
    b = security.generate_refresh_secret()
    assert a != b
    assert len(a) >= 40
    ha = security.hash_refresh_token(a)
    assert ha == security.hash_refresh_token(a)
    assert ha != security.hash_refresh_token(b)
    assert len(ha) == 64  # SHA-256 hex


def test_csrf_token_and_verify() -> None:
    token = security.generate_csrf_token()
    assert token != security.generate_csrf_token()
    assert security.verify_csrf_token(token, token) is True
    assert security.verify_csrf_token(token, "other") is False
    assert security.verify_csrf_token(None, token) is False
    assert security.verify_csrf_token(token, None) is False


def test_set_auth_cookies_writes_both_with_http_only_refresh() -> None:
    response = Response()
    security.set_auth_cookies(
        response=response, refresh_secret="refresh-secret", csrf_token="csrf-123", max_age=3600
    )
    cookies = " ".join(v.decode() for k, v in response.raw_headers if k.lower() == b"set-cookie")
    assert "tams_refresh=" in cookies
    assert "tams_csrf=" in cookies
    # Refresh 必须 HttpOnly；CSRF 可读不应 HttpOnly。
    assert "tams_refresh" in cookies and "HttpOnly" in cookies
    assert "tams_csrf" in cookies
    assert "Path=/" in cookies


def test_clear_auth_cookies() -> None:
    response = Response()
    security.clear_auth_cookies(response)
    cookies = " ".join(v.decode() for k, v in response.raw_headers if k.lower() == b"set-cookie")
    # 清除通过将 Max-Age=0 实现。
    assert "tams_refresh=" in cookies
    assert "tams_csrf=" in cookies
    assert "Max-Age=0" in cookies

def test_preview_content_path_allows_same_origin_frame() -> None:
    """2026-10-05 回归：预览文件内容必须允许**同源** iframe。

    原来所有响应一律 `X-Frame-Options: DENY`，PdfViewer 对非 PDF（图片/文本）走 iframe 兜底时
    被浏览器拒载，页面上直接显示「拒绝连接」；现在只有 `/files/<id>/content` 放宽为 SAMEORIGIN。
    """
    from app.core.request import _is_preview_content_path

    assert _is_preview_content_path("/api/v1/files/125/content") is True
    assert _is_preview_content_path("/api/v1/files/125/content/") is False
    assert _is_preview_content_path("/api/v1/files/abc/content") is False
    assert _is_preview_content_path("/api/v1/archives/201") is False


def test_security_headers_are_strict_outside_preview(client) -> None:
    """普通接口仍然是 DENY（防点劫持），预览内容才放宽。"""
    resp = client.get("/api/v1/system/health")
    assert resp.headers.get("x-frame-options") == "DENY"

    preview = client.get("/api/v1/files/125/content", params={"ticket": "bad"})
    # 票据无效 → 403，但头必须已经是 SAMEORIGIN（否则 iframe 会被拒载）
    assert preview.headers.get("x-frame-options") == "SAMEORIGIN"
