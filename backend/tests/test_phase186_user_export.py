"""Phase 186：人员导出（列随数据范围变 / 格式化 / 规范文件名 / 与列表同筛选）。

不依赖数据库：`user_repository` 的三个查询用协程假件替换，直接断言产出的 xlsx 字节。

为什么这些断言值得写：导出最容易出的错**都不报错**——
多一列没人用的字段、少一列归属、角色挤成一坨、空组织留白、文件名永远 `users.xlsx`，
打开文件之前完全看不出来。这里逐项钉住。
"""

from __future__ import annotations

import io
from datetime import date
from types import SimpleNamespace

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.models.enums import DataScope
from app.repositories import user_repository
from app.services import user_service
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

TODAY = date(2026, 10, 23)

#: 线上实测「从未维护」的 5 个字段：不许再出现在导出里
UNUSED_COLUMNS = ("性别", "手机号", "邮箱", "职称", "职务")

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
_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(),
    data_scope=DataScope.ALL,
    is_super=True,
)

_ORG_NAMES = {10: "计算机学院", 20: "软件教研室"}


def _user(
    user_id: int,
    *,
    employee_no: str = "T0001",
    real_name: str = "张三",
    username: str = "zhangsan",
    college_id: int | None = 10,
    department_id: int | None = 20,
    status: int = 1,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        employee_no=employee_no,
        real_name=real_name,
        username=username,
        college_id=college_id,
        department_id=department_id,
        status=status,
        # 下面这些字段仍存在库里，但**不该进导出**
        gender="UNKNOWN",
        phone=None,
        email=None,
        title=None,
        position=None,
    )


def _role(name: str) -> SimpleNamespace:
    return SimpleNamespace(id=len(name), name=name, code=name)


class _Recorder:
    """记录 `list_all_users` 收到的筛选条件，便于断言「导出与列表同筛选」。"""

    def __init__(self, users: list[SimpleNamespace], roles: dict[int, list[SimpleNamespace]]):
        self.users = users
        self.roles = roles
        self.calls: list[dict[str, object]] = []


def _matches(user: SimpleNamespace, filters: dict[str, object]) -> bool:
    """按真实查询的语义做交集：范围（scope_org_ids）与显式组织条件**同时**生效。

    少了这一层，假仓储会无视筛选条件恒返回全部人，等于什么都没测。
    """
    scope_ids = filters.get("scope_org_ids")
    if scope_ids and user.college_id not in scope_ids and user.department_id not in scope_ids:
        return False
    if filters.get("college_id") is not None and user.college_id != filters["college_id"]:
        return False
    if filters.get("department_id") is not None and user.department_id != filters["department_id"]:
        return False
    if filters.get("status") is not None and user.status != filters["status"]:
        return False
    return True


@pytest.fixture
def install_repo(monkeypatch):
    """把三个仓储查询换成假件；返回记录器以便断言筛选条件。"""

    def _install(users: list[SimpleNamespace], roles: dict[int, list[SimpleNamespace]] | None = None):
        recorder = _Recorder(users, roles or {u.id: [_role("教师")] for u in users})

        async def _list_all_users(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
            recorder.calls.append(kwargs)
            return [user for user in recorder.users if _matches(user, kwargs)]

        async def _roles_for_users(session, ids):  # noqa: ANN001, ANN202
            return {user_id: recorder.roles.get(user_id, []) for user_id in ids}

        async def _names_for_departments(session, ids):  # noqa: ANN001, ANN202
            return {key: value for key, value in _ORG_NAMES.items() if key in ids}

        monkeypatch.setattr(user_repository, "list_all_users", _list_all_users)
        monkeypatch.setattr(user_repository, "roles_for_users", _roles_for_users)
        monkeypatch.setattr(user_repository, "names_for_departments", _names_for_departments)
        return recorder

    return _install


async def _export(principal: Principal, **kwargs) -> tuple[bytes, str]:
    """跑一次导出（仓储已替换，session 传 None 不会被解引用）。"""
    return await user_service.export_users(  # type: ignore[arg-type]
        None, principal=principal, today=TODAY, **kwargs
    )


# --------------------------------------------------------------------------- #
# 一、权限面
# --------------------------------------------------------------------------- #
def test_department_admin_permission_includes_export() -> None:
    assert "user:export" in ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]


