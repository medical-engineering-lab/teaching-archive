"""同步 → 异步桥接（Celery Worker 专用）。

**背景（2026-10-01 修复）**：Worker 里每个 Celery 任务都用 `asyncio.run()` 执行协程，
而 `asyncio.run()` 每次都会新建并关闭一个事件循环；全局异步引擎（asyncpg）的连接池
会把连接绑定到**创建它的那个循环**。于是第一个任务之后，复用连接就会报：

    RuntimeError: got Future attached to a different loop
    RuntimeError: Event loop is closed

现场表现：Office 文件转换永远停在 `pending`，审核人点「查看原件」只能看到
「PDF 转换尚未完成」，转换兜底任务每分钟报错一次。

修复：Worker 进程内**复用一个长期事件循环**（每个 fork 子进程各一个），
让连接池始终只与同一个循环打交道；fork 之后额外丢弃父进程可能已建好的引擎引用，
避免子进程复用父进程循环里的连接。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from typing import Any, TypeVar

T = TypeVar("T")

_loop: asyncio.AbstractEventLoop | None = None
_pid: int | None = None


def _reset_engine_for_process() -> None:
    """fork 后调用：丢弃当前引擎引用（不尝试跨循环关闭连接）。"""
    from app.core.database import reset_engine

    reset_engine()


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """在当前进程的常驻事件循环里执行协程（替代 `asyncio.run`）。"""
    global _loop, _pid
    pid = os.getpid()
    if _pid != pid:
        # 新进程（或首次调用）：上一轮的循环/引擎可能在父进程里建过，必须丢弃
        _pid = pid
        if _loop is not None and not _loop.is_closed():
            _loop.close()
        _loop = None
        _reset_engine_for_process()
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
    return _loop.run_until_complete(coro)


__all__ = ["run_sync"]
