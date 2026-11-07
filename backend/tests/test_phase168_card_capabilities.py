"""Phase 168：档案卡片「下载 / 删除」能力位（后端同源 + 批量装配）。

本文件只测**纯判据**与**批量装配**，不连数据库：

- `decide_download_archive()` / `decide_delete_archive()` 是列表卡片与接口的**同一真源**
  （下载 = `GET /archives/{id}/bundle-download`；删除 = `DELETE /archives/{id}`）；
- `batch_archive_capabilities()` 必须**无 N+1**：上下文一次装配，审核人按
  `(提交人, 学院, 教研室)` 缓存（这里用桩计数验证）。

口径见 `docs/phase168-archive-card-actions.md`。
"""

from __future__ import annotations

from typing import Any

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.models.enums import ArchiveStatus, DataScope
from app.schemas.archives import ArchiveRead
from app.schemas.maintenance import MaintenanceItemRead
from app.services import archive_service

_ARCHIVED = str(ArchiveStatus.ARCHIVED)
_DRAFT = str(ArchiveStatus.DRAFT)
_SUBMITTED = str(ArchiveStatus.SUBMITTED)


# --------------------------------------------------------------------------- #
# 主体与档案桩
# --------------------------------------------------------------------------- #
_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
)

_COLLEGE = Principal(
    user_id=2,
    username="ca",
    real_name="院管理员",
    college_id=10,
    department_id=10,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)

