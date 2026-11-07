"""Phase 109：项目档案「归档后修改」终态的材料状态同步（离线，无 DB）。

口径见 `docs/phase109-project-archive-bucket-and-item-status-sync.md`：

- **根因（后端侧）**：`_sync_project_items_status` 此前只被 `submit_archive` /
  `review_archive` 调用，`submit_amend`（免审直通 / 送审两支）、`_review_amend`
  （通过 / 退回）、`discard_amend_draft` **三条终态路径全部漏了**；
  而 `archive_entry_service.save_archive_entry` 在保存已归档档案内容时会把材料打回
  `draft` → 材料永久停在 `draft`（档案却是 `archived`）→ 前端「我维护中 / 已归档」错位。
- **本文件钉的行为**：三条 amend 终态路径的调用点**都在**（源码契约见
  `tests/test_project_assignment_fix.py::test_archived_amend_terminal_paths_sync_item_status`）；
  维护档案零查询（no-op）。
- ⚠️ **2026-10-13 Phase 110 追加豁免**（用户裁决）：`archive.review_kind` 为 amend 两态
  （修改中 / 修改审核中）时，同步器**整体跳过**（不发查询）—— 材料归「材料自身动作」管。
  故本文**送审 / 退回**两条用例的期望值已改（材料不再被同步）；`discard` 与免审直通两条
  **不变**（它们在调同步前已把 `review_kind` 清空）。守卫见
  `tests/test_phase110_sync_amend_exemption.py`。

> 「调用点清单」的源码契约放在 `tests/test_project_assignment_fix.py::
> test_archived_amend_terminal_paths_sync_item_status`（那里是既有契约文件的归属地），
> 本文件只做**行为**验证 —— 同一事实不留两份副本。
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import DataScope, Principal
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.schemas.archives import ArchiveDetail
from app.services import archive_service as ars

ARCHIVE_ID = 519
APPLICANT_ID = 3


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _principal(user_id: int = APPLICANT_ID) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        is_super=False,
        data_scope=DataScope.DEPARTMENT,
    )


def _archive(**overrides: Any) -> Archive:
    """默认构造「项目档案 + 已归档 + 修改中、申请人是 APPLICANT_ID」。"""
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "正常流程项目档案",
        "archive_no": "P-C-JX-R-JX-RJ-S4-202700-1234567890",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2027,
        "responsible_user_id": APPLICANT_ID,
        "uploader_id": APPLICANT_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": "PROJ:519",
        "lifecycle_status": "active",
        "review_kind": ars.REVIEW_KIND_AMEND_DRAFT,
        "review_submitter_id": APPLICANT_ID,
        "prev_status": str(ArchiveStatus.ARCHIVED),
        "edit_pdf_dirty": False,
    }
    values.update(overrides)
    return Archive(**values)


def _items(*statuses: str) -> list[Any]:
    """三条材料的镜像（`_sync_project_items_status` 只写 `.status`）。"""
    return [
        SimpleNamespace(id=755 + idx, archive_id=ARCHIVE_ID, status=status)
        for idx, status in enumerate(statuses)
    ]


class _SyncResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _SyncSession:
    """只实现 `add` / `flush` / `scalar` / `scalars` 的最小会话。

    其余查询点（`_settle_amend_products` / `_record_project_final_revision` /
    `_archive_reviewers`）在本文件里全部打桩，所以 `scalars_calls`
    **直接就是「状态同步查了几次库」的证据**（维护档案应为 0）。
    """

    def __init__(self, materials: list[Any] | None = None) -> None:
        self.added: list[Any] = []
        self.flushed = 0
        self.materials: list[Any] = list(materials or [])
        self.scalars_calls = 0
        self.statements: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def scalar(self, _statement: Any) -> None:
        return None

    async def scalars(self, statement: Any) -> _SyncResult:
        self.scalars_calls += 1
        self.statements.append(statement)
        return _SyncResult(self.materials)

    async def execute(self, statement: Any) -> _SyncResult:
        """维护档案同步器查 submit 版本；本文件把所有材料视为已提交过。"""
        self.statements.append(statement)
        return _SyncResult([(int(m.id),) for m in self.materials])


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: Archive,
    materials: list[Any],
    reviewers: list[int] | None = None,
) -> _SyncSession:
    """把三条 amend 路径的**外围依赖**全部打桩，只留真实的 `_sync_project_items_status`。"""
    session = _SyncSession(materials)

    async def fake_get_archive(_s: Any, _aid: int, include_deleted: bool = False) -> Any:
        return archive

    async def fake_reviewers(_s: Any, _a: Any) -> list[int]:
        return list(reviewers or [])

    async def fake_settle(
        _s: Any, *, principal: Any, archive: Any, meta: Any, settle: bool
    ) -> tuple[None, dict[str, Any]]:
        return None, {"pdf_generated": None}

    async def fake_revision(_s: Any, *, principal: Any, archive: Any, note: str, meta: Any) -> None:
        return None

    async def fake_audit(_s: Any, _p: Any, _op: Any, **_kw: Any) -> None:
        return None

    async def fake_emit(_s: Any, _a: Any, *, action: str) -> None:
        return None

    async def fake_detail(_s: Any, a: Any) -> Any:
        # `submit_amend` 的返回体是 `ArchiveAmendSubmitResult`（pydantic），
        # 其 `archive` 字段必须是真 `ArchiveDetail` 实例 —— `SimpleNamespace` 会 ValidationError。
        return ArchiveDetail.model_construct(id=int(a.id))

    monkeypatch.setattr(ars, "_get_archive", fake_get_archive)
    monkeypatch.setattr(ars, "_archive_reviewers", fake_reviewers)
    monkeypatch.setattr(ars, "_settle_amend_products", fake_settle)
    monkeypatch.setattr(ars, "_record_project_final_revision", fake_revision)
    monkeypatch.setattr(ars, "_audit", fake_audit)
    monkeypatch.setattr(ars, "_emit_archives", fake_emit)
    monkeypatch.setattr(ars, "_to_detail", fake_detail)
    return session


# --------------------------------------------------------------------------- #
# 1) 三条终态路径：PROJECT 档案真的同步
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_discard_amend_syncs_project_items(monkeypatch: pytest.MonkeyPatch) -> None:
    """`discard_amend_draft`：档案回到 `archived` → 三条材料全部同步回 `archived`。

    这是线上 `archive 519` 的现实形态：材料是 `draft`（保存时被打回），废弃修改后应复原。
    """
    archive = _archive()
    materials = _items("draft", "draft", "draft")
    session = _wire(monkeypatch, archive=archive, materials=materials)

    await ars.discard_amend_draft(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        meta={},
    )

    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert archive.review_kind is None
    assert [m.status for m in materials] == ["archived", "archived", "archived"]
    assert session.scalars_calls == 1


@pytest.mark.asyncio
async def test_submit_amend_auto_approved_syncs_project_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`submit_amend` 免审直通（无审核人）→ 档案 `archived` → 材料同步 `archived`。"""
    archive = _archive()
    materials = _items("draft", "draft", "draft")
    session = _wire(monkeypatch, archive=archive, materials=materials, reviewers=[])

    result = await ars.submit_amend(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        meta={},
    )

    assert result.approved is True
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert [m.status for m in materials] == ["archived", "archived", "archived"]
    assert session.scalars_calls == 1


