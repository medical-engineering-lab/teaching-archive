# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service.review_item`（受理 / 通过 / 退回）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`review_item`（`:1248-1339`，92 行 / 40 语句）承 `submit_item` 的下游。
`tests/test_tasks.py` 已盖住 **通过（approve）** 三例，本文件补齐剩下 14 行，落在三条支路：

1. **驳回状态面**：`pending` / `completed` / `rejected` / `waived` → 400（仅 submitted/reviewing 可审）。
2. **`start` 受理**：`submitted` → `reviewing`；**不**走 PDF / 归档，也**不**发通知。
3. **`reject` 退回**：`rejected` + 落退回原因 + 通知负责人；已归档成果**拉回 `draft`**。
4. **归档失败不阻断**：`_archive_on_approve` 抛异常 → `archive_error`（**安全文案**）落审计，
   审核仍判 `completed`。

**桩纪律**（交办 §2）：`_get_item` / `_get_task` / `_reviewers_for_item` /
`recalculate_task` / `_item_reads` / `_demote_archive_on_reject` / `_archive_on_approve` /
`_audit` 全部跑**真实实现**，只换 repository、`form_pdf_service`、`notification_service`、
审核授权这些**边界**。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, OperationType
from app.repositories import archive_repository, audit_repository, task_repository, user_repository
from app.schemas.tasks import TaskReviewRequest
from app.services import (
    form_pdf_service,
    notification_service,
    review_grant_service,
    system_config_service,
    task_service,
)

COLLEGE = 10
DEPARTMENT = 20
TASK_ID = 5
ITEM_ID = 1
MEMBER = 101  # 负责人（教师）
REVIEWER = 1  # 审核人（管理员）
TODAY = dt.date(2026, 10, 1)
DEADLINE = dt.date(2027, 8, 31)


# --------------------------------------------------------------------------- #
# 主体 / 实体
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    return Principal(
        user_id=REVIEWER,
        username="admin",
        real_name="管理员",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(),
        data_scope=DataScope.DEPARTMENT,
        is_super=False,
    )


