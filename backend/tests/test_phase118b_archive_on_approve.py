# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service._archive_on_approve`（审核通过 → 成果入库）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`_archive_on_approve`（`:1833-1983`，45 语句，起点 **51.1%**）是「任务项审核通过 → 成果档案
入库」的**尽力而为**归档链。前几批已"路过"打到 51.1%（未绑主题立即返回 + 建档案失败兜底），
本文件补齐剩下的两个大分支：

1. **已有档案改状态**：`draft` / `submitted` → `archived`（退回重提复用同一档案），
   `archived` 已是终态则不改（`changed=False`，不重算）。
2. **新建档案 + 编号 + PDF 版本链**：topic 有 code → 自动编号 `{code}-{year}-{org}-{seq:03d}`
   （编号冲突递增）→ `archive_repository.create` → 每个 PDF 走
   `create_file` + `create_version`（第 1 个为 current_version）→ 重算任务。

**桩纪律**（交办 §2）：`recalculate_task` 跑**真实实现**，只换 `archive_repository.create` /
`archive_file_repository.create_file` / `create_version` / `get_storage_driver`、
`task_repository.list_items` / `archive_counts_by_item`、`system_config_service.business_today`
这些**边界**；`session.execute` 用队列桩喂行（查 topic / Department / existing Archive / 已用编号）。
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.repositories import (
    archive_file_repository,
    archive_repository,
    task_repository,
)
from app.services import system_config_service, task_service
from app.core import storage_drivers

COLLEGE = 10
DEPARTMENT = 20
TASK_ID = 5
ITEM_ID = 1
REVIEWER = 1
MEMBER = 101
TODAY = None  # recalculate 用 business_today 桩
YEAR = 2026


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
        data_scope=__import__("app.models.enums", fromlist=["DataScope"]).DataScope.DEPARTMENT,
        is_super=False,
    )


