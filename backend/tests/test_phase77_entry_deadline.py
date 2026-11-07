"""Phase 77 §2.1：材料默认截止日期（两条建项路径 + 严格/宽松分层）。

口径见 `docs/phase77-deadline-and-entry-actions.md`：

- **真源唯一**：`maintenance_chain_service.resolve_deadline(session, year, term)` ——
  非抛取值核心（学年未配 / 缺结束日 → `None`）；`_deadline_default` 是其**严格抛错包装**
  （派发链路行为不变）。
- **两条建项路径都要补**：
  ① `add_archive_entry`（用户主动「+ 新增材料」）→ 取不到 **严格 400**；
  ② `ensure_archive_entry_for_archive` 补建（打开详情时自动补建）→ **宽松**
     （`deadline=None` + warning，**绝不 400**，否则老档案连详情都打不开）。
- 取学年 = **`year or archive.year`**（档案所在学年 = 派发记录同源）。

本机无 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），全部打桩；
pytest-asyncio 严格模式（每个异步用例标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import datetime as dt
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 161
ENTRY_ID = 771
OWNER_ID = 9
ADMIN_ID = 5

SELF_EDIT = ("maintenance:self:edit",)
CONFIGURE = ("maintenance:configure",)


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
class _Academic:
    """最小学年配置（只有 `_deadline_default` 关心的三个结束日期）。"""

    def __init__(self, *, term1: str | None, term2: str | None, end: str | None) -> None:
        self.term1_end_date = dt.date.fromisoformat(term1) if term1 else None
        self.term2_end_date = dt.date.fromisoformat(term2) if term2 else None
        self.end_date = dt.date.fromisoformat(end) if end else None


def _install_academic(monkeypatch: pytest.MonkeyPatch, academic: _Academic | None) -> None:
    """把 `academic_year_repository.get_by_start_year` 换掉（resolve_deadline 的唯一数据源）。"""

    async def fake_get(session: object, year: int) -> _Academic | None:  # noqa: ARG001
        return academic

    monkeypatch.setattr(mcs.academic_year_repository, "get_by_start_year", fake_get)


class _AcademicSession:
    """只为 `get_by_start_year` 服务的最小 session（本文件不真的查库）。

    `scalar` 供 `max_item_deadline`（`can_add_entry` 闸门）用 —— 返回 None 表示「无截止」。
    """

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库（应走 academic_year_repository 打桩）")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


def _principal(
    user_id: int = OWNER_ID, *, permissions: tuple[str, ...] = SELF_EDIT, is_super: bool = False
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
        "series_key": "MAINT:12:form=88",
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _stub_load(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    async def fake_load(session: Any, archive_id: int) -> Archive:  # noqa: ARG001
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


_FULL = _Academic(term1="2026-01-20", term2="2026-06-30", end="2026-07-31")


# --------------------------------------------------------------------------- #
# 1) resolve_deadline —— 非抛取值核心（真源）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_resolve_deadline_maps_term(monkeypatch: pytest.MonkeyPatch) -> None:
    """第一 / 第二学期 → 对应学期末；全学年 → end_date。"""
    _install_academic(monkeypatch, _FULL)
    assert await mcs.resolve_deadline(_AcademicSession(), 2025, 1) == dt.date(2026, 1, 20)
    assert await mcs.resolve_deadline(_AcademicSession(), 2025, 2) == dt.date(2026, 6, 30)
    assert await mcs.resolve_deadline(_AcademicSession(), 2025, 0) == dt.date(2026, 7, 31)


@pytest.mark.asyncio
async def test_resolve_deadline_missing_academic_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """学年未配置 → **None（不抛）**。"""
    _install_academic(monkeypatch, None)
    assert await mcs.resolve_deadline(_AcademicSession(), 2025, 0) is None


@pytest.mark.asyncio
async def test_resolve_deadline_missing_end_date_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """学年存在但对应结束日期缺失 → **None（不抛）**。"""
    _install_academic(monkeypatch, _Academic(term1=None, term2="2026-06-30", end="2026-07-31"))
    assert await mcs.resolve_deadline(_AcademicSession(), 2025, 1) is None


# --------------------------------------------------------------------------- #
# 2) _deadline_default —— 严格抛错包装（派发链路行为不变）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_deadline_default_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_academic(monkeypatch, _FULL)
    assert await mcs._deadline_default(_AcademicSession(), 2025, 0) == dt.date(2026, 7, 31)


@pytest.mark.asyncio
async def test_deadline_default_missing_academic_still_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归：抽 `resolve_deadline` 后 `_deadline_default` **仍抛 400**（文案含「学年」）。"""
    _install_academic(monkeypatch, None)
    with pytest.raises(BusinessError) as exc:
        await mcs._deadline_default(_AcademicSession(), 2025, 1)
    assert "学年" in exc.value.message


@pytest.mark.asyncio
async def test_deadline_default_missing_end_date_still_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_academic(monkeypatch, _Academic(term1=None, term2="2026-06-30", end=None))
    with pytest.raises(BusinessError):
        await mcs._deadline_default(_AcademicSession(), 2025, 1)


# --------------------------------------------------------------------------- #
# 3) add_archive_entry —— 严格：取不到学年结束日即 400
# --------------------------------------------------------------------------- #
def _stub_add_tail(monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any]) -> None:
    async def fake_version(session: Any, form_id: int) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=form_id * 100)

    async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        captured.update(kwargs)
        return SimpleNamespace(id=ENTRY_ID)

    async def fake_detail(session: Any, *, principal: Any, entry_id: int) -> dict[str, Any]:  # noqa: ARG001
        return {"id": entry_id}

    async def fake_emit(session: Any, archive_id: int, event: str) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr("app.services.form_service._active_version", fake_version)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "_emit", fake_emit)


