"""上传策略端点测试（Phase 116-(b)：`GET /uploads/policy`，登录即可读）。

覆盖两件事：
1. **取值口径**（服务层，假会话）—— 三个入口各自读**它们真正使用**的那份判据：
   `material` / `attachment` = 全局白名单 + 50MB（代码常量）；
   `amend` = 全局白名单 + 全局 `upload.max_file_size`（缺行回退 `settings.MAX_FILE_SIZE`）。
2. **权限口径 = 登录即可读** —— 无 `system:config` 的普通教师也能读（形态同
   `GET /system/password-policy`）；但**匿名不可读**。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_session
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, DEFAULT_EXTENSIONS
from app.core.config import get_settings
from app.core.errors import ErrorCode
from app.models.enums import DataScope
from app.services import form_attachment_service, upload_policy_service

_CSRF = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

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

# 普通教师：**没有** `system:config` —— 本端点必须照样可读
_TEACHER = Principal(
    user_id=9,
    username="teacher",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset({"archive:view", "archive:create"}),
    data_scope=DataScope.SELF,
)

_ALLOWED_KEY = "upload.allowed_extensions"
_MAX_SIZE_KEY = "upload.max_file_size"


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:  # noqa: ANN401 - 与 sqlalchemy Result.all 同形
        return self._rows


class _FakeSession:
    """假会话：`scalar` 供 `get_effective`（单键），`execute(...).all()` 供 `get_many`。"""

    def __init__(self, *, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    async def scalar(self, _stmt: Any) -> Any:  # noqa: ANN401
        return self._scalar

    async def execute(self, _stmt: Any) -> _FakeResult:  # noqa: ANN401
        return _FakeResult(self._rows)


def _config_row(key: str, value: Any) -> tuple[str, dict[str, Any]]:  # noqa: ANN401
    """`get_many` 走 `execute` → 行形态是 `(config_key, {"value": …})` 二元组。"""
    return key, {"value": value}


def _scalar_row(value: Any) -> dict[str, Any]:  # noqa: ANN401
    """`get_effective` 走 `scalar` → 直接是 `config_value` 列本身（`{"value": …}`），**不是**二元组。"""
    return {"value": value}


# --------------------------------------------------------------------------- #
# 1. 服务层：三入口取值口径
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_material_and_attachment_use_global_extensions_and_20mb() -> None:
    """缺行 → 回退种子默认（13 项）；上限恒为 `MAX_ATTACHMENT_BYTES`（50MB，代码常量）。"""
    for entry in (
        upload_policy_service.ENTRY_MATERIAL,
        upload_policy_service.ENTRY_ATTACHMENT,
    ):
        allowed, max_bytes = await upload_policy_service.policy_for(
            _FakeSession(), entry
        )
        assert allowed == sorted(DEFAULT_EXTENSIONS), entry
        assert len(allowed) == 13, entry
        assert (
            max_bytes
            == form_attachment_service.MAX_ATTACHMENT_BYTES
            == 50 * 1024 * 1024
        )


@pytest.mark.asyncio
async def test_material_reads_library_value_and_normalizes() -> None:
    """库值生效（不是编译期常量）；`pdf` / `.PNG` 被规范化为小写带点并排序。"""
    session = _FakeSession(scalar=_scalar_row(["pdf", ".PNG", ".GIF"]))
    allowed, max_bytes = await upload_policy_service.policy_for(
        session, upload_policy_service.ENTRY_MATERIAL
    )
    assert allowed == [".gif", ".pdf", ".png"]
    assert max_bytes == 50 * 1024 * 1024


@pytest.mark.asyncio
async def test_amend_uses_global_max_file_size() -> None:
    """`amend` 跟随**全局** `upload.max_file_size`（与 `request_amend` 同口径）。"""
    session = _FakeSession(
        rows=[
            _config_row(_ALLOWED_KEY, [".pdf", ".docx"]),
            _config_row(_MAX_SIZE_KEY, 5 * 1024 * 1024),
        ]
    )
    allowed, max_bytes = await upload_policy_service.policy_for(
        session, upload_policy_service.ENTRY_AMEND
    )
    assert allowed == [".docx", ".pdf"]
    assert max_bytes == 5 * 1024 * 1024
    # 与材料入口不同源：`amend` **不**受 50MB 代码常量约束（线上实值 100MB）
    assert max_bytes != form_attachment_service.MAX_ATTACHMENT_BYTES


@pytest.mark.asyncio
async def test_amend_missing_or_invalid_falls_back() -> None:
    """缺行 / 非法值（0）→ 白名单回退 13 项、上限回退 `settings.MAX_FILE_SIZE`。"""
    for session in (
        _FakeSession(rows=[]),
        _FakeSession(rows=[_config_row(_MAX_SIZE_KEY, 0)]),
    ):
        allowed, max_bytes = await upload_policy_service.policy_for(
            session, upload_policy_service.ENTRY_AMEND
        )
        assert allowed == sorted(DEFAULT_EXTENSIONS)
        assert max_bytes == get_settings().MAX_FILE_SIZE


@pytest.mark.asyncio
async def test_entry_is_case_and_space_tolerant() -> None:
    allowed, max_bytes = await upload_policy_service.policy_for(
        _FakeSession(), " MATERIAL "
    )
    assert allowed == sorted(DEFAULT_EXTENSIONS)
    assert max_bytes == 50 * 1024 * 1024


@pytest.mark.asyncio
async def test_unknown_entry_rejected() -> None:
    with pytest.raises(Exception) as exc:
        await upload_policy_service.policy_for(_FakeSession(), "bogus")
    assert getattr(exc.value, "status_code", None) == 400
    assert getattr(exc.value, "code", None) == int(ErrorCode.INVALID_PARAMETER)


# --------------------------------------------------------------------------- #
# 2. 端点：登录即可读（但匿名不可读）
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):  # noqa: ANN201
    """按指定 Principal 取用 `client`，并把 `get_session` 换成假会话（本机无库）。"""

    def _as(principal: Principal, *, session: _FakeSession | None = None) -> TestClient:
        from app.main import app

        fake = session if session is not None else _FakeSession()
        app.dependency_overrides[get_current_principal] = lambda: principal
        app.dependency_overrides[get_session] = lambda: fake
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    from app.main import app

    app.dependency_overrides.clear()
    client.cookies.clear()


def test_teacher_without_system_config_can_read(client_as) -> None:
    """**登录即可读**：普通教师（无 `system:config`）拿到 200 —— 不是漏开权限。"""
    assert "system:config" not in _TEACHER.permissions
    resp = client_as(_TEACHER).get(
        "/api/v1/uploads/policy", params={"entry": "material"}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert set(data) == {"allowed_extensions", "max_bytes"}
    assert data["allowed_extensions"] == sorted(DEFAULT_EXTENSIONS)
    assert data["max_bytes"] == 50 * 1024 * 1024


def test_super_admin_same_payload(client_as) -> None:
    resp = client_as(_SUPER).get(
        "/api/v1/uploads/policy", params={"entry": "attachment"}
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["allowed_extensions"] == sorted(DEFAULT_EXTENSIONS)


def test_amend_entry_payload_follows_config(client_as) -> None:
    session = _FakeSession(
        rows=[
            _config_row(_ALLOWED_KEY, [".pdf"]),
            _config_row(_MAX_SIZE_KEY, 7 * 1024 * 1024),
        ]
    )
    resp = client_as(_TEACHER, session=session).get(
        "/api/v1/uploads/policy", params={"entry": "amend"}
    )
    assert resp.status_code == 200
    assert resp.json()["data"] == {
        "allowed_extensions": [".pdf"],
        "max_bytes": 7 * 1024 * 1024,
    }


def test_unknown_entry_is_400_not_422(client_as) -> None:
    """走仓内统一错误信封（400 + `INVALID_PARAMETER`），不是 FastAPI 的 422。"""
    resp = client_as(_TEACHER).get("/api/v1/uploads/policy", params={"entry": "bogus"})
    assert resp.status_code == 400
    assert resp.json()["code"] == int(ErrorCode.INVALID_PARAMETER)


def test_missing_entry_rejected(client_as) -> None:
    """`entry` 必填（Query(...)）→ 422，且**不**落到「未知入口」。"""
    resp = client_as(_TEACHER).get("/api/v1/uploads/policy")
    assert resp.status_code == 422


def test_anonymous_cannot_read(client: TestClient) -> None:
    """登录即可读 ≠ 匿名可读。"""
    resp = client.get("/api/v1/uploads/policy", params={"entry": "material"})
    assert resp.status_code == 401
