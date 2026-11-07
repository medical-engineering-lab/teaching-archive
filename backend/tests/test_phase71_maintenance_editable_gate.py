"""Phase 71：维护档案编辑闸门误判修复（`archive.status` ≠ 登记锁）。

口径（见 `docs/phase71-maintenance-archive-editable-gate.md`）：

- 维护档案 `archived` 是**登记态**（建档即 archived / 到期自动归档也写 archived），
  可编辑性只看 `maintenance_item.status`（draft/finalized 可编辑、cancelled 不可）
  与 `lifecycle_status`（closed 结束维护），**不再读 `archive.status`**；
- 读写豁免判据 = `archive_type=MAINTENANCE` **且** 档案下存在年度记录
  （`archive_entry_service.archive_has_entries`）——手工上传档案（无年度记录）
  保持「已归档不可直接改」；
- 只读原因由**后端下发**（`FormInstanceRead.readonly_reason`），前端只渲染不推断；
- 项目档案链路**零改动**（其 `archived` 是真归档锁，走「申请修改」）。

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），全部用
打桩 session + monkeypatch 验证服务层口径；pytest-asyncio 严格模式，
异步用例逐个 `@pytest.mark.asyncio`。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.form import ArchiveForm, ArchiveFormInstance, ArchiveFormVersion
from app.models.maintenance import MaintenanceItem
from app.schemas.forms import FormInstanceRead
from app.services import archive_entry_service, archive_service, form_service

ENTRY_ID = 771
ARCHIVE_ID = 161
INSTANCE_ID = 197
OWNER_ID = 9
OTHER_ID = 12

# --------------------------------------------------------------------------- #
# 打桩基建（与 test_phase64_maintenance_archive 同款，本文件自包含）
# --------------------------------------------------------------------------- #
class _ExecResult:
    """`session.execute(...)` 的返回值：同时支持 scalar / scalars().first() 用法。"""

    def __init__(self, *, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = list(rows or [])

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalar_one(self) -> Any:
        return self._scalar

    def scalar(self) -> Any:
        return self._scalar

    def scalars(self) -> "_ExecResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeSession:
    """只实现被测代码真正用到的会话方法；队列按 execute 顺序弹出。"""

    def __init__(self, *results: _ExecResult) -> None:
        self.queue = list(results)
        self.get_map: dict[tuple[Any, int], Any] = {}
        self.added: list[Any] = []
        self.flushed = 0

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    async def execute(self, stmt: Any) -> _ExecResult:
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
    college_id: int | None = 1,
    department_id: int | None = 3,
    data_scope: DataScope = DataScope.SELF,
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


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "发展史",
        "archive_no": f"MAINT-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": None,  # 线上实况：46/46 全 NULL，闸门不得依赖它
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _entry(**overrides: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "form_id": 7,
        "form_version_id": 33,
        "user_id": OWNER_ID,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "term": 0,
        "status": "draft",
        "archive_id": ARCHIVE_ID,
        "form_instance_id": INSTANCE_ID,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


def _instance(**overrides: Any) -> ArchiveFormInstance:
    values: dict[str, Any] = {
        "id": INSTANCE_ID,
        "form_id": 7,
        "version_id": 33,
        "archive_id": ARCHIVE_ID,
        "year": 2026,
        "term": 0,
    }
    values.update(overrides)
    return ArchiveFormInstance(**values)


_FORM = ArchiveForm(
    id=7,
    form_no="18-1",
    name="发展史",
    form_type="doc",
    form_frequency="yearly",
    status=1,
)
_VERSION = ArchiveFormVersion(id=33, form_id=7)


# --------------------------------------------------------------------------- #
# 1) 读路径：`_instance_read` 按年度记录状态判可编辑
# --------------------------------------------------------------------------- #
async def _read(monkeypatch: pytest.MonkeyPatch, archive: Archive, *results: _ExecResult) -> FormInstanceRead:
    async def fake_fields(sess: Any, version_id: int) -> list[Any]:
        return []

    monkeypatch.setattr(form_service, "_fields_of", fake_fields)
    session = _FakeSession(*results)
    session.when_get(Archive, ARCHIVE_ID, archive)
    return await form_service._instance_read(  # type: ignore[arg-type]
        session, _instance(), _FORM, _VERSION, None, None
    )


@pytest.mark.asyncio
async def test_read_archived_archive_with_draft_entry_is_editable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """archive.status=archived + item.status=draft → editable=True（线上 101 的场景）。"""
    read = await _read(monkeypatch, _archive(), _ExecResult(), _ExecResult(rows=[_entry()]))
    assert read.editable is True
    assert read.readonly_reason is None


@pytest.mark.asyncio
async def test_read_finalized_entry_stays_editable(monkeypatch: pytest.MonkeyPatch) -> None:
    """finalized 仍可编辑（Phase 68 口径：确认只是状态标记）。"""
    read = await _read(
        monkeypatch, _archive(), _ExecResult(), _ExecResult(rows=[_entry(status="finalized")])
    )
    assert read.editable is True
    assert read.readonly_reason is None


@pytest.mark.asyncio
async def test_read_cancelled_entry_is_readonly_with_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cancelled → 只读，且原因由后端下发。"""
    read = await _read(
        monkeypatch, _archive(), _ExecResult(), _ExecResult(rows=[_entry(status="cancelled")])
    )
    assert read.editable is False
    assert read.readonly_reason == "maintenance_cancelled"


