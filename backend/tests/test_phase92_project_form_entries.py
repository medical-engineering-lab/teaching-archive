"""Phase 92 §7 / §3.3-c：填表型项目档案「+ 新增材料」完成 + 材料绑定表单实例。

对应 `docs/phase92-backlog-fix.md` §D（原 phase92-manual-upload-and-gap-fixes §7）
与 §E（§3.3-b 页签集合 + §3.3-c 实例绑定）：

- `_resolve_archive_form_id`：维护档案 `series_key` → 项目档案 `task_batch.form_ids[0]`
  → 档案既有实例 → `None`（调用方 400「未配置表格」）；
- `add_archive_entry` 支持 PROJECT：建**表绑型**材料，**归属 = 操作人本人**
  （协作人各加自己的；管理员新增也归管理员自己）；
- **§3.3-c**：新建材料时**必须**绑定一份表单实例（`item.form_instance_id`）—— 否则
  「修改」进填报页**无表可填**。由 `create_material` 的开实例分支承担（`form_id` 非空
  且未传 `form_instance_id` → `open_manual_instance`；**每份材料一份独立实例**，不复用）；
- 材料级提交闸门：`_entry_reads` 的 `can_submit` / `can_finalize` 对 PROJECT 恒 False；
  `submit_archive_entry`（含 `finalize_archive_entry` 别名）对 PROJECT → 400「整档提交」。

⚠️ 注意互补性：上面「归属 / `form_id`」那批用例**打桩了 `create_material`** → 它们
**证明不了**实例被创建。§3.3-c 的四条用例**不打桩 `create_material`**（真实跑开实例分支），
正是补这一处装配回归（本仓教训：mock 会把「未装配」掩盖掉）。

本机无 PostgreSQL，全部打桩；pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_entry_service as aes

ARCHIVE_ID = 71
ENTRY_ID = 301
OWNER_ID = 5
CONTRIB_ID = 8
ADMIN_ID = 3

COLLAB = ("maintenance:self:edit",)
CONFIGURE = ("maintenance:configure",)


# --------------------------------------------------------------------------- #
# 最小桩
# --------------------------------------------------------------------------- #
class _ExecResult:
    """支持 `.scalar_one_or_none()` / `.scalars().first()` / `.all()` 的最小结果桩。"""

    def __init__(self, value: Any = None, rows: list[Any] | None = None) -> None:
        self._value = value
        self._rows = list(rows or [])

    def scalar_one_or_none(self) -> Any:
        return self._value

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_ExecResult":
        return self

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _ProjSession:
    """PROJECT「+ 新增材料」专用假 session：

    - `scalar` → 成员判定（`is_archive_member`；非 None = 是成员）；
    - `execute` → 按队列弹出（TaskBatch.form_ids → 档案既有实例）。
    """

    def __init__(
        self,
        *,
        member_id: int | None = None,
        exec_results: list[_ExecResult] | None = None,
    ) -> None:
        self.member_id = member_id
        self._queue = list(exec_results or [])


    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.member_id

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._queue:
            return _ExecResult(None)
        return self._queue.pop(0)


def _principal(*, user_id: int, permissions: tuple[str, ...] = COLLAB) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        roles=["TEACHER"],
        permissions=frozenset(permissions),
        data_scope=DataScope.SELF,
        is_super=False,
        college_id=1,
        department_id=3,
    )


def _project_archive(**over: Any) -> SimpleNamespace:  # noqa: ANN003
    base: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教改项目",
        "archive_no": "P-001",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.DRAFT),
        "lifecycle_status": "active",
        "series_key": None,
        "project_id": 55,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _stub_add_tail(monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any]) -> None:
    """add_archive_entry 建材料尾巴的最小打桩（版本 / 建材料 / 详情 / 事件 / 截止）。"""

    async def fake_version(session: Any, form_id: int) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=form_id * 100)

    async def fake_create(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001, ANN003
        captured.update(kwargs)
        return SimpleNamespace(id=ENTRY_ID)

    async def fake_detail(
        session: Any, *, principal: Any, entry_id: int  # noqa: ARG001, ARG002
    ) -> dict[str, Any]:
        return {"id": entry_id}

    async def fake_emit(
        session: Any, archive_id: int, event: str  # noqa: ARG001, ARG002, ARG003
    ) -> None:
        return None

    async def fake_resolve(
        session: Any, year: int, term: int  # noqa: ARG001, ARG002
    ) -> dt.date:
        return dt.date(2027, 8, 31)

    monkeypatch.setattr("app.services.form_service._active_version", fake_version)
    monkeypatch.setattr(aes, "create_material", fake_create)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(
        "app.services.maintenance_chain_service.resolve_deadline", fake_resolve
    )


# --------------------------------------------------------------------------- #
# §3.1 _resolve_archive_form_id：配置表解析顺序
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_resolve_maintenance_series_key_wins() -> None:
    """① 维护档案：`series_key` 的 `:form=N`（N>0）优先，不打库。"""
    archive = SimpleNamespace(
        id=ARCHIVE_ID,
        archive_type=str(ArchiveType.MAINTENANCE),
        series_key="MAINT:12:form=88",
        project_id=None,
    )
    session = _ProjSession()
    assert await aes._resolve_archive_form_id(session, archive) == 88  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_project_batch_form_ids_first() -> None:
    """② 项目档案（学院下发）：`project_id` → `task_batch.form_ids[0]`。"""
    archive = _project_archive()
    session = _ProjSession(exec_results=[_ExecResult(value=[7, 8])])
    assert await aes._resolve_archive_form_id(session, archive) == 7  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_project_falls_back_to_existing_instance() -> None:
    """③ 项目档案（建档时选了表）：批次无表 → 档案既有 `archive_form_instance` 第一条。"""
    archive = _project_archive()
    session = _ProjSession(exec_results=[_ExecResult(value=[]), _ExecResult(value=9)])
    assert await aes._resolve_archive_form_id(session, archive) == 9  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_project_without_batch_still_checks_instance() -> None:
    """`project_id` 为空（手工建档）→ 跳过批次查询，仍查既有实例。"""
    archive = _project_archive(project_id=None)
    session = _ProjSession(exec_results=[_ExecResult(value=12)])
    assert await aes._resolve_archive_form_id(session, archive) == 12  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_project_nothing_configured_returns_none() -> None:
    """④ 都取不到 → `None`（调用方 400，不静默落空材料）。"""
    archive = _project_archive()
    session = _ProjSession(exec_results=[_ExecResult(value=[]), _ExecResult(value=None)])
    assert await aes._resolve_archive_form_id(session, archive) is None  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# §3.1 add_archive_entry 支持 PROJECT（归属 = 操作人）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_add_entry_project_uses_batch_form_and_operator_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有表项目档案（学院下发）+ 协作人 → 材料 `form_id` = 批次第一张表，
    `user_id` = **协作人自己**（不是负责人）。"""
    archive = _project_archive()
    monkeypatch.setattr(aes, "_load_archive", _async_return(archive))
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    session = _ProjSession(member_id=1, exec_results=[_ExecResult(value=[7, 8])])
    result = await aes.add_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=CONTRIB_ID),
        archive_id=ARCHIVE_ID,
    )
    assert result == {"id": ENTRY_ID}
    assert captured["form_id"] == 7
    assert captured["user_id"] == CONTRIB_ID


