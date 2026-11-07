# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service.submit_item`（提交进入审核 / 免审直通）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`submit_item`（`:1151-1245`，95 行 / 38 语句）的门面是「**提交 ≠ 完成**」：
有审核人就进 `submitted`，**解析不到审核人即免审直通 `completed`**。本文件补齐
`tests/test_tasks.py` 未盖到的 10 行，集中在三处：

1. **权限面**：非负责人且无 `task:submit` → 403；有 `task:submit` 的管理员可代提交。
2. **状态面**：`completed` / `reviewing` / `waived` 一律不可提交（仅 pending/overdue/rejected）。
3. **免审直通**（原缺口）：`completed` + `reviewed_by`/`reviewed_at` 落位、
   尽力而为的 PDF / 归档、归档失败**不阻断**。

**桩纪律**（交办 §2）：`_get_item` / `_get_task` / `_ensure_submit_rights` /
`_reviewers_for_item` / `recalculate_task` / `_item_reads` / `_generate_pdf_on_approve` /
`_archive_on_approve` / `_audit` 全部跑**真实实现**，只换 repository、`form_service`、
`form_pdf_service`、`notification_service`、审核授权这些**边界**。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope
from app.repositories import (
    audit_repository,
    task_repository,
    user_repository,
)
from app.services import (
    form_pdf_service,
    form_service,
    notification_service,
    review_grant_service,
    system_config_service,
    task_service,
)

COLLEGE = 10
DEPARTMENT = 20
TASK_ID = 5
ITEM_ID = 1
MEMBER = 101
OTHER = 999
TODAY = dt.date(2026, 10, 1)
DEADLINE = dt.date(2027, 8, 31)
SUBMIT_PERM = "task:submit"


# --------------------------------------------------------------------------- #
# 主体 / 实体
# --------------------------------------------------------------------------- #
def _principal(
    *, user_id: int = MEMBER, scope: DataScope = DataScope.SELF, submit: bool = False
) -> Principal:
    perms = frozenset({SUBMIT_PERM}) if submit else frozenset()
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        roles=("TEACHER",),
        permissions=perms,
        data_scope=scope,
        is_super=False,
    )


def _item(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": ITEM_ID,
        "task_id": TASK_ID,
        "item_no": 1,
        "title": "教学计划",
        "status": "pending",
        "responsible_user_id": MEMBER,
        "submitted_at": None,
        "reject_reason": "上次被退回",
        "reviewed_by": None,
        "reviewed_at": None,
        "archive_count": 0,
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
        "topic_id": 7,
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


class _Session:
    def __init__(self, exec_queue: list[list[Any]] | None = None) -> None:
        self._exec = [list(q) for q in (exec_queue or [])]
        self.flushes = 0

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        if not self._exec:
            # 「少给」会红：队列被耗尽后还继续 execute，说明调用方少给了结果。
            raise AssertionError("session.execute 调用次数超过队列长度（少给了结果）")
        return _Result(self._exec.pop(0))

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
        self.counts: dict[int, int] = {ITEM_ID: 1}
        self.roles: dict[int, list[Any]] = {}
        self.labels: dict[int, tuple[str, str]] = {MEMBER: ("u101", "张三")}
        self.reviewers: set[int] = {1}
        self.block_reason: str | None = None
        self.pruned: list[int] = []
        self.instances: list[Any] = []
        self.audits: list[dict[str, Any]] = []
        self.submitted_notices: list[dict[str, Any]] = []


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _get_item(session: Any, item_id: int) -> Any:  # noqa: ARG001
        return ctx.item

    async def _get_task(session: Any, task_id: int) -> Any:  # noqa: ARG001
        return ctx.task

    async def _list_items(session: Any, task_id: int) -> list[Any]:  # noqa: ARG001
        return [ctx.item]

    async def _counts(session: Any, item_ids: list[int]) -> dict[int, int]:  # noqa: ARG001
        return ctx.counts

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

    async def _notify_submitted(session: Any, **kw: Any) -> int:  # noqa: ARG001
        ctx.submitted_notices.append(kw)
        return 1

    async def _block_reason(session: Any, *, task: Any, item: Any) -> str | None:  # noqa: ARG001
        return ctx.block_reason

    async def _prune(session: Any, *, task_item_id: int) -> list[int]:  # noqa: ARG001
        return list(ctx.pruned)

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
    monkeypatch.setattr(notification_service, "notify_submitted", _notify_submitted)
    monkeypatch.setattr(form_service, "submit_block_reason", _block_reason)
    monkeypatch.setattr(form_service, "prune_empty_instances", _prune)
    monkeypatch.setattr(form_pdf_service, "instances_for_item", _instances)
    return ctx


async def _call(
    session: _Session, *, principal: Principal | None = None, meta: dict[str, Any] | None = None
) -> Any:
    return await task_service.submit_item(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        item_id=ITEM_ID,
        meta=meta if meta is not None else {},
    )


# =========================================================================== #
# §1 权限面（真实 `_ensure_submit_rights`）
# =========================================================================== #
@pytest.mark.asyncio
async def test_non_owner_without_submit_permission_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """既不是负责人、又没有 `task:submit` → 403（Phase 23 阶段四 4.3 起该码独立于 `task:manage`）。"""
    ctx = _patch(monkeypatch)
    ctx.item = _item(responsible_user_id=OTHER)

    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), principal=_principal(user_id=MEMBER))

    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "只有负责人本人或具备提交权限的管理员可以提交" in exc.value.message


