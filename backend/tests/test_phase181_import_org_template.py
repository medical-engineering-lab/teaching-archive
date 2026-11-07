"""Phase 181：导入模板再设计（3 列 / 5 列 / 5 列 + 归属与角色下拉）。

覆盖四块：
1. **模板三档**：无参 11 列、教研 3 列、学院 / 超管 5 列（4 个 sheet + 两列下拉）；
2. **解析**：5 列表头识别、归一化、按 sheet 名取表（示例 sheet 不污染导入）；
3. **名称解析**：归属（学院 / 学院+教研室、重名、不存在）、角色（中文名、编码容错、重名）；
4. **守卫与预览**：教研传 5 列被拒、角色留空兜底教师、dry_run 返回归属/角色预览。

无需数据库：组织 / 角色目录用打桩的仓库函数喂给真实的 `_build_import_context`，
这样测的是生产索引逻辑，而不是测试里另抄一份。
"""

from __future__ import annotations

import asyncio
from io import BytesIO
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
    ORG_IMPORT_HEADERS,
    SLIM_IMPORT_HEADERS,
    ImportContext,
    ImportLayout,
)
from openpyxl import Workbook, load_workbook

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
# 目录与上下文
# --------------------------------------------------------------------------- #
def _catalog() -> tuple[list[Department], list[Department], list[Role]]:
    colleges = [
        Department(id=10, parent_id=None, type="COLLEGE", name="计算机学院", code="C1", status=1),
        Department(id=11, parent_id=None, type="COLLEGE", name="外语学院", code="C2", status=1),
        Department(id=12, parent_id=None, type="COLLEGE", name="停用学院", code="C3", status=0),
    ]
    rooms = [
        Department(id=20, parent_id=10, type="ROOM", name="软件教研室", code="R1", status=1),
        Department(id=21, parent_id=11, type="ROOM", name="英语教研室", code="R2", status=1),
        # 同名室、不同学院 —— 允许，靠「学院 / 室」区分
        Department(id=22, parent_id=11, type="ROOM", name="软件教研室", code="R3", status=1),
        Department(id=23, parent_id=12, type="ROOM", name="停用教研室", code="R4", status=0),
    ]
    roles = [
        Role(id=9, code="SUPER_ADMIN", name="超级管理员", is_system=True, status=1),
        Role(id=8, code="COLLEGE_ADMIN", name="学院管理员", is_system=True, status=1),
        Role(id=5, code="DEPARTMENT_ADMIN", name="教研室管理员", is_system=True, status=1),
        Role(id=3, code="TEACHER", name="教师", is_system=True, status=1),
        Role(id=30, code="AUDITOR", name="自定义审计员", is_system=False, status=1),
    ]
    return colleges, rooms, roles


