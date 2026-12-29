"""档案相关 schema（请求体、响应体与导入导出辅助模型）。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import AccessLevel, ArchiveStatus

ARCHIVE_NO_MAX_LENGTH = 100


class ArchiveCreate(BaseModel):
    """新建档案的表单字段（文件通过 multipart 单独提交）。"""

    name: str = Field(min_length=1, max_length=255)
    # Phase 37：编号改为**后端统一生成**——留空即自动生成（前端只展示、不手填）；
    # Phase 39：**只有超管**传入的编号会被采用（并写审计），其余角色一律忽略、由后端生成。
    archive_no: str | None = Field(default=None, max_length=ARCHIVE_NO_MAX_LENGTH)
    # Phase 39：手工上传可选档案类型（维护档案 / 项目档案）；不传按维护档案处理
    archive_type: str | None = Field(default=None, pattern="^(MAINTENANCE|PROJECT)$")
    # Phase 54：栏目可空 —— 在线填表建档时栏目由所选表格自动带出，前端不再单独提交
    category_id: int | None = Field(default=None, ge=1)
    college_id: int = Field(ge=1)
    # Phase 54：教研室可空 —— 学院管理员可以不选教研室（后端兜底到学院节点本身）
    department_id: int | None = Field(default=None, ge=1)
    year: int = Field(ge=2000, le=2100)
    responsible_user_id: int = Field(ge=1)
    task_item_id: int | None = Field(default=None, ge=1)
    description: str | None = Field(default=None, max_length=2000)
    version_remark: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空")
        return cleaned

    @field_validator("archive_no")
    @classmethod
    def _strip_no(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ArchiveUpdate(BaseModel):
    """编辑档案元数据；未提供的字段保持不变。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    archive_no: str | None = Field(default=None, min_length=1, max_length=ARCHIVE_NO_MAX_LENGTH)
    category_id: int | None = Field(default=None, ge=1)
    college_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)
    year: int | None = Field(default=None, ge=2000, le=2100)
    responsible_user_id: int | None = Field(default=None, ge=1)
    task_item_id: int | None = Field(default=None, ge=1)
    status: ArchiveStatus | None = None
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "archive_no")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空")
        return cleaned


class ArchiveAssignRequest(BaseModel):
    """Phase 226（2026-11-19 用户口径）：「档案逐项分配」—— 只换负责人。

    与 `ArchiveUpdate` 刻意分开：分配是**日常管理动作**（教研室主任务必频繁用），
    不该走元数据编辑那条路 —— 那条路对已归档档案会打上 `review_kind=EDIT`
    （语义变成「档案被修改」），把一次换人污染成一次内容修改。
    """

    model_config = ConfigDict(extra="forbid")

    responsible_user_id: int = Field(ge=1, description="新负责人（须属于该档案所在教研室）")


class ArchiveBatchAssignRequest(BaseModel):
    """Phase 227（2026-11-19 用户口径）：「勾选多条 → 一次性分给同一位老师」。

    与逐条分配同一个执行体（`archive_service.reassign_responsible` 的内核），
    只是把「一次一条」换成「一次一批」。**上限 100**：与列表单页上限一致，
    再多就该走「按栏目批量下发」，不是在后端堆长事务。
    """

    model_config = ConfigDict(extra="forbid")

    archive_ids: list[int] = Field(
        min_length=1,
        max_length=100,
        description="要分配的档案 id（重复值会被去重，顺序保留）",
    )
    responsible_user_id: int = Field(ge=1, description="新负责人（须属于各档案所在教研室）")


class ArchiveBatchAssignFailure(BaseModel):
    """逐条失败原因 —— 批量不是全成功就是全失败，让用户知道哪几条为什么没分出去。"""

    archive_id: int
    name: str | None = None
    reason: str
    code: int | None = None


class ArchiveBatchAssignResult(BaseModel):
    """批量分配结果：成功 / 跳过（本来就是这个人）/ 失败分开报。"""

    total: int = 0
    assigned: list[int] = []
    skipped: list[int] = []
    failed: list[ArchiveBatchAssignFailure] = []