def test_teacher_has_no_export() -> None:
    assert "user:export" not in ROLE_PERMISSIONS["TEACHER"]


def test_columns_by_data_scope() -> None:
    assert user_service.export_columns_for(_DEPT) == ["工号", "姓名", "用户名", "角色", "状态"]
    assert user_service.export_columns_for(_COLLEGE) == [
        "工号",
        "姓名",
        "用户名",
        "归属",
        "角色",
        "状态",
    ]
    assert user_service.export_columns_for(_SUPER) == user_service.export_columns_for(_COLLEGE)


# --------------------------------------------------------------------------- #
# 二、表头：5 列 / 6 列，且不含那 5 个废列
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_department_export_has_five_columns(install_repo) -> None:
    install_repo([_user(1)])
    content, _filename = await _export(_DEPT)
    assert _header_of(content) == ["工号", "姓名", "用户名", "角色", "状态"]


@pytest.mark.asyncio
@pytest.mark.parametrize("principal", [_COLLEGE, _SUPER])
async def test_org_export_has_six_columns(install_repo, principal) -> None:
    install_repo([_user(1)])
    content, _filename = await _export(principal)
    assert _header_of(content) == ["工号", "姓名", "用户名", "归属", "角色", "状态"]


@pytest.mark.asyncio
@pytest.mark.parametrize("principal", [_DEPT, _COLLEGE, _SUPER])
async def test_unused_columns_are_gone(install_repo, principal) -> None:
    install_repo([_user(1)])
    content, _filename = await _export(principal)
    header = _header_of(content)
    for column in UNUSED_COLUMNS:
        assert column not in header
    # 学院 / 教研室两列也不再有（合并成「归属」一列）
    assert "学院" not in header and "教研室" not in header


@pytest.mark.asyncio
async def test_no_unknown_enum_leaks(install_repo) -> None:
    """性别枚举 `UNKNOWN` 绝不能出现在任何单元格里。"""
    install_repo([_user(1), _user(2, real_name="李四", username="lisi", department_id=None)])
    content, _filename = await _export(_COLLEGE)
    assert "UNKNOWN" not in _all_text(content)


# --------------------------------------------------------------------------- #
# 三、行内容
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_org_path_forms(install_repo) -> None:
    """归属三形态：`学院 / 教研室` → `学院` → `—`。"""
    install_repo(
        [
            _user(1),
            _user(2, real_name="李四", username="lisi", department_id=None),
            _user(3, real_name="王五", username="wangwu", college_id=None, department_id=None),
        ]
    )
    content, _filename = await _export(_SUPER)
    rows = _rows_of(content)
    assert rows[0][3] == "计算机学院 / 软件教研室"
    assert rows[1][3] == "计算机学院"  # 只有学院时不补 `/ —`
    assert rows[2][3] == "—"  # 空组织不留白


@pytest.mark.asyncio
async def test_roles_joined_and_status_translated(install_repo) -> None:
    users = [_user(1), _user(2, real_name="李四", username="lisi", status=0)]
    install_repo(users, {1: [_role("教师"), _role("教研室管理员")], 2: []})
    content, _filename = await _export(_DEPT)
    rows = _rows_of(content)
    assert rows[0][3] == "教师、教研室管理员"  # 多角色用「、」，不是逗号
    assert rows[1][3] == "未分配"
    assert rows[0][4] == "启用" and rows[1][4] == "禁用"


# --------------------------------------------------------------------------- #
# 四、筛选条件与列表一致
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_department_export_is_limited_to_own_department(install_repo) -> None:
    recorder = install_repo([_user(1)])
    await _export(_DEPT)
    assert recorder.calls[0]["scope_org_ids"] == [20]


