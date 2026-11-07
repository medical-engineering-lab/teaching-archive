"""站内通知与提醒/催办测试（Phase 16.6）。

无需数据库：提醒规则是纯函数；服务层通过 monkeypatch 仓储验证落库内容、幂等与数据范围。
"""

from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.celery_app import REMINDER_HOUR, REMINDER_MINUTE, TASK_REMINDERS, celery_app
from app.models.enums import DataScope, NotificationLevel, NotificationType
from app.schemas.notifications import ManualRemindRequest
from app.services import notification_service

_MODULE = "app.services.notification_service"


def _principal(user_id: int = 1, scope: DataScope = DataScope.ALL) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=scope,
        is_super=scope == DataScope.ALL,
    )


# --------------------------------------------------------------------------- #
# 纯函数：提醒阈值
# --------------------------------------------------------------------------- #
def test_reminder_thresholds_defaults_and_empty() -> None:
    # 缺省 → 默认 7/3/1
    assert notification_service.reminder_thresholds(None) == (7, 3, 1)
    # 显式空数组 → 关闭临近提醒（空元组）
    assert notification_service.reminder_thresholds([]) == ()
    # 配置写错成不可解析的标量 → 回退默认值，避免静默不提醒
    assert notification_service.reminder_thresholds("abc") == (7, 3, 1)


def test_reminder_thresholds_normalize() -> None:
    # 去重、升序、过滤非正数与超大值、兼容字符串
    assert notification_service.reminder_thresholds([3, "7", 3, 0, -1, 1, 999, "x"]) == (1, 3, 7)
    assert notification_service.reminder_thresholds(["15"]) == (15,)
    # 超长列表截断到 10 档
    assert len(notification_service.reminder_thresholds(list(range(1, 40)))) == 10


# --------------------------------------------------------------------------- #
# 纯函数：提醒决策
# --------------------------------------------------------------------------- #
def test_plan_reminder_due_and_overdue() -> None:
    today = dt.date(2026, 6, 1)
    thresholds = (7, 3, 1)

    due = notification_service.plan_reminder(
        item_id=101,
        label="2026学年 教师任课情况「A」",
        deadline=dt.date(2026, 6, 4),
        today=today,
        thresholds=thresholds,
        overdue_enabled=True,
    )
    assert due is not None
    assert due.type == str(NotificationType.ITEM_DUE)
    assert due.level == str(NotificationLevel.WARNING)
    assert due.dedup_key == "item:101:due:3"
    assert "还有 3 天" in due.message

    overdue = notification_service.plan_reminder(
        item_id=101,
        label="L",
        deadline=dt.date(2026, 5, 29),
        today=today,
        thresholds=thresholds,
        overdue_enabled=True,
    )
    assert overdue is not None
    assert overdue.type == str(NotificationType.ITEM_OVERDUE)
    assert overdue.level == str(NotificationLevel.DANGER)
    assert overdue.dedup_key == "item:101:overdue:2026-05-29"
    assert "已逾期 3 天" in overdue.message

    # 逾期提醒可关闭
    assert (
        notification_service.plan_reminder(
            item_id=101,
            label="L",
            deadline=dt.date(2026, 5, 29),
            today=today,
            thresholds=thresholds,
            overdue_enabled=False,
        )
        is None
    )


def test_plan_reminder_boundaries() -> None:
    today = dt.date(2026, 6, 1)
    # 截止当天不产生新通知（避免与逾期提醒重复）
    assert (
        notification_service.plan_reminder(
            item_id=1,
            label="L",
            deadline=today,
            today=today,
            thresholds=(7, 3, 1),
            overdue_enabled=True,
        )
        is None
    )
    # 不在阈值档位 → 不提醒
    assert (
        notification_service.plan_reminder(
            item_id=1,
            label="L",
            deadline=dt.date(2026, 7, 1),
            today=today,
            thresholds=(7, 3, 1),
            overdue_enabled=True,
        )
        is None
    )
    # 空阈值 → 只可能逾期提醒
    assert (
        notification_service.plan_reminder(
            item_id=1,
            label="L",
            deadline=dt.date(2026, 6, 5),
            today=today,
            thresholds=(),
            overdue_enabled=True,
        )
        is None
    )
    # 无截止日 → 不提醒
    assert (
        notification_service.plan_reminder(
            item_id=1,
            label="L",
            deadline=None,
            today=today,
            thresholds=(7,),
            overdue_enabled=True,
        )
        is None
    )


def test_item_label_falls_back_to_task_item() -> None:
    assert (
        notification_service.item_label({"year": 2026, "category_name": "教师任课情况", "title": "x"})
        == "2026学年 教师任课情况「x」"
    )
    assert notification_service.item_label({"year": 2026, "title": "x"}) == "2026学年 任务项「x」"


