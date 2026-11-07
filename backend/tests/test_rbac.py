"""RBAC 单元测试：有效权限并集、最宽数据范围与 13 场景权限矩阵。

不依赖数据库；用轻量桩对象驱动 core.auth.build_principal，验证权限与数据范围解析
符合 docs/rbac.md 的角色权限矩阵与数据范围规则。
"""

from __future__ import annotations

from app.core.auth import Principal, build_principal, widen_data_scope
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS, ROLES
from app.models.enums import DataScope


class _Perm:
    def __init__(self, code: str) -> None:
        self.code = code


class _Role:
    def __init__(
        self, code: str, data_scope: str, perms: list[str], status: int = 1, deleted_at=None
    ) -> None:
        self.code = code
        self.data_scope = data_scope
        self.permissions = [_Perm(p) for p in perms]
        self.status = status
        self.deleted_at = deleted_at


class _User:
    def __init__(
        self,
        roles: list[_Role],
        *,
        password_changed_at=None,
        id: int = 1,
        username: str = "tester",
        real_name: str = "测试",
        college_id=None,
        department_id=None,
    ) -> None:
        self.roles = roles
        self.password_changed_at = password_changed_at
        self.id = id
        self.username = username
        self.real_name = real_name
        self.college_id = college_id
        self.department_id = department_id


_ROLE_SCOPE = {code: scope for code, _name, scope, _desc in ROLES}


# Phase 23 阶段四 4.4：数据范围由**组织节点**推导，不再取角色 data_scope。
# 因此测试主体需带组织归属（学院/教研室）。
_ORG = {
    "SUPER_ADMIN": (None, None),
    "COLLEGE_ADMIN": (10, None),
    "DEPARTMENT_ADMIN": (10, 20),
    "TEACHER": (None, None),
}


def _principal(role_code: str) -> Principal:
    role = _Role(role_code, _ROLE_SCOPE[role_code], ROLE_PERMISSIONS[role_code])
    college_id, department_id = _ORG[role_code]
    return build_principal(
        _User([role], college_id=college_id, department_id=department_id)
    )


def test_data_scope_derives_from_org_not_role() -> None:
    """4.4：层级由角色授权上限决定，组织归属只降级不放大（docs/rbac.md §2）。

    旧实现曾把 `department_id` 自动抬升成 `DEPARTMENT`，会让学院管理员被其组织归属
    "降级"、越过角色上限。现规则：组织只用于逐级往下压，永不抬升。
    """
    role = _Role("COLLEGE_ADMIN", "COLLEGE", ROLE_PERMISSIONS["COLLEGE_ADMIN"])
    assert build_principal(_User([role], college_id=10)).data_scope == DataScope.COLLEGE
    # 挂了教研室也不会把 COLLEGE 抬成 DEPARTMENT
    assert (
        build_principal(_User([role], college_id=10, department_id=20)).data_scope
        == DataScope.COLLEGE
    )
    # 无任何组织归属 → 降级到 SELF
    assert build_principal(_User([role])).data_scope == DataScope.SELF

    # 教研室管理员只挂学院 → 降级为 COLLEGE
    dept_role = _Role("DEPARTMENT_ADMIN", "DEPARTMENT", ROLE_PERMISSIONS["DEPARTMENT_ADMIN"])
    assert build_principal(_User([dept_role], college_id=10)).data_scope == DataScope.COLLEGE
    assert (
        build_principal(_User([dept_role], college_id=10, department_id=20)).data_scope
        == DataScope.DEPARTMENT
    )
    # 教师恒 SELF，即使挂了教研室也不放大
    teacher_role = _Role("TEACHER", "SELF", ROLE_PERMISSIONS["TEACHER"])
    assert (
        build_principal(_User([teacher_role], college_id=10, department_id=20)).data_scope
        == DataScope.SELF
    )


def test_teacher_permissions_and_scope() -> None:
    p = _principal("TEACHER")
    assert p.roles == ("TEACHER",)
    assert p.data_scope == DataScope.SELF
    assert p.is_super is False
    assert set(ROLE_PERMISSIONS["TEACHER"]) == p.permissions
    assert "archive:create" in p.permissions
    # Phase 65：撤 user:view —— 教师不再读人员列表；`GET /users/{本人}` 单独放行
    # （「基础信息」页组织名回显），放行逻辑见 endpoints/users.py `_view_or_self_checker`。
    assert "user:view" not in p.permissions
    # 派生例外：手动上传链路仍在用，故 archive 写权限保留
    assert "archive_category:view" in p.permissions
    assert "archive:version:create" in p.permissions
    # 教师端权限与界面整改后不再持有：统计、表库词条、任务通道
    assert "statistics:view" not in p.permissions
    assert "form_entry:view" not in p.permissions
    assert "task:publish" not in p.permissions


