"""Phase 64：维护档案「一个逻辑档案 + 多个年度记录 + 多个内容版本」回归。

口径（见 `docs/phase64-maintenance-archive-rework.md`）：

```
一个 archive（series_key 稳定，长期维护）
  └── 多个 maintenance_item（年度记录：2026 / 2027 / 2028）
         └── 多个 archive_revision（每次保存/回退/附件变动新增一条，永不覆盖）
```

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），因此全部用
**打桩 session + monkeypatch** 验证服务层口径，不依赖真实数据库：

- 同一负责人 + 同栏目 + 同表 → 同一个 `series_key`（年份不参与分组）；
- 新增年度**不创建新 archive**；
- 维护档案保存**不写审核字段**（`review_kind` / `status` 不动），只新增 revision；
- 每次保存 revision 号递增；回退**新增** revision、**不删除**后续版本；
- 附件删除是**软删除**（不物理删文件），回退后附件清单与目标 revision 一致；
- PDF 从 revision 的 `content_json` 渲染（不是最新在线表格数据）；
- 维护档案的 5 个审核入口一律 400；项目 / 手工上传档案**不受影响**。

真机验收（需要 PostgreSQL）见文档 §6「最终验收场景」，本文件不含 DB 集成用例。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive, ArchiveRevision
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.form import ArchiveForm, ArchiveFormAttachment, ArchiveFormVersion
from app.models.maintenance import MaintenanceItem
from app.repositories import (
    archive_file_repository,
    audit_repository,
    user_repository,
)
from app.services import archive_entry_service, archive_service, conversion_engine, form_service
from app.services import form_pdf_service, task_service

# 本文件同时含同步（纯函数 / 权限矩阵）与异步（打桩 session）用例，而 pytest-asyncio
# 处于严格模式：异步用例逐个 `@pytest.mark.asyncio`，不用模块级 pytestmark
# （否则同步用例会被刷「不是协程函数」的告警）。

ENTRY_ID = 701
ARCHIVE_ID = 151
INSTANCE_ID = 187
OWNER_ID = 9
ADMIN_ID = 5


# --------------------------------------------------------------------------- #
# 打桩
# --------------------------------------------------------------------------- #
class _ExecResult:
    """`session.execute(...)` 的返回值：同时支持 scalar / scalars().all() 用法。"""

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
    """只实现被测代码真正用到的会话方法；`flush` 顺带给新对象分配 id。"""

    def __init__(self, *results: _ExecResult) -> None:
        self.queue = list(results)
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0
        self.get_map: dict[tuple[Any, int], Any] = {}
        self.last_stmt: Any = None
        self.stmts: list[Any] = []
        self._next_id = 9000

    def _alloc(self) -> int:
        self._next_id += 1
        return self._next_id

    def queue_exec(self, result: _ExecResult) -> None:
        self.queue.append(result)

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    def sql_texts(self) -> list[str]:
        return [str(stmt.compile(dialect=postgresql.dialect())).lower() for stmt in self.stmts]

    async def execute(self, stmt: Any) -> _ExecResult:
        self.last_stmt = stmt
        self.stmts.append(stmt)
        return self.queue.pop(0) if self.queue else _ExecResult()

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = self._alloc()

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._alloc()

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        """Phase 97 §3.5：`cancel_archive_entry` 增加了「至少留 1 条材料」计数查询。

        恒返回 2（足量），不记录到 `stmts`，避免影响既有语句序断言。
        """
        return 2


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
    college_id: int | None = 1,
    department_id: int | None = 3,
    data_scope: DataScope = DataScope.SELF,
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
        "name": "教学活动",
        "archive_no": f"MAINT-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": "archived",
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
        "form_instance_id": None,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


def _revision(**overrides: Any) -> ArchiveRevision:
    values: dict[str, Any] = {
        "id": 3301,
        "archive_id": ARCHIVE_ID,
        "maintenance_item_id": ENTRY_ID,
        "revision_no": 1,
        "change_type": "save",
        "content_json": {"rows": [{"title": "v1"}]},
        "attachment_manifest_json": [],
        "created_by": OWNER_ID,
    }
    values.update(overrides)
    return ArchiveRevision(**values)


@pytest.fixture(autouse=True)
def _silence_audit_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """审计与实时信号在单测里只做登记，不落库、不推送。"""

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)


# --------------------------------------------------------------------------- #
# 1) 逻辑档案：series_key（Phase 72：带 year —— 不同年 = 不同档案）
# --------------------------------------------------------------------------- #
def test_series_key_differs_across_years() -> None:
    """Phase 72 §5.3：`series_key` **带 year** —— 同维度不同年 → 不同档案。"""
    key_2026 = archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=7, year=2026
    )
    key_2027 = archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=7, year=2027
    )

    assert key_2026 != key_2027  # 不同年 = 不同档案
    assert key_2026.endswith(":year=2026")
    # 同年同维度保持稳定（幂等保留）
    assert archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=7, year=2026
    ) == key_2026
    # 任一维度变化即换组
    assert archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=9, category_id=12, form_id=8, year=2026
    ) != key_2026
    assert archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=10, category_id=12, form_id=7, year=2026
    ) != key_2026
    assert archive_entry_service.build_series_key(
        college_id=2, department_id=3, owner_user_id=9, category_id=12, form_id=7, year=2026
    ) != key_2026


@pytest.mark.asyncio
async def test_get_or_create_series_reuses_existing_archive() -> None:
    """已存在同 `series_key` 的档案 → 直接复用，**不新建**。"""
    existing = _archive()
    session = _FakeSession(_ExecResult(scalar=existing))

    found = await archive_entry_service.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=OWNER_ID,
        category_id=12,
        form_id=7,
        year=2027,
        name="教学活动",
    )

    assert found is existing
    assert session.added == []
    sql = str(session.last_stmt.compile(dialect=postgresql.dialect())).lower()
    assert "series_key" in sql
    assert "deleted_at is null" in sql


@pytest.mark.asyncio
async def test_get_or_create_series_creates_single_archive_with_series_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """首次建档：只新增 **一个** archive，带 `series_key` 与 `lifecycle_status=active`。"""
    session = _FakeSession(_ExecResult(scalar=None))

    # Phase 101 §B：新档案编号统一 `M-`（走 archive_code_service 唯一入口）。
    async def fake_archive_no(sess: Any, **kwargs: Any) -> str:  # noqa: ANN001, ARG001
        return "M-1-3-S1-202600-9"

    monkeypatch.setattr(
        "app.services.archive_code_service.generate_archive_no", fake_archive_no
    )

    created = await archive_entry_service.get_or_create_archive_series(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        college_id=1,
        department_id=3,
        owner_user_id=OWNER_ID,
        category_id=12,
        form_id=7,
        year=2026,
        name="教学活动",
    )

    archives = [obj for obj in session.added if isinstance(obj, Archive)]
    assert len(archives) == 1
    assert created.series_key == archive_entry_service.build_series_key(
        college_id=1, department_id=3, owner_user_id=OWNER_ID, category_id=12, form_id=7, year=2026
    )
    assert created.lifecycle_status == "active"
    assert str(created.archive_type) == str(ArchiveType.MAINTENANCE)
    # Phase 64：新模型不再写 maintenance_item_id（一 item 一 archive 的旧关系）
    assert created.maintenance_item_id is None
    # Phase 101 §B：新编号统一 `M-`（不再是 `MAINT-{id}`；旧 `MAINT-*` 存量保留兼容）
    assert created.archive_no.startswith("M-")
    assert created.archive_no == "M-1-3-S1-202600-9"


@pytest.mark.asyncio
async def test_add_entry_does_not_create_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """新增**材料**（Phase 72）只挂到既有 archive —— 断言**没有任何 Archive 被 add**。"""
    archive = _archive(status="draft")  # Phase 98 §3.1：归档档不再允许新增（含管理员）
    session = _FakeSession(_ExecResult(scalar=archive))
    session.when_get(Archive, ARCHIVE_ID, archive)

    captured: dict[str, Any] = {}

    async def fake_create(sess: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return _item(id=999, year=kwargs.get("year") or 2027)

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "year": 2027}

    async def fake_resolve(sess: Any, year: int, term: int) -> dt.date:  # noqa: ARG001
        # Phase 77 §2.1：新增材料兜底「该档案学年」的结束日。
        return dt.date(2027, 8, 31)

    monkeypatch.setattr(archive_entry_service, "create_material", fake_create)
    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)
    monkeypatch.setattr(
        "app.services.maintenance_chain_service.resolve_deadline", fake_resolve
    )

    detail = await archive_entry_service.add_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        year=2027,
        term=0,
        form_id=7,
    )

    assert [obj for obj in session.added if isinstance(obj, Archive)] == []
    assert captured["archive"] is archive
    assert captured["year"] == 2027
    assert detail["year"] == 2027


# --------------------------------------------------------------------------- #
# 2) 审核口径（Phase 73 §5.2）：**未归档**维护档案仍拦审核入口；**已归档**放行
#    amend 两段式（归档后教研/学院修改必须走审核）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "archive",
    [
        _archive(status="draft"),  # 新模型：series_key 非空
        _archive(status="draft", series_key=None, maintenance_item_id=701),  # 旧数据
    ],
)
def test_reject_maintenance_review_blocks_unarchived(archive: Archive) -> None:
    """未归档维护档案：提交/审核/修改申请入口一律 400（修改请走填报页保存）。"""
    with pytest.raises(BusinessError) as exc:
        archive_service._reject_maintenance_review(archive)

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "不走审核" in exc.value.message


@pytest.mark.parametrize(
    "archive",
    [
        _archive(),  # 已归档（status='archived'）
        _archive(series_key=None, maintenance_item_id=701),  # 旧数据 + 已归档
    ],
)
def test_reject_maintenance_review_allows_archived_amend(archive: Archive) -> None:
    """已归档维护档案**放行** amend 两段式（Phase 73 §5.2：归档后修改必须走审核）。"""
    archive_service._reject_maintenance_review(archive)  # 不抛异常即通过


@pytest.mark.parametrize(
    "archive",
    [
        _archive(series_key=None, maintenance_item_id=None, project_id=42),  # 项目档案
        _archive(series_key=None, maintenance_item_id=None),  # 手工上传（类型默认值也是 MAINTENANCE）
        # 旧任务链路（task_item_id）：本次**只隔离维护档案**，历史任务档案的审核行为不动
        _archive(series_key=None, maintenance_item_id=None, task_item_id=88),
    ],
)
def test_reject_maintenance_review_leaves_project_and_manual_alone(archive: Archive) -> None:
    """项目档案、手工上传档案与旧任务链路档案**不受影响** —— 仍可走原审核链。"""
    archive_service._reject_maintenance_review(archive)  # 不抛异常即通过


def test_archive_source_classifies_manual_upload_as_manual() -> None:
    """手工上传档案 `archive_type` 取默认值 MAINTENANCE，但**没有** series_key → 手工。"""
    manual = _archive(series_key=None, maintenance_item_id=None, project_id=None)

    assert archive_service.archive_source(manual) == archive_service.SOURCE_MANUAL
    assert archive_service.is_manual_upload(manual) is True
    assert archive_service.archive_source(_archive()) == archive_service.SOURCE_MAINTENANCE


def test_archive_is_review_blocked_but_manual_is_not() -> None:
    """未归档维护档案拦截、手工上传放行 —— 两条路径互不干扰（Phase 73 口径）。"""
    manual = _archive(series_key=None, maintenance_item_id=None)
    assert archive_service._reject_maintenance_review(manual) is None

    with pytest.raises(BusinessError):
        archive_service._reject_maintenance_review(_archive(status="draft"))


def _access_ctx(archive: Archive) -> Any:
    return archive_service.ArchiveAccessContext(
        college_id=archive.college_id,
        department_id=archive.department_id,
        uploader_id=archive.uploader_id,
        responsible_user_id=archive.responsible_user_id,
        status=str(archive.status),
    )


def _async_return(value: Any) -> Any:
    async def _inner(*args: Any, **kwargs: Any) -> Any:
        return value

    return _inner


def test_archived_delete_mode_rejects_unarchived() -> None:
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    ctx = archive_service.ArchiveAccessContext(
        college_id=archive.college_id,
        department_id=archive.department_id,
        uploader_id=archive.uploader_id,
        responsible_user_id=archive.responsible_user_id,
        status=archive.status,
    )
    assert archive_service.archived_delete_mode(_principal(is_super=True), archive, ctx) == "deny"


# --------------------------------------------------------------------------- #
# 3) 内容版本：每次保存递增；回退新增、不删除历史
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_next_revision_no_is_max_plus_one() -> None:
    session = _FakeSession(_ExecResult(scalar=6))

    assert await archive_entry_service._next_revision_no(session, ENTRY_ID) == 7  # type: ignore[arg-type]

    sql = str(session.last_stmt.compile(dialect=postgresql.dialect())).lower()
    assert "max(" in sql and "archive_revision" in sql


@pytest.mark.asyncio
async def test_record_revision_keeps_full_content_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """每次保存新增一条 revision（**不覆盖**），并带完整内容快照。

    **Phase 129（DR-008）**：本批起提交**不再生成归档 PDF**（归档件改由读路径按当前内容
    渲染）—— 故原来「PDF 用这条 revision 的内容渲染」那两条断言改为：
    两个写路径入口都**不该被调到**、`revision.pdf_version_id` 恒为 None；
    **留痕不变**：`content_json` 仍是完整内容快照（这是本用例的原始目的，继续钉住）。
    """
    # Phase 68：`_build_attachment_manifest` 不再对「无实例」提前返回，
    # 故先喂一次附件查询（rows=[]），再喂 `_next_revision_no` 的 scalar。
    session = _FakeSession(_ExecResult(rows=[]), _ExecResult(scalar=1))
    archive = _archive()
    item = _item()

    async def boom_pdf(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Phase 129：新增 revision 不再生成 PDF")

    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", boom_pdf)
    monkeypatch.setattr(form_pdf_service, "generate_attachment_pdf_for_revision", boom_pdf)

    revision = await archive_entry_service.record_entry_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=archive,
        content={"rows": [{"title": "第二版"}]},
    )

    assert revision.revision_no == 2
    assert revision.change_type == archive_entry_service.CHANGE_SAVE
    assert revision.content_json == {"rows": [{"title": "第二版"}]}
    # 断言 d：新提交不产生 PDF 文件（pdf_version_id 恒 null）
    assert revision.pdf_version_id is None
    assert [obj for obj in session.added if isinstance(obj, ArchiveRevision)] == [revision]


@pytest.mark.asyncio
async def test_restore_adds_new_revision_and_deletes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回退 = 读旧 revision → **新增**一条；历史版本一条都不删。"""
    target = _revision(revision_no=1, id=3301, content_json={"rows": [{"title": "v1"}]})
    item = _item()
    # Phase 81：归档后回退 / 删附件属「编辑类写入」须走审核，本用例验的是机制本身 → 用**未归档**
    # （`_archive()` 默认的 `archived` 是 Phase 64/68 时代「登记态」遗留，见 phase78 §2.1）
    archive = _archive(status="draft")
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)
    session.when_get(ArchiveRevision, 3301, target)

    written: dict[str, Any] = {}

    async def fake_write(sess: Any, **kwargs: Any) -> None:
        written.update(kwargs)

    applied: dict[str, Any] = {}

    async def fake_apply(sess: Any, **kwargs: Any) -> None:
        applied.update(kwargs)

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        assert kwargs["change_type"] == archive_entry_service.CHANGE_RESTORE
        return _revision(revision_no=4, id=4404)

    monkeypatch.setattr(archive_entry_service, "_write_entry_data", fake_write)
    monkeypatch.setattr(archive_entry_service, "_apply_attachment_manifest", fake_apply)
    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.restore_entry_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        revision_id=3301,
    )

    assert result["revision_no"] == 4
    assert result["restored_from"] == 1
    assert written["content"] == {"rows": [{"title": "v1"}]}
    assert applied["manifest"] == []
    assert session.deleted == []  # 绝不删历史版本


