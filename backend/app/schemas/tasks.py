"""年度任务请求与响应模型。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import TaskItemStatus, TaskStatus
from app.schemas.archives import ArchiveRead


class TaskRead(BaseModel):
    """任务汇总视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    year: int
    # 学期：0=全学年，1=第一学期，2=第二学期；term_name 为服务端下发的展示名
    term: int = 0
    term_name: str = "全学年"
    category_id: int
    category_name: str | None = None
    # 阶段六 6.2：任务绑定的主题（过渡期可空，随迁移回填）
    topic_id: int | None = None
    topic_name: str | None = None
    # 2026-09-30：任务类型 ANNUAL（年度任务）/ ADHOC（临时任务）
    kind: str = "ANNUAL"
    # 6.6 绑表下发
    bind_mode: str = "NONE"
    allow_extra: bool = True
    requirement: str | None = None
    college_id: int
    college_name: str | None = None
    department_id: int
    department_name: str | None = None
    # 计数口径（Phase 16.4）：completed = 审核通过（完成率分子）；
    # reviewing = 待审核；rejected = 已退回；overdue = 逾期未提交；
    # pending = 待提交；submitted = 已提交过（reviewing + completed）。
    required_count: int
    submitted_count: int
    completed_count: int = 0
    reviewing_count: int = 0
    rejected_count: int = 0
    overdue_count: int = 0
    pending_count: int
    completion_rate: float
    deadline: dt.date | None = None
    status: TaskStatus


class TaskUpdate(BaseModel):
    """编辑任务汇总属性；统计值不在其中。"""

    deadline: dt.date | None = None
    status: TaskStatus | None = None


