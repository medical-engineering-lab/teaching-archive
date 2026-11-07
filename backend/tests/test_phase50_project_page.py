"""Phase 50：项目档案页面整改 —— 离线单测。

覆盖：撤销=void 状态、直建 schema（负责人/协作人/完成形式/编号）、
编辑/变更人员 schema（受限字段 + keep_progress）、派生状态机、
管理端组织范围强制（上级可管下级 / 同级向上 403）、端点注册与权限双路径。
需真实库验证（部署后）：撤销/变更人员端到端、通知、keep_progress=False 的项重建、
编号手填唯一性并发表现、mine/others 过滤 SQL。
"""

from __future__ import annotations

import inspect

import pytest
from pydantic import ValidationError

from app.core.auth import DataScope, Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.models.archive import Archive
from app.models.maintenance import TaskBatch
from app.schemas.maintenance import ProjectCreate, ProjectUpdate
from app.services import maintenance_chain_service as svc


def _dependency_codes(dep: object) -> tuple[set[str], bool]:
    """从 `require_permissions` 返回的闭包里取权限码与 require_all。"""
    codes: set[str] = set()
    require_all = True
    for cell in getattr(dep, "__closure__", None) or []:
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if isinstance(value, tuple) and all(isinstance(v, str) for v in value):
            codes = set(value)
        elif isinstance(value, bool):
            require_all = value
    return codes, require_all


# --------------------------------------------------------------------------
# Principal 构造（参照 test_categories.py）
# --------------------------------------------------------------------------

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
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


def _project_archive(
    *, college_id: int | None = 10, department_id: int | None = 20, project_id: int | None = 1
) -> Archive:
    return Archive(
        archive_type="PROJECT",
        college_id=college_id,
        department_id=department_id,
        project_id=project_id,
    )


# --------------------------------------------------------------------------
# 撤销规则：void 是既有枚举 / CHECK 状态（不删记录）
# --------------------------------------------------------------------------


def test_archive_status_check_allows_void() -> None:
    """撤销 = `archive.status → void`（作废），记录保留，不新增状态值。"""
    from app.models.archive import Archive as A

    checks = [
        str(getattr(c, "sqltext", c))
        for c in A.__table__.constraints
        if getattr(c, "name", None) == "ck_archive_status"
    ]
    assert checks, "ck_archive_status 约束应存在"
    assert "void" in checks[0]
    assert "cancelled" not in checks[0], "档案状态没有 cancelled，撤销必须落到 void"


def test_cancel_reject_states_documented() -> None:
    """审核中 / 已归档 / 已撤销不可直接撤销（走审核退回或幂等拒绝）。"""
    assert set(svc._PROJECT_EDIT_BLOCKED_STATUSES) == {
        "submitted",
        "reviewing",
        "archived",
        "void",
    }


# --------------------------------------------------------------------------
# 直建通道 schema（方案 §3）
# --------------------------------------------------------------------------


def test_project_create_direct_fields() -> None:
    payload = ProjectCreate(
        title="2025-2026 教学质量项目",
        year=2025,
        term=1,
        category_id=7,
        owner_user_id=31,
        contributor_ids=[32, 33],
        archive_mode="FORM_ONLY",
        form_ids=[101, 102, 103],
        archive_no=None,
        description="直建项目",
    )
    assert payload.owner_user_id == 31
    assert payload.contributor_ids == [32, 33]
    assert payload.form_ids == [101, 102, 103]
    assert payload.archive_no is None  # 留空 = 后端自动生成


def test_project_create_manual_archive_no() -> None:
    payload = ProjectCreate(
        title="手工编号项目", year=2025, category_id=7, archive_no="P-10-20-S1-202501-T001"
    )
    assert payload.archive_no == "P-10-20-S1-202501-T001"


def test_project_create_rejects_bad_mode() -> None:
    with pytest.raises(ValidationError):
        ProjectCreate(title="x", year=2025, category_id=7, archive_mode="FREE")


def test_project_create_defaults() -> None:
    """不传直建字段 = 学院旧「下发待配置」通道，行为不变。"""
    payload = ProjectCreate(title="下发项目", year=2025, category_id=7)
    assert payload.owner_user_id is None
    assert payload.contributor_ids == []
    assert payload.form_ids == []
    assert payload.archive_mode is None  # 服务层缺省 FORM_ONLY


# --------------------------------------------------------------------------
# 编辑 / 变更人员 schema（方案 §5）
# --------------------------------------------------------------------------


def test_project_update_limited_fields() -> None:
    """编辑只允许改 人员 + 截止 + 说明（内含变更人员，不含主题/表格/状态）。"""
    fields = set(ProjectUpdate.model_fields)
    assert fields == {
        "owner_user_id",
        "contributor_ids",
        "deadline",
        "clear_deadline",
        "description",
        "keep_progress",
        "reason",
    }


def test_project_update_keep_progress_default_true() -> None:
    """变更人员**默认保留维护进度**；不保留必须显式传 False（前端二次确认）。"""
    payload = ProjectUpdate(owner_user_id=9)
    assert payload.keep_progress is True
    payload2 = ProjectUpdate(owner_user_id=9, keep_progress=False, reason="调岗")
    assert payload2.keep_progress is False


def test_project_update_contributor_none_vs_empty() -> None:
    """None = 不调整协作人；[] = 清空协作人（全量替换语义）。"""
    assert ProjectUpdate().contributor_ids is None
    assert ProjectUpdate(contributor_ids=[]).contributor_ids == []


