"""Phase 83：归档后修改的提交入口统一到「填报页」。

覆盖五块：

1. **`can_submit_amend` 纯函数矩阵** —— 能力位与服务层闸门的**单一真源**
   （「修改中」+ 本人是申请人；**刻意不给超管后门**，与 `submit_amend` 同口径）；
2. **`submit_amend` 两支** —— 有审核人送审（`approved=False` / `status=submitted`）·
   无审核人**免审直通**（`approved=True` / `status=archived` / 收编归档产物）；
3. **两个前置** —— 非申请人 403、不在「修改中」400；
4. **`_reject_maintenance_review` 不是 403 根因**（Phase 83 §1.1 纠错回归：
   归档态放行、且它抛的是 **400** 而非 403）；
5. **能力位真装配回归** —— `ArchiveDetail` / `FormInstanceRead` 声明 + 两个装配点
   （堵 Phase 75「文档写了、schema 没有、前端读恒 undefined」的老坑）。
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.schemas.archives import ArchiveDetail
from app.schemas.forms import FormInstanceRead
from app.services import archive_service as ars
from app.services import form_service

ARCHIVE_ID = 161
APPLICANT_ID = 6
BYSTANDER_ID = 9


def _principal(
    user_id: int = APPLICANT_ID,
    *,
    permissions: tuple[str, ...] | frozenset[str] = (),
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
        data_scope=DataScope.ALL if is_super else DataScope.DEPARTMENT,
    )


_SUPER = _principal(
    1, permissions=ALL_PERMISSION_CODES, is_super=True, college_id=None, department_id=None
)
_APPLICANT = _principal(APPLICANT_ID, permissions=ROLE_PERMISSIONS["DEPARTMENT_ADMIN"])
_BYSTANDER = _principal(
    BYSTANDER_ID, permissions=ROLE_PERMISSIONS["COLLEGE_ADMIN"], college_id=1, department_id=None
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
        "responsible_user_id": APPLICANT_ID,
        "uploader_id": APPLICANT_ID,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": "MAINT:12:form=88",
        "lifecycle_status": "active",
        # 默认构造「归档 + 修改中、申请人是 APPLICANT_ID」——本阶段的主场景
        "review_kind": ars.REVIEW_KIND_AMEND_DRAFT,
        "review_submitter_id": APPLICANT_ID,
    }
    values.update(overrides)
    return Archive(**values)


class _FakeSession:
    """`submit_amend` 只落到 `flush` / `add`（其余依赖全部打桩）。"""

    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _patch_amend(
    monkeypatch: pytest.MonkeyPatch, *, archive: Archive, reviewers: list[int]
) -> dict[str, list[Any]]:
    """把 `submit_amend` 的外围依赖全打桩，返回捕获箱。"""
    box: dict[str, list[Any]] = {"audit": [], "emit": [], "settle": []}

    async def fake_get_archive(session: Any, archive_id: int, include_deleted: bool = False) -> Any:
        return archive

    async def fake_reviewers(session: Any, archive: Any) -> list[int]:
        return list(reviewers)

    async def fake_audit(session: Any, principal: Any, op_type: Any, **kwargs: Any) -> None:
        box["audit"].append(kwargs)

    async def fake_emit(session: Any, archive: Any, *, action: str) -> None:
        box["emit"].append(action)

    async def fake_settle(
        session: Any, *, principal: Any, archive: Any, meta: Any, settle: bool
    ) -> tuple[None, dict[str, Any]]:
        box["settle"].append(settle)
        return None, {"pdf_generated": True, "entries_finalized": 2}

    async def fake_detail(session: Any, archive: Any) -> ArchiveDetail:
        return ArchiveDetail.model_construct(id=ARCHIVE_ID)

    monkeypatch.setattr(ars, "_get_archive", fake_get_archive)
    monkeypatch.setattr(ars, "_archive_reviewers", fake_reviewers)
    monkeypatch.setattr(ars, "_audit", fake_audit)
    monkeypatch.setattr(ars, "_emit_archives", fake_emit)
    monkeypatch.setattr(ars, "_settle_amend_products", fake_settle)
    monkeypatch.setattr(ars, "_to_detail", fake_detail)
    return box


# --------------------------------------------------------------------------- #
# 1) can_submit_amend：能力位与服务层闸门的单一真源
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("label", "overrides", "user_id", "is_super", "expected"),
    [
        ("修改中 + 本人是申请人", {}, APPLICANT_ID, False, True),
        ("修改中 + 别人是申请人", {}, BYSTANDER_ID, False, False),
        # **刻意**不给超管后门：`submit_amend` 对非申请人一律 403，能力位必须一致
        ("修改中 + 超管但非申请人", {}, 1, True, False),
        ("修改中但无申请人", {"review_submitter_id": None}, APPLICANT_ID, False, False),
        ("不在修改中（ARCHIVE_AMEND）", {"review_kind": ars.REVIEW_KIND_AMEND}, APPLICANT_ID, False, False),
        ("不在修改中（None）", {"review_kind": None}, APPLICANT_ID, False, False),
        # 与 `submit_amend` **逐字同源**：只看 kind + 申请人，`status` 不参与判定
        # （实际数据里 kind=AMEND_DRAFT 必然伴随 archived，见 `request_amend` / 保存闸门）
        ("刻意不额外看 status（与闸门同源）", {"status": "draft"}, APPLICANT_ID, False, True),
    ],
)
def test_can_submit_amend_matrix(
    label: str, overrides: dict[str, Any], user_id: int, is_super: bool, expected: bool
) -> None:
    archive = _archive(**overrides)
    principal = _principal(user_id, is_super=is_super, permissions=ALL_PERMISSION_CODES)
    assert ars.can_submit_amend(principal, archive) is expected, label


def test_can_submit_amend_none_archive() -> None:
    """防御：档案缺失 → False（不炸）。"""
    assert ars.can_submit_amend(_APPLICANT, None) is False


# --------------------------------------------------------------------------- #
# 2) submit_amend：两支（送审 / 免审直通）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_submit_amend_without_reviewer_is_auto_approved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无审核人 → 免审直通：收编归档产物 + `status=archived` + `approved=True`。"""
    archive = _archive()
    box = _patch_amend(monkeypatch, archive=archive, reviewers=[])
    session = _FakeSession()

    result = await ars.submit_amend(session, principal=_APPLICANT, archive_id=ARCHIVE_ID, meta={})

    assert result.approved is True
    assert archive.status == "archived"
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert archive.prev_status is None
    # 免审直通必须走「与审核通过同一套」收编逻辑（Phase 83 §7 风险 2：
    # 否则「内容改了却没版本」——与 phase73 同型的坑）
    assert box["settle"] == [True]
    # 审计留痕带 approved，事件按归档态
    assert box["audit"][0]["detail"]["approved"] is True
    assert box["audit"][0]["detail"]["entries_finalized"] == 2
    assert box["emit"] == ["archived"]
    # 审核记录：archive 内留一条 amend_submit（archived → archived）
    assert len(session.added) == 1
    assert session.added[0].action == "amend_submit"
    assert session.added[0].to_status == "archived"


