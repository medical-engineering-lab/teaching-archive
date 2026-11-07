"""站内通知请求与响应模型（Phase 16.6 提醒/催办）。"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import NotificationLevel, NotificationType


class NotificationRead(BaseModel):
    """通知视图。`user_id` 不下发——调用者只会拿到本人的记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    type: NotificationType
    level: NotificationLevel
    title: str
    message: str
    ref_type: str | None = None
    ref_id: int | None = None
    is_read: bool
    read_at: dt.datetime | None = None
    created_at: dt.datetime


class UnreadCount(BaseModel):
    """未读数：总数 + 按类型分布（用于角标与分类入口）。"""

    unread: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)


class ManualRemindRequest(BaseModel):
    """管理员手动催办：对指定任务项提醒其负责人。

    同一任务项同一天重复催办不会产生第二条通知（幂等键含日期）。
    """

    item_ids: list[int] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=200, description="附加说明，会拼进通知正文")


class ManualRemindResult(BaseModel):
    """手动催办结果。"""

    created: int = 0
    skipped: int = 0


class MarkAllReadResult(BaseModel):
    """全部标记已读结果。"""

    updated: int = 0
