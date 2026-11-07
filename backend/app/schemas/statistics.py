"""统计与 Dashboard schema（Phase 12）。

口径（`docs/statistics.md` §2）：
- 档案数量按档案记录数计（未删除且非 `void`），完成率按任务项数计，两者分离；
- `required` = 有效任务项数（排除 `waived/cancelled`）；`submitted` = 已关联有效档案的任务项数；
  二者均来自重算领域写入的持久化状态，统计不重复判定；
- `completion_rate = completed / required`，required 为 0 记 0%（Phase 23 B2）。
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field


class OverviewStats(BaseModel):
    """核心指标卡。"""

    year: int | None = None
    total_archives: int = 0
    year_archives: int = 0
    required_count: int = 0
    submitted_count: int = 0
    completed_count: int = 0
    reviewing_count: int = 0
    rejected_count: int = 0
    pending_count: int = 0
    overdue_count: int = 0
    completion_rate: float = 0.0
    conversion_success_rate: float | None = None
    generated_at: dt.datetime


class DimensionStatRow(BaseModel):
    """单维度统计行。"""

    key_id: int | None = None
    name: str | None = None
    archive_count: int = 0
    required_count: int = 0
    submitted_count: int = 0
    completed_count: int = 0
    reviewing_count: int = 0
    rejected_count: int = 0
    pending_count: int = 0
    overdue_count: int = 0
    completion_rate: float = 0.0


class DimensionStats(BaseModel):
    """维度统计结果（colleges/departments/categories/completion 通用）。"""

    dimension: str
    year: int | None = None
    rows: list[DimensionStatRow] = Field(default_factory=list)
    total_archives: int = 0
    generated_at: dt.datetime


class TrendPoint(BaseModel):
    """年度趋势点。"""

    year: int
    label: str | None = None
    archive_count: int = 0
    required_count: int = 0
    submitted_count: int = 0
    completed_count: int = 0
    pending_count: int = 0
    completion_rate: float = 0.0


class TrendSeries(BaseModel):
    """年度趋势序列。"""

    points: list[TrendPoint] = Field(default_factory=list)
    generated_at: dt.datetime


class FileTypeSlice(BaseModel):
    """文件类型分布切片（仅当前有效版本）。"""

    file_type: str
    count: int = 0


class FileTypeStats(BaseModel):
    """文件类型分布与转换成功率。"""

    slices: list[FileTypeSlice] = Field(default_factory=list)
    total: int = 0
    conversion_success_rate: float | None = None
    generated_at: dt.datetime


class MissingItemRow(BaseModel):
    """缺失档案明细行。

    2026-10-05：口径改为**维护项粒度**（`maintenance_item` 的 pending/draft），
    `task_id` 保留字段但为 `None`（维护链路口径没有任务项）。
    """

    item_id: int
    task_id: int | None = None
    title: str
    responsible_user_id: int
    responsible_name: str | None = None
    responsible_role: str | None = None
    college_id: int
    college_name: str | None = None
    department_id: int
    department_name: str | None = None
    category_id: int
    category_name: str | None = None
    year: int
    deadline: dt.date | None = None
    overdue_days: int = 0
    status: str


class MissingReport(BaseModel):
    """缺失明细结果。"""

    year: int | None = None
    rows: list[MissingItemRow] = Field(default_factory=list)
    total: int = 0
    generated_at: dt.datetime


class DashboardSummary(BaseModel):
    """Dashboard 指标卡。教师不返回组织/人员数量（None）。"""

    total_archives: int = 0
    year_archives: int = 0
    # Phase 31：撤 pending_archives —— 与 pending_count 重复，且是任务项口径不是档案口径。
    # 「未归档档案」改为派生查询（draft+submitted+rejected），不再占独立统计位。
    # 任务项口径（Phase 16.4）：完成率分子为 completed（审核通过）
    required_count: int = 0
    submitted_count: int = 0
    completed_count: int = 0
    reviewing_count: int = 0
    rejected_count: int = 0
    pending_count: int = 0
    overdue_count: int = 0
    completion_rate: float = 0.0
    year: int | None = None
    college_count: int | None = None
    department_count: int | None = None
    user_count: int | None = None
    generated_at: dt.datetime


class DashboardTodo(BaseModel):
    """待办事项。"""

    type: str  # item_due | item_overdue | task_pending | conversion_failed | archive_no_version
    message: str
    ref_type: str | None = None
    ref_id: int | None = None
    deadline: dt.date | None = None


class DashboardTodos(BaseModel):
    """待办列表。"""

    items: list[DashboardTodo] = Field(default_factory=list)
    generated_at: dt.datetime


class ActivityRow(BaseModel):
    """最近活动行。"""

    id: int
    username: str
    module: str
    operation_type: str
    target_name: str | None = None
    result: str
    created_at: dt.datetime


class RecentActivity(BaseModel):
    """最近活动摘要。"""

    rows: list[ActivityRow] = Field(default_factory=list)
    scope: str  # all | self
    generated_at: dt.datetime


# --------------------------------------------------------------------------- #
# 工作台聚合（Phase 16.7）
# --------------------------------------------------------------------------- #
class WorkbenchTaskItem(BaseModel):
    """待办 / 最近提交 / 最近退回共用行。

    `task_id` 仅遗留任务项链路（最近提交 / 最近退回）有值；「我的待办」改读维护项后为 `None`。
    """

    item_id: int
    task_id: int | None = None
    title: str
    status: str
    year: int
    deadline: dt.date | None = None
    category_name: str | None = None
    responsible_user_id: int | None = None
    submitted_at: dt.datetime | None = None
    reviewed_at: dt.datetime | None = None
    reject_reason: str | None = None


class WorkbenchArchiveRow(BaseModel):
    """最近上传的档案行。"""

    archive_id: int
    name: str
    archive_no: str
    status: str
    year: int
    category_name: str | None = None
    created_at: dt.datetime | None = None


class WorkbenchNotificationRow(BaseModel):
    """最新通知行（未读优先）。"""

    id: int
    type: str
    level: str
    title: str
    message: str
    is_read: bool
    created_at: dt.datetime


class Workbench(BaseModel):
    """首页工作台聚合：一次请求取全首页数据。"""

    metrics: DashboardSummary
    # 即将到期：deadline ∈ [today, today+7] 且未提交；与 metrics.overdue_count 不重叠
    due_soon_count: int = 0
    my_items: list[WorkbenchTaskItem] = Field(default_factory=list)
    recent_submissions: list[WorkbenchTaskItem] = Field(default_factory=list)
    recent_rejections: list[WorkbenchTaskItem] = Field(default_factory=list)
    recent_uploads: list[WorkbenchArchiveRow] = Field(default_factory=list)
    notifications: list[WorkbenchNotificationRow] = Field(default_factory=list)
    generated_at: dt.datetime
