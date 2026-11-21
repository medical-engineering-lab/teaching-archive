"""站内通知与提醒/催办（Phase 16.6，v1 仅站内）。

职责划分：

- **纯函数**（`reminder_thresholds` / `plan_reminder`）承载"什么时候该提醒、提醒什么"的规则，便于单测；
- **扫描**：`scan_due_reminders` 读取候选任务项并批量落库，靠 `(user_id, dedup_key)` 幂等；
- **事件**：`notify_submitted` / `notify_rejected` 由审核流转调用（同一事务内）；
- **个人读**：`list_for_user` / `unread_count` / `mark_read` / `mark_all_read`，**强制本人**；
- **催办**：`manual_remind` 是管理员动作（`task:manage`），逐条校验数据范围，越权整体拒绝。

口径（`docs/api.md` §4.9）：只提醒**尚未提交**的任务项；已提交及之后的状态由 `review_pending`
提醒审核人，不重复催促提交人。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, not_found
from app.models.enums import (
    NotificationLevel,
    NotificationType,
    OperationType,
    ReviewTargetType,
)
from app.models.notification import Notification
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
from app.models.user import User as SysUser
from app.repositories import (
    archive_repository,
    audit_repository,
    notification_repository,
    system_config_repository,
    task_repository,
)
from app.schemas.notifications import (
    ManualRemindRequest,
    ManualRemindResult,
    NotificationRead,
    UnreadCount,
)
from app.services import system_config_service, task_service

CONFIG_ENABLED = "notify.enabled"
CONFIG_DUE_DAYS = "notify.due_reminder_days"
CONFIG_OVERDUE = "notify.overdue_reminder_enabled"
CONFIG_REVIEW_PENDING = "notify.review_pending_enabled"
CONFIG_RETENTION_DAYS = "notify.retention_days"

_CONFIG_KEYS = [
    CONFIG_ENABLED,
    CONFIG_DUE_DAYS,
    CONFIG_OVERDUE,
    CONFIG_REVIEW_PENDING,
    CONFIG_RETENTION_DAYS,
]

DEFAULT_DUE_DAYS: tuple[int, ...] = (7, 3, 1)
MAX_THRESHOLD_DAYS = 365
MAX_THRESHOLDS = 10
DEFAULT_RETENTION_DAYS = 180
MIN_RETENTION_DAYS = 7
SCAN_LIMIT = 500

# 可人工催办的状态：仍需负责人动手（已提交/待审核/已完成/豁免/取消都不催）
MANUAL_REMINDABLE_STATUSES = ("pending", "overdue", "rejected")

_MESSAGE_MAX = 500


@dataclass(frozen=True)
class NotifyConfig:
    """提醒配置的生效值。"""

    enabled: bool
    due_days: tuple[int, ...]
    overdue_enabled: bool
    review_pending_enabled: bool
    retention_days: int


@dataclass(frozen=True)
class ReminderDecision:
    """一条待写入的通知（不含接收人）。"""

    type: str
    level: str
    title: str
    message: str
    dedup_key: str


# --------------------------------------------------------------------------- #
# 纯函数
# --------------------------------------------------------------------------- #
def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_thresholds(values: list[Any]) -> tuple[int, ...]:
    out: list[int] = []
    for raw in values:
        number = _to_int(raw)
        if number is None or number <= 0 or number > MAX_THRESHOLD_DAYS:
            continue
        if number not in out:
            out.append(number)
    out.sort()
    return tuple(out[:MAX_THRESHOLDS])


def reminder_thresholds(raw: Any) -> tuple[int, ...]:
    """配置值 → 提醒天数元组（纯函数）。

    - 缺省（`None`）→ 默认 7/3/1 天；
    - 显式空数组 → **空元组**，表示关闭"临近截止"提醒；
    - 标量且无法解析 → 回退默认值（避免配置写错就静默不提醒）；
    - 过滤非正整数与超过 365 天的值，去重升序，最多保留 10 档。
    """
    if raw is None:
        return DEFAULT_DUE_DAYS
    if isinstance(raw, (list, tuple, set)):
        return _normalize_thresholds(list(raw))
    number = _to_int(raw)
    if number is None:
        return DEFAULT_DUE_DAYS
    return _normalize_thresholds([number])


def plan_reminder(
    *,
    item_id: int,
    label: str,
    deadline: dt.date | None,
    today: dt.date,
    thresholds: tuple[int, ...],
    overdue_enabled: bool,
) -> ReminderDecision | None:
    """任务项 → 提醒决策（纯函数）。不满足条件返回 `None`。

    - `deadline` 为空 → 不提醒；
    - 已逾期（`deadline < today`）→ 逾期提醒（可关闭），每个截止日一条；
    - 距截止天数恰好在阈值内 → 该档提醒一次；
    - **截止当天（差 0 天）不产生新通知**，避免与逾期提醒重复。
    """
    if deadline is None:
        return None
    days = (deadline - today).days
    if days < 0:
        if not overdue_enabled:
            return None
        overdue_days = -days
        return ReminderDecision(
            type=str(NotificationType.ITEM_OVERDUE),
            level=str(NotificationLevel.DANGER),
            title="任务项已逾期",
            message=f"{label} 已逾期 {overdue_days} 天（截止 {deadline.isoformat()}），请尽快填报并提交。",
            dedup_key=f"item:{item_id}:overdue:{deadline.isoformat()}",
        )
    if days in thresholds:
        return ReminderDecision(
            type=str(NotificationType.ITEM_DUE),
            level=str(NotificationLevel.WARNING),
            title="任务项即将到期",
            message=f"{label} 将于 {deadline.isoformat()} 截止（还有 {days} 天），请及时填报。",
            dedup_key=f"item:{item_id}:due:{days}",
        )
    return None


def item_label(row: dict[str, Any]) -> str:
    """通知正文里的任务项标识：`2026学年 教师任课情况（计算机教研室）`。"""
    name = row.get("category_name") or "任务项"
    return f"{row.get('year')}学年 {name}「{row.get('title')}」"


def _clip(text: str) -> str:
    return text if len(text) <= _MESSAGE_MAX else f"{text[: _MESSAGE_MAX - 1]}…"


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
def config_from_values(values: dict[str, Any]) -> NotifyConfig:
    """配置字典 → 生效配置（纯函数）。

    保留期规则：正数按配置（但不低于 `MIN_RETENTION_DAYS`）；缺失/非法（0、负数、非数字）
    回退 `DEFAULT_RETENTION_DAYS`——避免配置写错就把已读通知立即清空。
    """
    retention = _to_int(values.get(CONFIG_RETENTION_DAYS))
    effective = retention if retention and retention > 0 else DEFAULT_RETENTION_DAYS
    return NotifyConfig(
        enabled=bool(values.get(CONFIG_ENABLED, True)),
        due_days=reminder_thresholds(values.get(CONFIG_DUE_DAYS)),
        overdue_enabled=bool(values.get(CONFIG_OVERDUE, True)),
        review_pending_enabled=bool(values.get(CONFIG_REVIEW_PENDING, True)),
        retention_days=max(effective, MIN_RETENTION_DAYS),
    )


async def load_config(session: AsyncSession) -> NotifyConfig:
    values = await system_config_repository.get_many(session, _CONFIG_KEYS)
    return config_from_values(values)


# --------------------------------------------------------------------------- #
# 扫描与清理（每日任务调用）
# --------------------------------------------------------------------------- #
async def _today(session: AsyncSession) -> dt.date:
    return await system_config_service.business_today(session)


async def scan_due_reminders(
    session: AsyncSession, *, today: dt.date | None = None
) -> dict[str, int]:
    """扫描临近/逾期任务项并写入通知（幂等）。返回统计。"""
    config = await load_config(session)
    if not config.enabled:
        return {"scanned": 0, "created": 0, "skipped": 0}
    day = today or await _today(session)
    horizon = max(config.due_days) if config.due_days else 0
    rows = await notification_repository.reminder_candidates(
        session, before=day + dt.timedelta(days=horizon), limit=SCAN_LIMIT
    )

    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        recipient = row.get("responsible_user_id")
        if not recipient:
            continue
        decision = plan_reminder(
            item_id=int(row["item_id"]),
            label=item_label(row),
            deadline=row.get("deadline"),
            today=day,
            thresholds=config.due_days,
            overdue_enabled=config.overdue_enabled,
        )
        if decision is None:
            continue
        grouped.setdefault(int(recipient), []).append(
            {
                "user_id": int(recipient),
                "type": decision.type,
                "level": decision.level,
                "title": decision.title,
                "message": _clip(decision.message),
                "ref_type": "archive_task_item",
                "ref_id": int(row["item_id"]),
                "dedup_key": decision.dedup_key,
            }
        )

    created = 0
    skipped = 0
    for user_id, payloads in grouped.items():
        existing = await notification_repository.existing_dedup_keys(
            session, user_id=user_id, keys=[p["dedup_key"] for p in payloads]
        )
        fresh = [p for p in payloads if p["dedup_key"] not in existing]
        created += await notification_repository.create_many(session, fresh)
        skipped += len(payloads) - len(fresh)
    return {"scanned": len(rows), "created": created, "skipped": skipped}


async def purge_expired(
    session: AsyncSession, *, today: dt.date | None = None
) -> int:
    """按 `notify.retention_days` 删除**已读**超期通知；未读通知不自动删除。"""
    config = await load_config(session)
    day = today or await _today(session)
    cutoff = dt.datetime.combine(
        day - dt.timedelta(days=config.retention_days), dt.time.min, tzinfo=dt.UTC
    )
    return await notification_repository.purge_read_before(session, cutoff=cutoff)


async def run_daily(
    session: AsyncSession, *, today: dt.date | None = None
) -> dict[str, int]:
    """每日提醒任务：先扫描发通知，再清理已读超期通知。"""
    scan = await scan_due_reminders(session, today=today)
    purged = await purge_expired(session, today=today)
    return {**scan, "purged": purged}


# --------------------------------------------------------------------------- #
# 事件通知（由审核流转在同一事务内调用）
# --------------------------------------------------------------------------- #
async def _roles_of(session: AsyncSession, user_id: int) -> list[str]:
    """取用户角色代码（多角色取全部，层级由 resolve_reviewers 取最高）。"""
    from app.models.user import Role, UserRole

    stmt = (
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    )
    return [str(row[0]) for row in (await session.execute(stmt)).all()]


async def notify_submitted(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
    submitted_at: dt.datetime,
    actor_id: int,
) -> int:
    """提交进入审核 → 通知**该由谁审**的人（Phase 23 阶段二）。

    收件人来自 `review_grant_service.resolve_reviewers`：
    教师提交→教研室授权人，教研室管理员→学院授权人，学院管理员→超管池，超管→免审。
    此前按"数据范围覆盖 + 持有 task:review"猜测收件人，导致审核一律涌向超管；
    且收件人为空时静默 return 0（提交了没人知道）——现在改为**兜底 + 告警**。
    """
    config = await load_config(session)
    if not config.enabled or not config.review_pending_enabled:
        return 0

    from app.services import review_grant_service

    # 审核链按“任务负责人”的层级解析，而不是按代提交管理员的层级。
    # 否则管理员代教师提交时会被错误送到学院，教师本人提交也会受 actor 角色污染。
    responsible_roles = await _roles_of(session, item.responsible_user_id)
    async def _on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        await review_grant_service.notify_missing_reviewer(
            session,
            org_id=org_id,
            target_type=target_type,
            fallback=fallback,
            item_id=item.id,
        )

    recipients = await review_grant_service.resolve_reviewers(
        session,
        roles=responsible_roles,
        college_id=task.college_id,
        department_id=task.department_id,
        submitter_id=actor_id,
        responsible_user_id=item.responsible_user_id,
        target_type=str(ReviewTargetType.TASK_ITEM),
        on_missing=_on_missing,
    )
    targets = [
        uid
        for uid in recipients
        if uid != actor_id and uid != item.responsible_user_id
    ]
    if not targets:
        return 0  # 免审直通（超管提交）或无任何兜底对象
    dedup_key = f"item:{item.id}:review:{int(submitted_at.timestamp())}"
    rows = [
        {
            "user_id": uid,
            "type": str(NotificationType.REVIEW_PENDING),
            "level": str(NotificationLevel.INFO),
            "title": "有任务项待审核",
            "message": _clip(f"{task.year}学年 任务项「{item.title}」已提交，等待审核。"),
            "ref_type": "archive_task_item",
            "ref_id": item.id,
            "dedup_key": dedup_key,
        }
        for uid in targets
    ]
    return await notification_repository.create_many(session, rows)


async def notify_rejected(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
    reject_reason: str | None,
    reviewed_at: dt.datetime,
) -> int:
    """审核退回 → 通知任务项负责人（含退回原因）。"""
    config = await load_config(session)
    recipient = item.responsible_user_id
    if not config.enabled or not recipient:
        return 0
    reason = (reject_reason or "").strip() or "未填写原因"
    rows = [
        {
            "user_id": int(recipient),
            "type": str(NotificationType.ITEM_REJECTED),
            "level": str(NotificationLevel.DANGER),
            "title": "任务项被退回",
            "message": _clip(
                f"{task.year}学年 任务项「{item.title}」被退回：{reason}。请修改后重新提交。"
            ),
            "ref_type": "archive_task_item",
            "ref_id": item.id,
            "dedup_key": f"item:{item.id}:rejected:{int(reviewed_at.timestamp())}",
        }
    ]
    return await notification_repository.create_many(session, rows)


async def notify_assigned(
    session: AsyncSession,
    *,
    item: ArchiveAnnualTaskItem,
    task: ArchiveAnnualTask,
    assigned_by: int,
    assigned_at: dt.datetime,
) -> int:
    """任务项被改派 → 通知新负责人（2026-09-30 增补）。

    之前改派是**静默**的：新负责人在「我的任务项」里凭空多出一条，
    不知道是何时、被谁改派过来的。
    """
    config = await load_config(session)
    recipient = item.responsible_user_id
    if not config.enabled or not recipient or recipient == assigned_by:
        return 0
    rows = [
        {
            "user_id": int(recipient),
            "type": str(NotificationType.TASK_ASSIGNED),
            "level": str(NotificationLevel.INFO),
            "title": "有任务项改派给你",
            "message": _clip(
                f"{task.year}学年 任务项「{item.title}」已改派由你负责，"
                f"请在截止日期前提交。"
            ),
            "ref_type": "archive_task_item",
            "ref_id": item.id,
            "dedup_key": f"item:{item.id}:assigned:{int(assigned_at.timestamp())}",
        }
    ]
    return await notification_repository.create_many(session, rows)


async def notify_project_dispatched(
    session: AsyncSession,
    *,
    archive: Any,
    department_ids: list[int],
    owner_user_id: int | None,
    actor_id: int,
    dispatched_at: dt.datetime,
) -> int:
    """学院下发项目档案 → 通知目标教研室管理员（及已指定负责人）。

    项目下发此前只有实时列表刷新和「无负责人」红点，学院已指定教研室负责人时
    不会产生任何站内提示；这里补一条幂等通知，铃铛与列表用同一行 `archive.id`。
    """
    config = await load_config(session)
    targets = {int(dept_id) for dept_id in department_ids if int(dept_id)}
    if not config.enabled or not targets:
        return 0

    from app.models.user import Role, UserRole

    recipient_ids = set(
        (
            await session.scalars(
                select(SysUser.id)
                .join(UserRole, UserRole.user_id == SysUser.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    Role.code == "DEPARTMENT_ADMIN",
                    SysUser.department_id.in_(targets),
                    SysUser.status == 1,
                    SysUser.deleted_at.is_(None),
                )
            )
        ).all()
    )
    if owner_user_id:
        recipient_ids.add(int(owner_user_id))
    recipient_ids.discard(int(actor_id))
    if not recipient_ids:
        return 0

    rows = [
        {
            "user_id": int(uid),
            "type": str(NotificationType.PROJECT_DISPATCHED),
            "level": str(NotificationLevel.INFO),
            "title": "学院下发了项目档案",
            "message": _clip(
                f"{archive.year}学年 项目档案「{archive.name}」已下发，请进入「项目档案」完成配置。"
            ),
            "ref_type": "archive",
            "ref_id": int(archive.id),
            "dedup_key": f"project:{int(archive.id)}:dispatched:{int(dispatched_at.timestamp())}",
        }
        for uid in sorted(recipient_ids)
    ]
    return await notification_repository.create_many(session, rows)


async def notify_archive_submitted(
    session: AsyncSession,
    *,
    archive: Any,
    submitted_at: dt.datetime,
    actor_id: int,
) -> int:
    """档案提交进入审核 → 通知**该由谁审**的人（Phase 23 阶段三，与任务项通道同规则）。

    收件人来自 `review_grant_service.resolve_reviewers(target_type=ARCHIVE)`；
    缺人时 `notify_missing_reviewer` 兜底告警（绝不静默丢件）。
    """
    config = await load_config(session)
    if not config.enabled or not config.review_pending_enabled:
        return 0

    from app.services import review_grant_service

    submitter_roles = await _roles_of(session, actor_id)

    async def _on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        await review_grant_service.notify_missing_reviewer(
            session,
            org_id=org_id,
            target_type=target_type,
            fallback=fallback,
            item_id=archive.id,
        )

    recipients = await review_grant_service.resolve_reviewers(
        session,
        roles=submitter_roles,
        college_id=archive.college_id,
        department_id=archive.department_id,
        submitter_id=actor_id,
        responsible_user_id=archive.responsible_user_id,
        target_type=str(ReviewTargetType.ARCHIVE),
        on_missing=_on_missing,
    )
    targets = [
        uid
        for uid in recipients
        if uid != actor_id and uid != archive.responsible_user_id
    ]
    if not targets:
        return 0  # 免审直通或无兜底对象
    dedup_key = f"archive:{archive.id}:review:{int(submitted_at.timestamp())}"
    rows = [
        {
            "user_id": uid,
            "type": str(NotificationType.REVIEW_PENDING),
            "level": str(NotificationLevel.INFO),
            "title": "有档案待审核",
            "message": _clip(
                f"{archive.year}学年 档案「{archive.name}」（{archive.archive_no}）已提交，等待审核。"
            ),
            "ref_type": "archive",
            "ref_id": archive.id,
            "dedup_key": dedup_key,
        }
        for uid in targets
    ]
    return await notification_repository.create_many(session, rows)


# Phase 200 §2A：**退回通知按退回类型分流**。
#
# 旧文案对三种退回都用「请修改后重新提交」，其中两种是错的：
#   - 删除申请被退回 → 档案**原样保留**，用户没有什么要「重新提交」；
#   - 归档后修改被退回 → 本轮修改已撤销、档案仍是「已归档」。
# 三种口径只在「尾巴」和标题上分叉，原因与 dedup_key 保持一致。
_REJECT_NOTICE_BY_SCOPE: dict[str, tuple[str, str]] = {
    "delete": (
        "档案删除申请被退回",
        "删除申请被退回：{reason}。档案保持原样，未做任何删除。",
    ),
    "amend": (
        "归档后修改被退回",
        "归档后修改被退回：{reason}。本轮修改已撤销，档案内容未变，仍是已归档。",
    ),
    "submit": (
        "档案被退回",
        "被退回：{reason}。请修改后重新提交。",
    ),
}


async def notify_archive_rejected(
    session: AsyncSession,
    *,
    archive: Any,
    reject_reason: str | None,
    reviewed_at: dt.datetime,
    reject_scope: str = "submit",
) -> int:
    """档案退回 → 通知档案负责人（含退回原因）。

    `reject_scope`（Phase 200 §2A）三选一，决定文案：
    `submit` 首次提交退回 / `delete` 删除申请退回 / `amend` 归档后修改退回。
    """
    config = await load_config(session)
    recipient = archive.responsible_user_id
    if not config.enabled or not recipient:
        return 0
    reason = (reject_reason or "").strip() or "未填写原因"
    title, tail = _REJECT_NOTICE_BY_SCOPE.get(reject_scope, _REJECT_NOTICE_BY_SCOPE["submit"])
    rows = [
        {
            "user_id": int(recipient),
            "type": str(NotificationType.ITEM_REJECTED),
            "level": str(NotificationLevel.DANGER),
            "title": title,
            "message": _clip(
                f"{archive.year}学年 档案「{archive.name}」（{archive.archive_no}）"
                + tail.format(reason=reason)
            ),
            "ref_type": "archive",
            "ref_id": archive.id,
            "dedup_key": f"archive:{archive.id}:rejected:{int(reviewed_at.timestamp())}",
        }
    ]
    return await notification_repository.create_many(session, rows)


# --------------------------------------------------------------------------- #
# 个人读接口（强制本人）
# --------------------------------------------------------------------------- #
def _to_read(record: Notification) -> NotificationRead:
    return NotificationRead.model_validate(record)


async def list_for_user(
    session: AsyncSession,
    *,
    user_id: int,
    is_read: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[NotificationRead], int]:
    records, total = await notification_repository.list_for_user(
        session, user_id=user_id, is_read=is_read, page=page, page_size=page_size
    )
    return [_to_read(record) for record in records], total


async def unread_count(session: AsyncSession, *, user_id: int) -> UnreadCount:
    unread = await notification_repository.count_unread(session, user_id=user_id)
    by_type = await notification_repository.count_unread_by_type(session, user_id=user_id)
    return UnreadCount(unread=unread, by_type=by_type)


async def mark_read(
    session: AsyncSession, *, user_id: int, notification_id: int
) -> NotificationRead:
    """标记单条已读；非本人记录返回 404（不泄露存在性）。"""
    record = await notification_repository.get_owned(
        session, notification_id=notification_id, user_id=user_id
    )
    if record is None:
        raise not_found("通知不存在", ErrorCode.NOT_FOUND)
    if not record.is_read:
        record.is_read = True
        record.read_at = dt.datetime.now(tz=dt.UTC)
        await session.flush()
    return _to_read(record)


async def mark_all_read(session: AsyncSession, *, user_id: int) -> int:
    return await notification_repository.mark_all_read(
        session, user_id=user_id, read_at=dt.datetime.now(tz=dt.UTC)
    )


# --------------------------------------------------------------------------- #
# 手动催办（管理员）
# --------------------------------------------------------------------------- #
async def remind_archives(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_ids: list[int],
    note: str | None = None,
) -> dict[str, Any]:
    """催办**当期档案**：按负责人合并成一条通知（81 项不等于 81 条消息）。

    与 `manual_remind`（按任务项）的分工：

    - 任务项催办要求 item 挂在 `archive_annual_task` 上，而 2026 学年的台账档案
      多数是播种/维护生成的，`archive.task_item_id` 为空 —— 走那条路催不动人；
    - 这里以**档案**为输入（列表页手上只有 archive id），分组到负责人，
      一人一条、按天去重，正好对得上「老师还有 N 项没交」的语义。

    边界：
    - 可见性复用 `archive_service.visibility_clauses`（与列表同一份口径），
      任一条不可见就整体 404 —— 与 `manual_remind` 的"任一越权整体拒绝"一致；
    - 只催 `draft` 且**已分配**的：未分配（院系公共池）没有负责人，
      审核中的不该催，已归档/已撤销更不该催。
    """
    ids = list(dict.fromkeys(int(item) for item in archive_ids))[:500]
    if not ids:
        raise bad_request("请选择要催办的档案", ErrorCode.INVALID_PARAMETER)

    # 延迟导入：`archive_service` 反向延迟导入本模块（提交/退回通知），模块级互导会成环
    from app.services import archive_service

    rows = await archive_repository.visible_by_ids(
        session, ids, spec_clauses=archive_service.visibility_clauses(principal)
    )
    if len(rows) != len(ids):
        raise not_found("档案不存在", ErrorCode.NOT_FOUND)

    config = await load_config(session)
    if not config.enabled:
        raise bad_request("站内通知已关闭，无法催办", ErrorCode.INVALID_PARAMETER)

    buckets: dict[int, list[int]] = {}
    for row in rows:
        if str(row.status) != "draft" or row.assign_status == "unassigned":
            continue
        if not row.responsible_user_id:
            continue
        buckets.setdefault(int(row.responsible_user_id), []).append(int(row.id))

    today = await _today(session)
    suffix = (note or "").strip()
    out_rows: list[dict[str, Any]] = []
    for user_id, owned in buckets.items():
        count = len(owned)
        base = f"你有 {count} 项当期档案还没提交，请尽快完成"
        out_rows.append(
            {
                "user_id": user_id,
                "type": str(NotificationType.MANUAL_REMIND),
                "level": str(NotificationLevel.WARNING),
                "title": "当期档案催办",
                "message": _clip(f"{base}：{suffix}" if suffix else f"{base}并提交。"),
                "ref_type": "archive",
                # 落到第一份档案：点通知能直接进详情（`ref_type='archive'` 是全站唯一有路由的）
                "ref_id": owned[0],
                "dedup_key": f"archive-remind:{user_id}:{today.isoformat()}",
            }
        )

    created = await notification_repository.create_many(session, out_rows)
    return {
        "notified": created,
        "targets": len(out_rows),
        "skipped_archives": len(rows) - sum(len(owned) for owned in buckets.values()),
        "deduplicated": created == 0 and bool(out_rows),
    }


async def manual_remind(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: ManualRemindRequest,
    meta: dict[str, Any],
) -> ManualRemindResult:
    """对指定任务项提醒其负责人。逐条校验数据范围，任一越权整体拒绝。"""
    config = await load_config(session)
    if not config.enabled:
        raise bad_request("站内通知已关闭，无法催办", ErrorCode.INVALID_PARAMETER)

    item_ids = list(dict.fromkeys(payload.item_ids))
    rows = await notification_repository.items_with_task(session, item_ids=item_ids)
    if len(rows) != len(item_ids):
        raise not_found("任务项不存在", ErrorCode.NOT_FOUND)

    task_cache: dict[int, ArchiveAnnualTask] = {}
    checked_tasks: set[int] = set()
    for row in rows:
        task_id = int(row["task_id"])
        if task_id not in task_cache:
            task = await task_repository.get_task_by_id(session, task_id)
            if task is None:
                raise not_found("任务不存在", ErrorCode.NOT_FOUND)
            task_cache[task_id] = task
        # 数据范围由任务服务统一判定（单一口径）；同一任务只校验一次
        if task_id not in checked_tasks:
            await task_service.ensure_task_scope(session, principal, task_cache[task_id])
            checked_tasks.add(task_id)

    note = (payload.note or "").strip()
    today = await _today(session)
    out_rows: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        recipient = row.get("responsible_user_id")
        if not recipient or str(row.get("status")) not in MANUAL_REMINDABLE_STATUSES:
            skipped += 1
            continue
        task = task_cache[int(row["task_id"])]
        base = f"{task.year}学年 任务项「{row['title']}」待处理，请尽快完成"
        message = f"{base}：{note}" if note else f"{base}并提交。"
        out_rows.append(
            {
                "user_id": int(recipient),
                "type": str(NotificationType.MANUAL_REMIND),
                "level": str(NotificationLevel.WARNING),
                "title": "任务催办",
                "message": _clip(message),
                "ref_type": "archive_task_item",
                "ref_id": int(row["item_id"]),
                "dedup_key": f"item:{row['item_id']}:manual:{today.isoformat()}",
            }
        )

    created = await notification_repository.create_many(session, out_rows)
    if created == 0 and out_rows:
        # 全部命中幂等键：同一天重复催办
        skipped += len(out_rows)

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module="notification",
        operation_type=OperationType.REMIND,
        target_type="archive_task_item",
        target_id=None,
        target_name=f"催办 {len(out_rows)} 项",
        detail={
            "item_ids": item_ids,
            "created": created,
            "skipped": skipped,
            "note": note or None,
        },
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )
    return ManualRemindResult(created=created, skipped=skipped)


__all__ = [
    "DEFAULT_DUE_DAYS",
    "MANUAL_REMINDABLE_STATUSES",
    "NotifyConfig",
    "ReminderDecision",
    "config_from_values",
    "item_label",
    "list_for_user",
    "load_config",
    "manual_remind",
    "mark_all_read",
    "mark_read",
    "notify_rejected",
    "notify_submitted",
    "plan_reminder",
    "purge_expired",
    "reminder_thresholds",
    "run_daily",
    "scan_due_reminders",
    "unread_count",
]
