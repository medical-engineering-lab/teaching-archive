# -*- coding: utf-8 -*-
"""Phase 130（DR-009）：归档后「本轮新增材料」——建材料视为修改 / 可直接删 / 放弃即撤。

口径见 `docs/decisions/DR-009-amend-new-material.md`：

- 「**建**材料」与「**改**材料」走**同一条规则**：已归档档案上一旦新增材料，档案即进入
  「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`），该材料登记到**本轮**；
- `maintenance_item.amend_round_id` 指向本轮 `review_record(action='amend_draft')` 锚点，
  **只有一处写入口**（`_mark_new_material_amend_round`）；
- 删除判据（`material_delete_mode`）**不改** Phase 97 §3.1 矩阵，只在它**之前**加一条
  前置放行：「本轮新增 → `draft_direct`（直接删）」；
- 放弃修改（`discard_amend_draft` → `_settle_amend_products(settle=False)`）把本轮新增**硬删**。

本文件逐条对应交办的断言（**正反成对**）：

a) 本轮新增 + 已归档 → `draft_direct`（需求①）
b) 老材料（`amend_round_id` = NULL）+ 已归档 → 仍 `review`（需求②防误伤）
c) 轮次变了（提交后 / 本轮结束）→ 新增的自动回到 `review`（关键边界）
d) 放弃修改 → 本轮新增被撤（硬删 + 审计）；「审核退回」不撤；「待删」仍走原有还原链
e) 建材料 → 进「修改中」+ 落一条 `amend_draft` 锚点（幂等：重复调用不重复写）
f) 未归档档案建材料 → 不触发 amend（不回归）
i) 反向对照守卫（源码级）：A3 的判据 / 参数一旦被删，本文件必红

本机无 PostgreSQL（`conftest.py` 指向不可用端口）→ 全部用打桩 session + monkeypatch，
不碰真库、不碰存储；只验**编排**（轮次锚点 / 裁决档位 / 撤销链）。
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service as aes
from app.services import archive_service, form_service

SCOPE_START = dt.datetime(2026, 10, 16, 9, 0, tzinfo=dt.UTC)

ARCHIVE_ID = 951
ENTRY_ID = 9511
ROUND_ID = 4242
OWNER_ID = 9
COLLEGE = 1
DEPARTMENT = 3

_SVC_PATH = Path(aes.__file__)
_ARCHIVE_SVC_PATH = Path(archive_service.__file__)


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _dept_admin(**over: Any) -> Principal:
    """**教研**（`maintenance:configure`，本室）—— 唯一需要「本轮新增」放行档的身份。"""
    kwargs: dict[str, Any] = {
        "user_id": 50,
        "permissions": ("maintenance:configure",),
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 60,
        "permissions": ("maintenance:override",),
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.ARCHIVED),
    archive_type: str = str(ArchiveType.MAINTENANCE),
    review_kind: str | None = None,
    review_submitter_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="M-951",
        name="维护档案 951",
        archive_type=archive_type,
        status=status,
        review_kind=review_kind,
        review_submitter_id=review_submitter_id,
        archived_at=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        current_version_id=None,
        edit_pdf_dirty=False,
        lifecycle_status="active",
        deleted_at=None,
    )


def _item(
    *,
    entry_id: int = ENTRY_ID,
    amend_round_id: int | None = None,
    status: str = "finalized",
) -> MaintenanceItem:
    return MaintenanceItem(
        id=entry_id,
        form_id=7,
        form_version_id=33,
        user_id=OWNER_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        year=2026,
        term=0,
        status=status,
        title="本轮新增材料",
        entry_no="1",
        archive_id=ARCHIVE_ID,
        form_instance_id=None,
        amend_round_id=amend_round_id,
    )


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def scalars(self) -> _Rows:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _Session:
    """最小打桩 session：`scalar` 走队列（空则回落轮次锚点 id），`scalars` 走行集合队列。"""

    def __init__(
        self,
        *,
        round_id: int | None = ROUND_ID,
        scalar_queue: list[Any] | None = None,
        rows_queue: list[list[Any]] | None = None,
    ) -> None:
        self.round_id = round_id
        self._scalar_queue = list(scalar_queue or [])
        self._queue = list(rows_queue or [])
        self.added: list[Any] = []
        self.flushes = 0
        self.scalar_calls = 0
        self.scalars_calls = 0
        self.executes = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        self.scalar_calls += 1
        if self._scalar_queue:
            return self._scalar_queue.pop(0)
        return self.round_id

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        self.scalars_calls += 1
        rows = self._queue.pop(0) if self._queue else []
        return _Rows(rows)

    async def execute(self, stmt: Any) -> _Rows:  # noqa: ARG002
        self.executes += 1
        return _Rows([])


class _BoomSession:
    """一旦被触碰即失败 —— 用于钉「不该查库 / 不该写库」的路径。"""

    def add(self, obj: Any) -> None:  # noqa: ARG002
        raise AssertionError("未归档档案不应写 amend 锚点")

    async def flush(self) -> None:
        raise AssertionError("未归档档案不应 flush")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("未归档档案不应查轮次锚点")

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("未归档档案不应查材料")


# --------------------------------------------------------------------------- #
# a) 本轮新增 + 已归档 → draft_direct
# --------------------------------------------------------------------------- #
def test_a_new_material_is_direct_delete() -> None:
    """Phase 195：本轮新增材料尚未形成归档产物，可直接删除。"""
    item = _item(amend_round_id=ROUND_ID)
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    mode = aes.material_delete_mode(
        _dept_admin(), archive, item, current_amend_round_id=ROUND_ID
    )
    assert mode == aes.MATERIAL_DELETE_DRAFT_DIRECT
    assert aes.can_delete_maintenance_material(
        _dept_admin(), item, archive=archive, current_amend_round_id=ROUND_ID
    )


def test_a2_without_round_param_falls_back_to_review() -> None:
    """**反向对照**：同一份材料，不传「当前轮」→ 仍走审核（证明是本批新档起的作用）。"""
    item = _item(amend_round_id=ROUND_ID)
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    assert (
        aes.material_delete_mode(_dept_admin(), archive, item)
        == aes.MATERIAL_DELETE_REVIEW
    )


# --------------------------------------------------------------------------- #
# b) 老材料（NULL）+ 已归档 → 仍走申请 / 走审核（防误伤）
# --------------------------------------------------------------------------- #
def test_b_legacy_material_still_review() -> None:
    """需求②：老材料 `amend_round_id` 为 NULL → 传不传当前轮都**不变**（仍走审核）。"""
    item = _item(amend_round_id=None)
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    for passed in (None, ROUND_ID):
        assert (
            aes.material_delete_mode(
                _dept_admin(), archive, item, current_amend_round_id=passed
            )
            == aes.MATERIAL_DELETE_REVIEW
        ), f"老材料在 current_amend_round_id={passed} 时不得被放行"


def test_b2_new_material_direct_for_all_admin_kinds() -> None:
    """本轮新增对学院 / 超管也直接删除；旧材料仍走审核。"""
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    legacy = _item(amend_round_id=None)
    new = _item(amend_round_id=ROUND_ID)
    assert (
        aes.material_delete_mode(_college_admin(), archive, legacy) == aes.MATERIAL_DELETE_REVIEW
    )
    assert (
        aes.material_delete_mode(
            _principal(is_super=True), archive, new, current_amend_round_id=ROUND_ID
        )
        == aes.MATERIAL_DELETE_DRAFT_DIRECT
    )


# --------------------------------------------------------------------------- #
# c) 轮次变了 → 回到 review
# --------------------------------------------------------------------------- #
@pytest.mark.anyio
async def test_c_round_id_none_unless_in_amend_draft() -> None:
    """轮次判据**只在「修改中」有效** —— 提交后 / 本轮结束后取不到当前轮。"""
    session = _Session(round_id=ROUND_ID)
    in_draft = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    submitted = _archive(review_kind="ARCHIVE_AMEND")
    idle = _archive(review_kind=None)
    assert await aes.current_amend_round_id(session, in_draft) == ROUND_ID
    assert await aes.current_amend_round_id(session, submitted) is None
    assert await aes.current_amend_round_id(session, idle) is None


def test_c2_next_round_means_review_again() -> None:
    """轮次一变（新材料属于旧轮），旧的 `amend_round_id` 立即失效 → 回到审核。"""
    material_of_old_round = _item(amend_round_id=ROUND_ID)
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)
    assert (
        aes.material_delete_mode(
            _dept_admin(),
            archive,
            material_of_old_round,
            current_amend_round_id=ROUND_ID + 1,
        )
        == aes.MATERIAL_DELETE_REVIEW
    )


# --------------------------------------------------------------------------- #
# d) 放弃修改 → 撤本轮新增；退回不撤；「待删」走原链
# --------------------------------------------------------------------------- #
class _HardDeleteRecorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        session: Any,  # noqa: ARG002
        *,
        principal: Any,  # noqa: ARG002
        item: Any,
        archive: Any,  # noqa: ARG002
        meta: Any = None,  # noqa: ARG002
        write_audit: bool = True,  # noqa: ARG002
        audit_action: str = "delete_material",
    ) -> dict[str, Any]:
        self.calls.append({"entry_id": int(item.id), "audit_action": audit_action})
        return {}


@pytest.mark.asyncio
async def test_d_discard_removes_new_materials(monkeypatch: pytest.MonkeyPatch) -> None:
    """需求④：放弃修改 → 本轮新增**硬删**，审计 `amend_discard_new_material`。"""
    recorder = _HardDeleteRecorder()
    monkeypatch.setattr(aes, "_hard_delete_material", recorder)
    session = _Session(
        round_id=ROUND_ID,
        rows_queue=[[_item(amend_round_id=ROUND_ID), _item(entry_id=ENTRY_ID + 1, amend_round_id=ROUND_ID)]],
    )
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)

    discarded = await aes.discard_amend_new_materials(
        session, archive=archive, principal=_dept_admin()
    )

    assert discarded == 2
    assert [c["audit_action"] for c in recorder.calls] == [
        "amend_discard_new_material",
        "amend_discard_new_material",
    ]


@pytest.mark.anyio
async def test_d2_reject_does_not_discard(monkeypatch: pytest.MonkeyPatch) -> None:
    """审核**退回**（此刻 `review_kind=ARCHIVE_AMEND`）→ 取不到当前轮 → **不撤**（保守）。"""
    recorder = _HardDeleteRecorder()
    monkeypatch.setattr(aes, "_hard_delete_material", recorder)
    session = _Session(round_id=ROUND_ID, rows_queue=[[_item(amend_round_id=ROUND_ID)]])
    archive = _archive(review_kind="ARCHIVE_AMEND")

    assert await aes.discard_amend_new_materials(
        session, archive=archive, principal=_dept_admin()
    ) == 0
    assert recorder.calls == []
    assert session.scalars_calls == 0  # 连查都不查


def test_d3_discard_chain_keeps_restore_and_adds_discard() -> None:
    """**三件事别混**：`_settle_amend_products(settle=False)` 里三条链**并存**。"""
    src = inspect.getsource(archive_service._settle_amend_products)
    assert "restore_amend_pending_materials(" in src  # 还原「待删」
    assert "discard_amend_new_materials(" in src  # 撤「本轮新增」
    assert "rollback_amend_entry_contents(" in src  # 回滚「本轮内容改动」
    # 撤新增只认 `amend_round_id`（绝不顺带碰 `prev_status` —— 那是「待删还原」的标签）
    body = inspect.getsource(aes.discard_amend_new_materials)
    code = body.split('"""')[-1]  # 去掉 docstring，只看代码
    assert "MaintenanceItem.amend_round_id == int(round_id)" in code
    assert "prev_status" not in code
    assert "status == STATUS_CANCELLED" not in code


