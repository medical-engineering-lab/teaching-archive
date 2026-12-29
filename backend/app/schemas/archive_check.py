"""档案检查打分的请求 / 响应契约（Phase 346）。

四档评价固定为 A / B / C / D，中文名见 `app.models.archive_check.CHECK_LEVEL_LABELS`
（A 完整规范 / B 较完整 / C 不完整 / D 无）。Phase 347 起**不再有分数字段**（用户口径）。
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

CheckLevel = Literal["A", "B", "C", "D"]


class ArchiveCheckScoreUpsert(BaseModel):
    """提交 / 修改一次检查结论（同档案重评即覆盖）。"""

    level: CheckLevel = Field(description="A 完整规范 / B 较完整 / C 不完整 / D 无")
    comment: str | None = Field(default=None, max_length=2000, description="检查意见")


class ArchiveCheckScoreRead(BaseModel):
    """一条检查结论（含档案快照字段，前端列表直接渲染）。"""

    id: int
    archive_id: int
    level: str
    level_label: str
    comment: str | None = None
    inspector_id: int
    inspector_name: str | None = None
    archive_year: int
    college_id: int
    department_id: int
    scope_kind: str
    checked_at: dt.datetime


class CheckLevelCount(BaseModel):
    """一个维度的四档分布。`unchecked` = 该维度下尚未评的档案数。"""

    total: int = 0
    checked: int = 0
    unchecked: int = 0
    A: int = 0
    B: int = 0
    C: int = 0
    D: int = 0
    #: A 档占比（0-100，保留一位小数）—— 统计页"合格率"直接用它
    a_rate: float = 0.0


class DepartmentCheckRow(CheckLevelCount):
    """按教研室 / 院系分组的分布行。"""

    department_id: int
    department_name: str
    #: college = 院系档案 / department = 教研室档案
    scope_kind: str


class ArchiveCheckStatistics(BaseModel):
    """检查统计总表（Phase 346）：总览 + 按归属 + 按档案类型。"""

    year: int | None = None
    overall: CheckLevelCount
    by_scope: list[CheckLevelCount] = Field(default_factory=list)
    by_department: list[DepartmentCheckRow] = Field(default_factory=list)
