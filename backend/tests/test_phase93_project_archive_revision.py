"""Phase 93：项目档案「历史记录」= 内容版本（`archive_revision`，档案级）+ 回退 + 删除。

对应 `docs/phase93-project-archive-revision-history.md`：

- §3.1 **共用写入函数** `record_archive_revision`：档案级 revision
  （`maintenance_item_id = NULL`），`content_json` = 全实例聚合 `{ "<instance_id>": {…} }`；
- §3.2 **写入点（仅 PROJECT）**：`save` / `submit`（带 `pdf_version_id`）/ `restore` / `attachment`；
- §1 **回退语义**：选任一历史版本 → **新增**一条 `restore`（内容 = 被恢复版本），
  不覆盖、不删历史；只改内容、不动归档 PDF；
- §1 **删除**：非当前版本可删；**当前版本 400**；
- §3.4 **权限**：回退 / 删除 = 超管 / 学院（`maintenance:project:dispatch` / 同院 COLLEGE）
  / 教研（`configure|override` + 本组织，归档后须「修改中」）；教师归档后只读；
- 预览 = 可读即可（成员 ∪ 所有权 ∪ 管理档 ∪ 超管）。

本机无 PostgreSQL，全部打桩；pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.repositories import archive_repository
from app.services import archive_entry_service as aes
from app.services import archive_service
from app.services.archive_service import ArchiveAccessContext

ARCHIVE_ID = 71
REV_ID = 1001
OTHER_REV_ID = 1002
OWNER_ID = 5
ADMIN_ID = 3

AMEND_DRAFT = "ARCHIVE_AMEND_DRAFT"


# --------------------------------------------------------------------------- #
# 最小桩
# --------------------------------------------------------------------------- #
class _ExecResult:
    """支持 `.scalar_one()` / `.scalar_one_or_none()` / `.scalars().all()` 的最小结果桩。"""

    def __init__(self, value: Any = None, rows: list[Any] | None = None) -> None:
        self._value = value
        self._rows = list(rows or [])

    def scalar_one(self) -> Any:
        return self._value

    def scalar_one_or_none(self) -> Any:
        return self._value

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> "_ExecResult":
        return self

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeSession:
    """通用假 session：`get` 按主键取对象；`execute` / `scalars` 按队列弹出。"""

    def __init__(
        self,
        *,
        objects: dict[int, Any] | None = None,
        exec_results: list[_ExecResult] | None = None,
        scalars_results: list[_ExecResult] | None = None,
        member_id: int | None = None,
    ) -> None:
        self._objects = dict(objects or {})
        self._exec_queue = list(exec_results or [])
        self._scalars_queue = list(scalars_results or [])
        self.member_id = member_id
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._objects.get(int(pk))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.member_id

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._exec_queue:
            return _ExecResult(value=0)
        return self._exec_queue.pop(0)

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._scalars_queue:
            return _ExecResult(rows=[])
        return self._scalars_queue.pop(0)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        # 模拟 DB 自增主键：`record_archive_revision` 依赖 flush 后拿到 id
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                setattr(obj, "id", 9000 + len(self.added))

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


def _async_return(value: Any):
    async def _fn(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return value

    return _fn


def _principal(
    *,
    user_id: int = OWNER_ID,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    scope: DataScope = DataScope.SELF,
    college_id: int | None = 1,
    department_id: int | None = 3,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        roles=["SUPER_ADMIN"] if is_super else ["TEACHER"],
        permissions=frozenset(permissions),
        data_scope=scope,
        is_super=is_super,
        college_id=college_id,
        department_id=department_id,
    )


def _project_archive(**over: Any) -> SimpleNamespace:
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
        "review_kind": None,
        "deleted_at": None,
        "series_key": None,
        "project_id": 55,
        "task_item_id": None,
        "maintenance_item_id": None,
        "current_version_id": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _maintenance_archive(**over: Any) -> SimpleNamespace:
    return _project_archive(
        archive_type=str(ArchiveType.MAINTENANCE),
        series_key="MAINT:12:form=9",
        **over,
    )


def _revision(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": REV_ID,
        "archive_id": ARCHIVE_ID,
        "maintenance_item_id": None,
        "revision_no": 1,
        "change_type": aes.CHANGE_SAVE,
        "title": None,
        "entry_no": None,
        "content_json": {"11": {"a": 1}},
        "attachment_manifest_json": [],
        "pdf_version_id": None,
        "created_by": OWNER_ID,
        "created_at": dt.datetime(2026, 10, 8, tzinfo=dt.UTC),
        "note": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _item(instance_id: int | None, **over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": 900 + (instance_id or 0),
        "archive_id": ARCHIVE_ID,
        "form_instance_id": instance_id,
        "user_id": OWNER_ID,
        "form_id": 9,
        "form_version_id": 90,
        "title": "材料",
        "status": "draft",
    }
    base.update(over)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- #
# §3.1 record_archive_revision：共用写入函数（档案级）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_record_archive_revision_writes_archive_level_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """不传 `content` → 现场聚合全实例内容；`maintenance_item_id = NULL`。"""
    archive = _project_archive()
    monkeypatch.setattr(aes, "_next_archive_revision_no", _async_return(3))
    monkeypatch.setattr(
        aes, "archive_aggregate_content", _async_return({"11": {"a": 1}, "12": {"b": 2}})
    )
    monkeypatch.setattr(
        aes, "_archive_attachment_manifest", _async_return([{"attachment_id": 7}])
    )
    session = _FakeSession()

    rev = await aes.record_archive_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=OWNER_ID),
        archive=archive,  # type: ignore[arg-type]
        change_type=aes.CHANGE_SAVE,
    )

    assert rev.maintenance_item_id is None
    assert rev.revision_no == 3
    assert rev.change_type == "save"
    assert rev.content_json == {"11": {"a": 1}, "12": {"b": 2}}
    assert rev.attachment_manifest_json == [{"attachment_id": 7}]
    assert rev.pdf_version_id is None
    assert rev.created_by == OWNER_ID
    assert session.added == [rev]
    assert session.flushed == 1


@pytest.mark.asyncio
async def test_record_archive_revision_prefers_provided_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """传了 `content`（回退场景）→ **不再**现场聚合，且深拷贝隔离。"""
    calls = {"aggregate": 0}

    async def fake_aggregate(session: Any, archive: Any) -> dict[str, Any]:  # noqa: ARG001
        calls["aggregate"] += 1
        return {"99": {"x": 1}}

    monkeypatch.setattr(aes, "_next_archive_revision_no", _async_return(4))
    monkeypatch.setattr(aes, "archive_aggregate_content", fake_aggregate)
    monkeypatch.setattr(aes, "_archive_attachment_manifest", _async_return([]))
    payload = {"11": {"a": 1}}

    rev = await aes.record_archive_revision(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive=_project_archive(),  # type: ignore[arg-type]
        change_type=aes.CHANGE_RESTORE,
        content=payload,
    )

    assert calls["aggregate"] == 0
    assert rev.content_json == payload
    assert rev.content_json is not payload


@pytest.mark.asyncio
async def test_record_archive_revision_submit_keeps_pdf_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`submit` 写入点带 `pdf_version_id`（指向整档提交生成的归档 PDF）。"""
    monkeypatch.setattr(aes, "_next_archive_revision_no", _async_return(2))
    monkeypatch.setattr(aes, "archive_aggregate_content", _async_return({}))
    monkeypatch.setattr(aes, "_archive_attachment_manifest", _async_return([]))

    rev = await aes.record_archive_revision(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive=_project_archive(),  # type: ignore[arg-type]
        change_type=aes.CHANGE_SUBMIT,
        pdf_version_id=88,
    )

    assert rev.change_type == "submit"
    assert rev.pdf_version_id == 88