class _RevisionStub:
    def __init__(
        self,
        *,
        revision_no: int,
        created_at: dt.datetime,
        content: dict[str, Any] | None = None,
        manifest: list[dict[str, Any]] | None = None,
        rev_id: int = 1,
    ) -> None:
        self.id = rev_id
        self.revision_no = revision_no
        self.created_at = created_at
        self.content_json = content if content is not None else {}
        self.attachment_manifest_json = manifest or []


def _patch_scope_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """把「本轮起点」钉死成常量（否则要按真实查询顺序排桩队列，脆）。"""

    async def _fake(session: Any, archive: Any) -> dt.datetime:  # noqa: ARG001
        return SCOPE_START

    monkeypatch.setattr(form_service, "_archive_review_scope_start", _fake)


@pytest.mark.asyncio
async def test_d4_discard_rolls_back_amended_content(monkeypatch: pytest.MonkeyPatch) -> None:
    """需求⑤：放弃修改 → 本轮**改过内容**的材料回滚到本轮开始前（口径 §4.2/§4.3/§6）。"""
    writes: list[tuple[Any, ...]] = []

    async def _fake_write(session: Any, *, principal: Any, item: Any, content: Any) -> None:  # noqa: ARG001
        writes.append(("write", int(item.id), content))

    async def _fake_manifest(session: Any, *, principal: Any, item: Any, manifest: Any) -> None:  # noqa: ARG001
        writes.append(("manifest", int(item.id), manifest))

    async def _fake_revision(session: Any, *, principal: Any, item: Any, archive: Any, **kw: Any) -> Any:  # noqa: ARG001
        writes.append(("revision", int(item.id), kw.get("change_type"), kw.get("note")))
        return SimpleNamespace(id=9001, revision_no=99)

    monkeypatch.setattr(aes, "_write_entry_data", _fake_write)
    monkeypatch.setattr(aes, "_apply_attachment_manifest", _fake_manifest)
    monkeypatch.setattr(aes, "record_entry_revision", _fake_revision)
    _patch_scope_start(monkeypatch)

    old_material = _item(amend_round_id=None)  # 本轮之前就存在
    latest = _RevisionStub(revision_no=5, created_at=SCOPE_START + dt.timedelta(hours=1))
    target = _RevisionStub(
        revision_no=4,
        created_at=SCOPE_START - dt.timedelta(days=1),
        content={"a": 1},
        manifest=[{"attachment_id": 7, "deleted": False}],
    )
    session = _Session(scalar_queue=[ROUND_ID, latest, target], rows_queue=[[old_material]])
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)

    rolled = await aes.rollback_amend_entry_contents(
        session, archive=archive, principal=_dept_admin()
    )

    assert rolled == 1
    assert ("write", int(old_material.id), {"a": 1}) in writes
    assert ("manifest", int(old_material.id), [{"attachment_id": 7, "deleted": False}]) in writes
    revision_writes = [w for w in writes if w[0] == "revision"]
    assert revision_writes and revision_writes[0][2] == "restore"
    assert "放弃修改" in (revision_writes[0][3] or "")


