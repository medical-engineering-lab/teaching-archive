"""Phase 23 阶段二守卫：审核体系独立化（整改方案 v5 第 4 章）。

覆盖 4.4 解析算法、4.5 通知改造、4.9 兜底告警、4.11 安全规则。
沿用本项目测试风格：纯函数直测 + 仓储打桩（不起真实数据库）。
服务层对 repo/service 函数是 `await` 的，故所有桩必须是 async。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, DepartmentType, ReviewTargetType
from app.repositories import category_repository, review_grant_repository as repo, system_config_repository
from app.services import review_grant_service as service
import app.services.task_service as task_service


def _principal(user_id: int = 1, roles: tuple[str, ...] = ("SUPER_ADMIN",)) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=list(roles),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.ALL,
        is_super="SUPER_ADMIN" in roles,
    )


def _async_return(value):
    """包一个 async 桩：忽略参数，返回给定值。"""

    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


# --------------------------------------------------------------------------- #
# 4.4 解析算法
# --------------------------------------------------------------------------- #
class _FakeSession:
    """最小可用 session：business_today 会读 SystemConfig（业务时区）。"""

    @staticmethod
    async def scalar(stmt):  # noqa: ANN001, ANN205
        return None

    @staticmethod
    async def scalars(stmt):  # noqa: ANN001, ANN205
        class _R:
            @staticmethod
            def all():  # noqa: ANN202
                return []

        return _R()

    @staticmethod
    async def execute(stmt):  # noqa: ANN001, ANN205
        class _R2:
            @staticmethod
            def all():  # noqa: ANN202
                return []

            @staticmethod
            def scalar_one_or_none():  # noqa: ANN202
                return None

        return _R2()


def test_level_of_uses_highest_role() -> None:
    assert service.level_of(["TEACHER"]) == 1
    assert service.level_of(["TEACHER", "DEPARTMENT_ADMIN"]) == 2
    assert service.level_of(["COLLEGE_ADMIN", "TEACHER"]) == 3
    assert service.level_of(["SUPER_ADMIN"]) == 4


def test_resolve_review_org_by_level() -> None:
    assert service.resolve_review_org(1, 10, 20) == 20           # 教师 → 教研室
    assert service.resolve_review_org(2, 10, 20) == 10           # 教研室管理员 → 学院
    assert service.resolve_review_org(3, 10, 20) == service.SUPER_POOL
    assert service.resolve_review_org(4, 10, 20) is None         # 超管 → 免审


def test_teacher_submission_goes_to_department_reviewer(monkeypatch) -> None:
    """教师提交 → 教研室节点上的审核人（v2：不再有超管兜底）。"""
    async def _scope(s, **kw):  # noqa: ANN001, ANN202
        return [42] if kw.get("org_id") == 20 else []

    monkeypatch.setattr(repo, "active_scope_grantee_ids", _scope)

    missing: list[int] = []

    async def on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        missing.append(org_id)

    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["TEACHER"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=7,
        on_missing=on_missing,
    ))
    assert reviewers == [42]
    assert missing == []


def test_teacher_falls_up_to_college_when_room_unset(monkeypatch) -> None:
    """v2 跳级：教研室未设授权 → 直接上溯学院级（不是兜底给超管）。"""
    async def _scope(s, **kw):  # noqa: ANN001, ANN202
        return [88] if kw.get("org_id") == 10 else []

    monkeypatch.setattr(repo, "active_scope_grantee_ids", _scope)

    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["TEACHER"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=None,
    ))
    assert reviewers == [88]


def test_department_admin_submission_goes_to_college(monkeypatch) -> None:
    seen: dict[str, int] = {}

    async def _fake(s, **kw):  # noqa: ANN001, ANN202
        seen["org_id"] = kw["org_id"]
        return [88]

    monkeypatch.setattr(repo, "active_scope_grantee_ids", _fake)
    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["DEPARTMENT_ADMIN"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=None,
    ))
    assert seen["org_id"] == 10  # 学院节点
    assert reviewers == [88]


def test_college_admin_submission_is_exempt(monkeypatch) -> None:
    """v2：学院管理员具终审权，不再上交超管（即使配了超管授权也不收件）。"""
    monkeypatch.setattr(service, "super_admin_ids", _async_return([1, 2]))
    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["COLLEGE_ADMIN"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=None,
    ))
    assert reviewers == []


def test_super_admin_submission_is_exempt(monkeypatch) -> None:
    """超管提交 → 免审直通，且不触发缺人告警。"""
    missing: list[int] = []

    async def on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        missing.append(org_id)

    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["SUPER_ADMIN"],
        college_id=10,
        department_id=20,
        submitter_id=99,
        responsible_user_id=None,
        on_missing=on_missing,
    ))
    assert reviewers == []
    assert missing == []


def test_self_submission_excluded(monkeypatch) -> None:
    """审核人不得是提交人或负责人。"""
    monkeypatch.setattr(repo, "active_grantee_ids", _async_return([7, 42]))
    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["TEACHER"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=7,
    ))
    assert reviewers == [42]


def test_missing_reviewer_is_exempt_not_fallback(monkeypatch) -> None:
    """v2：未配审核人 → **免审直通，无超管兜底**；仍触发一次 on_missing（fallback 为空）。"""
    monkeypatch.setattr(repo, "active_scope_grantee_ids", _async_return([]))
    monkeypatch.setattr(repo, "active_grantee_ids", _async_return([]))
    monkeypatch.setattr(service, "super_admin_ids", _async_return([1]))

    alerts: list[int] = []
    fallbacks: list[list[int]] = []

    async def on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        alerts.append(org_id)
        fallbacks.append(list(fallback))

    reviewers = asyncio.run(service.resolve_reviewers(
        _FakeSession(),
        roles=["TEACHER"],
        college_id=10,
        department_id=20,
        submitter_id=7,
        responsible_user_id=None,
        on_missing=on_missing,
    ))
    assert reviewers == []          # 不再兜底给超管
    assert alerts == [20]
    assert fallbacks == [[]]


# --------------------------------------------------------------------------- #
# 4.11 安全规则
# --------------------------------------------------------------------------- #
def test_only_super_admin_can_manage(monkeypatch) -> None:
    with pytest.raises(Exception) as exc:  # noqa: B017, PT011
        asyncio.run(service.create_grant(
            _FakeSession(),
            principal=_principal(2, roles=("COLLEGE_ADMIN",)),
            grantee_user_id=5,
            org_id=10,
            target_type=str(ReviewTargetType.TASK_ITEM),
        ))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_invalid_target_type_rejected() -> None:
    with pytest.raises(Exception) as exc:  # noqa: B017, PT011
        asyncio.run(service.create_grant(
            _FakeSession(),
            principal=_principal(1),
            grantee_user_id=5,
            org_id=10,
            target_type="WHATEVER",
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_effective_window_inverted_rejected() -> None:
    with pytest.raises(Exception) as exc:  # noqa: B017, PT011
        asyncio.run(service.create_grant(
            _FakeSession(),
            principal=_principal(1),
            grantee_user_id=5,
            org_id=10,
            target_type=str(ReviewTargetType.ARCHIVE),
            effective_from=dt.date(2027, 1, 1),
            effective_to=dt.date(2026, 1, 1),
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_duplicate_grant_rejected(monkeypatch) -> None:
    monkeypatch.setattr(repo, "exists_active", _async_return(True))
    with pytest.raises(Exception) as exc:  # noqa: B017, PT011
        asyncio.run(service.create_grant(
            _FakeSession(),
            principal=_principal(1),
            grantee_user_id=5,
            org_id=10,
            target_type=str(ReviewTargetType.TASK_ITEM),
        ))
    assert exc.value.code == int(ErrorCode.CONFLICT)


def test_teacher_grantee_rejected(monkeypatch) -> None:
    """教师不能被设为审核人 —— 只有学院管理员 / 教研室管理员可以。"""
    monkeypatch.setattr(service, "_department_type", _async_return(str(DepartmentType.ROOM)))
    monkeypatch.setattr(service, "_role_codes_of_user", _async_return(["TEACHER"]))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            service.create_grant(
                _FakeSession(),
                principal=_principal(1),
                grantee_user_id=5,
                org_id=10,
                target_type=str(ReviewTargetType.TASK_ITEM),
                scope_level="ROOM_TEACHER",
            )
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "学院管理员或教研室管理员" in exc.value.message


def test_grant_created_and_audited(monkeypatch) -> None:
    monkeypatch.setattr(repo, "exists_active", _async_return(False))
    # 2026-10-03：旧的 `service._org_exists` 桩已过期（组织校验重构为
    # `_validate_grant_org` → `_department_type` + `_role_codes_of_user`），
    # 该桩会让 monkeypatch 抛 AttributeError。改为按新实现打桩：
    # 组织为教研室节点、被授权人为教研室管理员 → 角色与层级校验通过。
    monkeypatch.setattr(service, "_department_type", _async_return(str(DepartmentType.ROOM)))
    monkeypatch.setattr(service, "_role_codes_of_user", _async_return(["DEPARTMENT_ADMIN"]))

    captured: dict = {}

    async def _create(s, **fields):  # noqa: ANN001, ANN202
        captured.update(fields)
        return SimpleNamespace(id=11, **fields)

    monkeypatch.setattr(repo, "create", _create)

    class FakeAudit:
        @staticmethod
        async def create_operation_log(session, **kwargs):  # noqa: ANN205
            captured["audit"] = kwargs
            return None

    import app.repositories.audit_repository as audit_repo

    monkeypatch.setattr(audit_repo, "create_operation_log", FakeAudit.create_operation_log)

    grant = asyncio.run(service.create_grant(
        _FakeSession(),
        principal=_principal(1),
        grantee_user_id=5,
        org_id=10,
        target_type=str(ReviewTargetType.BOTH),
        can_reject=False,
    ))
    assert grant.id == 11
    assert captured["target_type"] == "BOTH"
    assert captured["can_reject"] is False
    assert captured["granted_by"] == 1
    assert captured["audit"]["module"] == "review_grant"


# --------------------------------------------------------------------------- #
# 4.9 体检页
# --------------------------------------------------------------------------- #
def _fake_session(rows) -> object:
    class FakeResult:
        def __init__(self, r):  # noqa: ANN204
            self._rows = r

        def all(self):  # noqa: ANN201
            return self._rows

    class FakeSession:
        async def execute(self, stmt):  # noqa: ANN001, ANN201
            return FakeResult(rows)

    return FakeSession()


def test_health_lists_orgs_without_reviewer(monkeypatch) -> None:
    """体检：无授权且上级未声明代审下级的组织要被列出。"""
    monkeypatch.setattr(repo, "grants_for_orgs", _async_return({1: [9]}))
    monkeypatch.setattr(repo, "list_grants", _async_return([]))

    session = _fake_session(
        [(1, "计算机学院", "COLLEGE", None), (2, "软件教研室", "ROOM", 1)]
    )
    missing = asyncio.run(service.missing_reviewer_orgs(session))
    assert [item["org_id"] for item in missing] == [2]


def test_health_skips_org_covered_by_parent(monkeypatch) -> None:
    monkeypatch.setattr(repo, "grants_for_orgs", _async_return({1: [9]}))
    monkeypatch.setattr(
        repo, "list_grants", _async_return([SimpleNamespace(also_handles_lower=True)])
    )

    session = _fake_session(
        [(1, "计算机学院", "COLLEGE", None), (2, "软件教研室", "ROOM", 1)]
    )
    missing = asyncio.run(service.missing_reviewer_orgs(session))
    assert missing == []  # 上级声明代审下级 → 视为已覆盖


# --------------------------------------------------------------------------- #
# 4.7 任务生成前置校验（验收 #8：缺审核人 → 阻断并列出清单）
# --------------------------------------------------------------------------- #
def _pair(college_id: int = 10, room_id: int = 20) -> tuple[Any, Any]:
    return (SimpleNamespace(id=college_id), SimpleNamespace(id=room_id))


def _cat(cat_id: int = 1, form_frequency: str = "annual") -> Any:
    return SimpleNamespace(id=cat_id, form_frequency=form_frequency)


def _required(req: bool) -> Any:
    return lambda reqs, *, college_id, department_id: SimpleNamespace(required=req)


def test_precheck_blocks_when_reviewer_missing(monkeypatch) -> None:
    """验收 #8：开启开关后，受影响组织缺审核人 → 阻断并列出组织名。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(True))
    monkeypatch.setattr(category_repository, "list_requirements", _async_return([object()]))
    monkeypatch.setattr(task_service, "resolve_requirement", _required(True))
    monkeypatch.setattr(service, "missing_reviewer_orgs", _async_return([
        {"org_id": 10, "org_name": "计算机学院", "org_type": "COLLEGE", "target_type": "TASK_ITEM"},
    ]))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(task_service._review_chain_precheck(
            _FakeSession(),
            pairs=[_pair()],
            categories=[_cat()],
            year=2026,
            requirement_cache={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "计算机学院" in exc.value.message


def test_precheck_skips_when_config_disabled(monkeypatch) -> None:
    """开关默认关闭：即使缺人也不阻断，且不触发体检查询。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(False))
    called = {"missing": False}

    async def _missing(s, tt):  # noqa: ANN001, ANN202
        called["missing"] = True
        return []

    monkeypatch.setattr(service, "missing_reviewer_orgs", _missing)
    asyncio.run(task_service._review_chain_precheck(
        _FakeSession(),
        pairs=[_pair()],
        categories=[_cat()],
        year=2026,
        requirement_cache={},
    ))
    assert not called["missing"]


def test_precheck_passes_when_all_covered(monkeypatch) -> None:
    """开关开启且所有受影响组织已配置审核人 → 放行（不抛异常）。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(True))
    monkeypatch.setattr(category_repository, "list_requirements", _async_return([object()]))
    monkeypatch.setattr(task_service, "resolve_requirement", _required(True))
    monkeypatch.setattr(service, "missing_reviewer_orgs", _async_return([]))

    asyncio.run(task_service._review_chain_precheck(
        _FakeSession(),
        pairs=[_pair()],
        categories=[_cat()],
        year=2026,
        requirement_cache={},
    ))  # 不抛异常即通过


def test_precheck_ignores_missing_orgs_not_affected(monkeypatch) -> None:
    """缺人的组织若不在本次受影响范围内 → 不阻断。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(True))
    monkeypatch.setattr(category_repository, "list_requirements", _async_return([object()]))
    monkeypatch.setattr(task_service, "resolve_requirement", _required(True))
    monkeypatch.setattr(service, "missing_reviewer_orgs", _async_return([
        {"org_id": 999, "org_name": "不相干学院", "org_type": "COLLEGE", "target_type": "TASK_ITEM"},
    ]))

    asyncio.run(task_service._review_chain_precheck(
        _FakeSession(),
        pairs=[_pair()],
        categories=[_cat()],
        year=2026,
        requirement_cache={},
    ))  # 受影响组织 10/20 未被列出 → 放行


def test_precheck_ignores_non_required_categories(monkeypatch) -> None:
    """学年要求 not required → 不产生受影响组织，绝不误阻断。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(True))
    monkeypatch.setattr(category_repository, "list_requirements", _async_return([object()]))
    monkeypatch.setattr(task_service, "resolve_requirement", _required(False))
    called = {"missing": False}

    async def _missing(s, tt):  # noqa: ANN001, ANN202
        called["missing"] = True
        return [{"org_id": 10, "org_name": "计算机学院", "org_type": "COLLEGE", "target_type": "TASK_ITEM"}]

    monkeypatch.setattr(service, "missing_reviewer_orgs", _missing)
    asyncio.run(task_service._review_chain_precheck(
        _FakeSession(),
        pairs=[_pair()],
        categories=[_cat()],
        year=2026,
        requirement_cache={},
    ))
    assert not called["missing"]  # 无受影响组织 → 不查体检、不阻断


def test_precheck_ignores_manual_frequency(monkeypatch) -> None:
    """on_change / first 等手动周期不自动生成 → 不影响，不乱阻断。"""
    monkeypatch.setattr(system_config_repository, "get_effective", _async_return(True))
    req_called = {"v": False}

    async def _list(s, cid, year=None):  # noqa: ANN001, ANN202
        req_called["v"] = True
        return [object()]

    monkeypatch.setattr(category_repository, "list_requirements", _list)
    monkeypatch.setattr(task_service, "resolve_requirement", _required(True))
    missing_called = {"v": False}

    async def _missing(s, tt):  # noqa: ANN001, ANN202
        missing_called["v"] = True
        return []

    monkeypatch.setattr(service, "missing_reviewer_orgs", _missing)
    asyncio.run(task_service._review_chain_precheck(
        _FakeSession(),
        pairs=[_pair()],
        categories=[_cat(form_frequency="on_change")],
        year=2026,
        requirement_cache={},
    ))
    assert req_called["v"] is True   # 仍会判断 required
    assert not missing_called["v"]   # 无受影响组织 → 不查体检
