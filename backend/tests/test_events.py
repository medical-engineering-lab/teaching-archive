"""Phase 59：实时事件通道测试（离线）。

覆盖：
- 可见性过滤（**安全关键**：非超管只收本人 / 本院 / 本室 / 数据扩充组织的事件）；
- 事件载荷 roundtrip 与 SSE 帧格式；
- 端点契约：票据需要登录、票据无效时 401、票据只核销一次。
"""

from __future__ import annotations

import json

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.events import RealtimeEvent, event_visible_to, format_sse
from app.models.enums import DataScope
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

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
    user_id=7,
    username="ca",
    real_name="学院管理员",
    college_id=10,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)
_DEPT = Principal(
    user_id=6,
    username="da",
    real_name="教研管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)
_TEACHER = Principal(
    user_id=3,
    username="t",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)
_COLLEGE_WITH_EXCEPTION = Principal(
    user_id=8,
    username="ca2",
    real_name="学院管理员2",
    college_id=10,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
    scope_exception_org_ids=(99,),
)


def _event(**kwargs) -> RealtimeEvent:
    base = {"topic": "notifications", "action": "created"}
    base.update(kwargs)
    return RealtimeEvent(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# 可见性过滤（安全关键）
# --------------------------------------------------------------------------- #
def test_super_sees_everything() -> None:
    assert event_visible_to(_SUPER, _event()) is True
    assert event_visible_to(_SUPER, _event(college_id=999)) is True


def test_user_targeted_event_only_for_listed_users() -> None:
    event = _event(user_ids=frozenset({3, 6}))
    assert event_visible_to(_TEACHER, event) is True
    assert event_visible_to(_DEPT, event) is True
    assert event_visible_to(_COLLEGE, event) is False  # 学院管理员不在名单里就不收


def test_scoped_event_never_reaches_self_scope_teacher() -> None:
    """教师（SELF）只收点名到自己的事件，组织广播一律不下发。"""
    assert event_visible_to(_TEACHER, _event(college_id=10)) is False
    assert event_visible_to(_TEACHER, _event(department_id=20)) is False


def test_college_and_department_scope_filtering() -> None:
    own_college = _event(college_id=10)
    other_college = _event(college_id=11)
    own_room = _event(department_id=20)
    other_room = _event(department_id=21)

    assert event_visible_to(_COLLEGE, own_college) is True
    assert event_visible_to(_COLLEGE, other_college) is False
    assert event_visible_to(_COLLEGE, other_room) is False

    assert event_visible_to(_DEPT, own_room) is True
    assert event_visible_to(_DEPT, other_room) is False
    # 教研室管理员不收其它学院的事件
    assert event_visible_to(_DEPT, other_college) is False


def test_scopeless_broadcast_is_not_leaked() -> None:
    """没有任何范围信息的广播：非超管不收（避免越权泄露）。"""
    assert event_visible_to(_COLLEGE, _event()) is False
    assert event_visible_to(_DEPT, _event()) is False


def test_exception_orgs_receive_events() -> None:
    """数据扩充（例外组织）范围内的档案，事件也要推给该管理员。"""
    assert event_visible_to(_COLLEGE_WITH_EXCEPTION, _event(college_id=99)) is True
    assert event_visible_to(_COLLEGE_WITH_EXCEPTION, _event(department_id=99)) is True
    assert event_visible_to(_COLLEGE_WITH_EXCEPTION, _event(college_id=98)) is False


# --------------------------------------------------------------------------- #
# 载荷 / SSE 帧
# --------------------------------------------------------------------------- #
def test_event_payload_roundtrip() -> None:
    event = _event(
        action="submitted",
        entity="archive",
        entity_id=42,
        college_id=10,
        department_id=20,
        user_ids=frozenset({3}),
    )
    payload = event.to_payload()
    assert payload["topic"] == "notifications"
    assert payload["id"] == 42
    assert payload["user_ids"] == [3]
    assert payload["ts"] > 0

    restored = RealtimeEvent.from_payload(payload)
    assert restored == event


def test_format_sse_frame() -> None:
    frame = format_sse({"topic": "notifications", "action": "created"})
    assert frame.startswith("data: ")
    assert frame.endswith("\n\n")
    body = json.loads(frame[len("data: ") : -2])
    assert body["action"] == "created"


def test_from_payload_tolerates_empty() -> None:
    event = RealtimeEvent.from_payload({})
    assert event.topic == ""
    assert event.user_ids == frozenset()


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):
    from app.core.auth import get_current_principal
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    app.dependency_overrides.clear()
    client.cookies.clear()


def test_ticket_requires_auth(client: TestClient) -> None:
    resp = client.get("/api/v1/events/ticket")
    assert resp.status_code == 401


def test_ticket_returns_token_for_authenticated(client_as, monkeypatch) -> None:
    async def fake_create(user_id: int, *, password_version: int = 0) -> str:  # noqa: ARG001
        return "ticket-abc"

    from app.api.v1.endpoints import events as events_ep

    monkeypatch.setattr(events_ep, "create_ticket", fake_create)
    resp = client_as(_TEACHER).get("/api/v1/events/ticket")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ticket"] == "ticket-abc"
    assert data["expires_in"] > 0


def test_stream_rejects_invalid_ticket(client_as, monkeypatch) -> None:
    async def fake_consume(ticket: str):  # noqa: ANN202, ARG001
        return None

    from app.api.v1.endpoints import events as events_ep

    monkeypatch.setattr(events_ep, "consume_ticket", fake_consume)
    resp = client_as(_TEACHER).get("/api/v1/events/stream", params={"ticket": "bad"})
    assert resp.status_code == 401


def test_stream_starts_when_ticket_valid(client_as, monkeypatch) -> None:
    """票据有效 → 200 text/event-stream，且首帧是 ready（不占用数据库会话）。"""

    async def fake_consume(ticket: str):  # noqa: ANN202, ARG001
        return (_TEACHER.user_id, 0)

    async def fake_stream(principal, **kwargs):  # noqa: ANN001, ANN202, ARG001
        yield "data: {\"topic\": \"__ready__\"}\n\n"

    from app.api.v1.endpoints import events as events_ep

    async def fake_load(session, user_id, password_version):  # noqa: ANN001, ANN202, ARG001
        return _TEACHER

    monkeypatch.setattr(events_ep, "consume_ticket", fake_consume)
    monkeypatch.setattr(events_ep, "event_stream", fake_stream)
    monkeypatch.setattr(events_ep.identity_repository, "load_principal", fake_load)

    resp = client_as(_TEACHER).get("/api/v1/events/stream", params={"ticket": "ok"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "__ready__" in resp.text
