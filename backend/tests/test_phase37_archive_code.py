"""Phase 37 测试：档案编号 / 未归档口径 / 到期自动归档 / 归档修改申请。

方案见 `docs/phase37-archive-code-and-status.md`。

本机没有 PostgreSQL（`ConnectionRefusedError [WinError 1225]`），所以这里只覆盖
**离线可判定**的部分：编号规则、展示编号、权限归属、审核 kind 常量、
未归档派生口径、Celery 排程。需要真实库的端到端场景留给集成环境。
"""

from __future__ import annotations

from app.core import bootstrap_data as bd
from app.core.celery_app import (
    AUTO_ARCHIVE_HOUR,
    AUTO_ARCHIVE_MINUTE,
    TASK_AUTO_ARCHIVE,
    create_celery_app,
)
from app.models.enums import ArchiveStatus
from app.models.form import ArchiveForm
from app.repositories.archive_repository import _UNARCHIVED_ARCHIVE_STATUSES
from app.services import archive_code_service as code
from app.services import archive_service as svc


# --------------------------------------------------------------------------- #
# 1. 表格编号（S1 / S1-1）
# --------------------------------------------------------------------------- #
def test_form_display_no_uses_theme_code_when_present() -> None:
    form = ArchiveForm(form_no="18-1", theme_code="S1", theme_seq=3)
    assert form.display_no == "S1-3"


def test_form_display_no_falls_back_to_form_no() -> None:
    """无主题归属的表不伪造编号，回退 form_no（旧编号不回溯）。"""
    assert ArchiveForm(form_no="99").display_no == "99"
    assert ArchiveForm(form_no="99", theme_code="S2").display_no == "99"


# --------------------------------------------------------------------------- #
# 2. 档案编号（学年编号 + 前缀规则）
# --------------------------------------------------------------------------- #
def test_build_year_code_three_terms() -> None:
    assert code.build_year_code(2026, 1) == "202601"  # 第一学期
    assert code.build_year_code(2026, 2) == "202602"  # 第二学期
    assert code.build_year_code(2026, 0) == "202600"  # 全学年
    assert code.build_year_code(2026, None) == "202600"


def test_roman_suffix_available_for_repeat_projects() -> None:
    assert code._ROMAN[0] == "I"
    assert code._ROMAN[1] == "II"
    assert code._ROMAN[2] == "III"
    # 2026-11-18：20 → 40。院系级台账单负责人要覆盖 81 个叶栏目，其中 S4 主题独占 26 个，
    # 同一「人 × 主题 × 学年」前缀需要 26 个槽位（详见 archive_code_service.MAX_SUFFIX_TRIES 注释）。
    assert code.MAX_SUFFIX_TRIES == 40
    assert len(code._ROMAN) >= code.MAX_SUFFIX_TRIES
    assert code._ROMAN[code.MAX_SUFFIX_TRIES - 1] == "XL"


# --------------------------------------------------------------------------- #
# 3. 未归档 = 派生口径（不新增状态值）
# --------------------------------------------------------------------------- #
def test_unarchived_is_derived_from_draft_and_submitted() -> None:
    """Phase 200 §2A 取代 Phase 37 的三值口径：`rejected` 不再是存活状态。

    退回后档案落 `draft`（首次提交）、`archived`（删除 / 修改申请）或 `prev_status`，
    永远不会停在 `rejected`，所以「未归档」派生口径只剩草稿 + 审核中。
    """
    assert set(_UNARCHIVED_ARCHIVE_STATUSES) == {
        str(ArchiveStatus.DRAFT),
        str(ArchiveStatus.SUBMITTED),
    }
    assert str(ArchiveStatus.REJECTED) not in _UNARCHIVED_ARCHIVE_STATUSES
    assert str(ArchiveStatus.ARCHIVED) not in _UNARCHIVED_ARCHIVE_STATUSES


# --------------------------------------------------------------------------- #
# 4. 归档修改申请（权限归属 + 审核 kind）
# --------------------------------------------------------------------------- #
def test_amend_permission_only_granted_to_department_admin() -> None:
    assert "archive:amend" in bd.ALL_PERMISSION_CODES
    assert "archive:amend" in bd._DEPARTMENT_ADMIN_PERMISSIONS
    assert "archive:amend" not in bd._TEACHER_PERMISSIONS
    assert "archive:amend" not in bd._COLLEGE_ADMIN_PERMISSIONS


def test_amend_review_kind_constant() -> None:
    assert svc.REVIEW_KIND_AMEND == "ARCHIVE_AMEND"
    assert hasattr(svc, "request_amend")


def test_archive_review_kind_check_allows_amend() -> None:
    from app.models.archive import Archive

    kinds = [
        str(constraint.sqltext)
        for constraint in Archive.__table__.constraints
        if getattr(constraint, "name", None) == "ck_archive_review_kind"
    ]
    assert kinds, "ck_archive_review_kind 约束应存在"
    assert "ARCHIVE_AMEND" in kinds[0]


def test_review_record_allows_amend_actions() -> None:
    from app.models.review import ReviewRecord

    actions = [
        str(constraint.sqltext)
        for constraint in ReviewRecord.__table__.constraints
        if getattr(constraint, "name", None) == "ck_review_record_action"
    ]
    assert actions
    assert "amend_request" in actions[0]
    assert "amend_approve" in actions[0]
    assert "amend_reject" in actions[0]
    assert "version_no" in [c.name for c in ReviewRecord.__table__.columns]


# --------------------------------------------------------------------------- #
# 5. 到期自动归档（Celery 排程）
# --------------------------------------------------------------------------- #
def test_auto_archive_scheduled_daily() -> None:
    app = create_celery_app()
    entry = app.conf.beat_schedule.get("auto-archive-due-maintenance-daily")
    assert entry is not None, "应注册维护档案到期自动归档的每日排程"
    assert entry["task"] == TASK_AUTO_ARCHIVE
    assert (AUTO_ARCHIVE_HOUR, AUTO_ARCHIVE_MINUTE) == (0, 30)


def test_auto_archive_service_exposed() -> None:
    from app.services import maintenance_chain_service

    assert hasattr(maintenance_chain_service, "auto_archive_due")
    assert "auto_archive_due" in maintenance_chain_service.__all__