@pytest.mark.asyncio
async def test_add_entry_project_non_member_admin_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 191：管理员不是项目成员时不能新增材料。"""
    archive = _project_archive()
    monkeypatch.setattr(aes, "_load_archive", _async_return(archive))
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    session = _ProjSession(exec_results=[_ExecResult(value=[7])])
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=ADMIN_ID, permissions=CONFIGURE),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert captured == {}


@pytest.mark.asyncio
async def test_add_entry_project_uses_instance_form_when_batch_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有表项目档案（建档时选了表，批次无表）→ `form_id` = 既有实例那张。"""
    archive = _project_archive()
    monkeypatch.setattr(aes, "_load_archive", _async_return(archive))
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    session = _ProjSession(
        member_id=1, exec_results=[_ExecResult(value=[]), _ExecResult(value=9)]
    )
    await aes.add_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=OWNER_ID),
        archive_id=ARCHIVE_ID,
    )
    assert captured["form_id"] == 9


@pytest.mark.asyncio
async def test_add_entry_project_without_form_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """未配置表的项目档案 → **400**「该档案未配置表格」，不落任何材料。"""
    archive = _project_archive()
    monkeypatch.setattr(aes, "_load_archive", _async_return(archive))
    captured: dict[str, Any] = {}
    _stub_add_tail(monkeypatch, captured)

    session = _ProjSession(member_id=1, exec_results=[_ExecResult(value=[]), _ExecResult(value=None)])
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=CONTRIB_ID),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "未配置表格" in exc.value.message
    assert captured == {}  # 400 在建材料之前抛出 → 没有落任何材料