@pytest.mark.asyncio
async def test_submit_amend_with_reviewer_goes_to_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有审核人 → 现状：`status=submitted` + `review_kind=ARCHIVE_AMEND` + `approved=False`。"""
    archive = _archive()
    box = _patch_amend(monkeypatch, archive=archive, reviewers=[7])
    session = _FakeSession()

    result = await ars.submit_amend(session, principal=_APPLICANT, archive_id=ARCHIVE_ID, meta={})

    assert result.approved is False
    assert archive.status == "submitted"
    assert archive.review_kind == ars.REVIEW_KIND_AMEND
    # 送审分支**不**收编归档产物（收编发生在审核通过 / 免审直通时）
    assert box["settle"] == []
    assert box["audit"][0]["detail"]["approved"] is False
    assert box["emit"] == ["amend_submitted"]
    assert session.added[0].to_status == "submitted"


@pytest.mark.asyncio
async def test_college_admin_amend_submits_without_review(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(review_submitter_id=BYSTANDER_ID)
    box = _patch_amend(monkeypatch, archive=archive, reviewers=[7])
    result = await ars.submit_amend(
        _FakeSession(), principal=_BYSTANDER, archive_id=ARCHIVE_ID, meta={}
    )
    assert result.approved is True
    assert archive.status == "archived"
    assert box["settle"] == [True]


@pytest.mark.asyncio
async def test_super_admin_amend_submits_without_review(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(review_submitter_id=1)
    box = _patch_amend(monkeypatch, archive=archive, reviewers=[7])
    result = await ars.submit_amend(
        _FakeSession(), principal=_SUPER, archive_id=ARCHIVE_ID, meta={}
    )
    assert result.approved is True
    assert archive.status == "archived"
    assert box["settle"] == [True]


@pytest.mark.asyncio
async def test_amend_review_state_exempts_college_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(review_submitter_id=BYSTANDER_ID)

    async def reviewers(*args: Any, **kwargs: Any) -> list[int]:
        return [7]

    monkeypatch.setattr(ars, "_resolve_reviewers_for_submitter", reviewers)
    state = await ars.archive_review_state(None, archive, principal=_BYSTANDER)  # type: ignore[arg-type]
    assert state == {"reviewer_count": 0, "requires_review": False}

# --------------------------------------------------------------------------- #
# 3) 两个前置：非申请人 403 / 不在修改中 400
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_submit_amend_non_applicant_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """**不是申请人**（哪怕有管理权限）→ 403，文案精确到人（不再被前端吞成通用文案）。"""
    archive = _archive()
    _patch_amend(monkeypatch, archive=archive, reviewers=[])
    session = _FakeSession()

    with pytest.raises(BusinessError) as exc:
        await ars.submit_amend(
            session, principal=_BYSTANDER, archive_id=ARCHIVE_ID, meta={}
        )
    assert exc.value.code == int(ErrorCode.FORBIDDEN)
    assert "修改申请人" in exc.value.message
    # 状态没被改动
    assert archive.review_kind == ars.REVIEW_KIND_AMEND_DRAFT


@pytest.mark.asyncio
async def test_submit_amend_not_in_amend_draft_is_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """不在「修改中」→ **400**（参数态错误，不是权限问题）。"""
    archive = _archive(review_kind=None)
    _patch_amend(monkeypatch, archive=archive, reviewers=[])
    session = _FakeSession()

    with pytest.raises(BusinessError) as exc:
        await ars.submit_amend(
            session, principal=_APPLICANT, archive_id=ARCHIVE_ID, meta={}
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "修改中" in exc.value.message


# --------------------------------------------------------------------------- #
# 4) §1.1 纠错回归：_reject_maintenance_review 既不是根因、也不抛 403
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"review_kind": ars.REVIEW_KIND_AMEND_DRAFT},
        {"review_kind": ars.REVIEW_KIND_AMEND},
        {"status": "submitted", "review_kind": ars.REVIEW_KIND_AMEND},
    ],
)
def test_reject_maintenance_review_allows_amend_paths(overrides: dict[str, Any]) -> None:
    """归档 / 修改中 / 修改审核中：一律放行（amend 三兄弟走的就是这几个态）。"""
    assert ars._reject_maintenance_review(_archive(**overrides)) is None


def test_reject_maintenance_review_raises_400_not_403() -> None:
    """未归档维护档案：它抛的是 **400**（`INVALID_PARAMETER`）——不是 403。

    Phase 83 §1.1 的纠错点：前端「无权限访问该资源」= 40300/40301/40302，
    与本函数无关；当年把 403 归因到它是误诊。
    """
    with pytest.raises(BusinessError) as exc:
        ars._reject_maintenance_review(_archive(status="draft", review_kind=None))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.code != int(ErrorCode.FORBIDDEN)


# --------------------------------------------------------------------------- #
# 5) 能力位**真装配**回归（schema 声明 + 两个装配点）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_archive_capabilities_assembles_can_submit_amend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_archive_capabilities()` 真返回 `can_submit_amend`（不是恒 False / 不是 undefined）。"""
    from app.services import archive_entry_service as aes

    async def fake_add_entry(session: Any, principal: Any, archive: Any) -> bool:
        return False

    def fake_can_submit_maintenance(principal: Any, archive: Any) -> bool:
        return False

    monkeypatch.setattr(aes, "can_add_entry", fake_add_entry)
    monkeypatch.setattr(aes, "can_submit_maintenance", fake_can_submit_maintenance)

    archive = _archive()
    # `ctx` 用**真实** `ArchiveAccessContext`：Phase 100 §4 起 `_archive_capabilities`
    # 还要用它算整档下载能力位（`can_download` → `can_view` 会触到
    # `uploader_id` / `responsible_user_id` / `grant_level` / `member_user_ids`），
    # 只给组织归属两个字段的 `SimpleNamespace` 会在 `ctx.uploader_id` 上 AttributeError。
    ctx = ars.ArchiveAccessContext(
        college_id=1,
        department_id=3,
        uploader_id=APPLICANT_ID,
        responsible_user_id=APPLICANT_ID,
        status=str(archive.status),
    )
    caps = await ars._archive_capabilities(
        None, principal=_APPLICANT, ctx=ctx, archive=archive
    )
    assert caps["can_submit_amend"] is True

    bystander_caps = await ars._archive_capabilities(
        None, principal=_BYSTANDER, ctx=ctx, archive=archive
    )
    assert bystander_caps["can_submit_amend"] is False


