"""系统配置 schema（Phase 15 收尾，api.md §2.14）。"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, Field


class SystemConfigRead(BaseModel):
    """配置项：生效值 + 默认值 + 覆盖标记。"""

    config_key: str
    value: Any
    default_value: Any
    value_type: str
    config_group: str
    description: str | None = None
    is_public: bool = False
    overridden: bool = False
    updated_at: dt.datetime | None = None


class ConfigUpdateItem(BaseModel):
    """单项配置更新。"""

    config_key: str = Field(max_length=100)
    value: Any


class ConfigBatchUpdate(BaseModel):
    """事务批量更新（全部成功才提交）。"""

    items: list[ConfigUpdateItem] = Field(min_length=1, max_length=50)


class ConfigUpdateResult(BaseModel):
    """更新结果摘要。"""

    updated: list[str]
    count: int
