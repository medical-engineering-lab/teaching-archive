"""Phase 91：提交闸门（无审核人不得免审直通）+ 仅附件材料豁免判据 + 编号/提交人/协作人状态列。

对应 docs/phase91-project-material-member-status-and-submit-gate.md §4.1。
"""

from __future__ import annotations

import asyncio
import re

import pytest
from pathlib import Path
from types import SimpleNamespace

from app.core.auth import Principal
from app.core.errors import BusinessError
from app.models.enums import DataScope
from app.repositories import archive_repository
from app.services import archive_entry_service, archive_service

BACKEND_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# 最小桩
# --------------------------------------------------------------------------- #
def _async_return(value):
    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


class _ExecResult:
    """同时支持 .all() / .scalars() / .first() / .scalar_one() 的最小结果桩。

    Phase 93：`submit_archive` 对项目档案追加档案级 revision 写入
    （`record_archive_revision` → `_next_archive_revision_no` 用 `scalar_one()`）。
    """

    def __init__(self, rows) -> None:  # noqa: ANN001
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)

    def scalars(self):  # noqa: ANN201
        return self

    def first(self):  # noqa: ANN201
        return self._rows[0] if self._rows else None

    def scalar_one(self):  # noqa: ANN201
        # 队列打空的场景（如 revision_no 计数）按 coalesce 默认值 0 处理
        return self._rows[0] if self._rows else 0

    def scalar_one_or_none(self):  # noqa: ANN201
        return self._rows[0] if self._rows else None


class FakeSession:
    """队列式假 session：execute / scalars 按调用顺序弹出预设结果。"""

    def __init__(self, results: list | None = None, users: dict | None = None) -> None:
        self._queue = list(results or [])
        self._users = dict(users or {})
        self.flushed = 0
        # Phase 93：submit 对项目档案会新增档案级 revision（session.add）—— 收集备查
        self.added: list = []

    def add(self, obj) -> None:  # noqa: ANN001
        self.added.append(obj)

    async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
        if not self._queue:
            return _ExecResult([])
        return self._queue.pop(0)

    async def scalars(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
        if not self._queue:
            return _ExecResult([])
        return self._queue.pop(0)

    async def get(self, model, pk):  # noqa: ANN001, ANN201
        return self._users.get((getattr(model, "__name__", str(model)), int(pk)))

    async def flush(self) -> None:
        self.flushed += 1


def _principal(*, user_id: int = 1, super_: bool = True) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        roles=["SUPER_ADMIN"] if super_ else ["TEACHER"],
        permissions=frozenset(),
        data_scope=DataScope.ALL if super_ else DataScope.SELF,
        is_super=super_,
        college_id=None,
        department_id=None,
    )


def _archive(**over) -> SimpleNamespace:  # noqa: ANN003
    base = {
        "id": 7,
        "status": "draft",
        "college_id": 10,
        "department_id": 20,
        "uploader_id": 5,
        "responsible_user_id": 5,
        "archive_no": "A-001",
        "name": "测试档案",
        "year": 2026,
        "task_item_id": None,
        "maintenance_item_id": None,
        "archive_type": "PROJECT",
        "archive_mode": "FORM_ONLY",
        "review_kind": None,
        "review_submitter_id": None,
        "updated_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _ctx(**over) -> SimpleNamespace:  # noqa: ANN003
    base = {
        "archive_id": 7,
        "status": "draft",
        "college_id": 10,
        "department_id": 20,
        "uploader_id": 5,
        "responsible_user_id": 5,
        "year": 2026,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _wire_submit(monkeypatch, archive, ctx, reviewers) -> dict:  # noqa: ANN001
    captured: dict = {"audit": [], "notified": []}
    monkeypatch.setattr(archive_service, "_get_archive", _async_return(archive))
    monkeypatch.setattr(archive_service, "_context_for", _async_return(ctx))
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _async_return(False))
    monkeypatch.setattr(archive_service, "_to_detail", _async_return(SimpleNamespace()))
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return(list(reviewers)))

    async def _audit(session, principal, operation, **kwargs):  # noqa: ANN001, ANN202
        captured["audit"].append({"operation": operation, **kwargs})

    monkeypatch.setattr(archive_service, "_audit", _audit)

    import app.services.notification_service as notif

    async def _submitted(session, *, archive, submitted_at, actor_id):  # noqa: ANN001, ANN202
        captured["notified"].append(("submitted", archive.id))
        return 1

    monkeypatch.setattr(notif, "notify_archive_submitted", _submitted)
    return captured