@pytest.mark.asyncio
async def test_admin_with_submit_permission_can_submit_for_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """持 `task:submit` 且数据范围覆盖 → 可代提交（走 `_ensure_task_scope`）。"""
    ctx = _patch(monkeypatch)
    ctx.item = _item(responsible_user_id=OTHER)
    ctx.reviewers = {1}
    sess = _Session(exec_queue=[[]])  # `_item_reads` → `_filled_forms_by_item` 查表单 → 无

    result = await _call(
        sess,
        principal=_principal(user_id=MEMBER, scope=DataScope.ALL, submit=True),
    )

    assert str(result.status) == "submitted"
    assert ctx.item.status == "submitted"
    sess.assert_consumed()


@pytest.mark.parametrize("status", ["completed", "reviewing", "waived"])
@pytest.mark.asyncio
async def test_status_not_submittable_400(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    """仅 pending / overdue / rejected 可提交；其余一律 400（含评审中与已豁免）。"""
    ctx = _patch(monkeypatch)
    ctx.item = _item(status=status)

    with pytest.raises(BusinessError) as exc:
        await _call(_Session())

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert f"当前状态（{status}）不可提交" in exc.value.message


# =========================================================================== #
# §2 提交内容前置（无档案 → 允许在线表单路径）
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_archive_and_no_form_content_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """无档案且在线表单也没内容 → 400，文案来自表单引擎（不是任务服务自己编的）。"""
    ctx = _patch(monkeypatch)
    ctx.counts = {}
    ctx.block_reason = "请先上传档案或填写在线表单再提交"

    with pytest.raises(BusinessError) as exc:
        await _call(_Session())

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.message == "请先上传档案或填写在线表单再提交"


@pytest.mark.asyncio
async def test_no_archive_but_form_content_ok_proceeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 18 放宽：无档案但表单内容完整 → 放行（`submit_block_reason` 返回 None）。"""
    ctx = _patch(monkeypatch)
    ctx.counts = {}
    ctx.block_reason = None
    ctx.reviewers = {1}
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess)

    assert str(result.status) == "submitted"
    sess.assert_consumed()


# =========================================================================== #
# §3 进入审核（有审核人）
# =========================================================================== #
@pytest.mark.asyncio
async def test_submit_enters_review_and_audits(monkeypatch: pytest.MonkeyPatch) -> None:
    """有审核人 → `submitted`（**不是** `completed`）；通知审核人；审计写实。"""
    ctx = _patch(monkeypatch)
    ctx.reviewers = {1}
    ctx.pruned = [50, 51]
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess)

    assert ctx.item.status == "submitted"
    assert ctx.item.submitted_at is not None
    assert str(result.status) == "submitted"
    # 审核链有解 → 不直通，必须提醒审核人
    assert len(ctx.submitted_notices) == 1
    audit = ctx.audits[0]
    assert audit["detail"] == {
        "item_id": ITEM_ID,
        "item_no": 1,
        "status": "submitted",
        "auto_approved": False,
        "pruned_empty_instances": [50, 51],
    }
    assert audit["target_id"] == TASK_ID
    assert audit["target_name"] == f"任务 {TASK_ID} / 任务项 1"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_resubmit_keeps_first_submitted_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """退回后重提：`submitted_at` 保留**首提**时间（不被覆盖）。"""
    ctx = _patch(monkeypatch)
    ctx.reviewers = {1}
    first = dt.datetime(2026, 9, 1, tzinfo=dt.UTC)
    ctx.item = _item(status="rejected", submitted_at=first)
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    await _call(sess)

    assert ctx.item.submitted_at is first
    sess.assert_consumed()


# =========================================================================== #
# §4 免审直通（原缺口 10 行）
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_reviewer_auto_approves_and_completes(monkeypatch: pytest.MonkeyPatch) -> None:
    """解析不到审核人 → **免审直通**：`completed` + 视同负责人自审 + **不**通知下级。

    覆盖超管 / 学院管理员 / 未配置审核授权三种情形的统一出口。
    免审直通**仍**尽力生成 PDF / 归档，但归档只是尽力而为 —— 不参与提交成败
    （`topic_id=None` 时 `_archive_on_approve` 立即返回兜底理由；抛异常的情形见下一条）。
    """
    ctx = _patch(monkeypatch)
    ctx.reviewers = set()
    ctx.task = _task(topic_id=None)  # 未绑主题 → 归档立即返回，不阻断
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess)

    assert ctx.item.status == "completed"
    assert ctx.item.reject_reason is None  # 通过清空退回原因
    assert ctx.item.reviewed_by == MEMBER  # 视同负责人自审
    assert ctx.item.reviewed_at == ctx.item.submitted_at
    assert str(result.status) == "completed"
    # 免审直通不提醒下级审核人
    assert ctx.submitted_notices == []
    assert ctx.audits[0]["detail"]["auto_approved"] is True
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_auto_approve_skips_pdf_and_survives_archive_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 129（DR-008）**：免审直通**不再尝试生成 PDF**；归档链抛错仍**不阻断**提交。

    原用例（Phase 118-B）让 `form_pdf_service.instances_for_item` 抛异常来证明「PDF 失败
    不阻断提交」；本批起提交/审核都不再产生 PDF，那条链路已不存在 —— 于是把「会抛的一环」
    移到归档链（`_archive_on_approve`），**不阻断**的不变式照旧钉住，
    并补一条反向断言：`instances_for_item` 一次都不该被调。
    """
    ctx = _patch(monkeypatch)
    ctx.reviewers = set()
    pdf_instance_calls: list[int] = []

    async def _boom_instances(session: Any, *, task_item_id: int, only_filled: bool = True) -> list[Any]:  # noqa: ARG001
        pdf_instance_calls.append(task_item_id)
        raise RuntimeError("转换服务不可用（未安装 LibreOffice）")

    async def _boom_archive(session: Any, **kw: Any) -> dict[str, Any]:  # noqa: ARG001
        raise RuntimeError("归档不可用（存储/主题异常）")

    monkeypatch.setattr(form_pdf_service, "instances_for_item", _boom_instances)
    monkeypatch.setattr(task_service, "_archive_on_approve", _boom_archive)
    sess = _Session(exec_queue=[[]])  # `_filled_forms_by_item` 查表单 → 无

    result = await _call(sess)

    assert str(result.status) == "completed"
    assert ctx.item.status == "completed"
    assert ctx.submitted_notices == []
    sess.assert_consumed()
    # 断言 d 的旁证：提交侧完全不碰「逐个实例生成 PDF」那条路
    assert pdf_instance_calls == []