def _item(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": ITEM_ID,
        "task_id": TASK_ID,
        "item_no": 1,
        "title": "教学计划",
        "status": "submitted",
        "responsible_user_id": MEMBER,
        "submitted_at": dt.datetime(2026, 9, 1, tzinfo=dt.UTC),
        "reject_reason": None,
        "reviewed_by": None,
        "reviewed_at": None,
        "archive_count": 1,
        "assigned_by": None,
        "remark": None,
        "deadline": DEADLINE,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _task(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": TASK_ID,
        "year": 2026,
        "term": 0,
        "category_id": 7,
        "topic_id": None,  # 缺省未绑主题 → `_archive_on_approve` 立即返回兜底
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "status": "pending",
        "kind": "ANNUAL",
        "bind_mode": "NONE",
        "allow_extra": True,
        "requirement": None,
        "deadline": DEADLINE,
        "required_count": 0,
        "submitted_count": 0,
        "completed_count": 0,
        "reviewing_count": 0,
        "rejected_count": 0,
        "overdue_count": 0,
        "pending_count": 0,
        "completion_rate": Decimal("0"),
        "updated_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _archive(**kw: Any) -> Any:
    base: dict[str, Any] = {"id": 7001, "archive_no": "JG-2026-001-000001", "status": "archived"}
    base.update(kw)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- #
# 会话桩
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def __iter__(self) -> Any:
        return iter(self._rows)


class _Session:
    """最小桩：`execute` 按队列吐行。

    队列元素是 `list` → 当作结果行；是 `BaseException` → **抛它**
    （用来模拟「这一枪打库就失败」，验「失败不阻断」的兜底分支）。
    """

    def __init__(self, exec_queue: list[Any] | None = None) -> None:
        self._exec = list(exec_queue or [])
        self.flushes = 0

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        if not self._exec:
            # 「少给」会红：队列被耗尽后还继续 execute，说明调用方少给了结果。
            raise AssertionError("session.execute 调用次数超过队列长度（少给了结果）")
        row = self._exec.pop(0)
        if isinstance(row, BaseException):
            raise row
        return _Result(row)

    def assert_consumed(self) -> None:
        # 「多给」会假绿：队列有剩余未消费，说明某个本该 consume 结果的分支没走到。
        assert not self._exec, (
            f"session.execute 队列还剩 {len(self._exec)} 个结果未消费（多给了）"
        )

    def add(self, obj: Any) -> None:  # noqa: ARG002
        return None

    async def delete(self, obj: Any) -> None:  # noqa: ARG002
        return None

    async def flush(self) -> None:
        self.flushes += 1


class _Ctx:
    def __init__(self) -> None:
        self.item: Any = _item()
        self.task: Any = _task()
        self.reviewers: set[int] = {REVIEWER}
        self.instances: list[Any] = []
        self.roles: dict[int, list[Any]] = {}
        self.labels: dict[int, tuple[str, str]] = {MEMBER: ("u101", "张三")}
        self.audits: list[dict[str, Any]] = []
        self.rejected_notices: list[dict[str, Any]] = []


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _get_item(session: Any, item_id: int) -> Any:  # noqa: ARG001
        return ctx.item

    async def _get_task(session: Any, task_id: int) -> Any:  # noqa: ARG001
        return ctx.task

    async def _list_items(session: Any, task_id: int) -> list[Any]:  # noqa: ARG001
        return [ctx.item]

    async def _counts(session: Any, item_ids: list[int]) -> dict[int, int]:  # noqa: ARG001
        return {ITEM_ID: 1}

    async def _business_today(session: Any) -> dt.date:  # noqa: ARG001
        return TODAY

    async def _roles(session: Any, user_ids: list[int]) -> dict[int, list[Any]]:  # noqa: ARG001
        return ctx.roles

    async def _labels(session: Any, user_ids: list[int]) -> dict[int, tuple[str, str]]:  # noqa: ARG001
        return ctx.labels

    async def _tasks_by_ids(session: Any, task_ids: list[int]) -> dict[int, Any]:  # noqa: ARG001
        return {TASK_ID: ctx.task}

    async def _resolve(session: Any, **kw: Any) -> set[int]:  # noqa: ARG001
        return set(ctx.reviewers)

    async def _audit_log(session: Any, **kw: Any) -> None:  # noqa: ARG001
        ctx.audits.append(kw)

    async def _notify_rejected(session: Any, **kw: Any) -> int:  # noqa: ARG001
        ctx.rejected_notices.append(kw)
        return 1

    async def _instances(session: Any, *, task_item_id: int, only_filled: bool = True) -> list[Any]:  # noqa: ARG001
        return list(ctx.instances)

    monkeypatch.setattr(task_repository, "get_item", _get_item)
    monkeypatch.setattr(task_repository, "get_task_by_id", _get_task)
    monkeypatch.setattr(task_repository, "list_items", _list_items)
    monkeypatch.setattr(task_repository, "archive_counts_by_item", _counts)
    monkeypatch.setattr(task_repository, "get_tasks_by_ids", _tasks_by_ids)
    monkeypatch.setattr(user_repository, "roles_for_users", _roles)
    monkeypatch.setattr(user_repository, "user_labels", _labels)
    monkeypatch.setattr(system_config_service, "business_today", _business_today)
    monkeypatch.setattr(review_grant_service, "resolve_reviewers", _resolve)
    monkeypatch.setattr(audit_repository, "create_operation_log", _audit_log)
    monkeypatch.setattr(notification_service, "notify_rejected", _notify_rejected)
    monkeypatch.setattr(form_pdf_service, "instances_for_item", _instances)
    return ctx


async def _call(
    session: _Session,
    *,
    action: str = "approve",
    reject_reason: str | None = None,
    principal: Principal | None = None,
) -> Any:
    payload = TaskReviewRequest(action=action, reject_reason=reject_reason)
    return await task_service.review_item(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        item_id=ITEM_ID,
        payload=payload,
        meta={},
    )


# =========================================================================== #
# §1 状态面
# =========================================================================== #
@pytest.mark.parametrize("status", ["pending", "completed", "rejected", "waived"])
@pytest.mark.asyncio
async def test_status_not_reviewable_400(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    """仅 `submitted` / `reviewing` 可审核；其余一律 400（含已退回 —— 退回后要重新提交）。"""
    ctx = _patch(monkeypatch)
    ctx.item = _item(status=status)

    with pytest.raises(BusinessError) as exc:
        await _call(_Session())

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert f"当前状态（{status}）不可审核" in exc.value.message


# =========================================================================== #
# §2 `start` 受理
# =========================================================================== #
@pytest.mark.asyncio
async def test_start_moves_to_reviewing(monkeypatch: pytest.MonkeyPatch) -> None:
    """受理 → `reviewing`；**不**生成 PDF、**不**归档、**不**发通知（受理只是占位）。"""
    ctx = _patch(monkeypatch)
    sess = _Session(exec_queue=[[]])  # `_item_reads` → `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess, action="start")

    assert ctx.item.status == "reviewing"
    assert str(result.status) == "reviewing"
    assert ctx.item.reviewed_by is None  # 受理不算「审过」
    assert ctx.rejected_notices == []
    detail = ctx.audits[0]["detail"]
    assert detail == {
        "item_id": ITEM_ID,
        "item_no": 1,
        "action": "start",
        "status": "reviewing",
        "reject_reason": None,
    }
    assert ctx.audits[0]["operation_type"] == OperationType.REVIEW
    assert ctx.audits[0]["target_id"] == TASK_ID
    assert ctx.audits[0]["target_name"] == f"任务 {TASK_ID} / 任务项 1"
    sess.assert_consumed()


# =========================================================================== #
# §3 `approve` 通过（归档为尽力而为）
# =========================================================================== #
@pytest.mark.asyncio
async def test_approve_archives_and_audits_pdf_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    """通过 → `completed` + 记审核人/时刻；**无表单实例** → `pdf_generated=None`。

    任务未绑主题（`topic_id=None`）→ 归档返回明确的兜底理由，**不**抛异常，
    该理由被并进审计 detail（而不是吞掉）。
    """
    ctx = _patch(monkeypatch)
    ctx.instances = []
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess, action="approve")

    assert ctx.item.status == "completed"
    assert ctx.item.reject_reason is None
    assert ctx.item.reviewed_by == REVIEWER
    assert ctx.item.reviewed_at is not None
    assert str(result.status) == "completed"
    detail = ctx.audits[0]["detail"]
    assert detail["pdf_generated"] is None
    assert detail["pdf_count"] == 0
    assert detail["archive_error"] == "任务未绑定主题，无法自动归档"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_approve_survives_archive_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """归档链抛异常（如建档案失败）→ 审核**仍通过**，审计只记**安全文案**。

    这里刻意让 `_archive_on_approve` 真实跑到底再在 `archive_repository.create` 炸：
    打的是「归档失败不回滚审核事务」+「驱动/SQL 原文不进响应」两条契约。
    """
    ctx = _patch(monkeypatch)
    ctx.task = _task(topic_id=7)
    topic = SimpleNamespace(id=7, code="JG", name="教学建设")

    async def _boom(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        raise RuntimeError("asyncpg: relation archive does not exist")

    monkeypatch.setattr(archive_repository, "create", _boom)

    # ① 取主题 ② 取部门 ③ 取已有档案 ④ 取已用编号 ⑤ `_filled_forms_by_item` 查表单 → 无
    session = _Session(exec_queue=[[topic], [], [], [], []])

    result = await _call(session, action="approve")

    assert str(result.status) == "completed"  # 不阻断审核
    assert ctx.item.status == "completed"
    detail = ctx.audits[0]["detail"]
    assert detail["archive_error"] == "归档生成失败，请稍后重试或联系管理员"
    assert "asyncpg" not in detail["archive_error"]  # Phase 62：原文绝不外泄
    session.assert_consumed()


# =========================================================================== #
# §4 `reject` 退回
# =========================================================================== #
@pytest.mark.asyncio
async def test_reject_sets_reason_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    """退回 → `rejected` + 原因落库 + 通知负责人（含原因）。"""
    ctx = _patch(monkeypatch)
    # ① `_demote_archive_on_reject` 查已归档成果 → 无 ② `_filled_forms_by_item` 查表单 → 无
    sess = _Session(exec_queue=[[], []])

    result = await _call(sess, action="reject", reject_reason="缺少 2026-2027 第二学期数据")

    assert ctx.item.status == "rejected"
    assert ctx.item.reject_reason == "缺少 2026-2027 第二学期数据"
    assert ctx.item.reviewed_by == REVIEWER
    assert ctx.item.reviewed_at is not None
    assert str(result.status) == "rejected"
    assert len(ctx.rejected_notices) == 1
    assert ctx.rejected_notices[0]["reject_reason"] == "缺少 2026-2027 第二学期数据"
    detail = ctx.audits[0]["detail"]
    assert detail["action"] == "reject"
    assert detail["status"] == "rejected"
    assert detail["reject_reason"] == "缺少 2026-2027 第二学期数据"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_reject_demotes_archived_artifact(monkeypatch: pytest.MonkeyPatch) -> None:
    """退回时**已归档**成果必须拉回 `draft`（8.9 流水线 ⑤）—— 否则退回后档案仍是「已归档」。"""
    _patch(monkeypatch)
    archived = _archive(status="archived")
    # ① `_demote_archive_on_reject` 查到已归档成果 ② `_filled_forms_by_item` 查表单 → 无
    sess = _Session(exec_queue=[[archived], []])

    await _call(sess, action="reject", reject_reason="格式不符")

    assert archived.status == "draft"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_reject_without_archived_artifact_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有已归档成果时退回照常进行（`_demote_archive_on_reject` 空转，不抛）。"""
    ctx = _patch(monkeypatch)
    # ① `_demote_archive_on_reject` 查已归档成果 → 无 ② `_filled_forms_by_item` 查表单 → 无
    sess = _Session(exec_queue=[[], []])

    result = await _call(sess, action="reject", reject_reason="格式不符")

    assert str(result.status) == "rejected"
    assert ctx.rejected_notices[0]["reject_reason"] == "格式不符"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_reject_survives_demote_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """「拉回草稿」这一枪打库失败 → **不阻断退回**（退回是主动作，降级是副作用）。

    退回的语义价值在于「把任务项交回负责人重做」，不能因为档案降级失败就卡住。
    """
    ctx = _patch(monkeypatch)
    # ① `_demote_archive_on_reject` 这一枪打库失败 ② `_filled_forms_by_item` 查表单 → 无
    sess = _Session(exec_queue=[RuntimeError("db down"), []])

    result = await _call(
        sess,
        action="reject",
        reject_reason="格式不符",
    )

    assert str(result.status) == "rejected"
    assert ctx.item.status == "rejected"
    assert len(ctx.rejected_notices) == 1  # 通知照发
    sess.assert_consumed()
