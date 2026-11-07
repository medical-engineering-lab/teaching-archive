"""Phase 72「到期自动提交」（`docs/phase72-maintenance-material-model.md` §6.5）。

`auto_archive_due` 从 Phase 68 的「只登记」升级为「自动提交」：
- 扫描 `status ∈ {pending, draft, rejected}`（读时归一都是「编辑中」）且
  `deadline < 今天` 且所属档案**非 PROJECT**；
- 以本人身份 `submit_archive_entry(by='auto')`（跳过截止闸门）→ submit 版本 + PDF；
- 通知本人（dedup_key 按天去重）；幂等：提交后 finalized，下轮不再命中。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.errors import BusinessError
from app.models.archive import Archive
from app.models.enums import ArchiveType
from app.models.maintenance import MaintenanceItem
from app.repositories import notification_repository
from app.services import archive_entry_service, maintenance_chain_service

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ITEM_ID = 801
ARCHIVE_ID = 171
OWNER_ID = 9
TODAY = dt.date(2026, 10, 6)


class _AutoSession:
    """auto_archive_due 用到的最小会话：scalars（扫描）+ get（档案）。"""

    def __init__(self, items: list[MaintenanceItem], archive: Archive | None) -> None:
        self._items = items
        self._archive = archive
        self.last_stmt: Any = None
        self.flushed = 0

    async def scalars(self, stmt: Any) -> Any:
        self.last_stmt = stmt
        return SimpleNamespace(all=lambda: list(self._items))

    async def get(self, model: Any, ident: Any) -> Any:
        if model is Archive:
            return self._archive
        return None

    async def flush(self) -> None:
        self.flushed += 1


def _item(**overrides: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ITEM_ID,
        "form_id": 7,
        "user_id": OWNER_ID,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "term": 0,
        "status": "draft",
        "deadline": dt.date(2026, 10, 1),
        "archive_id": ARCHIVE_ID,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "发展史",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": "archived",
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


@pytest.fixture()
def auto_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩身份构造 / 提交服务 / 通知落库；返回捕获字典。"""
    env: dict[str, Any] = {"submits": [], "notices": []}

    fake_principal = SimpleNamespace(user_id=OWNER_ID, is_super=False, permissions=frozenset())
    monkeypatch.setattr("app.core.auth.build_principal", lambda user: fake_principal)

    async def fake_user(sess: Any, user_id: int) -> Any:
        return SimpleNamespace(id=user_id, deleted_at=None)

    monkeypatch.setattr(
        "app.repositories.identity_repository.get_user_with_roles_permissions", fake_user
    )

    async def fake_submit(session: Any, **kwargs: Any) -> dict[str, Any]:
        env["submits"].append(kwargs)
        return {"entry_id": kwargs["entry_id"], "revision_no": 2, "pdf_version_id": 9901}

    async def fake_notify(session: Any, rows: list[dict[str, Any]]) -> int:
        env["notices"].extend(rows)
        return len(rows)

    monkeypatch.setattr(archive_entry_service, "submit_archive_entry", fake_submit)
    monkeypatch.setattr(notification_repository, "create_many", fake_notify)
    return env


@pytest.mark.asyncio
async def test_auto_submits_draft_after_deadline(
    monkeypatch: pytest.MonkeyPatch, auto_env: dict[str, Any]
) -> None:
    """draft + 已过截止 → 自动提交 + 归档登记态 + 通知本人。"""
    item = _item()
    archive = _archive()
    session = _AutoSession([item], archive)

    result = await maintenance_chain_service.auto_archive_due(session, today=TODAY)  # type: ignore[arg-type]

    assert len(auto_env["submits"]) == 1
    assert auto_env["submits"][0]["entry_id"] == ITEM_ID
    assert auto_env["submits"][0]["by"] == "auto"  # 跳过截止闸门
    assert result["auto_submitted"] == 1
    assert str(archive.status) == "archived"  # 「建档即登记」不变式
    assert len(auto_env["notices"]) == 1
    assert "自动提交" in auto_env["notices"][0]["message"]


@pytest.mark.asyncio
async def test_scan_excludes_finalized_and_project(
    monkeypatch: pytest.MonkeyPatch, auto_env: dict[str, Any]
) -> None:
    """扫描条件：已提交（finalized 及旧别名）与 PROJECT 档案材料都不命中。"""
    session = _AutoSession([], _archive())
    await maintenance_chain_service.auto_archive_due(session, today=TODAY)  # type: ignore[arg-type]
    sql = str(session.last_stmt.compile(dialect=postgresql.dialect())).lower()
    assert "finalized" not in sql
    assert "cancelled" not in sql
    assert "deadline" in sql

    # PROJECT 档案的材料：命中扫描但被跳过
    project_item = _item(archive_id=ARCHIVE_ID)
    project_archive = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    session2 = _AutoSession([project_item], project_archive)
    result = await maintenance_chain_service.auto_archive_due(session2, today=TODAY)  # type: ignore[arg-type]
    assert auto_env["submits"] == []
    assert result["auto_submitted"] == 0


@pytest.mark.asyncio
async def test_auto_submit_failure_does_not_block_batch(
    monkeypatch: pytest.MonkeyPatch, auto_env: dict[str, Any]
) -> None:
    """单条提交失败（如内容异常）→ 计入 failed，不阻断其余材料。"""
    items = [_item(id=1), _item(id=2)]
    archive = _archive()
    session = _AutoSession(items, archive)

    async def fake_submit(session: Any, **kwargs: Any) -> dict[str, Any]:
        if kwargs["entry_id"] == 1:
            raise BusinessError(400, "自动提交失败")
        return {"entry_id": kwargs["entry_id"]}

    monkeypatch.setattr(archive_entry_service, "submit_archive_entry", fake_submit)

    result = await maintenance_chain_service.auto_archive_due(session, today=TODAY)  # type: ignore[arg-type]
    assert result["failed"] == 1
    assert result["auto_submitted"] == 1


@pytest.mark.asyncio
async def test_auto_submit_creates_missing_archive(
    monkeypatch: pytest.MonkeyPatch, auto_env: dict[str, Any]
) -> None:
    """没有档案的材料先补建档（仅附件路径），再自动提交。"""
    item = _item(form_id=None, archive_id=None)
    session = _AutoSession([item], None)

    created: dict[str, Any] = {}

    async def fake_plain(session: Any, **kwargs: Any) -> dict[str, Any]:
        created["called"] = True
        item.archive_id = ARCHIVE_ID
        return {"archive_id": ARCHIVE_ID}

    monkeypatch.setattr(maintenance_chain_service, "_create_plain_archive_for_item", fake_plain)

    archive = _archive()
    call_count = {"n": 0}

    async def fake_get(model: Any, ident: Any) -> Any:
        if model is Archive:
            call_count["n"] += 1
            return archive  # 建档后能取到
        return None

    session.get = fake_get  # type: ignore[method-assign]

    result = await maintenance_chain_service.auto_archive_due(session, today=TODAY)  # type: ignore[arg-type]
    assert created.get("called") is True
    assert result["created_or_linked"] == 1
    assert result["auto_submitted"] == 1
