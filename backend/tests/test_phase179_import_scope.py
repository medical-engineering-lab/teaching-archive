"""Phase 179：导入越权修复 + 模板按角色拆分 + 默认值填充。

覆盖三块：
1. **P0 越权**：教研管理员的 11 列模板里写 `COLLEGE_ADMIN` / `SUPER_ADMIN` 必须是**行级错误**；
2. **模板拆分**：教研 3 列、学院/超管 11 列、旧 11 列模板继续可用；
3. **默认值**：教研导入自动落本人学院 + 本人教研室 + TEACHER，其余角色行为不变。

无需数据库：角色可分配性用打桩的 `permissions_for_role`，导入上下文手搓。
"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.department import Department
from app.models.enums import DataScope
from app.models.user import Role
from app.services import user_service
from app.services.user_service import (
    IMPORT_HEADERS,
    SLIM_IMPORT_HEADERS,
    ImportContext,
    ImportLayout,
)
from openpyxl import Workbook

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


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _org() -> tuple[Department, Department, Department, Department]:
    """两个学院各带一个教研室，用来验「别的学院 / 别的教研室」被拒。"""
    college = Department(id=10, parent_id=None, type="COLLEGE", name="计算机学院", code="C1")
    room = Department(id=20, parent_id=10, type="ROOM", name="软件教研室", code="R1")
    other_college = Department(id=11, parent_id=None, type="COLLEGE", name="外语学院", code="C2")
    other_room = Department(id=21, parent_id=11, type="ROOM", name="英语教研室", code="R2")
    return college, room, other_college, other_room


def _roles() -> dict[str, Role]:
    return {
        "TEACHER": Role(id=3, code="TEACHER", name="教师"),
        "COLLEGE_ADMIN": Role(id=8, code="COLLEGE_ADMIN", name="学院管理员"),
        "SUPER_ADMIN": Role(id=9, code="SUPER_ADMIN", name="超级管理员"),
        "AUDITOR": Role(id=30, code="AUDITOR", name="自定义审计员"),
    }


def _ctx(
    *,
    assignable: set[int] | None = None,
    defaults: bool = False,
    allowed_colleges: set[int] | None = None,
    allowed_departments: set[int] | None = None,
) -> ImportContext:
    college, room, other_college, other_room = _org()
    ctx = ImportContext(
        college_by_code={college.code: college, other_college.code: other_college},
        room_by_code={room.code: room, other_room.code: other_room},
        role_by_code=_roles(),
        allowed_college_ids=allowed_colleges,
        allowed_department_ids=allowed_departments,
        assignable_role_ids=assignable,
    )
    if defaults:
        ctx.default_college_id = 10
        ctx.default_department_id = 20
        ctx.default_role_ids = [3]
    return ctx


def _full_row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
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


def _slim_row(**overrides: Any) -> dict[str, Any]:
    """精简模板的行 —— 归一化成 11 键，其余为 None。"""
    values: dict[str, Any] = {name: None for name in IMPORT_HEADERS}
    values.update({"工号": "E200", "姓名": "李四", "用户名": "lisi"})
    values.update(overrides)
    return values


def _workbook(headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _fields(errors: list[Any]) -> set[str]:
    return {e.field for e in errors if e.field}


# --------------------------------------------------------------------------- #
# 1. 模板拆分（§3.1）
# --------------------------------------------------------------------------- #
def test_template_without_principal_stays_full_layout() -> None:
    """老调用 `build_template()` 必须仍是 11 列 —— 既有无参调用方与既有测试都靠它。"""
    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(user_service.build_template()), read_only=True)
    header = [c for c in next(wb.active.iter_rows(values_only=True)) if c is not None]
    assert header == IMPORT_HEADERS


def test_template_for_department_admin_is_slim() -> None:
    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(user_service.build_template(_DEPT)), read_only=True)
    ws = wb.active
    header = [c for c in next(ws.iter_rows(values_only=True)) if c is not None]
    assert header == SLIM_IMPORT_HEADERS

    guide = list(wb["填写说明"].iter_rows(values_only=True))
    text = " ".join(str(cell) for row in guide for cell in row if cell is not None)
    assert "自动落在本人所属学院与教研室" in text
    assert "教师" in text
    # 精简模板不该再教用户填组织编码 / 角色编码
    assert "学院编码" not in text
    assert "角色编码" not in text


@pytest.mark.parametrize("principal", [_COLLEGE, _SUPER])
def test_template_for_other_roles_uses_org_aware_layout(principal: Principal) -> None:
    """Phase 181 变更（**预期失效改写**）：学院 / 超管从 11 列换成 5 列「可读名称」模板。

    组织与角色并没有丢：11 列模板本身仍保留在 `IMPORT_HEADERS` 里继续可用，
    只是学院 / 超管下载到的默认模板改成了「归属 / 角色」两列 + 下拉。
    """
    from openpyxl import load_workbook

    from app.services.user_service import ORG_IMPORT_HEADERS

    wb = load_workbook(BytesIO(user_service.build_template(principal)), read_only=True)
    header = [c for c in next(wb.active.iter_rows(values_only=True)) if c is not None]
    assert header == ORG_IMPORT_HEADERS


# --------------------------------------------------------------------------- #
# 2. 解析器两种表头（§3.2）
# --------------------------------------------------------------------------- #
def test_parse_import_sheet_accepts_slim_and_normalizes() -> None:
    content = _workbook(SLIM_IMPORT_HEADERS, [["E200", "李四", "lisi"]])
    layout, rows = user_service.parse_import_sheet(content)
    assert layout is ImportLayout.SLIM
    assert len(rows) == 1
    row_no, values = rows[0]
    assert row_no == 2
    assert values["用户名"] == "lisi"
    # 归一化：11 个键齐全，缺的列为 None（于是 validate_import_row 不用改一行）
    assert set(values) == set(IMPORT_HEADERS)
    assert values["手机号"] is None
    assert values["角色编码"] is None


def test_parse_import_sheet_accepts_full_and_wrapper_compatible() -> None:
    content = _workbook(IMPORT_HEADERS, [["E1", "张三", "zs", "男", "", "", "", "", "C1", "R1", "TEACHER"]])
    layout, rows = user_service.parse_import_sheet(content)
    assert layout is ImportLayout.FULL
    assert rows[0][1]["学院编码"] == "C1"
    # 薄包装：既有调用方拿到的东西与改前一致
    assert user_service.parse_import_rows(content) == rows


def test_parse_import_sheet_rejects_unknown_header() -> None:
    with pytest.raises(BusinessError) as exc:
        user_service.parse_import_sheet(_workbook(["乱写"], [["x"]]))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "表头不匹配" in exc.value.message


def test_parse_import_sheet_skips_blank_rows() -> None:
    content = _workbook(SLIM_IMPORT_HEADERS, [["E1", "甲", "a"], [None, None, None], ["E2", "乙", "b"]])
    _, rows = user_service.parse_import_sheet(content)
    assert [r[1]["用户名"] for r in rows] == ["a", "b"]


# --------------------------------------------------------------------------- #
# 3. 默认值填充（§3.5）
# --------------------------------------------------------------------------- #
def test_slim_row_gets_dept_defaults() -> None:
    data, errors = user_service.validate_import_row(
        2, _slim_row(), _ctx(defaults=True, assignable={3}), set(), set()
    )
    assert errors == []
    assert data is not None
    assert data["college_id"] == 10
    assert data["department_id"] == 20
    assert data["role_ids"] == [3]
    assert data["gender"] == "UNKNOWN"
    assert data["phone"] is None
    assert data["email"] is None
    assert data["title"] is None
    assert data["position"] is None


def test_full_row_with_empty_org_and_role_gets_dept_defaults() -> None:
    """旧 11 列模板留空组织 / 角色时，教研管理员也一样补成本院本室 TEACHER。"""
    row = _full_row(学院编码="", 教研室编码="", 角色编码="")
    data, errors = user_service.validate_import_row(
        2, row, _ctx(defaults=True, assignable={3}), set(), set()
    )
    assert errors == []
    assert data is not None
    assert (data["college_id"], data["department_id"], data["role_ids"]) == (10, 20, [3])


def test_dept_default_does_not_bypass_uniqueness() -> None:
    ctx = _ctx(defaults=True, assignable={3})
    ctx.existing_employee_nos = {"E200"}
    ctx.existing_usernames = {"lisi"}
    _, errors = user_service.validate_import_row(2, _slim_row(), ctx, set(), set())
    assert {"工号", "用户名"} <= _fields(errors)
    assert any("已存在" in e.message for e in errors)


def test_empty_college_with_room_still_requires_college_without_default() -> None:
    """无默认值（学院 / 超管）时，只填教研室仍必须报「缺学院」—— 行为与改前一致。"""
    row = _full_row(学院编码="")
    _, errors = user_service.validate_import_row(2, row, _ctx(), set(), set())
    assert "学院编码" in _fields(errors)


# --------------------------------------------------------------------------- #
# 4. P0 越权（§3.4）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("code", ["COLLEGE_ADMIN", "SUPER_ADMIN", "AUDITOR"])
def test_dept_admin_cannot_import_privileged_role(code: str) -> None:
    """教研管理员（持 user:import）不能靠改表格造出学院管理员 / 超管 / 自定义高权角色。"""
    row = _full_row(角色编码=code)
    data, errors = user_service.validate_import_row(
        2, row, _ctx(defaults=True, assignable={3}), set(), set()
    )
    assert data is None
    assert "角色编码" in _fields(errors)
    assert any("不能分配" in e.message for e in errors)


def test_dept_admin_cannot_import_to_other_org() -> None:
    ctx = _ctx(defaults=True, assignable={3}, allowed_colleges={10}, allowed_departments={20})
    _, college_errs = user_service.validate_import_row(
        2, _full_row(学院编码="C2", 教研室编码="R2"), ctx, set(), set()
    )
    assert any("学院超出数据范围" in e.message for e in college_errs)

    _, room_errs = user_service.validate_import_row(
        2, _full_row(学院编码="C1", 教研室编码="R2"), ctx, set(), set()
    )
    assert any(e.field == "教研室编码" for e in room_errs)


def test_college_admin_import_result_unchanged() -> None:
    """学院管理员：无默认值、可分配非超管角色 —— 结果必须与改前逐字段一致。"""
    ctx = _ctx(assignable={3, 8}, allowed_colleges={10})
    data, errors = user_service.validate_import_row(
        2, _full_row(学院编码="C1", 教研室编码="R1", 角色编码="TEACHER"), ctx, set(), set()
    )
    assert errors == []
    assert data == {
        "username": "zhangsan",
        "employee_no": "E100",
        "real_name": "张三",
        "gender": "MALE",
        "phone": None,
        "email": "z@example.com",
        "title": None,
        "position": None,
        "college_id": 10,
        "department_id": 20,
        "role_ids": [3],
    }


def test_college_admin_can_import_college_admin_but_not_super() -> None:
    ctx = _ctx(assignable={3, 8})
    ok, errs = user_service.validate_import_row(
        2, _full_row(角色编码="COLLEGE_ADMIN"), ctx, set(), set()
    )
    assert errs == []
    assert ok is not None
    assert ok["role_ids"] == [8]

    _, bad = user_service.validate_import_row(
        3, _full_row(角色编码="SUPER_ADMIN"), ctx, set(), set()
    )
    assert any("不能分配" in e.message for e in bad)


def test_super_admin_import_unrestricted() -> None:
    """超管 `assignable_role_ids is None` = 不限制，任意角色都过。"""
    data, errors = user_service.validate_import_row(
        2, _full_row(角色编码="SUPER_ADMIN"), _ctx(assignable=None), set(), set()
    )
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [9]


# --------------------------------------------------------------------------- #
# 5. 可分配角色预计算（§3.4 的实现层）
# --------------------------------------------------------------------------- #
class _FakeSession:
    """只实现 `permissions_for_role` 用到的那一层（本函数不碰其它查询）。"""

    def __init__(self) -> None:
        self.calls: list[int] = []


def test_assignable_role_ids_for_super_is_unlimited(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    assert asyncio.run(
        user_service._assignable_role_ids(_FakeSession(), _SUPER, list(_roles().values()))
    ) is None


def test_assignable_role_ids_covers_code_rule_and_permission_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两层规则都要生效：角色码（教研只能 TEACHER）+ 自定义角色的权限子集。"""
    import asyncio

    from app.repositories import role_repository

    grants: dict[int, list[str]] = {30: ["system:config"]}

    async def fake_permissions(_session: object, role_id: int) -> list[SimpleNamespace]:
        return [SimpleNamespace(code=code) for code in grants.get(role_id, [])]

    monkeypatch.setattr(role_repository, "permissions_for_role", fake_permissions)
    roles = list(_roles().values())

    dept_allowed = asyncio.run(user_service._assignable_role_ids(_FakeSession(), _DEPT, roles))
    assert dept_allowed == {3}

    college_allowed = asyncio.run(user_service._assignable_role_ids(_FakeSession(), _COLLEGE, roles))
    # 学院管理员：只可授予严格更低等级且权限子集成立的 TEACHER；
    # 同级 COLLEGE_ADMIN、SUPER_ADMIN 与自定义 AUDITOR 一律不进入导入候选。
    assert college_allowed == {3}


