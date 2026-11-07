"""Phase 72「保存 / 提交分离」（`docs/phase72-maintenance-material-model.md` §6.2）。

- **保存 ≠ 提交**：保存只落 `archive_revision(save)`，**不出 PDF**（响应 `pdf_version_id` 恒 null）；
  提交落 `archive_revision(submit)` + 生成归档 PDF，**可多次提交**；
- 命名编号（§6.6）：`entry_no = {工号}-{yyyyMMdd-HHmm}`；自动材料名
  `{表名}-{工号}-{时间}`，仅附件材料用 `维护材料-{工号}-{时间}`；
- 提交后 `status='finalized'` 只表示「已提交过」，不再是闸门。

沿用 phase64/71 的打桩 session + monkeypatch 手法（本机无 PG）。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import BusinessError
from app.models.archive import Archive, ArchiveRevision
from app.models.form import ArchiveForm
from app.models.maintenance import MaintenanceItem
from app.models.user import User
from app.repositories import audit_repository
from app.services import archive_entry_service, system_config_service

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ENTRY_ID = 731
ARCHIVE_ID = 161
OWNER_ID = 9

_BIZ_NOW = dt.datetime(2026, 10, 6, 18, 44, tzinfo=dt.timezone(dt.timedelta(hours=8)))


# --------------------------------------------------------------------------- #
# 打桩（照 phase64 手法精简）
# --------------------------------------------------------------------------- #
class _ExecResult:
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


class _FakeSession:
    def __init__(self, *results: _ExecResult) -> None:
        self.queue = list(results)
        self.get_map: dict[tuple[Any, int], Any] = {}
        self.added: list[Any] = []

    async def execute(self, stmt: Any) -> _ExecResult:
        return self.queue.pop(0) if self.queue else _ExecResult()

    def when_get(self, model: Any, ident: int, obj: Any) -> None:
        self.get_map[(model, int(ident))] = obj

    async def get(self, model: Any, ident: Any) -> Any:
        return self.get_map.get((model, int(ident)))

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


def _principal(user_id: int = OWNER_ID, *, permissions: tuple[str, ...] = ("maintenance:self:edit",)):
    from app.core.auth import Principal

    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(permissions),
        is_super=False,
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
        "archive_type": "MAINTENANCE",
        # Phase 73 §5.1：建档即 draft（未归档）；提交不改状态，auto_submit_due 才置 archived
        "status": "draft",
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
    }
    values.update(overrides)
    return MaintenanceItem(**values)


@pytest.fixture(autouse=True)
def _silence_audit_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(archive_entry_service, "_emit", fake_emit)


@pytest.fixture()
def biz_now(monkeypatch: pytest.MonkeyPatch) -> dt.datetime:
    async def fake_business_now(session: Any) -> dt.datetime:
        return _BIZ_NOW

    monkeypatch.setattr(system_config_service, "business_now", fake_business_now)
    return _BIZ_NOW


def _stub_identity_env(session: _FakeSession, employee_no: str = "12314") -> None:
    session.when_get(User, OWNER_ID, SimpleNamespace(id=OWNER_ID, employee_no=employee_no))
    session.when_get(ArchiveForm, 7, ArchiveForm(id=7, form_no="18-1", name="发展史", form_type="text"))


# --------------------------------------------------------------------------- #
# 1) 命名与编号（纯函数）
# --------------------------------------------------------------------------- #
def test_build_entry_no_format() -> None:
    assert archive_entry_service.build_entry_no("12314", at=_BIZ_NOW) == "12314-20261006-1844"


def test_build_entry_no_falls_back_without_employee_no() -> None:
    assert archive_entry_service.build_entry_no("", at=_BIZ_NOW) == "NOEMP-20261006-1844"


def test_build_entry_title_with_form() -> None:
    assert (
        archive_entry_service.build_entry_title("发展史", "12314", at=_BIZ_NOW)
        == "发展史"
    )


def test_build_entry_title_attachment_only() -> None:
    assert (
        archive_entry_service.build_entry_title(None, "12314", at=_BIZ_NOW, attachment_only=True)
        == "附件材料"
    )
    assert (
        archive_entry_service.build_entry_title("", "12314", at=_BIZ_NOW)
        == "附件材料"
    )


# --------------------------------------------------------------------------- #
# 2) 保存：不出 PDF
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_save_does_not_generate_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 72 §2 决策 1：保存只落 `save` revision，**不出 PDF**。"""
    archive = _archive()
    item = _item()
    session = _FakeSession(_ExecResult(rows=[item]))
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)

    captured: dict[str, Any] = {}

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return ArchiveRevision(
            id=5501, archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
            revision_no=5, change_type=archive_entry_service.CHANGE_SAVE,
        )

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.save_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        content={"rows": []},
    )

    assert captured["change_type"] == archive_entry_service.CHANGE_SAVE
    assert captured["generate_pdf"] is False
    assert result["pdf_version_id"] is None  # 保存不再出 PDF
    assert result["revision_no"] == 5


