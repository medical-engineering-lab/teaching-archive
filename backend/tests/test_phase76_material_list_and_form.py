"""Phase 76：材料清单（页签显隐）+ 配置表自动带入 + 主操作能力位。

口径见 `docs/phase76-material-list-and-config-form.md`（v2）：

- **§2.1 `can_attempt_submit_maintenance`**：新增并**真装配**的档案级能力位 ——
  只看状态 + 身份（未归档 + 本人/管理员），**不设截止、不做三布尔前置**；
  取代 Phase 75 那个**从未装配**的 `can_submit_maintenance`（`ArchiveDetail` 上已不留该位）。
  本文件用「装配回归」用例把 P75 的坑堵死：**不能只断言服务函数，必须断言返回体里真有这个 key**。
- **§2.3 `has_form`**：该档案**是否「有表」**（决定「材料清单」页签显隐）。
  维护档案以 `series_key` 的 `:form=N` 为**唯一**真源：`:form=N`(N>0) → 有表、`:form=0` → 无表、
  无 `:form=` 段 → 无表。**Phase 92 §F.C 已撤**「无 `:form=` 段 + 已有材料 → 有表」的兜底
  （该形态 = 手动上传建出的维护档案，经 §F.B 软删归零 + §F.A 关建档入口后成死路径）；
  函数随之由 async 改回**同步纯函数**。PROJECT 的 `batch_has_form`（§3.3 学院下发批次）**保留**。
- ~~**§2.4 `form_id` 缺省 → 无配置表即 400**~~ —— **Phase 92 §7 再反转 Phase 88 §2.1**：
  「+ 新增材料」入口（`POST /archives/{id}/entries`）只建**表绑型**材料，无配置表 →
  **400「该档案未配置表格」**；仅附件档案的「上传文件」走
  `POST /archives/{id}/entries/upload`（`upload_archive_entry_with_file`），不经本入口。

本机无 PostgreSQL，全部打桩；pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.schemas.archives import ArchiveDetail
from app.services import archive_entry_service as aes
from app.services import archive_service, form_service
from app.services.archive_service import ArchiveAccessContext

ARCHIVE_ID = 161
ENTRY_ID = 771
OWNER_ID = 9
OTHER_ID = 12
ADMIN_ID = 5
REVIEWER_ID = 41

SELF_EDIT = ("maintenance:self:edit",)
CONFIGURE = ("maintenance:configure",)


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
class _FakeSession:
    """`_archive_capabilities` 只经 `can_add_entry` → `max_item_deadline` 用 session。"""

    def __init__(self, *, deadline: dt.date | None = None) -> None:
        self.deadline = deadline

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.deadline

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库")


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = SELF_EDIT,
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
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
        "status": str(ArchiveStatus.DRAFT),
        "series_key": None,
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _ctx(archive: Archive) -> ArchiveAccessContext:
    return ArchiveAccessContext(
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        uploader_id=int(archive.uploader_id),
        responsible_user_id=int(archive.responsible_user_id),
        status=str(getattr(archive.status, "value", archive.status)),
    )


async def _caps(
    principal: Principal, archive: Archive, *, session: Any | None = None
) -> dict[str, bool]:
    return await archive_service._archive_capabilities(
        session or _FakeSession(),  # type: ignore[arg-type]
        principal=principal,
        ctx=_ctx(archive),
        archive=archive,
    )


@pytest.fixture(autouse=True)
def _no_real_reviewer_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_reviewers(session: Any, archive: Any) -> list[int]:  # noqa: ARG001
        return [REVIEWER_ID]

    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)


@pytest.fixture(autouse=True)
def _stub_entry_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 77 §2.1：`add_archive_entry` 会兜底学年结束日 → 打桩取值，避免查库。"""

    async def fake_resolve(session: Any, year: int, term: int) -> dt.date:  # noqa: ARG001
        return dt.date(2027, 8, 31)

    monkeypatch.setattr(
        "app.services.maintenance_chain_service.resolve_deadline", fake_resolve
    )


# --------------------------------------------------------------------------- #
# 1) Schema 契约：新位在、旧位彻底不在
# --------------------------------------------------------------------------- #
def test_detail_schema_declares_new_capability_and_has_form() -> None:
    assert "can_attempt_submit_maintenance" in ArchiveDetail.model_fields
    assert "has_form" in ArchiveDetail.model_fields


