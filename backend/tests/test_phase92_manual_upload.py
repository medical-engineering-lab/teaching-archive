"""Phase 92 §A / §G：手动上传 = **只登记**（必须选表）+ 标准完成流程。

对应 docs/phase92-backlog-fix.md §A.4 与 §G：

- §G **必须选表**：`file` 与 `form_id` 皆缺 → 400「请选择表格」（§A 的「空档案起步」已下线）；
- §G 选表建档 → 草稿档案 + 一份表单实例 + 一条挂在实例上的材料（`form_instance_id` 非空）；
- 选文件 → 建档 + 首个文件版本（`create_archive` 仍支持，供内部 / 存量通道）；
- `archive_type=MAINTENANCE` → 400「维护档案请通过维护流程创建」（防绕过前端）；
- 内部建档路径回归：项目建档（`allow_plain=True`、payload 不带 archive_type）**不受影响**。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import ArchiveMember
from app.models.enums import ArchiveType, DataScope
from app.repositories import archive_repository
from app.schemas.archives import ArchiveCreate
from app.services import archive_service

MAINTENANCE_400_MSG = "维护档案请通过维护流程创建"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _async_return(value):
    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="admin",
        real_name="管理员",
        roles=["SUPER_ADMIN"],
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
        college_id=1,
        department_id=2,
    )


def _payload(**over) -> ArchiveCreate:  # noqa: ANN003
    base = dict(
        name="手工档案",
        category_id=1,
        college_id=1,
        department_id=2,
        year=2026,
        responsible_user_id=4,
    )
    base.update(over)
    return ArchiveCreate(**base)


class _FakeSession:
    def __init__(self) -> None:
        self.flushed = 0
        # Phase 136：捕获 `session.add(...)`（断言建档补了 OWNER 成员行）
        self.added: list = []

    def add(self, obj) -> None:  # noqa: ANN001
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _wire_create(monkeypatch: pytest.MonkeyPatch) -> dict:  # noqa: ANN001
    """打掉 create_archive 全部 DB 协作者，捕获关键调用。"""
    captured: dict = {
        "versions": [],
        "create_kwargs": {},
        "code_kwargs": {},
        "audits": [],
        # Phase 240：`ATTACHMENT_ONLY` + 无表的建档会顺手铺一条材料，
        # 这里同样打桩（本文件测的是 `archive_member` OWNER 行，不是材料本身）。
        "materials": [],
    }

    async def _create_material(session, **kwargs):  # noqa: ANN001, ANN003
        captured["materials"].append(kwargs)
        return SimpleNamespace(id=9001, **kwargs)

    async def _new_archive(session, **kwargs):  # noqa: ANN001, ANN003
        captured["create_kwargs"] = kwargs
        return SimpleNamespace(
            id=301,
            archive_no=kwargs.get("archive_no"),
            name=kwargs.get("name"),
            category_id=kwargs.get("category_id"),
            college_id=kwargs.get("college_id"),
            department_id=kwargs.get("department_id"),
            year=kwargs.get("year"),
            task_item_id=kwargs.get("task_item_id"),
            status=kwargs.get("status"),
            archive_type="MAINTENANCE",  # 模拟列默认值（server_default）
            archive_mode="FORM_AND_ATTACHMENT",
            current_version_id=None,
        )

    async def _create_version(session, **kwargs):  # noqa: ANN001, ANN003
        captured["versions"].append(kwargs)
        return SimpleNamespace(id=55)

    async def _generate_archive_no(session, **kwargs):  # noqa: ANN001, ANN003
        captured["code_kwargs"] = kwargs
        return "M-2026-0001"

    async def _audit(session, principal, op_type, **kwargs):  # noqa: ANN001, ANN002, ANN003
        captured["audits"].append({"op_type": op_type, **kwargs})

    monkeypatch.setattr(archive_repository, "create", _new_archive)
    from app.repositories import archive_file_repository

    monkeypatch.setattr(archive_file_repository, "create_version", _create_version)
    monkeypatch.setattr(archive_service, "_resolve_department", _async_return((2, "ROOM")))
    monkeypatch.setattr(archive_service, "_config", _async_return({}))
    monkeypatch.setattr(
        archive_service,
        "_resolve_create_scope",
        _async_return((SimpleNamespace(allowed_extensions=None), [])),
    )
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _async_return(False))
    monkeypatch.setattr(archive_service, "_duplicate_hint", _async_return(None))
    monkeypatch.setattr(archive_service, "_audit", _audit)
    monkeypatch.setattr(archive_service, "_emit_archives", _async_return(None))

    from app.services import archive_code_service

    monkeypatch.setattr(
        archive_code_service, "theme_code_for_category", _async_return("M")
    )
    monkeypatch.setattr(archive_code_service, "generate_archive_no", _generate_archive_no)

    # Phase 240：建档链新增「文件上传类 → 铺一条无表材料」分支，同样打掉
    from app.services import archive_entry_service

    monkeypatch.setattr(archive_entry_service, "create_material", _create_material)
    return captured


# --------------------------------------------------------------------------- #
# 400：维护档案只能由维护链生成（gate 在任何 DB 访问之前，无需打桩）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_manual_create_rejects_maintenance_type() -> None:
    with pytest.raises(BusinessError) as exc:
        await archive_service.create_archive(
            _FakeSession(),
            principal=_principal(),
            payload=_payload(archive_type="MAINTENANCE"),
            file=None,
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.message == MAINTENANCE_400_MSG


@pytest.mark.asyncio
async def test_manual_create_rejects_maintenance_type_even_with_file() -> None:
    """带了文件也一样拒——类型闸优先于内容闸。"""

    class _Reader:
        pass

    with pytest.raises(BusinessError) as exc:
        await archive_service.create_archive(
            _FakeSession(),
            principal=_principal(),
            payload=_payload(archive_type="MAINTENANCE"),
            file=_Reader(),  # type: ignore[arg-type]
            meta={},
        )
    assert exc.value.message == MAINTENANCE_400_MSG


# --------------------------------------------------------------------------- #
# 空档案起步：两者都缺放行
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_manual_create_requires_form_or_file() -> None:
    """Phase 92 §G：手动通道**必须选表** —— 文件与 `form_id` 皆缺 → 400「请选择表格」。

    该闸在任何 DB 访问之前（与类型闸同层），故无需打桩。
    """
    with pytest.raises(BusinessError) as exc:
        await archive_service.create_archive(
            _FakeSession(),
            principal=_principal(),
            payload=_payload(),
            file=None,
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.message == "请选择表格"


@pytest.mark.asyncio
async def test_manual_create_with_form_id_opens_instance_and_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 92 §G：选表建档 → 草稿档案 + 一份表单实例 + 一条挂在该实例上的材料。"""
    captured = _wire_create(monkeypatch)
    calls: dict = {}

    async def _open_instance(session, **kwargs):  # noqa: ANN001, ANN003
        calls["open"] = kwargs
        return SimpleNamespace(id=640)

    from app.services import form_service

    monkeypatch.setattr(form_service, "open_manual_instance", _open_instance)

    from app.services import archive_entry_service

    async def _create_material(session, **kwargs):  # noqa: ANN001, ANN003
        calls["material"] = kwargs
        return SimpleNamespace(id=9)

    monkeypatch.setattr(archive_entry_service, "create_material", _create_material)

    created = await archive_service.create_archive(
        _FakeSession(),
        principal=_principal(),
        payload=_payload(),
        file=None,
        meta={},
        form_id=7,
        term=1,
    )
    assert created.archive_id == 301
    assert created.form_instance_id == 640
    # 实例按所选表 / 学年 / 学期开
    assert calls["open"]["form_id"] == 7
    assert calls["open"]["year"] == 2026
    assert calls["open"]["term"] == 1
    # 材料与实例同源（否则「有实例无材料」提交时报找不到材料）
    assert calls["material"]["form_id"] == 7
    assert calls["material"]["form_instance_id"] == 640
    # 建档落 draft + 手工通道编号 kind=M（且编号带表）
    assert captured["create_kwargs"]["status"] == "draft"
    assert captured["code_kwargs"]["kind"] == "M"
    assert captured["code_kwargs"]["form_id"] == 7