class ArchiveBatchUnassignRequest(BaseModel):
    """Phase 268（2026-12-03 用户口径）：「批量取消分配」—— 退回未分配池。

    与批量分配同一套「逐条尽力而为」语义，同样**上限 100**。
    """

    model_config = ConfigDict(extra="forbid")

    archive_ids: list[int] = Field(
        min_length=1,
        max_length=100,
        description="要取消分配的档案 id（重复值会被去重，顺序保留）",
    )


class ArchiveBatchUnassignResult(BaseModel):
    """批量取消分配结果：退回成功 / 本来就没分配 / 失败（带原因）。"""

    total: int = 0
    unassigned: list[int] = []
    skipped: list[int] = []
    failed: list[ArchiveBatchAssignFailure] = []


class AnnualTaskTarget(BaseModel):
    """一个发布目标（某教研室 / 院系节点本身）的盘点与结果。"""

    department_id: int
    department_name: str | None = None
    # `department_id == college_id` ⇒ 院系自己那套（负责人是院系管理员）
    is_college: bool = False
    total: int = 0
    existing: int = 0
    missing: int = 0
    # 仅发布结果填：本次新建 / 已存在而跳过
    created: int = 0
    skipped: int = 0


class AnnualTaskPreview(BaseModel):
    """Phase 226：发布学年档案任务前的**只读**盘点（逐目标 + 合计）。

    `total` = 各目标「可挂档案的末级栏目数」之和（单目标当前 81）；
    `existing` = 已有档案的栏目数；`missing` = 本次会新建的份数（幂等：只补缺口）。
    """

    year: int
    targets: list[AnnualTaskTarget] = []
    total: int = 0
    existing: int = 0
    missing: int = 0


class AnnualTaskPublishResult(BaseModel):
    """Phase 226：发布结果。`created` 为本次新建份数，`skipped` 为已存在而跳过的份数。"""

    year: int
    targets: list[AnnualTaskTarget] = []
    total: int = 0
    created: int = 0
    skipped: int = 0
    archive_ids: list[int] = []


class ArchiveAmendRequest(BaseModel):
    """归档档案「修改申请」（Phase 37）：教研室管理员发起，学院审核。

    `reason` 必填（留痕）；`version_note` 是申请附带的版本说明（可选）。
    """

    reason: str = Field(min_length=1, max_length=2000)
    version_note: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("修改原因不能为空")
        return cleaned


class ArchiveReviewRequest(BaseModel):
    """档案审核动作（Phase 23 阶段三）。

    approve：通过 → archived；reject：退回 → draft（必须填写原因）。
    """

    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    reject_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _require_reason_on_reject(self) -> Self:
        if self.action == "reject":
            reason = (self.reject_reason or "").strip()
            if not reason:
                raise ValueError("退回必须填写原因")
            self.reject_reason = reason
        return self


class ArchiveTimelineEntry(BaseModel):
    """档案流转时间轴条目（Phase 23 阶段三 3.3）。

    来源为审计日志（`module=archive, target_id=档案`）；`detail` 已经脱敏。
    """

    id: int
    operation_type: str
    operator_name: str
    operator_role: str | None = None
    result: str
    detail: dict[str, Any] | None = None
    created_at: dt.datetime


class VersionBrief(BaseModel):
    """版本摘要（详情页当前版本 + 版本链共用）。

    `file_id` / `conversion_error`（Phase 23 阶段三 3.2 转换可见化）：供前端失败重试与原因展示。
    """

    id: int
    version_no: int
    file_name: str
    file_size: int
    file_type: str
    uploader_id: int
    uploader_name: str | None = None
    uploader_role: str | None = None
    file_id: int | None = None
    conversion_status: str | None = None
    conversion_error: str | None = None
    # 2026-10-05：来源表单实例 id —— 表格清单按「一张表一行」去重要用
    form_instance_id: int | None = None
    # Phase 82 §2.4：**逐行**「能否进填报页改这张表」（项目档案；维护档案恒 False）。
    # 由 `form_service.project_version_capabilities()` 装配 —— 与实例写闸同一判据
    # （OWNER 全可 / CONTRIBUTOR 限 `assigned_scope`），前端只读它显隐「修改」，不拼角色。
    can_edit_form: bool = False
    created_at: dt.datetime


