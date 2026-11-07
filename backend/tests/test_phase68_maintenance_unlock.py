"""Phase 68：维护档案「去掉锁定 + 年度附件统一」回归。

口径（见 `docs/phase68-maintenance-unlock-and-entry-attachments.md`）：

```
状态机   draft（填写中） / finalized（已确认） / cancelled（已作废）    ← 没有 locked
         draft → finalized；finalized → draft（再次编辑自动回退）；任意非取消 → cancelled
         cancelled → draft（管理员撤销取消）
         截止日期只影响「正常 / 即将到期 / 已逾期」的显示，不控制可编辑性
附件     在线表格 → 实例数据；普通文件 → 年度附件（archive_form_attachment
         .maintenance_item_id，不再要求 form_instance_id）；系统 PDF → archive_version
```

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），因此全部用
**打桩 session + monkeypatch** 验证服务层口径，不依赖真实数据库。

真机验收（需要 PostgreSQL）见文档 §10，本文件不含 DB 集成用例。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveType
from app.models.maintenance import MAINTENANCE_ITEM_STATUSES, MaintenanceItem
from app.repositories import audit_repository
from app.services import archive_entry_service
from app.services import maintenance_chain_service

# 本文件同时含同步（纯函数 / 源码口径）与异步（打桩 session）用例，而 pytest-asyncio
# 处于严格模式：异步用例逐个 `@pytest.mark.asyncio`，不用模块级 pytestmark。

ENTRY_ID = 6801
ARCHIVE_ID = 1650
INSTANCE_ID = 1687
OWNER_ID = 9
ADMIN_ID = 5


# --------------------------------------------------------------------------- #
# 打桩
# --------------------------------------------------------------------------- #
class _ExecResult:
    """`session.execute(...)` 的返回值：同时支持 scalar / scalars().all() 用法。"""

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
    def __init__(self, *results: _ExecResult) -> None:
        self.queue = list(results)
        self.added: list[Any] = []
        self.flushed = 0
        self.stmts: list[Any] = []
        self._next_id = 68000

    async def execute(self, stmt: Any) -> _ExecResult:
        self.stmts.append(stmt)
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def scalar(self, _stmt: Any) -> Any:
        # Phase 116 A1：材料链扩展白名单改为读全局配置（`upload.allowed_extensions`）。
        # 本替身不模拟配置行 → 返回 None 走种子默认；用例传的 `.pdf` / `.docx` 都在其中。
        return None

    def sql_texts(self) -> list[str]:
        return [str(stmt.compile(dialect=postgresql.dialect())).lower() for stmt in self.stmts]

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            self._next_id += 1
            obj.id = self._next_id

    async def flush(self) -> None:
        self.flushed += 1


class _FakeRevision:
    """`record_entry_revision` 的返回值替身。"""

    def __init__(self, *, revision_id: int = 68001, revision_no: int = 3) -> None:
        self.id = revision_id
        self.revision_no = revision_no
        self.pdf_version_id = 68901


class _FakeDriver:
    """StorageDriver 替身：只记录写入，不落盘。"""

    def __init__(self) -> None:
        self.put: list[tuple[Any, str]] = []

    def put_stream(self, path: Any, object_key: str) -> str:  # noqa: D102
        self.put.append((path, object_key))
        return object_key


# --------------------------------------------------------------------------- #
# 领域对象
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(permissions),
        is_super=is_super,
    )


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教学活动",
        "archive_no": f"MAINT-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": "archived",
        "series_key": "MAINT:college=1:department=3:owner=9:category=12:form=7",
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _item(**overrides: Any) -> MaintenanceItem:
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
        "form_instance_id": None,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


@pytest.fixture(autouse=True)
def _silence_audit_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """审计与实时信号在单测里只做登记，不落库、不推送。"""

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)


def _patch_load(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Any) -> None:
    async def fake_load(session: Any, entry_id: int) -> tuple[Any, Any]:
        return item, archive

    monkeypatch.setattr(archive_entry_service, "_load_entry", fake_load)


# --------------------------------------------------------------------------- #
# 1) 状态机：没有 locked
# --------------------------------------------------------------------------- #
def test_locked_status_constant_is_gone() -> None:
    """维护档案不再有 `locked`：常量、状态集合、可编辑集合都不该出现它。"""
    assert not hasattr(archive_entry_service, "STATUS_LOCKED")
    assert "locked" not in MAINTENANCE_ITEM_STATUSES
    assert set(MAINTENANCE_ITEM_STATUSES) == {"draft", "finalized", "cancelled"}
    assert archive_entry_service._EDITABLE == ("draft", "finalized")


def test_locked_rows_read_as_finalized() -> None:
    """存量 `locked` 读时归一为 `finalized`（写库归一由 0052 负责）。"""
    assert archive_entry_service.normalize_status("locked") == "finalized"
    assert archive_entry_service.entry_status(_item(status="locked")) == "finalized"


@pytest.mark.parametrize(
    ("status", "editable"),
    [("draft", True), ("finalized", True), ("locked", True), ("cancelled", False)],
)
def test_editable_statuses(status: str, editable: bool) -> None:
    """`draft` / `finalized` 可编辑（确认只是状态标记）；`cancelled` 不可编辑。

    `locked` 是历史值，读时归一为 `finalized` → 同样可编辑（逾期 / 已确认都不锁）。
    """
    assert archive_entry_service.can_edit_entry(_item(status=status)) is editable


# --------------------------------------------------------------------------- #
# 2) 保存 / 确认 / 撤销取消
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_saving_finalized_entry_falls_back_to_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    """已确认年度再次保存：内容照写、**状态自动回退 draft**、并新增一条 revision。

    这是「确认只是状态标记，教师随时可以继续编辑」的核心保证。
    """
    item = _item(status="finalized")
    archive = _archive(status="draft")  # Phase 73：未归档才能由本人保存
    _patch_load(monkeypatch, item, archive)
    seen: dict[str, Any] = {}

    async def fake_write(session: Any, *, principal: Any, item: Any, content: Any) -> None:
        seen["content"] = content

    async def fake_record(session: Any, **kwargs: Any) -> _FakeRevision:
        seen["change_type"] = kwargs.get("change_type")
        return _FakeRevision(revision_no=4)

    monkeypatch.setattr(archive_entry_service, "_write_entry_data", fake_write)
    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.save_archive_entry(
        _FakeSession(), principal=_principal(), entry_id=ENTRY_ID, content={"rows": [{"a": 2}]}
    )
    # 状态回退
    assert item.status == "draft"
    assert result["status"] == "draft"
    # 内容照写 + 新增版本（不是覆盖）
    assert seen["content"] == {"rows": [{"a": 2}]}
    assert seen["change_type"] == archive_entry_service.CHANGE_SAVE
    assert result["revision_no"] == 4


@pytest.mark.asyncio
async def test_saving_cancelled_entry_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """已作废年度不可编辑 —— 提示去找管理员撤销取消（而不是「重新开放」）。"""
    _patch_load(monkeypatch, _item(status="cancelled"), _archive())
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.save_archive_entry(
            _FakeSession(), principal=_principal(), entry_id=ENTRY_ID, content={}
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert "撤销取消" in str(exc.value)


@pytest.mark.asyncio
async def test_reopen_is_only_uncancel(monkeypatch: pytest.MonkeyPatch) -> None:
    """`reopen` 语义收敛为「撤销取消」：`finalized` 拒绝，`cancelled → draft`。"""
    admin = _principal(user_id=ADMIN_ID, permissions=("maintenance:override",))

    # 1) finalized 无需（也不能）撤销取消
    finalized = _item(status="finalized")
    _patch_load(monkeypatch, finalized, _archive())
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.reopen_archive_entry(
            _FakeSession(), principal=admin, entry_id=ENTRY_ID
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert "无需撤销取消" in str(exc.value)

    # 2) cancelled → draft
    cancelled = _item(status="cancelled")
    _patch_load(monkeypatch, cancelled, _archive())
    await archive_entry_service.reopen_archive_entry(
        _FakeSession(), principal=admin, entry_id=ENTRY_ID
    )
    assert cancelled.status == "draft"
    assert cancelled.submitted_at is None


@pytest.mark.asyncio
async def test_reopen_requires_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    """负责人不能自行撤销取消（否则等于自己给自己解锁）。"""
    _patch_load(monkeypatch, _item(status="cancelled"), _archive())
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.reopen_archive_entry(
            _FakeSession(), principal=_principal(), entry_id=ENTRY_ID
        )
    assert exc.value.code == ErrorCode.PERMISSION_DENIED


# --------------------------------------------------------------------------- #
# 3) 年度附件：不再依赖 form_instance_id
# --------------------------------------------------------------------------- #










def test_attachment_scope_anchors_on_entry() -> None:
    """附件定位以**年度记录**为主键锚点。

    ⚠️ 不能退化成 `instance_id == item.form_instance_id`：`form_instance_id` 为 None 时
    会渲染成 `instance_id IS NULL`，把别的仅附件型年度的附件也捞进来。
    """
    conds = archive_entry_service._attachment_scope_conditions(_item(form_instance_id=None))
    assert len(conds) == 1
    sql = str(conds[0].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "maintenance_item_id" in sql
    assert str(ENTRY_ID) in sql

    # 有实例时**兼容**实例维度（存量按实例定位的附件照样能捞到）
    conds2 = archive_entry_service._attachment_scope_conditions(_item(form_instance_id=INSTANCE_ID))
    assert len(conds2) == 2


def test_attachment_manifest_always_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_build_attachment_manifest` 不再对「无实例」提前返回空清单。"""
    session = _FakeSession(_ExecResult(rows=[]))

    async def run() -> list[dict[str, Any]]:
        return await archive_entry_service._build_attachment_manifest(
            session, item=_item(form_instance_id=None)
        )

    import asyncio

    assert asyncio.run(run()) == []
    assert session.stmts, "无实例年度也必须查一次附件（否则清单快照永远为空）"