def test_college_admin_scope_and_partial_permissions() -> None:
    p = _principal("COLLEGE_ADMIN")
    assert p.data_scope == DataScope.COLLEGE
    # 学院管理员可删用户，但不可删组织。
    assert "user:delete" in p.permissions
    assert "department:delete" in p.permissions
    assert "task:publish" in p.permissions


def test_super_admin_gets_all_permissions() -> None:
    p = _principal("SUPER_ADMIN")
    assert p.is_super is True
    assert p.data_scope == DataScope.ALL
    assert p.permissions == set(ALL_PERMISSION_CODES)
    assert "archive:purge" in p.permissions
    assert "system:config" in p.permissions


def test_department_admin_cannot_export_stats() -> None:
    p = _principal("DEPARTMENT_ADMIN")
    assert p.data_scope == DataScope.DEPARTMENT
    assert "statistics:export" not in p.permissions
    assert "archive:create" in p.permissions
    assert "role:view" not in p.permissions


def test_multi_role_unions_permissions_and_org_scope() -> None:
    # 教研室管理员 + 教师：权限取并集；数据范围由**组织节点**（教研室）推导为 DEPARTMENT。
    roles = [
        _Role(
            "DEPARTMENT_ADMIN",
            _ROLE_SCOPE["DEPARTMENT_ADMIN"],
            ROLE_PERMISSIONS["DEPARTMENT_ADMIN"],
        ),
        _Role("TEACHER", _ROLE_SCOPE["TEACHER"], ROLE_PERMISSIONS["TEACHER"]),
    ]
    p = build_principal(_User(roles, college_id=10, department_id=20))
    assert p.data_scope == DataScope.DEPARTMENT
    assert "task:manage" in p.permissions  # 来自 DEPARTMENT_ADMIN
    assert "archive:create" in p.permissions  # 两者都有
    # DEPARTMENT_ADMIN 与 TEACHER 均不持有统计导出权限。
    assert "statistics:export" not in p.permissions


def test_disabled_role_is_excluded() -> None:
    # 8.15 验收 P0-1：全部角色被停用 → 无活动角色 → 拒绝构建主体（登录/令牌即刻失效）
    import pytest

    from app.core.errors import BusinessError

    role = _Role("TEACHER", "SELF", ROLE_PERMISSIONS["TEACHER"], status=0)
    with pytest.raises(BusinessError):
        build_principal(_User([role]))


def test_widen_data_scope() -> None:
    assert widen_data_scope([DataScope.SELF, DataScope.DEPARTMENT]) == DataScope.DEPARTMENT
    assert widen_data_scope([DataScope.COLLEGE, DataScope.ALL]) == DataScope.ALL
    assert widen_data_scope([]) == DataScope.SELF


def test_principal_has_permission_require_all() -> None:
    p = _principal("COLLEGE_ADMIN")
    assert p.has_permission("user:delete") is True
    # 需要全部满足：COLLEGE_ADMIN 没有 department:delete。
    assert p.has_permission("user:delete", "department:delete", require_all=True) is True
    # 任一满足：两者有其一即可。
    assert p.has_permission("user:delete", "department:delete", require_all=False) is True
    assert p.has_permission() is True  # 空条件视为通过


# 13 场景权限矩阵：与 docs/rbac.md 角色权限矩阵一致。
_MATRIX = [
    ("SUPER_ADMIN", "archive:purge", True),
    ("SUPER_ADMIN", "system:config", True),
    # Phase 65 教师端权限改造：user:view 撤（仅放行查本人）；archive 写权限因手动上传保留
    ("TEACHER", "user:view", False),
    ("TEACHER", "archive_category:view", True),
    ("TEACHER", "statistics:view", False),
    ("TEACHER", "form_entry:view", False),
    ("TEACHER", "maintenance:self:submit", True),
    ("TEACHER", "archive:create", True),
    ("TEACHER", "archive:restore", False),
    ("COLLEGE_ADMIN", "department:delete", True),
    ("COLLEGE_ADMIN", "user:delete", True),
    ("COLLEGE_ADMIN", "statistics:export", True),
    ("DEPARTMENT_ADMIN", "role:view", False),
    ("DEPARTMENT_ADMIN", "statistics:export", False),
    ("DEPARTMENT_ADMIN", "archive:create", True),
    ("TEACHER", "task:publish", False),
    ("COLLEGE_ADMIN", "task:publish", True),
]


def test_permission_matrix() -> None:
    for role_code, perm, expected in _MATRIX:
        p = _principal(role_code)
        assert p.has_permission(perm) is expected, f"{role_code} {perm}"