def _item(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": ITEM_ID,
        "task_id": TASK_ID,
        "item_no": 1,
        "title": "教学计划",
        "status": "completed",
        "responsible_user_id": MEMBER,
        "archive_count": 0,
        "deadline": None,
        "submitted_at": None,
        "reject_reason": None,
        "reviewed_by": None,
        "reviewed_at": None,
        "assigned_by": None,
        "remark": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _task(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": TASK_ID,
        "year": YEAR,
        "term": 0,
        "category_id": 7,
        "topic_id": 7,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "status": "completed",
        "kind": "ANNUAL",
        "bind_mode": "NONE",
        "allow_extra": True,
        "requirement": None,
        "deadline": None,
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


def _topic(**kw: Any) -> Any:
    base: dict[str, Any] = {"id": 7, "code": "JG", "name": "教学档案"}
    base.update(kw)
    return SimpleNamespace(**base)


def _dept(did: int, code: str) -> Any:
    return SimpleNamespace(id=did, code=code, name=f"部门{did}")


def _pdf(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "file_name": "a.pdf",
        "storage_path": "/tmp/a.pdf",
        "file_size": 123,
        "file_hash": "h1",
        "pdf_no": "JG-01",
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

    def __iter__(self) -> Any:
        return iter(self._rows)


class _Session:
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

    async def flush(self) -> None:
        self.flushes += 1


class _Ctx:
    def __init__(self) -> None:
        self.item: Any = _item()
        self.task: Any = _task()
        self.topic: Any | None = _topic()
        self.departments: list[Any] = [_dept(COLLEGE, "CLG"), _dept(DEPARTMENT, "DEPT")]
        self.existing: Any | None = None
        self.used_nos: list[Any] = []
        self.list_items_result: list[Any] = []
        self.archive_counts: dict[int, int] = {}
        self.created_archives: list[dict[str, Any]] = []
        self.created_files: list[dict[str, Any]] = []
        self.created_versions: list[dict[str, Any]] = []
        self.file_objs: list[Any] = []
        self.version_objs: list[Any] = []


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _create_archive(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        ctx.created_archives.append(fields)
        return SimpleNamespace(
            id=7000 + len(ctx.created_archives),
            archive_no=fields.get("archive_no"),
            status=fields.get("status"),
        )

    async def _create_file(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        ctx.created_files.append(fields)
        obj = SimpleNamespace(id=8000 + len(ctx.created_files))
        ctx.file_objs.append(obj)
        return obj

    async def _create_version(session: Any, **fields: Any) -> Any:  # noqa: ARG001
        ctx.created_versions.append(fields)
        obj = SimpleNamespace(id=9000 + len(ctx.created_versions))
        ctx.version_objs.append(obj)
        return obj

    async def _list_items(session: Any, tid: int) -> list[Any]:  # noqa: ARG001
        return list(ctx.list_items_result)

    async def _counts(session: Any, item_ids: list[int]) -> dict[int, int]:  # noqa: ARG001
        return dict(ctx.archive_counts)

    async def _business_today(session: Any):  # noqa: ARG001
        import datetime as dt

        return dt.date(2026, 10, 1)

    class _Driver:
        backend = "local"

    monkeypatch.setattr(archive_repository, "create", _create_archive)
    monkeypatch.setattr(archive_file_repository, "create_file", _create_file)
    monkeypatch.setattr(archive_file_repository, "create_version", _create_version)
    monkeypatch.setattr(task_repository, "list_items", _list_items)
    monkeypatch.setattr(task_repository, "archive_counts_by_item", _counts)
    monkeypatch.setattr(system_config_service, "business_today", _business_today)
    monkeypatch.setattr(storage_drivers, "get_storage_driver", lambda: _Driver())
    return ctx


def _build_session(ctx: _Ctx, *, pdfs: list[Any] | None = None) -> _Session:
    """按 `_archive_on_approve` 真实调用序铺 execute 队列：

    1. 查 topic（`topic_id` 非空才查；`ctx.topic is None` 表示「查到空 → 立即返回」）
    2. 查 Department（college_id + department_id）
    3. 查 existing Archive（task_item_id）
    4. （仅新建）查已用编号（archive_no like prefix-%）
    """
    q: list[Any] = []
    q.append([ctx.topic] if ctx.topic is not None else [])
    if ctx.topic is None:
        # topic 查空 → `_archive_on_approve` 立即返回 archive_error，不再查 Department/existing/used
        return _Session(q)
    q.append(ctx.departments)
    q.append([ctx.existing] if ctx.existing is not None else [])
    if ctx.existing is None:
        q.append(ctx.used_nos)
    return _Session(q)


async def _call(
    session: _Session,
    *,
    item: Any | None = None,
    task: Any | None = None,
    pdfs: list[Any] | None = None,
    auto_archive: bool = False,
) -> dict[str, Any]:
    return await task_service._archive_on_approve(  # noqa: SLF001
        session,  # type: ignore[arg-type]
        item=item or _item(),
        task=task or _task(),
        principal=_principal(),
        pdfs=pdfs,
        auto_archive=auto_archive,
    )


# =========================================================================== #
# §1 已有档案：draft/submitted → archived（复用，不新建）
# =========================================================================== #
@pytest.mark.asyncio
async def test_existing_draft_promoted_to_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    """退回重提后，已有 draft 档案复用 → 改 `archived` + 重算，**不新建**。"""
    ctx = _patch(monkeypatch)
    ctx.existing = SimpleNamespace(id=7001, archive_no="JG-2026-DEPT-001", status="draft")
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess)

    assert ctx.existing.status == "archived"
    assert out["archive_id"] == 7001
    assert out["archive_created"] is False
    assert out["archive_status"] == "archived"
    assert ctx.created_archives == []  # 没走新建分支
    sess.assert_consumed()


@pytest.mark.parametrize("status", ["draft", "submitted"])
@pytest.mark.asyncio
async def test_existing_submitted_promoted(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """draft 与 submitted 都算「未完成」→ 都要升到 archived。"""
    ctx = _patch(monkeypatch)
    ctx.existing = SimpleNamespace(id=7002, archive_no="JG-2026-DEPT-002", status=status)
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess)

    assert ctx.existing.status == "archived"
    assert out["archive_status"] == "archived"
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_existing_already_archived_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    """已是 archived（终态）→ `changed=False`，**不重算**。"""
    ctx = _patch(monkeypatch)
    ctx.existing = SimpleNamespace(id=7003, archive_no="JG-2026-DEPT-003", status="archived")
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess)

    assert ctx.existing.status == "archived"
    assert out["archive_created"] is False
    # changed=False → 不调 recalculate_task（list_items 未被调用）
    # 这里无法直接断言 list_items 调用次数，但可以断言 created_archives 为空且未新建
    assert ctx.created_archives == []
    sess.assert_consumed()


# =========================================================================== #
# §2 新建档案：编号 + 无 PDF
# =========================================================================== #
@pytest.mark.asyncio
async def test_create_archive_no_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    """无已有档案 + 有主题 → 新建档案（自动编号），无 PDF 时不写版本。"""
    ctx = _patch(monkeypatch)
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess, pdfs=[])

    assert ctx.created_archives[0]["archive_no"] == "JG-2026-DEPT-001"
    assert ctx.created_archives[0]["status"] == "archived"
    assert ctx.created_archives[0]["task_item_id"] == ITEM_ID
    assert ctx.created_archives[0]["responsible_user_id"] == MEMBER
    assert out["archive_created"] is True
    assert ctx.created_files == []
    assert ctx.created_versions == []
    assert "archive_version_ids" not in out
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_archive_no_sequence_increments_on_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """编号已被占用 → `seq` 递增到下一个可用编号。"""
    ctx = _patch(monkeypatch)
    ctx.used_nos = ["JG-2026-DEPT-001", "JG-2026-DEPT-002"]
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    await _call(sess, pdfs=[])

    assert ctx.created_archives[0]["archive_no"] == "JG-2026-DEPT-003"
    sess.assert_consumed()


# =========================================================================== #
# §3 新建档案：PDF 版本链
# =========================================================================== #
@pytest.mark.asyncio
async def test_pdf_version_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """多条 PDF → 各写一个 file + version，第 1 个为 current_version。"""
    ctx = _patch(monkeypatch)
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess, pdfs=[_pdf(pdf_no="JG-01"), _pdf(pdf_no="JG-02")])

    assert len(ctx.created_files) == 2
    assert len(ctx.created_versions) == 2
    # 第 1 个版本成为 current_version
    assert ctx.created_versions[0]["version_no"] == 1
    assert ctx.created_versions[1]["version_no"] == 2
    # file 与 version 关联
    assert ctx.created_versions[0]["file_id"] == ctx.file_objs[0].id
    assert ctx.created_versions[1]["file_id"] == ctx.file_objs[1].id
    # 输出里带版本 id 列表，第 1 个是当前版本
    assert out["archive_version_ids"] == [
        ctx.version_objs[0].id,
        ctx.version_objs[1].id,
    ]
    assert out["archive_version_id"] == ctx.version_objs[0].id
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_single_pdf_is_current_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """单条 PDF → 它就是 current_version，`archive_version_id == archive_version_ids[0]`。"""
    ctx = _patch(monkeypatch)
    ctx.list_items_result = [_item()]
    sess = _build_session(ctx)

    out = await _call(sess, pdfs=[_pdf()])

    assert len(ctx.created_versions) == 1
    assert out["archive_version_id"] == out["archive_version_ids"][0]
    # file 的 uploader 是审核人（principal.user_id）
    assert ctx.created_files[0]["uploader_id"] == REVIEWER
    sess.assert_consumed()


# =========================================================================== #
# §4 未绑主题
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_topic_returns_archive_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """任务未绑主题 → 立即返回兜底理由，不建档案。"""
    ctx = _patch(monkeypatch)
    ctx.topic = None
    sess = _build_session(ctx)

    out = await _call(sess)

    assert out == {"archive_error": "任务未绑定主题，无法自动归档"}
    assert ctx.created_archives == []
    sess.assert_consumed()