class TaskItemBrief(BaseModel):
    """档案关联任务项的摘要。"""

    id: int
    item_no: int
    title: str
    responsible_user_id: int
    responsible_name: str | None = None
    responsible_role: str | None = None
    status: str


class ArchiveRead(BaseModel):
    """列表行。"""

    id: int
    name: str
    archive_no: str
    # Phase 34：档案类型。MAINTENANCE 维护档案 / PROJECT 项目档案；历史行为 None（旧年度任务链路）
    archive_type: str | None = None
    category_id: int
    category_name: str | None = None
    # 2026-11-19（Phase 222）：栏目编码（`T02`）。前端用它拼
    # `GET /archive-categories/{code}/template` 下载该条目的 word 空白表模板。
    category_code: str | None = None
    # 该条目有没有 word 空白表模板（磁盘上有文件才为 True；T39 教学任务书没有）。
    has_template: bool = False
    college_id: int
    college_name: str | None = None
    department_id: int
    department_name: str | None = None
    year: int
    responsible_user_id: int
    responsible_name: str | None = None
    responsible_role: str | None = None
    uploader_id: int
    uploader_name: str | None = None
    uploader_role: str | None = None
    # 2026-11-17：分配状态 —— `unassigned` = 院系级公共池（尚未下发教研室），
    # 列表状态列显示「未分配」，本院教研室主任可认领到本室（`POST /archives/{id}/claim`）。
    assign_status: str = "assigned"
    # 2026-10-05：实际提交人（审核链申请人）。项目档案由负责人提交时 ≠ 上传人（建档人），
    # 「待我审核」列表的「提交人」必须用这一组字段。
    submitter_id: int | None = None
    submitter_name: str | None = None
    submitter_role: str | None = None
    task_item_id: int | None = None
    # 2026-09-30：来源细分——ANNUAL=年度任务 / ADHOC=临时任务；None=手工上传
    task_kind: str | None = None
    # Phase 54：档案生成来源（唯一口径）—— manual 手工上传 / maintenance 维护生成 / project 项目生成
    source: str | None = None
    review_kind: str | None = None
    status: ArchiveStatus
    description: str | None = None
    current_version_id: int | None = None
    version_count: int = 0
    # Phase 23 A4：列表「转换」列直接读当前版本状态（服务端批量装配，避免 N+1）
    current_version_status: str | None = None
    created_at: dt.datetime
    updated_at: dt.datetime
    deleted_at: dt.datetime | None = None
    # Phase 102 §2.2：列表行「**直接删除**」能力位（与 `delete_or_request` 的直删闸
    # `can_delete(principal, ctx)` **同一真源**）—— 前端删除按钮文案据此分流
    # （可直删 →「删除」；否则 →「申请删除」），不再在列表页拼 isSuper / hasReviewer。
    # 仅 `search_archives` 装配；其余列表返回体保持默认 False，提交时后端终判。
    can_delete: bool = False
    delete_mode: str = "deny"
    delete_blocked_reason: str | None = None
    can_purge: bool = False
    # Phase 191：唯一业务退出动作 —— 未归档档案的撤销能力位。
    can_revoke_archive: bool = False
    revoke_blocked_reason: str | None = None
    # Phase 168：列表卡片「下载」（整档 ZIP）能力位 —— 与 `can_download_archive()`
    # **同一真源**（状态闸 draft/rejected + `can_download()` 数据范围闸）。
    # 前端不再自己判 `status === 'draft' || 'rejected'`；置灰时用 `download_blocked_reason`
    # 作 tooltip，文案与接口 403 一致。
    can_download: bool = False
    download_blocked_reason: str | None = None