@pytest.mark.asyncio
async def test_submit_amend_with_reviewer_keeps_material_amend_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`submit_amend` 送审分支 → 档案 `submitted`，但材料**保持修改态**。

    ⚠️ 2026-10-13 用户裁决推翻原断言（原为「材料同步 `submitted`、`scalars_calls == 1`」）：
    送审时 `review_kind = ARCHIVE_AMEND`（非空）→ 命中 Phase 110 豁免，同步器连查询都不发，
    材料仍由「材料自身动作」掌管（此处是保存打回的 `draft`）。
    """
    archive = _archive()
    materials = _items("draft", "draft", "draft")
    session = _wire(monkeypatch, archive=archive, materials=materials, reviewers=[9])

    result = await ars.submit_amend(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        meta={},
    )

    assert result.approved is False
    assert archive.status == str(ArchiveStatus.SUBMITTED)
    assert archive.review_kind == ars.REVIEW_KIND_AMEND
    assert [m.status for m in materials] == ["draft", "draft", "draft"]
    assert session.scalars_calls == 0


@pytest.mark.asyncio
async def test_review_amend_approve_syncs_project_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_review_amend` 审核通过 → 档案 `archived` → 材料同步 `archived`。"""
    archive = _archive(
        status=str(ArchiveStatus.SUBMITTED),
        review_kind=ars.REVIEW_KIND_AMEND,
        review_submitter_id=APPLICANT_ID,
    )
    materials = _items("draft", "draft", "draft")
    session = _wire(monkeypatch, archive=archive, materials=materials)

    await ars._review_amend(  # noqa: SLF001 - 本用例直测该终态路径
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=9),
        archive=archive,
        action="approve",
        reject_reason=None,
        meta={},
    )

    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert archive.review_kind is None
    assert [m.status for m in materials] == ["archived", "archived", "archived"]
    assert session.scalars_calls == 1