# --------------------------------------------------------------------------- #
# §3.2 材料级提交闸门
# --------------------------------------------------------------------------- #
def _async_return(value: Any) -> Any:
    async def _f(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


@pytest.mark.asyncio
async def test_submit_entry_rejected_for_project(monkeypatch: pytest.MonkeyPatch) -> None:
    """`POST /archive-entries/{id}/submit` 对 PROJECT → 400「整档提交」。"""
    archive = _project_archive()
    item = SimpleNamespace(id=ENTRY_ID, user_id=OWNER_ID)

    async def fake_load(session: Any, entry_id: int) -> Any:  # noqa: ARG001, ARG002
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)
    with pytest.raises(BusinessError) as exc:
        await aes.submit_archive_entry(
            _ProjSession(),  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "整档提交" in exc.value.message


@pytest.mark.asyncio
async def test_finalize_entry_alias_rejected_for_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """兼容别名 `POST /archive-entries/{id}/finalize` 同样被挡（同一个闸门）。"""
    archive = _project_archive()
    item = SimpleNamespace(id=ENTRY_ID, user_id=OWNER_ID)

    async def fake_load(session: Any, entry_id: int) -> Any:  # noqa: ARG001, ARG002
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)
    with pytest.raises(BusinessError) as exc:
        await aes.finalize_archive_entry(
            _ProjSession(),  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),
            entry_id=ENTRY_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "整档提交" in exc.value.message


# --------------------------------------------------------------------------- #
# §3.2 _entry_reads 能力位：PROJECT 的 can_submit / can_finalize 恒 False
# --------------------------------------------------------------------------- #
def _entry_reads_item(**over: Any) -> SimpleNamespace:  # noqa: ANN003
    base: dict[str, Any] = {
        "id": 11,
        "archive_id": ARCHIVE_ID,
        "user_id": OWNER_ID,
        "form_id": 7,
        "form_instance_id": 21,
        "year": 2026,
        "term": 1,
        "status": "draft",
        "deadline": None,
        "remark": None,
        "title": "材料A",
        "entry_no": None,
        "submitted_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _entry_reads_session(
    *,
    members: list[Any],
    with_member_scope: bool = True,
    member_scope: list[Any] | None = None,
    latest_revisions: list[Any] | None = None,
) -> Any:
    """按 `_entry_reads` 的查询顺序排队列（与 phase91 同款）：
    0. **Phase 100 §2/§3** 当前人的项目成员身份（`project_member_read_scope`）——
       ⚠️ 该查询**只对项目档案**发生（维护 / 手工档案在函数里早退，不查库），
       故维护档案用例要传 `with_member_scope=False` 去掉这一格，否则队列整体错位。
    1. revision counts  2. latest revisions  3. attachment counts  4. ArchiveMember rows。"""
    results = [
        _ExecResult(rows=[(11, 1)]),
        _ExecResult(rows=list(latest_revisions or [])),
        _ExecResult(rows=[]),
        _ExecResult(rows=list(members)),
    ]
    if with_member_scope:
        results.insert(0, _ExecResult(rows=list(member_scope or [])))
    return _QueueSession(results=results)


class _QueueSession:
    def __init__(self, results: list[_ExecResult]) -> None:
        self._queue = list(results)

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._queue:
            return _ExecResult(rows=[])
        return self._queue.pop(0)