# --------------------------------------------------------------------------- #
# §3.2 写入点 ④ 附件增删
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_attachment_revision_written_for_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def fake_record(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        captured.update(kwargs)
        return _revision()

    monkeypatch.setattr(aes, "record_archive_revision", fake_record)
    session = _FakeSession()

    await aes.record_archive_attachment_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=_project_archive(),  # type: ignore[arg-type]
        note="上传附件",
    )

    assert captured["change_type"] == aes.CHANGE_ATTACHMENT
    assert captured["note"] == "上传附件"


@pytest.mark.asyncio
async def test_attachment_revision_skips_maintenance_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归（测试清单 #10）：维护档案的附件版本仍走**材料维度**，本函数零操作。"""
    called = {"n": 0}

    async def fake_record(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        called["n"] += 1
        return _revision()

    monkeypatch.setattr(aes, "record_archive_revision", fake_record)
    session = _FakeSession()

    await aes.record_archive_attachment_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive=_maintenance_archive(),  # type: ignore[arg-type]
    )

    assert called["n"] == 0
    assert session.flushed == 0


# --------------------------------------------------------------------------- #
# §3.4 权限：can_administer_project_revision（回退 / 删除同一把尺）
# --------------------------------------------------------------------------- #
def test_administer_super_and_college_tier() -> None:
    """Phase 97 §3.7：超管直通；学院档 = `data_scope=COLLEGE` 且**同院**；
    单持 `maintenance:project:dispatch` 且 `data_scope != COLLEGE` 者**不再**直通。"""
    assert aes.can_administer_project_revision(
        _principal(is_super=True), _project_archive()
    )
    assert aes.can_administer_project_revision(
        _principal(permissions=(), scope=DataScope.COLLEGE, college_id=1),
        _project_archive(),
    )
    # Phase 97 收口：`project:dispatch` 不再是跨院放行证
    assert not aes.can_administer_project_revision(
        _principal(permissions=("maintenance:project:dispatch",)), _project_archive()
    )
    # 异院学院 → 拒
    assert not aes.can_administer_project_revision(
        _principal(permissions=(), scope=DataScope.COLLEGE, college_id=99),
        _project_archive(),
    )