_DEPT = Principal(
    user_id=3,
    username="da",
    real_name="室管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)

# 这份档案的负责人（可申请删除，但不能直删）
_OWNER = Principal(
    user_id=4,
    username="t",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)

# 与档案无关的教师（既不负责也不是上传人 → deny）
_STRANGER = Principal(
    user_id=5,
    username="t2",
    real_name="别的老师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)


class _Archive:
    """最小档案桩：只带判据真正读的字段。"""

    def __init__(
        self,
        *,
        archive_id: int = 704,
        status: str = _ARCHIVED,
        college_id: int = 10,
        department_id: int = 20,
        uploader_id: int = 4,
        responsible_user_id: int = 4,
        deleted_at: Any = None,
        review_submitter_id: int | None = 4,
    ) -> None:
        self.id = archive_id
        self.status = status
        self.college_id = college_id
        self.department_id = department_id
        self.uploader_id = uploader_id
        self.responsible_user_id = responsible_user_id
        self.deleted_at = deleted_at
        self.review_submitter_id = review_submitter_id


def _ctx(
    *,
    status: str = _ARCHIVED,
    college_id: int = 10,
    department_id: int = 20,
    uploader_id: int = 4,
    responsible_user_id: int = 4,
) -> archive_service.ArchiveAccessContext:
    return archive_service.ArchiveAccessContext(
        college_id=college_id,
        department_id=department_id,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        status=status,
    )


# --------------------------------------------------------------------------- #
# 下载
# --------------------------------------------------------------------------- #
def test_download_allowed_for_owner_of_archived() -> None:
    archive = _Archive()
    ok, reason = archive_service.decide_download_archive(_OWNER, archive, _ctx())
    assert ok is True
    assert reason is None


def test_download_blocked_while_filling() -> None:
    """`draft`：文案与接口 403 **同一句**（前端 tooltip 直接用它）。

    Phase 200：`rejected` 不再是业务状态，故不再列入挡板矩阵。
    """
    for status in (_DRAFT,):
        archive = _Archive(status=status)
        ok, reason = archive_service.decide_download_archive(_OWNER, archive, _ctx(status=status))
        assert ok is False
        assert reason == archive_service.DOWNLOAD_BLOCKED_MESSAGE


def test_download_blocked_out_of_scope() -> None:
    archive = _Archive(uploader_id=99, responsible_user_id=99)
    ok, reason = archive_service.decide_download_archive(
        _STRANGER, archive, _ctx(uploader_id=99, responsible_user_id=99)
    )
    assert ok is False
    assert reason == "无权下载该档案"


def test_download_blocked_for_deleted_archive() -> None:
    archive = _Archive(deleted_at="2026-10-01T00:00:00+08:00")
    ok, reason = archive_service.decide_download_archive(_OWNER, archive, _ctx())
    assert ok is False
    assert reason == "档案已删除，不可下载"


def test_download_message_is_shared_constant() -> None:
    """文案只有一份：改它 = 同时改接口与卡片（防止「列表说 A、点了报 B」）。"""
    assert archive_service.DOWNLOAD_BLOCKED_MESSAGE in {
        "档案处于填报中，暂不可整档下载；请等提交归档后再下载"
    }


# --------------------------------------------------------------------------- #
# 删除
# --------------------------------------------------------------------------- #
def test_delete_direct_for_super() -> None:
    mode, reason = archive_service.decide_delete_archive(_SUPER, _Archive(), _ctx())
    assert (mode, reason) == ("direct", None)


def test_delete_direct_for_college_admin_in_range() -> None:
    """学院管理员对**本院**档案直删（Phase 90 §2.1 口径，不是「一律送审」）。"""
    mode, reason = archive_service.decide_delete_archive(_COLLEGE, _Archive(), _ctx())
    assert (mode, reason) == ("direct", None)


def test_delete_review_for_dept_admin_with_reviewers() -> None:
    """教研：有直删权之外的人 → 走审核；有审核人 → `review`（文案显示「申请删除」）。"""
    mode, reason = archive_service.decide_delete_archive(_DEPT, _Archive(), _ctx())
    assert (mode, reason) == ("review", None)


def test_delete_denied_when_no_reviewer() -> None:
    """教研**未配置审核人**：`delete_or_request()` 会 400 —— 列表不给按钮。"""
    mode, reason = archive_service.decide_delete_archive(
        _DEPT, _Archive(), _ctx(), reviewer_count=0
    )
    assert mode == "deny"
    assert reason == "未配置审核人，不能申请删除"


def test_delete_denied_while_under_review() -> None:
    """审核中（含删除审核自身在跑）→ `delete_or_request()` 409，这里提前 deny。"""
    mode, reason = archive_service.decide_delete_archive(
        _DEPT, _Archive(status=_SUBMITTED), _ctx(status=_SUBMITTED)
    )
    assert mode == "deny"
    assert reason == "该档案正在审核流程中，请先完成当前审核"


def test_delete_denied_without_permission() -> None:
    archive = _Archive(uploader_id=99, responsible_user_id=99)
    mode, reason = archive_service.decide_delete_archive(
        _STRANGER, archive, _ctx(uploader_id=99, responsible_user_id=99)
    )
    assert mode == "deny"
    assert reason == "无权删除该档案"


def test_delete_review_for_owner_teacher() -> None:
    """教师本人负责的档案：可申请删除（不是直接删除）。"""
    mode, reason = archive_service.decide_delete_archive(_OWNER, _Archive(), _ctx())
    assert (mode, reason) == ("review", None)


def test_delete_denied_for_deleted_archive() -> None:
    archive = _Archive(deleted_at="2026-10-01T00:00:00+08:00")
    mode, reason = archive_service.decide_delete_archive(_SUPER, archive, _ctx())
    assert (mode, reason) == ("deny", "档案已删除")


# --------------------------------------------------------------------------- #
# 批量装配：无 N+1
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_batch_capabilities_resolves_contexts_once_and_caches_reviewers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """3 份同源档案 → 上下文 1 次；Phase 195 不再解析删除审核人。"""
    calls = {"contexts": 0, "reviewers": 0}
    archives = [_Archive(archive_id=i) for i in (101, 102, 103)]

    async def fake_contexts(session: Any, principal: Principal, items: list[Any]) -> dict:
        calls["contexts"] += 1
        return {
            a.id: archive_service.ArchiveAccessContext(
                college_id=a.college_id,
                department_id=a.department_id,
                uploader_id=a.uploader_id,
                responsible_user_id=a.responsible_user_id,
                status=a.status,
            )
            for a in items
        }

    async def fake_reviewers(session: Any, archive: Any) -> list[int]:
        calls["reviewers"] += 1
        return [7]

    monkeypatch.setattr(archive_service, "_contexts_for", fake_contexts)
    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)

    caps = await archive_service.batch_archive_capabilities(
        object(), principal=_DEPT, archives=archives  # type: ignore[arg-type]
    )

    assert calls == {"contexts": 1, "reviewers": 0}
    assert set(caps) == {101, 102, 103}
    for cap in caps.values():
        assert cap["can_download"] is True
        assert cap["delete_mode"] == "review"
        assert cap["can_delete"] is True


@pytest.mark.asyncio
async def test_batch_marks_archived_archive_deletable_for_college_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_contexts(session: Any, principal: Principal, items: list[Any]) -> dict:
        return {
            a.id: archive_service.ArchiveAccessContext(
                college_id=a.college_id,
                department_id=a.department_id,
                uploader_id=a.uploader_id,
                responsible_user_id=a.responsible_user_id,
                status=a.status,
            )
            for a in items
        }

    monkeypatch.setattr(archive_service, "_contexts_for", fake_contexts)
    caps = await archive_service.batch_archive_capabilities(
        object(),  # type: ignore[arg-type]
        principal=_COLLEGE,
        archives=[_Archive()],
        need_delete_mode=False,
    )

    assert caps[704]["can_delete"] is True
    assert caps[704]["delete_mode"] == "direct"
    assert caps[704]["delete_blocked_reason"] is None

@pytest.mark.asyncio
async def test_batch_without_delete_mode_skips_reviewer_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """管理端只要 `can_delete` + `can_download` → 不该为审核人付查询成本。"""
    calls = {"reviewers": 0}

    async def fake_contexts(session: Any, principal: Principal, items: list[Any]) -> dict:
        return {
            a.id: archive_service.ArchiveAccessContext(
                college_id=a.college_id,
                department_id=a.department_id,
                uploader_id=a.uploader_id,
                responsible_user_id=a.responsible_user_id,
                status=a.status,
            )
            for a in items
        }

    async def fake_reviewers(session: Any, archive: Any) -> list[int]:
        calls["reviewers"] += 1
        return [7]

    monkeypatch.setattr(archive_service, "_contexts_for", fake_contexts)
    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)

    caps = await archive_service.batch_archive_capabilities(
        object(),  # type: ignore[arg-type]
        principal=_DEPT,
        archives=[_Archive(archive_id=704)],
        need_delete_mode=False,
    )

    assert calls["reviewers"] == 0
    assert caps[704]["delete_mode"] == "review"
    assert caps[704]["can_download"] is True


