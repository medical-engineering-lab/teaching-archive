"""系统配置端点测试（Phase 15，api.md §2.14）。"""

from __future__ import annotations

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import ErrorCode
from app.models.enums import DataScope
from app.services import system_config_service
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
)

_NO_PERM = Principal(
    user_id=9,
    username="teacher",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset({"archive:view"}),
    data_scope=DataScope.SELF,
)


# --------------------------------------------------------------------------- #
# 纯函数：值类型校验
# --------------------------------------------------------------------------- #
def test_validate_value_matrix() -> None:
    assert system_config_service.validate_value("int", 100) == 100
    with pytest.raises(Exception):
        system_config_service.validate_value("int", True)  # bool 不是 int
    with pytest.raises(Exception):
        system_config_service.validate_value("int", "100")
    assert system_config_service.validate_value("bool", False) is False
    with pytest.raises(Exception):
        system_config_service.validate_value("bool", 1)
    assert system_config_service.validate_value("string", "x") == "x"
    assert system_config_service.validate_value("array", [".pdf"]) == [".pdf"]
    with pytest.raises(Exception):
        system_config_service.validate_value("array", [1])
    assert system_config_service.validate_value("json", {"a": 1}) == {"a": 1}
    with pytest.raises(Exception):
        system_config_service.validate_value("json", "x")


# --------------------------------------------------------------------------- #
# 端点：权限与未知键
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):  # noqa: ANN201
    def _as(principal: Principal) -> TestClient:
        from app.main import app

        app.dependency_overrides[get_current_principal] = lambda: principal
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    from app.main import app

    app.dependency_overrides.clear()
    client.cookies.clear()


def test_configs_requires_permission(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.get("/api/v1/system/configs")
    assert resp.status_code == 403
    assert resp.json()["code"] == int(ErrorCode.PERMISSION_DENIED)


def test_update_requires_permission(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.put(
        "/api/v1/system/configs/upload.max_file_size",
        json={"value": 1},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == int(ErrorCode.PERMISSION_DENIED)


def test_unknown_key_rejected_before_db(client_as) -> None:
    """未知键（含疑似敏感键）直接 404——密钥/连接串禁止进入配置表（Q24）。"""
    c = client_as(_SUPER)
    resp = c.put(
        "/api/v1/system/configs/jwt.secret",
        json={"value": "leak"},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 404
    resp = c.put(
        "/api/v1/system/configs",
        json={"items": [{"config_key": "database.url", "value": "x"}]},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 404


def test_update_requires_value_field(client_as) -> None:
    c = client_as(_SUPER)
    resp = c.put(
        "/api/v1/system/configs/upload.max_file_size",
        json={},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 400


def test_list_configs_contract(client_as, monkeypatch) -> None:
    async def _fake_list(session):  # noqa: ANN001, ANN202
        return [
            {
                "config_key": "upload.max_file_size",
                "value": 104857600,
                "default_value": 104857600,
                "value_type": "int",
                "config_group": "upload",
                "description": "单文件字节上限",
                "is_public": True,
                "overridden": False,
                "updated_at": None,
            }
        ]

    monkeypatch.setattr(system_config_service, "list_configs", _fake_list)
    c = client_as(_SUPER)
    resp = c.get("/api/v1/system/configs")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert isinstance(data, list)
    assert data[0]["config_key"] == "upload.max_file_size"


def test_batch_update_contract(client_as) -> None:
    # items 为空 → 422（schema 下限），走不到服务层
    c = client_as(_SUPER)
    resp = c.put("/api/v1/system/configs", json={"items": []}, headers=CSRF_HEADERS)
    assert resp.status_code == 422