def test_administer_department_history_deletion_does_not_require_amend() -> None:
    """本组织教研可删除旧历史，不要求进入修改中。"""
    dept = _principal(permissions=("maintenance:configure",))
    assert aes.can_administer_project_revision(dept, _project_archive())
    archived = _project_archive(status=str(ArchiveStatus.ARCHIVED))
    assert aes.can_administer_project_revision(dept, archived)
    amend = _project_archive(
        status=str(ArchiveStatus.ARCHIVED), review_kind=AMEND_DRAFT
    )
    assert aes.can_administer_project_revision(dept, amend)


def test_administer_denies_teacher_and_out_of_scope_and_non_project() -> None:
    """教师（含负责人）→ 只读；跨组织教研 → 拒；非项目档案 → 拒。"""
    assert not aes.can_administer_project_revision(
        _principal(permissions=("maintenance:self:edit",)), _project_archive()
    )
    cross = _principal(permissions=("maintenance:configure",), college_id=999)
    assert not aes.can_administer_project_revision(cross, _project_archive())
    assert not aes.can_administer_project_revision(
        _principal(is_super=True), _maintenance_archive()
    )


# --------------------------------------------------------------------------- #
# §1 回退：新增 restore，不覆盖历史；只改内容
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "archived"])
async def test_restore_writes_new_revision_and_rewrites_all_instances(
    monkeypatch: pytest.MonkeyPatch, status: str,
) -> None:
    """测试清单 #3 / #4：回退 → 新增 `restore`（内容 = 被恢复版本）+ 逐实例写回。"""
    archive = _project_archive(status=status)
    old = _revision(revision_no=1, content_json={"11": {"a": 1}, "12": {"b": 2}})
    session = _FakeSession(
        objects={ARCHIVE_ID: archive, REV_ID: old},
        scalars_results=[_ExecResult(rows=[_item(11), _item(12), _item(None)])],
    )
    written: list[tuple[int | None, dict[str, Any]]] = []
    audits: list[dict[str, Any]] = []

    async def fake_write(session: Any, *, principal: Any, item: Any, content: Any) -> None:  # noqa: ARG001
        written.append((item.form_instance_id, content))

    async def fake_audit(session: Any, principal: Any, operation: Any, **kwargs: Any) -> None:  # noqa: ARG001
        audits.append({"operation": operation, **kwargs})

    monkeypatch.setattr(aes, "_write_entry_data", fake_write)
    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", _async_return(None))
    monkeypatch.setattr(aes, "_next_archive_revision_no", _async_return(4))
    monkeypatch.setattr(aes, "_archive_attachment_manifest", _async_return([]))

    result = await aes.restore_archive_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(permissions=("maintenance:override",), scope=DataScope.COLLEGE),
        archive_id=ARCHIVE_ID,
        revision_id=REV_ID,
    )

    assert written == [(11, {"a": 1}), (12, {"b": 2})]
    assert result["restored_from"] == 1
    assert result["revision_no"] == 4
    assert result["instances_restored"] == 2
    new_rev = session.added[-1]
    assert new_rev.change_type == "restore"
    assert new_rev.content_json == {"11": {"a": 1}, "12": {"b": 2}}
    assert new_rev.note == "恢复 v1"
    # 历史仍在（旧行未被删）
    assert session.deleted == []
    assert audits[0]["detail"]["revision_no"] == 1
    if status == "archived":
        assert archive.review_kind == "ARCHIVE_AMEND_DRAFT"
        assert archive.review_submitter_id == OWNER_ID


