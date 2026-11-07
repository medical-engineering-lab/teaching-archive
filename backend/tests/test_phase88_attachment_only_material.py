"""Phase 88：仅附件档案也走「材料 + 详情页」（上传即建材料）。

口径见 `docs/phase88-material-instance-link.md`：

- **§2.1 上传即建材料**：`upload_archive_entry_with_file` 是**唯一真源** ——
  先建一条 `form_id IS NULL` 材料，再把文件挂到它上面；**每次调用 = 一条新材料**
  （条数随上传次数增长是**预期**，同一请求内只建一条）；
- **§2.1 手动上传建档**：`archive_service.create_archive` 的手动通道建实例后**同时建材料**
  并回填 `form_instance_id`；
- **§2.2 存量补建**：`entry_for_instance(backfill=True)` 对「有实例无材料」按需幂等补建
  （幂等键 = `form_instance_id`），项目档案下已有材料时**不补建**；
- **§2.1 无表提交**：`form_id IS NULL` 的材料提交 → 生成**附件清单 PDF**
  （`generate_attachment_pdf_for_revision`），不再是「无归档产物」；
  ⚠️ **Phase 129（DR-008）推翻本条**：提交**不再产生任何 PDF 文件**（两类材料一视同仁），
  归档件改由读路径 `form_pdf_service.render_instance_pdf` 按当前内容渲染 —— 见
  `test_phase129_render_on_demand.py`。

本机无 PostgreSQL（`conftest.py` 指向不可用端口）→ 全部用打桩 session + monkeypatch；
pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import datetime as dt
import inspect
import io
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes
from app.services import archive_service, form_pdf_service

ARCHIVE_ID = 161
ENTRY_ID = 771
INSTANCE_ID = 187
OWNER_ID = 9
OTHER_ID = 12

SELF_EDIT = ("maintenance:self:edit",)


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
class _Res:
    """`session.execute(...)` 的返回值（只需 `scalars().first()` / `.all()`）。"""

    def __init__(self, rows: list[Any] | None = None, scalar: Any = None) -> None:
        self._rows = list(rows or [])
        self._scalar = scalar

    def scalars(self) -> _Res:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else self._scalar

    def scalar(self) -> Any:
        return self._scalar


class _Session:
    """按调用顺序出队的 session 打桩。"""

    def __init__(
        self,
        *,
        execute: list[Any] | None = None,
        scalars: list[Any] | None = None,
        get_map: dict[tuple[Any, int], Any] | None = None,
    ) -> None:
        self._execute = list(execute or [])
        self._scalars = list(scalars or [])
        self._get_map = dict(get_map or {})
        self.added: list[Any] = []
        self.flushes = 0

    async def execute(self, stmt: Any) -> _Res:  # noqa: ARG002
        return self._execute.pop(0) if self._execute else _Res()

    async def scalars(self, stmt: Any) -> _Res:  # noqa: ARG002
        return self._scalars.pop(0) if self._scalars else _Res()

    async def get(self, model: Any, pk: Any) -> Any:
        return self._get_map.get((model, int(pk)))

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = 9000 + len(self.added)
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = SELF_EDIT,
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
        "name": "仅附件档案",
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


def _item(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "archive_id": ARCHIVE_ID,
        "form_id": None,
        "form_version_id": None,
        "form_instance_id": None,
        "user_id": OWNER_ID,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "term": 0,
        "status": "draft",
        "title": "材料 A",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --------------------------------------------------------------------------- #
# 1) §2.1 上传即建材料（`upload_archive_entry_with_file` 是唯一真源）
# --------------------------------------------------------------------------- #
class _UploadRecorder:
    def __init__(self) -> None:
        self.materials: list[dict[str, Any]] = []
        self.attachments: list[dict[str, Any]] = []
        self.emits: list[str] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
            self.materials.append(kwargs)
            return SimpleNamespace(id=ENTRY_ID + len(self.materials) - 1, title=kwargs.get("title"))

        async def fake_attach(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
            self.attachments.append(kwargs)
            return SimpleNamespace(
                id=5000 + len(self.attachments),
                file_name=kwargs["file_name"],
                file_size=len(kwargs["data"]),
            )

        async def fake_emit(session: Any, archive_id: int, event: str) -> None:  # noqa: ARG001
            self.emits.append(event)

        monkeypatch.setattr(aes, "create_material", fake_create)
        # Phase 126 §1.2：`upload_archive_entry_with_file` 的首附件改走**无闸门**的
        # `register_entry_attachment`（不再经 `upload_entry_attachment` 的 Phase 81 归档写闸）
        # → 打桩点随之改。见 DR-007。
        monkeypatch.setattr(aes, "register_entry_attachment", fake_attach)
        monkeypatch.setattr(aes, "_emit", fake_emit)


def _stub_load(monkeypatch: pytest.MonkeyPatch, archive: Archive) -> None:
    async def fake_load(session: Any, archive_id: int) -> Archive:  # noqa: ARG001
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


@pytest.mark.asyncio
async def test_upload_creates_one_form_less_material_with_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一次上传 → **一条** `form_id IS NULL` 材料 + 文件挂在该材料上。"""
    archive = _archive()
    _stub_load(monkeypatch, archive)
    rec = _UploadRecorder()
    rec.install(monkeypatch)

    async def always_can_add(session: Any, principal: Any, arch: Any) -> bool:  # noqa: ARG001
        return True

    async def fake_deadline(session: Any, arch: Any, *, year: int, term: int) -> Any:  # noqa: ARG001
        return None

    monkeypatch.setattr(aes, "can_add_entry", always_can_add)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)

    result = await aes.upload_archive_entry_with_file(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        file_name="成绩单.pdf",
        data=b"hello",
    )

    assert len(rec.materials) == 1, "同一请求内只建一条材料"
    material = rec.materials[0]
    assert material["form_id"] is None
    assert material["user_id"] == OWNER_ID, "谁上传 = 谁的材料"
    assert material["title"] == "成绩单.pdf", "材料名回落文件名"
    assert len(rec.attachments) == 1
    assert rec.attachments[0]["file_name"] == "成绩单.pdf"
    assert result["entry_id"] == ENTRY_ID
    assert result["title"] == "成绩单.pdf"
    assert result["file_size"] == 5
    assert rec.emits == ["entry_added"]