def _patch_catalog(
    monkeypatch: pytest.MonkeyPatch,
    *,
    colleges: list[Department] | None = None,
    rooms: list[Department] | None = None,
    roles: list[Role] | None = None,
) -> None:
    """把组织 / 角色仓库打成内存目录，让 `_build_import_context` 无需数据库。"""
    cols, rms, rls = _catalog()
    colleges = cols if colleges is None else colleges
    rooms = rms if rooms is None else rooms
    roles = rls if roles is None else roles

    async def fake_list_scoped(session: Any, org_type: Any, **_: Any) -> list[Department]:
        target = getattr(org_type, "value", org_type)
        return [item for item in [*colleges, *rooms] if item.type == target]

    async def fake_list_roles(session: Any, **_: Any) -> list[Role]:
        return list(roles)

    async def fake_existing(session: Any) -> set[str]:
        return {"existing_user"}

    async def fake_assignable(
        session: Any, principal: Principal, role_list: list[Role]
    ) -> set[int] | None:
        if principal.is_super:
            return None
        # 与 `_check_role_assignment` 同口径：只能分配严格更低等级的内置角色。
        rank = max(
            (
                user_service.ROLE_MANAGE_RANK[code]
                for code in set(principal.roles)
                if code in user_service.ROLE_MANAGE_RANK
            ),
            default=0,
        )
        return {
            int(role.id)
            for role in role_list
            if user_service.ROLE_MANAGE_RANK.get(str(role.code), 0) < rank
        }

    async def fake_log(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(
        user_service.organization_repository, "list_scoped", fake_list_scoped
    )
    monkeypatch.setattr(user_service.role_repository, "list_roles", fake_list_roles)
    monkeypatch.setattr(
        user_service.user_repository, "existing_usernames", fake_existing
    )
    monkeypatch.setattr(
        user_service.user_repository, "existing_employee_nos", fake_existing
    )
    monkeypatch.setattr(user_service, "_assignable_role_ids", fake_assignable)
    monkeypatch.setattr(
        user_service.audit_repository, "create_operation_log", fake_log
    )


def _ctx(monkeypatch: pytest.MonkeyPatch, principal: Principal, **overrides: Any) -> ImportContext:
    _patch_catalog(monkeypatch, **overrides)
    return asyncio.run(user_service._build_import_context(None, principal))


def _patch_password(monkeypatch: pytest.MonkeyPatch, min_length: int = 6) -> None:
    async def fake_min_length(session: Any) -> int:
        return min_length

    monkeypatch.setattr(
        user_service.system_config_service, "password_min_length", fake_min_length
    )


# --------------------------------------------------------------------------- #
# 夹造 xlsx
# --------------------------------------------------------------------------- #
def _workbook(
    headers: list[str],
    rows: list[list[Any]],
    *,
    sheet_title: str = "Sheet",
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _workbook_with_sample_first() -> bytes:
    """第一个 sheet 是「示例」、第二个才是「人员导入」—— 用来验按名字取表。"""
    wb = Workbook()
    sample = wb.active
    sample.title = "示例"
    sample.append(list(ORG_IMPORT_HEADERS))
    sample.append(["E00000", "张三（示例）", "zhangsan", "计算机学院 / 软件教研室", "教师"])
    real = wb.create_sheet("人员导入")
    real.append(list(ORG_IMPORT_HEADERS))
    real.append(["E300", "王五", "wangwu", "计算机学院 / 软件教研室", "教师"])
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _row(**overrides: Any) -> dict[str, Any]:
    """5 列模板的一行（归一化后仍是 11 键 + 归属/角色）。"""
    values: dict[str, Any] = {name: None for name in IMPORT_HEADERS}
    values.update(
        {
            "工号": "E300",
            "姓名": "王五",
            "用户名": "wangwu",
            "归属": "计算机学院 / 软件教研室",
            "角色": "教师",
        }
    )
    values.update(overrides)
    return values


def _validate(
    ctx: ImportContext,
    values: dict[str, Any],
    *,
    layout: ImportLayout = ImportLayout.ORG_AWARE,
) -> tuple[dict[str, Any] | None, list[Any]]:
    return user_service.validate_import_row(
        2, values, ctx, set(), set(), layout=layout
    )


def _fields(errors: list[Any]) -> set[str]:
    return {e.field for e in errors if e.field}


def _messages(errors: list[Any]) -> str:
    return " | ".join(e.message for e in errors)


# --------------------------------------------------------------------------- #
# 1. 模板三档
# --------------------------------------------------------------------------- #
def _header(content: bytes, name: str = "人员导入") -> list[str]:
    wb = load_workbook(BytesIO(content), read_only=True)
    return [c for c in next(wb[name].iter_rows(values_only=True)) if c is not None]


def test_template_without_principal_stays_full() -> None:
    """老调用 `build_template()` 必须仍是 11 列 / 2 个 sheet。"""
    content = user_service.build_template()
    assert _header(content) == IMPORT_HEADERS
    wb = load_workbook(BytesIO(content), read_only=True)
    assert wb.sheetnames == ["人员导入", "填写说明"]


def test_template_for_department_admin_is_slim() -> None:
    content = user_service.build_template(_DEPT)
    assert _header(content) == SLIM_IMPORT_HEADERS
    wb = load_workbook(BytesIO(content), read_only=True)
    assert wb.sheetnames == ["人员导入", "填写说明"]


def _org_template(monkeypatch: pytest.MonkeyPatch, principal: Principal) -> bytes:
    colleges, rooms, roles = _catalog()
    return user_service.build_template(
        principal,
        roles=roles,
        colleges=colleges,
        rooms=rooms,
        assignable_role_ids={3, 5} if not principal.is_super else None,
    )


def test_template_for_college_admin_is_org_aware_with_four_sheets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = _org_template(monkeypatch, _COLLEGE)
    assert _header(content) == ORG_IMPORT_HEADERS
    wb = load_workbook(BytesIO(content))
    assert wb.sheetnames == ["人员导入", "填写说明", "示例", "选项"]
    assert wb["选项"].sheet_state == "hidden"
    assert wb["人员导入"].title == "人员导入"


def test_org_template_has_two_dropdowns_via_defined_names() -> None:
    colleges, rooms, roles = _catalog()
    content = user_service.build_template(
        _COLLEGE, roles=roles, colleges=colleges, rooms=rooms, assignable_role_ids={3, 5}
    )
    wb = load_workbook(BytesIO(content))
    ws = wb["人员导入"]
    validations = ws.data_validations.dataValidation
    assert len(validations) == 2
    assert {str(dv.formula1) for dv in validations} == {"=归属选项", "=角色选项"}
    # showDropDown=False 才是「显示下拉」—— Excel 语义是反的，钉住防回退
    assert all(dv.showDropDown is False for dv in validations)
    assert {str(dv.sqref) for dv in validations} == {"D2:D500", "E2:E500"}
    assert set(wb.defined_names) == {"归属选项", "角色选项"}


def test_org_template_role_options_exclude_unassignable_and_custom() -> None:
    colleges, rooms, roles = _catalog()
    wb = load_workbook(
        BytesIO(
            user_service.build_template(
                _COLLEGE,
                roles=roles,
                colleges=colleges,
                rooms=rooms,
                assignable_role_ids={3, 5},
            )
        )
    )
    names = [row[2] for row in wb["选项"].iter_rows(min_row=2, values_only=True)]
    assert "教师" in names
    assert "教研室管理员" in names
    # 学院管理员不能分配同级 / 更高级；自定义角色 v1 不进下拉
    assert "学院管理员" not in names
    assert "超级管理员" not in names
    assert "自定义审计员" not in names


def test_super_template_role_options_include_builtin_roles() -> None:
    colleges, rooms, roles = _catalog()
    wb = load_workbook(
        BytesIO(
            user_service.build_template(
                _SUPER, roles=roles, colleges=colleges, rooms=rooms, assignable_role_ids=None
            )
        )
    )
    names = [row[2] for row in wb["选项"].iter_rows(min_row=2, values_only=True) if row[2]]
    for expected in ("超级管理员", "学院管理员", "教研室管理员", "教师"):
        assert expected in names
    assert "自定义审计员" not in names
    # 等级降序：超管在最前，教师最后
    assert names[0] == "超级管理员"
    assert names[-1] == "教师"


def test_org_template_affiliation_options_skip_disabled_orgs() -> None:
    colleges, rooms, roles = _catalog()
    wb = load_workbook(
        BytesIO(
            user_service.build_template(
                _COLLEGE, roles=roles, colleges=colleges, rooms=rooms, assignable_role_ids={3}
            )
        )
    )
    paths = [row[1] for row in wb["选项"].iter_rows(min_row=2, values_only=True) if row[1]]
    assert "计算机学院" in paths
    assert "计算机学院 / 软件教研室" in paths
    assert "外语学院 / 软件教研室" in paths
    assert not any("停用" in path for path in paths)


def test_org_template_sample_row_is_on_its_own_sheet() -> None:
    """示例行绝不能进「人员导入」，否则用户忘删就建成假账号。"""
    colleges, rooms, roles = _catalog()
    wb = load_workbook(
        BytesIO(
            user_service.build_template(
                _COLLEGE, roles=roles, colleges=colleges, rooms=rooms, assignable_role_ids={3}
            )
        )
    )
    import_rows = list(wb["人员导入"].iter_rows(min_row=2, values_only=True))
    assert all(row[0] is None for row in import_rows)
    sample_rows = list(wb["示例"].iter_rows(min_row=2, values_only=True))
    assert sample_rows and sample_rows[0][0] == "E00000"


# --------------------------------------------------------------------------- #
# 2. 解析
# --------------------------------------------------------------------------- #
def test_parse_org_aware_normalizes_to_eleven_keys() -> None:
    content = _workbook(
        ORG_IMPORT_HEADERS,
        [["E300", "王五", "wangwu", "计算机学院 / 软件教研室", "教师"]],
        sheet_title="人员导入",
    )
    layout, rows = user_service.parse_import_sheet(content)
    assert layout is ImportLayout.ORG_AWARE
    _, values = rows[0]
    assert values["归属"] == "计算机学院 / 软件教研室"
    assert values["角色"] == "教师"
    assert values["手机号"] is None


def test_parse_full_and_slim_still_recognized() -> None:
    full = _workbook(
        IMPORT_HEADERS,
        [["E100", "张三", "zs", "男", "", "", "", "", "C1", "R1", "TEACHER"]],
        sheet_title="人员导入",
    )
    assert user_service.parse_import_sheet(full)[0] is ImportLayout.FULL
    slim = _workbook(SLIM_IMPORT_HEADERS, [["E200", "李四", "ls"]], sheet_title="人员导入")
    assert user_service.parse_import_sheet(slim)[0] is ImportLayout.SLIM


def test_parse_falls_back_to_active_sheet_when_named_sheet_missing() -> None:
    """既有测试夹具的 sheet 名是 Sheet —— 回退 active，行为不变。"""
    content = _workbook(ORG_IMPORT_HEADERS, [["E300", "王五", "wangwu", "计算机学院", "教师"]])
    layout, rows = user_service.parse_import_sheet(content)
    assert layout is ImportLayout.ORG_AWARE
    assert len(rows) == 1


def test_parse_prefers_named_sheet_over_sample_sheet() -> None:
    layout, rows = user_service.parse_import_sheet(_workbook_with_sample_first())
    assert layout is ImportLayout.ORG_AWARE
    assert len(rows) == 1
    assert rows[0][1]["工号"] == "E300"


def test_parse_rejects_unknown_header() -> None:
    with pytest.raises(BusinessError) as exc:
        user_service.parse_import_sheet(_workbook(["乱写"], [["x"]]))
    assert "表头不匹配" in str(exc.value.message)
    assert exc.value.code == ErrorCode.INVALID_PARAMETER


# --------------------------------------------------------------------------- #
# 3. 归属解析
# --------------------------------------------------------------------------- #
def test_affiliation_college_only(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(归属="计算机学院"))
    assert errors == []
    assert data is not None
    assert data["college_id"] == 10
    assert data["department_id"] is None


def test_affiliation_full_path_with_fullwidth_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(归属=" 计算机学院 ／ 软件教研室 "))
    assert errors == []
    assert data is not None
    assert data["college_id"] == 10
    assert data["department_id"] == 20


def test_affiliation_room_only_gets_actionable_message(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(归属="软件教研室"))
    assert data is None
    assert _fields(errors) == {"归属"}
    assert "学院 / 教研室" in _messages(errors)


def test_affiliation_unknown_college(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(归属="不存在的学院"))
    assert _fields(errors) == {"归属"}
    assert "不存在" in _messages(errors)


def test_affiliation_room_not_in_college(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(归属="计算机学院 / 英语教研室"))
    assert _fields(errors) == {"归属"}
    assert "没有教研室" in _messages(errors)


def test_affiliation_duplicate_college_name_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    colleges, rooms, roles = _catalog()
    colleges.append(
        Department(id=13, parent_id=None, type="COLLEGE", name="计算机学院", code="C9", status=1)
    )
    ctx = _ctx(monkeypatch, _COLLEGE, colleges=colleges, rooms=rooms, roles=roles)
    _, errors = _validate(ctx, _row(归属="计算机学院"))
    assert _fields(errors) == {"归属"}
    assert "同名学院" in _messages(errors)


def test_affiliation_out_of_scope_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院管理员填别院 —— 仍走原来的数据范围闸门。"""
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(归属="外语学院 / 英语教研室"))
    assert _fields(errors) == {"归属"}
    assert "超出数据范围" in _messages(errors)


def test_affiliation_required_for_org_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(归属=None))
    assert "归属" in _fields(errors)
    assert "不能为空" in _messages(errors)


def test_affiliation_conflicts_with_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(学院编码="C1"))
    assert _fields(errors) == {"归属"}
    assert "不能同时填写" in _messages(errors)


# --------------------------------------------------------------------------- #
# 4. 角色解析
# --------------------------------------------------------------------------- #
def test_role_by_chinese_name(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(角色="教师"))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3]


def test_role_blank_falls_back_to_teacher(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(角色=None))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3]


def test_role_multiple_values(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(角色="教师，教研室管理员"))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3, 5]


def test_role_by_code_is_tolerated(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(角色="TEACHER"))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3]


def test_role_unknown_name(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(角色="不存在角色"))
    assert _fields(errors) == {"角色"}
    assert "角色不存在" in _messages(errors)


def test_role_privilege_escalation_is_row_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """P0 回归锚点：学院管理员在 5 列模板里选「超级管理员」必须被行级拦下。"""
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(角色="超级管理员"))
    assert _fields(errors) == {"角色"}
    assert "不能分配" in _messages(errors)


def test_role_duplicate_name_prefers_single_system_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    colleges, rooms, roles = _catalog()
    roles.append(Role(id=31, code="TEACHER_COPY", name="教师", is_system=False, status=1))
    ctx = _ctx(monkeypatch, _COLLEGE, colleges=colleges, rooms=rooms, roles=roles)
    data, errors = _validate(ctx, _row(角色="教师"))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3]


def test_role_duplicate_custom_names_report_ambiguity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    colleges, rooms, roles = _catalog()
    roles.append(Role(id=31, code="X1", name="兼职教师", is_system=False, status=1))
    roles.append(Role(id=32, code="X2", name="兼职教师", is_system=False, status=1))
    ctx = _ctx(monkeypatch, _COLLEGE, colleges=colleges, rooms=rooms, roles=roles)
    _, errors = _validate(ctx, _row(角色="兼职教师"))
    assert _fields(errors) == {"角色"}
    assert "不唯一" in _messages(errors)


def test_role_duplicate_names_are_deduped(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(monkeypatch, _COLLEGE)
    data, errors = _validate(ctx, _row(角色="教师,教师"))
    assert errors == []
    assert data is not None
    assert data["role_ids"] == [3]


def test_org_layout_keeps_uniqueness_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """兜底值不能把唯一性校验短路。"""
    ctx = _ctx(monkeypatch, _COLLEGE)
    _, errors = _validate(ctx, _row(用户名="existing_user"))
    assert "用户名" in _fields(errors)
    assert "已存在" in _messages(errors)


def test_full_layout_still_allows_empty_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """11 列模板「角色留空 = 无角色」的既有语义必须保持不变。"""
    ctx = _ctx(monkeypatch, _COLLEGE)
    values = {name: None for name in IMPORT_HEADERS}
    values.update({"工号": "E400", "姓名": "赵六", "用户名": "zhaoliu", "学院编码": "C1"})
    data, errors = _validate(ctx, values, layout=ImportLayout.FULL)
    assert errors == []
    assert data is not None
    assert data["role_ids"] == []


# --------------------------------------------------------------------------- #
# 5. 导入守卫与预览
# --------------------------------------------------------------------------- #
def _import(
    monkeypatch: pytest.MonkeyPatch,
    principal: Principal,
    content: bytes,
    *,
    dry_run: bool = True,
) -> Any:
    _patch_password(monkeypatch)
    _patch_catalog(monkeypatch)
    return asyncio.run(
        user_service.import_users(
            None,
            principal=principal,
            content=content,
            default_password="Tams@2026init",
            dry_run=dry_run,
            meta={},
        )
    )


def test_department_admin_cannot_use_org_template(monkeypatch: pytest.MonkeyPatch) -> None:
    content = _workbook(
        ORG_IMPORT_HEADERS,
        [["E300", "王五", "wangwu", "计算机学院 / 软件教研室", "教师"]],
        sheet_title="人员导入",
    )
    with pytest.raises(BusinessError) as exc:
        _import(monkeypatch, _DEPT, content)
    assert "学院管理员" in str(exc.value.message)


def test_college_admin_cannot_use_slim_template(monkeypatch: pytest.MonkeyPatch) -> None:
    content = _workbook(SLIM_IMPORT_HEADERS, [["E300", "王五", "wangwu"]], sheet_title="人员导入")
    with pytest.raises(BusinessError) as exc:
        _import(monkeypatch, _COLLEGE, content)
    assert "教研室管理员" in str(exc.value.message)


def test_dry_run_returns_affiliation_and_role_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = _workbook(
        ORG_IMPORT_HEADERS,
        [["E300", "王五", "wangwu", "计算机学院 / 软件教研室", "教师"]],
        sheet_title="人员导入",
    )
    result = _import(monkeypatch, _COLLEGE, content, dry_run=True)
    assert result.valid == 1
    assert len(result.preview) == 1
    row = result.preview[0]
    assert row.employee_no == "E300"
    assert row.org_path == "计算机学院 / 软件教研室"
    assert row.role_names == "教师"


def test_confirm_import_has_no_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """非 dry_run 不返回预览（这里用整行报错避免真的建人）。"""
    content = _workbook(
        ORG_IMPORT_HEADERS,
        [["E300", "王五", "existing_user", "计算机学院 / 软件教研室", "教师"]],
        sheet_title="人员导入",
    )
    result = _import(monkeypatch, _COLLEGE, content, dry_run=False)
    assert result.valid == 0
    assert result.preview == []
    assert result.errors