def test_entry_reads_project_blocks_submit_but_keeps_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案材料行：`can_submit` / `can_finalize` 恒 False（能力位与 400 闸门同源），
    `can_edit` **不受影响**（「修改」进填报页的入口要保留）。"""
    monkeypatch.setattr(
        aes.user_repository,
        "user_labels",
        _async_return({OWNER_ID: ("wang", "王老师")}),
    )
    item = _entry_reads_item()
    archive = _project_archive()
    member = SimpleNamespace(
        id=31, archive_id=ARCHIVE_ID, user_id=OWNER_ID, role="OWNER", status="pending"
    )
    session = _entry_reads_session(members=[member])

    rows = asyncio.run(
        aes._entry_reads(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),
            archive=archive,
            items=[item],
        )
    )
    assert rows[0]["can_submit"] is False
    assert rows[0]["can_finalize"] is False
    assert rows[0]["can_edit"] is True
    assert rows[0]["member_status"] == "pending"


def test_entry_reads_maintenance_submit_capability_not_regressed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归：维护档案的材料级提交能力位**不受** PROJECT 闸影响（归档态才关）。"""
    monkeypatch.setattr(
        aes.user_repository,
        "user_labels",
        _async_return({OWNER_ID: ("wang", "王老师")}),
    )
    item = _entry_reads_item()
    archive = SimpleNamespace(**{**_project_archive().__dict__})
    archive.archive_type = str(ArchiveType.MAINTENANCE)
    session = _entry_reads_session(members=[], with_member_scope=False)

    rows = asyncio.run(
        aes._entry_reads(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),
            archive=archive,
            items=[item],
        )
    )
    assert rows[0]["can_submit"] is True
    assert rows[0]["can_finalize"] is True


def test_entry_reads_keeps_latest_submitted_pdf_after_draft_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """保存草稿没有 PDF 时，下载仍指向最近一次已提交材料 PDF。"""
    monkeypatch.setattr(
        aes.user_repository,
        "user_labels",
        _async_return({OWNER_ID: ("wang", "王老师")} ),
    )
    revisions = [
        SimpleNamespace(
            id=902,
            maintenance_item_id=11,
            revision_no=2,
            change_type="save",
            pdf_version_id=None,
            created_by=OWNER_ID,
            created_at=dt.datetime(2026, 1, 2, tzinfo=dt.UTC),
        ),
        SimpleNamespace(
            id=901,
            maintenance_item_id=11,
            revision_no=1,
            change_type="submit",
            pdf_version_id=881,
            created_by=OWNER_ID,
            created_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
        ),
    ]
    archive = SimpleNamespace(**{**_project_archive().__dict__})
    archive.archive_type = str(ArchiveType.MAINTENANCE)
    archive.status = "submitted"
    rows = asyncio.run(
        aes._entry_reads(
            _entry_reads_session(members=[], with_member_scope=False, latest_revisions=revisions),
            principal=_principal(user_id=OWNER_ID),
            archive=archive,
            items=[_entry_reads_item()],
        )
    )
    assert rows[0]["current_revision_no"] == 2
    assert rows[0]["pdf_version_id"] == 881


def test_entry_reads_project_owner_falls_back_to_archive_current_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案负责人：材料 revision 没有 pdf_version_id 时，材料行回落整档 PDF。"""
    monkeypatch.setattr(
        aes.user_repository,
        "user_labels",
        _async_return({OWNER_ID: ("wang", "王老师")}),
    )
    revision = SimpleNamespace(
        id=828,
        maintenance_item_id=11,
        revision_no=1,
        change_type="save",
        pdf_version_id=None,
        created_by=OWNER_ID,
        created_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
    )
    member = SimpleNamespace(
        id=31, archive_id=ARCHIVE_ID, user_id=OWNER_ID, role="OWNER", status="pending"
    )
    session = _entry_reads_session(
        members=[member],
        member_scope=[("OWNER", "pending")],
        latest_revisions=[revision],
    )
    archive = _project_archive(current_version_id=340)

    rows = asyncio.run(
        aes._entry_reads(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=OWNER_ID),
            archive=archive,
            items=[_entry_reads_item()],
        )
    )
    assert rows[0]["pdf_version_id"] == 340
    assert rows[0]["can_download"] is True


def test_entry_reads_project_contributor_does_not_get_archive_pdf_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案协作人：即使整档有 PDF，也不能借材料行回落到整档版本。"""
    monkeypatch.setattr(
        aes.user_repository,
        "user_labels",
        _async_return({CONTRIB_ID: ("li", "李老师")}),
    )
    revision = SimpleNamespace(
        id=829,
        maintenance_item_id=11,
        revision_no=1,
        change_type="save",
        pdf_version_id=None,
        created_by=CONTRIB_ID,
        created_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
    )
    member = SimpleNamespace(
        id=32,
        archive_id=ARCHIVE_ID,
        user_id=CONTRIB_ID,
        role="CONTRIBUTOR",
        status="ready",
    )
    session = _entry_reads_session(
        members=[member],
        member_scope=[("CONTRIBUTOR", "ready")],
        latest_revisions=[revision],
    )
    archive = _project_archive(current_version_id=340)

    rows = asyncio.run(
        aes._entry_reads(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=CONTRIB_ID),
            archive=archive,
            items=[_entry_reads_item(user_id=CONTRIB_ID)],
        )
    )
    assert rows[0]["pdf_version_id"] is None


