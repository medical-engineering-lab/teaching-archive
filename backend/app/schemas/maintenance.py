"""教师档案维护链路契约（Phase 24，方案见 docs/maintenance-chain.md）。

口径提醒（D4）：本模块所有读数**只服务维护进度**，不接既有任务完成率 / 考核统计。
「即将到期」是派生标记（`due_soon`），由服务层按 deadline 计算，不落库。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# --------------------------------------------------------------------------
# 表库词条
# --------------------------------------------------------------------------


class FormEntryCreate(BaseModel):
    """新建词条（Phase 30）：`form_id` 为必填——业务上词条必须挂一张真实的表。"""

    entry_code: str = Field(min_length=1, max_length=30)
    form_id: int = Field(ge=1)
    parent_entry_id: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=100)
    owner_level: str | None = Field(default=None, pattern="^(TEACHER|DEPARTMENT|COLLEGE)$")
    maintenance_mode: str | None = Field(
        default=None, pattern="^(ONLINE|ATTACHMENT|MIXED)$"
    )
    frequency_override: str | None = Field(
        default=None, pattern="^(annual|semester|on_change|first|na)$"
    )
    allow_online_fill: bool = True
    allow_attachment: bool = True
    default_required: bool = False
    default_copies: int = Field(default=1, ge=1)
    active: bool = True
    source_note: str | None = Field(default=None, max_length=1000)


class FormEntryUpdate(BaseModel):
    """更新词条（Phase 30）：`form_id` 可清空表示解除关联，此时界面显示「未关联原表」。"""

    form_id: int | None = Field(default=None, ge=1)
    parent_entry_id: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, max_length=100)
    owner_level: str | None = Field(default=None, pattern="^(TEACHER|DEPARTMENT|COLLEGE)$")
    maintenance_mode: str | None = Field(
        default=None, pattern="^(ONLINE|ATTACHMENT|MIXED)$"
    )
    frequency_override: str | None = Field(
        default=None, pattern="^(annual|semester|on_change|first|na)$"
    )
    allow_online_fill: bool | None = None
    allow_attachment: bool | None = None
    default_required: bool | None = None
    default_copies: int | None = Field(default=None, ge=1)
    active: bool | None = None
    source_note: str | None = Field(default=None, max_length=1000)


class FormEntryRead(BaseModel):
    """词条读契约（Phase 30）。

    `form_*` / `topic_*` / `parent_entry_*` 由服务层从 `archive_form` 关联拼好，
    **前端不再自行查表拼接**；未关联原表时 `form_id` 保持 None，
    由前端统一显示「未关联原表」（不允许回落 `#{id}`）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    entry_code: str
    # Phase 30：原表为新建词条的必填（业务上词条必须有表本体），老数据允许为空
    form_id: int | None = None
    parent_entry_id: int | None = None
    title: str
    owner_level: str | None = None
    maintenance_mode: str | None = None
    frequency_override: str | None = None
    allow_online_fill: bool = True
    allow_attachment: bool = True
    default_required: bool = False
    default_copies: int = 1
    active: bool = True
    source_note: str | None = None

    # ---- 由 archive_form / form_catalog_topic 关联带出 ----
    form_no: str | None = None
    form_name: str | None = None
    form_type: str | None = None
    topic_id: int | None = None
    topic_name: str | None = None
    parent_entry_code: str | None = None
    parent_entry_title: str | None = None
    """实际周期：`frequency_override` 优先，为空则沿用 `archive_form.form_frequency`。"""
    effective_frequency: str | None = None
    """原文备注 = 原表 `remark`，只读展示。"""
    form_remark: str | None = None
    """引用计数：> 0 时词条只能停用、不能删除（Phase 30 §3.6）。"""
    ref_count: dict[str, int] = Field(default_factory=dict)


# --------------------------------------------------------------------------
# 学院任务 / 教研室任务
# --------------------------------------------------------------------------


class TaskBatchCreate(BaseModel):
    batch_no: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    year: int = Field(ge=2000, le=2100)
    term: int = Field(default=0, ge=0, le=2)
    college_id: int = Field(ge=1)
    deadline: dt.date | None = None
    description: str | None = Field(default=None, max_length=2000)
    department_ids: list[int] = Field(default_factory=list)
    status: str = Field(default="draft", pattern="^(draft|pending)$")


class TaskBatchPublish(BaseModel):
    """发布学院任务：置 `published` 并按目标教研室生成 `department_task`（下发幂等）。"""

    department_ids: list[int] = Field(default_factory=list)


class TaskBatchUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    year: int | None = Field(default=None, ge=2000, le=2100)
    term: int | None = Field(default=None, ge=0, le=2)
    deadline: dt.date | None = None
    description: str | None = Field(default=None, max_length=2000)


class TaskBatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    batch_no: str
    title: str
    year: int
    term: int
    college_id: int
    deadline: dt.date | None = None
    status: str
    description: str | None = None
    created_by: int | None = None
    department_task_count: int = 0


class DepartmentTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    batch_id: int
    college_id: int
    department_id: int
    status: str
    deadline: dt.date | None = None
    accepted_at: dt.datetime | None = None
    accepted_by: int | None = None


class DepartmentTaskAccept(BaseModel):
    deadline: dt.date | None = None


class DepartmentTaskProgress(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    department_id: int
    status: str
    total_items: int = 0
    done_items: int = 0
    pending_items: int = 0

    @classmethod
    def from_buckets(cls, department_id: int, status: str, buckets: dict[str, int]) -> DepartmentTaskProgress:
        total = int(buckets.get("total", 0))
        done = int(buckets.get("completed", 0)) + int(buckets.get("archived", 0))
        return cls(
            department_id=department_id,
            status=status,
            total_items=total,
            done_items=done,
            pending_items=max(total - done, 0),
        )


class BatchProgressRead(BaseModel):
    batch_id: int
    department_count: int
    total_items: int
    done_items: int
    by_department: dict[str, DepartmentTaskProgress] = Field(default_factory=dict)
    today: str


# --------------------------------------------------------------------------
# 教师维护配置 / 维护项
# --------------------------------------------------------------------------


class MaintenanceAssignmentCreate(BaseModel):
    """教师维护配置（生成 `maintenance_item`）。

    Phase 43：`department_task_id` 改为**可选** —— 支持**不依赖学院任务**的「维护档案配置」：

    - 传 `department_task_id`：原链路（学院任务 → 教研室配置），行为不变；
    - 不传：走「**无任务直配**」通道 —— 学院配本院教研室/教师、教研室配本室教师，
      目标教研室取 `target_department_id`（学院端）/ 本人 `department_id`（教研室端），
      且**后端强制只能向下配置**（禁同级 / 上级）。
    """

    department_task_id: int | None = Field(default=None, ge=1)
    # 无任务直配：学院端指定目标教研室；教研室端忽略（固定本人教研室）
    target_department_id: int | None = Field(default=None, ge=1)
    user_ids: list[int] = Field(min_length=1)
    entry_id: int | None = Field(default=None, ge=1)
    # Phase 49：表格**不是必选** —— 不选即「仅附件」维护档案（教师只上传附件）
    form_id: int | None = Field(default=None, ge=1)
    form_version_id: int | None = Field(default=None, ge=1)
    year: int = Field(ge=2000, le=2100)
    term: int = Field(default=0, ge=0, le=2)
    copies: int = Field(default=1, ge=1)
    required: bool = False
    deadline: dt.date | None = None
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    status: str = Field(default="active", pattern="^(draft|active)$")
    # Phase 49：说明（「修改配置」可改）
    remark: str | None = Field(default=None, max_length=500)


class MaintenanceConfigUpdate(BaseModel):
    """「修改配置」**只允许**改 截止时间 + 说明（Phase 49，防越权改教师/主题/表格）。

    截止时间留空 = 交回后端按学年周期取默认结束日期（改空也走同一套兜底）。
    """

    deadline: dt.date | None = None
    clear_deadline: bool = False
    remark: str | None = Field(default=None, max_length=500)


class AssignmentReassign(BaseModel):
    """改派 —— **两种模式显式区分**，不用一个布尔含糊处理（Phase 49）。"""

    mode: str = Field(pattern="^(reset|keep_progress)$")
    user_id: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class MaintenanceAssignmentRow(BaseModel):
    """「目前维护中的档案」面板行（Phase 49）。"""

    # Phase 92 §I.3（候选 A）：可空 —— 「我是成员的项目档案下、未派发的材料」为**合成行**，
    # 没有 `maintenance_assignment` 记录；前端据此隐藏依赖 assignment_id 的「撤销」。
    # Phase 209：项目终态删除按 archive_id 调用项目记录接口，不受此字段限制。
    assignment_id: int | None = None
    item_id: int | None = None
    item_status: str | None = None
    user_id: int
    user_name: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    form_id: int | None = None
    display_no: str | None = None
    form_name: str | None = None
    year: int
    term: int
    deadline: dt.date | None = None
    copies: int = 1
    required: bool = False
    remark: str | None = None
    status: str
    archive_id: int | None = None
    archive_status: str | None = None
    # 2026-10-05：区分「维护档案 / 项目档案」与项目成员角色
    # （OWNER=负责人可提交，CONTRIBUTOR=协作人只能填报）。
    archive_type: str | None = None
    member_role: str | None = None
    # 2026-10-05：项目展示补充（维护档案为 None）
    project_name: str | None = None
    owner_name: str | None = None
    # 2026-10-05：配置人（学院配的不让被配置人自己撤销）
    created_by: int | None = None
    source_type: str | None = None
    # Phase 87 §2.1：**立项人**（发起人）—— 口径与 `MaintenanceItemRead.initiator_*` 同源（§2.1）。
    initiator_id: int | None = None
    initiator_name: str | None = None
    initiator_role: str | None = None
    # Phase 101 §A：撤销 vs「作废整个档案」三态（后端能力位唯一真源，前端只读）
    #   - live_material_count：该档案**未作废**材料数（批量统计，无 N+1）
    #   - can_cancel_assignment：材料非终态；live>1 走普通撤销，live==1 且可作废时
    #     也放行「撤销」，后端自动升级为整档作废（Phase 148）
    #   - can_void_archive：live==1 且维护档案且 status in draft/rejected → 作废整档
    #   - void_blocked_reason：submitted/archived/void 时的阻止原因（前端 tooltip）
    live_material_count: int = 0
    can_cancel_assignment: bool = False
    cancel_blocked_reason: str | None = None
    can_void_archive: bool = False
    void_blocked_reason: str | None = None
    # Phase 209：仅终态记录可清理。项目行删项目档案；维护行删配置记录。
    can_delete_record: bool = False


class MaintenanceConfigTheme(BaseModel):
    """配置器左栏主题（Phase 171）。

    `blocked` = 该主题下 `can_select=false` 的表数（已配置在办 / 已提交未归档 /
    数据异常），与 `total` 一起给导航显示「可选 / 总数」。
    """

    theme_code: str
    theme_name: str
    total: int = 0
    blocked: int = 0


class MaintenanceConfigOption(BaseModel):
    """配置器中间栏的一张表（Phase 171）。

    `status` 六态见 `maintenance_dedupe.config_option_state()`：
    `UNCONFIGURED` / `IN_PROGRESS` / `FINALIZED_NOT_ARCHIVED` / `ARCHIVED` /
    `VOID` / `BLOCKED_DATA`。`ARCHIVED` / `VOID` 仍可选（开新周期）。

    `existing_*` 只用于前端展示「上一轮是哪份档案、什么状态」；
    提交时后端会重新跑一遍判重，不信任前端快照。
    """

    form_id: int
    display_no: str
    form_name: str
    theme_code: str | None = None
    theme_name: str | None = None
    status: str
    can_select: bool = True
    blocked_reason: str | None = None
    existing_archive_id: int | None = None
    existing_archive_status: str | None = None
    existing_item_status: str | None = None
    deadline: dt.date | None = None


class MaintenanceConfigOptions(BaseModel):
    """单教师批量配置器的状态快照（Phase 171）。

    一次返回该教师在某组织下的全部启用表（约 80+ 张），不分页 —— 配置器需要
    在左栏一次性显示全部主题的可选 / 总数。
    """

    teacher_id: int
    teacher_name: str | None = None
    college_id: int | None = None
    department_id: int | None = None
    year: int
    term: int = 0
    themes: list[MaintenanceConfigTheme] = Field(default_factory=list)
    forms: list[MaintenanceConfigOption] = Field(default_factory=list)


class MaintenanceVoidArchive(BaseModel):
    """Phase 101 §A：作废整个维护档案的请求体（原因可选，仅在审计里留痕）。"""

    reason: str | None = Field(default=None, max_length=500)


class AssignmentHistoryRow(BaseModel):
    """维护配置的历史记录（审计流水，Phase 49）。"""

    log_id: int
    action: str
    operator_name: str | None = None
    detail: dict[str, Any] | None = None
    created_at: dt.datetime | None = None


class CollegeDirectCreate(BaseModel):
    """Phase 27 学院「直发个人」例外链路（方案第五章）。

    学院默认只管理到教研室；直发个人是**例外**，必须留直发原因、可审计、通知所属教研室。
    """

    user_id: int = Field(ge=1, description="直发教师")
    form_id: int = Field(ge=1, description="维护表格")
    entry_id: int | None = Field(default=None, ge=1)
    form_version_id: int | None = Field(default=None, ge=1)
    year: int = Field(ge=2000, le=2100)
    term: int = Field(default=0, ge=0, le=2)
    copies: int = Field(default=1, ge=1)
    required: bool = True
    deadline: dt.date | None = None
    reason: str = Field(min_length=1, max_length=500, description="直发原因（必填，可审计）")
    batch_id: int | None = Field(default=None, ge=1, description="挂到某个学院项目下（可选）")


class MaintenanceAssignmentUpdate(BaseModel):
    form_version_id: int | None = Field(default=None, ge=1)
    entry_id: int | None = Field(default=None, ge=1)
    copies: int | None = Field(default=None, ge=1)
    required: bool | None = None
    deadline: dt.date | None = None
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    status: str | None = Field(default=None, pattern="^(draft|active|paused|cancelled)$")


class SelfAssignmentCreate(BaseModel):
    """Phase 53：「我维护的档案」——**本人**新增维护档案。

    请求体刻意**不含** `user_id` / `user_ids`：目标用户恒为当前登录人，
    无法代他人创建（后端 `_self_org` 再按本人组织归属落 college/department）。
    """

    year: int
    term: int = 0
    # 表格可多选；留空 = 仅附件维护档案（只上传附件，不生成在线表格）
    form_ids: list[int] = Field(default_factory=list)
    deadline: dt.date | None = None
    copies: int = Field(default=1, ge=1, le=10)
    required: bool = True
    remark: str | None = Field(default=None, max_length=500)


class MaintenanceAssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    # Phase 27：学院「直发个人」不挂教研室任务，故可为 None
    department_task_id: int | None = None
    # Phase 27：来源可审计（DEPARTMENT_CONFIG / COLLEGE_DIRECT / SYSTEM_FALLBACK）
    source_type: str = "DEPARTMENT_CONFIG"
    source_reason: str | None = None
    user_id: int
    # Phase 49：可空 = 仅附件维护
    form_id: int | None = None
    form_version_id: int | None = None
    entry_id: int | None = None
    year: int
    term: int
    copies: int
    required: bool
    deadline: dt.date | None = None
    status: str
    # Phase 49：说明（「修改配置」可改）
    remark: str | None = None


class MaintenanceEntryBrief(BaseModel):
    """Phase 64：逻辑档案下的一个年度记录（列表聚合展示用）。"""

    entry_id: int
    year: int
    term: int = 0
    status: str
    revision_count: int = 0
    current_revision_no: int | None = None


class MaintenanceItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assignment_id: int | None = None
    # Phase 49：可空 = 仅附件维护项（没有在线表格）
    form_id: int | None = None
    form_version_id: int | None = None
    entry_id: int | None = None
    user_id: int
    year: int
    term: int
    status: str
    # Phase 27：来源（学院直发个人 → COLLEGE_DIRECT）
    source_type: str = "DEPARTMENT_CONFIG"
    deadline: dt.date | None = None
    submitted_at: dt.datetime | None = None
    reviewed_at: dt.datetime | None = None
    reject_reason: str | None = None
    archive_id: int | None = None
    # 2026-10-05：关联档案编号（教师端「维护项详情 → 关联档案」显示编号而非数据库 id）
    archive_no: str | None = None
    # Phase 34：归属档案类型（MAINTENANCE / PROJECT），决定教师端是「提交归档」还是「标记完成」
    archive_type: str | None = None
    # Phase 78 §2.1：关联**档案**状态（`draft` / `submitted` / `archived` / `void`）。
    # 教师端「我维护中的档案 / 已归档」按它分流：维护档案材料提交归档后
    # （`archive.status=archived`）应从「我维护中」移到「已归档」，只出现一处。
    archive_status: str | None = None
    # 档案实际归档时间；项目档案审核归档时维护项 reviewed_at 可能为空
    archived_at: dt.datetime | None = None
    # Phase 34：仅项目档案成员有值（archive_member.id），教师端「标记完成」需要它
    member_id: int | None = None
    form_instance_id: int | None = None
    # 派生展示字段：deadline 7 天内且未归档 → 「即将到期」（不落库）
    due_soon: bool = False
    overdue: bool = False
    form_no: str | None = None
    form_name: str | None = None
    entry_code: str | None = None
    # 2026-12-23：材料标题（`maintenance_item.title`，如「佐证材料」）——
    # 教师端「我的档案」据此识别佐证行，不把它当正文材料决定逾期/截止。
    title: str | None = None
    # 2026-10-05：维护配置的说明（教师端列表直接展示）
    remark: str | None = None
    # Phase 47：项目档案在教师端列表要显示的「项目名称 / 负责人 / 我在项目里的角色」
    # （维护档案这三个字段为 None，前端按 archive_type 决定是否显示）
    project_name: str | None = None
    member_role: str | None = None
    owner_name: str | None = None
    # Phase 87 §2.1：**立项人**（发起人）—— 与「负责人」不同：
    # 项目档案 = 立项批次的创建人（`task_batch.created_by`）；维护档案 = 维护配置创建人
    # （学院直发 / 教研室配置 / 本人新建都由它记录）。取不到 → None（前端显示「—」，不回填）。
    initiator_id: int | None = None
    initiator_name: str | None = None
    initiator_role: str | None = None
    # Phase 64：维护档案的**同一个逻辑档案**下的全部年度记录（前端「一行 = 一个档案」）。
    # 每项：{entry_id, year, term, status, revision_count, current_revision_no}
    entries: list[MaintenanceEntryBrief] = Field(default_factory=list)
    # Phase 64：当前年度记录在 entries 里的对应项（= 本条 item），前端不必自己找
    current_entry_id: int | None = None
    # Phase 168：**档案级**能力位 —— 教师端「已归档」卡片的「下载」「删除 / 申请删除」
    # 只读这几位（后端按当前页 `archive_id` 集合批量装配，前端不拼角色 / 权限码）。
    # 来源：下载 = `archive_service.decide_download_archive()`（与整档下载接口同源）；
    #       删除 = `archive_service.decide_delete_archive()`（与 `delete_or_request()` 同源）。
    can_download: bool = False
    download_blocked_reason: str | None = None
    can_delete: bool = False
    # `direct`（直接删除）/ `review`（申请删除）/ `deny`（不渲染按钮）
    delete_mode: str | None = None
    delete_blocked_reason: str | None = None
    # Phase 191：整档退出只有撤销；能力位由后端按状态、所有权与数据范围统一下发。
    can_revoke_archive: bool = False
    revoke_blocked_reason: str | None = None


class MaintenanceItemSubmit(BaseModel):
    """提交维护项（D2：走既有手工档案通道，不写 `archive_annual_task_item`）。"""

    remark: str | None = Field(default=None, max_length=1000)


class MyMaintenanceRead(BaseModel):
    """教师「我的档案维护」列表项。"""

    id: int
    entry_code: str | None = None
    title: str
    year: int
    term: int
    status: str
    deadline: dt.date | None = None
    due_soon: bool = False
    overdue: bool = False
    form_instance_id: int | None = None
    archive_id: int | None = None
    reject_reason: str | None = None


class MaintenanceSummary(BaseModel):
    """教师工作台 aggregates：只统计维护项，不接既有任务统计。"""

    total: int = 0
    pending: int = 0
    submitted: int = 0
    reviewing: int = 0
    rejected: int = 0
    completed: int = 0
    archived: int = 0
    due_soon: int = 0
    overdue: int = 0

    @classmethod
    def from_items(cls, items: list[Any]) -> MaintenanceSummary:
        summary = cls()
        buckets = ("pending", "submitted", "reviewing", "rejected", "completed", "archived")
        for item in items:
            status = str(getattr(item, "status", "pending"))
            if status in buckets:
                setattr(summary, status, int(getattr(summary, status)) + 1)
            if is_due_soon(item):
                summary.due_soon += 1
            if is_overdue(item):
                summary.overdue += 1
            summary.total += 1
        return summary


# --------------------------------------------------------------------------
# Phase 34：维护档案管理员操作 / 项目档案（方案见 docs/phase34-archive-system-rework.md）
# --------------------------------------------------------------------------


class MaintenanceItemOverride(BaseModel):
    """管理员对维护档案执行 延期 / 补交 / 重新开放。

    - `extend` 必须带 `deadline`（新截止日）；
    - `makeup` 只置迟交豁免，**不改动原截止日**（补交语义）；
    - `reopen` 解回可编辑（被退回的项回到 `pending`）。

    `item_ids` 支持批量（一个协作人通常挂多张表，一次动作应落到他名下全部维护项，
    否则会产生 N 条重复通知）。为空时视为非法。
    """

    item_ids: list[int] = Field(default_factory=list, min_length=1)
    action: str = Field(default="extend", pattern="^(extend|makeup|reopen)$")
    deadline: dt.date | None = None
    reason: str | None = Field(default=None, max_length=500)


ARCHIVE_MODE_PATTERN = "^(FORM_ONLY|ATTACHMENT_ONLY|FORM_AND_ATTACHMENT)$"


class ProjectCreate(BaseModel):
    """新建项目档案：一条 `task_batch`（项目）+ 一条 `archive`（PROJECT）+ 负责人成员。

    Phase 50（直建通道）：除学院「下发待配置」外，还支持一步建好——
    指定负责人 + 协作人 + 完成形式（表格/无表格）+ 主题下的表格多选 + 手填编号。
    """

    title: str = Field(min_length=1, max_length=200)
    year: int
    term: int = 0
    college_id: int | None = None
    # 2026-10-05：栏目不再由用户选（Phase 54）——留空时由服务层按
    # 所选第一张表的栏目 / 一级主题兜底解析；不能再强制必填（下发无表模式）。
    category_id: int | None = None
    # 2026-11-19（用户口径）：下发弹窗的「档案类别」= 一级栏目（S1–S9）的 id。
    # - 传了：学院**定了类别** → 档案落该类别，且锁 category_id（教研室只能在该类别下选表）；
    # - 不传 = 选了「全部」→ 不限类别（类别不锁，档案按表格/兜底落点归类）。
    # 与 `category_id` 分开：前者表达"类别（主题）"，后者是"落档栏目"，语义不同。
    topic_id: int | None = Field(default=None, ge=1)
    department_ids: list[int] = Field(default_factory=list)
    owner_user_id: int | None = None
    deadline: dt.date | None = None
    description: str | None = Field(default=None, max_length=2000)
    # ---- Phase 50：直建通道 ----
    # 协作人（可多个，不含负责人）。
    contributor_ids: list[int] = Field(default_factory=list)
    # 完成形式：表格 → FORM_ONLY / 无表格 → ATTACHMENT_ONLY；缺省 FORM_ONLY。
    archive_mode: str | None = Field(default=None, pattern=ARCHIVE_MODE_PATTERN)
    # 表格模式下的表格多选（每张表默认归属负责人）；无表格模式必须为空。
    form_ids: list[int] = Field(default_factory=list)
    # 档案编号：留空 = 后端按规则自动生成；手填则后端校验格式 + 唯一。
    archive_no: str | None = Field(default=None, max_length=64)
    # ---- Phase 51：学院下发选项 ----
    # 勾选后负责人自动取**各教研室主任**（DEPARTMENT_ADMIN）；下发多个教研室时
    # 按室分别各建一份项目、各取各自主任；某室没有主任 → 明确报错，不静默跳过。
    # 不勾选：负责人仍由教研室在「项目配置」里指定（Phase 44 口径）。
    use_director: bool = False


class ProjectReassign(BaseModel):
    """项目档案改派负责人（Phase 51，与维护配置改派同口径的**两种显式模式**）。

    - `mode=reset` 重新指派：原负责人进度**不保留**——名下未终态维护项作废（cancelled），
      按原表单给新负责人重建 `pending` 维护项；
    - `mode=keep_progress` 保留改派：原负责人已完成的进度与内容**原样保留**，
      维护项/配置直接换到新负责人名下，由新负责人继续维护。
    """

    user_id: int = Field(ge=1)
    mode: str = Field(pattern="^(reset|keep_progress)$")
    reason: str | None = Field(default=None, max_length=500)


class ProjectUpdate(BaseModel):
    """项目档案编辑 / 变更人员（Phase 50）：只允许改 人员 + 截止日期 + 说明。

    - `owner_user_id`：更换负责人（不传 = 不变）；
    - `contributor_ids`：协作人**全量替换**语义（None = 不调整；[] = 清空协作人）；
    - `keep_progress`：默认 True 保留已有维护进度；False 时原负责人的未提交维护项
      作废并按原表单给新负责人重建（前端必须二次确认后才允许传 False）；
    - `deadline` / `clear_deadline` / `description` / `reason` 常规编辑与审计原因。
    """

    owner_user_id: int | None = Field(default=None, ge=1)
    contributor_ids: list[int] | None = None
    deadline: dt.date | None = None
    clear_deadline: bool = False
    description: str | None = Field(default=None, max_length=2000)
    keep_progress: bool = True
    reason: str | None = Field(default=None, max_length=500)


class ProjectConfigFormItem(BaseModel):
    """项目配置里「一张表指定给一个人」（Phase 47 **逐表逐人**，替代旧 N×M 笛卡尔）。

    - `form_items` 为空且模式为 `ATTACHMENT_ONLY` → **合法**（该项目只传附件，不挂任何表）；
    - `form_items` 为空且模式为其余两态 → 后端 400（在线填表模式必须至少分配一张表）。
    - `required` / `copies` 缺省时沿用整单默认值（`ProjectConfig.required` / `.copies`）。
    """

    form_id: int = Field(ge=1)
    user_id: int = Field(ge=1)
    entry_id: int | None = None
    required: bool | None = None
    copies: int | None = Field(default=None, ge=1)


class ProjectConfig(BaseModel):
    """项目配置（Phase 47）：先定模式 + 指定负责人 + 加协作人 + **逐表逐人**分配。

    载荷：
    - `archive_mode`：三态，缺省沿用档案当前值；
    - `owner_user_id`：首次指定 / 改派负责人（缺省沿用现有 OWNER）；
    - `member_ids`：协作人（不含 OWNER）；
    - `form_items`：逐表逐人（新口径）；
    - `form_ids` / `user_ids`：**旧口径（笛卡尔）兼容保留**，内部展开为 `form_items`。
    """

    archive_mode: str | None = Field(default=None, pattern=ARCHIVE_MODE_PATTERN)
    owner_user_id: int | None = Field(default=None, ge=1)
    member_ids: list[int] = Field(default_factory=list)
    form_items: list[ProjectConfigFormItem] = Field(default_factory=list)
    # 旧口径（`form_ids × user_ids` 全员全表），与 form_items 二选一
    form_ids: list[int] = Field(default_factory=list)
    user_ids: list[int] = Field(default_factory=list)
    entry_id: int | None = None
    year: int | None = None
    term: int = 0
    copies: int = Field(default=1, ge=1)
    required: bool = False
    deadline: dt.date | None = None
    # 2026-10-05：教研室配置学院项目时写给教师的说明，落到每个维护配置 remark。
    remark: str | None = Field(default=None, max_length=500)


# --------------------------------------------------------------------------
# Phase 69：项目档案「字段级配置」—— 来源 / 能力 / 部分更新
# --------------------------------------------------------------------------

#: 字段来源类型（方案 §3.3）
CONFIG_SOURCE_PATTERN = "^(COLLEGE|DEPARTMENT|ADMIN|OVERRIDE|SYSTEM)$"
#: 配置维度状态（与流程维度 `project_status` 并列，**不参与** `_project_status()`）
CONFIG_STATUS_PATTERN = "^(pending_config|configuring|configured)$"


class ConfigSource(BaseModel):
    """一个配置字段的来源（Phase 69）。

    - `COLLEGE` / `ADMIN` / `OVERRIDE` → **锁定**，非特权角色不能再改；
    - `DEPARTMENT` → 教研室自己写的，可继续改；
    - `SYSTEM` → 系统兜底值（如学年周期自动算出的截止日期），**视为「未配置」**，可补。
    """

    source: str = Field(pattern=CONFIG_SOURCE_PATTERN)
    by: int | None = None
    at: str | None = None


class ProjectCapabilities(BaseModel):
    """字段级能力（Phase 69）：前端**只按这些位**决定按钮 / 输入框显隐。

    不再使用 `config_locked` / `themeLocked` / `formsLocked` / `remarkLocked` 等派生锁。
    """

    can_edit_mode: bool = False
    can_edit_category: bool = False
    can_edit_form_scope: bool = False
    can_edit_form_assignment: bool = False
    can_edit_owner: bool = False
    can_edit_members: bool = False
    can_edit_deadline: bool = False
    can_edit_remark: bool = False


class ProjectConfigFormItemRead(BaseModel):
    """`GET /config` 回显的「一张表 → 一个人」（实时从 `maintenance_item` 聚合）。"""

    form_id: int
    user_id: int


class ProjectConfigRead(BaseModel):
    """`GET /maintenance/projects/{archive_id}/config` 返回（Phase 69）。

    `form_items` / `member_ids` **实时聚合**，不落 `config_json`
    （真源在 `maintenance_item` / `archive_member`，存一份必然漂移）。
    """

    archive_id: int
    archive_mode: str | None = None
    category_id: int | None = None
    form_ids: list[int] = Field(default_factory=list)
    form_items: list[ProjectConfigFormItemRead] = Field(default_factory=list)
    owner_user_id: int | None = None
    member_ids: list[int] = Field(default_factory=list)
    deadline: dt.date | None = None
    remark: str | None = None
    config_status: str = Field(default="pending_config", pattern=CONFIG_STATUS_PATTERN)
    config_sources: dict[str, ConfigSource] = Field(default_factory=dict)
    capabilities: ProjectCapabilities = Field(default_factory=ProjectCapabilities)


class ProjectConfigPatch(BaseModel):
    """`PATCH /maintenance/projects/{archive_id}/config` 载荷（Phase 69）。

    字段**全部可选**：只更新 `model_fields_set` 里实际提交的那些。
    服务端逐字段判断来源 —— 已锁定的字段被非特权角色提交 → **403**。
    """

    archive_mode: str | None = Field(default=None, pattern=ARCHIVE_MODE_PATTERN)
    owner_user_id: int | None = Field(default=None, ge=1)
    member_ids: list[int] | None = None
    form_items: list[ProjectConfigFormItem] | None = None
    # 旧口径（`form_ids × user_ids` 全员全表）兼容；与 form_items 二选一
    form_ids: list[int] | None = None
    user_ids: list[int] | None = None
    deadline: dt.date | None = None
    remark: str | None = Field(default=None, max_length=500)
    year: int | None = None
    term: int = 0
    copies: int | None = Field(default=None, ge=1)
    required: bool | None = None


class ProjectSubmit(BaseModel):
    """负责人最终提交（只审最终成果）。

    `action=submit` 仅进入「待审核」；`action=confirm` 表示已确认非必填未完成项、正式提交。
    """

    action: str = Field(default="submit", pattern="^(submit|confirm)$")
    remark: str | None = Field(default=None, max_length=1000)


class ReopenMembers(BaseModel):
    """负责人重新开放协作人（审核退回后使用）。缺省表示全部重新开放。"""

    member_ids: list[int] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=500)