# --------------------------------------------------------------------------- #
# 3) 提交：submit 版本 + PDF + 身份生成 + 可多次
# --------------------------------------------------------------------------- #
def _submit_session(item: MaintenanceItem, archive: Archive) -> _FakeSession:
    session = _FakeSession(_ExecResult(scalar=3))  # _next_revision_no → 3
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)
    _stub_identity_env(session)
    return session


@pytest.mark.asyncio
async def test_submit_records_submit_revision_and_identity(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    item = _item()
    archive = _archive()
    session = _submit_session(item, archive)

    captured: dict[str, Any] = {}

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return ArchiveRevision(
            id=5502, archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
            revision_no=3, change_type=archive_entry_service.CHANGE_SUBMIT,
            title=kwargs.get("title"), entry_no=kwargs.get("entry_no"), pdf_version_id=8801,
        )

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.submit_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
    )

    assert captured["change_type"] == archive_entry_service.CHANGE_SUBMIT
    assert captured["generate_pdf"] is True
    assert captured["title"] == "发展史"
    assert captured["entry_no"] == "12314-20261006-1844"
    assert captured["pdf_name_hint"] == "发展史"
    # 材料状态与身份落库
    assert item.status == "finalized"
    assert item.submitted_at is not None
    assert item.title == "发展史"
    assert item.entry_no == "12314-20261006-1844"
    # 响应契约
    assert result["pdf_version_id"] == 8801
    assert result["entry_no"] == "12314-20261006-1844"
    assert result["title"] == "发展史"
    assert result["submitted_at"] is not None


