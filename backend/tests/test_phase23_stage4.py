"""Phase 23 阶段四 4.1 守卫：人员删除 + 上级管理下级 + 提权防护（整改方案 v5 第 6 章）。

覆盖：权限集合子集（授予角色）、不能操作更高权限人员、不能操作超管、
不能改自己的角色/状态、名下有未完成工作 → 删除被拒（409）。
沿用本项目测试风格：服务内部助手打桩，不起真实数据库；桩必须是 async。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.auth import Principal, build_principal, resolve_org_data_scope
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, OrgPosition
from app.repositories import (
    archive_repository,
    organization_repository,
    review_grant_repository,
    role_repository,
    task_repository,
    user_repository,
)
from app.schemas.organization import OrgPositionItem, OrgPositionsUpdate
from app.schemas.users import UserRolesUpdate, UserStatusUpdate
from app.services import organization_service, user_service


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _super() -> Principal:
    return Principal(
        user_id=1, username="admin", real_name="管理员",
        college_id=None, department_id=None, roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES), data_scope=DataScope.ALL, is_super=True,
    )


def _college(user_id: int = 2) -> Principal:
    return Principal(
        user_id=user_id, username="ca", real_name="院管理员",
        college_id=10, department_id=None, roles=("COLLEGE_ADMIN",),
        permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]), data_scope=DataScope.COLLEGE,
    )


def _dept(user_id: int = 3) -> Principal:
    return Principal(
        user_id=user_id, username="da", real_name="室管理员",
        college_id=10, department_id=20, roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]), data_scope=DataScope.DEPARTMENT,
    )


def _user(uid: int = 9, *, college_id: int = 10, department_id: int = 20) -> SimpleNamespace:
    return SimpleNamespace(
        id=uid, username=f"u{uid}", real_name="目标", college_id=college_id,
        department_id=department_id, status=1, deleted_at=None,
    )


def _async_return(value):
    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


def _stub_roles(monkeypatch, role_codes: list[str]) -> None:
    monkeypatch.setattr(
        user_repository,
        "roles_for_users",
        _async_return(
            {
                9: [
                    SimpleNamespace(id=i + 1, code=c, name=c, data_scope="SELF")
                    for i, c in enumerate(role_codes)
                ]
            }
        ),
    )


def _stub_role_perms(monkeypatch, perms: list[str]) -> None:
    monkeypatch.setattr(
        role_repository, "permissions_for_role",
        _async_return([SimpleNamespace(code=p) for p in perms]),
    )


# --------------------------------------------------------------------------- #
# 提权防护：不能操作更高权限人员 / 超管
# --------------------------------------------------------------------------- #
def test_cannot_operate_super_admin(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["SUPER_ADMIN"])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_not_higher_privilege(object(), _college(), _user()))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_custom_unknown_role_permission_check_still_blocks(monkeypatch) -> None:
    """自定义角色没有固定等级 → 继续按权限集合判断。"""
    _stub_roles(monkeypatch, ["CUSTOM_HIGH"])
    _stub_role_perms(monkeypatch, ["system:config"])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_not_higher_privilege(object(), _college(), _user()))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_college_admin_can_operate_teacher(monkeypatch) -> None:
    """学院管理员可管理本院教师，即使教师有管理员没有的 notification:view。"""
    _stub_roles(monkeypatch, ["TEACHER"])
    _stub_role_perms(monkeypatch, ["notification:view"])
    asyncio.run(user_service._ensure_not_higher_privilege(object(), _college(), _user()))  # 不抛


def test_department_admin_can_operate_teacher(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["TEACHER"])
    asyncio.run(user_service._ensure_not_higher_privilege(object(), _dept(), _user()))  # 不抛


def test_college_admin_can_operate_department_admin(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["DEPARTMENT_ADMIN"])
    asyncio.run(user_service._ensure_not_higher_privilege(object(), _college(), _user()))  # 不抛


def test_department_admin_cannot_operate_peer(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["DEPARTMENT_ADMIN"])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_not_higher_privilege(object(), _dept(), _user()))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_college_admin_cannot_operate_peer(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["COLLEGE_ADMIN"])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_not_higher_privilege(object(), _college(), _user()))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_super_operates_anyone(monkeypatch) -> None:
    _stub_roles(monkeypatch, ["SUPER_ADMIN"])
    asyncio.run(user_service._ensure_not_higher_privilege(object(), _super(), _user()))  # 不抛


# --------------------------------------------------------------------------- #
# 提权防护：只能授予「权限集合 ⊆ 自己权限集合」的角色
# --------------------------------------------------------------------------- #
def test_department_admin_cannot_assign_college_admin() -> None:
    """验收 #5：教研室管理员把下属提成学院管理员 → 拒。"""
    roles = [SimpleNamespace(id=1, code="COLLEGE_ADMIN")]
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_assignable(object(), _dept(), roles))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_college_admin_cannot_assign_out_of_scope_permission(monkeypatch) -> None:
    """自定义角色含超出自己权限的码 → 拒。"""
    _stub_role_perms(monkeypatch, ["system:config"])
    roles = [SimpleNamespace(id=7, code="CUSTOM_READONLY")]
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_assignable(object(), _college(), roles))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_college_admin_can_assign_teacher(monkeypatch) -> None:
    _stub_role_perms(monkeypatch, ["archive:view", "statistics:view"])
    roles = [SimpleNamespace(id=4, code="TEACHER")]
    asyncio.run(user_service._ensure_assignable(object(), _college(), roles))  # 不抛


