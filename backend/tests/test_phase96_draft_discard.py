"""Phase 96：建档 → 直进详情 → 详情内完成 → 提交；未提交即不留记录（甲方案）。

覆盖（见 docs/phase96-draft-direct-detail-and-discard.md §5.1）：

1. **§4.3 三条护栏（纯函数矩阵）**：`_discard_guard_reason` —— 只有
   `status=='draft'` + 无 `archive_version` + 无 `submit` 版本 的**全绿**才返回 `None`；
2. **§4.3 权限**：`_discard_owner_ok` / `_can_discard_draft` —— 超管恒可，
   建档人本人可，其余拒绝；
3. **§4 端到端**：`discard_draft_archive` 真删（材料级联 → 授权行 → 档案行）+
   一条 `operation_type=DELETE`、`detail.action='discard_draft_archive'` 审计；
   **已提交 / 已归档 / 有 submit 版本 → 400**「该档案已提交、已归档，不能舍弃」；
   非建档人 → 403；
4. **§4.7 能力位装配回归**：`_archive_capabilities()` 输出**真的含** `can_discard_draft`；
   `ArchiveDetail` schema 也声明了该字段；
5. **§1.4 无表建档放行**：`create_archive(archive_mode='ATTACHMENT_ONLY')` 且
   `file is None and form_id is None` **不再**抛 400「请选择表格」；
   不传 `archive_mode` 时**仍然**抛（守住 Phase 92 §G 的「必须选表」）。

沿用 phase95 的打桩手法（本机无 PG，不掉真库）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.schemas.archives import ArchiveDetail
from app.services import archive_entry_service, archive_service

OWNER_ID = 961
BUILDER_ID = 962
ARCHIVE_ID = 9611
MESSAGE = "该档案已提交、已归档，不能舍弃"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(user_id: int = BUILDER_ID, *, is_super: bool = False) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive(
    *,
    status: str = str(ArchiveStatus.DRAFT),
    uploader_id: int = BUILDER_ID,
    archive_type: str = str(ArchiveType.PROJECT),
    series_key: str | None = None,
    project_id: int | None = None,
    task_item_id: int | None = None,
) -> SimpleNamespace:
    """档案替身。⚠️ `series_key` / `project_id` / `task_item_id` **缺省皆空** = **手动建档** ——
    2026-10-16 起「丢弃草稿」只对手动建档的档案开放（派发填写的走正常流程）。
    """
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="P-961-1-2026-962",
        name="无表项目档案",
        archive_type=archive_type,
        status=status,
        uploader_id=uploader_id,
        college_id=1,
        department_id=3,
        lifecycle_status="active",
        current_version_id=None,
        deleted_at=None,
        series_key=series_key,
        project_id=project_id,
        task_item_id=task_item_id,
    )


class _Scalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeSession:
    """只实现 Phase 96 用到的两个取数入口（`scalars` 取材料、`scalar` 取计数）。"""

    def __init__(self, *, rows: list[Any] | None = None, counts: list[int] | None = None) -> None:
        self._rows = list(rows or [])
        self._counts = list(counts or [])

    async def scalars(self, _stmt: Any) -> _Scalars:
        return _Scalars(self._rows)

    async def scalar(self, _stmt: Any) -> int:
        return self._counts.pop(0) if self._counts else 0


# --------------------------------------------------------------------------- #
# 1. 纯函数矩阵
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("status", "has_version", "has_submit_revision", "expect_none"),
    [
        (str(ArchiveStatus.DRAFT), False, False, True),
        (str(ArchiveStatus.DRAFT), True, False, False),
        (str(ArchiveStatus.DRAFT), False, True, False),
        (str(ArchiveStatus.DRAFT), True, True, False),
        (str(ArchiveStatus.SUBMITTED), False, False, False),
        (str(ArchiveStatus.ARCHIVED), False, False, False),
        ("", False, False, False),
    ],
)
def test_discard_guard_reason_matrix(
    status: str, has_version: bool, has_submit_revision: bool, expect_none: bool
) -> None:
    """Phase 96 §4.3：三条护栏**同时**成立才放行，任一不成立即返回同一句拒绝文案。"""
    reason = archive_service._discard_guard_reason(
        _archive(status=status),
        has_version=has_version,
        has_submit_revision=has_submit_revision,
    )
    if expect_none:
        assert reason is None
    else:
        assert reason == MESSAGE


def test_is_manual_archive_matrix() -> None:
    """**手动建档**判据：必须是 MAINTENANCE，且三条归属键皆空。

    2026-10-16 用户裁决：「派发填写的档案，不该有这个（丢弃提示）—— 这个是针对手动档案的」。
    """
    assert archive_service._is_manual_archive(_archive()) is True
    # 维护链（`series_key`）/ 项目下发（`project_id`）/ 任务通道（`task_item_id`）→ 都是派发
    assert (
        archive_service._is_manual_archive(_archive(series_key="MAINT:C-JX:R-JX-RJ:S1-1:2026"))
        is False
    )
    assert archive_service._is_manual_archive(_archive(project_id=7)) is False
    assert archive_service._is_manual_archive(_archive(task_item_id=9)) is False


def test_discard_guard_rejects_dispatched_archive_with_its_own_message() -> None:
    """**派发填写**的档案即使「从未提交过」也**不可丢弃**，且文案**与「已提交/已归档」不同**
    —— 否则用户会以为是「自己提交过才被拒」，而真相是「这份不该按草稿丢」。
    """
    reason = archive_service._discard_guard_reason(
        _archive(series_key="MAINT:C-JX:R-JX-RJ:S1-1:2026"),  # status 仍是 draft
        has_version=False,
        has_submit_revision=False,
    )
    assert reason == archive_service._DISCARD_DISPATCHED_MESSAGE
    assert reason != MESSAGE
    # 对照：同样「从未提交过」的**手动建档**草稿 → 放行（reason is None）
    assert (
        archive_service._discard_guard_reason(
            _archive(), has_version=False, has_submit_revision=False
        )
        is None
    )


# --------------------------------------------------------------------------- #
# 2. 权限 / 能力位真源
# --------------------------------------------------------------------------- #
def test_discard_owner_ok_matrix() -> None:
    arc = _archive(uploader_id=BUILDER_ID)
    assert archive_service._discard_owner_ok(_principal(BUILDER_ID), arc) is True
    # 超管：任意档案
    assert archive_service._discard_owner_ok(_principal(is_super=True), arc) is True
    # 非建档人（含其他管理员 / 教师）→ 拒绝
    assert archive_service._discard_owner_ok(_principal(OWNER_ID), arc) is False


@pytest.mark.asyncio
async def test_can_discard_draft_short_circuits_on_dispatch() -> None:
    """**派发填写**的档案 -> 直接 False，**零查询**（能力位据此为 False，前端**不弹**提示）。"""
    session = _FakeSession()
    assert (
        await archive_service._can_discard_draft(
            session,
            _principal(BUILDER_ID),
            _archive(series_key="MAINT:C-JX:R-RJ:S1-1:2026"),
        )
        is False
    )
    assert session._counts == []  # 未被消费 = 没查库


@pytest.mark.asyncio
async def test_can_discard_draft_short_circuits_on_status() -> None:
    """状态不对 → 直接 False，**零查询**（`_counts` 留空也不该被消费）。"""
    session = _FakeSession()
    assert await archive_service._can_discard_draft(
        session, _principal(BUILDER_ID), _archive(status=str(ArchiveStatus.ARCHIVED))
    ) is False
    assert session._counts == []  # 未被消费 = 没查库


@pytest.mark.asyncio
async def test_can_discard_draft_queries_when_draft() -> None:
    # 两次 scalar 依次回答：无版本、无 submit 版本 → True
    session = _FakeSession(counts=[0, 0])
    assert await archive_service._can_discard_draft(
        session, _principal(BUILDER_ID), _archive()
    ) is True


@pytest.mark.asyncio
async def test_can_discard_draft_false_when_has_submit_revision() -> None:
    session = _FakeSession(counts=[0, 1])
    assert await archive_service._can_discard_draft(
        session, _principal(BUILDER_ID), _archive()
    ) is False


@pytest.mark.asyncio
async def test_can_discard_draft_false_for_non_builder() -> None:
    """非建档人：不查库也不放行。"""
    session = _FakeSession(counts=[0, 0])
    assert await archive_service._can_discard_draft(
        session, _principal(OWNER_ID), _archive()
    ) is False
    assert session._counts == [0, 0]


# --------------------------------------------------------------------------- #
# 3. 端到端：真删 + 审计 / 护栏 400 / 越权 403
# --------------------------------------------------------------------------- #
class _Recorder:
    def __init__(self) -> None:
        self.materials_called: list[int] = []
        self.audits: list[dict[str, Any]] = []
        self.hard_deleted: list[int] = []
        self.grants_cleared: list[int] = []
        self.emitted: list[str] = []


@pytest.fixture()
def wired(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()

    async def _fake_get_archive(_session: Any, archive_id: int, **_kw: Any) -> Any:
        assert archive_id == ARCHIVE_ID
        return _archive()

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    async def _fake_hard_delete(
        _session: Any, *, principal: Any, item: Any, archive: Any, meta: Any = None,
        write_audit: bool = True, enforce_handover: bool = True,
    ) -> dict[str, Any]:
        # 丢弃必须**关掉**材料级审计（只留一条档案级审计）
        assert write_audit is False
        # 2026-10-16：**整档丢弃**必须**跳过接棒** —— 档案本体随后就物理删，「把配置接棒给
        # 同档案的另一份材料」没有落点；不跳过就会被 DR-001 拦住（现象：关详情丢草稿时弹
        # 「该材料是维护配置的唯一承载…不能删除」，草稿反而删不掉）。
        assert enforce_handover is False
        rec.materials_called.append(int(item.id))
        return {"entry_id": int(item.id), "deleted_files": 2}

    async def _fake_audit(
        _session: Any, _principal: Any, op: Any, **kwargs: Any
    ) -> None:
        rec.audits.append({"op": op, **kwargs})

    async def _fake_emit(_session: Any, _archive: Any, action: str) -> None:
        rec.emitted.append(action)

    async def _fake_clear_grants(_session: Any, archive_id: int) -> None:
        rec.grants_cleared.append(archive_id)

    async def _fake_hard_delete_archive(_session: Any, archive_id: int) -> None:
        rec.hard_deleted.append(archive_id)

    monkeypatch.setattr(archive_service, "_get_archive", _fake_get_archive)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)
    monkeypatch.setattr(archive_service, "_emit_archives", _fake_emit)
    monkeypatch.setattr(archive_service, "_audit", _fake_audit)
    monkeypatch.setattr(
        archive_service.archive_grant_repository, "delete_for_archive", _fake_clear_grants
    )
    monkeypatch.setattr(archive_service.archive_repository, "hard_delete", _fake_hard_delete_archive)
    monkeypatch.setattr(archive_entry_service, "_hard_delete_material", _fake_hard_delete)
    return rec


@pytest.mark.asyncio
async def test_discard_hard_deletes_archive_and_materials(wired: _Recorder) -> None:
    items = [SimpleNamespace(id=101), SimpleNamespace(id=102)]
    session = _FakeSession(rows=items)

    result = await archive_service.discard_draft_archive(
        session, principal=_principal(BUILDER_ID), archive_id=ARCHIVE_ID, meta={}
    )

    # 材料逐条真删、档案行真删、授权行清掉
    assert wired.materials_called == [101, 102]
    assert wired.hard_deleted == [ARCHIVE_ID]
    assert wired.grants_cleared == [ARCHIVE_ID]
    assert wired.emitted == ["deleted"]
    assert result.archive_id == ARCHIVE_ID
    assert result.discarded is True
    assert result.materials == 2
    assert result.files_removed == 4  # 2 条材料 × 2 个物理文件
    # 只写**一条**档案级审计
    assert len(wired.audits) == 1
    detail = wired.audits[0]["detail"]
    assert detail["action"] == "discard_draft_archive"
    assert detail["archive_no"] == "P-961-1-2026-962"
    assert detail["materials"] == 2
    assert detail["files_removed"] == 4


@pytest.mark.parametrize(
    "status",
    [str(ArchiveStatus.SUBMITTED), str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.REJECTED)],
)
@pytest.mark.asyncio
async def test_discard_rejected_when_not_draft(
    wired: _Recorder, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """§5-5/§5-6：已提交 / 已归档（含「已退回」）→ **400**。"""

    async def _fake_get_archive(_session: Any, _archive_id: int, **_kw: Any) -> Any:
        return _archive(status=status)

    monkeypatch.setattr(archive_service, "_get_archive", _fake_get_archive)
    session = _FakeSession(rows=[SimpleNamespace(id=101)])

    with pytest.raises(BusinessError) as exc:
        await archive_service.discard_draft_archive(
            session, principal=_principal(BUILDER_ID), archive_id=ARCHIVE_ID, meta={}
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert MESSAGE in exc.value.message
    assert wired.hard_deleted == []  # 一条都没删


@pytest.mark.asyncio
async def test_discard_rejected_when_has_submit_revision(
    wired: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§5-7：draft 但**有 submit 版本**（护栏 3）→ 400。"""

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, True

    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)
    session = _FakeSession(rows=[SimpleNamespace(id=101)])

    with pytest.raises(BusinessError) as exc:
        await archive_service.discard_draft_archive(
            session, principal=_principal(BUILDER_ID), archive_id=ARCHIVE_ID, meta={}
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert wired.hard_deleted == []


@pytest.mark.asyncio
async def test_discard_forbidden_for_non_builder(wired: _Recorder) -> None:
    """§5-4：非建档人 → **403**（与护栏 400 分开报，前端才给得出准确提示）。"""
    session = _FakeSession(rows=[SimpleNamespace(id=101)])
    with pytest.raises(BusinessError) as exc:
        await archive_service.discard_draft_archive(
            session, principal=_principal(OWNER_ID), archive_id=ARCHIVE_ID, meta={}
        )
    assert exc.value.code == ErrorCode.DATA_SCOPE_DENIED
    assert wired.hard_deleted == []


@pytest.mark.asyncio
async def test_discard_allowed_for_super(wired: _Recorder) -> None:
    """超管可丢弃任意草稿（含不是自己建的那份）。"""
    session = _FakeSession(rows=[])
    result = await archive_service.discard_draft_archive(
        session, principal=_principal(is_super=True), archive_id=ARCHIVE_ID, meta={}
    )
    assert result.materials == 0
    assert wired.hard_deleted == [ARCHIVE_ID]


# --------------------------------------------------------------------------- #
# 4. 能力位装配回归
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_capabilities_assembly_includes_can_discard_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§7.2 的装配回归：**真的含**该 key（只 mock 详情响应会掩盖「未装配」）。"""

    async def _fake_add_entry(*_a: Any, **_kw: Any) -> bool:
        return False

    def _fake_can_submit(_principal: Any, _archive: Any) -> bool:
        return False

    async def _fake_can_discard(*_a: Any, **_kw: Any) -> bool:
        return True

    monkeypatch.setattr(archive_entry_service, "can_add_entry", _fake_add_entry)
    monkeypatch.setattr(archive_entry_service, "can_submit_maintenance", _fake_can_submit)
    monkeypatch.setattr(archive_service, "can_submit_amend", lambda *_a, **_kw: False)
    monkeypatch.setattr(archive_service, "_can_discard_draft", _fake_can_discard)

    archive = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    ctx = archive_service.ArchiveAccessContext(
        college_id=1,
        department_id=3,
        uploader_id=BUILDER_ID,
        responsible_user_id=BUILDER_ID,
        status=str(ArchiveStatus.DRAFT),
        grant_level=None,
        item_responsible_id=None,
        member_user_ids=frozenset(),
    )
    caps = await archive_service._archive_capabilities(
        _FakeSession(), principal=_principal(BUILDER_ID), ctx=ctx, archive=archive
    )
    assert "can_discard_draft" in caps
    assert caps["can_discard_draft"] is True


def test_archive_detail_schema_declares_can_discard_draft() -> None:
    """四处理论里的①：schema 必须声明该位（否则 `model_copy` 也装不进去）。"""
    assert "can_discard_draft" in ArchiveDetail.model_fields
    assert ArchiveDetail.model_fields["can_discard_draft"].default is False


# --------------------------------------------------------------------------- #
# 5. 无表建档放行（§1.4）
# --------------------------------------------------------------------------- #
class _ReachedDownstream(Exception):
    """哨兵：`create_archive` 一旦越过「必须选表」闸门就抛出它。"""


@pytest.mark.parametrize("mode", ["ATTACHMENT_ONLY", "attachment_only"])
@pytest.mark.asyncio
async def test_create_archive_allows_attachment_only_without_form(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """§5-10：不要表格（ATTACHMENT_ONLY）+ 无 form_id → **不抛**「请选择表格」。"""

    async def _sentinel(*_a: Any, **_kw: Any) -> Any:
        raise _ReachedDownstream

    monkeypatch.setattr(archive_service, "_resolve_department", _sentinel)

    with pytest.raises(_ReachedDownstream):
        await archive_service.create_archive(
            _FakeSession(),
            principal=_principal(BUILDER_ID),
            payload=SimpleNamespace(
                name="无表项目档案",
                archive_no=None,
                archive_type="PROJECT",
                category_id=12,
                college_id=1,
                department_id=3,
                year=2026,
                responsible_user_id=BUILDER_ID,
                task_item_id=None,
                description=None,
                version_remark=None,
            ),
            file=None,
            meta={},
            form_id=None,
            archive_mode=mode,
        )


@pytest.mark.parametrize("mode", [None, "FORM_ONLY", "FORM_AND_ATTACHMENT"])
@pytest.mark.asyncio
async def test_create_archive_still_requires_form_without_attachment_only(
    monkeypatch: pytest.MonkeyPatch, mode: str | None
) -> None:
    """守住 Phase 92 §G：不传 ATTACHMENT_ONLY 时，「文件与 form_id 都缺」仍 400。"""

    async def _sentinel(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("不该走到下游")

    monkeypatch.setattr(archive_service, "_resolve_department", _sentinel)

    with pytest.raises(BusinessError) as exc:
        await archive_service.create_archive(
            _FakeSession(),
            principal=_principal(BUILDER_ID),
            payload=SimpleNamespace(
                name="无表项目档案",
                archive_no=None,
                archive_type="PROJECT",
                category_id=12,
                college_id=1,
                department_id=3,
                year=2026,
                responsible_user_id=BUILDER_ID,
                task_item_id=None,
                description=None,
                version_remark=None,
            ),
            file=None,
            meta={},
            form_id=None,
            archive_mode=mode,
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert "请选择表格" in exc.value.message
