"""Phase 90 §2.10：截止日期变更必须通知「项目人」（两条链**共用一个通知函数**）。

覆盖 `docs/phase90-archive-delete-list-parity-review-diff.md` §4-17~21：

- **(A)** `update_assignment()`：**去掉 `submitted_at` 前提** —— 「待维护」（未提交过内容）的行
  改截止日期**也要发**通知；没改不发；`clear_deadline=True` 也发；收件人 / 文案 / `dedup_key`
  逐字保留（走共用函数）；
- **(B)** `configure_project()`：`_project_deadline_needs_write_back()` 纯函数矩阵 +
  源码审查（**落库 / 审计 / 通知**三件都接上，且闸门判据没被误改）；
- 共用函数 `_notify_deadline_changed()` 的**收件人矩阵**（维护档案 → `item.user_id`；
  项目档案 → `archive.responsible_user_id`）与**去重键前缀**（两条链互不顶掉）；
- 回归：`remind_assignment` / `cancel_assignment` / `reassign_assignment` 的通知口径不动。

本机无 PostgreSQL：不连库的部分真跑（打桩 `notification_repository.create_many` /
`audit_repository.create_operation_log` / `queue_event` / `repo.assignment_get`）；
`TaskBatch.deadline` 的**真实落库效果**由 §5 人工验收第 10 / 11 条覆盖。
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import DataScope
from app.schemas.maintenance import MaintenanceConfigUpdate
from app.services import maintenance_chain_service as mcs

OWNER_ID = 9
COLLEGE = 1
DEPARTMENT = 3
ASSIGNMENT_ID = 77
ARCHIVE_ID = 218
ITEM_ID = 501
OLD_DEADLINE = dt.date(2026, 6, 30)
NEW_DEADLINE = dt.date(2026, 9, 30)
FALLBACK_DEADLINE = dt.date(2026, 12, 31)


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    return Principal(
        user_id=50,
        username="u50",
        real_name="用户50",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset({"maintenance:configure"}),
        data_scope=DataScope.DEPARTMENT,
        is_super=False,
    )


def _assignment(*, deadline: dt.date | None = OLD_DEADLINE) -> SimpleNamespace:
    return SimpleNamespace(
        id=ASSIGNMENT_ID,
        user_id=OWNER_ID,
        form_id=1,
        year=2026,
        term=1,
        copies=1,
        required=True,
        status="active",
        remark=None,
        deadline=deadline,
    )


def _item(*, submitted_at: Any = None, user_id: int = OWNER_ID) -> SimpleNamespace:
    return SimpleNamespace(
        id=ITEM_ID,
        user_id=user_id,
        archive_id=None,
        status="draft",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        submitted_at=submitted_at,
        deadline=OLD_DEADLINE,
    )


class _Session:
    """只提供 `update_assignment` 用得到的那一个方法。"""

    async def flush(self) -> None:
        return None


def _capture_rows(monkeypatch: pytest.MonkeyPatch, captured: list[dict[str, Any]]) -> None:
    async def _create_many(session: Any, rows: list[dict[str, Any]]) -> int:
        captured.extend(rows)
        return len(rows)

    monkeypatch.setattr(mcs.notification_repository, "create_many", _create_many)


def _wire_update_assignment(
    monkeypatch: pytest.MonkeyPatch,
    *,
    assignment: SimpleNamespace,
    item: SimpleNamespace | None,
    captured: list[dict[str, Any]],
) -> None:
    async def _get(session: Any, assignment_id: int) -> SimpleNamespace:
        return assignment

    async def _item_of(session: Any, assignment_id: int) -> SimpleNamespace | None:
        return item

    async def _audit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(mcs.repo, "assignment_get", _get)
    monkeypatch.setattr(mcs, "_assignment_item", _item_of)
    monkeypatch.setattr(mcs.audit_repository, "create_operation_log", _audit)
    monkeypatch.setattr(mcs, "queue_event", lambda *a, **kw: None)
    _capture_rows(monkeypatch, captured)


def _code_of(fn: Any) -> str:
    """函数源码去掉 docstring 与行注释 —— 只留真正的代码。

    自己的注释里**会引用**被废止的旧写法（「旧前提 `submitted_at is not None`…」），
    裸串断言必被自己的注释误伤（Phase 88 §16.3 / Phase 90 §17 同族坑）。
    """
    src = inspect.getsource(fn)
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    return re.sub(r"#[^\n]*", "", src)


# --------------------------------------------------------------------------- #
# (A) 维护档案配置：前提放宽
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_not_submitted_row_gets_notified(monkeypatch: pytest.MonkeyPatch) -> None:
    """§2.10-A 核心修复：**待维护（未提交过内容）**的行改截止日期 → 必须发通知。"""
    captured: list[dict[str, Any]] = []
    _wire_update_assignment(
        monkeypatch, assignment=_assignment(), item=_item(submitted_at=None), captured=captured
    )

    await mcs.update_assignment(
        _Session(),
        principal=_principal(),
        assignment_id=ASSIGNMENT_ID,
        payload=MaintenanceConfigUpdate(deadline=NEW_DEADLINE),
        meta={},
    )

    assert len(captured) == 1
    row = captured[0]
    assert row["user_id"] == OWNER_ID  # 收件人逐字保留
    assert row["title"] == "维护档案截止时间已调整"
    assert row["message"] == f"你负责的维护档案截止时间调整为 {NEW_DEADLINE.isoformat()}，请留意。"
    assert row["ref_id"] == ITEM_ID
    assert row["dedup_key"].startswith(f"assign:{ASSIGNMENT_ID}:deadline:")


@pytest.mark.asyncio
async def test_submitted_row_still_notified(monkeypatch: pytest.MonkeyPatch) -> None:
    """已提交过内容的行 —— 旧口径本来就会发，改造后**不许漏**。"""
    captured: list[dict[str, Any]] = []
    submitted = dt.datetime(2026, 5, 1, 10, 0, tzinfo=dt.UTC)
    _wire_update_assignment(
        monkeypatch, assignment=_assignment(), item=_item(submitted_at=submitted), captured=captured
    )

    await mcs.update_assignment(
        _Session(),
        principal=_principal(),
        assignment_id=ASSIGNMENT_ID,
        payload=MaintenanceConfigUpdate(deadline=NEW_DEADLINE),
        meta={},
    )

    assert len(captured) == 1
    assert captured[0]["user_id"] == OWNER_ID
    assert NEW_DEADLINE.isoformat() in captured[0]["message"]


@pytest.mark.asyncio
async def test_unchanged_deadline_does_not_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    """值没变 → **不发**（判据仍是后端算的，前端不参与）。"""
    captured: list[dict[str, Any]] = []
    _wire_update_assignment(
        monkeypatch, assignment=_assignment(), item=_item(submitted_at=None), captured=captured
    )

    await mcs.update_assignment(
        _Session(),
        principal=_principal(),
        assignment_id=ASSIGNMENT_ID,
        payload=MaintenanceConfigUpdate(deadline=OLD_DEADLINE),
        meta={},
    )

    assert captured == []


@pytest.mark.asyncio
async def test_clear_deadline_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    """清空截止（走 `_deadline_default` 兜底）同样算变更 → **也发**。"""
    captured: list[dict[str, Any]] = []

    async def _default(session: Any, year: int, term: int) -> dt.date:
        return FALLBACK_DEADLINE

    monkeypatch.setattr(mcs, "_deadline_default", _default)
    _wire_update_assignment(
        monkeypatch, assignment=_assignment(), item=_item(submitted_at=None), captured=captured
    )

    await mcs.update_assignment(
        _Session(),
        principal=_principal(),
        assignment_id=ASSIGNMENT_ID,
        payload=MaintenanceConfigUpdate(clear_deadline=True),
        meta={},
    )

    assert len(captured) == 1
    assert FALLBACK_DEADLINE.isoformat() in captured[0]["message"]


def test_update_assignment_drops_the_submitted_precondition() -> None:
    """源码审查：`submitted_at` 前提**必须不在代码里**（堵「后人把前提加回来」）。"""
    code = _code_of(mcs.update_assignment)
    assert "submitted_at" not in code
    assert "if changed_deadline and item is not None:" in code
    # 走共用函数（不再自己拼 `_maintenance_notice_rows` 的文案）
    assert "_notify_deadline_changed(" in code
    assert "_maintenance_notice_rows(" not in code


# --------------------------------------------------------------------------- #
# (B) 项目配置：落库判据 + 接线
# --------------------------------------------------------------------------- #
def test_write_back_predicate_matrix() -> None:
    """`_project_deadline_needs_write_back()`：只判「有没有可写对象 + 值真的变了」。"""
    fn = mcs._project_deadline_needs_write_back

    assert fn(project_batch=None, requested_deadline=NEW_DEADLINE) is False
    assert (
        fn(project_batch=SimpleNamespace(deadline=OLD_DEADLINE), requested_deadline=None) is False
    )
    assert (
        fn(project_batch=SimpleNamespace(deadline=OLD_DEADLINE), requested_deadline=OLD_DEADLINE)
        is False
    )
    assert (
        fn(project_batch=SimpleNamespace(deadline=OLD_DEADLINE), requested_deadline=NEW_DEADLINE)
        is True
    )
    assert (
        fn(project_batch=SimpleNamespace(deadline=None), requested_deadline=NEW_DEADLINE) is True
    )


def test_configure_project_wires_write_back_audit_and_notice() -> None:
    """源码审查：**落库 / 审计 / 通知**三件都真接在 `configure_project()` 上。"""
    src = inspect.getsource(mcs.configure_project)

    # a. 落库
    assert "_project_deadline_needs_write_back(" in src
    assert "project_batch.deadline = requested_deadline" in src
    assert "old_batch_deadline" in src
    # b. 审计（带 old / new）
    assert 'action="config_deadline"' in src
    assert '"old_deadline"' in src and '"new_deadline"' in src
    # c. 通知 —— 项目档案一律 `item=None`（收件人由共用函数回落负责人）
    assert "_notify_deadline_changed(" in src
    assert "item=None," in src
    # 闸门判据**没被**误改成落库判据（两者刻意不同：闸门在批次缺失时也算「变化」）
    assert "_deadline_value_changed(" in src


# --------------------------------------------------------------------------- #
# 共用函数：收件人矩阵 / 去重键
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_shared_helper_recipient_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """(A) 传 `item` → `item.user_id`；(B) `item=None` → `archive.responsible_user_id`。"""
    captured: list[dict[str, Any]] = []
    _capture_rows(monkeypatch, captured)

    # (A) 维护档案行
    await mcs._notify_deadline_changed(
        _Session(),
        archive=None,
        item=_item(user_id=OWNER_ID),
        new_deadline=NEW_DEADLINE,
        dedup_key_prefix=f"assign:{ASSIGNMENT_ID}:deadline",
    )
    assert [r["user_id"] for r in captured] == [OWNER_ID]
    assert captured[0]["ref_id"] == ITEM_ID
    assert captured[0]["dedup_key"].startswith(f"assign:{ASSIGNMENT_ID}:deadline:")

    # (B) 项目档案行
    captured.clear()
    archive = SimpleNamespace(id=ARCHIVE_ID, responsible_user_id=OWNER_ID)
    await mcs._notify_deadline_changed(
        _Session(),
        archive=archive,
        item=None,
        new_deadline=NEW_DEADLINE,
        dedup_key_prefix=f"project:{ARCHIVE_ID}:deadline",
    )
    assert [r["user_id"] for r in captured] == [OWNER_ID]
    assert captured[0]["ref_id"] is None
    assert captured[0]["dedup_key"].startswith(f"project:{ARCHIVE_ID}:deadline:")
    # 两条链前缀不同 → 同一天各改一次**不会互相顶掉**
    assert not captured[0]["dedup_key"].startswith("assign:")


@pytest.mark.asyncio
async def test_shared_helper_no_recipient_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """项目档案没有负责人 + 没有材料行 → 静默返回 0（不造空通知）。"""
    captured: list[dict[str, Any]] = []
    _capture_rows(monkeypatch, captured)

    sent = await mcs._notify_deadline_changed(
        _Session(),
        archive=SimpleNamespace(id=ARCHIVE_ID, responsible_user_id=None),
        item=None,
        new_deadline=NEW_DEADLINE,
        dedup_key_prefix=f"project:{ARCHIVE_ID}:deadline",
    )

    assert sent == 0
    assert captured == []


# --------------------------------------------------------------------------- #
# 回归：其余通知口径不动
# --------------------------------------------------------------------------- #
def test_other_assignment_notifications_untouched() -> None:
    """改派 / 催办 / 撤销 的 `dedup_key` 前缀逐字不变（本轮只动「截止变更」这一条）。"""
    assert "assign:{assignment_id}:remind:" in inspect.getsource(mcs.remind_assignment)
    # Phase 163：撤销升级为「整档全删」，去重前缀随之改为 :revoke:（本轮有意变更）
    assert "assign:{assignment_id}:revoke:" not in inspect.getsource(mcs.cancel_assignment)
    assert "assign:{assignment_id}:reassign:" in inspect.getsource(mcs.reassign_assignment)
    for fn in (mcs.update_project, mcs.reassign_project_owner):
        assert "_project_notice_rows(" in inspect.getsource(fn)
    assert "revoke_archive(" in inspect.getsource(mcs.cancel_project)