# --------------------------------------------------------------------------- #
# 扫描（幂等）
# --------------------------------------------------------------------------- #
def test_scan_creates_grouped_rows_and_skips_existing(monkeypatch) -> None:
    today = dt.date(2026, 6, 1)
    captured: list[list[dict]] = []

    async def _config(session):  # noqa: ANN001, ANN202
        return notification_service.NotifyConfig(
            enabled=True,
            due_days=(7, 3, 1),
            overdue_enabled=True,
            review_pending_enabled=True,
            retention_days=180,
        )

    async def _candidates(session, *, before, limit):  # noqa: ANN001, ANN202
        assert before == dt.date(2026, 6, 8)  # today + max(阈值)
        return [
            {
                "item_id": 1,
                "title": "A",
                "year": 2026,
                "category_name": "教师任课情况",
                "deadline": dt.date(2026, 6, 4),
                "status": "pending",
                "responsible_user_id": 7,
            },
            {
                "item_id": 2,
                "title": "B",
                "year": 2026,
                "category_name": "教师任课情况",
                "deadline": dt.date(2026, 6, 4),
                "status": "pending",
                "responsible_user_id": 7,
            },
        ]

    async def _existing(session, *, user_id, keys):  # noqa: ANN001, ANN202
        return {"item:1:due:3"}  # 已发过 → 本次跳过

    async def _create(session, rows):  # noqa: ANN001, ANN202
        captured.append(rows)
        return len(rows)

    monkeypatch.setattr(notification_service, "load_config", _config)
    monkeypatch.setattr(notification_service.notification_repository, "reminder_candidates", _candidates)
    monkeypatch.setattr(notification_service.notification_repository, "existing_dedup_keys", _existing)
    monkeypatch.setattr(notification_service.notification_repository, "create_many", _create)

    report = asyncio.run(notification_service.scan_due_reminders(None, today=today))
    assert report == {"scanned": 2, "created": 1, "skipped": 1}
    rows = captured[0]
    assert len(rows) == 1
    assert rows[0]["user_id"] == 7
    assert rows[0]["type"] == str(NotificationType.ITEM_DUE)
    assert rows[0]["dedup_key"] == "item:2:due:3"
    assert rows[0]["ref_type"] == "archive_task_item"
    assert rows[0]["ref_id"] == 2


def test_scan_disabled_returns_zero(monkeypatch) -> None:
    async def _config(session):  # noqa: ANN001, ANN202
        return notification_service.NotifyConfig(False, (7, 3, 1), True, True, 180)

    monkeypatch.setattr(notification_service, "load_config", _config)
    assert asyncio.run(notification_service.scan_due_reminders(None)) == {
        "scanned": 0,
        "created": 0,
        "skipped": 0,
    }


def test_purge_uses_retention_days(monkeypatch) -> None:
    """保留期清理：按配置天数删除已读超期通知。"""
    seen: dict[str, dt.datetime] = {}

    async def _config(session):  # noqa: ANN001, ANN202
        return notification_service.NotifyConfig(True, (7,), True, True, 180)

    async def _purge(session, *, cutoff):  # noqa: ANN001, ANN202
        seen["cutoff"] = cutoff
        return 3

    monkeypatch.setattr(notification_service, "load_config", _config)
    monkeypatch.setattr(notification_service.notification_repository, "purge_read_before", _purge)

    today = dt.date(2026, 6, 10)
    assert asyncio.run(notification_service.purge_expired(None, today=today)) == 3
    assert seen["cutoff"] == dt.datetime.combine(
        today - dt.timedelta(days=180), dt.time.min, tzinfo=dt.UTC
    )


def test_config_from_values_retention_rules() -> None:
    """保留期：正数按配置但不低于 7；非法值回退默认 180，绝不立即删光。"""
    base = {
        "notify.enabled": True,
        "notify.due_reminder_days": [7, 3, 1],
        "notify.overdue_reminder_enabled": True,
        "notify.review_pending_enabled": True,
    }
    # 正常值
    assert notification_service.config_from_values({**base, "notify.retention_days": 90}).retention_days == 90
    # 小于下限 → 抬到 7
    assert notification_service.config_from_values({**base, "notify.retention_days": 3}).retention_days == 7
    # 非法值（0/负数/非数字/缺失）→ 默认 180
    for bad in (0, -1, "abc", None):
        values = dict(base)
        if bad is not None:
            values["notify.retention_days"] = bad
        assert notification_service.config_from_values(values).retention_days == 180