class ArchiveDetail(ArchiveRead):
    """详情：附带当前版本、版本链与任务项摘要。"""

    current_version: VersionBrief | None = None
    # Phase 23 A4：版本链（版本号倒序），前端此前声明了却没有后端字段 → 永远空
    versions: list[VersionBrief] = Field(default_factory=list)
    task_item: TaskItemBrief | None = None
    # 在线表格通道（任务项直挂或手工建档直挂）供前端决定是否显示「编辑原表」
    has_online_form: bool = False
    # Phase 76 §2.3：该档案**是否配置了在线表格**（决定「材料清单」页签显隐）。
    # 维护档案按 `series_key` 的 `:form=N` 判（**不**按「已有材料带表」，否则自锁）；
    # 项目档案沿用 `has_online_form`。
    has_form: bool = False
    # Phase 67：档案级**能力位** —— 前端只读这些字段决定按钮显隐，不再拼权限码
    # （口径见 `docs/phase67-archive-detail-ia-v2.md` §6.1）。
    # 仅 `GET /archives/{id}`（`archive_service.get_archive`）会装配为真实值；
    # 其余写操作返回体保持默认 False —— 前端写后统一重拉详情，不依赖写返回体。
    can_edit_metadata: bool = False
    can_submit_project: bool = False
    can_revoke_archive: bool = False
    revoke_blocked_reason: str | None = None
    can_manage_archive: bool = False
    can_review_archive: bool = False
    # Phase 74 §3.2：能否给该档案**新增材料**（维护档案：管理员，或「负责人 + 未归档 +
    # 未过截止」）。前端据它决定顶部主操作「提交新材料」的显隐 —— 不再拼角色 / 权限码。
    can_add_entry: bool = False
    # Phase 76 §2.1：能否**尝试**整档「提交」（只看状态 + 身份，不设截止、不做三布尔前置）。
    # 决定「提交」按钮**显不显示**；前置不满足仍在提交时 400（**按钮不消失**）。
    # 取代 Phase 75 那个**从未装配**的 `can_submit_maintenance`。
    can_attempt_submit_maintenance: bool = False
    # Phase 74 §3.1：维护档案的**截止日期** = 该档案下全部材料 `max(deadline)`
    # （无材料 / 全部未设 → None，前端显示「未设截止」）；项目档案恒 None。
    # 与 `archive_entry_service.max_item_deadline()` **同源**（能力位 `can_add_entry`
    # 的「未过截止」闸门也读它），不另起一套判定。
    deadline: dt.date | None = None
    # Phase 82 §2.1/§2.4：项目档案能力位 ——
    # `can_edit_form`：能否进填报页改**至少一张**表（OWNER 全可 / CONTRIBUTOR 限 assigned_scope）；
    # `can_delete_version`：能否删「表格清单」里的版本（§1.1：未归档 → 负责人 / 管理员；
    # 已归档 → 仅教研 / 学院 / 超管且必须在「修改中」）。逐行细化看 `versions[].can_edit_form`。
    # 维护档案 / 手工档案恒 False（无「表格清单」概念）。
    can_edit_form: bool = False

    # Phase 91b 5：协作人「确认」入口（详情抽屉右上角主操作）
    #   - 仅 CONTRIBUTOR 且本人尚未 ready 时 True；负责人恒 False
    #   - 与 mark_member_ready() 的前置校验同源（负责人 / 已 ready 都会被它 400）
    can_confirm_member: bool = False
    member_id: int | None = None
    # Phase 91b 6（乙）：不能确认时的原因（前端据此 disabled + tooltip）
    confirm_blocked_reason: str | None = None
    can_delete_version: bool = False
    # 2026-11-17：**重新打开**（已归档 → 草稿）能力位 —— 前端据它显隐详情抽屉的「重新打开」。
    # 判定与服务层 `archive_service.reopen_archive()` 闸门**同源**（`can_reopen_archive`）：
    # 已归档 ∧ 不在「修改中」∧ 未删除 ∧（超管，或持 `archive:reopen` 且落在默认数据范围）。
    # `reopen_blocked_reason` 只在「状态不允许」时下发（前端 disabled + tooltip）。
    can_reopen: bool = False
    reopen_blocked_reason: str | None = None
    # 2026-11-17：「认领到本室」能力位 —— 教研室主任把**院系级未分配**档案拉到本室。
    # 与服务层 `can_claim_archive()` 同源；`claim_blocked_reason` 给出不可认领的原因。
    can_claim: bool = False
    claim_blocked_reason: str | None = None
    # Phase 99 §5：**版本**删除裁决**下发位**（`direct` / `review` / `deny`）—— 前端只读本字段，
    # 禁止自拼角色 / 权限码规则；「归档文件」页签删除按钮的渲染与确认文案都由它决定。
    # 档案级取值 = `archive_entry_service.version_delete_mode(principal, archive)`，
    # 与「项目档案文件版本删除」（`delete_version`）的服务层闸门**同一真源**；
    # 材料行的逐行取值同名字段见 `_entry_reads` —— 那个是**材料**口径，可出现 `draft_direct`。
    # `can_delete_version` 与 `delete_mode != 'deny'` **等值**（旧布尔位保留，不破既有前端断言）。
    delete_mode: str = "deny"
    # Phase 83 §2.1：归档后修改的**提交资格** ——「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）
    # **且本人就是申请人**（`review_submitter_id`）。与 `archive_service.can_submit_amend()`
    # （服务层闸门）**同源**，是填报页「提交审核 / 提交」按钮的唯一显隐依据。
    # 2026-10-07：此前前端只按 `review_kind` 给「提交修改」按钮、不看人 →
    # 非申请人点了必 403（后端 40300/40301 被前端统一显示成「无权限访问该资源」）。
    can_submit_amend: bool = False
    # Phase 102 §4.2：归档后修改的**状态位 + 废弃资格**（两段式第二段「提交 / 废弃」的显隐依据）：
    #   - `has_pending_amend`：档案是否处于「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）——
    #     **纯档案状态位**，与登录人无关；
    #   - `can_discard_amend`：能否**废弃**本轮修改（= 提交口径同源：修改中 + 本人是申请人）。
    #   详情主按钮「提交修改 / 提交修改并审核」读 `has_pending_amend && can_submit_amend`。
    has_pending_amend: bool = False
    can_discard_amend: bool = False
    # Phase 96 §4.7：能否**丢弃**这份「从未提交过的草稿」（物理删、不留记录）。
    # 与 `archive_service._can_discard_draft()`（服务层闸门）**同源** —— 前端据此
    # 决定「关闭详情」时是否弹「放弃并离开」确认框（见 docs/phase96-*.md §3）。
    can_discard_draft: bool = False
    # Phase 99 §4：档案级审核链（**读模型**）—— 前端「提交审核 / 提交并归档」文案的**唯一**依据。
    # 取值来自 `archive_service.archive_review_state()`：
    #   - 提交人回落链 = `review_submitter_id` → `responsible_user_id` → `uploader_id`；
    #   - `requires_review` ⇔ `reviewer_count > 0`。
    # 取代「按当前登录人的 `fetchMyReviewers('ARCHIVE')` 猜」—— 查看别人的档案时那是不准的。
    # ⚠️ 仅**展示**用；提交时仍由 `submit_archive()` / `owner_submit_project()` 终判。
    reviewer_count: int = 0
    requires_review: bool = False
    # Phase 100 §1：协作人「**取消确认**」入口 —— 与 `unconfirm_project_member()` 的前置校验
    # **同源**：项目档案 + 本人 CONTRIBUTOR + 成员已 `ready` + 档案 `draft` / `rejected`。
    # `unconfirm_blocked_reason` 只在「状态不允许」时下发（前端 disabled + tooltip）。
    can_unconfirm_member: bool = False
    unconfirm_member_id: int | None = None
    unconfirm_blocked_reason: str | None = None
    # Phase 100 §4：**整档下载**能力位 —— `draft` / `rejected` 恒 False（并给原因），
    # `submitted` / `archived` 且数据范围通过时为 True。
    # 唯一真源 = `archive_service.can_download_archive()`，与 `download` /
    # `bundle-download` / `batch-download` 三处服务层闸门**同源**。
    can_download: bool = False
    download_blocked_reason: str | None = None
    # Phase 107：**整档「提交」的阻塞原因**（`None` = 可提交）——
    # 只对**维护档案**、且**只在当前用户有提交资格**时装配
    # （`archive_entry_service.can_submit_maintenance`：`draft` / `rejected` + `lifecycle_status=active`
    # + 不在 `review_kind` 审核链上），其余情况保持默认。
    # 文案由 `archive_entry_service.submit_maintenance_blocked_reason()` **唯一产出** ——
    # 与 `POST /archives/{id}/submit-maintenance` 的 400 **同一函数**，禁止前端另抄一份。
    # 前端据此把「提交」按钮 `disabled` + tooltip（不再「点了才 400」）。
    submit_maintenance_blocked_reason: str | None = None
    # Phase 107：**未填写的材料 id**（表格材料里 `revision_count == 0` 的那些）——
    # 直接复用 `maintenance_submit_precheck` 的 `missing_revision_ids`（不新造判据）；
    # 仅在 `submit_maintenance_blocked_reason` 非空时非空。材料清单据此**只**高亮命中的行。
    submit_maintenance_missing_entry_ids: list[int] = Field(default_factory=list)


