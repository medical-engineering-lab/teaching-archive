"""年度任务测试：统计口径纯函数、生成幂等、端点契约。

无需数据库：状态派生与计数为纯函数；端点通过覆盖主体与 monkeypatch Service 验证
权限、CSRF 与静态路径顺序。
"""

from __future__ import annotations

import datetime as dt

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.models.enums import DataScope, TaskStatus
from app.schemas.academic_years import AcademicYearRead
from app.services import (
    academic_year_service,
    form_pdf_service,
    form_service,
    notification_service,
    task_service,
)
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}
CSRF_COOKIES = {"tams_csrf": "csrf-abc"}

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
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


@pytest.fixture
def client_as(client: TestClient):
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        return client

    yield _as
    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# 纯函数：状态派生与统计口径
# --------------------------------------------------------------------------- #
def test_derive_item_status() -> None:
    """Phase 16.4：重算只标记未提交项逾期，**不改写**审核闭环状态（提交≠有档案）。"""
    today = dt.date(2026, 6, 1)
    # 未提交项逾期 → overdue
    assert (
        task_service.derive_item_status(
            archive_count=0, deadline=dt.date(2026, 5, 1), today=today, current_status="pending"
        )
        == "overdue"
    )
    # 有档案也不会自动变 submitted（必须显式提交）
    assert (
        task_service.derive_item_status(
            archive_count=2, deadline=dt.date(2026, 5, 1), today=today, current_status="pending"
        )
        == "overdue"
    )
    # 审核闭环状态一律保持
    for status in ("submitted", "reviewing", "rejected", "completed"):
        assert (
            task_service.derive_item_status(
                archive_count=1,
                deadline=dt.date(2026, 5, 1),
                today=today,
                current_status=status,
            )
            == status
        )
    # 豁免状态不被覆盖
    assert (
        task_service.derive_item_status(
            archive_count=0, deadline=None, today=today, current_status="waived"
        )
        == "waived"
    )
    assert (
        task_service.derive_item_status(
            archive_count=0, deadline=None, today=today, current_status="pending"
        )
        == "pending"
    )


def test_compute_counts_buckets_are_disjoint_and_sum_to_required() -> None:
    """各桶互斥且合计为 required（排除 waived/cancelled）；completed 才是完成率分子。"""
    counts = task_service.compute_counts(
        [
            "pending",
            "overdue",
            "submitted",
            "reviewing",
            "rejected",
            "completed",
            "completed",
            "waived",
            "cancelled",
        ]
    )
    assert counts.required == 7
    assert counts.pending == 1
    assert counts.overdue == 1
    assert counts.reviewing == 2  # submitted + reviewing
    assert counts.rejected == 1
    assert counts.completed == 2
    assert counts.submitted == 4  # submitted + reviewing + completed（提交过）
    assert (
        counts.pending + counts.overdue + counts.reviewing + counts.rejected + counts.completed
        == counts.required
    )


def test_completion_rate_never_exceeds_100() -> None:
    # 一个任务项挂多份档案只计 1 项：2 项中 1 项已提交 -> 50%
    assert float(task_service.completion_rate(5, 2)) == 40.0
    assert float(task_service.completion_rate(2, 1)) == 50.0
    assert float(task_service.completion_rate(2, 2)) == 100.0
    # required 为 0 视为 100%
    assert float(task_service.completion_rate(0, 0)) == 0.0


def test_derive_task_status() -> None:
    """任务汇总状态由 completed（审核通过）派生；提交/待审核不算完成。"""
    today = dt.date(2026, 6, 1)
    assert (
        task_service.derive_task_status(
            required=5, completed=2, deadline=None, today=today, current_status="pending"
        )
        == "partial"
    )
    assert (
        task_service.derive_task_status(
            required=5, completed=5, deadline=None, today=today, current_status="partial"
        )
        == "completed"
    )
    assert (
        task_service.derive_task_status(
            required=0, completed=0, deadline=None, today=today, current_status="pending"
        )
        == "completed"
    )
    # 全部已提交但一项都没审核通过 → 不算完成
    assert (
        task_service.derive_task_status(
            required=3, completed=0, deadline=None, today=today, current_status="pending"
        )
        == "pending"
    )
    assert (
        task_service.derive_task_status(
            required=3,
            completed=0,
            deadline=dt.date(2026, 5, 1),
            today=today,
            current_status="pending",
        )
        == "overdue"
    )
    # 取消状态保持不变
    assert (
        task_service.derive_task_status(
            required=3, completed=0, deadline=None, today=today, current_status="cancelled"
        )
        == "cancelled"
    )


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
def test_task_endpoints_require_auth(client: TestClient) -> None:
    assert client.get("/api/v1/archive-tasks").status_code == 401
    assert client.get("/api/v1/academic-years").status_code == 401