@pytest.mark.asyncio
async def test_d4b_untouched_material_not_rolled_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本轮**没动过**的材料不回滚（最新版本仍在本轮起点之前）—— 防误伤。"""
    writes: list[Any] = []

    async def _fake_write(session: Any, **kw: Any) -> None:  # noqa: ARG001
        writes.append(kw)

    async def _fake_revision(session: Any, **kw: Any) -> Any:  # noqa: ARG001
        writes.append(kw)
        return SimpleNamespace(id=1, revision_no=2)

    monkeypatch.setattr(aes, "_write_entry_data", _fake_write)
    monkeypatch.setattr(aes, "record_entry_revision", _fake_revision)
    _patch_scope_start(monkeypatch)

    old_material = _item(amend_round_id=None)
    untouched = _RevisionStub(
        revision_no=3, created_at=SCOPE_START - dt.timedelta(days=30)
    )
    session = _Session(scalar_queue=[ROUND_ID, untouched], rows_queue=[[old_material]])
    archive = _archive(review_kind=archive_service.REVIEW_KIND_AMEND_DRAFT)

    rolled = await aes.rollback_amend_entry_contents(
        session, archive=archive, principal=_dept_admin()
    )

    assert rolled == 0
    assert writes == []


@pytest.mark.asyncio
async def test_d5_reject_does_not_roll_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """审核**退回**（`review_kind=ARCHIVE_AMEND`）→ 不回滚（与 A4 同款严格判据）。"""
    called: list[Any] = []

    async def _fake_write(session: Any, **kw: Any) -> None:  # noqa: ARG001
        called.append(kw)

    monkeypatch.setattr(aes, "_write_entry_data", _fake_write)
    _patch_scope_start(monkeypatch)

    session = _Session(scalar_queue=[ROUND_ID], rows_queue=[[_item(amend_round_id=None)]])
    archive = _archive(review_kind="ARCHIVE_AMEND")

    assert (
        await aes.rollback_amend_entry_contents(
            session, archive=archive, principal=_dept_admin()
        )
        == 0
    )
    assert called == []
    assert session.scalars_calls == 0


# --------------------------------------------------------------------------- #
# e) 建材料 → 进「修改中」+ 落锚点（幂等）
# --------------------------------------------------------------------------- #
@pytest.mark.anyio
async def test_e_new_material_enters_amend_and_records_round() -> None:
    session = _Session(round_id=ROUND_ID)
    archive = _archive(status=str(ArchiveStatus.ARCHIVED), review_kind=None)
    item = _item(amend_round_id=None)

    await aes._mark_new_material_amend_round(  # noqa: SLF001 - 被测私有入口
        session, principal=_dept_admin(), archive=archive, item=item
    )

    assert archive.review_kind == archive_service.REVIEW_KIND_AMEND_DRAFT
    assert archive.review_submitter_id == 50
    assert len(session.added) == 1
    assert session.added[0].action == "amend_draft"
    assert item.amend_round_id == ROUND_ID

    # 幂等：重复调用不重复写锚点
    await aes._mark_new_material_amend_round(  # noqa: SLF001 - 幂等断言
        session, principal=_dept_admin(), archive=archive, item=item
    )
    assert len(session.added) == 1


# --------------------------------------------------------------------------- #
# f) 未归档档案建材料 → 不触发 amend
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_f_draft_archive_does_not_touch_amend() -> None:
    archive = _archive(status=str(ArchiveStatus.DRAFT), review_kind=None)
    item = _item(amend_round_id=None)

    await aes._mark_new_material_amend_round(  # noqa: SLF001 - no-op 断言
        _BoomSession(), principal=_dept_admin(), archive=archive, item=item
    )

    assert item.amend_round_id is None
    assert archive.review_kind is None


# --------------------------------------------------------------------------- #
# i) 反向对照守卫（源码级）—— 打回旧实现必红
# --------------------------------------------------------------------------- #
def test_i_delete_judgement_has_no_amend_bypass() -> None:
    """Phase 191：材料删除裁决不再包含本轮新增直删旁路。"""
    sig = inspect.signature(aes.material_delete_mode)
    assert "current_amend_round_id" in sig.parameters
    body = inspect.getsource(aes.material_delete_mode)
    assert "MATERIAL_DELETE_DRAFT_DIRECT" in body
    assert 'getattr(item, "amend_round_id", None) is not None' not in body


def test_i_amend_round_single_writer_invariant() -> None:
    """DR-009 不变式：`amend_round_id` **只有一处写入口**。"""
    src = _SVC_PATH.read_text(encoding="utf-8")
    writers = re.findall(r"\.amend_round_id\s*=(?!=)", src)
    assert len(writers) == 1, f"amend_round_id 有多处写入口（属性赋值）：{writers}"


def test_i_two_material_entrypoints_both_mark_round() -> None:
    """「+ 新增材料」与「上传文件建材料」**两个**入口都必须登记本轮（谁再砍谁红）。"""
    src = _SVC_PATH.read_text(encoding="utf-8")
    assert src.count("_mark_new_material_amend_round(") >= 3, (
        "应有 1 处定义 + 2 处调用（add_archive_entry / upload_archive_entry_with_file）"
    )
    for func in (aes.add_archive_entry, aes.upload_archive_entry_with_file):
        assert "_mark_new_material_amend_round(" in inspect.getsource(func)
    # 只对**新建**分支登记：复用既有空材料（Phase 105 §五.4）不算本轮新增
    upload_src = inspect.getsource(aes.upload_archive_entry_with_file)
    assert upload_src.index("_find_empty_material(") < upload_src.index(
        "_mark_new_material_amend_round("
    )


def test_i_amend_round_id_column_declared() -> None:
    """模型列存在且可空（存量全 NULL）；迁移 0058 在链上（迁移结构另有守卫）。"""
    col = MaintenanceItem.__table__.c["amend_round_id"]
    assert col.nullable is True
    migration = (
        Path(aes.__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0058_material_amend_round.py"
    )
    assert migration.exists(), "Phase 130 迁移 0058 缺失"
    assert _ARCHIVE_SVC_PATH.exists()