class ArchiveAmendSubmitResult(BaseModel):
    """`POST /archives/{id}/amend-submit` 返回体（Phase 83 §2.1）。

    `approved`：**True = 无审核人免审直通、改动已生效**；**False = 已送审等待学院审核**。
    前端据它给两种反馈（「已提交，等待学院审核」/「已提交（免审），已生效」）。
    """

    archive: ArchiveDetail
    approved: bool


class DuplicateHint(BaseModel):
    """同 SHA-256 的既有文件提示。仅提示，不阻断保存，也不共享对象。"""

    file_id: int
    archive_id: int
    archive_no: str
    sha256: str


class ArchiveCreated(BaseModel):
    """新建档案返回体。"""

    archive_id: int
    version_id: int | None = None
    # 无文件（在线填表建档）时没有文件记录
    file_id: int | None = None
    conversion_status: str | None = None
    conversion_queued: bool = False
    task_recalculated: bool = False
    duplicate_hint: DuplicateHint | None = None
    # 在线填表建档：后端开好的实例 id，前端据此跳转填报（迁移 0027）
    form_instance_id: int | None = None


class ArchiveDeleteResult(BaseModel):
    """删除动作结果：直接删除 or 转入删除审核（2026-10-01）。"""

    archive_id: int
    deleted: bool
    review_requested: bool = False
    review_kind: str | None = None
    reviewers: list[int] = Field(default_factory=list)