def _code_of(source: str, func_name: str) -> str:
    """取出函数体源码并剥掉注释与 docstring（源码审查断言专用）。"""
    m = re.search(rf"\n(async def {func_name}\(.*?)(?=\nasync def |\ndef |\nclass |\Z)", source, re.S)
    assert m, f"未找到函数 {func_name}"
    body = m.group(1)
    body = re.sub(r'"""[\s\S]*?"""', "", body)
    body = re.sub(r"#[^\n]*", "", body)
    return body


# --------------------------------------------------------------------------- #
# §2.1 / §2.8b 提交闸门（**2026-10-17 修订**：无审核人 = 免审直通）
# --------------------------------------------------------------------------- #
def test_project_archive_submit_auto_approved_when_no_reviewer(monkeypatch) -> None:
    """项目档案 + 无审核人 → **免审直通归档**（原「非超管 400」已废止，DR-010 修订）。"""
    archive = _archive()
    captured = _wire_submit(monkeypatch, archive, _ctx(), reviewers=[])
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    asyncio.run(
        archive_service.submit_archive(
            FakeSession(),  # 项目成员查询 → 空（无协作人也允许提交，§2.2）
            principal=_principal(user_id=5, super_=False),
            archive_id=7,
            meta={},
        )
    )
    assert archive.status == "archived"
    assert captured["audit"][0]["detail"]["auto_approved"] is True
    assert captured["notified"] == []


def test_super_admin_non_owner_submit_forbidden(monkeypatch) -> None:
    """Phase 191：超管不是当前负责人时不能代提交。"""
    archive = _archive()
    _wire_submit(monkeypatch, archive, _ctx(), reviewers=[])
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            archive_service.submit_archive(
                FakeSession(),
                principal=_principal(user_id=1, super_=True),
                archive_id=7,
                meta={},
            )
        )
    assert exc.value.status_code == 403
    assert archive.status == "draft"


def test_project_archive_submit_with_reviewer_goes_submitted(monkeypatch) -> None:
    """项目档案 + 有审核人 → submitted 并通知审核人（回归）；无协作人也允许提交（§2.2）。"""
    archive = _archive()
    captured = _wire_submit(monkeypatch, archive, _ctx(), reviewers=[99])
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    asyncio.run(
        archive_service.submit_archive(
            FakeSession(),
            principal=_principal(user_id=5, super_=False),
            archive_id=7,
            meta={},
        )
    )
    assert archive.status == "submitted"
    assert captured["notified"] == [("submitted", 7)]


def test_submit_gate_source_review() -> None:
    """源码审查（剥注释后）：**空集 = 一律免审直通**（2026-10-17 修订，DR-010）。

    钉住三件事：① `auto_approved` 只由「空集 / 超管」决定，**不再有层级豁免分支**；
    ② 那句 400「尚未配置审核人」**已彻底消失**（连同 `_review_exempt`）；
    ③ 其余闸门（内容闸 / 协作人 ready）保持不变。

    Phase 154 修订：③ 之外新增「`ATTACHMENT_ONLY` 实时复核文件材料」——
    §2.8「豁免判据不看档案形态」仍然成立（免审只看审核集），但**内容闸**
    必须对仅文件项目按文件材料实时计数，故 `ATTACHMENT_ONLY` 重新出现在本函数里。
    """
    src = Path(archive_service.__file__).read_text(encoding="utf-8")
    body = _code_of(src, "submit_archive")
    assert "auto_approved = bool(principal.is_super) or not reviewers" in body
    assert "_review_exempt" not in body
    assert "尚未配置审核人" not in body
    assert "_has_any_material_content" in body
    # §2.8：豁免判据不再看档案形态 —— 原断言「ATTACHMENT_ONLY 不出现在 submit_archive」。
    # **Phase 154 反转**：`ATTACHMENT_ONLY` 项目改为提交时**实时复核**文件材料
    # （A 通道也拦「确认后把文件删了」），因此这里断言它必须出现、且必须走材料计数。
    assert "ATTACHMENT_ONLY" in body
    assert "_member_file_material_counts" in body
    # §2.2：协作人闸门判据保持现状（防「顺手收紧」）
    assert 'role != "OWNER" and m.status != "ready"' in body


