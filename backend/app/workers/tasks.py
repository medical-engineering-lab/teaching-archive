"""Celery 任务：文档转换与周期维护。

Worker 只做「调度 + 调用 Service」，业务规则全部在 Service 层：

- `convert_document`：单文件转换（幂等，失败保留原文件）。
- `dispatch_pending_conversions`：兜底投递 —— 上传时投递失败或 Redis 短暂不可用不会丢转换。
- `reclaim_stale_processing`：回收超出租约的 `processing`（Worker 被杀/崩溃）。
- `cleanup_orphans`：复用 Phase 9 的孤儿对象与临时残留清理。
- `send_task_reminders`：Phase 16.6 每日提醒/催办扫描（临近截止/逾期 → 站内通知），
  顺带按 `notify.retention_days` 清理已读超期通知。

失败重试由 `conversion_service` 的 `next_retry_at` + 周期投递实现，不使用 Celery 的 retry 语义，
因此 Worker 重启后仍可恢复，也不会因 broker 抖动堆积重试任务。
"""

from __future__ import annotations

import datetime as dt
import socket

from app.core.celery_app import (
    QUEUE_CLEANUP,
    TASK_AUTO_ARCHIVE,
    TASK_CLEANUP,
    TASK_CONVERT,
    TASK_DISPATCH,
    TASK_RECLAIM,
    TASK_REMINDERS,
    celery_app,
)
from app.core.async_utils import run_sync
from app.core.logging import get_logger
from app.services import (
    conversion_service,
    maintenance_chain_service,
    maintenance_service,
    notification_service,
)

logger = get_logger(__name__)


def _worker_name() -> str:
    return f"celery@{socket.gethostname()}"


async def _dispatch_pending_async(*, limit: int = 200) -> dict[str, int]:
    from app.core.database import get_session_factory

    factory = get_session_factory()
    now = dt.datetime.now(tz=dt.UTC)
    async with factory() as session:
        config = await conversion_service.load_conversion_config(session)
        max_retries = int(config.get(conversion_service.CONFIG_MAX_RETRIES) or 3)
        candidates = await conversion_service.dispatch_pending(
            session, max_retries=max_retries, limit=limit, now=now
        )
        await session.commit()

    sent = 0
    for file_id, extension in candidates:
        if await conversion_service.enqueue_conversion(file_id, extension=extension):
            sent += 1
    return {"candidates": len(candidates), "sent": sent}


async def _reclaim_async(*, limit: int = 200) -> dict[str, int]:
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        config = await conversion_service.load_conversion_config(session)
        reclaim_seconds = int(config.get(conversion_service.CONFIG_RECLAIM_SECONDS) or 900)
        reclaimed = await conversion_service.reclaim_stale_processing(
            session, reclaim_seconds=reclaim_seconds, limit=limit
        )
        await session.commit()
    return {"reclaimed": reclaimed}


async def _cleanup_async(*, execute: bool = True) -> dict[str, object]:
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        report = await maintenance_service.scan_orphans(session, execute=execute)
        await session.commit()
    return report.as_dict()


async def _reminders_async() -> dict[str, int]:
    """每日提醒扫描 + 已读通知保留期清理（幂等，可重复执行）。"""
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        report = await notification_service.run_daily(session)
        await session.commit()
    return report


@celery_app.task(name=TASK_CONVERT, bind=True)
def convert_document(self, file_id: int) -> dict[str, object]:  # noqa: ANN001, ARG001
    """转换单个文件；结果只用于观测，真实状态在数据库。"""
    result = conversion_service.run_conversion_sync(file_id, worker=_worker_name())
    logger.info(
        "convert_document_finished",
        extra={
            "file_id": file_id,
            "status": result.status,
            "attempt": result.attempt,
            "retryable": result.retryable,
        },
    )
    return {
        "file_id": result.file_id,
        "status": result.status,
        "attempt": result.attempt,
        "retryable": result.retryable,
        "pdf_file_id": result.pdf_file_id,
    }


@celery_app.task(name=TASK_DISPATCH)
def dispatch_pending_conversions(limit: int = 200) -> dict[str, int]:
    return run_sync(_dispatch_pending_async(limit=limit))


@celery_app.task(name=TASK_RECLAIM)
def reclaim_stale_processing(limit: int = 200) -> dict[str, int]:
    return run_sync(_reclaim_async(limit=limit))


@celery_app.task(name=TASK_CLEANUP)
def cleanup_orphans(execute: bool = True) -> dict[str, object]:
    return run_sync(_cleanup_async(execute=execute))


def _reminders_log_extra(report: dict[str, int]) -> dict[str, int]:
    """把通知扫描报告转成安全日志字段（避开 LogRecord 保留键 `created`）。"""
    return {
        "scanned_count": int(report.get("scanned", 0)),
        "created_count": int(report.get("created", 0)),
        "skipped_count": int(report.get("skipped", 0)),
        "purged_count": int(report.get("purged", 0)),
    }


@celery_app.task(name=TASK_REMINDERS)
def send_task_reminders() -> dict[str, int]:
    """每日提醒/催办扫描（Phase 16.6）：临近截止与逾期任务项 → 站内通知。"""
    report = run_sync(_reminders_async())
    logger.info("task_reminders_finished", extra=_reminders_log_extra(report))
    return report


async def _auto_archive_async() -> dict[str, int]:
    """Phase 37：维护档案到期自动归档（幂等，只处理维护档案）。"""
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        report = await maintenance_chain_service.auto_archive_due(session)
        await session.commit()
    return report


def _auto_archive_log_extra(report: dict[str, int]) -> dict[str, int]:
    """同上：自动归档报告也用安全字段，避免将来新增 `created` 之类保留键再炸。"""
    return {
        "checked_count": int(report.get("checked", 0)),
        "created_or_linked_count": int(report.get("created_or_linked", 0)),
        "auto_submitted_count": int(report.get("auto_submitted", 0)),
        "failed_count": int(report.get("failed", 0)),
    }


@celery_app.task(name=TASK_AUTO_ARCHIVE)
def auto_archive_due_maintenance() -> dict[str, int]:
    """维护档案到期自动归档（Phase 37 §2.2）：到截止时间的维护档案 → 已归档。"""
    report = run_sync(_auto_archive_async())
    logger.info("maintenance_auto_archive_finished", extra=_auto_archive_log_extra(report))
    return report


__all__ = [
    "QUEUE_CLEANUP",
    "auto_archive_due_maintenance",
    "cleanup_orphans",
    "convert_document",
    "dispatch_pending_conversions",
    "reclaim_stale_processing",
    "send_task_reminders",
]
