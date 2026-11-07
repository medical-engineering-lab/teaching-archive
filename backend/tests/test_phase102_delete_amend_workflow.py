"""Phase 102 测试：维护档案删除走 `ARCHIVE_DELETE` + 材料删除进 `ARCHIVE_AMEND`
+ 管理端修改归档材料（提交 / 废弃）+ 列表删除能力位。

覆盖（docs/phase102-maintenance-delete-and-amend-workflow.md §7）：

**§2 维护档案管理删除**
  - 教研发起 → `submitted` + `review_kind=ARCHIVE_DELETE` + `prev_status` 保留 + 审计；
  - 无审核人 + 非超管 → **400「未配置审核人，不能申请删除」**（推翻「一律直接软删」旧兜底）；
  - 超管 / 学院（COLLEGE 同院）→ 直接软删（`can_delete` 直删闸不变）；
  - 审核中（submitted）→ 409。

**§3 材料删除真正进入 `ARCHIVE_AMEND`**（2026-10-17 反转，见 DR-013）
  - review 模式：**只登记待删**，不再调 `_submit_material_delete_amend`；
    返回体 `pending` 恒 True / `submitted` 恒 False，档案保持「修改中」；
  - direct 模式：仍走 `_hard_delete_material`（审计 action 不变）；
  - **至少留 1 条材料**闸在两条路径**之前**（先过闸再分模式）；
  - `_submit_material_delete_amend` 已整体移除（送审唯一入口 = 详情页「提交修改并审核」）。

**§4 归档修改两段式**
  - `has_pending_amend`（纯状态位）/ `can_discard_amend`（= 提交口径，超管不开后门）；
  - `discard_amend_draft`：非申请人 403 / 非「修改中」400 /
    成功 → `settle=False` 还原 + 清 review 状态 + 审计 `amend_discard`；
  - `submit_maintenance_archive` 在 `ARCHIVE_AMEND_DRAFT` 状态被拒（Phase 101 回归）。

**§2.2 列表能力位**
  - `search_archives` 行级 `can_delete` 与直删闸 `can_delete(principal, ctx)` 同源。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.core.errors import BusinessError
from app.models.enums import ArchiveType
from app.schemas.archives import ArchiveRead
from app.services import archive_entry_service as aes
from app.services import archive_service

NOW = datetime(2026, 10, 9, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- 工具


def _principal(
    *,
    user_id: int = 6,
    is_super: bool = False,
    permissions: tuple[str, ...] = ("maintenance:configure",),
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
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _archive(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": 277,
        "name": "维护档案",
        "archive_no": "M-1-3-S1-202500-6",
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": "archived",
        "college_id": 1,
        "department_id": 3,
        "responsible_user_id": 6,
        "uploader_id": 6,
        "review_kind": None,
        "review_submitter_id": None,
        "prev_status": None,
        "deleted_at": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _ctx(**over: Any) -> Any:
    values: dict[str, Any] = {
        "college_id": 1,
        "department_id": 3,
        "uploader_id": 6,
        "responsible_user_id": 6,
        "status": "archived",
        "grant_level": None,
        "item_responsible_id": None,
        "member_user_ids": frozenset(),
    }
    values.update(over)
    return SimpleNamespace(**values)


def _item(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": 701,
        "archive_id": 277,
        "status": "finalized",
        "prev_status": None,
        # Phase 154：删除路径要先抓 `user_id` 标量（真删后 item 已不在会话里），
        # 再判是不是文件材料；生产行的这两列都非空，桩要与真实行一致。
        "user_id": 6,
        "form_id": 12,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _async_ret(value: Any) -> Any:
    async def _f(*_args: Any, **_kwargs: Any) -> Any:
        return value

    return _f


def _recorder(sink: list[Any], ret: Any = None) -> Any:
    async def _f(*args: Any, **kwargs: Any) -> Any:
        sink.append({"args": args, "kwargs": kwargs})
        return ret

    return _f


class _EmptyScalars:
    """`session.scalars(...)` 的空结果（`.all()` → `[]`）。"""

    def all(self) -> list[Any]:
        return []


class _DetailSession:
    """最小会话：flush + add + scalar(s)。

    - `discard_amend_draft` 的终态同步用它；
    - **Phase 130 §A3** 起 `delete_maintenance_material` 也会先调一次
      `current_amend_round_id`（判「本轮新增材料」）→ 需要 `scalar`；打桩下返回 `None`
      = 取不到本轮锚点（与本文件「模式已由 monkeypatch 固定」的断言一致）。
    """

    def __init__(self) -> None:
        self.flushed = 0
        self.added: list[Any] = []

    async def scalar(self, _statement: Any) -> None:
        return None

    async def scalars(self, _statement: Any) -> _EmptyScalars:
        # Phase 109：`discard_amend_draft` 的终态会调 `_sync_project_items_status`
        # （PROJECT 档案上查一次材料）。这里返回空材料集 —— 等价「没有材料需要同步」。
        return _EmptyScalars()

    async def flush(self) -> None:
        self.flushed += 1

    def add(self, obj: Any) -> None:
        self.added.append(obj)


# ----------------------------------------------------- §2 维护档案删除走 DELETE 审核


def _wire_delete_or_request(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: Any,
    reviewers: list[int],
    audits: list[dict[str, Any]],
    notices: list[dict[str, Any]] | None = None,
) -> list[Any]:
    deleted: list[int] = []
    monkeypatch.setattr(archive_service, "_get_archive", _async_ret(archive))
    monkeypatch.setattr(archive_service, "_context_for", _async_ret(_ctx()))
    monkeypatch.setattr(archive_service, "_resolve_reviewers_for_submitter", _async_ret(reviewers))
    monkeypatch.setattr(archive_service, "_audit", _recorder(audits))
    monkeypatch.setattr(archive_service, "_emit_archives", _async_ret(None))
    monkeypatch.setattr(
        archive_service, "delete_archive", _recorder(deleted)
    )

    from app.services import notification_service

    monkeypatch.setattr(
        notification_service,
        "notify_archive_submitted",
        _recorder(notices if notices is not None else []),
    )
    return deleted


@pytest.mark.asyncio
async def test_delete_request_department_admin_goes_to_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    audits: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    deleted = _wire_delete_or_request(
        monkeypatch, archive=archive, reviewers=[7], audits=audits, notices=notices
    )
    principal = _principal(
        user_id=6,
        permissions=("archive:delete", "maintenance:configure"),
        data_scope=DataScope.DEPARTMENT,
    )
    result = await archive_service.delete_or_request(
        _DetailSession(),  # type: ignore[arg-type]
        principal=principal,
        archive_id=277,
        reason="重复建档",
        meta={},
    )
    assert deleted == []
    assert result["review_requested"] is True
    assert result["review_kind"] == archive_service.REVIEW_KIND_DELETE
    assert archive.status == "submitted"
    assert archive.prev_status == "archived"
    assert archive.review_submitter_id == 6
    assert audits[0]["kwargs"]["detail"]["action"] == "delete_request"
    assert notices


@pytest.mark.asyncio
async def test_delete_request_without_reviewer_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    _wire_delete_or_request(monkeypatch, archive=archive, reviewers=[], audits=[])
    principal = _principal(
        permissions=("archive:delete", "maintenance:configure"),
        data_scope=DataScope.DEPARTMENT,
    )
    with pytest.raises(BusinessError) as exc:
        await archive_service.delete_or_request(
            _DetailSession(),  # type: ignore[arg-type]
            principal=principal,
            archive_id=277,
            reason="重复建档",
            meta={},
        )
    assert "未配置审核人" in exc.value.message


@pytest.mark.asyncio
async def test_delete_college_admin_is_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive()
    deleted = _wire_delete_or_request(
        monkeypatch, archive=archive, reviewers=[7], audits=[]
    )
    principal = _principal(
        user_id=9,
        permissions=("archive:delete", "maintenance:override"),
        college_id=1,
        department_id=None,
        data_scope=DataScope.COLLEGE,
    )
    result = await archive_service.delete_or_request(
        _DetailSession(),  # type: ignore[arg-type]
        principal=principal,
        archive_id=277,
        reason="重复建档",
        meta={},
    )
    assert deleted[0]["kwargs"]["archive_id"] == 277
    assert result["deleted"] is True
    assert result["review_requested"] is False


def test_archive_delete_review_is_not_blocked_as_maintenance_review() -> None:
    archive = _archive(
        status="submitted", review_kind=archive_service.REVIEW_KIND_DELETE
    )
    assert archive_service._reject_maintenance_review(archive) is None


# ------------------------------------------- §3 材料删除真正进入 ARCHIVE_AMEND


def _wire_delete_material(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: str,
    item: Any,
    archive: Any,
) -> tuple[list[Any], list[Any], list[Any]]:
    loaded: list[Any] = []
    cancelled: list[dict[str, Any]] = []
    hard_deleted: list[dict[str, Any]] = []
    monkeypatch.setattr(aes, "_load_entry", _async_ret((item, archive)))
    monkeypatch.setattr(aes, "material_delete_mode", lambda *_a, **_k: mode)
    monkeypatch.setattr(
        aes, "_ensure_not_last_material", _recorder(loaded)
    )
    monkeypatch.setattr(
        aes,
        "_cancel_material_for_amend",
        _recorder(cancelled, ret={"entry_id": item.id, "cancelled": True}),
    )
    monkeypatch.setattr(
        aes,
        "_hard_delete_material",
        _recorder(hard_deleted, ret={"entry_id": item.id, "deleted_revisions": 1}),
    )
    return loaded, cancelled, hard_deleted


@pytest.mark.asyncio
async def test_material_review_delete_only_registers_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-10-17 反转（DR-013）：review 模式**只登记待删**，不再自动送审。

    旧行为（Phase 102 §3.2）：登记后立即调 `_submit_material_delete_amend` 把整档送审。
    现改为：档案保持「修改中」，本轮所有改动由详情页「提交修改并审核」一次性送审。
    """
    item = _item()
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT")
    loaded, cancelled, hard_deleted = _wire_delete_material(
        monkeypatch, mode="review", item=item, archive=archive
    )

    out = await aes.delete_maintenance_material(
        _DetailSession(),  # type: ignore[arg-type]
        principal=_principal(user_id=6),
        entry_id=701,
        meta={},
    )

    # 闸在模式分派之前
    assert len(loaded) == 1
    # 只登记待删：没有自动送审这一步（函数本身也已移除）
    assert len(cancelled) == 1
    assert not hasattr(aes, "_submit_material_delete_amend")
    # 没走真删
    assert hard_deleted == []
    # 返回体：待删挂起 + **未**送审
    assert out["pending"] is True
    assert out["submitted"] is False
    assert out["cancelled"] is True


