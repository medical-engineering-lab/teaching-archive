"""Phase 344：内网明文 HTTP 部署的放行开关（`ALLOW_INSECURE_HTTP`）。

背景（2026-12-07，往学校内网交付时踩到）：生产环境要求 `COOKIE_SECURE=True`，
而校内网往往没有证书、只能跑 `http://<内网IP>`。Secure Cookie 在明文 HTTP 下
不会被浏览器回传 —— 登录请求能过（登录不校验 CSRF），随后所有写请求都因
CSRF 双提交拿不到 `tams_csrf` 被拒，现场表现是「登录成功但点什么都没反应」。

处置：加一个**显式**开关，而不是让人把 `ENVIRONMENT` 改成 development
（那会连带放开 CORS 本机正则、关掉其它生产校验）。本文件钉住三条口径：

1. 默认（不设开关）行为**不变**：生产 + `COOKIE_SECURE=False` 仍然报错；
2. 显式 `ALLOW_INSECURE_HTTP=true` 才放行，且此时 Cookie 的 `Secure` 标志为 False；
3. 正常配了 `COOKIE_SECURE=True`（HTTPS 部署）时 `Secure` 恒为 True。
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.security import REFRESH_COOKIE, set_auth_cookies


class _Recorder:
    """最小响应桩：只记 `set_cookie` 调用。"""

    def __init__(self) -> None:
        self.cookies: dict[str, dict] = {}

    def set_cookie(self, key: str, value: str, **kwargs) -> None:
        self.cookies[key] = {"value": value, **kwargs}


def _settings(**overrides) -> Settings:
    base = {
        "ENVIRONMENT": "production",
        "JWT_SECRET": "x" * 40,
    }
    base.update(overrides)
    return Settings(**base)


def test_production_still_requires_secure_cookie_by_default() -> None:
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        _settings(COOKIE_SECURE=False)


def test_explicit_insecure_http_flag_allows_plain_http() -> None:
    settings = _settings(COOKIE_SECURE=False, ALLOW_INSECURE_HTTP=True)
    assert settings.is_production is True
    assert settings.ALLOW_INSECURE_HTTP is True

    response = _Recorder()
    set_auth_cookies(response=response, refresh_secret="r", csrf_token="c", max_age=60)
    # 明文 HTTP 下必须是 False，否则浏览器不回传 → CSRF 全盘失效
    assert response.cookies[REFRESH_COOKIE]["secure"] is False


def test_https_deployment_keeps_secure_flag() -> None:
    settings = _settings(COOKIE_SECURE=True)
    assert settings.ALLOW_INSECURE_HTTP is False

    response = _Recorder()
    set_auth_cookies(response=response, refresh_secret="r", csrf_token="c", max_age=60)
    assert response.cookies[REFRESH_COOKIE]["secure"] is True
