"""Phase 204 §A：删除审核**通过**后，档案必须先落「删除前状态」再软删除。

线上现象（档案 284）：

```text
status = submitted       ← 错：审核已通过、档案已软删除，却停在审核中
review_kind = 空
deleted_at = 非空
prev_status = archived
```

根因：`review_archive()` 的删除通过分支只清了 `review_kind` / `review_submitter_id`，
随后直接 `soft_delete()`；`archive.status` 从来没被改回来。连带后果是紧随其后的
`_sync_project_items_status()` 按 `submitted` 把材料也同步成 `submitted`。

本步口径（Phase 204 §2.2）：

- `archive.status = prev_status or ARCHIVED`（**不硬编码**，草稿申请删除也落对）；
- 必须在 `_sync_project_items_status()` **之前**生效；
- `prev_status` 不清空（`restore_archive()` 靠它还原）；
- 审计 `detail["status"]` / `to_status` 跟着自动对齐。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_service

REVIEWER_ID = 7
SUBMITTER_ID = 21


class _Session:
    """`review_archive` 只需 `flush()`（其余 IO 全被挂桩）。"""

    def __init__(self) -> None:
        self.flushes = 0

    async def flush(self) -> None:  # noqa: D401 - 只计数
        self.flushes += 1

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(all=lambda: [])

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(all=lambda: [], first=lambda: None, scalars=lambda: [])

    def add(self, obj: Any) -> None:  # noqa: D401 - 兼容
        return None


def _principal() -> Principal:
    return Principal(
        user_id=REVIEWER_ID,
        username="reviewer",
        real_name="审核人",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


def _archive(*, prev_status: str | None, status: str = str(ArchiveStatus.SUBMITTED)) -> Any:
    return SimpleNamespace(
        id=284,
        archive_no="M-C-JX-202500-84",
        name="已删除档案",
        archive_type=str(ArchiveType.PROJECT),
        college_id=1,
        status=status,
        review_kind="ARCHIVE_DELETE",
        review_submitter_id=SUBMITTER_ID,
        prev_status=prev_status,
        uploader_id=SUBMITTER_ID,
        task_item_id=None,
        deleted_at=None,
        updated_at=None,
        edit_pdf_dirty=False,
        current_version_id=None,
    )


def _patch(
    monkeypatch: pytest.MonkeyPatch, archive: Any
) -> dict[str, Any]:
    """挂桩并返回观测点（sync_status / audit_detail / soft_deleted）。"""
    seen: dict[str, Any] = {"sync_status": [], "audit_detail": [], "soft_deleted": []}

    async def fake_get_archive(session: Any, archive_id: int, **kwargs: Any) -> Any:  # noqa: ARG001
        return archive

    async def fake_reviewers(session: Any, target: Any) -> list[int]:  # noqa: ARG001
        return [REVIEWER_ID]

    async def fake_soft_delete(session: Any, target: Any, *, when: Any) -> None:  # noqa: ARG001
        target.deleted_at = when
        seen["soft_deleted"].append(when)

    async def fake_sync(session: Any, *, archive: Any) -> int:  # noqa: ARG001
        # 关键：这里读到的是「软删除前一刻」的档案状态
        seen["sync_status"].append(archive.status)
        return 0

    async def fake_audit(session: Any, principal: Any, op: Any, **kwargs: Any) -> None:  # noqa: ARG001
        seen["audit_detail"].append(kwargs.get("detail") or {})

    async def fake_emit(session: Any, target: Any, *, action: str) -> None:  # noqa: ARG001
        return None

    async def fake_recalc(session: Any, task_item_id: Any) -> None:  # noqa: ARG001
        return None

    async def fake_detail(session: Any, target: Any) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=int(target.id))

    monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
    monkeypatch.setattr(archive_service, "_reject_maintenance_review", lambda target: None)
    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)
    monkeypatch.setattr(archive_service, "_sync_project_items_status", fake_sync)
    monkeypatch.setattr(archive_service, "_audit", fake_audit)
    monkeypatch.setattr(archive_service, "_emit_archives", fake_emit)
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", fake_recalc)
    monkeypatch.setattr(archive_service, "_to_detail", fake_detail)
    monkeypatch.setattr(archive_service.archive_repository, "soft_delete", fake_soft_delete)
    return seen


def _approve_delete(monkeypatch: pytest.MonkeyPatch, *, prev_status: str | None) -> tuple[Any, dict[str, Any]]:
    archive = _archive(prev_status=prev_status)
    seen = _patch(monkeypatch, archive)
    asyncio.run(
        archive_service.review_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=int(archive.id),
            action="approve",
            reject_reason=None,
            meta={},
        )
    )
    return archive, seen


@pytest.mark.parametrize(
    "prev_status,expected",
    [
        (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.ARCHIVED)),
        # 证明没有硬编码 archived：草稿状态下申请删除，删除后仍是 draft
        (str(ArchiveStatus.DRAFT), str(ArchiveStatus.DRAFT)),
        # prev_status 缺失 → 回落 archived（老数据 / 异常链）
        (None, str(ArchiveStatus.ARCHIVED)),
    ],
    ids=["archived", "draft", "fallback"],
)
def test_approved_delete_lands_on_prev_status(
    monkeypatch: pytest.MonkeyPatch, prev_status: str | None, expected: str
) -> None:
    archive, seen = _approve_delete(monkeypatch, prev_status=prev_status)

    assert archive.status == expected
    assert archive.deleted_at is not None, "软删除必须照旧发生"
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    # 状态必须在同步器之前就落对（否则材料会被写成 submitted）
    assert seen["sync_status"] == [expected]
    assert seen["soft_deleted"], "soft_delete 必须被调用一次"
    # 审计 detail 跟着对齐
    assert seen["audit_detail"][-1]["status"] == expected


def test_approved_delete_keeps_prev_status_for_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    archive, _seen = _approve_delete(
        monkeypatch, prev_status=str(ArchiveStatus.ARCHIVED)
    )
    assert archive.prev_status == str(ArchiveStatus.ARCHIVED), (
        "prev_status 必须保留 —— restore_archive() 靠它还原删除前状态"
    )


def test_status_is_set_before_soft_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """顺序断言：软删除那一刻 `archive.status` 已经是终态，不是 submitted。"""
    archive = _archive(prev_status=str(ArchiveStatus.ARCHIVED))
    seen = _patch(monkeypatch, archive)
    observed: list[str] = []

    async def fake_soft_delete(session: Any, target: Any, *, when: Any) -> None:  # noqa: ARG001
        observed.append(str(target.status))
        target.deleted_at = when

    monkeypatch.setattr(archive_service.archive_repository, "soft_delete", fake_soft_delete)
    asyncio.run(
        archive_service.review_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=int(archive.id),
            action="approve",
            reject_reason=None,
            meta={},
        )
    )
    assert observed == [str(ArchiveStatus.ARCHIVED)]
    assert seen["sync_status"] == [str(ArchiveStatus.ARCHIVED)]


def test_materials_follow_archive_status_mapping() -> None:
    """材料状态的唯一真源是映射表：archived → 材料 archived，submitted → 材料 submitted。

    A 的修复之所以能让材料一起对，是因为状态在同步器之前就变成了 archived；
    这里把映射本身钉住，防止有人「顺手」把映射改成特判。
    """
    import inspect

    src = inspect.getsource(archive_service._sync_project_items_status)
    assert 'str(ArchiveStatus.ARCHIVED): "archived"' in src
    assert 'str(ArchiveStatus.SUBMITTED): "submitted"' in src


def _patch_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    """恢复链路的其余依赖：访问上下文 / 编号唯一性 / 配置 / 仓储。"""

    async def fake_restore(session: Any, target: Any, *, when: Any) -> None:  # noqa: ARG001
        target.deleted_at = None

    async def fake_context(session: Any, principal: Any, target: Any) -> Any:  # noqa: ARG001
        return None

    async def fake_config(session: Any) -> dict[str, Any]:  # noqa: ARG001
        return {}

    async def fake_available(session: Any, **kwargs: Any) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(archive_service.archive_repository, "restore", fake_restore)
    monkeypatch.setattr(archive_service, "_context_for", fake_context)
    monkeypatch.setattr(archive_service, "can_restore", lambda *a, **k: True)
    monkeypatch.setattr(archive_service, "_config", fake_config)
    monkeypatch.setattr(archive_service, "_ensure_archive_no_available", fake_available)


def test_restore_after_approved_delete_returns_to_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§2.3 第 5 条：删除通过后再「恢复」——`deleted_at=None`、`status=prev_status`。"""
    archive, _seen = _approve_delete(monkeypatch, prev_status=str(ArchiveStatus.ARCHIVED))
    assert archive.deleted_at is not None
    _patch_restore(monkeypatch)

    asyncio.run(
        archive_service.restore_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=int(archive.id),
            meta={},
        )
    )

    assert archive.deleted_at is None
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    # 恢复后 prev_status 被清空（一次性凭据），不能再被重复使用
    assert archive.prev_status is None
