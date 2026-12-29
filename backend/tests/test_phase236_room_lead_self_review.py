"""Phase 236（2026-11-20 用户裁决）：**教研室主任自己提交的档案由自己审核**。

用户原话（贴的是 `T02 学院、教研室历届负责人`，负责人=提交人=教研室主任，卡在审核中）：

> 教研室主任自己提交的档案，改为自己审核？

选择的是「**自审**」（提交后仍进审核中，自己点通过即归档，审核记录留痕），
不是「免审直通」。

本文件钉三件事（都是纯逻辑层，不打库）：

1. `_principal_room_lead_self_review` 的判定矩阵：**只有** `DEPARTMENT_ADMIN`
   且「本人教研室 == 档案教研室」才成立；
2. `_resolve_reviewers_for_submitter`：教研室主任提交本室档案 → 审核人**只有他自己**
   （不再上交学院）；他室 / 教师的档案照旧走审核授权；
3. `_archive_capabilities.can_review`：上面那一类返回 True（前端才看得到「审核」按钮），
   其余「自己提交的档」仍然 False（教师自审继续禁止）。

真实库上的端到端（提交 → 待我审核 → 通过 → 归档）见 `scripts/_e2e_self_review.py`。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.auth import Principal
from app.models.archive import Archive
from app.models.enums import ArchiveType, DataScope
from app.services import archive_service
from app.services.archive_service import ArchiveAccessContext

ARCHIVE_ID = 401
ROOM_LEAD_ID = 170  # 计算机应用教研室主任（department_id = 2）
OTHER_ROOM_LEAD_ID = 172  # 学生部门主任（department_id = 7）
TEACHER_ID = 179
COLLEGE_REVIEWER_ID = 35

COLLEGE_ID = 1
DEPT_ID = 2


class _FakeSession:
    """只实现本文件需要的方法；`scalar` 统一回「提交人/负责人的教研室 id」。

    `_archive_capabilities` 也会用 `scalar` 取项目档案的 OWNER（返回任意值都无碍本文件的断言），
    真正的 SQL 一律走 monkeypatch 打桩。
    """

    def __init__(self, *, dept_id: int | None = None) -> None:
        self._dept_id = dept_id

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("请用 monkeypatch 打桩 `_submitter_roles`")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._dept_id


def _principal(
    user_id: int,
    *,
    roles: tuple[str, ...] = ("DEPARTMENT_ADMIN",),
    department_id: int | None = DEPT_ID,
    permissions: tuple[str, ...] = ("archive:review",),
    data_scope: DataScope = DataScope.DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=COLLEGE_ID,
        department_id=department_id,
        roles=roles,
        permissions=frozenset(permissions),
        data_scope=data_scope,
    )


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "学院、教研室历届负责人",
        "archive_no": "M-C-JX-R-JX-RJ-2-202700-TEST001",
        "category_id": 12,
        "college_id": COLLEGE_ID,
        "department_id": DEPT_ID,
        "year": 2027,
        "responsible_user_id": ROOM_LEAD_ID,
        "uploader_id": ROOM_LEAD_ID,
        "review_submitter_id": ROOM_LEAD_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": "submitted",
    }
    values.update(overrides)
    return Archive(**values)


def _ctx(archive: Archive) -> ArchiveAccessContext:
    return ArchiveAccessContext(
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        uploader_id=int(archive.uploader_id),
        responsible_user_id=int(archive.responsible_user_id),
        status=str(getattr(archive.status, "value", archive.status)),
        grant_level=None,
    )


# --------------------------------------------------------------------------- #
# 1) 判定矩阵（零查库版本）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("roles", "department_id", "expected"),
    [
        (("DEPARTMENT_ADMIN",), DEPT_ID, True),          # 本室主任
        (("DEPARTMENT_ADMIN",), 7, False),                # 他室主任
        (("DEPARTMENT_ADMIN",), None, False),             # 没有教研室
        (("TEACHER",), DEPT_ID, False),                   # 教师（本人负责也不行）
        (("COLLEGE_ADMIN",), None, False),                # 学院管理员走免审直通
        (("SUPER_ADMIN",), None, False),                  # 超管同理
        (("DEPARTMENT_ADMIN", "TEACHER"), DEPT_ID, True), # 多角色里有主任且本室
    ],
)
def test_principal_room_lead_self_review_matrix(
    roles: tuple[str, ...], department_id: int | None, expected: bool
) -> None:
    principal = _principal(ROOM_LEAD_ID, roles=roles, department_id=department_id)
    assert archive_service._principal_room_lead_self_review(principal, _archive()) is expected


def test_principal_room_lead_self_review_needs_matching_department() -> None:
    """院系级档案（`department_id == college_id`）不会被教研室主任认领为「本室」。"""
    principal = _principal(ROOM_LEAD_ID)
    assert (
        archive_service._principal_room_lead_self_review(
            principal, _archive(department_id=COLLEGE_ID)
        )
        is False
    )


# --------------------------------------------------------------------------- #
# 2) 审核人解析：本室主任提交 → 只有他自己
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_resolve_reviewers_returns_self_for_room_lead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_roles(session: Any, user_id: int) -> list[str]:  # noqa: ARG001
        return ["DEPARTMENT_ADMIN"]

    async def boom(*args: Any, **kwargs: Any) -> list[int]:  # noqa: ARG001
        raise AssertionError("教研室主任自审不应再走审核授权解析")

    monkeypatch.setattr(archive_service, "_submitter_roles", fake_roles)
    session = _FakeSession(dept_id=DEPT_ID)
    from app.services import review_grant_service

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", boom)

    reviewers = await archive_service._resolve_reviewers_for_submitter(
        session, _archive(), ROOM_LEAD_ID  # type: ignore[arg-type]
    )
    assert reviewers == [ROOM_LEAD_ID]


@pytest.mark.asyncio
async def test_resolve_reviewers_other_room_lead_falls_back_to_grants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """他室主任提交本室档案 → 不是本室，仍按审核授权解析（原来的行为）。"""
    calls: list[str] = []

    async def fake_roles(session: Any, user_id: int) -> list[str]:  # noqa: ARG001
        calls.append("roles")
        return ["DEPARTMENT_ADMIN"]

    async def fake_resolve(*args: Any, **kwargs: Any) -> list[int]:
        calls.append("grants")
        return [COLLEGE_REVIEWER_ID]

    monkeypatch.setattr(archive_service, "_submitter_roles", fake_roles)
    session = _FakeSession(dept_id=7)  # 学生部门主任
    from app.services import review_grant_service

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", fake_resolve)

    reviewers = await archive_service._resolve_reviewers_for_submitter(
        session, _archive(), OTHER_ROOM_LEAD_ID  # type: ignore[arg-type]
    )
    assert reviewers == [COLLEGE_REVIEWER_ID]
    assert calls == ["roles", "grants"]


@pytest.mark.asyncio
async def test_resolve_reviewers_teacher_submitter_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """教师提交的档仍由本室主任审 —— 豁免只对 `DEPARTMENT_ADMIN` 生效。"""
    async def fake_roles(session: Any, user_id: int) -> list[str]:  # noqa: ARG001
        return ["TEACHER"]

    async def fake_resolve(*args: Any, **kwargs: Any) -> list[int]:
        return [ROOM_LEAD_ID]

    monkeypatch.setattr(archive_service, "_submitter_roles", fake_roles)
    from app.services import review_grant_service

    monkeypatch.setattr(review_grant_service, "resolve_reviewers", fake_resolve)

    reviewers = await archive_service._resolve_reviewers_for_submitter(
        _FakeSession(), _archive(), TEACHER_ID  # type: ignore[arg-type]
    )
    assert reviewers == [ROOM_LEAD_ID]


# --------------------------------------------------------------------------- #
# 3) 能力位：本室主任能看到「审核」按钮
# --------------------------------------------------------------------------- #
@pytest.fixture()
def _reviewers_is_self(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_reviewers(session: Any, archive: Any) -> list[int]:  # noqa: ARG001
        return [ROOM_LEAD_ID]

    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)


@pytest.mark.asyncio
async def test_can_review_own_archive_for_room_lead(_reviewers_is_self: None) -> None:
    archive = _archive()
    caps = await archive_service._archive_capabilities(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(ROOM_LEAD_ID, data_scope=DataScope.DEPARTMENT),
        ctx=_ctx(archive),
        archive=archive,
    )
    assert caps["can_review_archive"] is True


@pytest.mark.asyncio
async def test_teacher_cannot_review_own_archive(_reviewers_is_self: None) -> None:
    """教师（含本人负责的档）自审继续禁止：能力位必须是 False。"""
    archive = _archive(responsible_user_id=TEACHER_ID, uploader_id=TEACHER_ID,
                       review_submitter_id=TEACHER_ID)
    caps = await archive_service._archive_capabilities(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_principal(
            TEACHER_ID, roles=("TEACHER",), permissions=("archive:review",)
        ),
        ctx=_ctx(archive),
        archive=archive,
    )
    assert caps["can_review_archive"] is False


@pytest.mark.asyncio
async def test_room_lead_cannot_review_other_room_archive(_reviewers_is_self: None) -> None:
    """他室主任即使被列进审核人集合，也不该拿到「审自己室外的档」的能力。

    这里 `_archive_reviewers` 打桩返回了他本人，但档案不属于他室 → 判定要先过一个
    「本人教研室 == 档案教研室」的闸（能力位由 reviewers 集合决定，故这条用
    `_principal_room_lead_self_review` 直接钉住）。
    """
    other_room_archive = _archive(department_id=7, review_submitter_id=OTHER_ROOM_LEAD_ID)
    assert (
        archive_service._principal_room_lead_self_review(
            _principal(ROOM_LEAD_ID), other_room_archive
        )
        is False
    )
