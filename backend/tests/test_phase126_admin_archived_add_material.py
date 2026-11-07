"""Phase 126：**管理员为已归档的维护档案补材料**（2026-10-16 用户裁决）。

口径（见 `docs/decisions/DR-007-admin-add-material-on-archived-archive.md`）：

- `can_add_entry`（**唯一真源**）的维护档案分支，状态判据从「等于 `draft`」改成
  **白名单**「`draft` ∪ `archived`」：`archived` 是**只给管理员**的放行档
  （`maintenance:configure|override` 本范围 / 超管）；**负责人本人归档后仍只读**；
  `void` 与其余非草稿态（`submitted` / `rejected` …）对**所有人**仍一律拒。
- 两条入口因此都放开：**绑表新增**（`add_archive_entry`）与
  **上传文件建材料**（`upload_archive_entry_with_file`）。
- ⚠️ 上传入口的**首附件**改走**无闸门**的 `register_entry_attachment`：
  `upload_entry_attachment` 里那道 Phase 81 归档写闸保护的是「**既有**归档产物的编辑类写入」，
  对「新建材料 + 首附件」不成立 —— 否则教研 / 学院管理员在仅附件型归档档案上会
  「按钮能点、一点就 403」，与绑表新增（本就无该闸）行为分叉。
  **该闸对「行内附件上传到既有材料」仍然保留**（见文件末尾的反向保护用例）。

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），
全部用打桩 session + monkeypatch 验证服务层口径；pytest-asyncio 严格模式。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes
from app.services import form_service

ARCHIVE_ID = 161
ENTRY_ID = 771
OWNER_ID = 9

SELF_EDIT = ("maintenance:self:edit",)
CONFIGURE = ("maintenance:configure",)
OVERRIDE = ("maintenance:override",)


# --------------------------------------------------------------------------- #
# 打桩基建（与 test_phase74_maintenance_add_entry 同款，便于交叉比对）
# --------------------------------------------------------------------------- #
class _FakeSession:
    """打桩 session。

    - `can_add_entry` 只经 `max_item_deadline` 用 session —— 只需 `scalar`；
    - **Phase 130 §A2** 起「建材料 = 视为修改」：`add_archive_entry` /
      `upload_archive_entry_with_file` 会经 `_ensure_amend_draft_started` 调
      `session.add(...)` + `session.flush()`，并再调一次 `session.scalar(...)` 取本轮锚点
      （打桩下取不到 → `None`，等价「无锚点」）。
    """

    def __init__(
        self, *, deadline: dt.date | None = None, amend_round_id: int | None = None
    ) -> None:
        self.deadline = deadline
        self.amend_round_id = amend_round_id
        self.scalar_calls = 0
        self.added: list[Any] = []
        self.flushed = 0

    async def scalar(self, stmt: Any) -> Any:
        self.scalar_calls += 1
        # 轮次锚点查询（Phase 130 §A3）—— 与 `max_item_deadline` 的查询分开返回。
        if "review_record" in str(stmt):
            return self.amend_round_id
        return self.deadline

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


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


def _super() -> Principal:
    return _principal(user_id=1, permissions=(), is_super=True)


def _dept_admin() -> Principal:
    """教研管理员：`maintenance:configure` + 本教研室（dept 3）。"""
    return _principal(user_id=77, permissions=CONFIGURE, department_id=3)


def _college_admin() -> Principal:
    """学院管理员：`maintenance:override` + 本学院（college 1）。"""
    return _principal(user_id=88, permissions=OVERRIDE, college_id=1)


def _owner() -> Principal:
    """档案负责人本人：只有 `maintenance:self:edit`，**不是**管理员。"""
    return _principal(user_id=OWNER_ID, permissions=SELF_EDIT)


def _archive(**overrides: Any) -> Archive:
    """与 test_phase74_maintenance_add_entry 同款最小维护档案。"""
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


def _stub_load(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    async def fake_load(session: Any, archive_id: int) -> Archive:  # noqa: ARG001
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


# --------------------------------------------------------------------------- #
# a) / b) — `can_add_entry` 的归档档矩阵
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_archived_allows_all_admin_kinds() -> None:
    """Phase 195：已归档时本组织管理员恢复新增材料。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    session = _FakeSession()

    assert await aes.can_add_entry(session, _super(), archive) is True
    assert await aes.can_add_entry(session, _college_admin(), archive) is True
    assert await aes.can_add_entry(session, _dept_admin(), archive) is True
    assert session.scalar_calls == 0


