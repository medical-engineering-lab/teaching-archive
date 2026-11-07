"""Phase 135 · 审核范围：把**两处互相矛盾却都是现存行为**的口径**同时**钉住（D1）。

对应 `docs/phase135-review-scope-and-manual-upload.md` §4「先做项 D1」
与 `docs/decisions/DR-010-empty-reviewer-set-semantics.md`。

同一条链路在两处有**两种说法**，谁看谁都觉得"对"：

① `review_grant_service.resolve_reviewers`：超管（4）／**学院管理员（3）** → **空集**
   —— 终审权，「不再上交超管」；该模块 docstring 还写着硬规则
   「解析不到审核人即视为『无人审核』，**调用方按免审直通处理**」；
② `archive_service.submit_archive`：`reviewers` 为空 + **非超管** → **400**
   —— 「尚未配置审核人…」；Phase 91 §2.1 把「无审核人 → 免审直通归档」**全局废止**。

**2026-10-17 最终裁决（DR-010 修订）**：② 的「空集 → 400」**整条废止** ——
**空集 = 一律免审直通**（任何提交人层级），与 ① 的硬规则以及「归档后修改」
（`submit_amend`，空集即免审）**统一成一条口径**。
本文件因此改为钉：教师 / 教研室 / 学院管理员 在空集下**都直接归档**，
且必须留痕 `auto_approved=true`、**不发待审通知**；配了审核人时仍走送审。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.models.enums import ArchiveStatus, DataScope
from app.repositories import archive_repository
from app.services import archive_service, review_grant_service
from app.services.archive_service import ArchiveAccessContext

# D1 ③ 直接把「另一条路径」（归档后修改提交）的桩搬过来 —— 两条链的口径**并排**钉在一个文件里，
# 谁被「顺手统一」都能立刻看见。
from tests.test_phase83_amend_submit import (
    ARCHIVE_ID as AMEND_ARCHIVE_ID,
    _APPLICANT as AMEND_APPLICANT,
    _FakeSession as _AmendSession,
    _archive as _amend_archive,
    _patch_amend,
)


# --------------------------------------------------------------------------- #
# 最小桩（沿用本仓既有风格：纯函数直测 + 服务内部助手打桩，不起真实数据库）
# --------------------------------------------------------------------------- #
def _async_return(value):
    async def _f(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return value

    return _f


class _Session:
    """最小假 session：`flush` 计数，其余查询一律空。

    ⚠️ `_submitter_roles` / `_archive_reviewers` 在本文件里被**显式打桩**
    （它们是「提交人是谁」这件事的判据），故此桩不负责回答角色查询。
    """

    def __init__(self) -> None:
        self.flushed = 0

    async def flush(self) -> None:
        self.flushed += 1


def _principal(
    *,
    user_id: int = 5,
    roles: tuple[str, ...] = ("TEACHER",),
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=list(roles),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.ALL if is_super else DataScope.SELF,
        is_super=is_super,
    )


def _archive(**over) -> SimpleNamespace:  # noqa: ANN003
    """最小档案桩：手工上传形态（无 series_key / 无 maintenance_item_id）。"""
    base: dict = {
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
        "review_kind": None,
        "review_submitter_id": None,
        "updated_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _ctx(
    *, status: str = "draft", uploader_id: int = 5, responsible_user_id: int = 5
) -> ArchiveAccessContext:
    return ArchiveAccessContext(
        college_id=10,
        department_id=20,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        status=status,
    )


def _stub_submitter_roles(monkeypatch, roles: list[str]) -> None:
    """把「提交人是哪几档角色」钉成参数（`submit_archive` 的层级判定唯一输入）。

    与 `_archive_reviewers` **同源**：两者都必须读 `_submitter_roles(p.…, user_id)`，
    否则会出现「解析审核人看 A 档、判免审看 B 档」的分叉。
    """

    async def _roles(_session, _user_id):  # noqa: ANN001, ANN202
        return list(roles)

    monkeypatch.setattr(archive_service, "_submitter_roles", _roles)


def _stub_reviewers(monkeypatch, reviewers: list[int]) -> None:
    monkeypatch.setattr(archive_service, "_archive_reviewers", _async_return(list(reviewers)))


def _stub_submit_env(
    monkeypatch, archive: SimpleNamespace, ctx: ArchiveAccessContext
) -> dict[str, list]:
    """把 `submit_archive` 的外围依赖打桩，返回 `{audit, notified}` 捕获箱。"""
    captured: dict[str, list] = {"audit": [], "notified": []}
    monkeypatch.setattr(archive_service, "_get_archive", _async_return(archive))
    monkeypatch.setattr(archive_service, "_context_for", _async_return(ctx))
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _async_return(False))
    monkeypatch.setattr(archive_service, "_to_detail", _async_return(SimpleNamespace()))
    # 有版本 → 不起 PDF 兜底分支（与闸门无关，保持最小路径）
    monkeypatch.setattr(archive_repository, "count_versions", _async_return({7: 1}))

    async def _audit(session, principal, operation, **kwargs):  # noqa: ANN001, ANN202
        captured["audit"].append({"operation": operation, **kwargs})

    monkeypatch.setattr(archive_service, "_audit", _audit)

    import app.services.notification_service as notif

    async def _submitted(session, *, archive, submitted_at, actor_id):  # noqa: ANN001, ANN202
        captured["notified"].append(("submitted", archive.id))
        return 1

    monkeypatch.setattr(notif, "notify_archive_submitted", _submitted)
    return captured


# --------------------------------------------------------------------------- #
# D1 ① 审核人解析：终审层级 → 空集（v2 口径，本裁决**不动**）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "roles",
    [["SUPER_ADMIN"], ["COLLEGE_ADMIN"], ["COLLEGE_ADMIN", "TEACHER"]],
)
def test_d1_resolve_reviewers_empty_for_terminal_levels(roles: list[str]) -> None:
    """超管／学院管理员（多角色取最高）→ **空集**，且**不触发**缺人告警。

    `today` 显式传入 ⇒ 不读 `system_config_service`，`session` 可以是 None
    （`level >= 3` 在取业务日期之后的第一个分支就返回）。
    """
    calls: list[int] = []

    async def on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        calls.append(int(org_id))

    reviewers = asyncio.run(
        review_grant_service.resolve_reviewers(
            None,  # type: ignore[arg-type]  # 终审层级提前返回，不碰 session
            roles=roles,
            college_id=10,
            department_id=20,
            submitter_id=7,
            responsible_user_id=None,
            today=dt.date(2026, 10, 16),
            on_missing=on_missing,
        )
    )
    assert reviewers == []
    assert calls == []


def test_d1_level_of_college_admin_is_three() -> None:
    """层级表钉死：学院管理员 = 3（`>= 3` 是「终审 / 免审」的分界，改一格即红）。"""
    assert review_grant_service.level_of(["COLLEGE_ADMIN"]) == 3
    assert review_grant_service.level_of(["DEPARTMENT_ADMIN"]) == 2
    assert review_grant_service.level_of(["TEACHER"]) == 1
    assert review_grant_service.level_of(["SUPER_ADMIN"]) == 4
    assert review_grant_service.level_of([]) == 1  # 无已知角色按教师处理


# --------------------------------------------------------------------------- #
# D1 ② 首次提交：空集 → **一律免审直通**（2026-10-17 修订；原 400 已废止）
# --------------------------------------------------------------------------- #
def test_d1_submit_archive_auto_approves_for_teacher_when_no_reviewer(monkeypatch) -> None:
    """教师 + 空审核人集 → **免审直通归档**（不再是 400）。"""
    archive = _archive()
    captured = _stub_submit_env(monkeypatch, archive, _ctx())
    _stub_submitter_roles(monkeypatch, ["TEACHER"])
    _stub_reviewers(monkeypatch, [])

    asyncio.run(
        archive_service.submit_archive(
            _Session(), principal=_principal(roles=("TEACHER",)), archive_id=7, meta={}
        )
    )
    assert archive.status == "archived"  # 免审直通（不再 submitted / 不再 400）
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert captured["audit"][0]["detail"]["auto_approved"] is True  # 必须留痕
    assert captured["notified"] == []  # 没人在审 → 不发「待审核」通知


def test_d1_submit_archive_auto_approves_for_department_admin_when_no_reviewer(
    monkeypatch,
) -> None:
    """教研室管理员（2）+ 空审核人集 → **同样免审直通**（与教师同一条口径）。"""
    archive = _archive()
    captured = _stub_submit_env(monkeypatch, archive, _ctx())
    _stub_submitter_roles(monkeypatch, ["DEPARTMENT_ADMIN"])
    _stub_reviewers(monkeypatch, [])

    asyncio.run(
        archive_service.submit_archive(
            _Session(),
            principal=_principal(roles=("DEPARTMENT_ADMIN",)),
            archive_id=7,
            meta={},
        )
    )
    assert archive.status == "archived"
    assert archive.review_kind is None
    assert captured["audit"][0]["detail"]["auto_approved"] is True
    assert captured["notified"] == []


# --------------------------------------------------------------------------- #
# F1 豁免分支（Phase 135 批 2 落地 · 裁决 A · DR-010）
# --------------------------------------------------------------------------- #
COLLEGE_ADMIN_ID = 7


def _college_admin_archive() -> SimpleNamespace:
    """学院管理员**自己上传并负责**的档案（现场形态：`archive 602` 那类由学院管理员经手）。"""
    return _archive(uploader_id=COLLEGE_ADMIN_ID, responsible_user_id=COLLEGE_ADMIN_ID)


def _college_admin_ctx() -> ArchiveAccessContext:
    return _ctx(uploader_id=COLLEGE_ADMIN_ID, responsible_user_id=COLLEGE_ADMIN_ID)


def test_f1_college_admin_exempt_goes_archived(monkeypatch) -> None:
    """**正向**：学院管理员 + 空审核人集 → **免审直通归档**（不再 400「尚未配置审核人」）。

    现场依据（`docs/phase135-review-scope-and-manual-upload.md` §1 生产只读实测）：
    `_resolve_reviewers_for_submitter` 对**院系管理员恒返回空集** ⇒ 裁决前他提交**任何**
    自己负责的档案都必 400；而详情抽屉早就按 `requires_review = bool(reviewers)` 显示
    「**提交并归档**」⇒ UI 承诺与后端裁决分裂。本用例把缺口闭上（依据：DR-010）。
    """
    archive = _college_admin_archive()
    captured = _stub_submit_env(monkeypatch, archive, _college_admin_ctx())
    _stub_submitter_roles(monkeypatch, ["COLLEGE_ADMIN"])
    _stub_reviewers(monkeypatch, [])

    asyncio.run(
        archive_service.submit_archive(
            _Session(),
            principal=_principal(user_id=COLLEGE_ADMIN_ID, roles=("COLLEGE_ADMIN",)),
            archive_id=7,
            meta={},
        )
    )
    assert archive.status == "archived"  # 免审直通（不再 submitted）
    assert archive.review_kind is None
    assert archive.review_submitter_id is None
    assert captured["audit"][0]["detail"]["auto_approved"] is True  # 必须留痕，不静默
    assert captured["notified"] == []  # 没人在审 → 不发「待审核」通知


def test_f1_college_admin_with_reviewer_still_submitted(monkeypatch) -> None:
    """**边界**：豁免必须**同时**满足「空集」与「层级 ≥ 3」（DR-010 不变式 6）。

    学院管理员若真配了审核人，**不得**绕过审核直通 —— 否则配的审核人形同虚设。
    """
    archive = _college_admin_archive()
    captured = _stub_submit_env(monkeypatch, archive, _college_admin_ctx())
    _stub_submitter_roles(monkeypatch, ["COLLEGE_ADMIN"])
    _stub_reviewers(monkeypatch, [99])

    asyncio.run(
        archive_service.submit_archive(
            _Session(),
            principal=_principal(user_id=COLLEGE_ADMIN_ID, roles=("COLLEGE_ADMIN",)),
            archive_id=7,
            meta={},
        )
    )
    assert archive.status == "submitted"
    assert captured["audit"][0]["detail"]["auto_approved"] is False
    assert captured["notified"] == [("submitted", 7)]


# --------------------------------------------------------------------------- #
# D1 ③ 另一条路径：`submit_amend` 空集 = 免审直通（**与首次提交刻意不同**）
# --------------------------------------------------------------------------- #
def test_d1_submit_amend_without_reviewer_stays_exempt(monkeypatch) -> None:
    """空集语义**按路径分**：归档后修改提交空集 = **免审直通**（Phase 83 §2.1）。

    ⚠️ **不要**把它「统一」成 400 —— 那条链的空集若置 `submitted`，档案会**永久卡在审核中**、
    没人能审（与首次提交「提交不上去」是两种故障）。两条口径都被「顺手改成一致」过，
    故与上方 `submit_archive` 的两例**并排**钉在同一文件（依据：DR-010）。
    """
    archive = _amend_archive()
    box = _patch_amend(monkeypatch, archive=archive, reviewers=[])

    result = asyncio.run(
        archive_service.submit_amend(
            _AmendSession(),
            principal=AMEND_APPLICANT,
            archive_id=AMEND_ARCHIVE_ID,
            meta={},
        )
    )
    assert result.approved is True
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert box["settle"] == [True]  # 与「审核通过」共用收编逻辑
