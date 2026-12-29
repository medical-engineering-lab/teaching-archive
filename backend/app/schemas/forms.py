"""在线表单请求与响应模型（Phase 18 表单引擎）。"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import FormFieldType, FormType


class FormFieldRead(BaseModel):
    """字段定义视图（动态表单按此渲染）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    key: str
    label: str
    field_type: FormFieldType
    required: bool
    options: dict | None = None
    sort_order: int


class FormVersionRead(BaseModel):
    """模板版本视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    version_no: int
    status: int
    effective_year: int | None = None
    template_path: str | None = None
    # Phase 173：版面配置（NULL = 默认值）。前端只读展示，不参与编辑。
    layout_options: dict | None = None


class FormTopicRead(BaseModel):
    """表的主题视图（主题 = 栏目树顶层节点，6.1 表格库）。"""

    id: int
    code: str
    name: str


class FormRead(BaseModel):
    """表目录行。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    form_no: str
    name: str
    form_type: FormType
    form_frequency: str
    category_id: int | None = None
    status: int
    remark: str | None = None
    # Phase 42：表格编号按主题重编（S1-1）。`form_no` 保留为内部兼容字段，**不删不改**；
    # 页面主显示统一用 `display_no`（无主题归属时回退 `form_no`，不伪造 S 编号）。
    theme_code: str | None = None
    theme_seq: int | None = None
    display_no: str
    topics: list[FormTopicRead] = Field(default_factory=list)


class FormDetailRead(FormRead):
    """表详情：目录行 + 当前启用版本 + 字段定义（按 sort_order）。"""

    version: FormVersionRead | None = None
    fields: list[FormFieldRead] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 2026-11-18「表格配置」：表目录行本身可增删改（原表格库是只读目录）
# --------------------------------------------------------------------------- #


class FormFieldInput(BaseModel):
    """字段定义（改表结构时提交）。`key` 留空会按序号生成 `f1..fn`。"""

    key: str | None = Field(default=None, max_length=50)
    label: str = Field(min_length=1, max_length=100)
    field_type: FormFieldType = FormFieldType.TEXT
    required: bool = False
    options: dict | None = None


class FormFieldsUpdate(BaseModel):
    """整表字段覆盖（Phase 294）：**每次保存生成一个新版本**，旧版本与旧数据不动。"""

    fields: list[FormFieldInput] = Field(default_factory=list)


class FormCreate(BaseModel):
    """新增表格定义。

    `display_no` 是**用户在界面上看到的表号**（`S9-1` / `T99`），不是内部主键：
    带「-」的形态会被拆成 `theme_code` + `theme_seq`（主题内序号），
    纯字母数字形态（`T99`）直接落成 `form_no` 且不归属主题。
    内部 `form_no` 由服务端生成或沿用，**不随表号编辑而变**（历史档案引用的是它）。
    """

    display_no: str = Field(min_length=1, max_length=20, description="表号，如 S9-1 或 T99")
    name: str = Field(min_length=1, max_length=100, description="表名")
    form_type: FormType = FormType.REPEATING
    form_frequency: str = Field(default="annual", max_length=20)
    #: Phase 291：建表时就挂到某个档案条目（栏目）。不传 = 未归类
    #: （之前从界面建的表都落在「未归类」，文件上传类条目更是完全没入口）
    category_id: int | None = Field(default=None, ge=1)


class FormUpdate(BaseModel):
    """编辑表格定义；只传要改的字段（`None` = 不改）。

    表号 / 表名 / 类型三项都可改；`status` 用于「启用 / 停用」的来回切换。
    """

    display_no: str | None = Field(default=None, min_length=1, max_length=20)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    form_type: FormType | None = None
    form_frequency: str | None = Field(default=None, max_length=20)
    status: int | None = Field(default=None, ge=0, le=1)