@pytest.mark.asyncio
async def test_restore_rejects_maintenance_archive_and_no_permission() -> None:
    """维护档案 → 400；教师 → 403。"""
    with pytest.raises(BusinessError) as exc:
        await aes.restore_archive_revision(
            _FakeSession(objects={ARCHIVE_ID: _maintenance_archive()}),  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)

    with pytest.raises(BusinessError) as exc2:
        await aes.restore_archive_revision(
            _FakeSession(objects={ARCHIVE_ID: _project_archive()}),  # type: ignore[arg-type]
            principal=_principal(permissions=("maintenance:self:edit",)),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc2.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# §1 删除：当前版本 400
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_delete_non_current_revision_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试清单 #5：非当前版本可删；指向的归档 PDF **保留不动**。"""
    old = _revision(revision_no=1, change_type=aes.CHANGE_SUBMIT, pdf_version_id=88)
    session = _FakeSession(
        objects={ARCHIVE_ID: _project_archive(), REV_ID: old},
        exec_results=[_ExecResult(value=3)],
    )
    audits: list[dict[str, Any]] = []

    async def fake_audit(session: Any, principal: Any, operation: Any, **kwargs: Any) -> None:  # noqa: ARG001
        audits.append({"operation": operation, **kwargs})

    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", _async_return(None))

    result = await aes.delete_archive_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive_id=ARCHIVE_ID,
        revision_id=REV_ID,
    )

    assert session.deleted == [old]
    assert result["revision_no"] == 1
    assert result["current_revision_no"] == 3
    assert result["pdf_version_kept"] is True
    assert audits[0]["detail"]["pdf_version_kept"] is True


