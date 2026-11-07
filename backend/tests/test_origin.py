"""Origin 白名单与开发环境放行策略测试。

对应部署文档：开发环境放行本机任意端口，生产环境只信任显式白名单。
"""

from __future__ import annotations

from app.core.config import Settings


def _dev_settings() -> Settings:
    return Settings(ENVIRONMENT="development", JWT_SECRET="dev-secret-for-tests-only-000000")


def _prod_settings() -> Settings:
    return Settings(
        ENVIRONMENT="production",
        JWT_SECRET="p" * 40,
        COOKIE_SECURE=True,
        CORS_ORIGINS="https://tams.example.edu",
    )


def test_default_origins_include_localhost_and_loopback() -> None:
    origins = _dev_settings().cors_origin_list
    assert "http://localhost:5173" in origins
    assert "http://127.0.0.1:5173" in origins
    assert "http://localhost" in origins
    assert "http://127.0.0.1" in origins


def test_dev_allows_local_host_any_port() -> None:
    s = _dev_settings()
    assert s.is_allowed_origin("http://localhost:5173") is True
    assert s.is_allowed_origin("http://localhost:5174") is True
    assert s.is_allowed_origin("http://127.0.0.1:5173") is True
    assert s.is_allowed_origin("http://127.0.0.1") is True
    assert s.is_allowed_origin(None) is True  # 无 Origin 视为同源，放行


def test_dev_still_rejects_external_origin() -> None:
    s = _dev_settings()
    assert s.is_allowed_origin("http://evil.example.com") is False
    assert s.is_allowed_origin("https://tams.example.edu") is False


def test_prod_only_allows_explicit_whitelist() -> None:
    s = _prod_settings()
    assert s.is_allowed_origin("https://tams.example.edu") is True
    assert s.is_allowed_origin("http://localhost:5173") is False
    assert s.is_allowed_origin("http://127.0.0.1:5173") is False
    assert s.is_allowed_origin(None) is True


def test_cors_origin_regex_only_in_non_production() -> None:
    assert _dev_settings().cors_origin_regex is not None
    assert _prod_settings().cors_origin_regex is None