def test_manual_require_review_fully_removed() -> None:
    """§2.1.4：`manual_require_review` 在 app/ 内零命中（函数 / 常量 / 种子全删）。

    断言前剥掉 `#` 注释与 docstring —— 注释里允许提及该键的历史沿革。
    """
    hits = []
    for py in (BACKEND_ROOT / "app").rglob("*.py"):
        text = py.read_text(encoding="utf-8")
        text = re.sub(r'"""[\s\S]*?"""', "", text)
        text = re.sub(r"#[^\n]*", "", text)
        if "manual_require_review" in text:
            hits.append(str(py))
    assert hits == []


# --------------------------------------------------------------------------- #
# §2.8 仅附件材料豁免判据：_has_any_material_content 矩阵
# --------------------------------------------------------------------------- #
def test_has_any_material_content_no_items() -> None:
    """无材料 → False。"""
    session = FakeSession(results=[_ExecResult([])])  # scalars(MaintenanceItem.id) → 空
    archive = _archive()
    assert asyncio.run(archive_service._has_any_material_content(session, archive)) is False


def test_has_any_material_content_with_revision() -> None:
    """材料有内容版本 → True（不再查附件 / PDF）。"""
    session = FakeSession(
        results=[
            _ExecResult([11]),  # scalars → item_ids
            _ExecResult([(101,)]),  # execute revision limit 1 → first() 非空
        ]
    )
    assert asyncio.run(archive_service._has_any_material_content(session, _archive())) is True


def test_has_any_material_content_attachment_only() -> None:
    """仅附件材料（无 revision、有未软删附件）→ True —— 这正是线上 234 的形态。"""
    session = FakeSession(
        results=[
            _ExecResult([11]),
            _ExecResult([]),  # revision → 空
            _ExecResult([(55,)]),  # attachment → 有
        ]
    )
    assert asyncio.run(archive_service._has_any_material_content(session, _archive())) is True


def test_has_any_material_content_with_pdf() -> None:
    """无 revision 无附件、但材料版本已回指归档 PDF → True。"""
    session = FakeSession(
        results=[
            _ExecResult([11]),
            _ExecResult([]),  # revision
            _ExecResult([]),  # attachment
            _ExecResult([(77,)]),  # pdf
        ]
    )
    assert asyncio.run(archive_service._has_any_material_content(session, _archive())) is True


def test_has_any_material_content_all_empty() -> None:
    """材料全空（无 revision / 附件已软删 / 无 PDF）→ False（真空档案仍被拦）。"""
    session = FakeSession(
        results=[_ExecResult([11]), _ExecResult([]), _ExecResult([]), _ExecResult([])]
    )
    assert asyncio.run(archive_service._has_any_material_content(session, _archive())) is False