@pytest.mark.asyncio
async def test_college_export_is_limited_to_own_college(install_repo) -> None:
    recorder = install_repo([_user(1)])
    await _export(_COLLEGE)
    assert recorder.calls[0]["scope_org_ids"] == [10]


@pytest.mark.asyncio
async def test_export_forwards_same_filters_as_list(install_repo) -> None:
    recorder = install_repo([_user(1)])
    await _export(
        _COLLEGE,
        keyword="张",
        college_id=10,
        department_id=20,
        status=1,
        role_id=7,
    )
    call = recorder.calls[0]
    assert call["keyword"] == "张"
    assert call["college_id"] == 10
    assert call["department_id"] == 20
    assert call["status"] == 1
    assert call["role_id"] == 7
    assert call["scope_org_ids"] == [10]


@pytest.mark.asyncio
async def test_filter_outside_scope_yields_header_only(install_repo) -> None:
    """选了范围外的教研室：给只有表头的空清单（与列表返回空页同语义，不抛 403）。

    实现上不是特判：数据范围 `scope_org_ids=[20]` 与显式 `department_id=99`
    同时下推，查询自然是空集。
    """
    recorder = install_repo([_user(1)])
    content, _filename = await _export(_DEPT, department_id=99)
    assert recorder.calls[0]["scope_org_ids"] == [20]
    assert recorder.calls[0]["department_id"] == 99
    assert _header_of(content) == ["工号", "姓名", "用户名", "角色", "状态"]
    assert _rows_of(content) == []


# --------------------------------------------------------------------------- #
# 五、工作簿格式
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_workbook_is_usable(install_repo) -> None:
    """冻结首行 + 自动筛选 + 固定列宽 + 表头加粗灰底 + 状态居中。"""
    install_repo([_user(1), _user(2, real_name="李四", username="lisi")])
    content, _filename = await _export(_COLLEGE)
    ws = _sheet(content)

    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:F3"
    widths = [ws.column_dimensions[letter].width for letter in ("A", "B", "C", "D", "E", "F")]
    assert widths == [16, 12, 18, 30, 16, 10]
    for cell in ws[1]:
        assert cell.font.bold is True
        assert cell.fill.fgColor.rgb.endswith("F2F2F2")
    # 状态列（第 6 列）居中
    assert ws["F2"].alignment.horizontal == "center"
    # 不要多开 Sheet
    assert len(ws.parent.worksheets) == 1


# --------------------------------------------------------------------------- #
# 六、文件名
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        (_DEPT, "人员清单_软件教研室_20261023.xlsx"),
        (_COLLEGE, "人员清单_计算机学院_20261023.xlsx"),
        (_SUPER, "人员清单_全校_20261023.xlsx"),
    ],
)
async def test_filename_carries_scope_and_date(install_repo, principal, expected) -> None:
    install_repo([_user(1)])
    _content, filename = await _export(principal)
    assert filename == expected


def test_filename_falls_back_when_org_name_missing() -> None:
    """组织名查不到时也要给出可读标签，不能出现 `人员清单__20261023.xlsx`。"""
    assert user_service.export_filename(_DEPT, {}, today=TODAY) == "人员清单_本教研室_20261023.xlsx"
    assert user_service.export_filename(_COLLEGE, {}, today=TODAY) == "人员清单_本学院_20261023.xlsx"


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _sheet(content: bytes) -> Worksheet:
    return load_workbook(io.BytesIO(content)).active


def _header_of(content: bytes) -> list[str]:
    return [cell.value for cell in _sheet(content)[1]]


def _rows_of(content: bytes) -> list[list[object]]:
    return [list(row) for row in _sheet(content).iter_rows(min_row=2, values_only=True)]


def _all_text(content: bytes) -> str:
    ws = _sheet(content)
    return " ".join(
        str(cell.value) for row in ws.iter_rows() for cell in row if cell.value is not None
    )