# --------------------------------------------------------------------------- #
# 4) 附件：软删除 + 回退后与 revision 清单一致
# --------------------------------------------------------------------------- #




@pytest.mark.asyncio
async def test_apply_attachment_manifest_realigns_flags() -> None:
    """回退后附件清单与目标 revision 一致：该复活的复活，多出来的软删。"""
    alive = ArchiveFormAttachment(id=1, instance_id=INSTANCE_ID, field_key="f", file_name="a")
    alive.deleted_at = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)  # 目标版本里是活的 → 复活
    alive.deleted_by = OWNER_ID
    kept_alive = ArchiveFormAttachment(
        id=2, instance_id=INSTANCE_ID, field_key="f", file_name="b"
    )
    later = ArchiveFormAttachment(id=3, instance_id=INSTANCE_ID, field_key="f", file_name="c")

    session = _FakeSession(_ExecResult(rows=[alive, kept_alive, later]))
    manifest = [
        {"attachment_id": 1, "field_key": "f", "file_name": "a", "deleted": False},
        {"attachment_id": 2, "field_key": "f", "file_name": "b", "deleted": False},
        {"attachment_id": 3, "field_key": "f", "file_name": "c", "deleted": True},
    ]

    await archive_entry_service._apply_attachment_manifest(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(form_instance_id=INSTANCE_ID),
        manifest=manifest,
    )

    assert alive.deleted_at is None and alive.deleted_by is None
    assert kept_alive.deleted_at is None
    assert later.deleted_at is not None and later.deleted_by == OWNER_ID
    assert session.deleted == []