@pytest.mark.asyncio
async def test_review_amend_reject_cancels_round_and_keeps_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """退回 = **取消本轮修改**，档案保持 `archived`、材料回到 `archived`。

    ⚠️ Phase 200 §6.3 **推翻 2026-10-13 裁决**（原口径：退回保留「修改中」标记、
    材料保持 `draft` 让申请人接着改）。新口径下退回是**一次否决**：本轮新增材料删掉、
    待删材料恢复、内容回滚到本轮开始前，`review_kind` 清空 → 同步器不再被 Phase 110
    豁免挡住，材料状态随档案回到 `archived`。要重改就重新发起修改申请。
    """
    from app.services import notification_service

    async def fake_notify(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(notification_service, "notify_archive_rejected", fake_notify)

    archive = _archive(
        status=str(ArchiveStatus.SUBMITTED),
        review_kind=ars.REVIEW_KIND_AMEND,
        review_submitter_id=APPLICANT_ID,
    )
    materials = _items("draft", "draft", "draft")
    session = _wire(monkeypatch, archive=archive, materials=materials)

    await ars._review_amend(  # noqa: SLF001
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=9),
        archive=archive,
        action="reject",
        reject_reason="材料不全",
        meta={},
    )

    # Phase 200 §6.3：档案保持 archived，三种「修改中」标记全部清空
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert archive.prev_status is None
    # 标记清空 → Phase 110 豁免不再命中 → 同步器接管，材料回到 archived
    assert [m.status for m in materials] == ["archived", "archived", "archived"]
    assert session.scalars_calls == 1


# --------------------------------------------------------------------------- #
# 2) 维护档案：放弃修改后材料状态必须同步
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_discard_amend_maintenance_archive_syncs_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """维护档案走 discard 时，提交过的材料必须恢复 finalized。"""
    archive = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    materials = _items("draft")
    session = _wire(monkeypatch, archive=archive, materials=materials)

    await ars.discard_amend_draft(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        meta={},
    )

    assert session.scalars_calls == 1
    assert materials[0].status == "finalized"


# --------------------------------------------------------------------------- #
# 3) 同步函数本体语义（纯行为 + 离线钉 SQL 口径）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_sync_skips_archive_status_without_mapping() -> None:
    """档案状态无映射（`void`）→ 返回 0 且**不发查询**。

    Phase 200 起 `draft` 有映射（首次提交退回要把材料带回草稿），故这里改用 `void`。
    """
    session = _SyncSession(_items("draft"))
    # 豁免不适用：显式无修改在途，测的才是「状态无映射」这条分支
    archive = _archive(status=str(ArchiveStatus.VOID), review_kind=None)

    moved = await ars._sync_project_items_status(session, archive=archive)  # noqa: SLF001

    assert moved == 0
    assert session.scalars_calls == 0
    assert session.materials[0].status == "draft"


@pytest.mark.asyncio
async def test_sync_returns_moved_count_and_target_status() -> None:
    session = _SyncSession(_items("draft", "rejected"))

    moved = await ars._sync_project_items_status(  # noqa: SLF001
        # Phase 110：豁免不适用（显式无修改在途），测的才是同步器本体
        session,
        archive=_archive(status=str(ArchiveStatus.ARCHIVED), review_kind=None),
    )

    assert moved == 2
    assert [m.status for m in session.materials] == ["archived", "archived"]


@pytest.mark.asyncio
async def test_sync_sql_pins_archive_scope_and_cancelled_filter() -> None:
    """离线把 WHERE 口径钉死（本机无 PG）：只动本档案、且**跳过已作废材料**。"""
    session = _SyncSession([])

    await ars._sync_project_items_status(  # noqa: SLF001
        # Phase 110：豁免不适用（显式无修改在途），测的才是同步器本体
        session,
        archive=_archive(status=str(ArchiveStatus.ARCHIVED), review_kind=None),
    )

    sql = re.sub(
        r"\s+",
        " ",
        str(
            session.statements[0].compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        ),
    )
    assert "maintenance_item.archive_id = 519" in sql
    assert "maintenance_item.status != 'cancelled'" in sql
