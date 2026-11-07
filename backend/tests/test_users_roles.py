"""人员与角色测试：schema、数据范围与授权决策、导入行校验、端点契约。

无需数据库：决策为纯函数；导入行校验用构造的上下文；端点通过覆盖主体与
monkeypatch Service 验证权限、CSRF 与静态路径顺序。
"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.department import Department
from app.models.enums import DataScope, Gender
from app.models.user import Role
from app.repositories import organization_repository, role_repository
from app.schemas.roles import RoleCreate, RoleUpdate
from app.schemas.users import (
    PasswordResetRequest,
    UserCreate,
    UserRead,
    UserUpdate,
)
from app.services import role_service, user_service
from app.services.user_service import IMPORT_HEADERS, ImportContext
from fastapi.testclient import TestClient
from openpyxl import Workbook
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
_COLLEGE = Principal(
    user_id=2,
    username="ca",
    real_name="院管理员",
    college_id=10,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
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


# --------------------------------------------------------------------------- #
# schema
# --------------------------------------------------------------------------- #
def test_user_create_email_and_gender() -> None:
    payload = UserCreate(
        username="u1", employee_no="E1", real_name="张三", password="pass-12345678"
    )
    assert payload.gender is Gender.UNKNOWN
    assert payload.email is None
    with pytest.raises(ValidationError):
        UserCreate(
            username="u1",
            employee_no="E1",
            real_name="张三",
            password="pass-12345678",
            email="not-an-email",
        )


def test_user_create_password_optional() -> None:
    """初始密码可留空：空值由服务层默认为 123456，并仍强制首次登录改密。"""
    payload = UserCreate(username="u2", employee_no="E2", real_name="李四")
    assert payload.password is None


def test_user_update_exclude_unset() -> None:
    assert UserUpdate().model_dump(exclude_unset=True) == {}
    assert UserUpdate(real_name="李四").model_dump(exclude_unset=True) == {"real_name": "李四"}


def test_password_reset_min_length() -> None:
    """schema 只保证非空；真正的最小长度是**配置驱动**的服务校验。

    2026-10-03 修正：旧断言期望 `PasswordResetRequest(new_password="short")` 在 schema 层抛
    ValidationError，但 `new_password` 的约束是 `min_length=1`；长度策略走
    `security.password_min_length`（默认 10）在 `reset_password` / `auth_service` 里校验，
    这样才能被后台配置动态调整。
    """
    with pytest.raises(ValidationError):
        PasswordResetRequest(new_password="")
    assert PasswordResetRequest(new_password="1234567890").new_password == "1234567890"


def test_role_schema() -> None:
    role = RoleCreate(name=" 教务 ", code=" staff ")
    assert role.name == "教务"
    assert role.code == "staff"
    assert RoleUpdate(data_scope=DataScope.COLLEGE).data_scope is DataScope.COLLEGE


# --------------------------------------------------------------------------- #
# 数据范围与授权决策（纯函数）
# --------------------------------------------------------------------------- #
def test_user_scope_filter() -> None:
    assert user_service.user_scope_filter(_SUPER) == {}
    assert user_service.user_scope_filter(_COLLEGE) == {"scope_org_ids": [10]}
    assert user_service.user_scope_filter(_DEPT) == {"scope_org_ids": [20]}
    # Phase 65 起教师**不再持有** `user:view`，故落到 `{"user_id": n}` 只看自己
    # （旧行为：持 user:view + 有教研室 → 按组织过滤，教师能列本教研室成员）。
    assert user_service.user_scope_filter(_TEACHER) == {"user_id": _TEACHER.user_id}


def test_ensure_user_manage_scope() -> None:
    in_college = SimpleNamespace(college_id=10, department_id=20)
    out = SimpleNamespace(college_id=99, department_id=88)
    user_service._ensure_user_manage_scope(_SUPER, out)  # 超管不受限
    user_service._ensure_user_manage_scope(_COLLEGE, in_college)
    with pytest.raises(BusinessError) as exc:
        user_service._ensure_user_manage_scope(_COLLEGE, out)
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)

    in_dept = SimpleNamespace(college_id=10, department_id=20)
    other_dept = SimpleNamespace(college_id=10, department_id=77)
    user_service._ensure_user_manage_scope(_DEPT, in_dept)
    with pytest.raises(BusinessError):
        user_service._ensure_user_manage_scope(_DEPT, other_dept)


def test_check_role_assignment() -> None:
    def _role(code: str) -> SimpleNamespace:
        return SimpleNamespace(code=code)

    user_service._check_role_assignment(_SUPER, [_role("SUPER_ADMIN")])
    user_service._check_role_assignment(_COLLEGE, [_role("COLLEGE_ADMIN")])
    with pytest.raises(BusinessError) as exc:
        user_service._check_role_assignment(_COLLEGE, [_role("SUPER_ADMIN")])
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)

    user_service._check_role_assignment(_DEPT, [_role("TEACHER")])
    with pytest.raises(BusinessError):
        user_service._check_role_assignment(_DEPT, [_role("COLLEGE_ADMIN")])
    # SELF 范围无分配权限
    with pytest.raises(BusinessError):
        user_service._check_role_assignment(_TEACHER, [_role("TEACHER")])


# --------------------------------------------------------------------------- #
# Excel 导入行校验
# --------------------------------------------------------------------------- #
def _import_context() -> ImportContext:
    college = Department(id=1, parent_id=None, type="COLLEGE", name="计算机学院", code="C1")
    room = Department(id=2, parent_id=1, type="ROOM", name="软件教研室", code="R1")
    role = Role(id=3, code="TEACHER", name="教师")
    return ImportContext(
        college_by_code={"C1": college},
        room_by_code={"R1": room},
        role_by_code={"TEACHER": role},
    )


def _row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "工号": "E100",
        "姓名": "张三",
        "用户名": "zhangsan",
        "性别": "男",
        "手机号": "",
        "邮箱": "z@example.com",
        "职称": "",
        "职务": "",
        "学院编码": "C1",
        "教研室编码": "R1",
        "角色编码": "TEACHER",
    }
    base.update(overrides)
    return base


def test_validate_import_row_ok() -> None:
    data, errors = user_service.validate_import_row(2, _row(), _import_context(), set(), set())
    assert errors == []
    assert data is not None
    assert data["college_id"] == 1
    assert data["department_id"] == 2
    assert data["role_ids"] == [3]
    assert data["gender"] == "MALE"


def test_validate_import_row_missing_required() -> None:
    _, errors = user_service.validate_import_row(
        3, _row(工号="", 姓名="", 用户名=""), _import_context(), set(), set()
    )
    fields = {e.field for e in errors}
    assert {"工号", "姓名", "用户名"} <= fields


def test_validate_import_row_duplicates_and_unknown_codes() -> None:
    ctx = _import_context()
    _, dup = user_service.validate_import_row(
        4, _row(), ctx, seen_usernames={"zhangsan"}, seen_employee_nos={"E100"}
    )
    assert {e.field for e in dup} == {"用户名", "工号"}

    _, unknown = user_service.validate_import_row(
        5, _row(学院编码="XXX", 角色编码="NO_SUCH"), ctx, set(), set()
    )
    messages = {e.field for e in unknown}
    assert "学院编码" in messages
    assert "角色编码" in messages


def test_validate_import_row_room_without_college_and_scope() -> None:
    ctx = _import_context()
    _, errs = user_service.validate_import_row(6, _row(学院编码=""), ctx, set(), set())
    assert any(e.field == "学院编码" for e in errs)

    ctx.allowed_college_ids = {9}
    _, scope_errs = user_service.validate_import_row(7, _row(), ctx, set(), set())
    assert any("数据范围" in e.message for e in scope_errs)


def test_parse_import_rows_and_template() -> None:
    template = user_service.build_template()
    assert template[:2] == b"PK"  # xlsx 是 zip 容器

    wb = Workbook()
    ws = wb.active
    ws.append(IMPORT_HEADERS)
    ws.append(["E1", "张三", "zhangsan", "男", "", "", "", "", "C1", "R1", "TEACHER"])
    ws.append([None] * len(IMPORT_HEADERS))  # 空行应被跳过
    buffer = BytesIO()
    wb.save(buffer)
    rows = user_service.parse_import_rows(buffer.getvalue())
    assert len(rows) == 1
    assert rows[0][0] == 2
    assert rows[0][1]["用户名"] == "zhangsan"

    bad = Workbook()
    bad.active.append(["错误表头"])
    bad_buf = BytesIO()
    bad.save(bad_buf)
    with pytest.raises(BusinessError):
        user_service.parse_import_rows(bad_buf.getvalue())


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
def test_user_endpoints_require_auth(client: TestClient) -> None:
    for path in ("/api/v1/users", "/api/v1/roles", "/api/v1/permissions"):
        assert client.get(path).status_code == 401


def test_create_user_requires_csrf(client_as) -> None:
    resp = client_as(_SUPER).post(
        "/api/v1/users",
        json={
            "username": "u1",
            "employee_no": "E1",
            "real_name": "张三",
            "password": "pass-12345678",
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_teacher_cannot_create_user(client_as) -> None:
    resp = client_as(_TEACHER).post(
        "/api/v1/users",
        json={
            "username": "u1",
            "employee_no": "E1",
            "real_name": "张三",
            "password": "pass-12345678",
        },
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_college_admin_cannot_create_role(client_as) -> None:
    resp = client_as(_COLLEGE).post(
        "/api/v1/roles",
        json={"name": "自定义", "code": "CUSTOM"},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_import_template_download(client_as, monkeypatch) -> None:
    """端点契约：返回 xlsx。

    Phase 181 起模板要按「可分配角色 + 组织目录」生成下拉候选，端点会查库。
    这里把三个查询打桩 —— 本测试只想钉住「静态路径不被 /users/{id} 吞掉、返回的是 xlsx」，
    不该因为本机没有 Postgres 而变红。
    """

    async def _roles(session, **kwargs):  # noqa: ANN001, ANN202
        return []

    async def _orgs(session, org_type, **kwargs):  # noqa: ANN001, ANN202
        return []

    async def _assignable(session, principal, roles):  # noqa: ANN001, ANN202
        return None

    monkeypatch.setattr(role_repository, "list_roles", _roles)
    monkeypatch.setattr(organization_repository, "list_scoped", _orgs)
    monkeypatch.setattr(user_service, "assignable_role_ids_for", _assignable)

    resp = client_as(_SUPER).get("/api/v1/users/import/template")
    assert resp.status_code == 200
    assert resp.content[:2] == b"PK"


def test_import_template_denied_for_teacher(client_as) -> None:
    resp = client_as(_TEACHER).get("/api/v1/users/import/template")
    assert resp.status_code == 403


def test_static_export_path_not_shadowed_by_user_id(client_as, monkeypatch) -> None:
    async def _fake_export(  # noqa: ANN001, ANN202
        session, *, principal, keyword, status, college_id, department_id, role_id, today=None
    ):
        return b"PK-fake-xlsx", "人员清单_全校_20261023.xlsx"

    monkeypatch.setattr(user_service, "export_users", _fake_export)
    resp = client_as(_SUPER).get("/api/v1/users/export")
    assert resp.status_code == 200
    assert resp.content == b"PK-fake-xlsx"
    disposition = resp.headers.get("content-disposition", "")
    assert "attachment" in disposition
    # Phase 186：文件名由后端给，且必须是 RFC 5987 的 percent-encode 形式
    assert "filename*=UTF-8''" in disposition


def test_permissions_catalog(client_as, monkeypatch) -> None:
    async def _fake_list(session, *, module):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(role_service, "list_permissions", _fake_list)
    resp = client_as(_SUPER).get("/api/v1/permissions")
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


def test_department_admin_can_assign_teacher_role(client_as, monkeypatch) -> None:
    async def _fake_set_roles(session, *, principal, user_id, payload, meta):  # noqa: ANN001, ANN202
        return UserRead(
            id=user_id,
            username="u1",
            employee_no="E1",
            real_name="张三",
            gender=Gender.UNKNOWN,
            status=1,
            roles=[],
        )

    monkeypatch.setattr(user_service, "set_roles", _fake_set_roles)
    resp = client_as(_DEPT).put(
        "/api/v1/users/8/roles",
        json={"role_ids": [3]},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["id"] == 8


def test_department_admin_can_export_user(client_as, monkeypatch) -> None:
    """Phase 186：教研管理员补了 `user:export`（以前点按钮必然 403）。"""
    calls: dict[str, object] = {}

    async def _fake_export(  # noqa: ANN001, ANN202
        session, *, principal, keyword, status, college_id, department_id, role_id, today=None
    ):
        calls["principal"] = principal
        calls["department_id"] = department_id
        return b"PK-fake-xlsx", "人员清单_软件教研室_20261023.xlsx"

    monkeypatch.setattr(user_service, "export_users", _fake_export)
    resp = client_as(_DEPT).get("/api/v1/users/export", params={"department_id": 20})
    assert resp.status_code == 200
    assert calls["department_id"] == 20
    disposition = resp.headers.get("content-disposition", "")
    # 文件名带范围标签（中文 percent-encode 后不出现原文，这里只校验结构与 ASCII 部分）
    assert "filename*=UTF-8''" in disposition and ".xlsx" in disposition


def test_teacher_still_cannot_export_user(client_as) -> None:
    """教师连 `user:view` 都没有，导出必须继续 403。"""
    resp = client_as(_TEACHER).get("/api/v1/users/export")
    assert resp.status_code == 403