@pytest.mark.asyncio
async def test_pdf_failure_does_not_lose_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    """PDF 生成失败：revision 照旧落库，失败原因记在 note（对外脱敏）。"""
    session = _FakeSession(_ExecResult(scalar=3))

    async def boom(sess: Any, **kwargs: Any) -> Any:
        raise RuntimeError("libreoffice 挂了")

    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", boom)

    revision = await archive_entry_service.record_entry_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(),
        archive=_archive(),
        content={"rows": []},
    )

    assert revision.pdf_version_id is None
    assert "libreoffice" not in (revision.note or "")  # safe_failure_text 脱敏
    assert archive_entry_service.CHANGE_SAVE in revision.change_type


@pytest.mark.asyncio
async def test_generate_pdf_for_revision_renders_revision_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`generate_pdf_for_revision` 必须把**传入的内容快照**交给渲染器。"""
    version = ArchiveFormVersion(id=33, form_id=7)
    form = ArchiveForm(id=7, form_no="18-1", name="教学活动", form_type="text")
    captured: dict[str, Any] = {}

    class _Driver:
        backend = "local"

        def put_stream(self, path: Any, key: str) -> None:
            captured["object_key"] = key

    class _FileRecord:
        id = 601

    class _ArchiveVersion:
        id = 701

    def fake_render(**kwargs: Any) -> bytes:
        captured["render"] = kwargs
        return b"docx-bytes"

    def fake_convert(source: Any, output: Any, timeout: int = 180) -> None:
        output.write_bytes(b"%PDF-1.4 fake")

    async def fake_timeout(sess: Any) -> int:
        return 60

    async def fake_get_form(sess: Any, form_id: int) -> Any:
        return form

    async def fake_fields(sess: Any, version_id: int) -> list[Any]:
        return []

    async def fake_labels(sess: Any, ids: Any) -> dict[int, tuple[str, str]]:
        return {OWNER_ID: ("u9", "张三")}

    async def fake_org_names(sess: Any, ids: Any) -> dict[int, str]:
        return {}

    async def fake_create_file(sess: Any, **kwargs: Any) -> Any:
        captured["file"] = kwargs
        return _FileRecord()

    async def fake_create_version(sess: Any, **kwargs: Any) -> Any:
        captured["version"] = kwargs
        return _ArchiveVersion()

    async def fake_max_version(sess: Any, archive_id: int) -> int:
        return 3

    monkeypatch.setattr(form_pdf_service.form_service, "_get_form_or_404", fake_get_form)
    monkeypatch.setattr(form_pdf_service.form_service, "_fields_of", fake_fields)
    monkeypatch.setattr(form_pdf_service, "render_docx_bytes", fake_render)
    monkeypatch.setattr(conversion_engine, "convert_office", fake_convert)
    monkeypatch.setattr(form_pdf_service, "validate_pdf", lambda path: None)
    monkeypatch.setattr(form_pdf_service, "get_storage_driver", lambda: _Driver())
    monkeypatch.setattr(form_pdf_service, "_conversion_timeout", fake_timeout)
    monkeypatch.setattr(form_pdf_service, "build_object_key", lambda *a, **k: "form-pdf/x.pdf")
    monkeypatch.setattr(user_repository, "user_labels", fake_labels)
    monkeypatch.setattr(user_repository, "names_for_departments", fake_org_names)
    monkeypatch.setattr(task_service, "term_name", lambda term: "学年")
    monkeypatch.setattr(archive_file_repository, "create_file", fake_create_file)
    monkeypatch.setattr(archive_file_repository, "create_version", fake_create_version)
    monkeypatch.setattr(archive_file_repository, "max_version_no", fake_max_version)

    session = _FakeSession()
    session.when_get(ArchiveFormVersion, 33, version)

    result = await form_pdf_service.generate_pdf_for_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(),
        content={"rows": [{"title": "回退到 v1 的内容"}]},
        revision_no=4,
    )

    assert result.id == 701
    assert captured["render"]["content"] == {"rows": [{"title": "回退到 v1 的内容"}]}
    assert captured["version"]["source_ref"]["revision_no"] == 4
    assert captured["version"]["version_no"] == 4  # max(3) + 1，旧版本号永不复用
    assert captured["version"]["remark"] == "内容版本 v4 归档 PDF"


@pytest.mark.asyncio
async def test_pdf_from_revision_skips_attachment_only_entries() -> None:
    """仅附件年度（无表）不生成内容 PDF。"""
    result = await form_pdf_service.generate_pdf_for_revision(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(form_id=None),
        content={},
        revision_no=1,
    )

    assert result is None


# --------------------------------------------------------------------------- #
# 6) 状态机与权限（后端强制）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("draft", "draft"),
        ("pending", "draft"),
        ("rejected", "draft"),
        ("submitted", "finalized"),
        ("reviewing", "finalized"),
        ("archived", "finalized"),
        ("ready", "finalized"),
        ("completed", "finalized"),
        ("locked", "finalized"),
        ("cancelled", "cancelled"),
    ],
)
def test_status_normalisation(raw: str, expected: str) -> None:
    assert archive_entry_service.normalize_status(raw) == expected


@pytest.mark.parametrize(
    ("status", "editable"),
    [("draft", True), ("finalized", True), ("locked", True), ("cancelled", False)],
)
def test_draft_and_finalized_are_editable(status: str, editable: bool) -> None:
    """Phase 68：`finalized` 仍可编辑（确认只是状态标记）；`cancelled` 不可编辑。

    `locked` 是历史值，读时归一为 `finalized` → 同样可编辑。
    """
    assert archive_entry_service.can_edit_entry(_item(status=status)) is editable


def test_can_write_entry_matrix() -> None:
    archive = _archive()
    item = _item()

    # 负责人本人 + maintenance:self:edit → 可写
    assert archive_entry_service.can_write_entry(_principal(), item, archive) is True
    # 负责人但**没有**编辑权限 → 不可写
    assert (
        archive_entry_service.can_write_entry(
            _principal(permissions=()), item, archive
        )
        is False
    )
    # 档案已关闭（lifecycle=closed）→ 负责人不可写
    closed = _archive(lifecycle_status="closed")
    assert archive_entry_service.can_write_entry(_principal(), item, closed) is False
    # Phase 195：归档后本组织管理员恢复代写；跨院管理员仍拒绝
    assert (
        archive_entry_service.can_write_entry(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:override",)), item, archive
        )
        is True
    )
    assert (
        archive_entry_service.can_write_entry(
            _principal(
                user_id=ADMIN_ID,
                permissions=("maintenance:override",),
                college_id=2,
            ),
            item,
            archive,
        )
        is False
    )
    # Phase 88 §2.3：项目档案**纳入材料链路**（只读 + 上传 + 改自己的材料）——
    # 超管恒可写；与档案无关的教师仍不可写（本人维度只看所有权 / 材料归属）。
    project = _archive(series_key="P", archive_type=str(ArchiveType.PROJECT))
    assert archive_entry_service.can_write_entry(_principal(is_super=True), item, project) is True
    assert (
        archive_entry_service.can_write_entry(_principal(user_id=88), item, project) is False
    )


def test_reopen_is_admin_only() -> None:
    archive = _archive()
    item = _item(status="finalized")

    assert archive_entry_service.can_reopen_entry(_principal(), item, archive) is False
    assert (
        archive_entry_service.can_reopen_entry(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:override",)), item, archive
        )
        is True
    )
    assert archive_entry_service.can_reopen_entry(_principal(is_super=True), item, archive) is True


@pytest.mark.asyncio
async def test_finalize_requires_a_revision_first() -> None:
    """确认前必须先有内容版本 —— 「该材料还没有内容，请先填报并保存」（Phase 73 补丁改文案）。"""
    item = _item(status="draft")
    archive = _archive(status="draft")  # Phase 73：未归档才能由本人提交
    # 尚无 revision：`coalesce(max(revision_no), 0)` = 0 → 下一个版本号是 1 → 拒绝确认
    session = _FakeSession(_ExecResult(scalar=0))
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.finalize_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
        )

    assert "该材料还没有内容" in exc.value.message
    assert item.status == "draft"


@pytest.mark.asyncio
async def test_finalize_allows_resubmit_after_finalized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 72：`finalized` **可再次提交**（旧「已确认报 400」已废）—— 委托 submit 服务。"""
    item = _item(status="finalized")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    captured: dict[str, Any] = {}

    async def fake_submit(sess: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"entry_id": kwargs["entry_id"], "status": "finalized"}

    monkeypatch.setattr(archive_entry_service, "submit_archive_entry", fake_submit)

    detail = await archive_entry_service.finalize_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert detail["status"] == "finalized"
    assert captured["entry_id"] == ENTRY_ID