@pytest.mark.asyncio
async def test_submit_uses_custom_title_and_keeps_existing_entry_no(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    item = _item(entry_no="12314-20260901-0900")
    archive = _archive()
    session = _submit_session(item, archive)

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        return ArchiveRevision(
            id=5503, archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
            revision_no=3, change_type="submit", title=kwargs.get("title"),
            entry_no=kwargs.get("entry_no"), pdf_version_id=8802,
        )

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.submit_archive_entry(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        entry_id=ENTRY_ID,
        title="我的补充说明",
    )

    assert result["title"] == "我的补充说明"  # 老师填的名字优先
    assert result["entry_no"] == "12314-20260901-0900"  # 已有编号不回改
    assert item.title == "我的补充说明"


@pytest.mark.asyncio
async def test_submit_allows_multiple_submissions(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    """已 `finalized` 的材料**可再次提交**（每次一条 submit revision + 新 PDF）。"""
    item = _item(status="finalized", entry_no="12314-20261006-1800", title="发展史-12314-20261006-1800")
    archive = _archive()
    session = _submit_session(item, archive)

    count = {"n": 0}

    async def fake_next(sess: Any, item_id: int) -> int:
        return 3

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        count["n"] += 1
        return ArchiveRevision(
            id=5504 + count["n"], archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
            revision_no=2 + count["n"], change_type="submit", pdf_version_id=8800 + count["n"],
        )

    monkeypatch.setattr(archive_entry_service, "_next_revision_no", fake_next)
    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    first = await archive_entry_service.submit_archive_entry(
        session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
    )
    second = await archive_entry_service.submit_archive_entry(
        session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
    )

    assert count["n"] == 2  # 两次都成功
    assert first["revision_no"] != second["revision_no"]
    assert first["pdf_version_id"] != second["pdf_version_id"]


@pytest.mark.asyncio
async def test_submit_blocked_for_cancelled(biz_now: dt.datetime) -> None:
    item = _item(status="cancelled")
    archive = _archive()
    session = _submit_session(item, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.submit_archive_entry(
            session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
        )
    assert "已作废" in exc.value.message


@pytest.mark.asyncio
async def test_submit_requires_revision_first(biz_now: dt.datetime) -> None:
    item = _item()
    archive = _archive()
    session = _FakeSession(_ExecResult(scalar=0))  # 无任何版本
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)
    _stub_identity_env(session)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.submit_archive_entry(
            session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
        )
    assert "该材料还没有内容" in exc.value.message


@pytest.mark.asyncio
async def test_submit_identity_attachment_only_title(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    """仅附件材料（无表）的自动材料名 = `维护材料-{工号}-{时间}`。"""
    item = _item(form_id=None)
    archive = _archive()
    session = _FakeSession(_ExecResult(scalar=2))
    session.when_get(MaintenanceItem, ENTRY_ID, item)
    session.when_get(Archive, ARCHIVE_ID, archive)
    session.when_get(User, OWNER_ID, SimpleNamespace(id=OWNER_ID, employee_no="12314"))

    async def fake_record(sess: Any, **kwargs: Any) -> Any:
        return ArchiveRevision(
            id=5510, archive_id=ARCHIVE_ID, maintenance_item_id=ENTRY_ID,
            revision_no=2, change_type="submit", pdf_version_id=8810,
        )

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    result = await archive_entry_service.submit_archive_entry(
        session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
    )
    assert result["title"] == "附件材料"


# --------------------------------------------------------------------------- #
# 4) 编辑权按档案归档状态（Phase 73 §5.2 状态矩阵，替换 Phase 72 截止矩阵）
# --------------------------------------------------------------------------- #
def test_material_edit_matrix_unarchived_owner_editable() -> None:
    """未归档（draft）：负责人可改 —— **含已提交（finalized）、含已过截止**
    （Phase 73：截止时间不再是编辑闸门，到期自动归档前一直是未归档态）。"""
    item = _item(deadline=dt.date(2026, 10, 1), status="finalized")
    archive = _archive()  # status=draft
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        _principal(), item, archive=archive
    )
    assert ok is True and reason is None


def test_material_edit_matrix_unarchived_non_owner_readonly() -> None:
    """未归档：非本人（含管理员）→ (False, None)——纯权限问题由 can_write_entry 兜底。"""
    item = _item()
    archive = _archive()
    outsider = _principal(user_id=777)
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        outsider, item, archive=archive
    )
    assert ok is False and reason is None

    admin = _principal(user_id=5, permissions=("maintenance:configure",))
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        admin, item, archive=archive
    )
    assert ok is False and reason is None  # 管理员未归档只读（但可删 §5.4）


def test_material_edit_matrix_archived_owner_readonly() -> None:
    """已归档：负责人 (False, 'maintenance_archived')——归档后本人只读。"""
    item = _item()
    archive = _archive(status="archived")
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        _principal(), item, archive=archive
    )
    assert ok is False and reason == "maintenance_archived"


def test_material_edit_matrix_archived_admin_editable() -> None:
    """已归档：教研/学院管理员 (True, None)——**Phase 78 §2.3 (B)** 起可直接改
    （首次保存即进「修改中」，改完走 `amend-submit` 审核；**不再要求先「申请修改」**）。

    ⚠️ 本轮**口径反转**：替换 Phase 73 的「归档后管理员也必须先发起修改申请」。
    """
    item = _item()
    archive = _archive(status="archived")
    admin = _principal(user_id=5, permissions=("maintenance:configure",))
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        admin, item, archive=archive
    )
    assert ok is True and reason is None

    # 组织范围外的管理员（college=99，档案归 college=1）→ 仍只读
    from app.core.auth import Principal

    out_of_scope = Principal(
        user_id=6, username="u6", real_name="用户6", college_id=99, department_id=3,
        permissions=frozenset({"maintenance:configure"}), is_super=False,
    )
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        out_of_scope, item, archive=archive
    )
    assert ok is False and reason == "maintenance_archived"


