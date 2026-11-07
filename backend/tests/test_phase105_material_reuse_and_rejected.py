"""Phase 105：无表上传「优先复用空材料」+ 已退回材料保存不清状态。

口径见 `docs/phase105-archive-planB-and-status-collapse.md`：

- §五.4：`upload_archive_entry_with_file` 先找**同档案 + 同归属人的空材料**并复用
  （空 = `form_id IS NULL` + 未作废 + 无 revision + 无未软删附件），
  找不到才新建 —— 消灭「空材料 + 新上传材料」双行；
- §六：`save_archive_entry` **不得把 `rejected` 材料打回 `draft`**
  （`finalized → draft` 的旧口径保留），只有重新提交才转 `finalized`。

本机没有 PostgreSQL，全部用打桩 session + monkeypatch 验证服务层口径。
pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes

ARCHIVE_ID = 277
OWNER_ID = 6


def _principal(user_id: int = OWNER_ID) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset({"maintenance:configure"}),
        data_scope=DataScope.SELF,
    )


def _archive(**over: Any) -> Any:
    from types import SimpleNamespace

    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教学活动",
        "archive_no": "M-1-3-S1-202500-6",
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.DRAFT),
        "lifecycle_status": "active",
        "college_id": 1,
        "department_id": 3,
        "year": 2025,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "deleted_at": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


class _Session:
    """只记录 `add` / `flush`，不真的查库（所有查询函数都被打桩）。"""

    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


# =========================================================================== #
# §五.4 复用空材料
# =========================================================================== #
def _install_upload_prereqs(
    monkeypatch: pytest.MonkeyPatch, *, empty: Any | None
) -> dict[str, Any]:
    """把 `upload_archive_entry_with_file` 的依赖全部打桩并记录调用。"""
    calls: dict[str, Any] = {"create_material": 0, "attachment_on": None, "uploaded_to": None}

    async def fake_load(_session: Any, _archive_id: int) -> Any:
        return _archive()

    async def fake_can_add(_session: Any, _principal_: Any, _archive: Any) -> bool:
        return True

    async def fake_find_empty(_session: Any, *, archive_id: int, user_id: int) -> Any:
        calls["find_empty"] = (archive_id, user_id)
        return empty

    async def fake_create(_session: Any, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        calls["create_material"] += 1
        calls["created_user_id"] = kwargs.get("user_id")
        return SimpleNamespace(id=9901, title=kwargs.get("title"), file_size=0)

    async def fake_upload(_session: Any, *, item: Any, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        calls["uploaded_to"] = int(getattr(item, "id"))
        return SimpleNamespace(id=555, file_name=kwargs.get("file_name"), file_size=11)

    async def fake_deadline(_session: Any, _archive: Any, **_kwargs: Any) -> Any:
        return None

    async def fake_emit(_session: Any, _archive_id: int, _action: str) -> None:
        return None

    monkeypatch.setattr(aes, "_load_archive", fake_load)
    monkeypatch.setattr(aes, "can_add_entry", fake_can_add)
    monkeypatch.setattr(aes, "supports_material_chain", lambda _archive: True)
    monkeypatch.setattr(aes, "_find_empty_material", fake_find_empty)
    monkeypatch.setattr(aes, "create_material", fake_create)
    # Phase 126 §1.2：上传建材料的首附件改走**无闸门**的 `register_entry_attachment`
    # （不再经 `upload_entry_attachment` 的 Phase 81 归档写闸）→ 打桩点随之改。见 DR-007。
    monkeypatch.setattr(aes, "register_entry_attachment", fake_upload)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    return calls


@pytest.mark.asyncio
async def test_upload_reuses_empty_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """**已有空材料 → 复用它**（不再建第二行）。"""
    from types import SimpleNamespace

    empty = SimpleNamespace(id=8801, title=None)
    calls = _install_upload_prereqs(monkeypatch, empty=empty)
    session = _Session()

    result = await aes.upload_archive_entry_with_file(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        file_name="成绩单.pdf",
        data=b"x",
    )

    assert calls["create_material"] == 0  # ★ 没有新建材料
    assert calls["uploaded_to"] == 8801  # ★ 附件挂到既有空材料
    assert result["entry_id"] == 8801


@pytest.mark.asyncio
async def test_upload_creates_when_no_empty_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """无空材料 → 照旧新建（第二条起每次上传 = 一条新材料，语义不丢）。"""
    calls = _install_upload_prereqs(monkeypatch, empty=None)
    session = _Session()

    result = await aes.upload_archive_entry_with_file(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        file_name="成绩单.pdf",
        data=b"x",
    )

    assert calls["create_material"] == 1
    assert calls["created_user_id"] == OWNER_ID  # 谁上传算谁的
    assert result["entry_id"] == 9901


@pytest.mark.asyncio
async def test_upload_delegate_still_creates_for_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """代传（管理员传 `owner_user_id`）→ 复用查找也按**负责人**去查。"""
    calls = _install_upload_prereqs(monkeypatch, empty=None)
    session = _Session()

    await aes.upload_archive_entry_with_file(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=5),
        archive_id=ARCHIVE_ID,
        file_name="成绩单.pdf",
        data=b"x",
        owner_user_id=OWNER_ID,
    )

    assert calls["find_empty"] == (ARCHIVE_ID, OWNER_ID)
    assert calls["created_user_id"] == OWNER_ID


def test_find_empty_material_query_pins_conditions() -> None:
    """源码钉死「空材料」判定：无表 + 未作废 + 无 revision + 无未软删附件，取最早一条。"""
    import inspect

    src = inspect.getsource(aes._find_empty_material)
    assert "MaintenanceItem.form_id.is_(None)" in src
    assert "MaintenanceItem.status != STATUS_CANCELLED" in src
    assert "ArchiveRevision.maintenance_item_id == MaintenanceItem.id" in src
    assert "ArchiveFormAttachment.deleted_at.is_(None)" in src
    assert ".order_by(MaintenanceItem.id.asc())" in src
    # 同一请求内只建一条材料（`create_material` 只在 upload 函数里出现一次）
    upload_src = inspect.getsource(aes.upload_archive_entry_with_file)
    assert upload_src.count("create_material(") == 1


# =========================================================================== #
# §六 rejected 不被保存打回 draft
# =========================================================================== #
def _install_save_prereqs(monkeypatch: pytest.MonkeyPatch, *, item: Any) -> dict[str, Any]:
    calls: dict[str, Any] = {"changed": None}

    async def fake_load_entry(_session: Any, _entry_id: int) -> tuple[Any, Any]:
        return item, _archive()

    async def fake_write(_session: Any, *, principal: Any, item: Any, content: Any) -> None:  # noqa: ARG001
        return None

    async def fake_record(_session: Any, **kwargs: Any) -> Any:
        from types import SimpleNamespace

        calls["change_type"] = kwargs.get("change_type")
        return SimpleNamespace(id=11, revision_no=3)

    async def fake_emit(_session: Any, _archive_id: int, _action: str) -> None:
        return None

    async def fake_amend_started(_session: Any, _principal_: Any, _archive: Any) -> None:
        return None

    monkeypatch.setattr(aes, "_load_entry", fake_load_entry)
    monkeypatch.setattr(aes, "can_write_entry", lambda _p, _i, _a: True)
    monkeypatch.setattr(
        aes, "can_edit_maintenance_material", lambda *_a, **_k: (True, None)
    )
    monkeypatch.setattr(aes, "_write_entry_data", fake_write)
    monkeypatch.setattr(aes, "_mark_pdf_dirty_if_project", lambda _a: None)
    monkeypatch.setattr(aes, "record_entry_revision", fake_record)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "_ensure_amend_draft_started", fake_amend_started)
    return calls


@pytest.mark.asyncio
async def test_save_keeps_rejected_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """**已退回材料保存后仍是 `rejected`**（Phase 105 §六）。"""
    from types import SimpleNamespace

    item = SimpleNamespace(id=259, status=aes.STATUS_REJECTED, form_id=None, user_id=OWNER_ID)
    calls = _install_save_prereqs(monkeypatch, item=item)

    await aes.save_archive_entry(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=259,
        content={"a": "1"},
    )

    assert item.status == aes.STATUS_REJECTED  # ★ 不被打回 draft
    assert calls["change_type"] == aes.CHANGE_SAVE  # 内容版本照常落


@pytest.mark.asyncio
async def test_save_still_falls_back_from_finalized(monkeypatch: pytest.MonkeyPatch) -> None:
    """**回归保护**：`finalized` 仍按 Phase 68 口径回落 `draft`（保存后继续可编辑）。"""
    from types import SimpleNamespace

    item = SimpleNamespace(
        id=260, status=aes.STATUS_FINALIZED, form_id=None, user_id=OWNER_ID
    )
    _install_save_prereqs(monkeypatch, item=item)

    await aes.save_archive_entry(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=260,
        content={"a": "1"},
    )

    assert item.status == aes.STATUS_DRAFT


def test_save_source_guards_rejected() -> None:
    """源码钉死：`save_archive_entry` 的状态回落**显式排除** `rejected`。"""
    import inspect

    src = inspect.getsource(aes.save_archive_entry)
    assert "if item.status not in (STATUS_DRAFT, STATUS_REJECTED):" in src
    assert "item.status = STATUS_DRAFT" in src