@pytest.mark.asyncio
async def test_add_entry_defaults_deadline_from_archive_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """不传 deadline + 档案学年已配置 → 兜底该**档案学年**（`archive.year`）的结束日。"""
    _stub_load(monkeypatch, _archive(year=2025))  # archive.year = 2025
    _install_academic(monkeypatch, _FULL)
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    await aes.add_archive_entry(
        _AcademicSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    # 学年取 archive.year（2025）→ _FULL 的 end_date
    assert captured["deadline"] == dt.date(2026, 7, 31)
    assert captured["year"] == 2025


@pytest.mark.asyncio
async def test_add_entry_400_when_academic_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """学年未配置 → **严格 400**，文案引导去「配置中心 → 学年与周期」。"""
    _stub_load(monkeypatch, _archive())
    _install_academic(monkeypatch, None)
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            _AcademicSession(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "配置中心" in exc.value.message
    # 400 在建材料之前抛出 → 没有落任何材料
    assert captured == {}


@pytest.mark.asyncio
async def test_add_entry_explicit_deadline_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式传 deadline → 原样使用，**不触发**学年查询（`or` 短路 / `if None` 跳过）。"""
    _stub_load(monkeypatch, _archive())

    async def boom(session: object, year: int) -> Any:  # noqa: ARG001
        raise AssertionError("显式 deadline 时不应查学年")

    monkeypatch.setattr(mcs.academic_year_repository, "get_by_start_year", boom)
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    given = dt.date(2030, 1, 1)
    await aes.add_archive_entry(
        _AcademicSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        deadline=given,
    )
    assert captured["deadline"] == given


# --------------------------------------------------------------------------- #
# 4) ensure 补建 —— 宽松：取不到学年结束日**不阻断打开详情**
# --------------------------------------------------------------------------- #
def _stub_ensure_harness(
    monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any], *, existing: Any | None = None
) -> dict[str, int]:
    """把 `ensure_archive_entry_for_archive` 的下游全部打桩；返回调用计数。"""
    calls = {"ensure": 0}

    monkeypatch.setattr(aes, "can_ensure_entry", lambda principal, archive: True)  # noqa: ARG005

    async def fake_find(session: Any, *, archive_id: int, year: int, term: int) -> Any:  # noqa: ARG001
        return existing

    async def fake_find_maintenance(session: Any, *, archive_id: int, year: int) -> Any:  # noqa: ARG001
        """Phase 103：维护档案改走「只按 (archive_id, year)」的查找（`term` 不参与）。"""
        return existing

    async def fake_ensure(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        calls["ensure"] += 1
        captured.update(kwargs)
        return SimpleNamespace(id=ENTRY_ID, form_id=88, form_instance_id=None)

    async def fake_resolve_form(session: Any, *, archive: Any, item: Any) -> None:  # noqa: ARG001
        return None

    async def fake_rev(session: Any, **kwargs: Any) -> None:  # noqa: ARG001
        return None

    async def fake_emit(session: Any, archive_id: int, event: str) -> None:  # noqa: ARG001
        return None

    async def fake_detail(session: Any, *, principal: Any, entry_id: int) -> dict[str, Any]:  # noqa: ARG001
        return {"id": entry_id}

    async def fake_list(session: Any, *, principal: Any, archive_id: int) -> list[Any]:  # noqa: ARG001
        return []

    monkeypatch.setattr(aes, "_find_entry", fake_find)
    monkeypatch.setattr(aes, "_find_maintenance_entry", fake_find_maintenance)
    monkeypatch.setattr(aes, "ensure_archive_entry", fake_ensure)
    monkeypatch.setattr(aes, "_resolve_entry_form_id", fake_resolve_form)
    monkeypatch.setattr(aes, "_ensure_initial_revision", fake_rev)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "list_archive_entries", fake_list)
    return calls


@pytest.mark.asyncio
async def test_ensure_loose_when_academic_missing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """学年未配置 → **不报错**、补建材料 `deadline=None`、发出 warning。"""
    _stub_load(monkeypatch, _archive())
    _install_academic(monkeypatch, None)
    captured: dict[str, Any] = {}
    calls = _stub_ensure_harness(monkeypatch, captured)

    with caplog.at_level(logging.WARNING):
        result = await aes.ensure_archive_entry_for_archive(
            _AcademicSession(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )

    assert result["entry_id"] == ENTRY_ID  # 详情照常返回 → 打开不被阻断
    assert calls["ensure"] == 1
    assert captured["deadline"] is None
    assert "未配置学年结束日期" in caplog.text


@pytest.mark.asyncio
async def test_ensure_writes_default_when_academic_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """学年已配置 → 补建材料带上该学年结束日。"""
    _stub_load(monkeypatch, _archive(year=2025))
    _install_academic(monkeypatch, _FULL)
    captured: dict[str, Any] = {}
    _stub_ensure_harness(monkeypatch, captured)

    await aes.ensure_archive_entry_for_archive(
        _AcademicSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    assert captured["deadline"] == dt.date(2026, 7, 31)


@pytest.mark.asyncio
async def test_ensure_idempotent_existing_item_not_recreated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已有年度记录 → **不再**新建材料（幂等），也不覆盖其 deadline。"""
    _stub_load(monkeypatch, _archive())
    _install_academic(monkeypatch, _FULL)
    captured: dict[str, Any] = {}
    existing = SimpleNamespace(id=ENTRY_ID, form_id=88, form_instance_id=None)
    calls = _stub_ensure_harness(monkeypatch, captured, existing=existing)

    result = await aes.ensure_archive_entry_for_archive(
        _AcademicSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    assert calls["ensure"] == 0  # 未新建
    assert captured == {}
    assert result["entry_id"] == ENTRY_ID
