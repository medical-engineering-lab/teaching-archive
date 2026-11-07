"""Celery 应用：Redis broker、队列划分、超时与 beat 排程。

职责边界：本模块只负责**任务注册与调度配置**；任务实现放在 `app/workers/tasks.py`，
业务规则放在 Service 层。Worker 不得绕过 Service 直接写统计值（项目约定）。

队列划分（与 `docs/pdf.md` §4 一致）：

- `document.default`：普通文档转换
- `document.office`：LibreOffice 转换
- `document.image`：图片转 PDF
- `document.cleanup`：周期清理与兜底调度

API 进程通过 `conversion_service.enqueue_conversion` 惰性导入本模块，
因此 `app/main.py` 不引入 Celery，也不在启动时连接 broker。
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

QUEUE_DEFAULT = "document.default"
QUEUE_OFFICE = "document.office"
QUEUE_IMAGE = "document.image"
QUEUE_CLEANUP = "document.cleanup"

TASK_CONVERT = "app.workers.tasks.convert_document"
TASK_DISPATCH = "app.workers.tasks.dispatch_pending_conversions"
TASK_RECLAIM = "app.workers.tasks.reclaim_stale_processing"
TASK_CLEANUP = "app.workers.tasks.cleanup_orphans"
TASK_REMINDERS = "app.workers.tasks.send_task_reminders"
# Phase 37：维护档案到期自动归档（每日，业务时区）
TASK_AUTO_ARCHIVE = "app.workers.tasks.auto_archive_due_maintenance"

# 周期任务执行间隔（秒）
DISPATCH_INTERVAL_SECONDS = 60.0
RECLAIM_INTERVAL_SECONDS = 300.0

# 每日提醒时间（业务时区，见 settings.BUSINESS_TIMEZONE）
REMINDER_HOUR = 8
REMINDER_MINUTE = 0

# Phase 37：维护档案到期自动归档时间（凌晨低峰，业务时区）
AUTO_ARCHIVE_HOUR = 0
AUTO_ARCHIVE_MINUTE = 30


def create_celery_app() -> Celery:
    settings = get_settings()
    # P0 修复：显式 include 任务模块。
    # 任务用 `@celery_app.task` 定义在 app/workers/tasks.py，而 `-A app.core.celery_app`
    # 只会导入本模块——不 include 的话装饰器永不执行，worker 注册表为空
    # （`celery inspect registered` → empty），beat 派发的转换任务无人消费，
    # 文件永远停在 pending。此前的错误表现：Office 文件转不出 PDF、预览不可用。
    app = Celery(
        "tams",
        broker=settings.REDIS_URL,
        backend=None,
        include=["app.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone=settings.BUSINESS_TIMEZONE,
        enable_utc=True,
        # 与幂等任务配合：确认后才从队列删除，Worker 被杀则消息重回队列
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_default_queue=QUEUE_DEFAULT,
        task_soft_time_limit=settings.CONVERSION_TIMEOUT,
        task_time_limit=settings.CONVERSION_TIMEOUT + 60,
        task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
        task_eager_propagates=False,
        broker_connection_retry_on_startup=True,
        task_routes={
            TASK_DISPATCH: {"queue": QUEUE_CLEANUP},
            TASK_RECLAIM: {"queue": QUEUE_CLEANUP},
            TASK_CLEANUP: {"queue": QUEUE_CLEANUP},
            TASK_REMINDERS: {"queue": QUEUE_CLEANUP},
            TASK_AUTO_ARCHIVE: {"queue": QUEUE_CLEANUP},
        },
        beat_schedule={
            "dispatch-pending-conversions": {
                "task": TASK_DISPATCH,
                "schedule": DISPATCH_INTERVAL_SECONDS,
                "options": {"queue": QUEUE_CLEANUP},
            },
            "reclaim-stale-processing": {
                "task": TASK_RECLAIM,
                "schedule": RECLAIM_INTERVAL_SECONDS,
                "options": {"queue": QUEUE_CLEANUP},
            },
            "cleanup-orphans-nightly": {
                "task": TASK_CLEANUP,
                "schedule": crontab(hour=3, minute=30),
                "options": {"queue": QUEUE_CLEANUP},
            },
            # Phase 16.6 提醒/催办：每日按 notify.due_reminder_days 扫临近/逾期任务项
            "scan-task-reminders-daily": {
                "task": TASK_REMINDERS,
                "schedule": crontab(hour=REMINDER_HOUR, minute=REMINDER_MINUTE),
                "options": {"queue": QUEUE_CLEANUP},
            },
            # Phase 37：维护档案到期自动归档（每日 00:30 业务时区）
            "auto-archive-due-maintenance-daily": {
                "task": TASK_AUTO_ARCHIVE,
                "schedule": crontab(hour=AUTO_ARCHIVE_HOUR, minute=AUTO_ARCHIVE_MINUTE),
                "options": {"queue": QUEUE_CLEANUP},
            },
        },
    )
    return app


celery_app = create_celery_app()


def queue_for_extension(extension: str) -> str:
    """按源扩展名选择队列：Office 走 `document.office`，图片走 `document.image`。"""
    ext = extension.lower()
    if ext in {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}:
        return QUEUE_OFFICE
    if ext in {".jpg", ".jpeg", ".png", ".gif", ".txt"}:
        return QUEUE_IMAGE
    return QUEUE_DEFAULT


__all__ = [
    "QUEUE_CLEANUP",
    "QUEUE_DEFAULT",
    "QUEUE_IMAGE",
    "QUEUE_OFFICE",
    "AUTO_ARCHIVE_HOUR",
    "AUTO_ARCHIVE_MINUTE",
    "REMINDER_HOUR",
    "REMINDER_MINUTE",
    "TASK_AUTO_ARCHIVE",
    "TASK_CLEANUP",
    "TASK_CONVERT",
    "TASK_DISPATCH",
    "TASK_RECLAIM",
    "TASK_REMINDERS",
    "celery_app",
    "create_celery_app",
    "queue_for_extension",
]