class ProjectMemberRead(BaseModel):
    """项目档案成员视图（协作人只看自己，负责人看全部）。

    `member_id` 是 `archive_member` 主键（调「标记完成 / 重新开放」要用），
    `user_id` 是成员用户号（展示用）——前端不要拿 user_id 当 member_id。
    """

    member_id: int
    user_id: int
    name: str | None = None
    role: str
    status: str
    assigned_scope: list[dict[str, Any]] = Field(default_factory=list)
    item_ids: list[int] = Field(default_factory=list)
    item_count: int = 0
    ready_count: int = 0
    archived_count: int = 0
    # Phase 47：附件模式下自己交了几份（前端据此显示"已传/未传"）
    attachment_count: int = 0


class ProjectAttachmentRead(BaseModel):
    """项目档案的**成员附件**（Phase 47）。

    协作人只能拿到自己那份（服务端按 `member_id` 过滤），负责人/管理端可看全部。
    """

    attachment_id: int
    member_id: int
    user_id: int
    name: str | None = None
    original_name: str
    file_type: str
    file_size: int
    remark: str | None = None
    file_id: int
    created_at: dt.datetime | None = None


class ProjectAttachmentList(BaseModel):
    """成员附件列表（负责人看全部，协作人只看自己）。"""

    items: list[ProjectAttachmentRead] = Field(default_factory=list)
    total: int = 0


def is_due_soon(item: Any, *, now: dt.date | None = None) -> bool:
    """即将到期：`deadline - today <= 7 天` 且尚未终态（派生，不落库）。"""
    deadline = getattr(item, "deadline", None)
    if deadline is None:
        return False
    if str(getattr(item, "status", "")) in ("completed", "archived"):
        return False
    today = now or dt.date.today()
    return dt.timedelta(days=(deadline - today).days) <= dt.timedelta(days=7)


def is_overdue(item: Any, *, now: dt.date | None = None) -> bool:
    """逾期：已过 deadline 且尚未终态（派生，不落库）。"""
    deadline = getattr(item, "deadline", None)
    if deadline is None:
        return False
    if str(getattr(item, "status", "")) in ("completed", "archived"):
        return False
    today = now or dt.date.today()
    return deadline < today
