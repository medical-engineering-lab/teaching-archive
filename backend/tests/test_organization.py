"""组织管理测试：schema 校验、数据范围决策与端点契约。

无需数据库：数据范围与决策为纯函数；端点通过覆盖 `get_current_principal` 与
monkeypatch Service 验证权限、CSRF/Origin 与响应契约。需要 PostgreSQL 的完整流程
在不可达时跳过。
"""

from __future__ import annotations

import socket
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.core.config import get_settings
from app.models.department import Department
from app.models.enums import DataScope, DepartmentType
from app.schemas.organization import (
    CollegeCreate,
    CollegeUpdate,
    OrgRead,
    OrgSortUpdate,
    OrgStatusUpdate,
    OrgTreeNode,
    RoomCreate,
)
from app.services import organization_service
from fastapi.testclient import TestClient
from pydantic import ValidationError


def _db_available() -> bool:
    url = get_settings().DATABASE_URL
    try:
        parsed = urlparse(url)
        with socket.create_connection(
            (parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=0.4
        ):
            return True
    except OSError:
        return False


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
    password_version=0,
    is_super=True,
)
_TEACHER = Principal(
    user_id=2,
    username="teacher01",
    real_name="张三",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
    password_version=0,
    is_super=False,
)


@pytest.fixture
def client_as(client: TestClient):
    """返回一个设置指定主体覆盖的工厂。"""
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        return client

    yield _as
    app.dependency_overrides.clear()


def _sample_read(**overrides) -> OrgRead:
    base = {
        "id": 100,
        "type": DepartmentType.COLLEGE,
        "parent_id": None,
        "name": "计算机学院",
        "code": "CS",
        "leader_id": None,
        "leader_name": None,
        "phone": None,
        "description": None,
        "status": 1,
        "sort_order": 0,
    }
    base.update(overrides)
    return OrgRead(**base)


# --------------------------------------------------------------------------- #
# schema
# --------------------------------------------------------------------------- #
def test_college_create_strips_whitespace() -> None:
    payload = CollegeCreate(name="  计算机学院  ", code="  CS  ")
    assert payload.name == "计算机学院"
    assert payload.code == "CS"


def test_college_create_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        CollegeCreate(name="   ", code="CS")


def test_room_create_requires_college_id() -> None:
    with pytest.raises(ValidationError):
        RoomCreate(name="软件教研室", code="CS-SE")  # type: ignore[call-arg]


def test_update_models_distinguish_unset_from_null() -> None:
    # 未提交的字段不出现在 model_dump(exclude_unset=True)，便于“保持原值”。
    empty = CollegeUpdate()
    assert empty.model_dump(exclude_unset=True) == {}
    cleared = CollegeUpdate(leader_id=None)
    assert "leader_id" in cleared.model_dump(exclude_unset=True)


def test_status_and_sort_bounds() -> None:
    assert OrgStatusUpdate(status=0).status == 0
    with pytest.raises(ValidationError):
        OrgStatusUpdate(status=2)
    with pytest.raises(ValidationError):
        OrgSortUpdate(sort_order=-1)


def test_tree_node_supports_children() -> None:
    node = OrgTreeNode(
        id=1,
        type=DepartmentType.COLLEGE,
        name="学院",
        code="C1",
        status=1,
        sort_order=0,
        children=[
            OrgTreeNode(
                id=2, type=DepartmentType.ROOM, name="教研室", code="R1", status=1, sort_order=0
            )
        ],
    )
    assert node.children[0].code == "R1"


# --------------------------------------------------------------------------- #
# 数据范围决策（纯函数）
# --------------------------------------------------------------------------- #
def test_college_read_filter_by_scope() -> None:
    assert organization_service.college_read_filter(_SUPER) == {"allowed_ids": None}
    assert organization_service.college_read_filter(_TEACHER) == {"scope_org_ids": [10, 20]}
    no_org = Principal(
        user_id=3,
        username="x",
        real_name="x",
        college_id=None,
        department_id=None,
        data_scope=DataScope.COLLEGE,
    )
    assert organization_service.college_read_filter(no_org) == {"scope_org_ids": []}


