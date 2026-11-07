"""Phase 153：Worker 日志字段不得撞 LogRecord 保留键。

背景（生产）：`send_task_reminders` 用 `extra=dict(report)`，而报告里带 `created` ——
`logging.Logger.makeRecord` 遇到保留键直接抛
`KeyError: "Attempt to overwrite 'created' in LogRecord"`，每日提醒任务因此整条失败。
"""

from __future__ import annotations

import inspect
import logging

from app.workers import tasks

# LogRecord 自带的字段（`makeRecord` 里 `extra` 与它撞名就抛 KeyError）。
RESERVED = frozenset(
    logging.LogRecord("x", logging.INFO, __file__, 1, "m", (), None).__dict__
)


def _assert_make_record_accepts(extra: dict[str, int]) -> logging.LogRecord:
    record = logging.getLogger("phase153").makeRecord(
        "phase153",
        logging.INFO,
        __file__,
        1,
        "phase153",
        (),
        None,
        func=None,
        extra=extra,
    )
    assert not (set(extra) & RESERVED), f"仍撞保留键：{sorted(set(extra) & RESERVED)}"
    return record


def test_reminders_log_extra_avoids_reserved_created() -> None:
    extra = tasks._reminders_log_extra(
        {"scanned": 2, "created": 1, "skipped": 3, "purged": 4}
    )
    assert extra == {
        "scanned_count": 2,
        "created_count": 1,
        "skipped_count": 3,
        "purged_count": 4,
    }
    record = _assert_make_record_accepts(extra)
    # 修复前这里会 KeyError —— 正是生产上的
    # `Attempt to overwrite 'created' in LogRecord`
    assert record.created_count == 1  # type: ignore[attr-defined]
    assert record.purged_count == 4  # type: ignore[attr-defined]


def test_auto_archive_log_extra_avoids_reserved_keys() -> None:
    extra = tasks._auto_archive_log_extra(
        {"checked": 5, "created_or_linked": 2, "auto_submitted": 2, "failed": 1}
    )
    assert extra == {
        "checked_count": 5,
        "created_or_linked_count": 2,
        "auto_submitted_count": 2,
        "failed_count": 1,
    }
    _assert_make_record_accepts(extra)


def test_send_task_reminders_uses_safe_extra() -> None:
    src = inspect.getsource(tasks.send_task_reminders)
    assert "extra=_reminders_log_extra(report)" in src
    assert "extra=dict(report)" not in src


def test_no_worker_task_passes_raw_report_as_extra() -> None:
    """守死这一类：任何 `logger.*(..., extra=dict(x))` 都不允许（报告随时可能加保留键）。"""
    src = inspect.getsource(tasks)
    assert "extra=dict(" not in src