@pytest.mark.asyncio
async def test_finalize_is_compat_alias_of_submit(monkeypatch: pytest.MonkeyPatch) -> None:
    """`finalize_archive_entry` = `submit_archive_entry`（Phase 72 兼容别名）。"""
    item = _item(status="draft")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_submit(sess: Any, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["entry_id"] == ENTRY_ID
        return {"entry_id": ENTRY_ID, "status": "finalized", "revision_no": 4}

    monkeypatch.setattr(archive_entry_service, "submit_archive_entry", fake_submit)

    detail = await archive_entry_service.finalize_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        note="兼容通道",
    )

    assert detail["revision_no"] == 4


# --------------------------------------------------------------------------- #
# 7) 年度记录作废（cancelled）：只改状态，不删内容 / 版本 / 附件
# --------------------------------------------------------------------------- #
def test_can_cancel_entry_matrix() -> None:
    """作废权限（Phase 98 §4.1）：**只**随 `material_delete_mode == direct`（超管 / 学院本院）。"""
    archive = _archive()
    owner = _principal()
    admin = _principal(user_id=ADMIN_ID, permissions=("maintenance:override",))
    outsider = _principal(
        user_id=ADMIN_ID, permissions=("maintenance:override",), college_id=2
    )

    # Phase 98 §4.1：教师本人（含 self:edit）不再自助作废 —— 作废权只随 `direct`
    assert (
        archive_entry_service.can_cancel_entry(owner, _item(status="draft"), archive, "draft")
        is False
    )
    assert (
        archive_entry_service.can_cancel_entry(
            owner, _item(status="finalized"), archive, "finalized"
        )
        is False
    )
    # 负责人但没有编辑权限 → 连写权都没有，自然不可作废
    assert (
        archive_entry_service.can_cancel_entry(
            _principal(permissions=()), _item(status="draft"), archive, "draft"
        )
        is False
    )
    # `maintenance:override` 但 `data_scope != COLLEGE` → 非 `direct`（教研须走 amend 审核）
    for status in ("draft", "finalized"):
        assert (
            archive_entry_service.can_cancel_entry(
                admin, _item(status=status), archive, status
            )
            is False
        )
    # 学院（本范围，`data_scope = COLLEGE`）→ `direct`，可作废
    college = _principal(
        user_id=ADMIN_ID,
        permissions=("maintenance:override",),
        data_scope=DataScope.COLLEGE,
        department_id=None,
    )
    assert (
        archive_entry_service.can_cancel_entry(
            college, _item(status="finalized"), archive, "finalized"
        )
        is False
    )
    assert (
        archive_entry_service.can_cancel_entry(
            outsider, _item(status="finalized"), archive, "finalized"
        )
        is False
    )
    # 超管
    assert (
        archive_entry_service.can_cancel_entry(
            _principal(is_super=True), _item(status="finalized"), archive, "finalized"
        )
        is False
    )
    # 项目档案不走维护年度记录写权
    project = _archive(series_key="P", archive_type=str(ArchiveType.PROJECT))
    assert (
        archive_entry_service.can_cancel_entry(
            _principal(is_super=True), _item(status="draft"), project, "draft"
        )
        is False
    )