class FormInstanceRead(BaseModel):
    """填报实例视图（含内容与字段定义，供渲染与审核查看）。"""

    id: int
    form_id: int
    version_id: int
    # 手工通道（在线填表建档）的实例无任务项，允许为 None（迁移 0027 起）
    task_item_id: int | None = None
    # 手工通道档案 id：填报页据此走「档案提交」而非「任务项提交」（迁移 0027 起）
    archive_id: int | None = None
    # Phase 73 补丁：维护档案的**材料**（`maintenance_item`）id —— 填报页据此直接
    # `POST /archive-entries/{entry_id}/submit`，不再回查 `GET /archives/{id}/entries`
    # 再按 `form_instance_id` 匹配。一个逻辑档案挂多份材料，实例只冗余 `archive_id`，
    # 拿不到「是哪一份」；维护档案之外的实例（项目 / 任务通道）恒为 None。
    entry_id: int | None = None
    member_user_id: int | None = None
    # 2026-10-05：档案类型（MAINTENANCE / PROJECT）——维护档案**不能手动提交**，
    # 填报页只给「保存」，到期由定时任务自动归档。
    archive_type: str | None = None
    # Phase 78 §2.4：关联**档案**状态（`draft` / `submitted` / `archived` / `void`）。
    # 维护档案归档后，填报页据此把「保存并提交」换成「保存后到档案详情提交修改」——
    # 归档修改**必须走审核**（材料级提交会被后端 403 挡回）。
    archive_status: str | None = None
    year: int
    term: int
    form: FormRead
    fields: list[FormFieldRead] = Field(default_factory=list)
    content: dict | None = None
    # 2026-10-16：审核比对左栏「原件」的**内容快照**（`archive_revision.id`），后端下发。
    # `None` = 无原件（本轮新增 / 首次提交 / 判不出本轮起点）→ 前端显示「无原件（新增）」。
    # ⚠️ 为什么不用 `archive_version`（文件版本）：那只在「免审直通」或「审核通过之后」才产生，
    # 审核人打开比对那一刻**必然没有** ⇒ 改过的材料也被当成新增（回归修复，
    # 见 `docs/phase134-history-version-pdf.md` §0.1）。
    original_revision_id: int | None = None
    editable: bool
    # Phase 71：只读原因（后端下发，前端只渲染不推断）。None = 可编辑。
    # 取值：task_item_locked（任务环节锁定）/ maintenance_cancelled（材料已作废）/
    # maintenance_archived（维护档案已归档，需管理员先发起修改申请，Phase 73）/
    # deadline_passed（已过截止，Phase 72 遗留枚举，Phase 73 起不再产生）/
    # project_scope_denied（项目档案：协作人打开了不在其 assigned_scope 里的表 → 只读可查看，
    # Phase 82）/ archive_status（项目或手工档案的状态闸门）
    readonly_reason: str | None = None
    # 2026-10-05：当前人是否能提交该档案（false = 协作人，只能「确认并提交」自己那份）
    can_submit: bool = True
    # Phase 83 §2.3：归档后修改的**提交资格** —— 「修改中」（`archive_status=archived` 且
    # 档案 `review_kind=ARCHIVE_AMEND_DRAFT`）**且本人就是申请人**。
    # 填报页据此显示唯一的「提交审核 / 提交」按钮（文案再由 `fetchMyReviewers('ARCHIVE')` 定）；
    # 与 `archive_service.can_submit_amend()`（服务层闸门）、`ArchiveDetail.can_submit_amend`
    # **三处同源**。非申请人恒 False —— 不给人「能点但一点 403」的按钮。
    can_submit_amend: bool = False
    # 2026-10-05：当前人在该项目档案里的 archive_member.id（协作人「确认并提交」要用）
    member_id: int | None = None
    item_status: str | None = None
    can_generate_pdf: bool = False
    updated_at: dt.datetime | None = None


class DraftSaveRequest(BaseModel):
    """保存草稿：内容结构由 `form_type` 决定（重复表 `{"rows": [...]}`，其余 `{key: value}`）。"""

    content: dict = Field(default_factory=dict)


class DraftSaveResult(BaseModel):
    """保存草稿结果。"""

    instance_id: int
    editable: bool
    warnings: list[str] = Field(default_factory=list)
    # Phase 64：维护档案保存成功后返回新生成的版本号（前端提示「已保存，生成 vN」）
    revision_no: int | None = None


class FormTopicsUpdate(BaseModel):
    """整体替换表的主题集合（6.1 表格库）。"""

    topic_ids: list[int] = Field(default_factory=list)


class InstanceForFormRequest(BaseModel):
    """按指定表打开/创建任务项实例（6.6 应提交清单 / 自主选表）。"""

    form_id: int = Field(ge=1)
