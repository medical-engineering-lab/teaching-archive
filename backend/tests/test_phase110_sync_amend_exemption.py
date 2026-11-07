"""Phase 110 交界规则：**材料自身动作** vs **档案状态变化**（离线，无 DB）。

用户 2026-10-13 裁决（原话要点）：

- 直接写 `item.status` 的那些点**全是材料自身动作**（作废 / 保存打回 / 提交 / 回退），
  它们本来就该写，**权威**，不要动（共 10 处，见 `docs/phase110-material-status-single-writer.md`）；
- 要做的是定「**交界规则**」：`_sync_project_items_status` 是「档案状态 → 材料状态」的
  唯一同步点，但必须加**两个豁免**：
  ① `cancelled` 粘性（已有，别丢）；
  ② **`archive.review_kind` 非空（修改中 / 修改审核中）时不覆盖**，保持材料的修改态。

**冲突实证**：`archive_entry_service.save_archive_entry:3492`（归档后保存 → 材料打回 `draft`）
与同步器（`archived` → 把所有非 cancelled 材料写成 `archived`）**直接对撞**，谁后执行谁赢。
这不是「重复实现」，是**规则缺失**。

> 本文件按用户要求**先写用例让它红**；红了才改实现；不红就停手。
> 用户明示：「我判断错过好几次了，所以以你那个用例的红绿为准，不以我的话为准。」

⚠️ 豁免范围（本文件的第 3 条用例钉住）：**只豁免 amend 两态**
（`ARCHIVE_AMEND_DRAFT` / `ARCHIVE_AMEND`）。`review_kind` 为其它值（如 `ARCHIVE_SUBMIT`）
时材料状态**仍必须跟档案走** —— 那是 2026-10-05「列表待维护、点进去锁定」的修复本体，
按字面「非空即豁免」会把它打回原形。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_service as ars

ARCHIVE_ID = 519


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "正常流程项目档案",
        "archive_no": "P-C-JX-R-JX-RJ-S4-202700-1234567890",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2027,
        "responsible_user_id": 3,
        "uploader_id": 3,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": "PROJ:519",
        "lifecycle_status": "active",
        "review_kind": None,
        "review_submitter_id": None,
        "prev_status": None,
        "edit_pdf_dirty": False,
    }
    values.update(overrides)
    return Archive(**values)


def _items(*statuses: str) -> list[Any]:
    return [
        SimpleNamespace(id=755 + idx, archive_id=ARCHIVE_ID, status=status, prev_status=None)
        for idx, status in enumerate(statuses)
    ]


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """最小会话：只实现 `scalars` / `flush`（同步器只用这两个）。"""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.scalars_calls = 0
        self.flushed = 0

    async def scalars(self, _statement: Any) -> _Result:
        self.scalars_calls += 1
        return _Result(self.rows)

    async def flush(self) -> None:
        self.flushed += 1


async def _sync(archive: Archive, rows: list[Any]) -> tuple[int, _Session]:
    session = _Session(rows)
    moved = await ars._sync_project_items_status(session, archive=archive)  # noqa: SLF001
    return moved, session


# --------------------------------------------------------------------------- #
# 1) 用户给的红用例：归档后保存 → 材料 draft → 调同步器 → **仍是 draft**
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_amend_draft_material_not_overwritten_by_sync() -> None:
    """「修改中」（`ARCHIVE_AMEND_DRAFT`）：档案 `archived`，但材料**保持** `draft`。

    这就是用户要求「先写让它红」的那条：走通
    「归档 → 保存（材料应为 `draft`）→ 调同步器 → 材料**仍为** `draft`」。
    """
    archive = _archive(review_kind=ars.REVIEW_KIND_AMEND_DRAFT, review_submitter_id=3)
    materials = _items("draft", "draft", "draft")

    moved, session = await _sync(archive, materials)

    assert moved == 0
    assert session.scalars_calls == 0, "豁免必须早于查询（否则白查一遍还写）"
    assert [m.status for m in materials] == ["draft", "draft", "draft"]
    assert session.flushed == 0


@pytest.mark.asyncio
async def test_amend_pending_material_not_overwritten_by_sync() -> None:
    """「修改审核中」（`ARCHIVE_AMEND`）：材料同样**不被**写成 `submitted`。

    送审后档案落到 `submitted`，但材料仍在「改完等审」的修改态 ——
    同步器接管会让「材料显示 pending / 档案显示审核中」互相打架。
    """
    archive = _archive(
        status=str(ArchiveStatus.SUBMITTED),
        review_kind=ars.REVIEW_KIND_AMEND,
        review_submitter_id=3,
    )
    materials = _items("draft", "draft")

    moved, session = await _sync(archive, materials)

    assert moved == 0
    assert session.scalars_calls == 0
    assert [m.status for m in materials] == ["draft", "draft"]


@pytest.mark.asyncio
async def test_amend_draft_keeps_cancelled_sticky() -> None:
    """豁免期间 `cancelled` 粘性照样成立：已作废材料既不被同步、也不被复活。"""
    archive = _archive(review_kind=ars.REVIEW_KIND_AMEND_DRAFT)
    materials = _items("cancelled", "draft")

    moved, _session = await _sync(archive, materials)

    assert moved == 0
    assert [m.status for m in materials] == ["cancelled", "draft"]


# --------------------------------------------------------------------------- #
# 2) **反例（守卫）**：豁免不得外溢到 amend 之外，否则打回 2026-10-05 的老 bug
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_submit_flow_still_syncs_materials() -> None:
    """`ARCHIVE_SUBMIT`（首次提交 / 提交审核）**必须**继续同步 → 材料转 `submitted`。

    2026-10-05 修的正是「列表还显示待维护、点进去却已锁定」—— 同步就是那个修复。
    若把豁免放宽成「`review_kind` 只要非空就不覆盖」，这条会变红。
    """
    archive = _archive(
        status=str(ArchiveStatus.SUBMITTED),
        review_kind=ars.REVIEW_KIND_SUBMIT,
        review_submitter_id=3,
    )
    materials = _items("draft", "draft")

    moved, session = await _sync(archive, materials)

    assert moved == 2
    assert session.scalars_calls == 1
    assert [m.status for m in materials] == ["submitted", "submitted"]


@pytest.mark.asyncio
async def test_archived_without_review_kind_still_syncs_materials() -> None:
    """`review_kind` 为空（真正的「已归档、无修改在途」）**必须**继续同步 → `archived`。"""
    materials = _items("draft", "rejected")

    moved, session = await _sync(_archive(), materials)

    assert moved == 2
    assert session.scalars_calls == 1
    assert [m.status for m in materials] == ["archived", "archived"]
