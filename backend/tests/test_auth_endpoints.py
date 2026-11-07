"""认证端点测试。

- 无需数据库：缺令牌 401、缺 Cookie 401、缺 CSRF 403、Origin 校验、覆盖依赖的 /auth/me。
- 需要数据库：登录 -> 主体解析 -> 刷新 -> 改密 流程（无 PostgreSQL 时跳过）。
"""

from __future__ import annotations

import socket
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import (
    ALL_PERMISSION_CODES,
    PERMISSIONS,
    ROLE_PERMISSIONS,
)
from app.core.config import get_settings
from app.core.security import hash_password, hash_refresh_token
from app.models.base import Base
from app.models.enums import DataScope
from fastapi.testclient import TestClient


def _db_available() -> bool:
    """通过 socket 探测配置中的数据库端口是否可达，避免无谓的异步连接超时。"""
    url = get_settings().DATABASE_URL
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 5432
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


_STUB_PRINCIPAL = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=10,
    department_id=20,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
    password_version=0,
    is_super=False,
)


@pytest.fixture
def client_with_principal(client: TestClient):
    from app.main import app

    app.dependency_overrides[get_current_principal] = lambda: _STUB_PRINCIPAL
    yield client
    app.dependency_overrides.clear()


@pytest.fixture
def client_password_patched(client: TestClient, monkeypatch):
    from app.main import app

    async def _noop(*args, **kwargs) -> None:  # noqa: ANN002, ANN003
        return None

    monkeypatch.setattr("app.services.auth_service.change_password", _noop)
    app.dependency_overrides[get_current_principal] = lambda: _STUB_PRINCIPAL
    yield client
    app.dependency_overrides.clear()


def test_login_requires_body(client: TestClient) -> None:
    resp = client.post("/api/v1/auth/login", json={})
    assert resp.status_code == 422


def test_refresh_requires_cookie(client: TestClient) -> None:
    resp = client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100


def test_logout_requires_cookie(client: TestClient) -> None:
    resp = client.post("/api/v1/auth/logout")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100


def test_me_requires_token(client: TestClient) -> None:
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100