@pytest.mark.asyncio
async def test_batch_marks_deleted_archive_as_not_downloadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_contexts(session: Any, principal: Principal, items: list[Any]) -> dict:
        return {a.id: _ctx() for a in items}

    monkeypatch.setattr(archive_service, "_contexts_for", fake_contexts)

    caps = await archive_service.batch_archive_capabilities(
        object(),  # type: ignore[arg-type]
        principal=_SUPER,
        archives=[_Archive(deleted_at="2026-10-01T00:00:00+08:00")],
        need_delete_mode=False,
    )
    assert caps[704]["can_download"] is False
    assert caps[704]["download_blocked_reason"] == "档案已删除，不可下载"


def test_purge_capability_requires_deleted_state_permission_and_scope() -> None:
    deleted = _Archive(deleted_at="2026-10-01T00:00:00+08:00")
    active = _Archive()
    outside = _Archive(college_id=99)

    assert archive_service.can_purge_deleted(_SUPER, deleted, _ctx()) is True
    assert archive_service.can_purge_deleted(_SUPER, active, _ctx()) is False
    assert archive_service.can_purge_deleted(_COLLEGE, deleted, _ctx()) is True
    assert (
        archive_service.can_purge_deleted(
            _COLLEGE, outside, _ctx(college_id=99)
        )
        is False
    )
    assert archive_service.can_purge_deleted(_DEPT, deleted, _ctx()) is False


@pytest.mark.asyncio
async def test_batch_marks_only_deleted_archive_as_purgeable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_contexts(session: Any, principal: Principal, items: list[Any]) -> dict:
        return {a.id: _ctx() for a in items}

    monkeypatch.setattr(archive_service, "_contexts_for", fake_contexts)

    deleted = _Archive(deleted_at="2026-10-01T00:00:00+08:00")
    active = _Archive(archive_id=705)
    caps = await archive_service.batch_archive_capabilities(
        object(),  # type: ignore[arg-type]
        principal=_SUPER,
        archives=[deleted, active],
        need_delete_mode=False,
    )

    assert caps[704]["can_purge"] is True
    assert caps[705]["can_purge"] is False


@pytest.mark.asyncio
async def test_search_archives_propagates_purge_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted = _Archive(deleted_at="2026-10-01T00:00:00+08:00")
    row = type("Row", (), {})()

    async def fake_search(*args: Any, **kwargs: Any) -> tuple[list[Any], int]:
        return [deleted], 1

    async def fake_reads(*args: Any, **kwargs: Any) -> list[Any]:
        return [row]

    async def fake_caps(*args: Any, **kwargs: Any) -> dict[int, dict[str, Any]]:
        return {704: {"can_purge": True}}

    monkeypatch.setattr(archive_service.archive_repository, "search", fake_search)
    monkeypatch.setattr(archive_service, "_to_reads", fake_reads)
    monkeypatch.setattr(archive_service, "batch_archive_capabilities", fake_caps)

    rows, total = await archive_service.search_archives(
        object(),  # type: ignore[arg-type]
        principal=_SUPER,
        include_deleted=True,
    )

    assert total == 1
    assert rows[0].can_purge is True


# --------------------------------------------------------------------------- #
# 契约：列表 DTO 必须带这几位（前端只读，不重算）
# --------------------------------------------------------------------------- #
def test_archive_read_contract_has_download_bits() -> None:
    fields = ArchiveRead.model_fields
    assert fields["can_download"].default is False
    assert fields["download_blocked_reason"].default is None
    assert fields["can_purge"].default is False


def test_maintenance_item_contract_has_card_capabilities() -> None:
    fields = MaintenanceItemRead.model_fields
    assert fields["can_download"].default is False
    assert fields["download_blocked_reason"].default is None
    assert fields["can_delete"].default is False
    assert fields["delete_mode"].default is None
    assert fields["delete_blocked_reason"].default is None