@pytest.mark.asyncio
async def test_cancel_changes_status_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 191：普通材料作废入口不再由管理员直通，拒绝且不改状态。"""
    item = _item(status="draft")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.cancel_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
            reason="误建年度",
        )
    assert exc.value.status_code == 403
    assert item.status == "draft"
    assert session.deleted == []


@pytest.mark.asyncio
async def test_cancel_writes_no_audit_when_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    async def fake_audit(sess: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    monkeypatch.setattr(audit_repository, "create_operation_log", fake_audit)
    item = _item(status="draft")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError):
        await archive_entry_service.cancel_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
            reason="误建",
        )
    assert captured == []


@pytest.mark.asyncio
async def test_cancel_finalized_requires_admin() -> None:
    """Phase 98 §4.1：负责人本人作废 → 403；`direct`（超管 / 学院本院）才可以。"""
    item = _item(status="finalized")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.cancel_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(),  # 负责人本人，但非管理员
            entry_id=ENTRY_ID,
        )

    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "无权限作废该材料" in exc.value.message  # Phase 98 §4.2：统一 403 文案
    assert item.status == "finalized"  # 状态未被改动


@pytest.mark.asyncio
async def test_cancel_already_cancelled_is_rejected() -> None:
    """重复作废 → 400（即使超管）。"""
    item = _item(status="cancelled")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.cancel_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            entry_id=ENTRY_ID,
        )

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "已作废" in exc.value.message


@pytest.mark.asyncio
async def test_cancelled_entry_is_read_only() -> None:
    """作废后不可编辑：再次保存被拦（须管理员 reopen 才能改）。"""
    item = _item(status="cancelled")
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.save_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            entry_id=ENTRY_ID,
            content={"rows": []},
        )

    assert "不可编辑" in exc.value.message
    assert item.status == "cancelled"


@pytest.mark.asyncio
async def test_reopen_undoes_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    """管理员 reopen 可撤销作废：`cancelled → draft`（`submitted_at` 一并清空）。"""
    item = _item(status="cancelled", submitted_at=dt.datetime(2026, 9, 1, tzinfo=dt.UTC))
    archive = _archive()
    session = _FakeSession()
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "status": item.status}

    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)

    detail = await archive_entry_service.reopen_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=ADMIN_ID, permissions=("maintenance:override",)),
        entry_id=ENTRY_ID,
        reason="作废有误",
    )

    assert item.status == "draft"
    assert item.submitted_at is None
    assert detail["status"] == "draft"


# --------------------------------------------------------------------------- #
# 7) 打开档案详情自动补建（ensure，§3.1.1）
# --------------------------------------------------------------------------- #
class _Obj:
    """极简对象壳：只用于给打桩函数返回「带属性」的假对象。"""

    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)


def test_parse_series_form_id() -> None:
    """`series_key` 里的 `:form=N` 才能反解出表；0 / 空 → 无表。"""
    parse = archive_entry_service.parse_series_form_id
    assert parse("MAINT:college=1:department=3:owner=9:category=12:form=7") == 7
    assert parse("MAINT:college=1:department=3:owner=9:category=12:form=0") is None
    # Phase 162：周期档案在末尾追 `:cycle=<item_id>`，不能把表单解析带跑偏
    assert (
        parse("MAINT:college=1:department=3:owner=9:category=12:form=7:year=2026:cycle=9901")
        == 7
    )
    assert (
        parse("MAINT:college=1:department=3:owner=9:category=12:form=0:year=2026:cycle=9901")
        is None
    )
    assert parse(None) is None
    assert parse("") is None


def test_can_ensure_entry_permission_matrix() -> None:
    """ensure 权限：负责人 / 上传人 / configure（本范围）/ 超管；其余不创建（调用方只读返回）。"""
    can = archive_entry_service.can_ensure_entry
    archive = _archive()

    assert can(_principal(is_super=True), archive) is True
    # 档案负责人本人（即使只有 self:edit）
    assert can(_principal(), archive) is True
    # 档案上传人（非负责人）；Phase 65 起本人维度要求持有编辑码（路由层同样先卡 self:edit）
    uploader_archive = _archive(uploader_id=77)
    assert (
        can(_principal(user_id=77, permissions=("maintenance:self:edit",)), uploader_archive)
        is True
    )
    # 上传人但没有编辑码 → 否（Phase 65：本人维度必须持有 maintenance:self:edit）
    assert can(_principal(user_id=77, permissions=()), uploader_archive) is False
    # maintenance:configure（本范围）
    assert (
        can(_principal(user_id=ADMIN_ID, permissions=("maintenance:configure",)), archive) is True
    )
    # configure 但跨院 → 否
    assert (
        can(
            _principal(user_id=ADMIN_ID, permissions=("maintenance:configure",), college_id=2),
            archive,
        )
        is False
    )
    # 普通只读用户 → 否（不报错，也不创建）
    assert can(_principal(user_id=88, permissions=("archive:view",)), archive) is False
    # 项目档案一律不走本模块
    assert can(_principal(is_super=True), _archive(archive_type=str(ArchiveType.PROJECT))) is False


@pytest.mark.asyncio
async def test_ensure_project_archive_is_read_only() -> None:
    """Phase 88 §2.3：项目档案调 ensure → **不再 400**，只读返回（**不自动建档**）。

    项目档案的材料由 `configure_project` 生成 / 由「上传文件」创建；`ensure` 只负责
    把档案级能力位下发 —— 否则「材料清单」页签的「上传文件」入口不出现（phase76 教训）。
    档案默认 `status=archived`。
    **Phase 128（2026-10-16）**：管理员（本例 principal = 超管）**可**新增材料 ——
    故 `can_add_entry` 翻为 `True`；**本用例其余断言不变**，它们证明的是
    「ensure 只读返回 / **不自动建档**」（`created=False` / `entry_id=None` /
    `entries==[]` / `can_ensure=False` / `session.added==[]`）—— 与「能否加材料」是两回事。
    项目**成员**（非管理员）+ 已归档仍 False，见 `test_phase128_*`。
    """
    archive = _archive(archive_type=str(ArchiveType.PROJECT))
    session = _FakeSession()
    session.when_get(Archive, ARCHIVE_ID, archive)

    result = await archive_entry_service.ensure_archive_entry_for_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive_id=ARCHIVE_ID,
    )

    assert result["created"] is False
    assert result["entry_id"] is None
    assert result["entries"] == []
    assert result["capabilities"]["can_ensure"] is False
    # Phase 128：管理员放行（含已归档）—— 上面其余断言证明仍**不自动建档**
    assert result["capabilities"]["can_add_entry"] is True
    assert session.added == []


@pytest.mark.asyncio
async def test_ensure_readonly_user_does_not_create(monkeypatch: pytest.MonkeyPatch) -> None:
    """无创建权限：**不报错、不创建**，只读返回已有年度记录。"""
    archive = _archive()
    session = _FakeSession()
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_list(sess: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entry_id": ENTRY_ID, "year": 2026}]

    monkeypatch.setattr(archive_entry_service, "list_archive_entries", fake_list)

    result = await archive_entry_service.ensure_archive_entry_for_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=88, permissions=("archive:view",)),
        archive_id=ARCHIVE_ID,
    )

    assert result["created"] is False
    assert result["entry_id"] is None
    assert result["entries"] == [{"entry_id": ENTRY_ID, "year": 2026}]
    assert session.added == []


@pytest.mark.asyncio
async def test_ensure_creates_entry_and_binds_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    """旧档无年度记录 → 自动补建一条，并**绑定在线表格实例**（不再是空壳），且**不新建 archive**。

    Phase 103：档案必须是**非终态**（`draft`）才会自动补建 —— `_archive()` 默认 `archived`
    属终态，只读返回不建材料（见 `test_phase103_material_term_idempotency.py`）。
    """
    archive = _archive(status=str(ArchiveStatus.DRAFT))  # series_key 里 form=7
    item = _item(id=9601, form_id=None, form_version_id=None, form_instance_id=None)
    session = _FakeSession(
        _ExecResult(rows=[]),  # _find_entry：档案下无年度记录
        _ExecResult(rows=[]),  # _bind_form_instance 查实例 → 无（先查重复用）
        _ExecResult(scalar=0),  # _ensure_initial_revision：尚无任何版本
        _ExecResult(scalar=None),  # _current_content：无内容
        _ExecResult(rows=[]),  # _build_attachment_manifest：无附件
    )
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_ensure_entry(sess: Any, **kwargs: Any) -> Any:
        sess.add(item)
        return item

    async def fake_active_version(sess: Any, form_id: int) -> Any:
        return _Obj(id=33)

    async def fake_open_instance(sess: Any, **kwargs: Any) -> Any:
        instance = _Obj(id=INSTANCE_ID)
        sess.add(instance)
        return instance

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "current_revision_no": None}

    async def fake_list(sess: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entry_id": int(item.id), "year": int(item.year)}]

    monkeypatch.setattr(archive_entry_service, "ensure_archive_entry", fake_ensure_entry)
    monkeypatch.setattr(form_service, "_active_version", fake_active_version)
    monkeypatch.setattr(form_service, "open_manual_instance", fake_open_instance)
    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)
    monkeypatch.setattr(archive_entry_service, "list_archive_entries", fake_list)

    result = await archive_entry_service.ensure_archive_entry_for_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    # 只补建了年度记录 —— **没有任何 archive 被新增**
    assert not [obj for obj in session.added if isinstance(obj, Archive)]
    assert [type(obj).__name__ for obj in session.added] == ["MaintenanceItem", "_Obj"]
    assert result["created"] is True
    assert result["entry_id"] == int(item.id)
    # 空壳缺口已修：写回 form_id / form_version_id / form_instance_id
    assert item.form_id == 7
    assert item.form_version_id == 33
    assert item.form_instance_id == INSTANCE_ID
    assert result["form_instance_id"] == INSTANCE_ID


@pytest.mark.asyncio
async def test_ensure_is_idempotent_when_entry_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    """已有年度记录 → `created=False` 且**一条都不新增**（重复调用不产生重复数据）。"""
    archive = _archive()
    item = _item(form_instance_id=INSTANCE_ID)  # 实例已绑定

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "current_revision_no": 2}

    async def fake_list(sess: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entry_id": ENTRY_ID, "year": 2026}]

    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)
    monkeypatch.setattr(archive_entry_service, "list_archive_entries", fake_list)

    def make_session() -> _FakeSession:
        sess = _FakeSession(
            _ExecResult(rows=[item]),  # _find_entry 命中
            _ExecResult(scalar=1),  # 已有 1 个版本
        )
        sess.when_get(Archive, ARCHIVE_ID, archive)
        return sess

    first_session, second_session = make_session(), make_session()
    first = await archive_entry_service.ensure_archive_entry_for_archive(
        first_session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    second = await archive_entry_service.ensure_archive_entry_for_archive(
        second_session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    assert first["created"] is False
    assert second["created"] is False
    assert first["entry_id"] == ENTRY_ID == second["entry_id"]
    assert first["revision_no"] == 2
    assert first_session.added == []
    assert second_session.added == []


@pytest.mark.asyncio
async def test_ensure_backfills_initial_revision_without_rendering_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有历史内容 → 补 `v1`；`pdf_version_id` 取档案**现存**版本，**不重新渲染 PDF**。"""
    archive = _archive(current_version_id=88)
    item = _item(form_instance_id=INSTANCE_ID)
    session = _FakeSession(
        _ExecResult(rows=[item]),  # _find_entry 命中
        _ExecResult(scalar=0),  # 尚无任何版本
        _ExecResult(scalar=_Obj(content={"a": "1"})),  # 当前在线内容
        _ExecResult(rows=[]),  # 无附件
    )
    session.when_get(Archive, ARCHIVE_ID, archive)

    rendered: list[Any] = []

    async def fake_pdf(*args: Any, **kwargs: Any) -> Any:
        rendered.append(kwargs)
        return None

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "current_revision_no": 1}

    async def fake_list(sess: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entry_id": ENTRY_ID, "year": 2026}]

    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", fake_pdf)
    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)
    monkeypatch.setattr(archive_entry_service, "list_archive_entries", fake_list)

    result = await archive_entry_service.ensure_archive_entry_for_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    revisions = [obj for obj in session.added if isinstance(obj, ArchiveRevision)]
    assert len(revisions) == 1
    backfilled = revisions[0]
    assert int(backfilled.revision_no) == 1
    assert backfilled.change_type == "save"
    assert backfilled.pdf_version_id == 88  # 复用档案现存 PDF
    assert backfilled.content_json == {"a": "1"}
    assert backfilled.note and "初始版本" in backfilled.note
    assert rendered == []  # 关键：没有重新渲染 PDF
    assert result["revision_no"] == 1