@pytest.mark.asyncio
async def test_read_project_archived_still_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    """PROJECT + archived → 仍锁（真归档锁），不许被维护档案分支带偏。"""
    project = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    read = await _read(monkeypatch, project, _ExecResult())
    assert read.editable is False
    assert read.readonly_reason == "archive_status"


@pytest.mark.asyncio
async def test_read_extra_table_on_series_archive_is_editable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新增表格（未回链年度记录）+ 档案下有年度记录 → 跟随长期档案可编辑。"""
    # 队列：①ArchiveFormData 空 ②entry_for_instance 查不到 ③archive_has_entries 命中
    read = await _read(
        monkeypatch, _archive(), _ExecResult(), _ExecResult(), _ExecResult(scalar=ENTRY_ID)
    )
    assert read.editable is True
    assert read.readonly_reason is None


@pytest.mark.asyncio
async def test_read_manual_upload_archived_still_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    """手工上传（MAINTENANCE 但无年度记录）→ 回落档案状态闸门，保持原行为。"""
    read = await _read(monkeypatch, _archive(), _ExecResult(), _ExecResult())
    assert read.editable is False
    assert read.readonly_reason == "archive_status"


# --------------------------------------------------------------------------- #
# 2) 写路径：`_ensure_archive_instance_editable`
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_write_gate_maintenance_archived_with_entry_passes() -> None:
    """维护档案 + archived + 有年度记录 → 不抛（登记态不是归档锁）。"""
    archive = _archive()
    session = _FakeSession(_ExecResult(scalar=ENTRY_ID))
    session.when_get(Archive, ARCHIVE_ID, archive)
    assert (
        await form_service._ensure_archive_instance_editable(
            session, _principal(), _instance()  # type: ignore[arg-type]
        )
        is None
    )


@pytest.mark.asyncio
async def test_write_gate_maintenance_closed_is_blocked() -> None:
    """lifecycle=closed（结束维护）→ 403。"""
    archive = _archive(lifecycle_status="closed")
    session = _FakeSession()
    session.when_get(Archive, ARCHIVE_ID, archive)
    with pytest.raises(BusinessError) as exc:
        await form_service._ensure_archive_instance_editable(
            session, _principal(), _instance()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)


@pytest.mark.asyncio
async def test_write_gate_maintenance_cancelled_entry_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """年度记录已作废 → 403（豁免归档锁 ≠ 放开作废记录）。"""
    archive = _archive()
    session = _FakeSession(_ExecResult(scalar=ENTRY_ID))
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_pair(sess: Any, instance_id: int, **kwargs: Any) -> tuple[MaintenanceItem, Archive]:
        return _entry(status="cancelled"), archive

    monkeypatch.setattr(archive_entry_service, "entry_for_instance", fake_pair)
    with pytest.raises(BusinessError) as exc:
        await form_service._ensure_archive_instance_editable(
            session, _principal(), _instance()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)
    assert "作废" in str(exc.value.message)


@pytest.mark.asyncio
async def test_write_gate_project_archived_still_blocks_teacher(monkeypatch) -> None:
    """项目档案归档后：教师本人仍只读；本组织管理员才恢复编辑。"""
    archive = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    session = _FakeSession()
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def no_member(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(form_service, "_project_member_row", no_member)
    with pytest.raises(BusinessError) as exc:
        await form_service._ensure_archive_instance_editable(
            session, _principal(), _instance()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)
    assert "当前状态不可修改" in str(exc.value.message)

# --------------------------------------------------------------------------- #
# 3) `ensure_can_edit_archive`（save_draft / 附件 / 新增表格的第 4 道闸门）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_ensure_can_edit_archive_maintenance_with_entry_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    _stub_archive_lookup(monkeypatch, archive)
    session = _FakeSession(_ExecResult(scalar=ENTRY_ID))
    result = await archive_service.ensure_can_edit_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(permissions=("archive:update", "maintenance:self:edit")),
        archive_id=ARCHIVE_ID,
    )
    assert result is archive


@pytest.mark.asyncio
async def test_ensure_can_edit_archive_project_archived_still_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PROJECT + archived → 仍 403（申请修改链路不受影响）。"""
    archive = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    _stub_archive_lookup(monkeypatch, archive)
    session = _FakeSession()
    with pytest.raises(BusinessError) as exc:
        await archive_service.ensure_can_edit_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(permissions=("archive:update",)),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)