class ArchiveBatchDeleteRequest(BaseModel):
    """批量删除已归档档案（软删除，可从“含已删除”恢复）。

    2026-12-04（用户口径「去掉单次最多删除50的限制」）：**取消 50 条上限**，
    只保留"至少 1 条 + 去重 + 正整数"的合法性校验。一次勾多少就删多少。
    """

    model_config = ConfigDict(extra="forbid")
    archive_ids: list[int] = Field(min_length=1)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("archive_ids")
    @classmethod
    def _unique_positive_ids(cls, value: list[int]) -> list[int]:
        cleaned = list(dict.fromkeys(int(item) for item in value))
        if any(item <= 0 for item in cleaned):
            raise ValueError("档案 ID 必须为正整数")
        return cleaned


class ArchiveBatchDeleteResult(BaseModel):
    """批量删除结果：仅统计本次成功软删除的已归档档案。"""

    deleted: int
    archive_ids: list[int] = Field(default_factory=list)

class ArchiveBatchPurgeRequest(BaseModel):
    """批量永久删除已软删除的档案。"""

    model_config = ConfigDict(extra="forbid")
    archive_ids: list[int] = Field(min_length=1, max_length=50)

    @field_validator("archive_ids")
    @classmethod
    def _unique_positive_ids(cls, value: list[int]) -> list[int]:
        cleaned = list(dict.fromkeys(int(item) for item in value))
        if any(item <= 0 for item in cleaned):
            raise ValueError("档案 ID 必须为正整数")
        return cleaned