@pytest.mark.asyncio
async def test_archived_denies_owner_and_out_of_scope_admin() -> None:
    """已归档：**负责人本人仍只读**；跨院 / 跨室的管理员不算「本范围」→ False。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))

    assert await aes.can_add_entry(_FakeSession(), _owner(), archive) is False
    cross_college = _principal(user_id=99, permissions=OVERRIDE, college_id=99)
    assert await aes.can_add_entry(_FakeSession(), cross_college, archive) is False


@pytest.mark.asyncio
async def test_archived_admin_denied_when_lifecycle_closed() -> None:
    """已归档但「维护已结束」（`lifecycle_status=closed`）→ 管理员也拒（生命周期闸仍在前）。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED), lifecycle_status="closed")

    assert await aes.can_add_entry(_FakeSession(), _super(), archive) is False
    assert await aes.can_add_entry(_FakeSession(), _college_admin(), archive) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [str(ArchiveStatus.VOID), str(ArchiveStatus.SUBMITTED), str(ArchiveStatus.REJECTED)],
)
async def test_only_draft_and_archived_are_whitelisted(status: str) -> None:
    """白名单**之外**的非草稿态（作废 / 已提交 / 已退回）→ 连管理员也拒。"""
    archive = _archive(status=status)

    assert await aes.can_add_entry(_FakeSession(), _super(), archive) is False
    assert await aes.can_add_entry(_FakeSession(), _college_admin(), archive) is False


# --------------------------------------------------------------------------- #
# c) — 服务层「绑表新增」：归档 + 管理员越过闸门真的建材料
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_add_archive_entry_allows_dept_admin_on_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    _stub_load(monkeypatch, archive)
    calls: dict[str, Any] = {"mark": 0, "emit": 0}

    async def fake_resolve(*args: Any, **kwargs: Any) -> int:
        return 88

    async def fake_deadline(*args: Any, **kwargs: Any) -> dt.date:
        return dt.date(2026, 8, 31)

    async def fake_create(*args: Any, **kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(id=ENTRY_ID, title=kwargs.get("title") or "测试材料")

    async def fake_mark(*args: Any, **kwargs: Any) -> None:
        calls["mark"] += 1

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        calls["emit"] += 1

    async def fake_detail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": ENTRY_ID}

    async def fake_active(*args: Any, **kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(id=7)

    monkeypatch.setattr(aes, "_resolve_archive_form_id", fake_resolve)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "_mark_new_material_amend_round", fake_mark)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(form_service, "_active_version", fake_active)

    result = await aes.add_archive_entry(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_dept_admin(),
        archive_id=ARCHIVE_ID,
    )

    assert result["entry_id"] == ENTRY_ID
    assert calls == {"mark": 1, "emit": 1}


# --------------------------------------------------------------------------- #
# d) / e) — 服务层「上传文件建材料」：首附件走无闸门落库 + 反向对照
# --------------------------------------------------------------------------- #
def _install_upload_prereqs(
    monkeypatch: pytest.MonkeyPatch, archive: Archive
) -> dict[str, Any]:
    """打桩上传链的下游 —— **刻意不打桩 `can_add_entry`**（本批要验的就是它）。

    Phase 154 起「行内附件上传」这条旧路已整体下线，只剩「上传文件即建材料」，
    因此这里不再需要打桩 `upload_entry_attachment`。
    """
    calls: dict[str, Any] = {
        "create_material": 0,
        "register_attachment": 0,
    }

    async def fake_load(session: Any, archive_id: int) -> Archive:  # noqa: ARG001
        return archive

    async def fake_no_empty(session: Any, *, archive_id: int, user_id: int) -> Any:  # noqa: ARG001
        return None

    async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        calls["create_material"] += 1
        calls["created"] = kwargs
        return SimpleNamespace(id=ENTRY_ID, title=kwargs.get("title"))

    async def fake_register(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        calls["register_attachment"] += 1
        return SimpleNamespace(
            id=5000,
            file_name=kwargs["file_name"],
            file_size=len(kwargs["data"]),
        )

    async def fake_deadline(session: Any, arch: Any, *, year: int, term: int) -> Any:  # noqa: ARG001
        return None

    async def fake_emit(session: Any, archive_id: int, event: str) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(aes, "_load_archive", fake_load)
    monkeypatch.setattr(aes, "_find_empty_material", fake_no_empty)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "register_entry_attachment", fake_register)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    return calls


@pytest.mark.asyncio
async def test_upload_allows_admin_on_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    calls = _install_upload_prereqs(monkeypatch, archive)

    result = await aes.upload_archive_entry_with_file(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_college_admin(),
        archive_id=ARCHIVE_ID,
        file_name="补充材料.pdf",
        data=b"hello",
    )

    assert result["entry_id"] == ENTRY_ID
    assert calls["create_material"] == 1
    assert calls["register_attachment"] == 1