def test_config_from_values_thresholds() -> None:
    base = {
        "notify.enabled": True,
        "notify.due_reminder_days": [3, 7],
        "notify.overdue_reminder_enabled": False,
        "notify.review_pending_enabled": False,
        "notify.retention_days": 30,
    }
    config = notification_service.config_from_values(base)
    assert config.due_days == (3, 7)
    assert config.overdue_enabled is False
    assert config.review_pending_enabled is False
    # 阈值缺省 → 默认 7/3/1
    assert notification_service.config_from_values(
        {"notify.enabled": True, "notify.due_reminder_days": None}
    ).due_days == (7, 3, 1)


# --------------------------------------------------------------------------- #
# 手动催办
# --------------------------------------------------------------------------- #
def test_manual_remind_creates_and_audits(monkeypatch) -> None:
    captured: list[list[dict]] = []
    audits: list[dict] = []
    scope_checked: list[int] = []

    async def _config(session):  # noqa: ANN001, ANN202
        return notification_service.NotifyConfig(True, (7, 3, 1), True, True, 180)

    async def _items(session, *, item_ids):  # noqa: ANN001, ANN202
        return [
            {
                "item_id": 11,
                "title": "A",
                "task_id": 5,
                "status": "pending",
                "responsible_user_id": 7,
            },
            {
                "item_id": 12,
                "title": "B",
                "task_id": 5,
                "status": "completed",  # 已完成 → 不催办
                "responsible_user_id": 8,
            },
        ]

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        from types import SimpleNamespace

        return SimpleNamespace(id=task_id, year=2026, college_id=10, department_id=20)

    async def _scope(session, principal, task):  # noqa: ANN001, ANN202
        scope_checked.append(task.id)

    async def _create(session, rows):  # noqa: ANN001, ANN202
        captured.append(rows)
        return len(rows)

    async def _audit(session, **kwargs):  # noqa: ANN003, ANN202
        audits.append(kwargs)

    async def _today(_session):  # noqa: ANN001, ANN202
        # 2026-10-03：`manual_remind` 用 `_today()` 拼幂等键，本地不连库 → 直接钉死业务日期
        return dt.date(2026, 9, 29)

    monkeypatch.setattr(notification_service, "load_config", _config)
    monkeypatch.setattr(notification_service, "_today", _today)
    monkeypatch.setattr(notification_service.notification_repository, "items_with_task", _items)
    monkeypatch.setattr(notification_service.task_repository, "get_task_by_id", _task)
    monkeypatch.setattr(notification_service.task_service, "ensure_task_scope", _scope)
    monkeypatch.setattr(notification_service.notification_repository, "create_many", _create)
    monkeypatch.setattr(notification_service.audit_repository, "create_operation_log", _audit)

    result = asyncio.run(
        notification_service.manual_remind(
            None,
            principal=_principal(),
            payload=ManualRemindRequest(item_ids=[11, 12], note="请本周补齐"),
            meta={},
        )
    )
    assert result.created == 1
    assert result.skipped == 1
    assert scope_checked == [5]
    rows = captured[0]
    assert len(rows) == 1
    assert rows[0]["type"] == str(NotificationType.MANUAL_REMIND)
    assert rows[0]["user_id"] == 7
    assert rows[0]["dedup_key"].startswith("item:11:manual:")
    assert "请本周补齐" in rows[0]["message"]
    assert audits and audits[0]["operation_type"] == "REMIND"


def test_manual_remind_rejects_out_of_scope_item(monkeypatch) -> None:
    from app.core.errors import BusinessError, ErrorCode

    async def _config(session):  # noqa: ANN001, ANN202
        return notification_service.NotifyConfig(True, (7, 3, 1), True, True, 180)

    async def _items(session, *, item_ids):  # noqa: ANN001, ANN202
        return [
            {"item_id": 11, "title": "A", "task_id": 5, "status": "pending", "responsible_user_id": 7}
        ]

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        from types import SimpleNamespace

        return SimpleNamespace(id=task_id, year=2026, college_id=99, department_id=None)

    async def _scope(session, principal, task):  # noqa: ANN001, ANN202
        raise BusinessError(ErrorCode.DATA_SCOPE_DENIED, "超出数据范围", 403)

    monkeypatch.setattr(notification_service, "load_config", _config)
    monkeypatch.setattr(notification_service.notification_repository, "items_with_task", _items)
    monkeypatch.setattr(notification_service.task_repository, "get_task_by_id", _task)
    monkeypatch.setattr(notification_service.task_service, "ensure_task_scope", _scope)

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            notification_service.manual_remind(
                None,
                principal=_principal(scope=DataScope.COLLEGE),
                payload=ManualRemindRequest(item_ids=[11]),
                meta={},
            )
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


def test_manual_remind_schema_bounds() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ManualRemindRequest(item_ids=[])
    with pytest.raises(ValidationError):
        ManualRemindRequest(item_ids=list(range(1, 102)))  # 上限 100
    with pytest.raises(ValidationError):
        ManualRemindRequest(item_ids=[1], note="x" * 201)  # note ≤200


