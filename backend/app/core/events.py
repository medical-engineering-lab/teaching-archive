"""跨进程实时事件通道（Phase 59）。

设计取舍（方案见 `docs/phase59-realtime.md`）：

- **只推「变更信号」，不推数据**：前端收到事件后按自己的权限重新拉 REST，
  避免在推送通道里复制一套 RBAC（本项目有 超管/学院/教研/教师 四级数据范围 +
  「数据扩充」例外节点，推数据极易越权）。
- **提交后才发布**：事件先挂在 `session.info`，SQLAlchemy `after_commit` 才真正 publish，
  避免「前端收到事件立刻重拉却读到旧数据」的竞态；事务回滚则丢弃。
- **发布失败绝不影响业务**：Redis 抖动只记日志（前端另有兜底轮询）。
- **服务端过滤**：非超管只收到「发给本人 / 本院 / 本室 / 数据扩充组织」的事件，
  判定集中在纯函数 `event_visible_to`，可单测。
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session

from app.core.auth import Principal
from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.enums import DataScope

logger = get_logger(__name__)

# Redis 频道：所有进程（backend / worker / beat）都往这里发
CHANNEL = "tams:events"
# 一次性 SSE 票据（EventSource 不能带 Authorization 头）
TICKET_PREFIX = "tams:sse:ticket:"
TICKET_TTL_SECONDS = 60
# 心跳间隔：必须小于 nginx `proxy_read_timeout`（现为 300s）
HEARTBEAT_SECONDS = 20.0
# 挂在 session.info 上的缓冲键
_PENDING_KEY = "_tams_pending_events"


@dataclass(frozen=True)
class RealtimeEvent:
    """一条实时事件（只描述「谁相关的什么东西变了」）。"""

    topic: str
    action: str
    entity: str | None = None
    entity_id: int | None = None
    college_id: int | None = None
    department_id: int | None = None
    # 精确到人的事件（通知/待办）；为空表示按组织范围下发
    user_ids: frozenset[int] = field(default_factory=frozenset)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "topic": self.topic,
            "action": self.action,
            "ts": int(time.time() * 1000),
        }
        if self.entity:
            payload["entity"] = self.entity
        if self.entity_id is not None:
            payload["id"] = int(self.entity_id)
        if self.college_id is not None:
            payload["college_id"] = int(self.college_id)
        if self.department_id is not None:
            payload["department_id"] = int(self.department_id)
        if self.user_ids:
            payload["user_ids"] = sorted(int(u) for u in self.user_ids)
        return payload

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> "RealtimeEvent":
        return cls(
            topic=str(data.get("topic") or ""),
            action=str(data.get("action") or ""),
            entity=(str(data["entity"]) if data.get("entity") else None),
            entity_id=(int(data["id"]) if data.get("id") is not None else None),
            college_id=(int(data["college_id"]) if data.get("college_id") is not None else None),
            department_id=(
                int(data["department_id"]) if data.get("department_id") is not None else None
            ),
            user_ids=frozenset(int(u) for u in (data.get("user_ids") or [])),
        )


def event_visible_to(principal: Principal, event: RealtimeEvent) -> bool:
    """事件是否下发给该主体（服务端强制，前端不做权限判断）。

    规则与「查看范围」一致（**含数据扩充的例外组织**，与统计口径刻意不同）：

    - 超管 / `DataScope.ALL`：全部；
    - 事件点名到人（`user_ids`）：本人在名单里就收（通知、待办、档案负责人）；
    - 按组织的事件：学院管理员收本院、教研室管理员收本室、例外组织按 id 命中；
    - `SELF`（教师）只收点名到自己的事件，组织广播一律不下发。

    Phase 60：允许「组织范围 + 点名」**并存**（例如档案事件既播给本院/本室管理员，
    又点名给负责人的情况）。判定顺序 = 先看点名是否命中，未命中再按组织范围判定；
    两者都没有（或都没命中）→ 不下发。
    """
    if principal.is_super or principal.data_scope == DataScope.ALL:
        return True
    if event.user_ids and int(principal.user_id) in event.user_ids:
        return True
    if event.college_id is None and event.department_id is None:
        # 没有范围信息的广播（含「纯点名但本人不在名单里」）：非超管不下发，避免越权泄露
        return False
    exceptions = set(getattr(principal, "scope_exception_org_ids", ()) or ())
    if event.college_id is not None and int(event.college_id) in exceptions:
        return True
    if event.department_id is not None and int(event.department_id) in exceptions:
        return True
    if principal.data_scope == DataScope.COLLEGE:
        return event.college_id is not None and int(event.college_id) == int(
            principal.college_id or -1
        )
    if principal.data_scope == DataScope.DEPARTMENT:
        return event.department_id is not None and int(event.department_id) == int(
            principal.department_id or -1
        )
    return False


# --------------------------------------------------------------------------- #
# 发布侧：事务提交后发
# --------------------------------------------------------------------------- #
def queue_event(session: Any, **kwargs: Any) -> None:
    """把事件挂到当前会话，等 `after_commit` 再发（回滚自动丢弃）。"""
    try:
        bucket = session.info.setdefault(_PENDING_KEY, [])
        bucket.append(RealtimeEvent(**kwargs))
    except Exception:  # noqa: BLE001 - 埋点失败绝不影响业务
        logger.warning("realtime_queue_failed", exc_info=True)


def _drain(session: Any) -> list[RealtimeEvent]:
    try:
        return list(session.info.pop(_PENDING_KEY, []) or [])
    except Exception:  # noqa: BLE001
        return []


@sa_event.listens_for(Session, "after_commit")
def _publish_after_commit(session: Session) -> None:  # pragma: no cover - 由事务触发
    events = _drain(session)
    if events:
        publish_now(events)


@sa_event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:  # pragma: no cover - 由事务触发
    _drain(session)


_sync_client: Any = None


def _get_sync_redis() -> Any:
    """发布用同步客户端（单次 publish 是本地 sub-ms 操作）。

    刻意用同步客户端：`after_commit` 钩子同时存在于请求链路与 Celery 任务里，
    同步发不会依赖「当时是否有事件循环」。
    """
    global _sync_client
    if _sync_client is None:
        import redis as redis_sync

        settings = get_settings()
        _sync_client = redis_sync.Redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
    return _sync_client


def publish_now(events: list[RealtimeEvent]) -> None:
    """立即发布（已提交之后）。失败只记日志，绝不抛出。"""
    if not events:
        return
    try:
        client = _get_sync_redis()
        for event in events:
            client.publish(CHANNEL, json.dumps(event.to_payload(), ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - 实时通道不可用不影响业务
        logger.warning("realtime_publish_failed", extra={"error": type(exc).__name__})


# --------------------------------------------------------------------------- #
# 订阅侧：SSE
# --------------------------------------------------------------------------- #
async def create_ticket(user_id: int, *, password_version: int = 0) -> str:
    """签发一次性 SSE 票据（60s 内有效、用后即焚）。"""
    from app.core.redis import get_redis

    ticket = secrets.token_urlsafe(24)
    value = json.dumps({"user_id": int(user_id), "pv": int(password_version)})
    await get_redis().set(f"{TICKET_PREFIX}{ticket}", value, ex=TICKET_TTL_SECONDS)
    return ticket


async def consume_ticket(ticket: str) -> tuple[int, int] | None:
    """核销票据，返回 (user_id, password_version)；无效/过期返回 None。"""
    from redis.exceptions import ResponseError

    from app.core.redis import get_redis

    if not ticket:
        return None
    client = get_redis()
    key = f"{TICKET_PREFIX}{ticket}"
    try:
        raw = await client.getdel(key)
    except ResponseError:
        # GETDEL 是 Redis 6.2+ 的命令；Ubuntu 20.04 默认仓库仍是 5.0.x，
        # 直接报 unknown command。用 pipeline 做等价的「读后即删」，行为一致且向后兼容。
        pipe = client.pipeline()
        pipe.get(key)
        pipe.delete(key)
        raw = (await pipe.execute())[0]
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return int(data["user_id"]), int(data.get("pv") or 0)
    except Exception:  # noqa: BLE001 - 票据内容异常按无效处理
        return None


def format_sse(payload: dict[str, Any]) -> str:
    """SSE 帧：一条 JSON 数据行。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def event_stream(
    principal: Principal, *, heartbeat: float = HEARTBEAT_SECONDS
) -> AsyncIterator[str]:
    """订阅 Redis 并把**该主体可见**的事件推成 SSE 帧；定期发心跳保活。"""
    from app.core.redis import get_redis

    pubsub = get_redis().pubsub()
    await pubsub.subscribe(CHANNEL)
    # 首帧：告诉前端通道就绪（前端据此触发一次全量兜底刷新）
    yield format_sse({"topic": "__ready__", "action": "connected", "ts": int(time.time() * 1000)})
    try:
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=heartbeat)
            if message is None:
                yield ": ping\n\n"
                continue
            if message.get("type") != "message":
                continue
            try:
                event = RealtimeEvent.from_payload(json.loads(message["data"]))
            except Exception:  # noqa: BLE001 - 坏消息跳过，不断流
                continue
            if event_visible_to(principal, event):
                yield format_sse(event.to_payload())
    except asyncio.CancelledError:  # pragma: no cover - 客户端断开
        raise
    finally:
        try:
            await pubsub.unsubscribe(CHANNEL)
            await pubsub.aclose()
        except Exception:  # noqa: BLE001
            logger.debug("realtime_pubsub_close_failed", exc_info=True)