def test_me_returns_profile(client_with_principal: TestClient) -> None:
    resp = client_with_principal.get("/api/v1/auth/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["id"] == 1
    assert data["username"] == "admin"
    assert data["roles"] == ["COLLEGE_ADMIN"]
    assert data["data_scope"] == "COLLEGE"
    assert "user:delete" in data["permissions"]
    assert "department:delete" in data["permissions"]


def test_password_rejected_without_csrf(client_password_patched: TestClient) -> None:
    resp = client_password_patched.put(
        "/api/v1/auth/password",
        json={"old_password": "old-pass-1234", "new_password": "new-pass-5678"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303  # CSRF_FAILED


def test_password_accepted_with_csrf(client_password_patched: TestClient) -> None:
    resp = client_password_patched.put(
        "/api/v1/auth/password",
        json={"old_password": "old-pass-1234", "new_password": "new-pass-5678"},
        headers={"X-CSRF-Token": "csrf-abc"},
        cookies={"tams_csrf": "csrf-abc"},
    )
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


def test_password_rejected_with_bad_origin(client_password_patched: TestClient) -> None:
    resp = client_password_patched.put(
        "/api/v1/auth/password",
        json={"old_password": "old-pass-1234", "new_password": "new-pass-5678"},
        headers={"Origin": "http://evil.example.com", "X-CSRF-Token": "csrf-abc"},
        cookies={"tams_csrf": "csrf-abc"},
    )
    assert resp.status_code == 403


def test_password_accepted_with_localhost_origin(client_password_patched: TestClient) -> None:
    resp = client_password_patched.put(
        "/api/v1/auth/password",
        json={"old_password": "old-pass-1234", "new_password": "new-pass-5678"},
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "csrf-abc"},
        cookies={"tams_csrf": "csrf-abc"},
    )
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


def test_password_accepted_with_loopback_origin_any_port(
    client_password_patched: TestClient,
) -> None:
    # 非生产环境放行 127.0.0.1 的任意端口，覆盖 Vite 端口漂移。
    resp = client_password_patched.put(
        "/api/v1/auth/password",
        json={"old_password": "old-pass-1234", "new_password": "new-pass-5678"},
        headers={"Origin": "http://127.0.0.1:5174", "X-CSRF-Token": "csrf-abc"},
        cookies={"tams_csrf": "csrf-abc"},
    )
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行集成流程")
@pytest.mark.asyncio
async def test_full_auth_flow() -> None:
    """完整登录 -> 主体解析 -> 刷新 -> 改密 流程（仅在可达数据库时运行）。"""
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.core.security import decode_access_token
    from app.models.user import (
        Permission,
        Role,
        RolePermission,
        User,
        UserRole,
    )
    from app.repositories import identity_repository
    from app.services import auth_service
    from sqlalchemy import text

    init_engine()
    factory = get_session_factory()

    async with factory() as session:
        await session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        await session.commit()
    async with factory() as session:
        await session.run_sync(_create_all)
        await session.commit()

    async with factory() as session:
        perms = [
            Permission(name=n, code=c, module=m, action=a)
            for c, n, m, a, _ in PERMISSIONS
        ]
        session.add_all(perms)
        await session.flush()
        perm_map = {p.code: p.id for p in perms}
        super_role = Role(
            name="超级管理员", code="SUPER_ADMIN", data_scope=DataScope.ALL.value, is_system=True
        )
        session.add(super_role)
        await session.flush()
        for code in ALL_PERMISSION_CODES:
            session.add(RolePermission(role_id=super_role.id, permission_id=perm_map[code]))
        user = User(
            username="flow_admin",
            password_hash=hash_password("Flow-Pass-1234"),
            employee_no="E0001",
            real_name="流管理员",
            status=1,
        )
        session.add(user)
        await session.flush()
        session.add(UserRole(user_id=user.id, role_id=super_role.id))
        await session.commit()
        user_id = user.id

    scope = {"request_ip": "127.0.0.1", "user_agent": "pytest"}

    # 登录
    async with factory() as session:
        login = await auth_service.authenticate(
            session, username="flow_admin", password="Flow-Pass-1234", request_scope=scope
        )
    assert login.principal.is_super is True
    assert "archive:purge" in login.principal.permissions

    # 用登录得到的访问令牌走一遍解码，确认载荷正确
    decoded = decode_access_token(login.access_token)
    assert decoded.sub == user_id
    assert decoded.password_version == login.principal.password_version

    # 主体解析
    async with factory() as session:
        principal = await identity_repository.load_principal(
            session, user_id, login.principal.password_version
        )
    assert principal.username == "flow_admin"

    # 刷新：旧刷新令牌应失效，新访问令牌不同
    async with factory() as session:
        refresh = await auth_service.refresh(
            session, refresh_secret=login.refresh_secret, request_scope=scope
        )
    assert refresh.access_token != login.access_token
    async with factory() as session:
        old = await identity_repository.get_valid_refresh_token(
            session, hash_refresh_token(login.refresh_secret)
        )
        assert old is None

    # 改密：旧密码版本失效，访问令牌解码后的密码版本不再匹配
    async with factory() as session:
        await auth_service.change_password(
            session,
            principal=principal,
            old_password="Flow-Pass-1234",
            new_password="Flow-Pass-9999",
        )
    async with factory() as session:
        reloaded = await identity_repository.load_principal(
            session, user_id, login.principal.password_version
        )
        assert reloaded.password_version != login.principal.password_version

    await dispose_engine()


def _create_all(sync_session) -> None:  # noqa: ANN001
    bind = sync_session.bind
    assert bind is not None
    Base.metadata.create_all(bind)