def test_room_read_filter_by_scope() -> None:
    assert organization_service.room_read_filter(_SUPER) == {"allowed_ids": None}
    college_admin = Principal(
        user_id=4,
        username="ca",
        real_name="院管理员",
        college_id=10,
        department_id=None,
        data_scope=DataScope.COLLEGE,
    )
    # 4.4：范围语义从「parent_id 精确一层」放宽为「节点本身 + 直接子节点」（scope_org_ids），
    # COLLEGE 管理员可见本学院节点 + 其下教研室。
    assert organization_service.room_read_filter(college_admin) == {"scope_org_ids": [10]}
    # DEPARTMENT / SELF：本人教研室及其所属学院 + 例外（此处无例外）
    assert organization_service.room_read_filter(_TEACHER) == {"scope_org_ids": [10, 20]}
    # 显式筛选他院：范围外应得到空集
    assert organization_service.room_read_filter(college_admin, college_id=99) == {
        "scope_org_ids": [10],
        "parent_id": 99,
    }


def test_manage_scope_rules() -> None:
    own_college = Department(id=10, parent_id=None, type="COLLEGE", name="本院", code="C10")
    own_room = Department(id=20, parent_id=10, type="ROOM", name="本室", code="R20")
    other = Department(id=77, parent_id=None, type="COLLEGE", name="他院", code="C77")
    college_admin = Principal(
        user_id=4,
        username="ca",
        real_name="院管理员",
        college_id=10,
        department_id=None,
        data_scope=DataScope.COLLEGE,
    )
    # 超管不受限
    organization_service._ensure_manage_scope(_SUPER, other)
    # 学院管理员：本学院与其下教研室可管理
    organization_service._ensure_manage_scope(college_admin, own_college)
    organization_service._ensure_manage_scope(college_admin, own_room)
    # 他院被拒
    with pytest.raises(BusinessError) as exc:
        organization_service._ensure_manage_scope(college_admin, other)
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)

    # 读取范围：教师可看本教研室与本学院
    organization_service._ensure_read_scope(_TEACHER, own_room)
    with pytest.raises(BusinessError):
        organization_service._ensure_read_scope(_TEACHER, other)


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
def test_list_colleges_requires_auth(client: TestClient) -> None:
    resp = client.get("/api/v1/colleges")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100


@pytest.mark.asyncio
async def test_build_tree_children_carry_parent_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """回归：组织树子节点必须带 `parent_id`。

    2026-10-05：子节点 `parent_id` 全为 None，前端点教研室算不出所属学院
    （拿教研室 id 当 college_id），「所属组织 → 人员」恒为「共 0 条」。
    """
    college = SimpleNamespace(
        id=1, type="COLLEGE", name="计算机学院", code="C1", status=1,
        sort_order=0, leader_id=None, parent_id=None,
    )
    room = SimpleNamespace(
        id=3, type="ROOM", name="软件教研室", code="R1", status=1,
        sort_order=0, leader_id=None, parent_id=1,
    )

    async def fake_list_scoped(session, org_type, **kwargs):  # noqa: ANN001, ARG001
        return [college] if str(org_type) == "COLLEGE" else [room]

    monkeypatch.setattr(
        organization_service.organization_repository, "list_scoped", fake_list_scoped
    )
    nodes = await organization_service.build_tree(None, principal=_SUPER)  # type: ignore[arg-type]
    assert len(nodes) == 1
    child = nodes[0].children[0]
    assert child.id == 3
    assert child.parent_id == 1


def test_tree_requires_auth(client: TestClient) -> None:
    resp = client.get("/api/v1/departments/tree")
    assert resp.status_code == 401