# --------------------------------------------------------------------------- #
# 配置、调度与路由守卫
# --------------------------------------------------------------------------- #
def test_notify_config_group_and_model_constraints() -> None:
    from app.models.base import Base
    from app.models.enums import ConfigGroup

    assert str(ConfigGroup.NOTIFY) == "notify"
    table = Base.metadata.tables["sys_notification"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if c.name}
    for kind in ("item_due", "item_overdue", "item_rejected", "review_pending", "manual_remind"):
        assert kind in checks["ck_notification_type"]
    assert "INFO" in checks["ck_notification_level"]
    config_checks = {
        c.name: str(c.sqltext) for c in Base.metadata.tables["system_config"].constraints if c.name
    }
    assert "notify" in config_checks["ck_config_group"]


def test_type_constraint_matches_enum_exactly() -> None:
    """`ck_notification_type` 的字面量集必须**逐一等于** `NotificationType` 的取值集。

    ⚠️ 2026-10-16 线上实测的坑：Phase 72 给枚举加了 `maintenance_auto_submitted`，
    但**模型约束与 DB 约束都没跟着加** ⇒ 发这条通知时 `CheckViolationError`、整个事务回滚 ——
    而它**只在「到期自动归档」真的命中到期件时才发**，于是长期潜伏、没人发现
    （后果：维护档案的到期自动归档**从来没成功过**）。

    上面那条 `test_notify_config_group_and_model_constraints` 只做**子集**断言
    （`kind in checks[...]`）—— 抓不到「枚举多了一个值」这种漂移。本条做**集合相等**：
    多一个（约束里没有）或少一个（枚举里没有）都红。
    """
    import re

    from app.models.base import Base

    table = Base.metadata.tables["sys_notification"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if c.name}
    in_constraint = set(re.findall(r"'([a-z_]+)'", checks["ck_notification_type"]))
    assert in_constraint == {t.value for t in NotificationType}, (
        f"约束与枚举漂移：约束少了 {sorted({t.value for t in NotificationType} - in_constraint)}，"
        f"约束多了 {sorted(in_constraint - {t.value for t in NotificationType})}"
    )


def test_type_constraint_migration_matches_enum() -> None:
    """**真正写进 DB** 的最新字面量（0062 迁移）同样必须等于枚举取值集。

    为什么两条都要：模型约束只影响 `create_all` 出来的新库（测试库），
    线上 DB 靠的是**迁移** —— 两者任一漂移，线上就在写通知那一步炸。
    """
    import re
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0062_project_dispatch_notice.py"
    )
    text = path.read_text(encoding="utf-8")
    new_literal = re.findall(r"_NEW = \(([\s\S]*?)\)\n_OLD", text)[0]
    values = set(re.findall(r"'([a-z_]+)'", new_literal))
    assert values == {t.value for t in NotificationType}


def test_reminder_beat_schedule_registered() -> None:
    schedule = celery_app.conf.beat_schedule["scan-task-reminders-daily"]
    assert schedule["task"] == TASK_REMINDERS
    assert schedule["options"]["queue"] == "document.cleanup"
    # celery 的 crontab 把 hour/minute 存为集合
    assert REMINDER_HOUR in schedule["schedule"].hour
    assert REMINDER_MINUTE in schedule["schedule"].minute


def test_notification_routes_and_order() -> None:
    from app.api.v1.endpoints import notifications as ep

    paths = [r.path for r in ep.router.routes]
    assert paths == [
        "/notifications",
        "/notifications/unread-count",
        "/notifications/read-all",
        "/notifications/{notification_id}/read",
        "/notifications/remind",
    ]
    # 静态路径必须先于动态路径注册，避免被路径参数吞掉
    assert paths.index("/notifications/unread-count") < paths.index(
        "/notifications/{notification_id}/read"
    )


def test_teacher_can_read_own_notifications_but_not_remind() -> None:
    """教师能看本人通知（Phase 32 起仅授予 TEACHER 的 `notification:view`）；催办仍要 task:manage。"""
    teacher = set(ROLE_PERMISSIONS["TEACHER"])
    assert "task:manage" not in teacher
    # 2026-10-03（Phase 32）：教师拿到唯一一个通知码，且只发给教师本人
    assert "notification:view" in teacher
    codes = [code for code in ALL_PERMISSION_CODES if code.startswith("notification:")]
    assert codes == ["notification:view"]
    for role, perms in ROLE_PERMISSIONS.items():
        # SUPER_ADMIN 恒等于 ALL_PERMISSION_CODES，不参与「仅教师」判定
        if role in {"TEACHER", "SUPER_ADMIN"}:
            continue
        assert "notification:view" not in set(perms), f"{role} 不应持有 notification:view"
