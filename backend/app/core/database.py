"""异步数据库引擎与会话管理。

会话生命周期由依赖注入控制：请求成功提交，异常回滚；Repository 不自行提交跨领域事务。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.base import Base

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """惰性创建引擎，测试可先调用 init_engine 覆盖 URL。"""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.DATABASE_URL,
            echo=settings.DB_ECHO,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_pre_ping=True,
        )
    return _engine


def init_engine(url: str | None = None, echo: bool = False) -> AsyncEngine:
    """显式初始化引擎，用于测试或自定义 URL。"""
    global _engine, _session_factory
    settings = get_settings()
    _engine = create_async_engine(
        url or settings.DATABASE_URL,
        echo=echo or settings.DB_ECHO,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_pre_ping=True,
    )
    _session_factory = None
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(), expire_on_commit=False, autoflush=False
        )
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每个请求一个会话，结束时按结果提交或回滚。"""
    session = get_session_factory()()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


def reset_engine() -> None:
    """丢弃当前引擎/会话工厂引用（**不关闭**连接）。

    仅用于 Celery fork 后的子进程：父进程的连接池属于父进程的事件循环，
    子进程必须重新建池，否则会出现 “attached to a different loop”。
    """
    global _engine, _session_factory
    _engine = None
    _session_factory = None


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


async def check_database() -> tuple[bool, str | None]:
    """就绪检查：执行 SELECT 1，失败时返回原因但不泄露凭据。"""
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:  # noqa: BLE001 - 健康检查需要捕获全部异常
        logger.warning("database_unavailable", extra={"error": type(exc).__name__})
        return False, type(exc).__name__


def metadata() -> Any:
    """供 Alembic 使用的元数据对象。"""
    return Base.metadata
