"""Phase 23 阶段三守卫：档案审核闭环（整改方案 v5 第 5 章 5.1）。

覆盖：提交（draft→submitted）、审核（approve→archived / reject→draft）、
审核三条件（archive:review + 组织范围 + review_grant 集合 + 禁自审）、
状态封堵（update_archive 不得直改 submitted/archived）、schema 退回必填原因。

沿用本项目测试风格：纯函数直测 + 服务内部助手打桩（不起真实数据库）。
服务层对 repo/service 函数是 `await` 的，故所有桩必须是 async。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, DataScope
from app.models.review import ReviewRecord
from app.repositories import archive_repository
from app.repositories import log_repository
from app.schemas.archives import ArchiveReviewRequest, ArchiveUpdate
from app.services import archive_service
from app.services.archive_service import ArchiveAccessContext


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = 1,
    roles: tuple[str, ...] = ("SUPER_ADMIN",),
    scope: DataScope = DataScope.ALL,
    college_id: int = 10,
    department_id: int = 20,
    perms: frozenset[str] | None = None,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        college_id=college_id,
        department_id=department_id,
        roles=list(roles),
        permissions=perms if perms is not None else frozenset(ALL_PERMISSION_CODES),
        data_scope=scope,
        is_super="SUPER_ADMIN" in roles,
    )


def _archive(
    *,
    status: str = "draft",
    college_id: int = 10,
    department_id: int = 20,
    uploader_id: int = 5,
    responsible_user_id: int = 5,
    task_item_id: int | None = None,
    maintenance_item_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=7,
        status=status,
        college_id=college_id,
        department_id=department_id,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        archive_no="A-001",
        name="测试档案",
        year=2026,
        task_item_id=task_item_id,
        maintenance_item_id=maintenance_item_id,
        updated_at=None,
    )


def _ctx(
    *,
    status: str = "draft",
    college_id: int = 10,
    department_id: int = 20,
    uploader_id: int = 5,
    responsible_user_id: int = 5,
) -> ArchiveAccessContext:
    return ArchiveAccessContext(
        college_id=college_id,
        department_id=department_id,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        status=status,
    )


def _async_return(value):
    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


class _FakeResult:
    """最小查询结果桩：submit 会读提交人角色做免审直通判定。"""

    def all(self) -> list:
        return []


class FakeSession:
    def __init__(self) -> None:
        self.flushed = 0
        # Phase 200：审核结论统一由 `_record_review_decision()` 落库 → 需要 add
        self.added: list = []

    def add(self, obj) -> None:  # noqa: ANN001
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
        # 2026-10-05：submit_archive 新增 _submitter_roles(session, ...) 直查用户角色
        return _FakeResult()


def _wire(monkeypatch, archive: SimpleNamespace, ctx: ArchiveAccessContext) -> dict:
    """打桩服务内部助手，返回捕获审计/通知的容器。"""
    captured: dict = {"audit": [], "notified": []}

    monkeypatch.setattr(archive_service, "_get_archive", _async_return(archive))
    monkeypatch.setattr(archive_service, "_context_for", _async_return(ctx))
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _async_return(False))
    monkeypatch.setattr(archive_service, "_to_detail", _async_return(SimpleNamespace()))

    async def _audit(session, principal, operation, **kwargs):  # noqa: ANN001, ANN202
        captured["audit"].append({"operation": operation, **kwargs})

    monkeypatch.setattr(archive_service, "_audit", _audit)
    return captured


def _stub_notifications(monkeypatch, captured: dict) -> None:
    import app.services.notification_service as notif

    async def _submitted(session, *, archive, submitted_at, actor_id):  # noqa: ANN001, ANN202
        captured["notified"].append(("submitted", archive.id))
        return 1

    async def _rejected(  # noqa: ANN001, ANN202
        session, *, archive, reject_reason, reviewed_at, reject_scope="submit"
    ):
        captured["notified"].append(("rejected", archive.id, reject_reason, reject_scope))
        return 1

    monkeypatch.setattr(notif, "notify_archive_submitted", _submitted)
    monkeypatch.setattr(notif, "notify_archive_rejected", _rejected)


# --------------------------------------------------------------------------- #
# 5.1 提交：draft → submitted
# --------------------------------------------------------------------------- #
def test_submit_draft_to_submitted(monkeypatch) -> None:
    """配了审核人 → 进入 submitted 等审核。"""
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([99]))
    archive = _archive(status="draft")
    captured = _wire(monkeypatch, archive, _ctx(status="draft"))
    _stub_notifications(monkeypatch, captured)
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    session = FakeSession()
    asyncio.run(archive_service.submit_archive(
        session, principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF),
        archive_id=7, meta={},
    ))
    assert archive.status == "submitted"
    assert captured["notified"] == [("submitted", 7)]
    assert captured["audit"][0]["operation"].value == "SUBMIT"


def test_submit_task_archive_auto_approved_when_no_reviewer(monkeypatch) -> None:
    """**2026-10-17 修订（DR-010）**：未配置审核人 → **一律免审直通归档**（不再 400）。

    任务档案 / 手工上传 / 项目档案共用 `submit_archive`，口径一并统一。
    """
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    archive = _archive(status="draft", task_item_id=55)
    captured = _wire(monkeypatch, archive, _ctx(status="draft"))
    _stub_notifications(monkeypatch, captured)
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    asyncio.run(archive_service.submit_archive(
        FakeSession(), principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF),
        archive_id=7, meta={},
    ))
    assert archive.status == "archived"
    assert captured["audit"][0]["detail"]["auto_approved"] is True


# --------------------------------------------------------------------------- #
# Phase 35：手工上传必须走可配置审核（docs/phase35-menu-and-manual-upload.md §2.3）
# --------------------------------------------------------------------------- #
def test_manual_upload_auto_approved_when_no_reviewer(monkeypatch) -> None:
    """手工上传 + 未配审核人 ⇒ **免审直通归档**（2026-10-17 修订；原 400 已废止）。"""
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    archive = _archive(status="draft")  # task_item_id / maintenance_item_id 皆空
    captured = _wire(monkeypatch, archive, _ctx(status="draft"))
    _stub_notifications(monkeypatch, captured)
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    asyncio.run(archive_service.submit_archive(
        FakeSession(), principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF),
        archive_id=7, meta={},
    ))
    assert archive.status == "archived"
    detail = captured["audit"][0]["detail"]
    assert detail["auto_approved"] is True
    assert detail["manual_no_reviewer"] is True


def test_manual_upload_super_admin_non_owner_forbidden(monkeypatch) -> None:
    """Phase 191：超管不是当前负责人时也不能代提交。"""
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    archive = _archive(status="draft")
    _wire(monkeypatch, archive, _ctx(status="draft"))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(), principal=_principal(user_id=1, roles=("SUPER_ADMIN",), scope=DataScope.ALL),
            archive_id=7, meta={},
        ))
    assert exc.value.status_code == 403
    assert archive.status == "draft"


def test_manual_upload_no_reviewer_auto_approved_after_switch_removed(monkeypatch) -> None:
    """`archive.manual_require_review` 开关已废止；**2026-10-17 修订**后，
    手工上传 + 无审核人 ⇒ **免审直通归档**（不再有任何 400 分支）。
    """
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    archive = _archive(status="draft")
    captured = _wire(monkeypatch, archive, _ctx(status="draft"))
    _stub_notifications(monkeypatch, captured)
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    asyncio.run(archive_service.submit_archive(
        FakeSession(), principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF),
        archive_id=7, meta={},
    ))
    assert archive.status == "archived"
    assert captured["audit"][0]["detail"]["auto_approved"] is True


def test_maintenance_archive_submit_is_blocked(monkeypatch) -> None:
    """Phase 64：维护档案（有 maintenance_item_id / series_key）**彻底不走审核** —— 提交直接 400。

    维护档案的正确修改路径是「填报页直接保存」（每次保存生成一条内容版本），
    见 docs/phase64-maintenance-archive-rework.md。项目 / 手工上传档案不受影响。
    """
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    archive = _archive(status="draft", task_item_id=None, maintenance_item_id=66)
    _wire(monkeypatch, archive, _ctx(status="draft"))
    _stub_notifications(monkeypatch, {})
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(), principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF),
            archive_id=7, meta={},
        ))
    assert "不走审核" in str(exc.value)
    assert archive.status == "draft"


def test_submit_rejected_when_not_draft(monkeypatch) -> None:
    """非超管：已归档/已作废不可提交（Phase 52 起仅放行超管免审直改）。"""
    archive = _archive(status="archived")
    _wire(monkeypatch, archive, _ctx(status="archived"))
    teacher = _principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF)
    # Phase 91 §2.8：豁免判据改读材料内容；FakeSession 无 scalars，钉死为「无内容」走原兜底
    monkeypatch.setattr(archive_service, "_has_any_material_content", _async_return(False))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(), principal=teacher, archive_id=7, meta={},
        ))
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


def test_submit_super_archived_forbidden(monkeypatch) -> None:
    """Phase 191：已归档档案不能再走普通提交，超管也不例外。"""
    archive = _archive(status="archived", task_item_id=None)
    _wire_review(monkeypatch, archive, _ctx(status="archived"), [1])
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(), principal=_principal(), archive_id=7, meta={},
        ))
    assert exc.value.status_code == 403


def test_submit_rejected_when_no_version(monkeypatch) -> None:
    archive = _archive(status="draft")
    _wire(monkeypatch, archive, _ctx(status="draft"))
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 0}))
    # Phase 91 §2.8：豁免判据改读材料内容；FakeSession 无 scalars，钉死为「无内容」走原兜底
    monkeypatch.setattr(archive_service, "_has_any_material_content", _async_return(False))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(), principal=_principal(user_id=5, roles=("TEACHER",), scope=DataScope.SELF), archive_id=7, meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_submit_denied_without_edit_rights(monkeypatch) -> None:
    """非上传人/负责人且 SELF 范围 → 无权提交。"""
    archive = _archive(status="draft", uploader_id=5, responsible_user_id=5)
    _wire(monkeypatch, archive, _ctx(status="draft", uploader_id=5, responsible_user_id=5))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.submit_archive(
            FakeSession(),
            principal=_principal(user_id=99, roles=("TEACHER",), scope=DataScope.SELF),
            archive_id=7, meta={},
        ))
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 5.1 审核：approve → archived / reject → draft
# --------------------------------------------------------------------------- #
def _wire_review(monkeypatch, archive, ctx, reviewers) -> dict:
    captured = _wire(monkeypatch, archive, ctx)
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return(list(reviewers)))
    _stub_notifications(monkeypatch, captured)
    return captured


def test_review_approve_archives(monkeypatch) -> None:
    archive = _archive(status="submitted")
    captured = _wire_review(monkeypatch, archive, _ctx(status="submitted"), [1])

    asyncio.run(archive_service.review_archive(
        FakeSession(), principal=_principal(user_id=1), archive_id=7,
        action="approve", reject_reason=None, meta={},
    ))
    assert archive.status == "archived"
    assert captured["audit"][0]["operation"].value == "REVIEW"


def test_review_reject_returns_to_draft(monkeypatch) -> None:
    """Phase 200 取代 Phase 31：首次提交退回落到 `draft`，不再写 `rejected`。

    退回事实仍然完整留痕：通知（事件名沿用 `rejected`）、审计 detail 的
    `reject_reason`、以及 `review_record`（reviewer = **实际审核人**）。
    """
    archive = _archive(status="submitted")
    captured = _wire_review(monkeypatch, archive, _ctx(status="submitted"), [1])
    session = FakeSession()

    asyncio.run(archive_service.review_archive(
        session, principal=_principal(user_id=1), archive_id=7,
        action="reject", reject_reason="材料不全", meta={},
    ))
    assert archive.status == "draft"
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert captured["notified"] == [("rejected", 7, "材料不全", "submit")]
    assert captured["audit"][0]["detail"]["reject_reason"] == "材料不全"
    records = [obj for obj in session.added if isinstance(obj, ReviewRecord)]
    assert len(records) == 1
    assert int(records[0].reviewer_id) == 1
    assert records[0].to_status == "draft"


def test_review_allowed_without_permission_code_but_in_reviewer_set(monkeypatch) -> None:
    """审核链 v2（2026-10-01）：审核资格**只由审核授权集合决定**，不再校验权限码。

    历史红测 `test_review_denied_without_permission` 断言的是旧口径
    （`archive:review` 权限码前置拦截）；现口径为「在 `_archive_reviewers` 集合内
    且非提交人即可」，故改为锁死的新用例：只有 `archive:view/update` 的权限码、
    被列入审核人集合 → 放行。
    """
    archive = _archive(status="submitted")
    _wire_review(monkeypatch, archive, _ctx(status="submitted"), [1])

    asyncio.run(archive_service.review_archive(
        FakeSession(),
        principal=_principal(
            user_id=1,
            roles=("DEPARTMENT_ADMIN",),
            scope=DataScope.DEPARTMENT,
            perms=frozenset({"archive:view", "archive:update"}),
        ),
        archive_id=7, action="approve", reject_reason=None, meta={},
    ))
    assert archive.status == "archived"


def test_review_denied_for_self(monkeypatch) -> None:
    """上传人/负责人不得自审。"""
    archive = _archive(status="submitted", uploader_id=1, responsible_user_id=1)
    _wire_review(monkeypatch, archive, _ctx(status="submitted", uploader_id=1, responsible_user_id=1), [1])

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.review_archive(
            FakeSession(), principal=_principal(user_id=1), archive_id=7,
            action="approve", reject_reason=None, meta={},
        ))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_review_denied_when_not_in_reviewer_set(monkeypatch) -> None:
    archive = _archive(status="submitted")
    _wire_review(monkeypatch, archive, _ctx(status="submitted"), [42])

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.review_archive(
            FakeSession(), principal=_principal(user_id=1), archive_id=7,
            action="approve", reject_reason=None, meta={},
        ))
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_review_ignores_data_scope_because_grant_decides(monkeypatch) -> None:
    """审核权归属由审核授权决定：DEPARTMENT 范围 + 档案在别教研室，只要本人在审核人集合内即可审核。

    与 `test_review_denied_when_not_in_reviewer_set` 配对：跨组织不是问题，
    「不在审核人集合」才是 —— 后者才是权限拒绝的唯一来源。
    """
    archive = _archive(status="submitted", college_id=10, department_id=99)
    _wire_review(
        monkeypatch, archive,
        _ctx(status="submitted", college_id=10, department_id=99), [1],
    )

    asyncio.run(archive_service.review_archive(
        FakeSession(),
        principal=_principal(user_id=1, roles=("DEPARTMENT_ADMIN",), scope=DataScope.DEPARTMENT, department_id=20),
        archive_id=7, action="approve", reject_reason=None, meta={},
    ))
    assert archive.status == "archived"


def test_review_rejected_when_not_submitted(monkeypatch) -> None:
    archive = _archive(status="draft")
    _wire_review(monkeypatch, archive, _ctx(status="draft"), [1])

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.review_archive(
            FakeSession(), principal=_principal(user_id=1), archive_id=7,
            action="approve", reject_reason=None, meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


# --------------------------------------------------------------------------- #
# 5.1 状态封堵：update_archive 不得直改 submitted/archived
# --------------------------------------------------------------------------- #
def test_update_archive_blocks_direct_archive(monkeypatch) -> None:
    archive = _archive(status="draft")
    _wire(monkeypatch, archive, _ctx(status="draft"))
    monkeypatch.setattr(archive_service, "_config", _async_return({}))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.update_archive(
            FakeSession(), principal=_principal(), archive_id=7,
            payload=ArchiveUpdate(status=ArchiveStatus.ARCHIVED), meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_update_archive_blocks_direct_submit(monkeypatch) -> None:
    archive = _archive(status="draft")
    _wire(monkeypatch, archive, _ctx(status="draft"))
    monkeypatch.setattr(archive_service, "_config", _async_return({}))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.update_archive(
            FakeSession(), principal=_principal(), archive_id=7,
            payload=ArchiveUpdate(status=ArchiveStatus.SUBMITTED), meta={},
        ))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


# --------------------------------------------------------------------------- #
# 5.3 流转时间轴（读审计；可见性同档案，无需 log:view）
# --------------------------------------------------------------------------- #
def _log(log_id: int, op: str, detail: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=log_id,
        operation_type=op,
        username="张三",
        result="SUCCESS",
        detail=detail,
        created_at=dt.datetime(2026, 1, log_id, tzinfo=dt.UTC),
    )


def test_timeline_denied_without_view(monkeypatch) -> None:
    """非本人/不在组织范围 → 无权看流转（且不需要 log:view 才能看）。"""
    archive = _archive(uploader_id=5, responsible_user_id=5)
    _wire(monkeypatch, archive, _ctx(uploader_id=5, responsible_user_id=5))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(archive_service.timeline(
            FakeSession(),
            principal=_principal(user_id=99, roles=("TEACHER",), scope=DataScope.SELF),
            archive_id=7,
        ))
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


def test_timeline_returns_chronological_entries(monkeypatch) -> None:
    """可见即可读；审计按 id 倒序取出，时间轴由旧到新；detail 经脱敏。"""
    archive = _archive()
    _wire(monkeypatch, archive, _ctx(status="archived"))
    # search_operations 返回“新在前”，timeline 应反转为“旧在前”
    monkeypatch.setattr(
        log_repository,
        "search_operations",
        _async_return([_log(2, "REVIEW", {"action": "approve"}), _log(1, "SUBMIT", {"status": "submitted"})]),
    )

    entries = asyncio.run(archive_service.timeline(
        FakeSession(), principal=_principal(), archive_id=7,
    ))
    assert [e.operation_type for e in entries] == ["SUBMIT", "REVIEW"]
    assert entries[0].operator_name == "张三"
    assert entries[1].detail == {"action": "approve"}


# --------------------------------------------------------------------------- #
# schema：退回必填原因
# --------------------------------------------------------------------------- #
def test_review_schema_requires_reason_on_reject() -> None:
    with pytest.raises(ValidationError):
        ArchiveReviewRequest(action="reject")
    with pytest.raises(ValidationError):
        ArchiveReviewRequest(action="reject", reject_reason="   ")
    req = ArchiveReviewRequest(action="reject", reject_reason=" 材料不全 ")
    assert req.reject_reason == "材料不全"
    assert ArchiveReviewRequest(action="approve").reject_reason is None