def test_detail_schema_does_not_carry_legacy_field() -> None:
    """P75 的 `can_submit_maintenance` **从未装配、零消费方** → 本轮彻底移除。"""
    assert "can_submit_maintenance" not in ArchiveDetail.model_fields


# --------------------------------------------------------------------------- #
# 2) has_form（§2.3；Phase 92 §F.C：撤「无 :form= 段 + 已有材料」兜底 → 改回同步纯函数）
# --------------------------------------------------------------------------- #
def test_has_form_true_when_series_key_carries_form() -> None:
    archive = _archive(series_key="MAINT:12:form=88")
    assert archive_service._archive_has_form(archive, has_online_form=False) is True


def test_has_form_false_when_series_key_has_no_form() -> None:
    assert (
        archive_service._archive_has_form(_archive(series_key="MAINT:12"), has_online_form=False)
        is False
    )


def test_has_form_false_when_series_key_is_none() -> None:
    """Phase 92 §F.C：无 `:form=` 段（含 `series_key` 为空）→ 无表，**不再**回退「已有材料」。

    该形态 = 手动上传建出的维护档案（`series_key IS NULL`）；§F.B 软删归零 + §F.A 关建档入口
    后已成死路径 —— 这正是删除兜底的依据（生产库实测该集合 = 0）。
    """
    assert (
        archive_service._archive_has_form(_archive(series_key=None), has_online_form=False)
        is False
    )


def test_has_form_false_for_attachment_only_form_zero() -> None:
    """`:form=0` = 仅附件型档案 → 无表（显式配置，**恒不**回退）。"""
    assert (
        archive_service._archive_has_form(
            _archive(series_key="MAINT:12:form=0"), has_online_form=True
        )
        is False
    )


def test_has_form_ignores_online_instance_for_maintenance() -> None:
    """**关键**：维护档案**不**按「已有在线表格实例」判 —— 否则仅附件型档案会自锁。"""
    archive = _archive(series_key="MAINT:12:form=0")
    assert archive_service._archive_has_form(archive, has_online_form=True) is False


def test_has_form_for_project_follows_online_form() -> None:
    """项目档案恒按 `has_online_form`（不查材料 —— 保护仅附件型「上传即建材料」通道）。"""
    project = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55, series_key=None)
    assert archive_service._archive_has_form(project, has_online_form=True) is True
    assert archive_service._archive_has_form(project, has_online_form=False) is False


def test_has_form_for_project_keeps_batch_form_fallback() -> None:
    """✅ **保留** §3.3「学院下发批次」修复：项目档案无在线实例、但批次里有表 → 仍算「有表」。

    Phase 92 §F.C **只**撤维护档案侧的「已有材料」兜底，**不动** PROJECT 的 `batch_has_form`
    （它由 `task_batch.form_ids` 决定，与 `series_key` / §F.B 前置无关）。本用例是防回归钉子。
    """
    project = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55, series_key=None)
    assert (
        archive_service._archive_has_form(project, has_online_form=False, batch_has_form=True)
        is True
    )


# --------------------------------------------------------------------------- #
# 3) 装配回归（§2.1）—— 返回体里**真有**这个 key
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_caps_assembly_contains_new_key_and_not_old() -> None:
    """**堵 P75 的 mock 掩盖坑**：断言 `_archive_capabilities` 输出里真的含新位、不含旧位。"""
    caps = await _caps(
        _principal(user_id=OWNER_ID, permissions=SELF_EDIT),
        _archive(series_key="MAINT:12:form=88"),
    )
    assert "can_attempt_submit_maintenance" in caps
    assert "can_submit_maintenance" not in caps
    # 既有五位仍齐（本轮不动）
    for name in (
        "can_edit_metadata",
        "can_submit_project",
        "can_manage_archive",
        "can_review_archive",
        "can_add_entry",
    ):
        assert name in caps


@pytest.mark.asyncio
async def test_can_attempt_true_for_owner_draft_without_deadline_gate() -> None:
    """过截止也照样给「提交」（与 `can_add_entry` 的关键差异）。"""
    past = dt.date.today() - dt.timedelta(days=30)
    caps = await _caps(
        _principal(user_id=OWNER_ID, permissions=SELF_EDIT),
        _archive(series_key="MAINT:12:form=88"),
        session=_FakeSession(deadline=past),
    )
    assert caps["can_attempt_submit_maintenance"] is True


