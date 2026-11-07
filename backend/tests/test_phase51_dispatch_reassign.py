"""Phase 51：学院项目下发（截止默认 + 教研室主任负责人）与项目改派 —— 离线单测。

覆盖：截止日期留空按学年配置自动写入（term1/term2/全学年 → 对应结束日期；缺配置明确 400）、
use_director 选项、ProjectReassign 两模式 schema、改派端点注册与权限三路径、
教研室主任解析函数存在。需真实库验证（部署后）：逐室建项目端到端、改派项迁移、通知。
"""

from __future__ import annotations

import datetime as dt
import inspect

import pytest
from pydantic import ValidationError

from app.schemas.maintenance import ProjectCreate, ProjectReassign
from app.services import maintenance_chain_service as svc


# --------------------------------------------------------------------------
# 截止日期默认规则（与维护配置 _deadline_default 同一套，方案【三.3】）
# --------------------------------------------------------------------------

class _Academic:
    def __init__(
        self,
        *,
        term1: str | None,
        term2: str | None,
        end: str | None,
    ) -> None:
        self.term1_end_date = dt.date.fromisoformat(term1) if term1 else None
        self.term2_end_date = dt.date.fromisoformat(term2) if term2 else None
        self.end_date = dt.date.fromisoformat(end) if end else None


@pytest.fixture
def fake_academic(monkeypatch: pytest.MonkeyPatch):
    def _install(academic: _Academic | None) -> None:
        async def fake_get(session: object, year: int) -> _Academic | None:  # noqa: ARG001
            return academic

        monkeypatch.setattr(
            svc.academic_year_repository, "get_by_start_year", fake_get
        )

    return _install


@pytest.mark.asyncio
async def test_deadline_default_term1(fake_academic) -> None:
    """留空 + 第一学期 → term1_end_date（规则 1）。"""
    fake_academic(_Academic(term1="2026-01-20", term2="2026-06-30", end="2026-07-31"))
    result = await svc._deadline_default(session=None, year=2025, term=1)  # type: ignore[arg-type]
    assert result == dt.date(2026, 1, 20)


@pytest.mark.asyncio
async def test_deadline_default_term2(fake_academic) -> None:
    """留空 + 第二学期 → term2_end_date（规则 2）。"""
    fake_academic(_Academic(term1="2026-01-20", term2="2026-06-30", end="2026-07-31"))
    result = await svc._deadline_default(session=None, year=2025, term=2)  # type: ignore[arg-type]
    assert result == dt.date(2026, 6, 30)


@pytest.mark.asyncio
async def test_deadline_default_whole_year(fake_academic) -> None:
    """留空 + 全学年（term=0）→ end_date（规则 3）。"""
    fake_academic(_Academic(term1="2026-01-20", term2="2026-06-30", end="2026-07-31"))
    result = await svc._deadline_default(session=None, year=2025, term=0)  # type: ignore[arg-type]
    assert result == dt.date(2026, 7, 31)


@pytest.mark.asyncio
async def test_deadline_default_missing_academic_rejected(fake_academic) -> None:
    """该学年未配置 → 明确 400，提示先配置学年与周期（规则 5）。"""
    fake_academic(None)
    from app.core.errors import BusinessError

    with pytest.raises(BusinessError) as exc:
        await svc._deadline_default(session=None, year=2025, term=1)  # type: ignore[arg-type]
    assert "学年" in exc.value.message


@pytest.mark.asyncio
async def test_deadline_default_missing_end_date_rejected(fake_academic) -> None:
    """学年存在但对应学期结束日期缺失 → 明确 400。"""
    fake_academic(_Academic(term1=None, term2="2026-06-30", end="2026-07-31"))
    from app.core.errors import BusinessError

    with pytest.raises(BusinessError):
        await svc._deadline_default(session=None, year=2025, term=1)  # type: ignore[arg-type]


def test_deadline_value_wins_over_default() -> None:
    """手工填写优先：payload.deadline 非空时 create_project 不触发默认（`or` 短路，源码审查）。"""
    source = inspect.getsource(svc.create_project)
    assert "if deadline is None:" in source
    assert "deadline = await _deadline_default" in source