@pytest.mark.asyncio
async def test_manual_create_with_file_creates_first_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _wire_create(monkeypatch)

    stored = SimpleNamespace(
        original_name="大纲.pdf",
        storage_name="uuid.pdf",
        storage_path="original/2026/10/uuid.pdf",
        storage_backend="local",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=3,
        md5="0" * 32,
        sha256="1" * 64,
        conversion_status="not_required",
    )

    class _Reader:
        pass

    async def _store_upload(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return stored

    from app.services import file_service

    monkeypatch.setattr(file_service, "store_upload", _store_upload)
    from app.repositories import archive_file_repository as _afr

    monkeypatch.setattr(
        _afr,
        "create_file",
        _async_return(SimpleNamespace(id=99)),
    )

    created = await archive_service.create_archive(
        _FakeSession(),
        principal=_principal(),
        payload=_payload(),
        file=_Reader(),  # type: ignore[arg-type]
        meta={},
    )
    assert created.archive_id == 301
    assert created.version_id == 55
    assert created.file_id == 99
    assert len(captured["versions"]) == 1
    assert captured["versions"][0]["file_id"] == 99
    assert captured["create_kwargs"]["status"] == "draft"


# --------------------------------------------------------------------------- #
# 内部建档路径回归：项目建档（allow_plain=True、payload 不带 archive_type）不受影响
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_internal_project_create_not_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _wire_create(monkeypatch)
    created = await archive_service.create_archive(
        _FakeSession(),
        principal=_principal(),
        payload=_payload(),  # maintenance_chain_service 建项目档案：payload 无 archive_type
        file=None,
        meta={},
        allow_plain=True,
    )
    assert created.archive_id == 301
    assert captured["code_kwargs"]["kind"] == "P"


# --------------------------------------------------------------------------- #
# 源码审查：gate 顺序（类型闸在前）+ 「请上传文件或选择在线表格」旧闸已删
# --------------------------------------------------------------------------- #
def test_source_gate_order() -> None:
    import inspect

    src = inspect.getsource(archive_service.create_archive)
    gate_pos = src.find("维护档案请通过维护流程创建")
    assert gate_pos > 0
    assert "请上传文件或选择在线表格" not in src
    # Phase 92 §G：新增「必须选表」闸，排在类型闸之后，且**只对非 allow_plain 通道**生效
    form_gate = 'raise bad_request("请选择表格", ErrorCode.INVALID_PARAMETER)'
    assert src.find(form_gate) > gate_pos
    # Phase 96 §0-2：「不要表格」建档（`archive_mode=ATTACHMENT_ONLY`）是**第二条合法无表路径**
    # —— 栏目由弹窗「栏目」下拉提供 `category_id`；故 §G 的「必须选表」闸新增
    # `and not attachment_only` 例外，**仅此一个通道**放开（其余无表请求仍 400）。
    assert 'attachment_only = requested_mode == "ATTACHMENT_ONLY"' in src
    assert "if file is None and form_id is None and not allow_plain and not attachment_only:" in src


# --------------------------------------------------------------------------- #
# Phase 136：手工建档（Phase 92 §A 起恒 PROJECT）必须补 **1 行 OWNER** 成员
# 真源 = `archive_member.role='OWNER'`（Phase 69）；`responsible_user_id` 是镜像。
# --------------------------------------------------------------------------- #
def _owner_rows(session: _FakeSession) -> list:
    return [m for m in session.added if isinstance(m, ArchiveMember)]


@pytest.mark.asyncio
async def test_manual_project_create_writes_exactly_one_owner_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """① PROJECT + 负责人 → **恰好 1 行** OWNER。"""
    _wire_create(monkeypatch)
    session = _FakeSession()
    created = await archive_service.create_archive(
        session,
        principal=_principal(),
        payload=_payload(archive_type="PROJECT", responsible_user_id=4),
        file=None,
        meta={},
        # 「不要表格」是第二条合法无表路径，省掉为「必须选表」闸补的一整套桩
        archive_mode="ATTACHMENT_ONLY",
    )
    assert created.archive_id == 301
    rows = _owner_rows(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.archive_id == 301
    assert row.user_id == 4
    assert row.role == "OWNER"
    assert row.status == "pending"
    assert row.assigned_scope == []


@pytest.mark.asyncio
async def test_manual_project_create_without_owner_skips_member_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """② PROJECT 但负责人为空 → **0 行**。

    `ArchiveCreate.responsible_user_id` 本就是 `Field(ge=1)` 必填，故这里用
    `model_copy(update=...)` 绕过校验构造 —— 钉的是实现里的**防御性双闸**，
    不是可达路径（可达性由 schema 保证）。
    """
    _wire_create(monkeypatch)
    session = _FakeSession()
    payload = _payload(archive_type="PROJECT").model_copy(
        update={"responsible_user_id": None}
    )
    created = await archive_service.create_archive(
        session,
        principal=_principal(),
        payload=payload,
        file=None,
        meta={},
        archive_mode="ATTACHMENT_ONLY",
    )
    assert created.archive_id == 301
    assert _owner_rows(session) == []


@pytest.mark.asyncio
async def test_internal_project_create_still_writes_no_owner_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """③ 回归（防双写）：链式建档 `allow_plain=True` + payload **无 archive_type** → 0 行。"""
    _wire_create(monkeypatch)
    session = _FakeSession()
    created = await archive_service.create_archive(
        session,
        principal=_principal(),
        payload=_payload(),  # maintenance_chain_service 建项目档案：payload 无 archive_type
        file=None,
        meta={},
        allow_plain=True,
        code_kind="P",
    )
    assert created.archive_id == 301
    assert _owner_rows(session) == []


@pytest.mark.asyncio
async def test_project_archive_for_member_still_403_without_member_row() -> None:
    """④ 反向：`_project_archive_for_member` 对「无成员行」**仍** 403（判据不许被顺手放宽）。"""
    from app.services import maintenance_chain_service as mcs

    archive = SimpleNamespace(id=691, deleted_at=None, archive_type=ArchiveType.PROJECT)

    class _ProbeSession:
        async def get(self, model, pk):  # noqa: ANN001, ANN201
            return archive

        async def scalar(self, stmt):  # noqa: ANN001, ANN201
            return None

    outsider = Principal(
        user_id=99,
        username="outsider",
        real_name="外部人",
        roles=[],
        permissions=frozenset(),
        data_scope=DataScope.SELF,
        is_super=False,
        college_id=1,
        department_id=2,
    )
    with pytest.raises(BusinessError) as exc:
        await mcs._project_archive_for_member(  # noqa: SLF001
            _ProbeSession(), principal=outsider, archive_id=691
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


def test_submit_gates_count_only_non_owner_members() -> None:
    """⑤ 提交闸门回归：OWNER 行（即便 `status='pending'`）**不**阻断提交。

    `submit_archive` 与 `owner_submit_project` 都只把「非 OWNER 且未 ready」当未完成
    —— 本批新写的 OWNER 行 `status='pending'` 因此不会被算作待办。
    """
    import inspect

    from app.services import maintenance_chain_service as mcs

    needle = 'm.role != "OWNER" and m.status != "ready"'
    assert inspect.getsource(archive_service.submit_archive).count(needle) >= 1
    assert inspect.getsource(mcs.owner_submit_project).count(needle) >= 1