@pytest.mark.asyncio
async def test_can_attempt_false_for_non_owner_admin() -> None:
    caps = await _caps(
        _principal(user_id=ADMIN_ID, permissions=CONFIGURE, data_scope=DataScope.COLLEGE),
        _archive(series_key="MAINT:12:form=88"),
    )
    assert caps["can_attempt_submit_maintenance"] is False


@pytest.mark.asyncio
async def test_can_attempt_false_when_archived_or_closed() -> None:
    owner = _principal(user_id=OWNER_ID, permissions=SELF_EDIT)
    archived = await _caps(owner, _archive(status=str(ArchiveStatus.ARCHIVED)))
    closed = await _caps(owner, _archive(lifecycle_status="closed"))
    assert archived["can_attempt_submit_maintenance"] is False
    assert closed["can_attempt_submit_maintenance"] is False


@pytest.mark.asyncio
async def test_can_attempt_false_for_non_owner_and_project() -> None:
    other = await _caps(_principal(user_id=OTHER_ID, permissions=SELF_EDIT), _archive())
    project = await _caps(
        _principal(user_id=OWNER_ID, permissions=SELF_EDIT),
        _archive(archive_type=str(ArchiveType.PROJECT), project_id=55),
    )
    assert other["can_attempt_submit_maintenance"] is False
    assert project["can_attempt_submit_maintenance"] is False


# --------------------------------------------------------------------------- #
# 4) add_archive_entry：form_id 缺省取配置表（§2.4）
# --------------------------------------------------------------------------- #
def _stub_load(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    async def fake_load(session: Any, archive_id: int) -> Archive:  # noqa: ARG001
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


def _stub_tail(monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any]) -> None:
    async def fake_version(session: Any, form_id: int) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=form_id * 100)

    async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        captured.update(kwargs)
        return SimpleNamespace(id=ENTRY_ID)

    async def fake_detail(session: Any, *, principal: Any, entry_id: int) -> dict[str, Any]:  # noqa: ARG001
        return {"id": entry_id}

    async def fake_emit(session: Any, archive_id: int, event: str) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(form_service, "_active_version", fake_version)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "_emit", fake_emit)


@pytest.mark.asyncio
async def test_add_entry_defaults_form_id_from_config_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(series_key="MAINT:12:form=88")
    _stub_load(monkeypatch, archive)
    captured: dict[str, Any] = {}
    _stub_tail(monkeypatch, captured)

    await aes.add_archive_entry(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        title="材料 A",
    )
    assert captured["form_id"] == 88
    assert captured["form_version_id"] == 8800
    # Phase 77 §2.1：不传 deadline → 后端兜底学年结束日（此处为打桩值）
    assert captured["deadline"] == dt.date(2027, 8, 31)


@pytest.mark.asyncio
async def test_add_entry_explicit_form_id_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(series_key="MAINT:12:form=88")
    _stub_load(monkeypatch, archive)
    captured: dict[str, Any] = {}
    _stub_tail(monkeypatch, captured)

    await aes.add_archive_entry(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        form_id=7,
    )
    assert captured["form_id"] == 7


@pytest.mark.asyncio
async def test_add_entry_rejects_when_no_config_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 92 §7 再反转 Phase 88 §2.1**：无配置表 → **400**「该档案未配置表格」。

    「+ 新增材料」入口只建**表绑型**材料（明确文案、不静默落空材料）；
    仅附件档案的「上传文件」走 `POST /archives/{id}/entries/upload`
    （`upload_archive_entry_with_file` 建 `form_id IS NULL` 材料），不经本入口。
    """
    archive = _archive(series_key="MAINT:12:form=0")
    _stub_load(monkeypatch, archive)

    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            _FakeSession(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "未配置表格" in exc.value.message


# --------------------------------------------------------------------------- #
# 5) 导出契约：旧服务函数保留（`submit_maintenance_archive` 仍在用）
# --------------------------------------------------------------------------- #
def test_can_submit_maintenance_still_exported() -> None:
    assert "can_submit_maintenance" in aes.__all__
