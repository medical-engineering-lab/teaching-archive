"""档案栏目测试：schema、循环检测与年度要求解析、端点契约。

无需数据库：循环检测与解析优先级为纯函数；端点通过覆盖主体与 monkeypatch Service
验证权限、CSRF 与静态路径顺序。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.models.enums import DataScope, RequirementScopeType
from app.schemas.categories import (
    AnnualRequirementUpsert,
    CategoryCreate,
    CategoryRead,
    ResponsibleItem,
    ResponsibleUpdate,
)
from app.services import category_service
from fastapi.testclient import TestClient
from pydantic import ValidationError

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}
CSRF_COOKIES = {"tams_csrf": "csrf-abc"}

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
_DEPT = Principal(
    user_id=3,
    username="da",
    real_name="室管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)
_TEACHER = Principal(
    user_id=4,
    username="t",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)


@pytest.fixture
def client_as(client: TestClient):
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        return client

    yield _as
    app.dependency_overrides.clear()


def _sample_read(**overrides) -> CategoryRead:
    base = {
        "id": 100,
        "parent_id": None,
        "name": "教务栏目",
        "code": "JW",
        "description": None,
        "level": 1,
        "required": True,
        "annual_required": False,
        "allowed_extensions": None,
        "status": 1,
        "sort_order": 0,
    }
    base.update(overrides)
    return CategoryRead(**base)


# --------------------------------------------------------------------------- #
# schema
# --------------------------------------------------------------------------- #
def test_category_create_normalizes_extensions() -> None:
    payload = CategoryCreate(name=" 教务栏目 ", code=" JW ", allowed_extensions=["PDF", ".doc", "doc"])
    assert payload.name == "教务栏目"
    assert payload.code == "JW"
    assert payload.allowed_extensions == [".pdf", ".doc"]


def test_responsible_item_range_validation() -> None:
    with pytest.raises(ValidationError):
        ResponsibleItem(
            user_id=1,
            start_date=dt.date(2026, 1, 1),
            end_date=dt.date(2025, 1, 1),
        )


def test_annual_requirement_upsert_defaults() -> None:
    payload = AnnualRequirementUpsert(scope_type=RequirementScopeType.GLOBAL)
    assert payload.required is True
    assert payload.required_count == 1
    assert payload.required_count_mode.value == "FIXED"


def test_responsible_update_payload() -> None:
    payload = ResponsibleUpdate(responsibles=[ResponsibleItem(user_id=9, is_primary=True)])
    assert payload.responsibles[0].is_primary is True


# --------------------------------------------------------------------------- #
# 纯函数：循环检测与年度要求解析
# --------------------------------------------------------------------------- #
def test_compute_descendants() -> None:
    pairs = [(1, None), (2, 1), (3, 1), (4, 2), (5, 4)]
    assert category_service.compute_descendants(2, pairs) == {4, 5}
    assert category_service.compute_descendants(1, pairs) == {2, 3, 4, 5}
    assert category_service.compute_descendants(5, pairs) == set()


def test_resolve_requirement_priority() -> None:
    def _req(scope: str, college: int | None, dept: int | None) -> SimpleNamespace:
        return SimpleNamespace(scope_type=scope, college_id=college, department_id=dept)

    global_req = _req("GLOBAL", None, None)
    college_req = _req("COLLEGE", 10, None)
    dept_req = _req("DEPARTMENT", 10, 20)

    # 全部存在：优先 DEPARTMENT
    resolved = category_service.resolve_requirement(
        [global_req, college_req, dept_req], college_id=10, department_id=20
    )
    assert resolved is dept_req
    # 无教研室要求：退到 COLLEGE
    assert (
        category_service.resolve_requirement([global_req, college_req], college_id=10, department_id=20)
        is college_req
    )
    # 仅全局
    assert category_service.resolve_requirement([global_req], college_id=10, department_id=20) is global_req
    # 都不匹配
    assert category_service.resolve_requirement([college_req, dept_req], college_id=99, department_id=None) is None


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
def test_category_endpoints_require_auth(client: TestClient) -> None:
    assert client.get("/api/v1/archive-categories").status_code == 401
    assert client.get("/api/v1/archive-categories/tree").status_code == 401


def test_create_category_requires_csrf(client_as) -> None:
    resp = client_as(_SUPER).post(
        "/api/v1/archive-categories",
        json={"name": "教务栏目", "code": "JW"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_teacher_cannot_create_category(client_as) -> None:
    resp = client_as(_TEACHER).post(
        "/api/v1/archive-categories",
        json={"name": "教务栏目", "code": "JW"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_department_admin_cannot_move_category(client_as) -> None:
    resp = client_as(_DEPT).patch(
        "/api/v1/archive-categories/5/move",
        json={"parent_id": None},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_create_category_success(client_as, monkeypatch) -> None:
    async def _fake_create(session, *, principal, payload, meta):  # noqa: ANN001, ANN202
        return _sample_read(id=101, name=payload.name, code=payload.code)

    monkeypatch.setattr(category_service, "create_category", _fake_create)
    resp = client_as(_SUPER).post(
        "/api/v1/archive-categories",
        json={"name": "教务栏目", "code": "JW"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["id"] == 101


def test_tree_static_path_not_shadowed(client_as, monkeypatch) -> None:
    async def _fake_tree(session):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(category_service, "build_tree", _fake_tree)
    resp = client_as(_SUPER).get("/api/v1/archive-categories/tree")
    assert resp.status_code == 200
    assert resp.json()["data"] == []


def test_upsert_annual_requirement_success(client_as, monkeypatch) -> None:
    async def _fake_upsert(session, *, principal, category_id, year, payload, meta):  # noqa: ANN001, ANN202
        from app.schemas.categories import AnnualRequirementRead

        return AnnualRequirementRead(
            id=1,
            category_id=category_id,
            year=year,
            scope_type=payload.scope_type,
            college_id=payload.college_id,
            department_id=payload.department_id,
            required=True,
            required_count_mode=payload.required_count_mode,
            required_count=payload.required_count,
            deadline=None,
            allowed_extensions=None,
            status=1,
        )

    monkeypatch.setattr(category_service, "upsert_requirement", _fake_upsert)
    resp = client_as(_SUPER).put(
        "/api/v1/archive-categories/3/annual-requirements/2026",
        json={"scope_type": "GLOBAL"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["year"] == 2026


# --------------------------------------------------------------------------- #
# 方案 C 完整版：栏目填报周期
# --------------------------------------------------------------------------- #
def test_category_form_frequency_validation() -> None:
    """form_frequency 只接受 5 个枚举值，缺省 annual。"""
    from pydantic import ValidationError

    from app.schemas.categories import CategoryCreate, CategoryRead, CategoryUpdate

    assert CategoryCreate(name="x", code="c1").form_frequency == "annual"
    assert (
        CategoryCreate(name="x", code="c1", form_frequency="semester").form_frequency
        == "semester"
    )
    assert CategoryUpdate(form_frequency="on_change").form_frequency == "on_change"
    assert CategoryUpdate().form_frequency is None
    assert CategoryRead.model_fields["form_frequency"].default == "annual"
    with pytest.raises(ValidationError):
        CategoryCreate(name="x", code="c1", form_frequency="weekly")