class TaskItemRead(BaseModel):
    """任务项视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    item_no: int
    title: str
    responsible_user_id: int
    responsible_name: str | None = None
    responsible_role: str | None = None
    assigned_by: int | None = None
    assigned_by_name: str | None = None
    assigned_by_role: str | None = None
    bind_mode: str = "NONE"
    status: TaskItemStatus
    deadline: dt.date | None = None
    submitted_at: dt.datetime | None = None
    archive_count: int = 0
    remark: str | None = None
    # 审核闭环（Phase 16.4）
    reviewed_by: int | None = None
    reviewer_name: str | None = None
    reviewer_role: str | None = None
    # 2026-10-01：该任务项实际已填写的表格（表号 表名×份数），替代原「绑表」标签展示
    filled_forms: list[str] = Field(default_factory=list)
    reviewed_at: dt.datetime | None = None
    reject_reason: str | None = None


class TaskReviewRequest(BaseModel):
    """审核任务项：受理 / 通过 / 退回。

    `start` 受理（submitted → reviewing）、`approve` 通过（→ completed）、
    `reject` 退回（→ rejected，**必须**填写退回原因）。
    """

    action: Literal["start", "approve", "reject"]
    reject_reason: str | None = Field(default=None, max_length=2000, description="退回原因")

    @model_validator(mode="after")
    def _require_reason_on_reject(self) -> TaskReviewRequest:
        if self.action == "reject" and not (self.reject_reason or "").strip():
            raise ValueError("退回必须填写退回原因")
        if self.reject_reason is not None:
            self.reject_reason = self.reject_reason.strip() or None
        return self


class TaskItemCreate(BaseModel):
    """新增任务项并指定负责人。"""

    title: str = Field(min_length=1, max_length=200)
    responsible_user_id: int = Field(ge=1)
    deadline: dt.date | None = None
    remark: str | None = Field(default=None, max_length=2000)


class TaskItemUpdate(BaseModel):
    """编辑任务项；`waived` 用于豁免/取消豁免。"""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    responsible_user_id: int | None = Field(default=None, ge=1)
    deadline: dt.date | None = None
    waived: bool | None = None
    remark: str | None = Field(default=None, max_length=2000)


class AssignTarget(BaseModel):
    """一组任务项改派到同一负责人。"""

    item_ids: list[int] = Field(min_length=1)
    responsible_user_id: int = Field(ge=1)


class AssignRequest(BaseModel):
    """批量分配/改派任务项负责人。"""

    year: int = Field(ge=2000, le=2100)
    college_id: int | None = Field(default=None, ge=1)
    department_ids: list[int] = Field(default_factory=list)
    category_ids: list[int] = Field(default_factory=list)
    assignments: list[AssignTarget] = Field(min_length=1)
    mode: Literal["append", "replace"] = "append"


class AssignResult(BaseModel):
    """改派结果。"""

    updated: int
    skipped: int
    conflicts: int


class MyTasksResult(BaseModel):
    """当前用户任务与待办。"""

    tasks: list[TaskRead] = Field(default_factory=list)
    items: list[TaskItemRead] = Field(default_factory=list)
    # 我发布的任务项（按 assigned_by 过滤）
    published_items: list[TaskItemRead] = Field(default_factory=list)
    published_tasks: list[TaskRead] = Field(default_factory=list)
    # Phase 23 A3：待我审核（submitted/reviewing 且非本人负责）
    # 2026-10-01：只要在「审核授权」里被点名即可见（与职务/权限码无关）
    review_items: list[TaskItemRead] = Field(default_factory=list)
    # 当前用户是否为审核人（存在生效审核授权）——前端据此显示审核入口
    is_reviewer: bool = False
    # 档案审核池：复用既有 ARCHIVE 审核授权，不新增审核对象类型。
    review_archives: list[ArchiveRead] = Field(default_factory=list)






class PublishRequest(BaseModel):
    """发布任务（8.5 向导，阶段六 6.5）：按主题 × 组织建任务，按成员生成任务项。"""

    year: int = Field(ge=2000, le=2100)
    term: int = Field(default=0, ge=0, le=2, description="学期：0 全学年 / 1 / 2")
    topic_ids: list[int] = Field(min_length=1, description="主题（栏目树顶层节点）")
    member_ids: list[int] = Field(min_length=1, description="指派成员（去重由服务端兜底）")
    deadline: dt.date | None = None
    name: str | None = Field(default=None, max_length=100, description="任务名称；缺省按 学年-主题-组织 生成")
    # 6.6 绑表下发（8.12）
    # 2026-09-30：年度任务（默认）/ 临时任务
    task_kind: Literal["ANNUAL", "ADHOC"] = "ANNUAL"
    bind_mode: Literal["NONE", "SPECIFIED"] = "NONE"
    allow_extra: bool = True
    # 已存在同主题任务项时是否继续追加新任务项（默认幂等跳过）
    force_add: bool = False
    requirement: str | None = Field(default=None, max_length=2000, description="任务要求（发布人填写）")
    required_forms: list[RequiredFormItem] = Field(default_factory=list)


class PublishResult(BaseModel):
    """发布结果。"""

    created_tasks: int
    created_items: int
    skipped_members: int
    task_ids: list[int] = Field(default_factory=list)
    # 8.12 验收反馈：跳过原因逐人明细（越权/无组织），否则前端只能干瞪眼
    skipped_details: list[dict[str, Any]] = Field(default_factory=list)


class RequiredFormItem(BaseModel):
    """发布/替换时的清单项。"""

    form_id: int = Field(ge=1)
    copies: int = Field(default=1, ge=1)
    sort: int = Field(default=0)


class RequiredFormRead(BaseModel):
    """执行人视角的清单项（done = 非空实例份数 >= copies；8.12 增补）。"""

    form_id: int
    form_no: str
    form_name: str
    copies: int
    sort: int
    done: bool
    done_count: int = 0


class RequiredFormsUpdate(BaseModel):
    """整体替换应提交清单（管理动作；已有实例的项不可删）。"""

    items: list[RequiredFormItem] = Field(default_factory=list)


class ChecklistPresetForm(BaseModel):
    """清单预设内的一张表。"""

    form_id: int
    copies: int
    form_no: str
    form_name: str


class ChecklistPresetRead(BaseModel):
    """清单预设（8.12 增补：历史绑表清单按指纹聚合）。"""

    fingerprint: str
    forms: list[ChecklistPresetForm]
    usage_count: int
    last_used_at: str | None = None
    topic_id: int | None = None


class AnnualTaskPresetFormInput(BaseModel):
    form_id: int = Field(ge=1)
    copies: int = Field(default=1, ge=1, le=9)


class AnnualTaskPresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    topic_id: int = Field(ge=1)
    forms: list[AnnualTaskPresetFormInput] = Field(min_length=1)


class AnnualTaskPresetUpdate(AnnualTaskPresetCreate):
    pass


class AnnualTaskPresetFormRead(AnnualTaskPresetFormInput):
    form_no: str
    form_name: str


class AnnualTaskPresetRead(BaseModel):
    id: int
    name: str
    topic_id: int
    topic_name: str | None = None
    owner_id: int
    forms: list[AnnualTaskPresetFormRead] = Field(default_factory=list)
    created_at: dt.datetime
    updated_at: dt.datetime

