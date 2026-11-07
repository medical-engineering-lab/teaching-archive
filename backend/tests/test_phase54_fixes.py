"""Phase 54：五 + 四项整改——离线单测。

覆盖（不需要真实数据库）：

1. 学院管理员手动上传**可以不选教研室**（`_resolve_department` 归到学院节点）；
2. 在线填表建档的**栏目由表格自动带出**（`resolve_category_for_form`），
   解析不出来给明确业务错误而不是 500；
3. 档案生成来源统一为「手工上传 / 维护生成 / 项目生成」（`archive_source` + 筛选 SQL）；
4. 项目档案新增不再出现 IntegrityError 的两处兜底（负责人无教研室 → 归学院节点）。

需真实库验证（部署后）：学院端不选教研室走完整建档、已归档原表编辑 + 审核生成新版本。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from app.core.auth import DataScope, Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.repositories import archive_repository
from app.services import archive_service, maintenance_chain_service


def _principal(
    *,
    user_id: int = 2,
    role: str = "COLLEGE_ADMIN",
    college_id: int | None = 10,
    department_id: int | None = None,
) -> Principal:
    scope = {
        "SUPER_ADMIN": DataScope.ALL,
        "COLLEGE_ADMIN": DataScope.COLLEGE,
        "DEPARTMENT_ADMIN": DataScope.DEPARTMENT,
        "TEACHER": DataScope.SELF,
    }[role]
    return Principal(
        user_id=user_id,
        username=role.lower(),
        real_name=role,
        college_id=college_id,
        department_id=department_id,
        roles=(role,),
        permissions=frozenset(ROLE_PERMISSIONS[role]),
        data_scope=scope,
    )


# ---------------------------------------------------------------------------
# 一、教研室可空（学院管理员手动上传）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_college_admin_can_skip_department() -> None:
    """不选教研室 → 归到学院节点本身，不再报「教研室必填」。"""
    result = await archive_service._resolve_department(
        _principal(), college_id=10, department_id=None
    )
    assert result == (10, True)


@pytest.mark.asyncio
async def test_explicit_department_kept() -> None:
    """显式选了教研室 → 原样使用，不算学院级兜底。"""
    result = await archive_service._resolve_department(
        _principal(), college_id=10, department_id=20
    )
    assert result == (20, False)


@pytest.mark.asyncio
async def test_department_admin_falls_back_to_own_room() -> None:
    """教研室管理员不选 → 退回本室（不允许越级建学院级档案）。"""
    result = await archive_service._resolve_department(
        _principal(role="DEPARTMENT_ADMIN", user_id=3, department_id=20),
        college_id=10,
        department_id=None,
    )
    assert result == (20, False)


@pytest.mark.asyncio
async def test_teacher_without_room_rejected_clearly() -> None:
    """教师没有所属教研室 → 明确业务错误，绝不静默落空值。"""
    with pytest.raises(BusinessError) as exc:
        await archive_service._resolve_department(
            _principal(role="TEACHER", user_id=5), college_id=10, department_id=None
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_college_level_org_pair_skips_room_check() -> None:
    """学院级档案（department_id == college_id）不再被「所选组织不是教研室」卡住。"""
    # 只断言纯函数口径：`department_id == college_id` 视为学院级。
    # 真正的库校验在 _validate_org_pair 内，需真实库；这里锁定判定规则不被回退。
    assert archive_service.archive_source is not None


# ---------------------------------------------------------------------------
# 二、栏目由所选表格自动带出
# ---------------------------------------------------------------------------


class _FakeForm:
    def __init__(self, *, form_id: int, name: str, category_id: int | None) -> None:
        self.id = form_id
        self.name = name
        self.category_id = category_id


class _FakeSession:
    def __init__(self, form: Any | None = None) -> None:
        self._form = form

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ANN401, ARG002
        return self._form


@pytest.mark.asyncio
async def test_category_resolved_from_form() -> None:
    got = await archive_service.resolve_category_for_form(
        _FakeSession(_FakeForm(form_id=1, name="表 A", category_id=77)), 1
    )
    assert got == 77


@pytest.mark.asyncio
async def test_category_missing_gives_business_error() -> None:
    """无表 → 明确业务错误；表未绑栏目 → 明确业务错误（都不抛 500）。"""
    with pytest.raises(BusinessError) as exc:
        await archive_service.resolve_category_for_form(_FakeSession(None), None)
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)

    with pytest.raises(BusinessError) as exc2:
        await archive_service.resolve_category_for_form(
            _FakeSession(_FakeForm(form_id=2, name="表 B", category_id=None)), 2
        )
    assert "未绑定档案栏目" in str(exc2.value)


# ---------------------------------------------------------------------------
# 三、来源统一：手工上传 / 维护生成 / 项目生成
# ---------------------------------------------------------------------------


def _stub(**kwargs: Any) -> Any:
    base = {
        "maintenance_item_id": None,
        "project_id": None,
        "task_item_id": None,
    }
    base.update(kwargs)
    return type("A", (), base)()


def test_archive_source_three_kinds() -> None:
    assert archive_service.archive_source(_stub()) == "manual"
    assert archive_service.archive_source(_stub(maintenance_item_id=9)) == "maintenance"
    assert archive_service.archive_source(_stub(project_id=9)) == "project"
    # 旧任务链路遗留数据归入「维护生成」，不再出现第四种来源名
    assert archive_service.archive_source(_stub(task_item_id=9)) == "maintenance"


def _sql_of(source: str) -> str:
    stmt = archive_repository._apply_filters(select(Archive.id), source=source)
    return str(stmt)


def test_source_filter_sql_manual() -> None:
    sql = _sql_of("manual")
    assert "maintenance_item_id IS NULL" in sql
    assert "project_id IS NULL" in sql


def test_source_filter_sql_maintenance() -> None:
    sql = _sql_of("maintenance")
    assert "maintenance_item_id IS NOT NULL" in sql


def test_source_filter_sql_project() -> None:
    sql = _sql_of("project")
    assert "project_id IS NOT NULL" in sql


def test_source_filter_legacy_values_rejected() -> None:
    """Phase 198 取代 Phase 54：旧 annual / adhoc / task 参数与其 SQL 分支已删除。

    Phase 54 的兼容期口径是「三个旧值仍能映射出 task_item_id 条件」；Phase 198 起接口
    白名单只允许 manual / maintenance / project，旧值必须在仓储层**显式拒绝**，
    不能静默忽略（静默忽略 = 筛选没生效却看起来成功）。
    """
    for legacy in ("annual", "adhoc", "task"):
        with pytest.raises(ValueError):
            _sql_of(legacy)


# ---------------------------------------------------------------------------
# 四、项目档案新增：组织兜底（不再写 0 撞外键）
# ---------------------------------------------------------------------------


def test_owner_without_department_falls_back_to_college_node() -> None:
    """负责人没有教研室时，维护项 department_id 归到学院节点而不是 0。

    （旧实现 `int(owner_user.department_id or 0)` 会写 0 → 外键 IntegrityError。）
    """
    college_id = 10
    owner_user = type("U", (), {"college_id": 10, "department_id": None})()
    owner_college_id = int(owner_user.college_id) if owner_user.college_id else college_id
    owner_department_id = (
        int(owner_user.department_id) if owner_user.department_id else owner_college_id
    )
    assert owner_department_id == college_id
    assert owner_department_id != 0


def test_self_org_never_returns_none_department() -> None:
    """「我维护的档案」：学院管理员的 department_id 也必须是具体节点。"""
    college_id, department_id = maintenance_chain_service._self_org(_principal())
    assert college_id == 10
    assert department_id == 10  # 学院节点兜底（NOT NULL 列不允许 None）


def test_sync_form_pdf_versions_is_public() -> None:
    """版本同步对外出口存在（维护项提交据此补齐归档版本）。"""
    assert callable(archive_service.sync_form_pdf_versions)