def test_capability_fields_declared_in_schemas() -> None:
    """两处 schema 都真声明了该字段（堵「前端读恒 undefined」的老坑）。"""
    assert "can_submit_amend" in ArchiveDetail.model_fields
    assert "can_submit_amend" in FormInstanceRead.model_fields


def test_instance_read_assembles_can_submit_amend() -> None:
    """填报页的能力位在 `form_service._instance_read` 里真的接了线（源码断言）。"""
    src = inspect.getsource(form_service._instance_read)
    assert "can_submit_amend = _archive_service.can_submit_amend(principal, archive_obj)" in src
    assert "can_submit_amend=can_submit_amend," in src


def test_amend_submit_result_carries_approved() -> None:
    """返回体契约：`archive` + `approved`（前端据 `approved` 给两种反馈）。"""
    from app.schemas.archives import ArchiveAmendSubmitResult

    assert set(ArchiveAmendSubmitResult.model_fields) == {"archive", "approved"}


def test_settle_products_is_shared_single_source() -> None:
    """收编逻辑只留一份，两条路径共用（防再次漂移）。"""
    assert "_settle_amend_products" in inspect.getsource(ars._review_amend)
    assert "_settle_amend_products" in inspect.getsource(ars.submit_amend)
    assert "finalize_pending_entries_for_amend" in inspect.getsource(
        ars._settle_amend_products
    )
    # 免审直通分支必须**先收编再清状态**（顺序错了材料收编会落空）
    submit_src = inspect.getsource(ars.submit_amend)
    assert submit_src.index("_settle_amend_products") < submit_src.index(
        "archive.review_kind = None"
    )