def test_material_edit_matrix_archived_super_editable() -> None:
    """已归档：超管 (True, None)——与项目档案「超管自由修改」同口径。"""
    item = _item()
    archive = _archive(status="archived")
    from app.core.auth import Principal

    sup = Principal(
        user_id=1, username="root", real_name="超管", college_id=None,
        department_id=None, permissions=frozenset(), is_super=True,
    )
    ok, reason = archive_entry_service.can_edit_maintenance_material(sup, item, archive=archive)
    assert ok is True and reason is None


def test_material_edit_matrix_archived_amend_applicant_editable() -> None:
    """已归档 + 「修改中」（ARCHIVE_AMEND_DRAFT）：申请人本人 (True, None)；
    **无关人**（非申请人、无管理权）仍只读。

    （Phase 78 §2.3：同为管理员但**非申请人**时也**可改** —— 见
    `test_material_edit_matrix_archived_admin_editable`；此处只验证「无关人」这一极端。）
    """
    item = _item()
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=5)
    admin_applicant = _principal(user_id=5, permissions=("maintenance:configure",))
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        admin_applicant, item, archive=archive
    )
    assert ok is True and reason is None

    outsider = _principal(user_id=777)  # 无关人（非申请人、无管理权）
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        outsider, item, archive=archive
    )
    assert ok is False and reason == "maintenance_archived"


def test_material_edit_without_archive_defaults_unarchived() -> None:
    """archive 未传（None）按未归档处理（调用方在档案上下文里应显式传入）。"""
    item = _item()
    ok, reason = archive_entry_service.can_edit_maintenance_material(_principal(), item)
    assert ok is True and reason is None


def test_material_edit_cancelled_reason_code() -> None:
    """cancelled → (False, 'maintenance_cancelled')（复用 Phase 71 原因码）。"""
    item = _item(status="cancelled")
    ok, reason = archive_entry_service.can_edit_maintenance_material(
        _principal(), item, archive=_archive()
    )
    assert ok is False and reason == "maintenance_cancelled"


@pytest.mark.asyncio
async def test_submit_owner_forbidden_when_archived(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    """已归档后本人提交 → 403「档案已归档…请先发起修改申请」。"""

    item = _item()
    archive = _archive(status="archived")
    session = _submit_session(item, archive)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.submit_archive_entry(
            session, principal=_principal(), entry_id=ENTRY_ID  # type: ignore[arg-type]
        )
    assert "已归档" in exc.value.message
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_submit_amend_applicant_forbidden_when_archived(
    monkeypatch: pytest.MonkeyPatch, biz_now: dt.datetime
) -> None:
    """已归档 + 修改中：**材料级提交也被挡回**（Phase 78 §8.2-2，口径反转）。

    归档态下材料级「提交」会直接生成 submit 版本 = **绕开审核**；能编辑的管理员
    也只应「改内容」，改动由**填报页**的「提交审核 / 提交」走 `amend-submit`。
    （Phase 83 §2.3：提交入口已从档案详情迁到填报页，文案与断言同步改。）
    （替换 Phase 72 的「申请人材料级提交放行」。）
    """

    item = _item()
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=5)
    session = _submit_session(item, archive)

    async def fake_record(sess: Any, **kwargs: Any) -> Any:  # pragma: no cover - 不应被调用
        raise AssertionError("归档态材料级提交不应落 submit 版本")

    monkeypatch.setattr(archive_entry_service, "record_entry_revision", fake_record)

    with pytest.raises(BusinessError) as exc:
        await archive_entry_service.submit_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=5, permissions=("maintenance:configure",)),
            entry_id=ENTRY_ID,
        )
    assert exc.value.status_code == 403