def _stub_archive_lookup(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    """`ensure_can_edit_archive` 的前置查询打桩：取档 / 访问上下文 / 编辑权恒真。"""

    async def fake_get(session: Any, archive_id: int, *, include_deleted: bool = False) -> Archive:
        return archive

    async def fake_ctx(session: Any, principal: Principal, archive: Archive) -> Any:
        return SimpleNamespace()

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    monkeypatch.setattr(archive_service, "can_edit", lambda p, c: True)


# --------------------------------------------------------------------------- #
# 4) `_assert_instance_visible`：维护档案按年度记录判读写
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_visible_write_entry_owner_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """维护档案 + 年度记录负责人（for_write）→ 放行。"""
    archive = _archive()
    entry = _entry(user_id=OWNER_ID)
    session = _FakeSession(_ExecResult(rows=[entry]))
    session.when_get(Archive, ARCHIVE_ID, archive)
    # member_user_id 置空 → 走维护档案分支（can_write_entry 判定）
    await form_service._assert_instance_visible(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=OWNER_ID),
        instance=_instance(member_user_id=None),
        for_write=True,
    )


@pytest.mark.asyncio
async def test_visible_write_non_owner_without_override_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非年度记录负责人且无 override → 403。"""
    archive = _archive()
    entry = _entry(user_id=OWNER_ID)
    session = _FakeSession(_ExecResult(rows=[entry]))
    session.when_get(Archive, ARCHIVE_ID, archive)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=OTHER_ID),
            instance=_instance(member_user_id=None),
            for_write=True,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 5) `can_edit_metadata` 同口径修正
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_capabilities_metadata_maintenance_follows_lifecycle() -> None:
    """维护档案 archived + lifecycle=active → **管理员**可编辑元数据；closed → 不可。

    2026-10-17 裁决 B2：`can_edit_metadata` 先过 `_can_edit_metadata`，所以这里的 principal
    必须是**本室管理员**（`data_scope=DEPARTMENT`，同室 dept=3）；默认 SELF 的「本人」
    已不再有元数据编辑权（见下一条断言）。
    """
    principal = _principal(permissions=("archive:update",), data_scope=DataScope.DEPARTMENT)
    ctx = _ctx()

    active = await archive_service._archive_capabilities(
        None, principal=principal, ctx=ctx, archive=_archive()  # type: ignore[arg-type]
    )
    assert active["can_edit_metadata"] is True

    closed = await archive_service._archive_capabilities(
        None,  # type: ignore[arg-type]
        principal=principal,
        ctx=ctx,
        archive=_archive(lifecycle_status="closed"),
    )
    assert closed["can_edit_metadata"] is False

    # B2：「本人」（SELF）哪怕是维护档案负责人，也不再能改元数据
    teacher = _principal(permissions=("archive:update",))
    own = await archive_service._archive_capabilities(
        None, principal=teacher, ctx=ctx, archive=_archive()  # type: ignore[arg-type]
    )
    assert own["can_edit_metadata"] is False


@pytest.mark.asyncio
async def test_capabilities_metadata_project_archived_still_false() -> None:
    """项目档案 archived → 元数据仍不可直接编辑。"""
    principal = _principal(permissions=("archive:update",))
    caps = await archive_service._archive_capabilities(
        _NullSession(),  # type: ignore[arg-type]
        principal=principal,
        ctx=_ctx(),
        archive=_archive(archive_type=str(ArchiveType.PROJECT), project_id=55),
    )
    assert caps["can_edit_metadata"] is False


class _NullSession:
    """Phase 82：`_archive_capabilities` 为项目档案新增「取 OWNER」查询 → 给个不查库的桩。"""

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


def _ctx() -> SimpleNamespace:
    """`ArchiveAccessContext` 最小桩：`can_edit` 走「上传人 = 本人」分支。"""
    return SimpleNamespace(
        status=str(ArchiveStatus.ARCHIVED),
        uploader_id=OWNER_ID,
        responsible_user_id=OWNER_ID,
        grant_level=None,
        college_id=1,
        department_id=3,
    )


# --------------------------------------------------------------------------- #
# 6) 端到端：save_draft 全链路（真实闸门，不 patch `_assert_instance_visible`）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_save_draft_maintenance_archived_draft_entry_saves_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未归档维护档案（Phase 73 §5.1 建档即 draft）：负责人保存生成新 revision。

    （Phase 71 时代本用例用 archived 登记态验证归档锁误判已修；
    Phase 73 起维护档案归档前 status=draft，「archived 仍可保存」口径废止——
    归档后本人保存应 403，见 phase73 §5.2。）
    """
    from app.schemas.forms import DraftSaveRequest

    archive = _archive(status="draft")
    entry = _entry(status="draft")
    instance = _instance(member_user_id=OWNER_ID)

    async def fake_pair(sess: Any, instance_id: int, **kwargs: Any) -> tuple[MaintenanceItem, Archive]:
        return entry, archive

    captured: dict[str, Any] = {}

    async def fake_save(sess: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"revision_no": 5}

    monkeypatch.setattr(archive_entry_service, "entry_for_instance", fake_pair)
    monkeypatch.setattr(archive_entry_service, "save_archive_entry", fake_save)

    async def fake_load(sess: Any, instance_id: int) -> tuple[Any, Any, Any, Any, Any]:
        return instance, _FORM, _VERSION, None, None

    monkeypatch.setattr(form_service, "_load_instance", fake_load)

    async def fake_fields(sess: Any, version_id: int) -> list[Any]:
        return []

    monkeypatch.setattr(form_service, "_fields_of", fake_fields)

    session = _FakeSession(_ExecResult(scalar=ENTRY_ID))  # archive_has_entries 命中
    session.when_get(Archive, ARCHIVE_ID, archive)

    result = await form_service.save_draft(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        instance_id=INSTANCE_ID,
        payload=DraftSaveRequest(content={"summary": "教学活动"}),
    )
    assert result.revision_no == 5
    assert captured["entry_id"] == ENTRY_ID
    # 审核字段不被写入（维护档案不走审核）
    assert archive.review_kind in (None, "SENTINEL")


# --------------------------------------------------------------------------- #
# 7) schema 契约
# --------------------------------------------------------------------------- #
def test_schema_has_readonly_reason_default_none() -> None:
    """`FormInstanceRead.readonly_reason` 存在且默认 None（None = 可编辑）。"""
    field = FormInstanceRead.model_fields["readonly_reason"]
    assert field.default is None
    assert not field.is_required()
