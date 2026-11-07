"""ORM 基类与通用列约定。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, SmallInteger, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """所有模型继承该基类，Alembic 通过 base.metadata 生成迁移。"""

    type_annotation_map = {datetime: DateTime(timezone=True)}


class TimestampMixin:
    """创建与更新时间，数据库端按 UTC 生成。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SoftDeleteMixin:
    """软删除字段：默认只查询 deleted_at IS NULL 的数据。"""

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StatusMixin:
    """启用状态：1 启用，0 禁用。"""

    status: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)


class SortOrderMixin:
    """同层排序字段。"""

    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
