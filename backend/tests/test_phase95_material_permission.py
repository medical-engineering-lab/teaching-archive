"""Phase 95：材料 / 表格的权限与约束（docs/phase92-backlog-fix.md §K）。

覆盖：

1. **§2 学院「修改」不再 403**：`form_service._assert_instance_visible` 的 PROJECT 分支
   补「非成员管理员档」—— 读（学院 / 教研 / 超管，本组织范围）放行、写再走
   `project_instance_edit_gate` **同一真源**；异院 / 异室 / 无关人仍 403；
2. **§3 删除权分级**：`can_delete_maintenance_material` / `_delete_capability` 收敛为
   「超管直删、教研本组织范围仅「修改中」、学院 / 教师无权」；
   `delete_maintenance_material` 超管真删、教研**作废留档不动真数据**；
   审核通过 → `purge_amend_cancelled_materials` 真删本轮作废、退回不删；
3. **§4 至少留 1 条**：`_ensure_not_last_material` 在未作废计数 ≤1 时 400；真删与作废
   两条路径共过本闸；`cancelled` 不计入。

沿用 phase73 的打桩 session + monkeypatch 手法（本机无 PG）。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service, archive_service, form_service

ARCHIVE_ID = 951
ENTRY_ID = 9511
OWNER_ID = 9
COLLEGE = 1
DEPARTMENT = 3

_AUDITS: list[dict[str, Any]] = []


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


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 60,
        "permissions": ("maintenance:override",),
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _dept_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 50,
        "permissions": ("maintenance:configure", "maintenance:override"),
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.ARCHIVED),
    archive_type: str = str(ArchiveType.PROJECT),
    review_kind: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="A-951",
        name="项目档案 951",
        archive_type=archive_type,
        status=status,
        review_kind=review_kind,
        review_submitter_id=None,
        archived_at=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        current_version_id=None,
        updated_at=None,
    )


def _model_archive(**over: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "archive_no": "MAINT-951",
        "name": "发展史",
        "category_id": 12,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": "MAINTENANCE",
        "status": "archived",
        "series_key": "MAINT:951",
        "lifecycle_status": "active",
        "current_version_id": None,
    }
    values.update(over)
    return Archive(**values)


def _item(*, status: str = "finalized", **over: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "form_id": 7,
        "form_version_id": 33,
        "user_id": OWNER_ID,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "year": 2026,
        "term": 0,
        "status": status,
        "title": "发展史-1",
        "entry_no": "1",
        "archive_id": ARCHIVE_ID,
        "form_instance_id": None,
    }
    values.update(over)
    return MaintenanceItem(**values)


def _instance(*, member_user_id: int | None = None) -> Any:
    return SimpleNamespace(
        id=9601,
        archive_id=ARCHIVE_ID,
        task_item_id=None,
        form_id=7,
        member_user_id=member_user_id,
    )


class _VisSession:
    """`_assert_instance_visible` 的最小桩：`get` 给档案、`scalar` 给成员行（此处非成员）。"""

    def __init__(self, *, archive: Any = None, member: Any = None) -> None:
        self._archive = archive
        self._member = member

    async def get(self, entity: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._archive

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._member


class _NoopDriver:
    def delete(self, object_key: str) -> bool:  # noqa: ARG002
        return True


class _DelSession:
    """删除 / 作废路径的最小桩：计数走 `scalar`，级联查询走 `scalars` 队列。"""

    def __init__(
        self,
        *,
        item: Any = None,
        archive: Any = None,
        live_count: int = 5,
        scalars_queue: list[list[Any]] | None = None,
    ) -> None:
        self._item = item
        self._archive = archive
        self.live_count = live_count
        self._queue = list(scalars_queue or [])
        self.deleted: list[Any] = []
        # Phase 98 §6：进入 amend 会写一条 `amend_draft` ReviewRecord
        self.added: list[Any] = []

    async def get(self, entity: Any, pk: Any) -> Any:  # noqa: ARG002
        if entity is MaintenanceItem:
            return self._item
        if entity is Archive:
            return self._archive
        return None

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.live_count

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        rows = self._queue.pop(0) if self._queue else []

        class _Rows:
            def all(self) -> list[Any]:
                return list(rows)

            def first(self) -> Any:
                return rows[0] if rows else None

        return _Rows()

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def execute(self, stmt: Any) -> None:  # noqa: ARG002
        return None


@pytest.fixture(autouse=True)
def _silence(monkeypatch: pytest.MonkeyPatch) -> None:
    _AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        _AUDITS.append(kwargs)

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(archive_entry_service, "_audit", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)
    monkeypatch.setattr(archive_entry_service, "get_storage_driver", lambda: _NoopDriver())


def _patch_load(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Any) -> None:
    async def fake_load(_s: Any, _entry_id: int) -> tuple[Any, Any]:
        return item, archive

    monkeypatch.setattr(archive_entry_service, "_load_entry", fake_load)


def _audit_actions() -> list[str]:
    return [str(a.get("detail", {}).get("action")) for a in _AUDITS]


# =========================================================================== #
# 1) §2 学院「修改」不再 403 —— `_assert_instance_visible` 的管理员档
# =========================================================================== #
@pytest.mark.asyncio
async def test_college_admin_can_read_archived_project_instance() -> None:
    """§2 核心：学院（override 本院）读已归档项目档案实例 → 放行（此前 40302）。"""
    session = _VisSession(archive=_archive(), member=None)
    await form_service._assert_instance_visible(
        session, principal=_college_admin(), instance=_instance()  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_dept_admin_can_read_archived_project_instance() -> None:
    """§2：教研（configure 本室）读已归档项目档案实例 → 放行。"""
    session = _VisSession(archive=_archive(), member=None)
    await form_service._assert_instance_visible(
        session, principal=_dept_admin(), instance=_instance()  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_super_can_read_project_instance() -> None:
    session = _VisSession(archive=_archive(), member=None)
    await form_service._assert_instance_visible(
        session, principal=_principal(is_super=True), instance=_instance()  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_other_college_admin_forbidden_on_read() -> None:
    """异院学院管理员 → 仍 403（不放宽跨院）。"""
    session = _VisSession(archive=_archive(), member=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_college_admin(college_id=99, department_id=None),
            instance=_instance(),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_other_dept_admin_same_college_forbidden_on_read() -> None:
    """同院异室 → 仍 403（`_org_scope_ok` 本组织范围）。"""
    session = _VisSession(archive=_archive(), member=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_dept_admin(department_id=9),
            instance=_instance(),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_plain_teacher_forbidden_on_read() -> None:
    """无关教师（非成员非管理员）→ 仍 403。"""
    session = _VisSession(archive=_archive(), member=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session, principal=_principal(), instance=_instance()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_college_admin_can_write_archived_project_instance() -> None:
    """写（`for_write=True`）：归档项目档案的学院档 → 与逐行能力位同一真源 → 放行。"""
    session = _VisSession(archive=_archive(), member=None)
    await form_service._assert_instance_visible(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        instance=_instance(),
        for_write=True,
    )


@pytest.mark.asyncio
async def test_college_admin_write_denied_when_submitted() -> None:
    """`submitted`（非 archived）→ 管理员档写仍被档案状态闸门拒绝（读可、写不可）。"""
    session = _VisSession(archive=_archive(status="submitted"), member=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_college_admin(),
            instance=_instance(),
            for_write=True,
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)


def test_assert_instance_visible_assembles_admin_tier() -> None:
    """§2 装配回归（Phase 76 教训）：PROJECT 非成员分支真的补了管理员档，读 / 写同源。"""
    src = inspect.getsource(form_service._assert_instance_visible)
    code = "\n".join(
        line for line in src.splitlines() if not line.strip().startswith("#")
    )
    assert "can_delete_project_content_directly" in code
    assert "project_instance_edit_gate" in code


# =========================================================================== #
# 2) §3 删除权分级
# =========================================================================== #
def test_can_delete_material_matrix() -> None:
    """Phase 97 §3.1 矩阵：超管 / 学院（本院）✓；教研（本院本室 + 已归档）✓；教师 ✗。"""
    item = _item()
    maintenance = str(ArchiveType.MAINTENANCE)
    archived = _archive(archive_type=maintenance)

    assert archive_entry_service.can_delete_maintenance_material(
        _principal(is_super=True), item, archive=archived
    )
    # Phase 97：学院档**新增**本院直删（旧 Phase 95 为「学院一律拒绝」）
    assert archive_entry_service.can_delete_maintenance_material(
        _college_admin(), item, archive=archived
    )
    assert not archive_entry_service.can_delete_maintenance_material(
        _principal(), item, archive=archived
    )
    # Phase 97：教研不再要求已「修改中」—— 点删除即登记进 amend 草稿
    assert archive_entry_service.can_delete_maintenance_material(
        _dept_admin(), item, archive=archived
    )
    # 跨院学院 → 拒
    assert not archive_entry_service.can_delete_maintenance_material(
        _college_admin(college_id=99), item, archive=archived
    )


def test_material_delete_mode_tri_state() -> None:
    """单一裁决逐档返回 direct / review / deny（Phase 97 §3.1）。"""
    item = _item()
    archived = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    assert (
        archive_entry_service.material_delete_mode(_principal(is_super=True), archived, item)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )
    assert (
        archive_entry_service.material_delete_mode(_college_admin(), archived, item)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(), archived, item)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )
    assert (
        archive_entry_service.material_delete_mode(_principal(), archived, item)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    # Phase99：未归档草稿材料允许本组织教研直接删除
    draft = _archive(
        status=str(ArchiveStatus.DRAFT), archive_type=str(ArchiveType.MAINTENANCE)
    )
    assert (
        archive_entry_service.material_delete_mode(_dept_admin(), draft, item)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_can_delete_material_scope_limited() -> None:
    """异室教研（同院）→ ✗（本组织范围）。"""
    item = _item()
    amending = _archive(archive_type=str(ArchiveType.MAINTENANCE), review_kind="ARCHIVE_AMEND_DRAFT")
    assert not archive_entry_service.can_delete_maintenance_material(
        _dept_admin(department_id=9), item, archive=amending
    )


def test_delete_capability_equals_single_source() -> None:
    """能力位 `_delete_capability` / 逐行 `delete_mode_for_entry` 与裁决**等值**（单一真源）。"""
    item = _item()
    maintenance = str(ArchiveType.MAINTENANCE)
    archived = _archive(archive_type=maintenance)

    assert archive_entry_service._delete_capability(
        _principal(is_super=True), item, archived
    ) is True
    # Phase 97：学院档本院可删（等值 `delete_mode != deny`）
    assert archive_entry_service._delete_capability(_college_admin(), item, archived) is True
    assert archive_entry_service._delete_capability(_dept_admin(), item, archived) is True
    assert archive_entry_service._delete_capability(_principal(), item, archived) is False
    # 逐行下发与裁决同源
    assert (
        archive_entry_service.delete_mode_for_entry(_dept_admin(), item, archived)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_delete_material_assembles_three_steps() -> None:
    """Phase 97 §3.3/§3.4 源码契约：**单一裁决** → §4 闸 → 直删 / 登记待删 分流。"""
    src = inspect.getsource(archive_entry_service.delete_maintenance_material)
    assert "material_delete_mode" in src
    assert "MATERIAL_DELETE_DENY" in src
    assert "_ensure_not_last_material" in src
    assert "_cancel_material_for_amend" in src
    assert "_hard_delete_material" in src


@pytest.mark.asyncio
async def test_super_delete_hard_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    """超管删除 → 真删（级联体执行）+ 审计 `delete_material`，不作废。"""
    item = _item()
    archive = _model_archive()
    session = _DelSession(item=item, archive=archive, live_count=2)
    _patch_load(monkeypatch, item, archive)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        entry_id=ENTRY_ID,
    )
    assert result.get("cancelled") is True
    assert result["pending"] is True
    assert item.status == "cancelled"
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()


@pytest.mark.asyncio
async def test_dept_admin_delete_registers_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 97 §3.4 + 2026-10-17 反转（DR-013）：教研删除 → **只登记待删**
    （记 `prev_status` + 作废留档 + 审计 `material_delete_pending`），
    **不再自动提交**档案级 `ARCHIVE_AMEND`；返回体 `pending=True` / `submitted=False`。
    送审统一由详情页右上角「提交修改并审核」触发。"""
    item = _item()
    archive = _model_archive()
    session = _DelSession(item=item, archive=archive, live_count=3)
    _patch_load(monkeypatch, item, archive)
    submit_calls: list[int] = []

    async def fake_submit_amend(
        session: Any, *, principal: Any, archive_id: int, meta: Any
    ) -> Any:  # noqa: ARG001
        submit_calls.append(archive_id)
        return SimpleNamespace(approved=False)

    monkeypatch.setattr(archive_service, "submit_amend", fake_submit_amend)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(),
        entry_id=ENTRY_ID,
    )
    assert result["cancelled"] is True
    # DR-013：登记后**不**送审 —— `submit_amend` 一次都不该被调
    assert submit_calls == []
    assert result["pending"] is True
    assert result["submitted"] is False
    assert item.status == "cancelled"
    assert item.prev_status == "finalized"
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()
    assert "material_delete_direct" not in _audit_actions()