def test_only_super_can_assign_super(monkeypatch) -> None:
    roles = [SimpleNamespace(id=1, code="SUPER_ADMIN")]
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service._ensure_assignable(object(), _college(), roles))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 不能修改自己的角色 / 状态（防自我提权）
# --------------------------------------------------------------------------- #
def test_cannot_change_own_roles(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=1)))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service.set_roles(
            object(), principal=_super(), user_id=1,
            payload=UserRolesUpdate(role_ids=[1]), meta={},
        ))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_cannot_change_own_status(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=1)))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service.set_status(
            object(), principal=_super(), user_id=1,
            payload=UserStatusUpdate(status=0), meta={},
        ))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 删除保护
# --------------------------------------------------------------------------- #
def test_cannot_delete_self(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=1)))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service.delete_user(object(), principal=_super(), user_id=1, meta={}))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_cannot_delete_super_admin(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=9)))
    _stub_roles(monkeypatch, ["SUPER_ADMIN"])
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service.delete_user(object(), principal=_college(), user_id=9, meta={}))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_delete_blocked_by_unfinished_work(monkeypatch) -> None:
    """验收 #6：名下有未完成任务项/未归档档案 → 409 提示先交接。"""
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=9)))
    monkeypatch.setattr(user_service, "_ensure_not_higher_privilege", _async_return(None))
    monkeypatch.setattr(task_repository, "count_unfinished_items_for_user", _async_return(2))
    monkeypatch.setattr(archive_repository, "count_unarchived_for_user", _async_return(1))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(user_service.delete_user(object(), principal=_super(), user_id=9, meta={}))
    assert exc.value.code == int(ErrorCode.CONFLICT)
    assert "交接" in exc.value.message


def test_delete_success(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=9)))
    monkeypatch.setattr(user_service, "_ensure_not_higher_privilege", _async_return(None))
    monkeypatch.setattr(task_repository, "count_unfinished_items_for_user", _async_return(0))
    monkeypatch.setattr(archive_repository, "count_unarchived_for_user", _async_return(0))
    deleted: list[int] = []

    async def _soft_delete(session, user):  # noqa: ANN001, ANN202
        deleted.append(user.id)

    monkeypatch.setattr(user_repository, "soft_delete", _soft_delete)

    audits: list[str] = []

    async def _audit(session, principal, op, user, *, detail, meta):  # noqa: ANN001, ANN202
        audits.append(str(op))

    monkeypatch.setattr(user_service, "_audit", _audit)

    asyncio.run(user_service.delete_user(object(), principal=_super(), user_id=9, meta={}))
    assert deleted == [9]
    assert audits == ["DELETE"]


# --------------------------------------------------------------------------- #
# 4.2 组织编码规则（格式 + 归一化）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("code", ["CS", "C1", "CS-SE", "C-JX-01", "FL_2026"])
def test_org_code_valid(code: str) -> None:
    assert organization_service.validate_org_code(code) == code