def test_project_update_rejects_bad_owner() -> None:
    with pytest.raises(ValidationError):
        ProjectUpdate(owner_user_id=0)


# --------------------------------------------------------------------------
# 派生状态机（方案 §4）
# --------------------------------------------------------------------------


def test_project_status_derivation() -> None:
    assert svc._project_status("draft", has_owner=False) == "pending_config"
    assert svc._project_status("draft", has_owner=True) == "in_progress"
    assert svc._project_status("submitted", has_owner=True) == "submitted"
    assert svc._project_status("reviewing", has_owner=True) == "submitted"
    assert svc._project_status("rejected", has_owner=True) == "rejected"
    assert svc._project_status("archived", has_owner=True) == "archived"
    assert svc._project_status("void", has_owner=True) == "cancelled"


# --------------------------------------------------------------------------
# 管理端组织范围强制（方案 §6，提示词「权限要求」）
# --------------------------------------------------------------------------


def test_scope_super_all() -> None:
    svc._assert_project_admin(
        _SUPER, archive=_project_archive(college_id=99, department_id=99), batch=None
    )


def test_scope_college_own_ok_other_denied() -> None:
    """学院管理员：本院可管（上级管下级），跨院 403。"""
    svc._assert_project_admin(_COLLEGE, archive=_project_archive(), batch=None)
    with pytest.raises(Exception) as exc:
        svc._assert_project_admin(
            _COLLEGE, archive=_project_archive(college_id=11), batch=None
        )
    assert "DATA_SCOPE" in str(getattr(exc.value, "code", "")) or "权限" in str(exc.value)


def test_scope_department_own_and_created_ok_other_denied() -> None:
    """教研室管理员：本室承接或本人立项可管；别室且非本人立项 403。"""
    svc._assert_project_admin(_DEPT, archive=_project_archive(), batch=None)
    own = TaskBatch(created_by=3)
    svc._assert_project_admin(
        _DEPT,
        archive=_project_archive(department_id=21),  # 落在别室但本人立项
        batch=own,
    )
    with pytest.raises(Exception):
        svc._assert_project_admin(
            _DEPT,
            archive=_project_archive(department_id=21),
            batch=TaskBatch(created_by=99),  # 别室 + 别人立项
        )


def test_scope_teacher_denied() -> None:
    """教师不进项目管理端（提示词：教师只能查看自己被分配的）。"""
    with pytest.raises(Exception):
        svc._assert_project_admin(_TEACHER, archive=_project_archive(), batch=None)


# --------------------------------------------------------------------------
# 完成形式 ↔ 模式（提示词规则 1/2：表格可多选 / 无表格只走附件）
# --------------------------------------------------------------------------


def test_mode_flags_mapping() -> None:
    assert svc.mode_flags("FORM_ONLY") == (True, False)
    assert svc.mode_flags("ATTACHMENT_ONLY") == (False, True)
    assert svc.mode_flags("FORM_AND_ATTACHMENT") == (True, True)
    # 未知值兜底"两者都允许"（存量默认）；Phase 50 直建在调用前显式补 FORM_ONLY
    assert svc._mode_or_default(None) == "FORM_AND_ATTACHMENT"


# --------------------------------------------------------------------------
# 服务导出与端点注册（提示词「接口要求」）
# --------------------------------------------------------------------------


def test_service_exports_phase50_functions() -> None:
    for fn in (
        "get_project_detail",
        "update_project",
        "cancel_project",
        "_assert_project_admin",
        "_load_project_for_admin",
        "_project_status",
    ):
        assert hasattr(svc, fn), f"缺少 {fn}"


def test_list_projects_accepts_published_by() -> None:
    """列表必须支持 我发布 / 学院发布 过滤（提示词：列表按当前用户数据范围过滤）。"""
    params = inspect.signature(svc.list_projects).parameters
    assert "published_by" in params


def test_phase50_endpoints_registered() -> None:
    from app.api.v1.endpoints.maintenance import router

    paths = {(route.path, tuple(sorted(route.methods))) for route in router.routes}
    assert ("/maintenance/projects/{archive_id}", ("GET",)) in paths
    assert ("/maintenance/projects/{archive_id}", ("PUT",)) in paths
    assert ("/maintenance/projects/{archive_id}/cancel", ("POST",)) in paths
    assert ("/maintenance/projects", ("POST",)) in paths


def test_create_endpoint_allows_department_admin() -> None:
    """直建双路径：学院（dispatch）与教研室（config）都能新建项目档案。"""
    from app.api.v1.endpoints.maintenance import _project_create

    codes, require_all = _dependency_codes(_project_create)
    assert require_all is False
    assert {"maintenance:project:dispatch", "maintenance:project:config"} <= codes


def test_admin_write_endpoint_triple_path() -> None:
    """编辑 / 撤销三路径：dispatch / config / override 任一（范围由服务层强制）。"""
    from app.api.v1.endpoints.maintenance import _project_admin_write

    codes, require_all = _dependency_codes(_project_admin_write)
    assert require_all is False
    assert {
        "maintenance:project:dispatch",
        "maintenance:project:config",
        "maintenance:override",
    } <= codes


def test_list_project_members_admin_bypass() -> None:
    """查看抽屉要给管理员看全量成员（Phase 50 修复管理员被"只看自己"过滤挡住）。"""
    source = inspect.getsource(svc.list_project_members)
    assert "is_admin" in source
