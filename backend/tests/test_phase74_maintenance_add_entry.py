"""Phase 74 §3.1 / §3.2：维护档案「新增材料」权限 + 截止日期口径。

口径（见 `docs/phase74-maintenance-detail-rework.md`）：

- `max_item_deadline(session, archive_id)`：档案下全部材料的**最晚**截止日期，
  既是 `ArchiveDetail.deadline` 的唯一口径，也是 `can_add_entry`「未过截止」闸门的输入
  —— **两处同源**，避免两套判定漂移；
- `can_add_entry(session, principal, archive)`：**唯一真源**，
  能力位（`ensure_archive_entry_for_archive` 返回体）与服务层校验（`add_archive_entry`）
  都调它 —— 只改一处会出现「按钮能点但 403」；
- 判据（**Phase 88 §2.3 起**）：既非维护档案也非项目档案 → False；
  **项目档案** → 未归档 / 未作废 + 维护未结束 + 管理员（本范围）或**项目成员**（`archive_member`）→ True
  （不再是 400；「材料清单 → 上传文件」走的就是这条路）；
  维护档案 → 管理员（`maintenance:configure|override` 本范围 / 超管）→ True；
  负责人本人 且 `status=draft` 且 `lifecycle_status=active` 且 未过截止（无截止视为未过）→ True；
  其余 → False。

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），全部用
打桩 session + monkeypatch 验证服务层口径；pytest-asyncio 严格模式。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes

ARCHIVE_ID = 161
ENTRY_ID = 771
OWNER_ID = 9
OTHER_ID = 12

SELF_EDIT = ("maintenance:self:edit",)


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
class _FakeSession:
    """`can_add_entry` 只经 `max_item_deadline` 用 session —— 只需实现 `scalar`。"""

    def __init__(self, *, deadline: dt.date | None = None) -> None:
        self.deadline = deadline
        self.scalar_calls = 0

    async def scalar(self, stmt: Any) -> Any:
        self.scalar_calls += 1
        return self.deadline


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = SELF_EDIT,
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
    """与 test_phase71_maintenance_editable_gate 同款最小维护档案。"""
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


# --------------------------------------------------------------------------- #
# 1) max_item_deadline
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_max_item_deadline_none_when_no_rows() -> None:
    """无材料 / 全空 → None。"""
    assert await aes.max_item_deadline(_FakeSession(deadline=None), ARCHIVE_ID) is None


@pytest.mark.asyncio
async def test_max_item_deadline_returns_date() -> None:
    """有截止 → 原样返回该日期。"""
    d = dt.date(2026, 12, 31)
    assert await aes.max_item_deadline(_FakeSession(deadline=d), ARCHIVE_ID) == d


@pytest.mark.asyncio
async def test_max_item_deadline_coerces_non_date_to_none() -> None:
    """驱动层若不慎返回非日期（如字符串）→ 兜底 None，不抛。"""
    assert await aes.max_item_deadline(_FakeSession(deadline="2026-12-31"), ARCHIVE_ID) is None


# --------------------------------------------------------------------------- #
# 2) can_add_entry —— 管理维度恒真
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_super_can_add() -> None:
    p = _principal(is_super=True, permissions=())
    assert await aes.can_add_entry(_FakeSession(), p, _archive()) is True


@pytest.mark.asyncio
async def test_configure_in_scope_can_add() -> None:
    """`maintenance:configure` + 本教研室 + 未归档 → True（Phase 98 §3.1：状态闸先于管理员）。"""
    p = _principal(permissions=("maintenance:configure",), department_id=3)
    assert await aes.can_add_entry(_FakeSession(), p, _archive(status="draft")) is True


@pytest.mark.asyncio
async def test_configure_in_scope_archived_allowed() -> None:
    """Phase 126 §1.1：已归档 → **管理员可以**新增材料（部分取代 Phase 98 §3.1）。

    Phase 98 §3.1 的「已归档不得被管理员绕过」自 Phase 126 起**只对 `void` 与其余非草稿态
    成立**；`archived` 是**新增的放行档**（2026-10-16 用户裁决，见 DR-007）。
    """
    p = _principal(permissions=("maintenance:configure",), department_id=3)
    assert await aes.can_add_entry(_FakeSession(), p, _archive(status="archived")) is True


@pytest.mark.asyncio
async def test_override_out_of_scope_denied() -> None:
    """`maintenance:override` 但不在本学院、且非负责人 → False（层级只降不升）。"""
    p = _principal(
        permissions=("maintenance:override",), user_id=OTHER_ID, college_id=99
    )
    assert await aes.can_add_entry(_FakeSession(), p, _archive(status="draft")) is False


# --------------------------------------------------------------------------- #
# 3) can_add_entry —— 本人维度（Phase 74 新放开）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_owner_draft_active_no_deadline_can_add() -> None:
    """负责人本人 + draft + active + 无截止 → True（无截止视为未过）。"""
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(deadline=None), p, _archive()) is True


@pytest.mark.asyncio
async def test_owner_draft_active_future_deadline_can_add() -> None:
    future = dt.date.today() + dt.timedelta(days=5)
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(deadline=future), p, _archive()) is True


@pytest.mark.asyncio
async def test_owner_draft_active_deadline_today_can_add() -> None:
    """截止当天仍可新增（边界：`deadline >= today`）。"""
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(deadline=dt.date.today()), p, _archive()) is True


@pytest.mark.asyncio
async def test_owner_past_deadline_denied() -> None:
    """过了截止 → 负责人本人也不能新增。"""
    past = dt.date.today() - dt.timedelta(days=1)
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(deadline=past), p, _archive()) is False


@pytest.mark.asyncio
async def test_owner_archived_denied() -> None:
    """档案已归档（status≠draft）→ False。"""
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(), p, _archive(status="archived")) is False


@pytest.mark.asyncio
async def test_owner_lifecycle_closed_denied() -> None:
    """结束维护（lifecycle=closed）→ False。"""
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    assert (
        await aes.can_add_entry(_FakeSession(), p, _archive(lifecycle_status="closed")) is False
    )


@pytest.mark.asyncio
async def test_non_owner_teacher_denied() -> None:
    """非负责人教师（哪怕有 self:edit）→ False。"""
    p = _principal(permissions=SELF_EDIT, user_id=OTHER_ID)
    assert await aes.can_add_entry(_FakeSession(), p, _archive()) is False


@pytest.mark.asyncio
async def test_owner_without_permission_denied() -> None:
    """是负责人但无编辑码 → False。"""
    p = _principal(permissions=(), user_id=OWNER_ID)
    assert await aes.can_add_entry(_FakeSession(), p, _archive()) is False


@pytest.mark.asyncio
async def test_project_archive_denied() -> None:
    """项目档案 → False（维护档案专属能力）。"""
    p = _principal(permissions=SELF_EDIT, user_id=OWNER_ID)
    archive = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    assert await aes.can_add_entry(_FakeSession(), p, archive) is False


@pytest.mark.asyncio
async def test_owner_short_circuits_without_deadline_query() -> None:
    """非负责人路径不该去查截止（避免无谓 SQL）：scalar 未被调用。"""
    session = _FakeSession(deadline=None)
    p = _principal(permissions=SELF_EDIT, user_id=OTHER_ID)
    await aes.can_add_entry(session, p, _archive())
    assert session.scalar_calls == 0


# --------------------------------------------------------------------------- #
# 4) 唯一真源：`add_archive_entry` 复用同一个闸门
# --------------------------------------------------------------------------- #
def _stub_load(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    async def fake_load(session: Any, archive_id: int) -> Archive:
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


@pytest.mark.asyncio
async def test_add_entry_forbidden_when_past_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """过了截止 → 服务层 403（与能力位同源，不会「能点但 403」）。"""
    archive = _archive()
    _stub_load(monkeypatch, archive)
    session = _FakeSession(deadline=dt.date.today() - dt.timedelta(days=1))
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(permissions=SELF_EDIT, user_id=OWNER_ID),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_add_entry_passes_gate_for_owner_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    """负责人本人 + draft + 未过截止 → 越过闸门（后续创建被最小打桩）。

    Phase 76 §2.4 起 `form_id` 缺省取档案配置表 → 本用例给档案一个 `:form=N`
    （否则无配置表会被 400 拒绝；本用例只验权限闸门）。
    """
    archive = _archive(series_key="MAINT:12:form=88")
    _stub_load(monkeypatch, archive)

    captured: dict[str, Any] = {}

    async def fake_create(session: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(id=ENTRY_ID)

    async def fake_detail(session: Any, *, principal: Any, entry_id: int) -> dict[str, Any]:
        return {"id": entry_id}

    async def fake_emit(session: Any, archive_id: int, event: str) -> None:
        return None

    async def fake_version(session: Any, form_id: int) -> Any:
        # Phase 76 §2.4 起 `form_id` 缺省会被解析成配置表 → 需打桩 `_active_version`
        return SimpleNamespace(id=form_id * 100)

    async def fake_resolve(session: Any, year: int, term: int) -> dt.date:  # noqa: ARG001
        # Phase 77 §2.1：`add_archive_entry` 会兜底「该档案学年」的结束日。
        return dt.date(2027, 8, 31)

    monkeypatch.setattr("app.services.form_service._active_version", fake_version)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(
        "app.services.maintenance_chain_service.resolve_deadline", fake_resolve
    )

    result = await aes.add_archive_entry(
        _FakeSession(deadline=None),  # type: ignore[arg-type]
        principal=_principal(permissions=SELF_EDIT, user_id=OWNER_ID),
        archive_id=ARCHIVE_ID,
    )
    assert result == {"id": ENTRY_ID}
    # Phase 77 §2.1：不传 deadline → 后端兜底该档案学年结束日
    assert captured["deadline"] == dt.date(2027, 8, 31)


@pytest.mark.asyncio
async def test_add_entry_project_archive_requires_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 88 §2.3：项目档案纳入材料链路 —— **非项目成员**新增材料 → **403**（不再是 400）。

    `_FakeSession.scalar` 就是成员判定打桩：返回 `None` = 不是 `archive_member` → 无写权。
    """
    archive = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    _stub_load(monkeypatch, archive)
    session = _FakeSession()
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(permissions=SELF_EDIT),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 5) 能力位与闸门同源（`__all__` 导出、函数签名契约）
# --------------------------------------------------------------------------- #
def test_can_add_entry_and_max_item_deadline_exported() -> None:
    assert "can_add_entry" in aes.__all__
    assert "max_item_deadline" in aes.__all__