def test_org_code_normalizes_whitespace() -> None:
    assert organization_service.validate_org_code("  CS  ") == "CS"


@pytest.mark.parametrize("code", ["A", "1111111", "0000000", "12314", "", "C S", "CS!", "-CS", "CS@"])
def test_org_code_invalid(code: str) -> None:
    with pytest.raises(BusinessError) as exc:
        organization_service.validate_org_code(code)
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


# --------------------------------------------------------------------------- #
# 4.2b 组织岗位（声明性元数据）
# --------------------------------------------------------------------------- #
def _node(org_id: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        id=org_id, parent_id=None, type="COLLEGE", name="本院", code="C10",
        status=1, sort_order=0,
    )


def _stub_node(monkeypatch) -> None:
    monkeypatch.setattr(organization_service, "_get_node", _async_return(_node()))
    monkeypatch.setattr(organization_service, "_ensure_manage_scope", lambda p, n: None)


def test_replace_positions_rejects_duplicate(monkeypatch) -> None:
    _stub_node(monkeypatch)
    monkeypatch.setattr(
        organization_repository, "get_user_by_id", _async_return(SimpleNamespace(id=5))
    )
    payload = OrgPositionsUpdate(
        items=[
            OrgPositionItem(position=OrgPosition.FILLER, user_id=5),
            OrgPositionItem(position=OrgPosition.FILLER, user_id=5),
        ]
    )
    with pytest.raises(BusinessError) as exc:
        asyncio.run(organization_service.replace_positions(
            object(), principal=_super(), org_id=10, payload=payload, meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_replace_positions_rejects_missing_user(monkeypatch) -> None:
    _stub_node(monkeypatch)
    monkeypatch.setattr(organization_repository, "get_user_by_id", _async_return(None))
    payload = OrgPositionsUpdate(
        items=[OrgPositionItem(position=OrgPosition.REVIEWER1, user_id=99)]
    )
    with pytest.raises(BusinessError) as exc:
        asyncio.run(organization_service.replace_positions(
            object(), principal=_super(), org_id=10, payload=payload, meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_replace_positions_success(monkeypatch) -> None:
    _stub_node(monkeypatch)
    monkeypatch.setattr(organization_repository, "get_user_by_id", _async_return(SimpleNamespace(id=5)))
    cleared: list[int] = []
    added: list[tuple[str, int, bool]] = []

    async def _clear(session, department_id):  # noqa: ANN001, ANN202
        cleared.append(department_id)

    async def _add(session, *, department_id, position, user_id, is_agent=False, remark=None):  # noqa: ANN001, ANN202
        added.append((position, user_id, is_agent))

    monkeypatch.setattr(organization_repository, "clear_positions", _clear)
    monkeypatch.setattr(organization_repository, "add_position", _add)
    monkeypatch.setattr(organization_service, "_position_reads", _async_return([]))

    async def _audit(*a, **k):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(organization_service, "_audit", _audit)

    payload = OrgPositionsUpdate(
        items=[
            OrgPositionItem(position=OrgPosition.FILLER, user_id=5),
            OrgPositionItem(position=OrgPosition.REVIEWER1, user_id=6, is_agent=True),
        ]
    )
    asyncio.run(organization_service.replace_positions(
        object(), principal=_super(), org_id=10, payload=payload, meta={},
    ))
    assert cleared == [10]
    assert added == [("FILLER", 5, False), ("REVIEWER1", 6, True)]


# --------------------------------------------------------------------------- #
# 4.6 有效权限预览（多角色并集）
# --------------------------------------------------------------------------- #
def test_effective_permissions_union(monkeypatch) -> None:
    monkeypatch.setattr(user_service, "_get_user", _async_return(_user(uid=9)))
    monkeypatch.setattr(user_service, "_ensure_user_manage_scope", lambda p, u: None)
    _stub_roles(monkeypatch, ["TEACHER", "COLLEGE_ADMIN"])  # 角色 id 1 / 2

    async def _perms(session, role_id):  # noqa: ANN001, ANN202
        # 2026-10-03：角色桩补 `name`——`effective_permissions` 组装 EffectivePermissionRead
        # 同时读 code 与 name，旧桩只有 code 会抛 AttributeError。
        return [
            SimpleNamespace(
                id=role_id,
                code="archive:view" if role_id == 1 else "user:view",
                name="查看档案" if role_id == 1 else "查看人员",
                module="archive" if role_id == 1 else "user",
                action="view",
            )
        ]

    monkeypatch.setattr(role_repository, "permissions_for_role", _perms)
    monkeypatch.setattr(review_grant_repository, "list_grants", _async_return([]))

    class _FakeResult:
        @staticmethod
        def all():
            return {}

    class _FakeSession:
        @staticmethod
        async def execute(_stmt):
            # 组织名反查（organization_repository.get_names）是新增调用，桩要能跑
            return _FakeResult()

    out = asyncio.run(
        user_service.effective_permissions(_FakeSession(), principal=_super(), user_id=9)
    )
    assert set(out.permissions) == {"archive:view", "user:view"}  # 并集
    assert out.is_super is False
    assert {s.role_code for s in out.scopes} == {"TEACHER", "COLLEGE_ADMIN"}
    assert out.review_grants == []


# --------------------------------------------------------------------------- #
# 4.4 数据范围：自动推导 + 例外覆盖
# --------------------------------------------------------------------------- #
def test_resolve_data_scope_derivation() -> None:
    teacher = [SimpleNamespace(code="TEACHER")]
    super_role = [SimpleNamespace(code="SUPER_ADMIN")]

    assert user_service.resolve_data_scope(_user(), super_role, []).derived_scope == "ALL"

    # 2026-10-03：层级只降不升——教师恒 SELF（即使挂在教研室 id=20 也不放大成整室），
    # derived_org_id 取用户自身 id。详见 docs/rbac.md §2。
    r = user_service.resolve_data_scope(_user(), teacher, [])
    assert (r.derived_scope, r.derived_org_id, r.has_exception) == ("SELF", 9, False)

    # 教师角色上限就是 SELF：只挂学院也不会被抬成 COLLEGE（层级只降不升）
    only_college = SimpleNamespace(id=9, college_id=10, department_id=None)
    assert user_service.resolve_data_scope(only_college, teacher, []).derived_scope == "SELF"

    none = SimpleNamespace(id=9, college_id=None, department_id=None)
    assert user_service.resolve_data_scope(none, teacher, []).derived_scope == "SELF"

    exc = [SimpleNamespace(org_id=77, include_descendants=True, access="READ", remark="督导")]
    r2 = user_service.resolve_data_scope(_user(), teacher, exc)
    assert r2.has_exception is True
    assert r2.scopes[0].org_id == 77
    assert r2.scopes[0].access == "READ"


# --------------------------------------------------------------------------- #
# 4.4 收尾：推导落地 + 例外 enforcement
# --------------------------------------------------------------------------- #
def test_resolve_org_data_scope_pure() -> None:
    assert resolve_org_data_scope(is_super=True, role_codes=["SUPER_ADMIN"], college_id=None, department_id=None) == DataScope.ALL
    assert (
        resolve_org_data_scope(is_super=False, role_codes=["DEPARTMENT_ADMIN"], college_id=10, department_id=20)
        == DataScope.DEPARTMENT
    )
    assert (
        resolve_org_data_scope(is_super=False, role_codes=["COLLEGE_ADMIN"], college_id=10, department_id=None)
        == DataScope.COLLEGE
    )
    assert resolve_org_data_scope(is_super=False, role_codes=["TEACHER"], college_id=None, department_id=None) == DataScope.SELF


def _principal_with_exceptions(*, college_id: int | None, department_id: int | None, exceptions: tuple[int, ...]):
    return Principal(
        user_id=2,
        username="ca",
        real_name="院管理员",
        college_id=college_id,
        department_id=department_id,
        roles=("COLLEGE_ADMIN",),
        permissions=frozenset(),
        # 2026-10-03：修正过期桩——上面 roles 声明的是 COLLEGE_ADMIN，这里却按 TEACHER
        # 推导，导致 data_scope 恒为 SELF（resolve_org_data_scope 只降不升），
        # 后续「学院管理员」断言全部失配。两处必须一致。
        data_scope=resolve_org_data_scope(
            is_super=False,
            role_codes=["COLLEGE_ADMIN"],
            college_id=college_id,
            department_id=department_id,
        ),
        scope_exception_org_ids=exceptions,
    )


def test_build_principal_derives_scope_and_loads_exceptions() -> None:
    role = SimpleNamespace(
        code="COLLEGE_ADMIN", status=1, deleted_at=None, permissions=[], data_scope="COLLEGE"
    )
    user = SimpleNamespace(
        id=9, username="u", real_name="n", college_id=10, department_id=None,
        roles=[role], scopes=[SimpleNamespace(org_id=77, deleted_at=None)],
        password_changed_at=None, must_change_password=False,
    )
    p = build_principal(user)
    assert p.data_scope == DataScope.COLLEGE  # 由组织节点推导
    assert p.scope_exception_org_ids == (77,)
    assert p.allows_org(org_id=77) is True
    assert p.allows_org(org_id=78, parent_id=77) is True  # 例外节点的直接子节点
    assert p.allows_org(org_id=99) is False


def test_college_read_filter_includes_exceptions() -> None:
    principal = _principal_with_exceptions(college_id=10, department_id=None, exceptions=(77,))
    assert organization_service.college_read_filter(principal) == {"scope_org_ids": [10, 77]}


def test_ensure_manage_scope_rejects_exception_node(monkeypatch) -> None:
    principal = _principal_with_exceptions(college_id=10, department_id=None, exceptions=(77,))
    with pytest.raises(BusinessError):
        organization_service._ensure_manage_scope(principal, SimpleNamespace(id=77, parent_id=None))
    with pytest.raises(BusinessError):
        organization_service._ensure_manage_scope(principal, SimpleNamespace(id=78, parent_id=77))
    with pytest.raises(BusinessError):
        organization_service._ensure_manage_scope(principal, SimpleNamespace(id=99, parent_id=None))


def test_user_manage_scope_rejects_exception_people(monkeypatch) -> None:
    principal = _principal_with_exceptions(college_id=10, department_id=None, exceptions=(77,))
    # 数据扩充只读：不能编辑例外学院内人员
    with pytest.raises(BusinessError):
        user_service._ensure_user_manage_scope(principal, SimpleNamespace(college_id=77, department_id=None))
    with pytest.raises(BusinessError):
        user_service._ensure_user_manage_scope(
            principal, SimpleNamespace(college_id=99, department_id=None)
        )


# --------------------------------------------------------------------------- #
# 4.4 收尾：全站强制链路接例外
# --------------------------------------------------------------------------- #
def test_visibility_clauses_include_exception_org() -> None:
    from app.services.archive_service import visibility_clauses

    principal = _principal_with_exceptions(college_id=10, department_id=None, exceptions=(77, 88))
    clauses = visibility_clauses(principal)
    kinds = [c.kind for c in clauses]
    assert "exception_org" in kinds  # 守卫：CLAUSE_KINDS 已注册
    exc_values = [c.value for c in clauses if c.kind == "exception_org"]
    assert sorted(exc_values) == [77, 88]
    # 无例外 → 不产生例外子句
    plain = _principal_with_exceptions(college_id=10, department_id=None, exceptions=())
    assert all(c.kind != "exception_org" for c in visibility_clauses(plain))


def test_in_org_range_and_can_view_honor_exceptions() -> None:
    from app.services.archive_service import ArchiveAccessContext, can_view

    principal = _principal_with_exceptions(college_id=10, department_id=20, exceptions=(77,))
    ctx = ArchiveAccessContext(
        college_id=77, department_id=None, uploader_id=999,
        responsible_user_id=999, status="archived",
    )
    assert can_view(principal, ctx) is True
    ctx_out = ArchiveAccessContext(
        college_id=99, department_id=None, uploader_id=999,
        responsible_user_id=999, status="archived",
    )
    assert can_view(principal, ctx_out) is False


def test_task_scope_filter_ignores_expansion() -> None:
    from app.services.task_service import task_scope_filter

    principal = _principal_with_exceptions(college_id=10, department_id=None, exceptions=(77,))
    assert task_scope_filter(principal) == {"college_id": 10}
    plain = _principal_with_exceptions(college_id=10, department_id=None, exceptions=())
    assert task_scope_filter(plain) == {"college_id": 10}
    self_p = _principal_with_exceptions(college_id=None, department_id=None, exceptions=(77,))
    assert task_scope_filter(self_p) == {"has_item_for_user": self_p.user_id}