# --------------------------------------------------------------------------- #
# 4) 截止日期：只提醒，不控制可编辑性
# --------------------------------------------------------------------------- #
def test_no_deadline_assertion_left() -> None:
    """`_assert_within_deadline`（截止后禁止编辑）已从维护链路移除。"""
    assert not hasattr(maintenance_chain_service, "_assert_within_deadline")


def test_override_actions_only_extend() -> None:
    """管理端三件套只剩「延期」：`makeup`（补交）/ `reopen`（重新开放）已废。"""
    assert maintenance_chain_service._OVERRIDE_ACTIONS == ("extend",)
    assert set(maintenance_chain_service._OVERRIDE_LABELS) == {"extend"}
    body = _function_body(maintenance_chain_service, "override_item")
    assert '"locked"' not in body
    assert "late_allowed = True" not in body  # 不再写这个存量空操作字段


def test_auto_archive_due_does_not_lock() -> None:
    """到期任务保留**自动建档**，不把材料置 `locked`；Phase 72 升级为**自动提交**。"""
    body = _function_body(maintenance_chain_service, "auto_archive_due")
    # Phase 37 修的真 bug：仅附件 / 从未填报的维护项靠它建档，不能删
    assert "_create_plain_archive_for_item(" in body
    assert "_create_archive_for_item(" in body
    # Phase 68：不锁（Phase 72 仍沿用）
    assert 'item.status = "locked"' not in body
    # Phase 72：自动提交走 submit 服务（by='auto'），不直接落 revision
    assert "submit_archive_entry(" in body
    assert '"auto"' in body
    assert "record_entry_revision(" not in body


def _function_body(module: Any, name: str) -> str:
    """取函数源码体（与 `test_project_assignment_fix.py` 同款的口径守卫）。"""
    import inspect

    return inspect.getsource(getattr(module, name))


# --------------------------------------------------------------------------- #
# 5) 归档文件：维护档案不生成手工版本
# --------------------------------------------------------------------------- #
def test_maintenance_series_rejects_manual_version() -> None:
    """维护档案下 `archive_version` 只由系统 PDF 生成 —— 手工上传一律 400。"""
    from app.services import archive_service

    body = _function_body(archive_service, "create_version")
    assert "_is_maintenance_series(archive)" in body
    # 守卫必须在写库之前（守卫在前、落库在后）
    guard = body.find("_is_maintenance_series(archive)")
    write = body.find("archive_file_repository")
    assert guard >= 0 and write > guard


def test_deadline_does_not_block_editing() -> None:
    """逾期年度依然可编辑 —— 截止时间不参与 `can_edit_entry` 判定。"""
    overdue = _item(status="finalized", deadline=dt.date(2020, 1, 1))
    assert archive_entry_service.can_edit_entry(overdue) is True