def test_generate_endpoint_retired(client_as) -> None:
    """8.15：`POST /archive-tasks/generate` 已下线——路由不存在（404/405），消除双写风险。"""
    resp = client_as(_SUPER).post(
        "/api/v1/archive-tasks/generate",
        json={"year": 2026, "confirm": False},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code in (404, 405)


def test_teacher_task_channel_closed(client_as) -> None:
    """Phase 24 D1：教师彻底退出任务通道（撤 task:view/submit/publish/manage）。

    教师仍可登录、仍走「我的档案维护」；任务接口一律 403（后端强制，不靠前端隐藏）。
    """
    resp = client_as(_TEACHER).get("/api/v1/archive-tasks/my")
    assert resp.status_code == 403


def test_export_requires_statistics_permission(client_as) -> None:
    # 教研室管理员有 task:view 但没有 statistics:export
    resp = client_as(_DEPT).get("/api/v1/archive-tasks/export")
    assert resp.status_code == 403


def test_export_success(client_as, monkeypatch) -> None:
    async def _fake_export(session, **kwargs):  # noqa: ANN001, ANN202
        return b"PK-fake-tasks"

    monkeypatch.setattr(task_service, "export_tasks", _fake_export)
    resp = client_as(_SUPER).get("/api/v1/archive-tasks/export")
    assert resp.status_code == 200
    assert resp.content == b"PK-fake-tasks"
    assert "attachment" in resp.headers.get("content-disposition", "")


def test_academic_year_list_open_to_teacher(client_as, monkeypatch) -> None:
    async def _fake_list(session):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(academic_year_service, "list_years", _fake_list)
    resp = client_as(_TEACHER).get("/api/v1/academic-years")
    assert resp.status_code == 200
    assert resp.json()["data"] == []


def test_academic_year_create_requires_config_permission(client_as) -> None:
    resp = client_as(_TEACHER).post(
        "/api/v1/academic-years",
        json={"start_year": 2026},
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_set_current_year_success(client_as, monkeypatch) -> None:
    async def _fake_set_current(session, *, principal, start_year, meta):  # noqa: ANN001, ANN202
        import datetime as _dt

        return AcademicYearRead(
            id=1,
            label=f"{start_year}-{start_year + 1}",
            start_year=start_year,
            end_year=start_year + 1,
            start_date=_dt.date(start_year, 9, 1),
            end_date=_dt.date(start_year + 1, 8, 31),
            term1_start_date=_dt.date(start_year, 9, 1),
            term1_end_date=_dt.date(start_year + 1, 1, 31),
            term1_deadline=_dt.date(start_year + 1, 1, 31),
            term2_start_date=_dt.date(start_year + 1, 2, 1),
            term2_end_date=_dt.date(start_year + 1, 8, 31),
            term2_deadline=_dt.date(start_year + 1, 8, 31),
            current_term=1,
            is_current=True,
            status=1,
        )

    monkeypatch.setattr(academic_year_service, "set_current", _fake_set_current)
    resp = client_as(_SUPER).patch(
        "/api/v1/academic-years/2026/current",
        headers=CSRF_HEADERS,
        cookies=CSRF_COOKIES,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["is_current"] is True


def test_task_status_enum_in_response_schema() -> None:
    assert TaskStatus.PARTIAL.value == "partial"


def test_task_is_organization_level() -> None:
    """任务按组织拆分（不含负责人）；负责人只存在于任务项。"""
    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
    from app.schemas.tasks import TaskRead

    assert not hasattr(ArchiveAnnualTask, "responsible_user_id")
    assert hasattr(ArchiveAnnualTaskItem, "responsible_user_id")
    assert "responsible_user_id" not in TaskRead.model_fields
    assert "responsible_name" not in TaskRead.model_fields


# --------------------------------------------------------------------------- #
# 方案 C 完整版：填报周期 → 学期粒度
# --------------------------------------------------------------------------- #
def test_plan_terms_per_frequency() -> None:
    """口径（2026-09-28 拍板）：semester→两学期；annual/na→全学年；on_change/first→不自动。"""
    assert task_service.plan_terms("semester") == (1, 2)
    for freq in ("annual", "na", None, ""):
        assert task_service.plan_terms(freq) == (0,)
    # 事件/首次触发型：不自动生成，需在发布任务时单独建立
    for freq in ("on_change", "first"):
        assert task_service.plan_terms(freq) == ()


def test_default_term_deadlines_are_seed_values_not_code_rules() -> None:
    """默认学期截止是**创建学年时写入的数据**（可改），并非生成逻辑里的固定规则。"""
    from app.core.bootstrap_data import build_academic_years, default_term_deadlines

    year_end = dt.date(2027, 8, 31)
    assert default_term_deadlines(2026, year_end) == (dt.date(2027, 1, 31), year_end)
    seeds = build_academic_years(2026, today=dt.date(2026, 10, 1))
    assert all(seed.term1_deadline < seed.term2_deadline for seed in seeds)
    assert all(seed.start_date <= seed.term1_deadline for seed in seeds)


def test_academic_year_read_exposes_term_deadlines() -> None:
    from app.schemas.academic_years import AcademicYearCreate, AcademicYearRead

    assert "term1_deadline" in AcademicYearRead.model_fields
    assert "term2_deadline" in AcademicYearRead.model_fields
    assert "term1_deadline" in AcademicYearCreate.model_fields
    assert "term2_deadline" in AcademicYearCreate.model_fields


# --------------------------------------------------------------------------- #
# Phase 16.4：提交 → 审核闭环
# --------------------------------------------------------------------------- #
def test_review_request_requires_reject_reason() -> None:
    from pydantic import ValidationError

    from app.schemas.tasks import TaskReviewRequest

    # 受理 / 通过 不需要原因
    assert TaskReviewRequest(action="start").reject_reason is None
    assert TaskReviewRequest(action="approve").reject_reason is None
    # 退回必须填写原因（空白也不行）
    with pytest.raises(ValidationError):
        TaskReviewRequest(action="reject")
    with pytest.raises(ValidationError):
        TaskReviewRequest(action="reject", reject_reason="   ")
    ok = TaskReviewRequest(action="reject", reject_reason="  缺少 2026-2027 第二学期数据  ")
    assert ok.reject_reason == "缺少 2026-2027 第二学期数据"


def test_review_service_forbids_self_scope_and_self_review(monkeypatch) -> None:
    """不得自审；审核链没解析到本人，即便 SELF 数据范围也不可审。

    2026-10-03 修正：旧断言写的是「SELF 范围在读库前直接拒绝」，
    但 2026-10-01 起审核入口已不再做数据范围前置拦截（`review_item` 只校验
    ① 非本人负责 ② 审核链命中），SELF 的约束由 `resolve_reviewers`
    不把提交人算作审核人来保证（见 test_phase23_stage2 / review_grant_service）。
    """
    import asyncio
    from types import SimpleNamespace

    from app.core.errors import BusinessError, ErrorCode
    from app.schemas.tasks import TaskReviewRequest

    payload = TaskReviewRequest(action="approve")

    async def _item(session, item_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(
            id=1,
            task_id=5,
            item_no=1,
            status="submitted",
            responsible_user_id=_SUPER.user_id,
            reject_reason=None,
            reviewed_by=None,
            reviewed_at=None,
        )

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(id=5, college_id=10, department_id=20)

    monkeypatch.setattr(task_service, "_get_item", _item)
    monkeypatch.setattr(task_service, "_get_task", _task)

    # 1) 审核自己负责的任务项 → 403（不得自审）
    with pytest.raises(BusinessError) as exc2:
        asyncio.run(
            task_service.review_item(
                _PdfSession(), principal=_SUPER, item_id=1, payload=payload, meta={}
            )
        )
    assert exc2.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "本人负责" in exc2.value.message

    # 2) 教师（SELF 数据范围）审核他人任务项，但审核链没解析到自己 → 403
    async def _reviewers(session, *, item, task):  # noqa: ANN001, ANN202
        return {999}

    monkeypatch.setattr(task_service, "_reviewers_for_item", _reviewers)

    async def _other(session, item_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(
            id=1,
            task_id=5,
            item_no=1,
            status="submitted",
            responsible_user_id=99,
            reject_reason=None,
            reviewed_by=None,
            reviewed_at=None,
        )

    monkeypatch.setattr(task_service, "_get_item", _other)
    with pytest.raises(BusinessError) as exc3:
        asyncio.run(
            task_service.review_item(
                _PdfSession(), principal=_TEACHER, item_id=1, payload=payload, meta={}
            )
        )
    assert exc3.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "审核授权范围" in exc3.value.message


def test_submit_requires_existing_archive(monkeypatch) -> None:
    """提交前置：必须已有有效档案；无档案 → 400。"""
    import asyncio
    from types import SimpleNamespace

    from app.core.errors import BusinessError, ErrorCode

    item = SimpleNamespace(
        id=1,
        task_id=5,
        item_no=1,
        status="pending",
        responsible_user_id=_TEACHER.user_id,
        submitted_at=None,
    )

    async def _item(session, item_id):  # noqa: ANN001, ANN202
        return item

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(id=5)

    async def _counts(session, item_ids):  # noqa: ANN001, ANN202
        return {1: 0}

    async def _block(session, *, task, item):  # noqa: ANN001, ANN202
        return "请先上传档案或填写在线表单再提交"

    monkeypatch.setattr(task_service, "_get_item", _item)
    monkeypatch.setattr(task_service, "_get_task", _task)
    monkeypatch.setattr(task_service.task_repository, "archive_counts_by_item", _counts)
    # Phase 18：无档案时回退到在线表单路径，由表单引擎给出拒绝原因
    monkeypatch.setattr(form_service, "submit_block_reason", _block)

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            task_service.submit_item(None, principal=_TEACHER, item_id=1, meta={})
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "先上传档案" in exc.value.message


def test_submit_sets_submitted_not_completed(monkeypatch) -> None:
    """提交后状态为 submitted（**不是** completed），并记录提交时间。"""
    import asyncio
    from types import SimpleNamespace

    from app.schemas.tasks import TaskItemRead

    item = SimpleNamespace(
        id=1,
        task_id=5,
        item_no=1,
        status="rejected",
        responsible_user_id=_TEACHER.user_id,
        submitted_at=None,
        reject_reason="上一次退回原因",
    )
    calls: list[str] = []

    async def _item(session, item_id):  # noqa: ANN001, ANN202
        return item

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        # 审核链解析要读任务组织（college_id / department_id）
        return SimpleNamespace(id=5, college_id=10, department_id=20)

    async def _counts(session, item_ids):  # noqa: ANN001, ANN202
        return {1: 2}

    async def _recalc(session, task):  # noqa: ANN001, ANN202
        calls.append("recalc")

    async def _audit(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        calls.append("audit")

    async def _notify(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        # Phase 16.6：提交进入审核会在同一事务内通知审核人
        calls.append("notify")
        return 0

    async def _reads(session, items):  # noqa: ANN001, ANN202
        return [
            TaskItemRead(
                id=item.id,
                task_id=item.task_id,
                item_no=item.item_no,
                title="负责人变动记录",
                responsible_user_id=item.responsible_user_id,
                status=item.status,
                reject_reason=item.reject_reason,
            )
        ]

    monkeypatch.setattr(task_service, "_get_item", _item)
    monkeypatch.setattr(task_service, "_get_task", _task)
    monkeypatch.setattr(task_service.task_repository, "archive_counts_by_item", _counts)
    monkeypatch.setattr(task_service, "recalculate_task", _recalc)
    monkeypatch.setattr(task_service, "_audit", _audit)
    monkeypatch.setattr(task_service, "_item_reads", _reads)
    monkeypatch.setattr(notification_service, "notify_submitted", _notify)

    async def _reviewers(session, *, item, task, responsible_roles=None):  # noqa: ANN001, ANN202
        # 本用例要验的是「提交 ≠ 完成」，必须让审核链解析出审核人，
        # 否则走免审直通分支会直接 completed（见 submit_item 的 auto_approved）。
        return {999}

    monkeypatch.setattr(task_service, "_reviewers_for_item", _reviewers)

    async def _prune(session, *, task_item_id):  # noqa: ANN001, ANN202
        # 2026-10-03：提交流程会先清空闲表实例，旧调用传 session=None 会在这里炸。
        return []

    monkeypatch.setattr(form_service, "prune_empty_instances", _prune)

    result = asyncio.run(
        task_service.submit_item(_PdfSession(), principal=_TEACHER, item_id=1, meta={})
    )

    assert item.status == "submitted"  # 提交 ≠ 完成
    assert item.submitted_at is not None
    assert str(result.status) == "submitted"
    assert calls == ["recalc", "notify", "audit"]


def test_term_name_labels() -> None:
    assert task_service.term_name(0) == "全学年"
    assert task_service.term_name(1) == "第一学期"
    assert task_service.term_name(2) == "第二学期"
    assert task_service.term_name(9) == "全学年"  # 未知取值回退


def test_term_and_frequency_columns_and_unique_key() -> None:
    from app.models.category import ArchiveCategory
    from app.models.task import ArchiveAnnualTask
    from app.schemas.tasks import TaskRead

    assert "term" in ArchiveAnnualTask.__table__.columns
    assert "form_frequency" in ArchiveCategory.__table__.columns
    assert "term" in TaskRead.model_fields
    assert "term_name" in TaskRead.model_fields
    uq = next(i for i in ArchiveAnnualTask.__table__.indexes if i.name == "uq_task_scope")
    assert [c.name for c in uq.columns] == [
        "year",
        "term",
        "category_id",
        "college_id",
        "department_id",
    ]


# --------------------------------------------------------------------------- #
# Phase 21：审核通过自动生成归档 PDF
# --------------------------------------------------------------------------- #
class _PdfResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value

    def all(self) -> list:
        # 审核链要读用户角色（`user_repository.roles_for_users` → `result.all()`）。
        return []

    def scalars(self) -> _PdfScalars:
        # `form_pdf_service.instances_for_item` 用 `.scalars().all()`；返回空 = 无表单实例。
        return _PdfScalars([])


class _PdfScalars:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def all(self) -> list:
        return self._rows

    def first(self) -> object:
        return self._rows[0] if self._rows else None


class _PdfSession:
    def __init__(self, value: object = None) -> None:
        self._value = value

    async def execute(self, sql: object) -> _PdfResult:  # noqa: ANN001
        return _PdfResult(self._value)

    async def scalar(self, sql: object) -> object:  # noqa: ANN001
        # 2026-10-03：`resolve_reviewers` 会取业务日期（`system_config_service.business_today`
        # → `session.scalar`）。返回 None 即「未配置业务时区」→ 走默认 Asia/Shanghai，可预期。
        return None


def _approve_setup(monkeypatch, reviewer_id: int = 1):  # noqa: ANN202
    """审核通过路径的公共桩：返回 (item, audits, gen_calls)。

    `reviewer_id`：被解析出的审核人；`review_item` 要求「当前主体 ∈ 审核人集合」，
    这里直接把审核链解析结果定为该 id（审核授权解析本身由 test_phase23_stage2 覆盖）。
    """
    from types import SimpleNamespace

    item = SimpleNamespace(
        id=1,
        task_id=5,
        item_no=1,
        status="submitted",
        responsible_user_id=7,
        reject_reason="旧原因",
        reviewed_by=None,
        reviewed_at=None,
    )
    audits: list[dict] = []
    gen_calls: list[int] = []
    pdf = SimpleNamespace(pdf_no="PDF-2026-18-1-000001")

    async def _item(session, item_id):  # noqa: ANN001, ANN202
        return item

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        # 2026-10-03：审核链要读任务所属组织（college_id / department_id 用于
        # resolve_reviewers 定位组织），旧桩只有 id → AttributeError。
        return SimpleNamespace(id=task_id, college_id=10, department_id=20)

    async def _scope(session, principal, task):  # noqa: ANN001, ANN202
        return None

    async def _recalc(session, task):  # noqa: ANN001, ANN202
        return None

    async def _audit(session, principal, op_type, **kwargs):  # noqa: ANN001, ANN003, ANN202
        audits.append(kwargs)

    async def _reads(session, items):  # noqa: ANN001, ANN202
        return [SimpleNamespace(status=items[0].status)]

    async def _gen(session, *, principal, instance_id):  # noqa: ANN001, ANN202
        gen_calls.append(instance_id)
        return pdf

    async def _reviewers(session, *, item, task):  # noqa: ANN001, ANN202
        return {reviewer_id}

    monkeypatch.setattr(task_service, "_get_item", _item)
    monkeypatch.setattr(task_service, "_get_task", _task)
    monkeypatch.setattr(task_service, "_reviewers_for_item", _reviewers)
    monkeypatch.setattr(task_service, "_ensure_task_scope", _scope)
    monkeypatch.setattr(task_service, "recalculate_task", _recalc)
    monkeypatch.setattr(task_service, "_audit", _audit)
    monkeypatch.setattr(task_service, "_item_reads", _reads)
    monkeypatch.setattr(form_pdf_service, "generate_pdf", _gen)
    return item, audits, gen_calls, pdf


def test_review_approve_no_longer_generates_pdf(monkeypatch) -> None:
    """**Phase 129（DR-008，断言 d）**：approve → completed，但**不再生成归档 PDF**。

    原用例（Phase 21）断言 `gen_calls == [50]` 且审计带 `pdf_nos`；本批起「归档件」改为
    **按当前内容渲染的视图**（读路径 `form_pdf_service.render_instance_pdf`），提交与审核
    都**不再产生 PDF 文件** —— 故 `instances_for_item` 一次都不该被调（一旦被调即回归）。
    """
    import asyncio

    from app.schemas.tasks import TaskReviewRequest

    item, audits, gen_calls, _pdf = _approve_setup(monkeypatch)

    async def _insts(session, *, task_item_id, only_filled=True):  # noqa: ANN001, ANN202
        raise AssertionError("Phase 129：审核通过不应再枚举实例去生成 PDF")

    monkeypatch.setattr(form_pdf_service, "instances_for_item", _insts)

    result = asyncio.run(
        task_service.review_item(
            _PdfSession(),
            principal=_SUPER,
            item_id=1,
            payload=TaskReviewRequest(action="approve"),
            meta={},
        )
    )
    assert str(result.status) == "completed"
    assert gen_calls == []
    # no-op 的返回形状保留（便于回退）：pdf_generated=None；pdf_nos 不再出现
    assert audits[0]["detail"]["pdf_generated"] is None
    assert "pdf_nos" not in audits[0]["detail"]
    assert item.reject_reason is None  # 通过清空退回原因


def test_review_approve_skips_pdf_without_instance(monkeypatch) -> None:
    """纯档案附件路径（无表单实例）→ 跳过生成，pdf_generated=None。"""
    import asyncio

    from app.schemas.tasks import TaskReviewRequest

    _item, audits, gen_calls, _pdf = _approve_setup(monkeypatch)

    async def _insts(session, *, task_item_id, only_filled=True):  # noqa: ANN001, ANN202
        # 纯附件路径：任务项下没有任何表单实例 —— 直接返回空列表
        return []

    monkeypatch.setattr(form_pdf_service, "instances_for_item", _insts)
    asyncio.run(
        task_service.review_item(
            _PdfSession(),
            principal=_SUPER,
            item_id=1,
            payload=TaskReviewRequest(action="approve"),
            meta={},
        )
    )
    assert gen_calls == []
    assert audits[0]["detail"]["pdf_generated"] is None


def test_review_approve_has_no_pdf_step_to_fail(monkeypatch) -> None:
    """**Phase 129（DR-008，断言 d 的反面）**：审核通过**已没有 PDF 步骤**，故「PDF 失败」

    不可能再发生 —— 反向钉住：即便把旧的 PDF 入口全换成会炸的桩，审核照样通过，
    且审计里不再出现 `pdf_error` / `pdf_nos`。

    原用例（Phase 21）让 `generate_pdf` 抛异常来证明「PDF 失败不阻断审核」；本批起该步骤
    整体消失，故改为证明「这条失败路径已不存在」。
    """
    import asyncio

    from app.schemas.tasks import TaskReviewRequest

    _item, audits, gen_calls, _pdf = _approve_setup(monkeypatch)

    async def _insts(session, *, task_item_id, only_filled=True):  # noqa: ANN001, ANN202
        raise AssertionError("Phase 129：审核通过不应再枚举实例去生成 PDF")

    async def _gen_boom(session, *, principal, instance_id):  # noqa: ANN001, ANN202
        gen_calls.append(instance_id)
        raise RuntimeError("转换服务不可用（未安装 LibreOffice）")

    monkeypatch.setattr(form_pdf_service, "instances_for_item", _insts)
    monkeypatch.setattr(form_pdf_service, "generate_pdf", _gen_boom)
    result = asyncio.run(
        task_service.review_item(
            _PdfSession(),
            principal=_SUPER,
            item_id=1,
            payload=TaskReviewRequest(action="approve"),
            meta={},
        )
    )
    assert str(result.status) == "completed"  # 不阻断审核
    assert gen_calls == []
    assert audits[0]["detail"]["pdf_generated"] is None
    assert "pdf_error" not in audits[0]["detail"]