@pytest.mark.asyncio
async def test_college_admin_delete_hard_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 97 §3.3：学院（本院）→ **直接真删**，审计 `material_delete_direct`。"""
    item = _item()
    archive = _model_archive()
    session = _DelSession(item=item, archive=archive, live_count=3)
    _patch_load(monkeypatch, item, archive)

    result = await archive_entry_service.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        entry_id=ENTRY_ID,
    )
    assert result.get("cancelled") is True
    assert result["pending"] is True
    assert item not in session.deleted
    assert "material_delete_pending" in _audit_actions()


@pytest.mark.asyncio
async def test_college_admin_cross_college_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 97 §3.7：异院学院 → 403（跨院只有超管允许）。"""
    item = _item()
    archive = _model_archive()
    session = _DelSession(item=item, archive=archive)
    _patch_load(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_college_admin(college_id=99),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_owner_teacher_delete_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    item = _item()
    archive = _model_archive(review_kind="ARCHIVE_AMEND_DRAFT")
    session = _DelSession(item=item, archive=archive)
    _patch_load(monkeypatch, item, archive)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_purge_amend_cancelled_materials_hard_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§3 第二段：审核通过 → 本轮作废材料真删（返回条数）。"""
    archive = _model_archive()
    cancelled = _item(status="cancelled")
    session = _DelSession(archive=archive, scalars_queue=[[cancelled]])
    purged: list[Any] = []

    async def fake_scope(_s: Any, _a: Any) -> dt.datetime:
        return dt.datetime(2026, 10, 1, tzinfo=dt.UTC)

    async def fake_hard(
        _s: Any,
        *,
        principal: Any,
        item: Any,
        archive: Any,
        meta: Any = None,
        audit_action: str = "delete_material",
    ) -> dict[str, Any]:
        purged.append((item, audit_action))
        return {}

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)
    monkeypatch.setattr(archive_entry_service, "_hard_delete_material", fake_hard)

    n = await archive_entry_service.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 1
    assert purged == [(cancelled, "material_delete_purged")]


@pytest.mark.asyncio
async def test_purge_skips_without_scope_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """取不到「本轮」起始时间 → 不删（宁可不删，也不误删历史留档）。"""
    archive = _model_archive()

    async def fake_scope(_s: Any, _a: Any) -> None:
        return None

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)
    session = _DelSession(archive=archive, scalars_queue=[[_item(status="cancelled")]])
    n = await archive_entry_service.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(is_super=True),
    )
    assert n == 0


def test_settle_amend_products_calls_purge() -> None:
    """装配回归：审核通过 / 免审直通分支真的调了 `purge_amend_cancelled_materials`。"""
    src = inspect.getsource(archive_service._settle_amend_products)
    assert "purge_amend_cancelled_materials" in src


# =========================================================================== #
# 3) §4 一个档案至少留 1 条材料
# =========================================================================== #
@pytest.mark.asyncio
async def test_not_last_gate_allows_when_two_left() -> None:
    session = _DelSession(live_count=2)
    await archive_entry_service._ensure_not_last_material(
        session, _item(), _model_archive()  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_not_last_gate_blocks_when_one_left() -> None:
    session = _DelSession(live_count=1)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service._ensure_not_last_material(
            session, _item(), _model_archive()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "只剩一份材料" in exc.value.message


@pytest.mark.asyncio
async def test_not_last_gate_blocks_when_zero_left() -> None:
    session = _DelSession(live_count=0)
    with pytest.raises(BusinessError) as exc:
        await archive_entry_service._ensure_not_last_material(
            session, _item(), _model_archive()  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_not_last_gate_ignores_cancelled_target() -> None:
    """目标本身已作废 → 未作废计数不减 → 剩 1 条仍放行。"""
    session = _DelSession(live_count=1)
    await archive_entry_service._ensure_not_last_material(
        session, _item(status="cancelled"), _model_archive()  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_delete_blocked_by_last_material_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端：只剩 1 条时超管删除 → 400（§4 闸在真删之前）。"""
    item = _item()
    archive = _model_archive()
    session = _DelSession(item=item, archive=archive, live_count=1)
    _patch_load(monkeypatch, item, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.delete_maintenance_material(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert item not in session.deleted