@pytest.mark.asyncio
async def test_ensure_without_content_creates_empty_entry_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """既无内容、无附件、也无历史 PDF → 只建**空**年度记录，**不建 revision**。"""
    archive = _archive()  # current_version_id 为空
    item = _item(form_instance_id=INSTANCE_ID)
    session = _FakeSession(
        _ExecResult(rows=[item]),  # _find_entry 命中
        _ExecResult(scalar=0),  # 尚无任何版本
        _ExecResult(scalar=None),  # 无在线内容
        _ExecResult(rows=[]),  # 无附件
    )
    session.when_get(Archive, ARCHIVE_ID, archive)

    async def fake_detail(sess: Any, **kwargs: Any) -> dict[str, Any]:
        return {"entry_id": kwargs["entry_id"], "current_revision_no": None}

    async def fake_list(sess: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"entry_id": ENTRY_ID, "year": 2026}]

    monkeypatch.setattr(archive_entry_service, "get_entry_detail", fake_detail)
    monkeypatch.setattr(archive_entry_service, "list_archive_entries", fake_list)

    result = await archive_entry_service.ensure_archive_entry_for_archive(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    assert not [obj for obj in session.added if isinstance(obj, ArchiveRevision)]
    assert result["created"] is False  # 年度记录本就存在，只是没补版本
    assert result["revision_no"] is None