# --------------------------------------------------------------------------
# 教研室主任选项（方案【一】新增选项）
# --------------------------------------------------------------------------


def test_project_create_use_director_field() -> None:
    """新建项目可选是否使用教研室主任为负责人（默认不勾选）。"""
    payload = ProjectCreate(
        title="x", year=2025, term=1, category_id=7, deadline="2026-01-20"
    )
    assert payload.use_director is False
    payload2 = ProjectCreate(
        title="x", year=2025, term=1, category_id=7, deadline="2026-01-20", use_director=True
    )
    assert payload2.use_director is True


def test_service_exports_phase51_functions() -> None:
    assert hasattr(svc, "_department_director")
    assert hasattr(svc, "reassign_project_owner")


def test_department_director_queries_admin_role() -> None:
    """主任 = 本室 + DEPARTMENT_ADMIN 角色（源码审查，缺主任由调用方明确报错）。"""
    source = inspect.getsource(svc._department_director)
    assert "DEPARTMENT_ADMIN" in source
    assert "department_id" in source


def test_use_director_missing_director_explicit_error() -> None:
    """某室没有主任时明确报错，不允许静默跳过（源码审查：missing 汇总 → 400）。"""
    source = inspect.getsource(svc.create_project)
    assert "未设置主任" in source
    assert "missing" in source


def test_use_director_multi_department_one_project_each() -> None:
    """下发多个教研室 → 按室分别各建一份项目、各取各自主任（源码审查：逐室递归单项目通道）。"""
    source = inspect.getsource(svc.create_project)
    assert "payload.model_copy" in source
    assert "department_ids\": [int(dept_id)]" in source.replace("'", '"')


# --------------------------------------------------------------------------
# 改派接口（方案【二】/【三.3】：mode=reset | keep_progress 显式区分）
# --------------------------------------------------------------------------


def test_project_reassign_modes() -> None:
    ok_reset = ProjectReassign(user_id=9, mode="reset", reason="调岗")
    assert ok_reset.mode == "reset"
    ok_keep = ProjectReassign(user_id=9, mode="keep_progress")
    assert ok_keep.mode == "keep_progress" and ok_keep.reason is None
    with pytest.raises(ValidationError):
        ProjectReassign(user_id=9, mode="true")
    with pytest.raises(ValidationError):
        ProjectReassign(user_id=0, mode="reset")


def test_reassign_reset_and_keep_semantics_in_source() -> None:
    """reset：原项作废 + 重建 pending；keep_progress：维护项/配置直接换人（源码审查）。"""
    source = inspect.getsource(svc.reassign_project_owner)
    assert 'item.status = "cancelled"' in source
    assert 'status="pending"' in source
    assert "item.user_id = to_user_id" in source
    assert "assignment.user_id = to_user_id" in source


def test_reassign_endpoint_registered() -> None:
    from app.api.v1.endpoints.maintenance import router

    paths = {(route.path, tuple(sorted(route.methods))) for route in router.routes}
    assert ("/maintenance/projects/{archive_id}/reassign", ("POST",)) in paths


def test_reassign_endpoint_scope_permission() -> None:
    """改派走管理端三路径权限 + 服务层组织范围（学院本院 / 教研室本室 / 教师 403）。"""
    from tests.test_phase50_project_page import _dependency_codes
    from app.api.v1.endpoints.maintenance import _project_admin_write

    codes, require_all = _dependency_codes(_project_admin_write)
    assert require_all is False
    assert {
        "maintenance:project:dispatch",
        "maintenance:project:config",
        "maintenance:override",
    } <= codes


def test_reassign_blocked_on_submitted() -> None:
    """已提交审核中 / 已归档 / 已撤销不能改派（走审核退回）。"""
    assert {"submitted", "reviewing", "archived", "void"} == set(
        svc._PROJECT_EDIT_BLOCKED_STATUSES
    )
