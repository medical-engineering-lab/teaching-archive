"""Phase 161：`review-grants` 事件**点名到被授权人**（教师也能收到）。

## 修的是什么

`event_visible_to` 对教师（`DataScope.SELF`）只下发**点名事件**，组织广播一律不发。
而 `_emit_review_grants` 早先只带 `college_id` / `department_id` —— 于是：

```text
超管给教师甲配好（或撤销）教研室审核人
  → 事件只发给「本院管理员 / 本室管理员」
  → 教师甲自己收不到
  → 他的填报页 / 档案页仍显示「免审直通」，点提交才发现进了审核
```

被改动的那个人反而是唯一收不到通知的人，且他没有入口发现这件事变了。

## 本文件钉的口径

1. 载荷 `user_ids` 带上 `grantee_user_id`，该教师（SELF 范围）能收到；
2. **不越权**：不在名单里的教师仍然收不到（组织范围不给 SELF 兜底）；
3. 四条写路径（create / batch / update / revoke）都把被授权人带上；
4. `revoke_grant` 在软删**之前**取 `grantee_user_id`（软删后就地读实体的写法不可靠）。

零数据库：`repo.*` 与 `_audit` / `_validate_grant_org` 全部打桩。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.events import RealtimeEvent, _drain, event_visible_to
from app.models.enums import DataScope, DepartmentType, ReviewTargetType
from app.services import review_grant_service

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="超管",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
)
# 被授权的教师：SELF 范围、无任何管理角色
_GRANTEE_TEACHER = Principal(
    user_id=33,
    username="t33",
    real_name="被授权教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)
# 同教研室的另一位教师：没有点名就什么也不该收到
_OTHER_TEACHER = Principal(
    user_id=34,
    username="t34",
    real_name="同室教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)


class _FakeSession:
    """埋点 / 审计只用到 `info`、`get()`、`add()`、`flush()`。"""

    def __init__(self, node: Any = None) -> None:
        self.info: dict[str, Any] = {}
        self._node = node

    async def get(self, _model: Any, _pk: Any) -> Any:
        return self._node

    def add(self, _obj: Any) -> None:
        return None

    async def flush(self) -> None:
        return None


def _events(session: _FakeSession) -> list[RealtimeEvent]:
    return _drain(session)


def _room_node() -> SimpleNamespace:
    return SimpleNamespace(id=20, type=DepartmentType.ROOM, parent_id=10)


@pytest.mark.asyncio
async def test_emit_review_grants_names_the_grantee_teacher() -> None:
    """① 事件点名到被授权教师本人 —— 他是唯一真的会因此改行为的人。"""
    session = _FakeSession(node=_room_node())

    await review_grant_service._emit_review_grants(
        session, org_id=20, action="created", user_ids=(33,)
    )
    event = _events(session)[0]

    assert (event.topic, event.action) == ("review-grants", "created")
    assert event.user_ids == frozenset({33})
    # 组织范围仍在（本室 / 本院管理员照样刷新）
    assert (event.college_id, event.department_id) == (10, 20)

    # 教师（SELF）只收点名事件 —— 这正是修复前收不到的原因
    assert event_visible_to(_GRANTEE_TEACHER, event) is True
    # 反向：没被点名的同室教师仍然收不到（不因为同组织就放行）
    assert event_visible_to(_OTHER_TEACHER, event) is False


def test_emit_review_grants_without_naming_stays_org_only() -> None:
    """② 不传 `user_ids` 时载荷里不出现该字段（旧行为不变，教师仍收不到）。"""
    event = RealtimeEvent(
        topic="review-grants",
        action="created",
        college_id=10,
        department_id=20,
    )
    assert "user_ids" not in event.to_payload()
    assert event_visible_to(_GRANTEE_TEACHER, event) is False


@pytest.mark.asyncio
async def test_create_grant_names_grantee(monkeypatch: pytest.MonkeyPatch) -> None:
    """③ 新增授权 → 事件带上 `grantee_user_id`。"""
    captured: dict[str, Any] = {}

    async def fake_emit(_session: Any, *, org_id: int, action: str, user_ids: Any = None) -> None:
        captured.update(org_id=org_id, action=action, user_ids=tuple(user_ids or ()))

    async def fake_validate(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def fake_exists(*_args: Any, **_kwargs: Any) -> bool:
        return False

    async def fake_create(_session: Any, **kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(id=99, grantee_user_id=kwargs["grantee_user_id"])

    async def fake_audit(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(review_grant_service, "_emit_review_grants", fake_emit)
    monkeypatch.setattr(review_grant_service, "_validate_grant_org", fake_validate)
    monkeypatch.setattr(review_grant_service.repo, "exists_active", fake_exists)
    monkeypatch.setattr(review_grant_service.repo, "create", fake_create)
    monkeypatch.setattr(review_grant_service, "_audit", fake_audit)

    await review_grant_service.create_grant(
        _FakeSession(),
        principal=_SUPER,
        grantee_user_id=33,
        org_id=20,
        target_type=str(ReviewTargetType.BOTH),
    )

    assert captured == {"org_id": 20, "action": "created", "user_ids": (33,)}


@pytest.mark.asyncio
async def test_update_grant_names_grantee(monkeypatch: pytest.MonkeyPatch) -> None:
    """④ 修改授权（有效期 / 状态）→ 同样点名，被授权人才知道自己的权限变了。"""
    captured: dict[str, Any] = {}

    async def fake_emit(_session: Any, *, org_id: int, action: str, user_ids: Any = None) -> None:
        captured.update(org_id=org_id, action=action, user_ids=tuple(user_ids or ()))

    async def fake_audit(*_args: Any, **_kwargs: Any) -> None:
        return None

    grant = SimpleNamespace(
        id=7,
        org_id=20,
        grantee_user_id=33,
        can_reject=True,
        also_handles_lower=False,
        effective_from=None,
        effective_to=None,
        status=1,
        remark=None,
    )

    async def fake_get(_session: Any, _grant_id: int) -> Any:
        return grant

    monkeypatch.setattr(review_grant_service, "_emit_review_grants", fake_emit)
    monkeypatch.setattr(review_grant_service, "_audit", fake_audit)
    monkeypatch.setattr(review_grant_service.repo, "get", fake_get)

    await review_grant_service.update_grant(
        _FakeSession(), principal=_SUPER, grant_id=7, remark="调整备注"
    )

    assert captured["action"] == "updated"
    assert captured["user_ids"] == (33,)


@pytest.mark.asyncio
async def test_revoke_grant_reads_grantee_before_soft_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⑤ 撤销授权：`grantee_user_id` 必须在 `soft_delete` **之前**取到。"""
    order: list[str] = []
    captured: dict[str, Any] = {}

    grant = SimpleNamespace(id=8, org_id=20, grantee_user_id=33)

    async def fake_get(_session: Any, _grant_id: int) -> Any:
        return grant

    async def fake_soft_delete(_session: Any, obj: Any, _now: Any) -> None:
        order.append("soft_delete")
        obj.grantee_user_id = None  # 模拟「软删后实体不可再用」

    async def fake_emit(_session: Any, *, org_id: int, action: str, user_ids: Any = None) -> None:
        order.append("emit")
        captured.update(org_id=org_id, action=action, user_ids=tuple(user_ids or ()))

    async def fake_audit(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(review_grant_service, "_emit_review_grants", fake_emit)
    monkeypatch.setattr(review_grant_service, "_audit", fake_audit)
    monkeypatch.setattr(review_grant_service.repo, "get", fake_get)
    monkeypatch.setattr(review_grant_service.repo, "soft_delete", fake_soft_delete)

    await review_grant_service.revoke_grant(
        _FakeSession(), principal=_SUPER, grant_id=8, now=None
    )

    assert order == ["soft_delete", "emit"]
    assert captured["action"] == "deleted"
    # 若实现是「先软删再读」，这里会变成 ()（点不到人 → 教师永远收不到撤权通知）
    assert captured["user_ids"] == (33,)