# --------------------------------------------------------------------------- #
# 6. import_users 的模板适用性闸门（§3.2）
# --------------------------------------------------------------------------- #
def _import_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_min_length(_session: object) -> int:
        return 8

    async def fake_ctx(_session: object, _principal: Principal) -> ImportContext:
        return _ctx(defaults=True, assignable={3})

    monkeypatch.setattr(user_service.system_config_service, "password_min_length", fake_min_length)
    monkeypatch.setattr(user_service, "_build_import_context", fake_ctx)


def test_slim_template_rejected_for_non_department_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    _import_deps(monkeypatch)
    content = _workbook(SLIM_IMPORT_HEADERS, [["E200", "李四", "lisi"]])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            user_service.import_users(
                None,  # type: ignore[arg-type] - 上下文与密码策略均已打桩
                principal=_COLLEGE,
                content=content,
                default_password="pass-12345678",
                dry_run=True,
                meta={},
            )
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "仅适用于教研室管理员" in exc.value.message


def test_slim_template_dry_run_reports_valid_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    _import_deps(monkeypatch)
    content = _workbook(SLIM_IMPORT_HEADERS, [["E200", "李四", "lisi"], ["E201", "王五", "wangwu"]])
    result = asyncio.run(
        user_service.import_users(
            None,  # type: ignore[arg-type]
            principal=_DEPT,
            content=content,
            default_password="pass-12345678",
            dry_run=True,
            meta={},
        )
    )
    assert (result.total, result.valid, result.created) == (2, 2, 0)
    assert result.errors == []


def test_slim_template_row_errors_are_row_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """一行缺用户名 → 该行报错，另一行仍然有效（不是整批失败）。"""
    import asyncio

    _import_deps(monkeypatch)
    content = _workbook(SLIM_IMPORT_HEADERS, [["E200", "李四", "lisi"], ["E201", "王五", ""]])
    result = asyncio.run(
        user_service.import_users(
            None,  # type: ignore[arg-type]
            principal=_DEPT,
            content=content,
            default_password="pass-12345678",
            dry_run=True,
            meta={},
        )
    )
    assert (result.total, result.valid) == (2, 1)
    assert [e.field for e in result.errors] == ["用户名"]