# --------------------------------------------------------------------------- #
# §3.3-c 新建 PROJECT 材料时补齐表单实例（材料 ↔ 实例 1:1，不复用）
# --------------------------------------------------------------------------- #
async def _async_none(*args: Any, **kwargs: Any) -> None:  # noqa: ANN002, ANN003
    return None


class _CreateSession:
    """真实 `create_material` / `open_manual_instance` 路径的最小假 session。

    - `add` 收对象、`flush` **补自增 id** —— 服务层在 `flush()` 之后才会 `int(item.id)`；
    - `scalar` 走队列（`open_manual_instance` 取 `max(seq)`）；
    - `get` 返回表对象（`_get_form_or_404` 用）。
    """

    def __init__(self, *, scalars: list[Any] | None = None, form: Any = None) -> None:
        self._scalars = list(scalars or [])
        self._form = form
        self.added: list[Any] = []
        self._next_id = 900

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                self._next_id += 1
                obj.id = self._next_id

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalars.pop(0) if self._scalars else None

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._form

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return _ExecResult(None)


class _ProjCreateSession(_ProjSession):
    """`_ProjSession`（成员判定 + execute 队列）+ 建材料所需的 `add` / `flush` / `get`（端到端用）。"""

    def __init__(self, **kw: Any) -> None:  # noqa: ANN003
        super().__init__(**kw)
        self.added: list[Any] = []
        self._next_id = 900

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                self._next_id += 1
                obj.id = self._next_id

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        """`create_material` 取表名用（`session.get(ArchiveForm, form_id)`）；
        本条只验实例回填、不验标题 → 返回 `None`（与姊妹桩 `_CreateSession` 缺省同款）。"""
        return None


def _stub_open_instance(
    monkeypatch: pytest.MonkeyPatch,
    captured: dict[str, Any],
    *,
    instance_id: int = 777,
    version_id: int = 55,
) -> None:
    """打桩 `form_service.open_manual_instance`，并把入参捕进 `captured`。"""

    async def fake_open(session: Any, **kwargs: Any) -> Any:  # noqa: ANN003, ARG001
        captured.update(kwargs)
        return SimpleNamespace(id=instance_id, version_id=version_id)

    monkeypatch.setattr("app.services.form_service.open_manual_instance", fake_open)


@pytest.mark.asyncio
async def test_create_material_project_opens_instance_and_backfills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§3.3-c：`create_material` 对**项目档案**同样开一份新实例并回填
    `item.form_instance_id`（与维护档案**同一条路径** —— 该分支档案类型无关）。

    实例的归属成员 = **材料归属人**（PROJECT 下即操作人本人，见 §D.2-2）。
    """
    archive = _project_archive()
    captured: dict[str, Any] = {}
    _stub_open_instance(monkeypatch, captured)
    monkeypatch.setattr(aes, "_audit", _async_none)
    session = _CreateSession()

    item = await aes.create_material(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=CONTRIB_ID),
        archive=archive,  # type: ignore[arg-type]
        user_id=CONTRIB_ID,
        form_id=7,
        form_version_id=700,
        title="材料A",
    )
    assert item.form_instance_id == 777  # 实例已回填（否则填报页无表可填）
    assert item.form_id == 7
    assert captured["archive_id"] == ARCHIVE_ID
    assert captured["form_id"] == 7
    assert captured["member_user_id"] == CONTRIB_ID  # 实例挂在材料归属人下
    assert captured["created_by"] == CONTRIB_ID
    assert captured["year"] == 2026
    assert captured["term"] == 0


@pytest.mark.asyncio
async def test_create_material_keeps_existing_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已有 `form_instance_id`（手动上传建档 / 存量材料）→ **不再**开新实例（幂等）。"""
    archive = _project_archive()
    captured: dict[str, Any] = {}
    _stub_open_instance(monkeypatch, captured)
    monkeypatch.setattr(aes, "_audit", _async_none)
    session = _CreateSession()

    item = await aes.create_material(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=CONTRIB_ID),
        archive=archive,  # type: ignore[arg-type]
        user_id=CONTRIB_ID,
        form_id=7,
        form_instance_id=888,
    )
    assert item.form_instance_id == 888
    assert captured == {}  # open_manual_instance 未被调用