@pytest.mark.asyncio
async def test_upload_twice_creates_two_materials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**连传两次 = 两条材料**（§4/§7：条数随上传次数增长是预期，不要合并）。"""
    archive = _archive()
    _stub_load(monkeypatch, archive)
    rec = _UploadRecorder()
    rec.install(monkeypatch)

    async def always_can_add(session: Any, principal: Any, arch: Any) -> bool:  # noqa: ARG001
        return True

    async def fake_deadline(session: Any, arch: Any, *, year: int, term: int) -> Any:  # noqa: ARG001
        return None

    monkeypatch.setattr(aes, "can_add_entry", always_can_add)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)

    session = _Session()  # type: ignore[arg-type]
    first = await aes.upload_archive_entry_with_file(
        session, principal=_principal(), archive_id=ARCHIVE_ID,
        file_name="a.pdf", data=b"a",
    )
    second = await aes.upload_archive_entry_with_file(
        session, principal=_principal(), archive_id=ARCHIVE_ID,
        file_name="b.pdf", data=b"b",
    )

    assert len(rec.materials) == 2
    assert len(rec.attachments) == 2
    assert first["entry_id"] != second["entry_id"]


@pytest.mark.asyncio
async def test_upload_rejects_non_material_chain_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非材料链路档案（如历史档案）→ 400。"""
    archive = _archive(archive_type="LEGACY")
    _stub_load(monkeypatch, archive)
    rec = _UploadRecorder()
    rec.install(monkeypatch)

    with pytest.raises(BusinessError) as exc:
        await aes.upload_archive_entry_with_file(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(), archive_id=ARCHIVE_ID,
            file_name="a.pdf", data=b"a",
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert rec.materials == []


@pytest.mark.asyncio
async def test_upload_denied_without_add_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无 `can_add_entry` → 403，且**不建材料**（能力位与服务层同源）。"""
    _stub_load(monkeypatch, _archive())
    rec = _UploadRecorder()
    rec.install(monkeypatch)

    async def never_can_add(session: Any, principal: Any, arch: Any) -> bool:  # noqa: ARG001
        return False

    monkeypatch.setattr(aes, "can_add_entry", never_can_add)

    with pytest.raises(BusinessError) as exc:
        await aes.upload_archive_entry_with_file(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(user_id=OTHER_ID), archive_id=ARCHIVE_ID,
            file_name="a.pdf", data=b"a",
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert rec.materials == []


# --------------------------------------------------------------------------- #
# 1b) §2.6 代传（`owner_user_id`）：管理员代**负责人**上传，归属不变
# --------------------------------------------------------------------------- #
def _stub_upload_ready(
    monkeypatch: pytest.MonkeyPatch,
    archive: Archive,
    rec: _UploadRecorder,
) -> None:
    """上传链路的最小打桩：加载档案 + 建档 + 挂附件 + 事件。"""
    _stub_load(monkeypatch, archive)
    rec.install(monkeypatch)

    async def always_can_add(session: Any, principal: Any, arch: Any) -> bool:  # noqa: ARG001
        return True

    async def fake_deadline(session: Any, arch: Any, *, year: int, term: int) -> Any:  # noqa: ARG001
        return None

    monkeypatch.setattr(aes, "can_add_entry", always_can_add)
    monkeypatch.setattr(aes, "_entry_deadline_default", fake_deadline)


@pytest.mark.asyncio
async def test_upload_delegates_material_ownership_to_owner_for_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§2.6：管理员（配置页）代传 → 材料**归属负责人**，附件仍由**实际操作人**挂上。"""
    archive = _archive()
    rec = _UploadRecorder()
    _stub_upload_ready(monkeypatch, archive, rec)

    admin = _principal(user_id=1, permissions=("maintenance:configure",))

    result = await aes.upload_archive_entry_with_file(
        _Session(),  # type: ignore[arg-type]
        principal=admin,
        archive_id=ARCHIVE_ID,
        file_name="负责人成绩单.pdf",
        data=b"x",
        owner_user_id=OTHER_ID,
    )

    assert len(rec.materials) == 1
    assert rec.materials[0]["user_id"] == OTHER_ID, "材料归属该维护项负责人"
    assert rec.attachments[0]["principal"] is admin, "附件的 uploader 记实际操作人"
    assert result["entry_id"] == ENTRY_ID


@pytest.mark.asyncio
async def test_upload_delegate_denied_for_non_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§2.6 权责：非管理员传 `owner_user_id` → **403** 且不建材料。

    否则任何教师都能把材料塞到别人名下（归属被篡改）。
    """
    archive = _archive()
    rec = _UploadRecorder()
    _stub_upload_ready(monkeypatch, archive, rec)

    with pytest.raises(BusinessError) as exc:
        await aes.upload_archive_entry_with_file(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),  # 仅 maintenance:self:edit
            archive_id=ARCHIVE_ID,
            file_name="a.pdf",
            data=b"a",
            owner_user_id=OTHER_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert rec.materials == [], "无权限时不得落库"


@pytest.mark.asyncio
async def test_upload_owner_user_id_equal_self_needs_no_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`owner_user_id` == 自己 → 不算代传，**不需要**管理员权限（教师端原样可用）。"""
    archive = _archive()
    rec = _UploadRecorder()
    _stub_upload_ready(monkeypatch, archive, rec)

    await aes.upload_archive_entry_with_file(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(user_id=OWNER_ID),
        archive_id=ARCHIVE_ID,
        file_name="a.pdf",
        data=b"a",
        owner_user_id=OWNER_ID,
    )
    assert rec.materials[0]["user_id"] == OWNER_ID


# --------------------------------------------------------------------------- #
# 2) `create_material` 支持 `form_instance_id`（手动建档 / 存量补建共用）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_create_material_persists_form_instance_id() -> None:
    """Phase 88 §2.1：`form_instance_id` 直接落到材料上（挂既有实例，不新开）。"""
    item = await aes.create_material(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        archive=_archive(),
        user_id=OWNER_ID,
        form_id=None,
        form_version_id=None,
        form_instance_id=INSTANCE_ID,
        title="手动上传",
        audit=False,
    )
    assert item.form_instance_id == INSTANCE_ID
    assert item.archive_id == ARCHIVE_ID


@pytest.mark.asyncio
async def test_create_material_reuses_given_instance_instead_of_opening_new(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """给了 `form_instance_id` + `form_id` → **不再**新开实例（`open_manual_instance` 不调用）。"""
    from app.services import form_service

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("已有实例时不应再开新实例")

    monkeypatch.setattr(form_service, "open_manual_instance", boom)

    item = await aes.create_material(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        archive=_archive(),
        user_id=OWNER_ID,
        form_id=88,
        form_version_id=8800,
        form_instance_id=INSTANCE_ID,
        audit=False,
    )
    assert item.form_instance_id == INSTANCE_ID
    assert item.form_version_id == 8800


def test_create_archive_manual_channel_builds_material_with_instance() -> None:
    """Phase 88 §2.1：`create_archive` 手动上传通道建完实例后**必须同时建材料**。

    该链路要真库（本机无 PG），沿用本仓既有做法：**源码契约断言**（与
    `test_phase68_maintenance_unlock.py::assert "_create_archive_for_item(" in body` 同套路）。
    """
    body = inspect.getsource(archive_service.create_archive)
    assert "create_material(" in body
    assert "form_instance_id=int(instance.id)" in body


# --------------------------------------------------------------------------- #
# 3) §2.2 存量补建：`entry_for_instance(backfill=True)` 幂等
# --------------------------------------------------------------------------- #
def _instance(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": INSTANCE_ID,
        "archive_id": ARCHIVE_ID,
        "form_id": 88,
        "version_id": 8800,
        "year": 2026,
        "term": 0,
        "created_by": OWNER_ID,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_entry_for_instance_returns_existing_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已有材料 → 直接返回（**不补建**）。"""
    from app.models.archive import Archive as _ArchiveModel  # noqa: N814
    from app.models.form import ArchiveFormInstance

    material = _item(form_instance_id=INSTANCE_ID)
    session = _Session(
        execute=[_Res([material])],
        get_map={
            (ArchiveFormInstance, INSTANCE_ID): _instance(),
            (_ArchiveModel, ARCHIVE_ID): _archive(),
        },
    )

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("已有材料时不应补建")

    monkeypatch.setattr(aes, "create_material", boom)

    found = await aes.entry_for_instance(session, INSTANCE_ID, backfill=True)  # type: ignore[arg-type]
    assert found is not None
    assert found[0] is material


@pytest.mark.asyncio
async def test_entry_for_instance_allow_project_returns_existing_material() -> None:
    """`allow_project=True` 时，项目档案实例也能反查到已有材料，供保存 revision。"""
    from app.models.archive import Archive as _ArchiveModel  # noqa: N814
    from app.models.form import ArchiveFormInstance

    material = _item(form_instance_id=INSTANCE_ID)
    project = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    session = _Session(
        execute=[_Res([material])],
        get_map={
            (ArchiveFormInstance, INSTANCE_ID): _instance(),
            (_ArchiveModel, ARCHIVE_ID): project,
        },
    )

    found = await aes.entry_for_instance(  # type: ignore[arg-type]
        session,
        INSTANCE_ID,
        allow_project=True,
    )
    assert found is not None
    assert found[0] is material
    assert found[1] is project


@pytest.mark.asyncio
async def test_entry_for_instance_backfills_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「有实例无材料」→ **首次补建**（挂 `form_instance_id`），**再调不重复建**。"""
    from app.models.archive import Archive as _ArchiveModel  # noqa: N814
    from app.models.form import ArchiveFormInstance

    created: list[dict[str, Any]] = []

    async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        created.append(kwargs)
        return _item(id=9001, form_instance_id=INSTANCE_ID)

    monkeypatch.setattr(aes, "create_material", fake_create)

    archive = _archive()
    session = _Session(
        # 第 1 次查：无材料；第 2 次查（补建前的二次确认）：仍无材料
        execute=[_Res([]), _Res([])],
        get_map={
            (ArchiveFormInstance, INSTANCE_ID): _instance(),
            (_ArchiveModel, ARCHIVE_ID): archive,
        },
    )

    recovered = await aes.entry_for_instance(session, INSTANCE_ID, backfill=True)  # type: ignore[arg-type]
    assert recovered is not None
    assert recovered[1] is archive
    assert len(created) == 1
    assert created[0]["form_instance_id"] == INSTANCE_ID
    assert created[0]["form_id"] == 88

    # 第二次调用：第一次查就能查到材料（模拟已补建）→ 不再 create
    session2 = _Session(
        execute=[_Res([]), _Res([_item(form_instance_id=INSTANCE_ID)])],
        get_map={
            (ArchiveFormInstance, INSTANCE_ID): _instance(),
            (_ArchiveModel, ARCHIVE_ID): archive,
        },
    )
    again = await aes.entry_for_instance(session2, INSTANCE_ID, backfill=True)  # type: ignore[arg-type]
    assert again is not None
    assert len(created) == 1, "幂等：同一实例只补建一条"


@pytest.mark.asyncio
async def test_entry_for_instance_without_backfill_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`backfill=False`（form_service 的既有 4 处调用）→ 行为**不变**，返回 None。"""
    from app.models.form import ArchiveFormInstance

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("未开 backfill 时不应补建")

    monkeypatch.setattr(aes, "create_material", boom)

    session = _Session(
        execute=[_Res([])],
        get_map={(ArchiveFormInstance, INSTANCE_ID): _instance()},
    )
    assert await aes.entry_for_instance(session, INSTANCE_ID) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_entry_for_instance_skips_project_archive_with_materials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案下**已有材料** → 不补建（否则与 `configure_project` 生成的材料重复计数）。"""
    from app.models.archive import Archive as _ArchiveModel  # noqa: N814
    from app.models.form import ArchiveFormInstance

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("项目档案已有材料时不应补建")

    monkeypatch.setattr(aes, "create_material", boom)

    async def has_entries(session: Any, archive_id: int) -> bool:  # noqa: ARG001
        return True

    monkeypatch.setattr(aes, "archive_has_entries", has_entries)

    project = _archive(archive_type=str(ArchiveType.PROJECT), project_id=55)
    session = _Session(
        execute=[_Res([])],
        get_map={
            (ArchiveFormInstance, INSTANCE_ID): _instance(),
            (_ArchiveModel, ARCHIVE_ID): project,
        },
    )
    assert await aes.entry_for_instance(session, INSTANCE_ID, backfill=True) is None  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# 4) §2.1 无表材料提交 → 附件清单 PDF（不再是「无归档产物」）
#    ⚠️ Phase 129（DR-008）起：**提交不再产生 PDF** —— 本节两个用例改为钉「不再生成」
# --------------------------------------------------------------------------- #
def _stub_revision_tail(monkeypatch: pytest.MonkeyPatch, out: dict[str, Any]) -> None:
    async def fake_content(session: Any, item: Any) -> Any:  # noqa: ARG001
        return {}

    async def fake_manifest(session: Any, *, item: Any) -> list[Any]:  # noqa: ARG001
        return []

    async def fake_next_no(session: Any, item_id: int) -> int:  # noqa: ARG001
        return 1

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(aes, "_current_content", fake_content)
    monkeypatch.setattr(aes, "_build_attachment_manifest", fake_manifest)
    monkeypatch.setattr(aes, "_next_revision_no", fake_next_no)
    monkeypatch.setattr(aes, "_audit", fake_audit)


@pytest.mark.asyncio
async def test_form_less_revision_generates_no_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 129（DR-008，断言 d）**：`form_id IS NULL` 提交**也不再产生 PDF 文件**。

    原用例（Phase 88 §2.1）断言走附件清单入口并回填 `revision.pdf_version_id == 777`；
    本批起「归档件」改为按当前内容渲染的视图 → **两个写路径入口都不该被调到**，
    `pdf_version_id` 对新数据恒为 None、`archive.current_version_id` 也不被回填。
    """
    _stub_revision_tail(monkeypatch, {})
    seen: dict[str, Any] = {}

    async def boom(*args: Any, **kwargs: Any) -> Any:
        seen["called"] = True
        raise AssertionError("Phase 129：提交不再生成 PDF（写路径入口不该被调）")

    monkeypatch.setattr(form_pdf_service, "generate_attachment_pdf_for_revision", boom)
    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", boom)

    archive = _archive()
    revision = await aes.record_entry_revision(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(form_id=None),
        archive=archive,
        content={},
        change_type=aes.CHANGE_SUBMIT,
        generate_pdf=True,
        pdf_name_hint="附件清单",
    )
    assert seen == {}
    assert revision.pdf_version_id is None
    assert archive.current_version_id is None


@pytest.mark.asyncio
async def test_form_revision_also_generates_no_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**Phase 129（DR-008，断言 d）**：有表材料提交**同样不再产生 PDF 文件**。

    与上面的无表用例配对：本批起两类材料**一视同仁** —— 提交只留 `content_json` 快照，
    PDF 改由读路径按当前内容渲染（两侧入口都不该被调到）。
    """
    _stub_revision_tail(monkeypatch, {})
    seen: dict[str, Any] = {}

    async def boom(*args: Any, **kwargs: Any) -> Any:
        seen["called"] = True
        raise AssertionError("Phase 129：提交不再生成 PDF（写路径入口不该被调）")

    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", boom)
    monkeypatch.setattr(form_pdf_service, "generate_attachment_pdf_for_revision", boom)

    archive = _archive()
    revision = await aes.record_entry_revision(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(form_id=88, form_version_id=8800),
        archive=archive,
        content={},
        change_type=aes.CHANGE_SUBMIT,
        generate_pdf=True,
    )
    assert seen == {}
    assert revision.pdf_version_id is None
    assert archive.current_version_id is None


def test_render_attachment_list_docx_returns_valid_docx() -> None:
    """附件清单 DOCX 渲染：返回 DOCX（zip 魔数 `PK`），含文件名与表头。"""
    from docx import Document

    data = form_pdf_service.render_attachment_list_docx(
        title="附件清单",
        meta={"year_label": "2026-2027", "term_label": "第一学期"},
        attachments=[
            {
                "seq": 1,
                "file_name": "成绩单.pdf",
                "size_text": "2.0 KB",
                "uploaded_by_name": "张三",
                "uploaded_at_text": "2026-10-07 10:00",
            }
        ],
        generated_at=dt.datetime(2026, 10, 7, 10, 0),
    )
    assert data[:2] == b"PK"
    doc = Document(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    cell_text = "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells
    )
    assert "附件清单" in text
    assert "成绩单.pdf" in cell_text
    assert "文件名" in cell_text


def test_size_text_matches_frontend_convention() -> None:
    assert form_pdf_service._size_text(0) == "0 B"
    assert form_pdf_service._size_text(512) == "512 B"
    assert form_pdf_service._size_text(2048) == "2.0 KB"
    assert form_pdf_service._size_text(5 * 1024 * 1024) == "5.0 MB"


def test_new_symbols_exported() -> None:
    """契约：新增符号必须从 `__all__` 导出（否则调用方 import 会挂）。"""
    for name in (
        "is_archive_member",
        "is_project_archive",
        "supports_material_chain",
        "upload_archive_entry_with_file",
    ):
        assert name in aes.__all__