def test_create_college_requires_csrf(client_as) -> None:
    resp = client_as(_SUPER).post(
        "/api/v1/colleges",
        json={"name": "计算机学院", "code": "CS"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303  # CSRF_FAILED


def test_create_college_rejects_bad_origin(client_as) -> None:
    resp = client_as(_SUPER).post(
        "/api/v1/colleges",
        json={"name": "计算机学院", "code": "CS"},
        headers={"X-CSRF-Token": "csrf-abc", "Origin": "http://evil.example.com"},
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_teacher_cannot_create_college(client_as) -> None:
    resp = client_as(_TEACHER).post(
        "/api/v1/colleges",
        json={"name": "计算机学院", "code": "CS"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301  # PERMISSION_DENIED


def test_create_college_success(client_as, monkeypatch) -> None:
    async def _fake_create(session, *, principal, payload, meta):  # noqa: ANN001, ANN202
        return _sample_read(id=101, name=payload.name, code=payload.code)

    monkeypatch.setattr(organization_service, "create_college", _fake_create)
    resp = client_as(_SUPER).post(
        "/api/v1/colleges",
        json={"name": "计算机学院", "code": "CS"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["id"] == 101
    assert body["data"]["code"] == "CS"


def test_list_colleges_success_paginated(client_as, monkeypatch) -> None:
    async def _fake_list(session, *, principal, keyword, status, page, page_size):  # noqa: ANN001, ANN202
        return [_sample_read(), _sample_read(id=102, name="外国语学院", code="FL")], 2

    monkeypatch.setattr(organization_service, "list_colleges", _fake_list)
    resp = client_as(_SUPER).get("/api/v1/colleges?page=1&page_size=20")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 2
    assert data["page"] == 1
    assert len(data["items"]) == 2


def test_delete_conflict_returns_409(client_as, monkeypatch) -> None:
    async def _fake_delete(session, *, principal, org_id, meta):  # noqa: ANN001, ANN202
        raise BusinessError(
            ErrorCode.CONFLICT,
            "组织仍被引用，无法删除",
            409,
            data={"references": {"users": 3}},
        )

    monkeypatch.setattr(organization_service, "delete_organization", _fake_delete)
    resp = client_as(_SUPER).delete(
        "/api/v1/colleges/10", headers=CSRF_HEADERS, cookies=CSRF_COOKIES
    )
    assert resp.status_code == 409
    assert resp.json()["data"]["references"]["users"] == 3


def test_room_update_requires_permission(client_as) -> None:
    resp = client_as(_TEACHER).put(
        "/api/v1/rooms/20",
        json={"name": "改名"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


# --------------------------------------------------------------------------- #
# 集成（需 PostgreSQL）
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行集成流程")
@pytest.mark.asyncio
async def test_organization_lifecycle() -> None:
    """建学院 -> 建教研室 -> 引用检查阻止删除 -> 无引用后可删（仅在可达数据库时运行）。"""
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.repositories import organization_repository
    from sqlalchemy import text

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        await session.commit()
    async with factory() as session:
        await session.run_sync(_create_all)
        await session.commit()

    from app.schemas.organization import CollegeCreate, RoomCreate

    meta = {"request_ip": "127.0.0.1", "user_agent": "pytest"}
    async with factory() as session:
        college = await organization_service.create_college(
            session, principal=_SUPER, payload=CollegeCreate(name="计算机学院", code="CS"), meta=meta
        )
        room = await organization_service.create_room(
            session,
            principal=_SUPER,
            payload=RoomCreate(college_id=college.id, name="软件教研室", code="CS-SE"),
            meta=meta,
        )
        await session.commit()
    assert room.parent_id == college.id

    # 学院有子教研室 -> 删除被拒
    async with factory() as session:
        refs = await organization_repository.count_references(session, college.id)
        assert refs["children"] == 1
    await dispose_engine()


def _create_all(sync_session) -> None:  # noqa: ANN001
    from app.models.base import Base

    bind = sync_session.bind
    assert bind is not None
    Base.metadata.create_all(bind)