@pytest.mark.asyncio
async def test_open_manual_instance_is_project_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`open_manual_instance` 只吃 `archive_id`，对项目档案无障碍：

    新实例 `member_user_id` = 材料归属人、`version_id` = 该表当前版本、
    `seq = max(seq) + 1`（同一档案 + 同一表 + 同一成员**可有多份**）。
    """

    from app.services import form_service

    async def fake_version(session: Any, form_id: int) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=900, form_id=form_id)

    monkeypatch.setattr("app.services.form_service._active_version", fake_version)
    session = _CreateSession(
        scalars=[None],  # max(seq) → None → next_seq = 1
        form=SimpleNamespace(id=7, name="教改申报表", status=1),
    )

    instance = await form_service.open_manual_instance(
        session,  # type: ignore[arg-type]
        archive_id=ARCHIVE_ID,
        form_id=7,
        year=2026,
        term=0,
        college_id=1,
        department_id=3,
        created_by=CONTRIB_ID,
        member_user_id=CONTRIB_ID,
    )
    assert instance.archive_id == ARCHIVE_ID
    assert instance.form_id == 7
    assert instance.member_user_id == CONTRIB_ID
    assert instance.version_id == 900
    assert instance.year == 2026
    assert instance.seq == 1


@pytest.mark.asyncio
async def test_add_entry_project_end_to_end_binds_form_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§3.3-c 端到端：`add_archive_entry`（PROJECT → 管理档）→ **真实** `create_material`
    → 建出的材料**带回 `form_instance_id`**。

    与上面「打桩 `create_material`」那批用例互补：那些只验 `form_id` / 归属，
    本条验**实例真的被创建并回填**（否则「修改」进填报页填不进去）。

    用管理档（`maintenance:configure` 本教室）→ `can_add_entry` 不查成员表，
    `execute` 队列只被 `_resolve_archive_form_id` 消费一次。
    """
    archive = _project_archive()
    monkeypatch.setattr(aes, "_load_archive", _async_return(archive))
    monkeypatch.setattr(aes, "_audit", _async_none)
    monkeypatch.setattr(aes, "_emit", _async_none)
    monkeypatch.setattr(aes, "get_entry_detail", _async_return({"id": ENTRY_ID}))
    monkeypatch.setattr(
        "app.services.maintenance_chain_service.resolve_deadline",
        _async_return(dt.date(2027, 8, 31)),
    )
    monkeypatch.setattr(
        "app.services.form_service._active_version",
        _async_return(SimpleNamespace(id=700)),
    )
    captured: dict[str, Any] = {}
    _stub_open_instance(monkeypatch, captured)

    session = _ProjCreateSession(member_id=1, exec_results=[_ExecResult(value=[7, 8])])
    result = await aes.add_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=ADMIN_ID, permissions=CONFIGURE),
        archive_id=ARCHIVE_ID,
    )
    assert result == {"id": ENTRY_ID}
    items = [obj for obj in session.added if isinstance(obj, aes.MaintenanceItem)]
    assert len(items) == 1
    assert items[0].form_id == 7
    assert items[0].form_instance_id == 777  # ← 本条的落点：实例已回填
    assert items[0].user_id == ADMIN_ID  # 归属 = 操作人本人（§D.2-2）
    assert captured["archive_id"] == ARCHIVE_ID
    assert captured["form_id"] == 7
    assert captured["member_user_id"] == ADMIN_ID