class ArchiveBatchPurgeResult(BaseModel):
    purged: int
    archive_ids: list[int] = Field(default_factory=list)


class ArchiveRevokeRequest(BaseModel):
    """撤销档案：必须填写原因。"""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("撤销原因不能为空")
        return cleaned


class ArchiveReopenRequest(BaseModel):
    """重新打开已归档档案：原因可选，写进操作日志便于追溯。"""

    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip_reason_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ArchiveRevokeResult(BaseModel):
    archive_id: int
    status: str = "void"
    revoked: bool = True
    materials: int = 0
    assignments: int = 0


class ArchiveNoCheck(BaseModel):
    """档案编号即时校验结果。"""

    available: bool
    reason: str | None = None
    message: str | None = None


class PurgeResult(BaseModel):
    """永久删除结果。`cleanup_task_id` 为清理批次标识（Phase 10 起为异步任务 ID）。"""

    archive_id: int
    cleanup_task_id: str
    deleted_objects: int
    versions_removed: int


class ArchiveDiscardResult(BaseModel):
    """Phase 96 §4：丢弃「从未提交过的草稿」结果（物理删、不留记录）。

    Phase 163：`assignments` 是「撤销维护档案」一并物理删掉的配置条数
    （丢弃草稿恒为 0，形状不动）。
    """

    archive_id: int
    discarded: bool
    materials: int = 0
    files_removed: int = 0
    assignments: int = 0


class GrantItem(BaseModel):
    """单个授权条目。"""

    user_id: int = Field(ge=1)
    access_level: AccessLevel = AccessLevel.VIEW
    expires_at: dt.datetime | None = None


class GrantsReplace(BaseModel):
    """替换档案授权集合（8.16：extra=forbid——未知字段直接 422，不静默丢弃）。"""

    model_config = ConfigDict(extra="forbid")

    items: list[GrantItem] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _unique_users(self) -> Self:
        seen: set[int] = set()
        for item in self.items:
            if item.user_id in seen:
                raise ValueError("同一用户不能重复授权")
            seen.add(item.user_id)
        return self


class GrantRead(BaseModel):
    """授权条目（含用户展示信息）。"""

    id: int
    user_id: int
    username: str | None = None
    real_name: str | None = None
    role: str | None = None
    access_level: AccessLevel
    expires_at: dt.datetime | None = None
    granted_by: int
    granted_at: dt.datetime


class ResponsibilityRow(BaseModel):
    """负责人责任视图行。"""

    responsible_user_id: int
    real_name: str | None = None
    username: str | None = None
    college_id: int | None = None
    college_name: str | None = None
    department_id: int | None = None
    department_name: str | None = None
    archive_count: int = 0
    required_count: int = 0
    submitted_count: int = 0
    pending_count: int = 0


class ResponsibilityResult(BaseModel):
    """责任视图结果。"""

    year: int | None = None
    rows: list[ResponsibilityRow] = Field(default_factory=list)
    total: int = 0


class ArchiveRemindRequest(BaseModel):
    """催办当期档案（Phase 233）：只给档案 id，谁是负责人由服务端定。"""

    archive_ids: list[int] = Field(default_factory=list, description="要催办的档案 id（≤500）")
    note: str | None = Field(default=None, max_length=200, description="附加说明（可选）")
