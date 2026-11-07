"""Phase 65：教师端权限改造回归（口径见 `docs/phase65-teacher-permission-rework.md`）。

只做**授予面**调整 + 能力字段化，不增不删权限码。本机无 PostgreSQL，全部用
纯函数 / 打桩 session 验证，不依赖真实数据库：

- 教师撤 `user:view`（17 → 16），`GET /users/{本人}` 单独放行；
- 「手动上传」派生例外：`archive:create/update/delete/version:create` 与 `archive_category:view` **保留**；
- 两个统一策略函数：`can_manage_own_archive_content` / `can_administer_maintenance`，
  既有 `can_write_entry` / `can_ensure_entry` / `can_reopen_entry` / `can_cancel_entry` 全部收敛到它们；
- 年度记录返回 `can_*` 六件套（**内容类动作一律要求 `draft`**，与 Phase 64 前端口径逐字对齐）；
- `ensure` 响应额外返回档案级 `can_add_entry`（教师端恒 false → 看不到「新增年度」）。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.api.v1.endpoints import users as users_endpoints
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive, ArchiveRevision
from app.models.enums import ArchiveType
from app.models.maintenance import MaintenanceItem
from app.repositories import user_repository
from app.services import archive_entry_service

# 本文件混有同步（纯函数 / 权限矩阵）与异步（打桩 session）用例，而 pytest-asyncio 处于严格模式：
# 异步用例逐个 `@pytest.mark.asyncio`，**不要**用模块级 pytestmark（会把同步用例刷成告警）。

ARCHIVE_ID = 151
ENTRY_ID = 701
INSTANCE_ID = 187
OWNER_ID = 9
ADMIN_ID = 5
UPLOADER_ID = 77
OUTSIDER_ID = 88


# --------------------------------------------------------------------------- #
# 打桩（与 Phase 64 同款：只实现被测代码真正用到的会话方法）
# --------------------------------------------------------------------------- #
class _ExecResult:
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
        self.get_map: dict[tuple[Any, int], Any] = {}

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    async def execute(self, stmt: Any) -> _ExecResult:  # noqa: ARG002
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    def add(self, obj: Any) -> None:  # pragma: no cover - 本文件不落库
        return None

    async def flush(self) -> None:  # pragma: no cover - 本文件不落库
        return None


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
    college_id: int | None = 1,
    department_id: int | None = 3,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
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
        # Phase 73：未归档（draft）——能力位按状态矩阵计算，须配对状态用例
        "status": "draft",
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
        "form_instance_id": INSTANCE_ID,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


def _revision(**overrides: Any) -> ArchiveRevision:
    values: dict[str, Any] = {
        "id": 3301,
        "archive_id": ARCHIVE_ID,
        "maintenance_item_id": ENTRY_ID,
        "revision_no": 2,
        "change_type": "save",
        "content_json": {"a": "1"},
        "attachment_manifest_json": [],
        "created_by": OWNER_ID,
    }
    values.update(overrides)
    return ArchiveRevision(**values)


@pytest.fixture(autouse=True)
def _silence_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    """`user_labels` 走真实仓储会打库，单测里返回空表（姓名一律 None）。"""

    async def fake_labels(session: Any, user_ids: list[int]) -> dict[int, tuple[Any, Any]]:  # noqa: ARG001
        return {}

    monkeypatch.setattr(user_repository, "user_labels", fake_labels)


# --------------------------------------------------------------------------- #
# 1) 权限种子（授予面）
# --------------------------------------------------------------------------- #
def test_teacher_seed_drops_user_view() -> None:
    teacher = set(ROLE_PERMISSIONS["TEACHER"])
    assert "user:view" not in teacher
    assert len(teacher) == 16
    # 权限码本身**不删**（超管仍持有），只调授予面
    assert "user:view" in ALL_PERMISSION_CODES


def test_teacher_keeps_maintenance_and_manual_upload_codes() -> None:
    teacher = set(ROLE_PERMISSIONS["TEACHER"])
    assert {
        "maintenance:self:view",
        "maintenance:self:edit",
        "maintenance:self:submit",
        "archive:view",
        "archive:download",
        "archive:preview",
        "archive:print",
        "archive:version:view",
        "form:view",
        "department:view",
        "notification:view",
    } <= teacher
    # 派生例外：教师「手动上传」链路（含弹窗栏目树）仍在用，必须保留
    assert {
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:version:create",
        "archive_category:view",
    } <= teacher


# --------------------------------------------------------------------------- #
# 2) 「查本人」放行
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_user_detail_allows_self_without_user_view() -> None:
    """教师（无 `user:view`）查本人 → 放行；查他人 → 403。"""
    teacher = _principal(permissions=("maintenance:self:edit",))
    assert await users_endpoints._view_or_self_checker(OWNER_ID, principal=teacher) is teacher

    with pytest.raises(BusinessError) as exc:
        await users_endpoints._view_or_self_checker(OUTSIDER_ID, principal=teacher)
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_user_detail_keeps_user_view_for_others() -> None:
    """持 `user:view` 的管理员 / 超管查他人不受影响。"""
    admin = _principal(user_id=ADMIN_ID, permissions=("user:view",))
    assert await users_endpoints._view_or_self_checker(OUTSIDER_ID, principal=admin) is admin

    superp = _principal(user_id=1, permissions=(), is_super=True)
    assert await users_endpoints._view_or_self_checker(OUTSIDER_ID, principal=superp) is superp


# --------------------------------------------------------------------------- #
# 3) 统一策略函数
# --------------------------------------------------------------------------- #
def test_can_manage_own_archive_content_matrix() -> None:
    can = archive_entry_service.can_manage_own_archive_content
    archive = _archive()
    item = _item()

    assert can(_principal(is_super=True), archive, item) is True
    # 档案负责人（responsible_user_id / uploader_id = 本人）
    assert can(_principal(), archive, item) is True
    # 年度记录负责人（非档案负责人）
    assert can(_principal(user_id=UPLOADER_ID), archive, _item(user_id=UPLOADER_ID)) is True
    # 上传人（非负责人）
    assert (
        can(_principal(user_id=UPLOADER_ID), _archive(uploader_id=UPLOADER_ID), item) is True
    )
    # 没有编辑码的负责人 → 否（路由层同样先卡 self:edit）
    assert can(_principal(permissions=()), archive, item) is False
    # 与档案无关的人（哪怕持 self:edit）→ 否
    assert can(_principal(user_id=OUTSIDER_ID), archive, item) is False
    # Phase 88 §2.3：项目档案**纳入材料链路** —— 超管恒 True（本人维度按所有权 / 材料归属判）
    assert can(_principal(is_super=True), _archive(archive_type=str(ArchiveType.PROJECT))) is True


def test_can_administer_maintenance_matrix() -> None:
    can = archive_entry_service.can_administer_maintenance
    archive = _archive()

    assert can(_principal(is_super=True), archive) is True
    # 教研室管理员：本教研室
    assert can(_principal(user_id=ADMIN_ID, permissions=("maintenance:configure",)), archive) is True
    # 学院管理员：本学院（无 department_id）
    assert (
        can(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:override",), department_id=None),
            archive,
        )
        is True
    )
    # 跨院 → 否
    assert (
        can(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:override",), college_id=2),
            archive,
        )
        is False
    )
    # 同院不同教研室 → 否（层级只降不升）
    assert (
        can(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:configure",), department_id=99),
            archive,
        )
        is False
    )
    # 教师（无 configure / override）→ 否
    assert can(_principal(), archive) is False


def test_can_write_entry_keeps_closed_semantics() -> None:
    """收敛到策略函数后，`closed` 口径与 Phase 64 一致：负责人不可写，超管不受限。"""
    write = archive_entry_service.can_write_entry
    item = _item()

    assert write(_principal(), item, _archive()) is True
    assert write(_principal(), item, _archive(lifecycle_status="closed")) is False
    assert write(_principal(is_super=True), item, _archive(lifecycle_status="closed")) is False
    # 管理员不受 `closed` 限制（与 Phase 64 一致）
    assert (
        write(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:configure",)),
            item,
            _archive(lifecycle_status="closed"),
        )
        is False
    )
    # 无关人员 → 否
    assert write(_principal(user_id=OUTSIDER_ID), item, _archive()) is False


def test_can_ensure_entry_follows_both_dimensions() -> None:
    can = archive_entry_service.can_ensure_entry
    archive = _archive()

    assert can(_principal(is_super=True), archive) is True
    assert can(_principal(), archive) is True  # 负责人 + self:edit
    # 上传人持编辑码 → 可补建
    assert can(_principal(user_id=UPLOADER_ID), _archive(uploader_id=UPLOADER_ID)) is True
    # 只读用户 / 无关人员 → 否（调用方只读返回，不报错）
    assert can(_principal(user_id=OUTSIDER_ID, permissions=("archive:view",)), archive) is False
    assert can(_principal(is_super=True), _archive(archive_type=str(ArchiveType.PROJECT))) is False


def test_reopen_and_cancel_follow_admin_policy() -> None:
    archive = _archive()
    teacher = _principal()
    admin = _principal(user_id=ADMIN_ID, permissions=("maintenance:configure",))
    finalized = _item(status="finalized")

    assert archive_entry_service.can_reopen_entry(teacher, finalized, archive) is False
    assert archive_entry_service.can_reopen_entry(admin, finalized, archive) is True

    # Phase 98 §4.1：作废权**只**随 `material_delete_mode == direct`（超管 / 学院本院）
    assert archive_entry_service.can_cancel_entry(teacher, finalized, archive, "finalized") is False
    assert archive_entry_service.can_cancel_entry(admin, finalized, archive, "finalized") is False
    assert archive_entry_service.can_cancel_entry(teacher, _item(), archive, "draft") is False
    assert (
        archive_entry_service.can_cancel_entry(
            _principal(is_super=True), finalized, archive, "finalized"
        )
        is False
    )


# --------------------------------------------------------------------------- #
# 4) 年度记录能力字段（can_* 六件套）
# --------------------------------------------------------------------------- #
async def _list_entries(principal: Principal, item: MaintenanceItem, *revisions: ArchiveRevision) -> dict:
    """走 `list_archive_entries` 公共路径，按 `execute` 调用顺序喂打桩结果。"""
    session = _FakeSession(
        _ExecResult(rows=[item]),  # 档案下的年度记录
        _ExecResult(rows=[(int(item.id), len(revisions))]),  # 版本计数
        _ExecResult(rows=list(revisions)),  # 最新版本
    )
    session.when_get(Archive, ARCHIVE_ID, _archive())
    rows = await archive_entry_service.list_archive_entries(
        session,  # type: ignore[arg-type]
        principal=principal,
        archive_id=ARCHIVE_ID,
    )
    assert len(rows) == 1
    return rows[0]


@pytest.mark.asyncio
async def test_capabilities_for_draft_owner() -> None:
    row = await _list_entries(_principal(), _item(), _revision())
    assert row["can_edit"] is True
    assert row["can_finalize"] is True
    assert row["can_cancel"] is False
    assert row["can_reopen"] is False
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is True


@pytest.mark.asyncio
async def test_capabilities_for_finalized_owner_can_still_edit() -> None:
    """Phase 68：已确认年度负责人**仍可**继续编辑 / 回退 / 改附件（确认只是状态标记）。

    Phase 72：「确认完成」升级为「提交」，`finalized` **可再次提交**（can_finalize=True，
    不再是旧口径的「终态无须确认 → False」）；「撤销取消」只对 `cancelled` 有意义。
    """
    row = await _list_entries(_principal(), _item(status="finalized"), _revision())
    assert row["can_edit"] is True
    assert row["can_finalize"] is True  # Phase 72：可多次提交
    assert row["can_cancel"] is False
    assert row["can_reopen"] is False
    assert row["can_restore"] is True
    assert row["can_manage_attachments"] is True


@pytest.mark.asyncio
async def test_capabilities_for_finalized_admin_cannot_cancel() -> None:
    """Phase 98 §4.1：`configure`（非 `data_scope=COLLEGE`）在未归档档案上无作废权。"""
    admin = _principal(user_id=ADMIN_ID, permissions=("maintenance:self:edit", "maintenance:configure"))
    row = await _list_entries(admin, _item(status="finalized"), _revision())
    assert row["can_cancel"] is False
    # Phase 68：`finalized` 不是「锁定」，无从「重新开放」→ can_reopen 关（只对 cancelled 开）
    assert row["can_reopen"] is False
    # Phase 73 §5.2：未归档管理员**只读内容**（负责人可改；管理员保留作废 / 删除权）
    assert row["can_edit"] is False
    assert row["can_finalize"] is False
    assert row["can_restore"] is False
    # Phase 149：附件上传的写闸不依赖内容编辑权；教研/学院未归档也可补附件。
    assert row["can_manage_attachments"] is False


@pytest.mark.asyncio
async def test_capabilities_for_draft_admin_can_manage_attachments() -> None:
    """Phase 149：草稿材料的附件，教研管理员可上传；内容编辑仍只归负责人。"""
    admin = _principal(
        user_id=ADMIN_ID, permissions=("maintenance:configure",)
    )
    row = await _list_entries(admin, _item(status="draft"), _revision())
    assert row["can_edit"] is False
    assert row["can_manage_attachments"] is False


@pytest.mark.asyncio
async def test_capabilities_without_revision_block_finalize_and_restore() -> None:
    """0 条内容版本：确认 / 回退都不可用（服务端也会 400「该材料还没有内容，请先填报并保存」）。"""
    session = _FakeSession(
        _ExecResult(rows=[_item()]),
        _ExecResult(rows=[]),
        _ExecResult(rows=[]),
    )
    session.when_get(Archive, ARCHIVE_ID, _archive())
    rows = await archive_entry_service.list_archive_entries(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    assert rows[0]["can_edit"] is True
    assert rows[0]["can_finalize"] is False
    assert rows[0]["can_restore"] is False
    assert rows[0]["can_manage_attachments"] is True


@pytest.mark.asyncio
async def test_capabilities_for_cancelled_admin_can_reopen_only() -> None:
    admin = _principal(user_id=ADMIN_ID, permissions=("maintenance:self:edit", "maintenance:configure"))
    row = await _list_entries(admin, _item(status="cancelled"), _revision())
    assert row["can_cancel"] is False
    assert row["can_reopen"] is True
    assert row["can_edit"] is False
