"""Phase 60（实时铺开）回归：新 topic 的范围载荷、可见性过滤与「不推明细」。

方案见 `docs/phase60-realtime-rollout.md`。本机没有 PostgreSQL，所以这里只打桩到
「把事件挂到 session.info」这一层（`queue_event` 本身不需要数据库）：

- 可见性：组织范围 + 点名**并存**时，名单内的人与范围内的管理员都该收到（安全关键）；
- 载荷：只带 id / 组织范围 / 点名 id，**绝不含姓名、文件名、正文**；
- 埋点入口：`emit_archive_changed` 查不到档案时静默跳过（不阻断业务）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import not_found
from app.core.events import RealtimeEvent, _drain, event_visible_to
from app.models.enums import DataScope, DepartmentType
from app.services import archive_service, organization_service, review_grant_service, user_service


class _FakeResult:
    def __init__(self, rows: Any) -> None:
        self._rows = rows

    def scalars(self) -> "_FakeResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeSession:
    """只实现埋点用到的三件事：`info`（queue_event）、`get()`（组织节点）、`execute()`（档案成员）。"""

    def __init__(self, node: Any = None, member_ids: list[int] | None = None) -> None:
        self.info: dict[str, Any] = {}
        self._node = node
        self._member_ids = member_ids or []

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._node

    async def execute(self, stmt: Any) -> _FakeResult:  # noqa: ARG002
        return _FakeResult(self._member_ids)


def _events(session: _FakeSession) -> list[RealtimeEvent]:
    return _drain(session)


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
_COLLEGE_10 = Principal(
    user_id=7,
    username="ca10",
    real_name="学院管理员",
    college_id=10,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)
_COLLEGE_11 = Principal(
    user_id=8,
    username="ca11",
    real_name="别的学院管理员",
    college_id=11,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)
_ROOM_20 = Principal(
    user_id=6,
    username="da20",
    real_name="教研管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)
_ROOM_21 = Principal(
    user_id=9,
    username="da21",
    real_name="别室教研管理员",
    college_id=10,
    department_id=21,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)
_TEACHER_3 = Principal(
    user_id=3,
    username="t3",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)
_CONTRIBUTOR_19 = Principal(
    user_id=19,
    username="t19",
    real_name="协作人",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)


# --------------------------------------------------------------------------- #
# 可见性：组织范围 + 点名并存（Phase 60 放宽点）
# --------------------------------------------------------------------------- #
def test_org_scoped_event_with_targeted_user_reaches_both() -> None:
    """档案事件 = 组织范围 + 点名负责人 → 范围内的管理员与负责人本人都收。"""
    event = RealtimeEvent(
        topic="archives",
        action="created",
        entity="archive",
        entity_id=86,
        college_id=10,
        department_id=20,
        user_ids=frozenset({3}),
    )

    assert event_visible_to(_TEACHER_3, event) is True  # 点名命中（教师 SELF 也收）
    assert event_visible_to(_COLLEGE_10, event) is True  # 本院
    assert event_visible_to(_ROOM_20, event) is True  # 本室
    assert event_visible_to(_COLLEGE_11, event) is False  # 别的学院
    assert event_visible_to(_ROOM_21, event) is False  # 别的教研室
    assert event_visible_to(_SUPER, event) is True


def test_pure_targeted_event_still_blocked_for_others() -> None:
    """纯点名（无组织范围）语义不变：不在名单里的组织管理员依然收不到。"""
    event = RealtimeEvent(topic="notifications", action="created", user_ids=frozenset({3}))

    assert event_visible_to(_TEACHER_3, event) is True
    assert event_visible_to(_COLLEGE_10, event) is False
    assert event_visible_to(_ROOM_20, event) is False


# --------------------------------------------------------------------------- #
# 载荷：只带 id / 范围，不带明细
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_emit_archives_payload_carries_scope_only() -> None:
    """负责人 + 协作人都被点名，载荷只带 id / 范围（不含档案名与编号）。"""
    session = _FakeSession(member_ids=[19])  # 19 = 协作人
    archive = SimpleNamespace(
        id=86,
        college_id=10,
        department_id=20,
        responsible_user_id=3,
        name="内部档案名",
        archive_no="M-C-JX-R-JX-RJ-S1-1-202600-12314",
    )

    await archive_service._emit_archives(session, archive, action="submitted")
    events = _events(session)

    assert len(events) == 1
    event = events[0]
    assert (event.topic, event.action, event.entity) == ("archives", "submitted", "archive")
    assert event.entity_id == 86
    assert (event.college_id, event.department_id) == (10, 20)
    assert event.user_ids == frozenset({3, 19})

    # 协作人（教师 SELF 范围）也能收到 —— Phase 61 追加修的目的
    assert event_visible_to(_CONTRIBUTOR_19, event) is True
    assert event_visible_to(_TEACHER_3, event) is True

    payload_text = json.dumps(event.to_payload(), ensure_ascii=False)
    assert "内部档案名" not in payload_text
    assert "M-C-JX-R-JX-RJ-S1-1-202600-12314" not in payload_text


@pytest.mark.asyncio
async def test_emit_archives_survives_member_query_failure() -> None:
    """成员查询失败时静默降级：事件照发（仍带负责人），绝不阻断业务。"""

    class _BrokenSession(_FakeSession):
        async def execute(self, stmt: Any) -> _FakeResult:  # noqa: ARG002
            raise RuntimeError("boom")

    session = _BrokenSession()
    archive = SimpleNamespace(
        id=86, college_id=10, department_id=20, responsible_user_id=3
    )

    await archive_service._emit_archives(session, archive, action="created")
    event = _events(session)[0]

    assert event.user_ids == frozenset({3})


@pytest.mark.asyncio
async def test_emit_review_grants_hits_college_and_room_admins() -> None:
    """授权在「教研室」上 → 本院管理员与本室管理员都要收到。"""
    room = SimpleNamespace(id=20, type=DepartmentType.ROOM, parent_id=10)
    session = _FakeSession(node=room)

    await review_grant_service._emit_review_grants(session, org_id=20, action="created")
    event = _events(session)[0]

    assert (event.topic, event.action) == ("review-grants", "created")
    assert (event.college_id, event.department_id) == (10, 20)
    assert event_visible_to(_ROOM_20, event) is True
    assert event_visible_to(_COLLEGE_10, event) is True
    assert event_visible_to(_ROOM_21, event) is False


@pytest.mark.asyncio
async def test_emit_review_grants_on_college_node() -> None:
    """授权在「学院」上 → 只填 college_id（不误发给别的学院）。"""
    college = SimpleNamespace(id=10, type=DepartmentType.COLLEGE, parent_id=None)
    session = _FakeSession(node=college)

    await review_grant_service._emit_review_grants(session, org_id=10, action="updated")
    event = _events(session)[0]

    assert (event.college_id, event.department_id) == (10, None)
    assert event_visible_to(_COLLEGE_10, event) is True
    assert event_visible_to(_COLLEGE_11, event) is False


def test_emit_org_users_scopes_college_vs_room() -> None:
    session = _FakeSession()
    college = SimpleNamespace(id=10, type=DepartmentType.COLLEGE, parent_id=None)
    room = SimpleNamespace(id=20, type=DepartmentType.ROOM, parent_id=10)

    organization_service._emit_org_users(session, node=college, action="created")
    organization_service._emit_org_users(session, node=room, action="updated")
    first, second = _events(session)

    assert (first.topic, first.college_id, first.department_id) == ("org-users", 10, None)
    # 教研室变更：本院管理员与本站管理员都要刷新
    assert (second.college_id, second.department_id) == (10, 20)
    assert event_visible_to(_COLLEGE_10, second) is True
    assert event_visible_to(_ROOM_20, second) is True
    assert event_visible_to(_ROOM_21, second) is False


@pytest.mark.asyncio
async def test_emit_users_changed_uses_user_org() -> None:
    """人员变更按「所属组织」播：教研室的人 → 本院 + 本室。"""
    node = SimpleNamespace(id=20, type=DepartmentType.ROOM, parent_id=10)
    session = _FakeSession(node=node)
    user = SimpleNamespace(id=3, department_id=20)

    await user_service._emit_users_changed(session, user=user, action="updated")
    event = _events(session)[0]

    assert (event.topic, event.entity, event.entity_id) == ("org-users", "user", 3)
    assert (event.college_id, event.department_id) == (10, 20)


@pytest.mark.asyncio
async def test_emit_users_changed_skips_user_without_org() -> None:
    session = _FakeSession()
    await user_service._emit_users_changed(
        session, user=SimpleNamespace(id=1, department_id=None), action="updated"
    )
    assert _events(session) == []


@pytest.mark.asyncio
async def test_emit_archive_changed_silent_when_archive_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """附件埋点入口：档案不存在时静默跳过（实时通道绝不阻断业务）。"""

    async def fake_get(session: Any, archive_id: int, *, include_deleted: bool = False) -> Any:
        raise not_found("档案不存在")

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    session = _FakeSession()

    await archive_service.emit_archive_changed(
        session, archive_id=999999, action="attachment_added"
    )
    assert _events(session) == []


@pytest.mark.asyncio
async def test_emit_archive_changed_really_queues_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """公开入口（附件埋点走的就是这条）确实把事件交给了 `queue_event`。

    这是「埋点漏 `await` → 协程根本没执行、事件静默不发」的兜底：一旦漏了，
    `captured` 会是空的，这条立刻变红。
    """
    captured: list[dict[str, Any]] = []

    def fake_queue_event(session: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    async def fake_get(session: Any, archive_id: int, *, include_deleted: bool = False) -> Any:
        return SimpleNamespace(
            id=archive_id, college_id=10, department_id=20, responsible_user_id=3
        )

    monkeypatch.setattr(archive_service, "queue_event", fake_queue_event)
    monkeypatch.setattr(archive_service, "_get_archive", fake_get)

    await archive_service.emit_archive_changed(
        _FakeSession(member_ids=[19]), archive_id=86, action="attachment_added"
    )

    assert len(captured) == 1
    assert captured[0]["topic"] == "archives"
    assert captured[0]["action"] == "attachment_added"
    assert captured[0]["user_ids"] == frozenset({3, 19})


@pytest.mark.asyncio
async def test_emit_archive_changed_pushes_when_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_get(session: Any, archive_id: int, *, include_deleted: bool = False) -> Any:
        return SimpleNamespace(
            id=archive_id, college_id=10, department_id=20, responsible_user_id=3
        )

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    session = _FakeSession()

    await archive_service.emit_archive_changed(
        session, archive_id=86, action="attachment_added"
    )
    event = _events(session)[0]

    assert (event.topic, event.action) == ("archives", "attachment_added")
    assert event.entity_id == 86