# --------------------------------------------------------------------------- #
# §2.3.1 编号提前生成：ensure_entry_no 幂等
# --------------------------------------------------------------------------- #
def _item(**over) -> SimpleNamespace:  # noqa: ANN003
    base = {
        "id": 11,
        "archive_id": 7,
        "user_id": 5,
        "form_id": None,
        "form_instance_id": None,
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


def test_ensure_entry_no_generates_on_first_content() -> None:
    """首次落内容 → 生成 `{工号}-{yyyyMMdd-HHmm}` 并写回 item。"""
    owner = SimpleNamespace(id=5, employee_no="12314", real_name="王老师")
    session = FakeSession(users={("User", 5): owner})
    item = _item()
    entry_no = asyncio.run(archive_entry_service.ensure_entry_no(session, item))
    assert entry_no.startswith("12314-")
    assert item.entry_no == entry_no


def test_ensure_entry_no_idempotent() -> None:
    """已有编号 → 原样返回、不覆盖（幂等）；第二次保存编号不变。"""
    session = FakeSession()
    item = _item(entry_no="12314-20261006-1844")
    assert asyncio.run(archive_entry_service.ensure_entry_no(session, item)) == "12314-20261006-1844"
    assert item.entry_no == "12314-20261006-1844"
    assert session.flushed == 0  # 已有编号时不触发写库


def test_ensure_entry_no_fallback_when_owner_missing() -> None:
    """取不到归属人 → NOEMP 兜底（与 build_entry_no 同口径）。"""
    session = FakeSession()
    item = _item()
    entry_no = asyncio.run(archive_entry_service.ensure_entry_no(session, item))
    assert entry_no.startswith("NOEMP-")


def test_record_entry_revision_fills_entry_no(monkeypatch) -> None:
    """接线审查 + 行为：record_entry_revision 开头即补编号（唯一漏斗）。"""
    src = Path(archive_entry_service.__file__).read_text(encoding="utf-8")
    body = _code_of(src, "record_entry_revision")
    assert "await ensure_entry_no(session, item)" in body


# --------------------------------------------------------------------------- #
# §2.3.2 / §2.4.1 _entry_reads：提交人回落 + 协作人状态三字段
# --------------------------------------------------------------------------- #
def _wire_entry_reads(monkeypatch) -> None:
    """_entry_reads 依赖的 repository / 纯函数打桩（只桩查询外部的部分）。"""
    monkeypatch.setattr(
        archive_entry_service.user_repository,
        "user_labels",
        _async_return({5: ("wang", "王老师"), 99: ("li", "李老师")}),
    )


def _entry_reads_session(*, revisions, members, attach_counts) -> FakeSession:
    """按 _entry_reads 的查询顺序排队列：
    0. **Phase 100 §2/§3** 当前人在项目档案里的成员身份
       （`project_member_read_scope` → `execute(...).first()`）→ 空 = 非成员 / 非协作人
    1. revision counts → [(item_id, total)]
    2. latest revisions → scalars().all()
    3. attachment counts → [(item_id, total)]
    4. ArchiveMember rows → scalars().all()
    """
    return FakeSession(results=[
        _ExecResult([]),  # 0) Phase 100：当前人的项目成员身份（空 = 非成员）
        _ExecResult([(11, len(revisions))] if revisions else []),
        _ExecResult(list(revisions)),
        _ExecResult(attach_counts),
        _ExecResult(list(members)),
    ])


def test_entry_reads_submitter_falls_back_to_owner(monkeypatch) -> None:
    """§2.3.2：未提交（无 submit 版本）→ submitted_by 回落材料归属人。"""
    _wire_entry_reads(monkeypatch)
    item = _item()
    archive = _archive()
    session = _entry_reads_session(revisions=[], members=[], attach_counts=[])

    rows = asyncio.run(
        archive_entry_service._entry_reads(
            session,
            principal=_principal(user_id=5, super_=False),
            archive=archive,
            items=[item],
        )
    )
    assert rows[0]["submitted_by"] == 5
    assert rows[0]["submitted_by_name"] == "王老师"
    assert rows[0]["submitted_at"] is None  # submitted_at 不动（§2.3.2）


def test_entry_reads_submitter_from_latest_submit_revision(monkeypatch) -> None:
    """回归：已提交 → submitted_by 仍取最新 submit 版本的 created_by。"""
    _wire_entry_reads(monkeypatch)
    item = _item()
    submit_rev = SimpleNamespace(
        id=101,
        maintenance_item_id=11,
        revision_no=2,
        change_type=archive_entry_service.CHANGE_SUBMIT,
        created_by=99,
        created_at=None,
        pdf_version_id=None,
    )
    session = _entry_reads_session(revisions=[submit_rev], members=[], attach_counts=[])

    rows = asyncio.run(
        archive_entry_service._entry_reads(
            session,
            principal=_principal(user_id=5, super_=False),
            archive=_archive(),
            items=[item],
        )
    )
    assert rows[0]["submitted_by"] == 99
    assert rows[0]["submitted_by_name"] == "李老师"


def test_entry_reads_member_fields_for_project_archive(monkeypatch) -> None:
    """§2.4.1：项目档案 → member_id / member_name / member_status 三字段齐（按 user_id 关联）。"""
    _wire_entry_reads(monkeypatch)
    item = _item()
    member = SimpleNamespace(id=31, archive_id=7, user_id=5, role="CONTRIBUTOR", status="ready")
    session = _entry_reads_session(revisions=[], members=[member], attach_counts=[])

    rows = asyncio.run(
        archive_entry_service._entry_reads(
            session,
            principal=_principal(user_id=5, super_=False),
            archive=_archive(),
            items=[item],
        )
    )
    assert rows[0]["member_id"] == 31
    assert rows[0]["member_name"] == "王老师"
    assert rows[0]["member_status"] == "ready"


def test_entry_reads_member_fields_none_for_maintenance(monkeypatch) -> None:
    """§2.4.1：维护档案（无 ArchiveMember）→ 三字段全 None（不报错、一次批量查询非 N+1）。"""
    _wire_entry_reads(monkeypatch)
    item = _item()
    archive = _archive(archive_type="MAINTENANCE")
    session = _entry_reads_session(revisions=[], members=[], attach_counts=[])

    rows = asyncio.run(
        archive_entry_service._entry_reads(
            session,
            principal=_principal(user_id=5, super_=False),
            archive=archive,
            items=[item],
        )
    )
    assert rows[0]["member_id"] is None
    assert rows[0]["member_name"] is None
    assert rows[0]["member_status"] is None
