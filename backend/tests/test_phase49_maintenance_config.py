"""Phase 49：维护档案配置闭环 —— 离线单测。

覆盖：模型（form_id 可空 / remark / item CHECK 含 cancelled / 部分唯一索引）、
schema（form_id 可选、受限修改配置、改派两模式）、端点注册、迁移在链上。
需真实库验证：撤销/改派/催办端到端、组织范围、通知按天去重、截止默认取值。
"""

from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from app.models.maintenance import MaintenanceAssignment, MaintenanceItem
from app.schemas.maintenance import (
    AssignmentReassign,
    MaintenanceAssignmentCreate,
    MaintenanceAssignmentRead,
    MaintenanceConfigUpdate,
)
from app.services import maintenance_chain_service as svc


# --------------------------------------------------------------------------
# 模型：仅附件 + 撤销 + 说明
# --------------------------------------------------------------------------


def test_assignment_form_id_nullable() -> None:
    col = MaintenanceAssignment.__table__.columns["form_id"]
    assert col.nullable is True, "仅附件维护配置的 form_id 必须可空"


def test_item_form_id_nullable() -> None:
    col = MaintenanceItem.__table__.columns["form_id"]
    assert col.nullable is True, "仅附件维护项的 form_id 必须可空"


def test_assignment_has_remark_column() -> None:
    assert "remark" in {c.name for c in MaintenanceAssignment.__table__.columns}


def test_item_status_check_allows_cancelled() -> None:
    checks = [
        str(getattr(c, "sqltext", c))
        for c in MaintenanceItem.__table__.constraints
        if getattr(c, "name", None) == "ck_maintenance_item_status"
    ]
    assert checks, "ck_maintenance_item_status 约束应存在"
    assert "cancelled" in checks[0]


def test_attachment_config_unique_index_declared() -> None:
    """仅附件配置去重：部分唯一索引 (department_task_id, user_id) WHERE form_id IS NULL。"""
    indexes = {ix.name: ix for ix in MaintenanceAssignment.__table__.indexes}
    assert "uq_maintenance_assignment_attach" in indexes
    ix = indexes["uq_maintenance_assignment_attach"]
    assert ix.unique is True
    assert [c.name for c in ix.columns] == ["department_task_id", "user_id"]


# --------------------------------------------------------------------------
# schema
# --------------------------------------------------------------------------


def test_create_payload_form_id_optional() -> None:
    """表格不是必选：不传 form_id = 仅附件维护档案。"""
    payload = MaintenanceAssignmentCreate(
        user_ids=[3], year=2026, term=1, target_department_id=5
    )
    assert payload.form_id is None
    assert payload.remark is None


def test_create_payload_rejects_bad_year() -> None:
    with pytest.raises(ValidationError):
        MaintenanceAssignmentCreate(user_ids=[3], year=1999, form_id=1)


def test_config_update_only_deadline_and_remark() -> None:
    """「修改配置」只允许改 截止时间 + 说明（不允许教师/主题/表格）。"""
    fields = set(MaintenanceConfigUpdate.model_fields)
    assert fields == {"deadline", "clear_deadline", "remark"}


def test_reassign_requires_explicit_mode() -> None:
    """改派必须显式区分两种模式（reset / keep_progress），不能用一个布尔。"""
    ok = AssignmentReassign(mode="reset", user_id=9, reason="调岗")
    assert ok.mode == "reset"
    ok2 = AssignmentReassign(mode="keep_progress", user_id=9)
    assert ok2.mode == "keep_progress" and ok2.reason is None
    with pytest.raises(ValidationError):
        AssignmentReassign(mode="true", user_id=9)
    with pytest.raises(ValidationError):
        AssignmentReassign(mode="reset", user_id=0)


def test_assignment_read_allows_null_form_and_remark() -> None:
    row = MaintenanceAssignmentRead(
        id=1, user_id=2, year=2026, term=1, copies=1, required=True, status="active"
    )
    assert row.form_id is None and row.remark is None


# --------------------------------------------------------------------------
# 服务与端点接线
# --------------------------------------------------------------------------


def test_service_exports_phase49_functions() -> None:
    for fn in (
        "cancel_assignment",
        "remind_assignment",
        "reassign_assignment",
        "get_assignment_detail",
        "_deadline_default",
        "_config_scope",
    ):
        assert hasattr(svc, fn), fn
    for fn in ("cancel_assignment", "remind_assignment", "reassign_assignment"):
        assert fn in svc.__all__


def test_assignment_routes_registered() -> None:
    import app.api.v1.endpoints.maintenance as ep

    paths = {getattr(r, "path", "") for r in ep.router.routes}
    for path in (
        "/maintenance/assignments/{assignment_id}",
        "/maintenance/assignments/{assignment_id}/cancel",
        "/maintenance/assignments/{assignment_id}/remind",
        "/maintenance/assignments/{assignment_id}/reassign",
    ):
        assert path in paths, path


def test_migration_0039_on_chain() -> None:
    path = os.path.join(
        os.path.dirname(__file__), "..", "migrations", "versions", "0039_maintenance_config.py"
    )
    assert os.path.exists(path)
    text = open(path, encoding="utf-8").read()
    assert 'revision = "0039_maintenance_config"' in text
    assert 'down_revision = "0038_theme_by_name"' in text
    assert "cancelled" in text
    assert "uq_maintenance_assignment_attach" in text
    assert "remark" in text