@pytest.mark.asyncio
async def test_delete_current_revision_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试清单 #6：当前版本 → 400（明确文案，不是撞外键）。"""
    current = _revision(revision_no=3)
    session = _FakeSession(
        objects={ARCHIVE_ID: _project_archive(), REV_ID: current},
        exec_results=[_ExecResult(value=3)],
    )
    monkeypatch.setattr(aes, "_audit", _async_return(None))
    monkeypatch.setattr(aes, "_emit", _async_return(None))

    with pytest.raises(BusinessError) as exc:
        await aes.delete_archive_revision(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "当前版本不能删除" in str(exc.value)
    assert session.deleted == []


@pytest.mark.asyncio
async def test_delete_rejects_maintenance_archive_and_no_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(BusinessError) as exc:
        await aes.delete_archive_revision(
            _FakeSession(objects={ARCHIVE_ID: _maintenance_archive()}),  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)

    with pytest.raises(BusinessError) as exc2:
        await aes.delete_archive_revision(
            _FakeSession(objects={ARCHIVE_ID: _project_archive()}),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc2.value.code == int(ErrorCode.PERMISSION_DENIED)


# --------------------------------------------------------------------------- #
# 列表 / 单条：只数档案级行；能力位；读权
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_list_archive_revisions_marks_current_and_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _project_archive()
    rows = [_revision(revision_no=3), _revision(id=OTHER_REV_ID, revision_no=2)]
    session = _FakeSession(
        objects={ARCHIVE_ID: archive},
        exec_results=[_ExecResult(rows=rows)],
    )

    async def fake_labels(session: Any, ids: Any) -> dict[int, Any]:  # noqa: ARG001
        return {int(i): (f"u{i}", f"用户{i}") for i in ids}

    monkeypatch.setattr(aes.user_repository, "user_labels", fake_labels)

    data = await aes.list_archive_revisions(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive_id=ARCHIVE_ID,
    )

    assert data["can_restore"] is True and data["can_delete"] is True
    assert [i["revision_no"] for i in data["items"]] == [3, 2]
    assert data["items"][0]["is_current"] is True
    assert data["items"][1]["is_current"] is False
    assert data["items"][0]["created_by_name"] == f"用户{OWNER_ID}"


@pytest.mark.asyncio
async def test_list_archive_revisions_denies_outsider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读权：非成员、非负责人、无管理权限 → 403（预览 = 可读即可）。"""
    session = _FakeSession(objects={ARCHIVE_ID: _project_archive()}, member_id=None)
    with pytest.raises(BusinessError) as exc:
        await aes.list_archive_revisions(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=999),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_get_archive_revision_returns_aggregate_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rev = _revision(content_json={"11": {"a": 1}}, attachment_manifest_json=[{"attachment_id": 7}])
    session = _FakeSession(objects={ARCHIVE_ID: _project_archive(), REV_ID: rev})
    monkeypatch.setattr(
        aes.user_repository, "user_labels", _async_return({OWNER_ID: ("u5", "负责人")})
    )

    data = await aes.get_archive_revision(
        session,  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive_id=ARCHIVE_ID,
        revision_id=REV_ID,
    )

    assert data["content"] == {"11": {"a": 1}}
    assert data["attachments"] == [{"attachment_id": 7}]
    assert data["created_by_name"] == "负责人"


@pytest.mark.asyncio
async def test_get_archive_revision_rejects_material_level_row() -> None:
    """材料维度的行不算档案级版本 → 404（它们走材料端点）。"""
    rev = _revision(maintenance_item_id=5)
    session = _FakeSession(objects={ARCHIVE_ID: _project_archive(), REV_ID: rev})

    with pytest.raises(BusinessError) as exc:
        await aes.get_archive_revision(
            session,  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            revision_id=REV_ID,
        )
    assert exc.value.code == int(ErrorCode.VERSION_NOT_FOUND)


# --------------------------------------------------------------------------- #
# §3.2 写入点 ②：整档提交钩子（submit_archive 只对 PROJECT 落档案级版本）
# --------------------------------------------------------------------------- #
class _SubmitSession:
    def __init__(self) -> None:
        self.flushed = 0

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ARG002
        return _ExecResult(rows=[])

    async def scalars(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ARG002
        return _ExecResult(rows=[])


def _wire_submit(monkeypatch: pytest.MonkeyPatch, archive: SimpleNamespace) -> dict[str, Any]:
    captured: dict[str, Any] = {"revisions": [], "audit": []}
    ctx = ArchiveAccessContext(
        college_id=1,
        department_id=3,
        uploader_id=OWNER_ID,
        responsible_user_id=OWNER_ID,
        status=str(getattr(archive, "status", "draft")),
    )
    monkeypatch.setattr(archive_service, "_get_archive", _async_return(archive))
    monkeypatch.setattr(archive_service, "_context_for", _async_return(ctx))
    monkeypatch.setattr(archive_service, "can_edit", lambda p, c: True)
    monkeypatch.setattr(archive_service, "_reject_maintenance_review", lambda a: None)
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return([]))
    monkeypatch.setattr(archive_service, "_sync_project_items_status", _async_return(None))
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _async_return(None))
    monkeypatch.setattr(archive_service, "_emit_archives", _async_return(None))
    monkeypatch.setattr(archive_service, "_to_detail", _async_return(SimpleNamespace()))
    monkeypatch.setattr(
        archive_repository, "count_versions", _async_return({getattr(archive, "id"): 1})
    )

    async def fake_audit(session: Any, principal: Any, operation: Any, **kwargs: Any) -> None:  # noqa: ARG001
        captured["audit"].append({"operation": operation, **kwargs})

    async def fake_record(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        captured["revisions"].append(kwargs)
        return _revision()

    monkeypatch.setattr(archive_service, "_audit", fake_audit)
    monkeypatch.setattr(aes, "record_archive_revision", fake_record)
    return captured


def test_project_history_is_written_only_after_final_submit_or_approval() -> None:
    """保存 / 审核中不写档案级历史；免审直通、审核通过、修改通过才写。"""
    submit_src = inspect.getsource(archive_service.submit_archive)
    assert "if auto_approved:" in submit_src
    assert "await _record_project_final_revision(" in submit_src

    review_src = inspect.getsource(archive_service.review_archive)
    assert 'if action == "approve" and not is_delete:' in review_src
    assert "await _record_project_final_revision(" in review_src

    amend_src = inspect.getsource(archive_service._review_amend)
    assert "if approved:" in amend_src
    assert "归档后修改审核通过" in amend_src

    amend_submit_src = inspect.getsource(archive_service.submit_amend)
    assert "归档后修改免审提交" in amend_submit_src


@pytest.mark.asyncio
async def test_record_project_final_revision_skips_non_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[dict[str, Any]] = []

    async def fake_record(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        called.append(kwargs)
        return _revision()

    monkeypatch.setattr(aes, "record_archive_revision", fake_record)
    await archive_service._record_project_final_revision(  # noqa: SLF001
        _SubmitSession(),  # type: ignore[arg-type]
        principal=_principal(is_super=True),
        archive=_maintenance_archive(status=str(ArchiveStatus.DRAFT)),
        note="x",
        meta={},
    )
    assert called == []


def test_submit_project_archive_records_submit_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """测试清单 #2：项目档案整档提交 → 一条 `submit` revision，带归档 PDF id。"""
    archive = _project_archive(status=str(ArchiveStatus.DRAFT), current_version_id=88)
    captured = _wire_submit(monkeypatch, archive)

    asyncio.run(
        archive_service.submit_archive(
            _SubmitSession(),  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            meta={},
        )
    )

    assert len(captured["revisions"]) == 1
    assert captured["revisions"][0]["change_type"] == aes.CHANGE_SUBMIT
    assert captured["revisions"][0]["pdf_version_id"] == 88


def test_submit_non_project_archive_skips_archive_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归（测试清单 #10）：非项目档案提交**不落**档案级版本。"""
    archive = _maintenance_archive(status=str(ArchiveStatus.DRAFT))
    captured = _wire_submit(monkeypatch, archive)

    asyncio.run(
        archive_service.submit_archive(
            _SubmitSession(),  # type: ignore[arg-type]
            principal=_principal(is_super=True),
            archive_id=ARCHIVE_ID,
            meta={},
        )
    )

    assert captured["revisions"] == []