@pytest.mark.asyncio
async def test_material_review_delete_no_reviewer_still_waits_for_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-10-17 反转（DR-013）：无审核人也**不再免审直通当场真删**。

    免审档同样只登记待删，必须由用户再点一次「提交修改并审核」才会真删
    （`purge_amend_cancelled_materials`）。
    """
    item = _item()
    archive = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT")
    _loaded, _cancelled, hard_deleted = _wire_delete_material(
        monkeypatch, mode="review", item=item, archive=archive
    )
    out = await aes.delete_maintenance_material(
        _DetailSession(),  # type: ignore[arg-type]
        principal=_principal(user_id=6),
        entry_id=701,
        meta={},
    )
    assert out["pending"] is True
    assert out["submitted"] is False
    # 关键：不再当场真删
    assert hard_deleted == []


@pytest.mark.asyncio
async def test_material_direct_delete_keeps_hard_delete_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """direct 模式：仍走 `_hard_delete_material`，返回体无 pending/submitted。"""
    item = _item()
    archive = _archive(status="archived")
    _loaded, cancelled, hard_deleted = _wire_delete_material(
        monkeypatch, mode="direct", item=item, archive=archive
    )
    out = await aes.delete_maintenance_material(
        None,  # type: ignore[arg-type]
        principal=_principal(user_id=1, is_super=True, permissions=()),
        entry_id=701,
        meta={},
    )
    assert hard_deleted and hard_deleted[0]["kwargs"]["item"] is item
    assert cancelled == []
    assert "pending" not in out
    assert "submitted" not in out
    assert len(_loaded) == 1  # 至少留 1 条材料闸在真删之前


def test_submit_material_delete_amend_removed() -> None:
    """2026-10-17（DR-013）：自动送审入口**整体移除**，送审只剩一个真源。

    材料「登记待删」不再顺带把整档送审；真正送审由详情页「提交修改并审核」
    调 `archive_service.submit_amend` 完成。此处钉住「不再有第二个送审入口」。
    """
    assert not hasattr(aes, "_submit_material_delete_amend")
    assert hasattr(archive_service, "submit_amend")


def test_review_record_constraint_allows_amend_discard() -> None:
    """废弃修改会写 amend_discard，模型与迁移的 CHECK 必须都放行该值。"""
    from app.models.review import ReviewRecord

    checks = [
        str(constraint.sqltext)
        for constraint in ReviewRecord.__table__.constraints
        if getattr(constraint, "name", None) == "ck_review_record_action"
    ]
    assert len(checks) == 1
    assert "amend_discard" in checks[0]

    migration_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0057_review_amend_discard.py"
    )
    migration_src = migration_path.read_text(encoding="utf-8")
    assert "0056_item_prev_status" in migration_src
    assert "amend_discard" in migration_src


# ------------------------------------------- §4 归档修改：状态位 / 废弃 / 回归


def test_has_pending_amend_state_only() -> None:
    """`has_pending_amend` 是**纯档案状态位**，与登录人无关。"""
    draft = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT")
    assert archive_service.has_pending_amend(draft) is True
    assert archive_service.has_pending_amend(None) is False
    for kind in (None, "ARCHIVE_AMEND", "ARCHIVE_SUBMIT", "ARCHIVE_DELETE"):
        assert archive_service.has_pending_amend(_archive(review_kind=kind)) is False


def test_can_discard_amend_same_gate_as_submit() -> None:
    """`can_discard_amend` 与 `can_submit_amend` 同口径；超管非申请人也不开后门。"""
    draft = _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=6)
    assert archive_service.can_submit_amend(_principal(user_id=6), draft) is True
    assert archive_service.can_discard_amend(_principal(user_id=6), draft) is True
    # 非申请人（含超管）→ False
    assert archive_service.can_discard_amend(_principal(user_id=9), draft) is False
    assert (
        archive_service.can_discard_amend(
            _principal(user_id=1, is_super=True, permissions=()), draft
        )
        is False
    )
    # 已送审（ARCHIVE_AMEND）→ 两档都 False
    submitted = _archive(status="submitted", review_kind="ARCHIVE_AMEND", review_submitter_id=6)
    assert archive_service.can_discard_amend(_principal(user_id=6), submitted) is False


def test_amend_version_cleanup_requires_exact_review_record_link() -> None:
    """版本号相同不代表同一修改申请，只有明确关联的版本可清理。"""
    unrelated = SimpleNamespace(id=10, version_no=8, source_ref=None)
    other_request = SimpleNamespace(
        id=11, version_no=9, source_ref={"amend_review_record_id": 400}
    )
    linked = SimpleNamespace(
        id=12, version_no=8, source_ref={"amend_review_record_id": 401}
    )

    assert archive_service._amend_version_for_review_record(
        [unrelated, other_request, linked], 401
    ) is linked
    assert archive_service._amend_version_for_review_record(
        [unrelated, other_request], 401
    ) is None


@pytest.mark.asyncio
async def test_discard_amend_restores_and_clears_review_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """废弃成功：settle=False 还原本轮待删 + 清 review 状态 + 审计 `amend_discard`。"""
    archive = _archive(
        status="archived",
        review_kind="ARCHIVE_AMEND_DRAFT",
        review_submitter_id=6,
        prev_status="submitted",
        archive_type="PROJECT",
    )
    session = _DetailSession()
    monkeypatch.setattr(
        archive_service, "_get_archive", _async_ret(archive)
    )
    settle_calls: list[dict[str, Any]] = []

    async def fake_settle(
        session: Any, *, principal: Any, archive: Any, meta: Any, settle: bool
    ) -> tuple[None, dict[str, Any]]:  # noqa: ARG001
        settle_calls.append({"settle": settle})
        return None, {"restored": 2}

    monkeypatch.setattr(archive_service, "_settle_amend_products", fake_settle)
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(archive_service, "_audit", _recorder(audits))
    monkeypatch.setattr(archive_service, "_emit_archives", _async_ret(None))
    monkeypatch.setattr(
        archive_service, "_to_detail", _async_ret(SimpleNamespace(id=277))
    )

    await archive_service.discard_amend_draft(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=6),
        archive_id=277,
        meta={},
    )

    assert settle_calls == [{"settle": False}]
    assert archive.status == "archived"
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert archive.prev_status is None
    # 写 ReviewRecord（action=amend_discard）+ 审计
    assert len(session.added) == 1
    assert getattr(session.added[0], "action", None) == "amend_discard"
    assert audits and audits[0]["kwargs"]["detail"]["action"] == "amend_discard"
    assert audits[0]["kwargs"]["detail"]["restored"] == 2


@pytest.mark.asyncio
async def test_discard_amend_rejects_non_applicant(monkeypatch: pytest.MonkeyPatch) -> None:
    """非申请人（即便超管）→ 403。"""
    archive = _archive(
        status="archived",
        review_kind="ARCHIVE_AMEND_DRAFT",
        review_submitter_id=9,
        archive_type="PROJECT",
    )
    monkeypatch.setattr(archive_service, "_get_archive", _async_ret(archive))
    session = _DetailSession()
    with pytest.raises(BusinessError) as exc:
        await archive_service.discard_amend_draft(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=1, is_super=True, permissions=()),
            archive_id=277,
            meta={},
        )
    assert exc.value.status_code == 403
    assert session.added == []


@pytest.mark.asyncio
async def test_discard_amend_rejects_not_in_amend_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    """非「修改中」→ 400（无需废弃）。"""
    archive = _archive(status="archived", review_kind=None, archive_type="PROJECT")
    monkeypatch.setattr(archive_service, "_get_archive", _async_ret(archive))
    with pytest.raises(BusinessError) as exc:
        await archive_service.discard_amend_draft(
            _DetailSession(),  # type: ignore[arg-type]
            principal=_principal(user_id=6),
            archive_id=277,
            meta={},
        )
    assert exc.value.status_code == 400
    assert "无需废弃" in exc.value.message


@pytest.mark.asyncio
async def test_submit_maintenance_still_blocked_for_amend_draft() -> None:
    """Phase 101 回归：整档提交在 `ARCHIVE_AMEND_DRAFT` 态仍被 400（不得放宽）。"""
    from app.services import archive_entry_service as aes_mod

    session = SimpleNamespace(
        get=_async_ret(
            _archive(status="archived", review_kind="ARCHIVE_AMEND_DRAFT")
        )
    )
    with pytest.raises(BusinessError) as exc:
        await aes_mod.submit_maintenance_archive(
            session,  # type: ignore[arg-type]
            principal=_principal(user_id=1, is_super=True, permissions=()),
            archive_id=277,
        )
    assert "不能整档提交" in exc.value.message


# ----------------------------------------------------- §2.2 列表行删除能力位


def _read_row() -> ArchiveRead:
    return ArchiveRead(
        id=277,
        name="维护档案",
        archive_no="M-1-3-S1-202500-6",
        archive_type="MAINTENANCE",
        category_id=12,
        college_id=1,
        department_id=3,
        year=2025,
        responsible_user_id=6,
        uploader_id=6,
        status="archived",
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # 学院（COLLEGE 同院）→ 可直删
        (
            dict(
                user_id=2,
                permissions=("archive:delete",),
                data_scope=DataScope.COLLEGE,
            ),
            True,
        ),
        # 教师（SELF 范围、非草稿）→ 只能申请删除
        (dict(user_id=6, permissions=("maintenance:configure",)), False),
    ],
)
async def test_search_archives_row_can_delete_capability(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict[str, Any], expected: bool
) -> None:
    """列表行 `can_delete` 与 `delete_or_request` 的直删闸同源。"""
    archive = _archive(status="archived")
    monkeypatch.setattr(
        archive_service.archive_repository,
        "search",
        _async_ret(([archive], 1)),
    )
    monkeypatch.setattr(
        archive_service, "_to_reads", _async_ret([_read_row()])
    )
    monkeypatch.setattr(
        archive_service, "_contexts_for", _async_ret({277: _ctx(status="archived")})
    )
    monkeypatch.setattr(
        archive_service, "_ensure_deleted_visibility", lambda *_a, **_k: None
    )
    rows, total = await archive_service.search_archives(
        None,  # type: ignore[arg-type]
        principal=_principal(**kwargs),
    )
    assert total == 1
    assert rows[0].can_delete is expected
