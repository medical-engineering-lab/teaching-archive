"""站内通知模型（Phase 16.6 提醒/催办）。

`sys_notification` 是**个人资源表**：每行只属于一个接收人。读/标记已读一律由服务层强制
`user_id = 当前用户`，因此**不设权限码**（与 `/auth/me` 同类）。

幂等：`(user_id, dedup_key)` 部分唯一索引 + 写入时 `ON CONFLICT DO NOTHING`，
保证每日扫描重复执行、事件重复触发都不会产生重复通知。

不可变：通知只允许 `is_read`/`read_at` 变化，正文不可修改、不可由客户端创建。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import NotificationLevel


class Notification(Base):
    """站内通知。"""

    __tablename__ = "sys_notification"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    level: Mapped[str] = mapped_column(
        String(10), nullable=False, default=str(NotificationLevel.INFO)
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    ref_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ref_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # 幂等键：同接收人 + 同键只保留一条；为空表示不做去重
    dedup_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (
        # ⚠️ 这条字面量必须与 `NotificationType` **逐一对应** ——
        # 少一个值 = 代码发得出、DB 写不进（`CheckViolationError` → 整个事务回滚）。
        # 2026-10-16 线上实测：Phase 72 新增的 `maintenance_auto_submitted` 漏在这里，
        # 于是「到期自动归档」一旦命中就必然抛异常（守卫见
        # `tests/test_notifications.py::test_type_constraint_matches_enum`）。
        CheckConstraint(
            "type IN ('item_due','item_overdue','item_rejected','review_pending',"
            "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned',"
            "'maintenance_auto_submitted','project_dispatched')",
            name="ck_notification_type",
        ),
        CheckConstraint(
            "level IN ('INFO','WARNING','DANGER')", name="ck_notification_level"
        ),
        # 幂等：同一接收人 + 同一幂等键只允许一条
        Index(
            "uq_notification_dedup",
            "user_id",
            "dedup_key",
            unique=True,
            postgresql_where="dedup_key IS NOT NULL",
        ),
        # 未读数与「未读优先」列表
        Index("ix_notification_user_read_time", "user_id", "is_read", "created_at"),
        # 个人通知分页
        Index("ix_notification_user_time", "user_id", "created_at"),
        # 保留期清理
        Index("ix_notification_created", "created_at"),
    )
