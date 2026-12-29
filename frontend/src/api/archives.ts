import type { AxiosResponse } from 'axios'
import http from './http'
import { rethrowBlobError } from './blobError'
import type { ApiEnvelope, PageData } from './types'
import type { PreviewTicket } from './files'
import type { FormInstance } from './forms'
import { fileNameFromHeader } from '@/utils/download'

/** 档案列表行。 */
export interface ArchiveRow {
  id: number
  name: string
  archive_no: string
  category_id: number
  category_name: string | null
  /**
   * 2026-11-19（Phase 222）：栏目编码（`T02`）—— 用来下载该条目的 word 空白表模板
   * （`GET /archive-categories/{code}/template`）。老接口可能没有，故可空。
   */
  category_code?: string | null
  /** 该条目有没有 word 空白表模板（磁盘上没有就为 false，如 T39 教学任务书）。 */
  has_template?: boolean
  college_id: number
  college_name: string | null
  department_id: number
  department_name: string | null
  year: number
  responsible_user_id: number | null
  responsible_name: string | null
  responsible_role?: string | null
  uploader_id: number | null
  uploader_name: string | null
  uploader_role?: string | null
  /** 2026-10-05：实际提交人（审核链申请人）——项目档案由负责人提交时 ≠ 上传人（建档人） */
  submitter_id?: number | null
  submitter_name?: string | null
  submitter_role?: string | null
  task_item_id: number | null
  /** 2026-09-30：ANNUAL=年度任务 / ADHOC=临时任务；null=手工上传（旧口径，仅供兼容） */
  task_kind: string | null
  /**
   * Phase 54：档案生成来源（唯一口径）
   * manual 手工上传 / maintenance 维护生成 / project 项目生成
   */
  source?: string | null
  review_kind?: string | null
  /** Phase 34：MAINTENANCE=维护档案 / PROJECT=项目档案，两类共用 archive 表 */
  archive_type?: string | null
  status: string
  /**
   * 2026-11-17：分配状态。`unassigned` = 院系级公共池（院系保存、尚未下发教研室），
   * 列表状态列显示「未分配」，本院教研室主任可认领到本室。
   */
  assign_status?: 'assigned' | 'unassigned'
  current_version_id: number | null
  /** 列表「转换」列直接读当前版本状态（服务端批量装配）。 */
  current_version_status?: string | null
  current_version?: {
    id: number
    version_no: number
    file_name: string
    file_type: string
    file_id?: number | null
    conversion_status: string | null
    conversion_error?: string | null
  } | null
  created_at: string
  updated_at?: string | null
  deleted_at?: string | null
  /**
   * Phase 195：档案中心「删除」能力位。仅已归档、未删除且通过后端
   * `can_delete_archived_archive()` 的档案为 true；草稿等业务中档案不开放删除。
   */
  can_delete?: boolean
  /** Phase 195：direct=直接软删；review=教研发起的 ARCHIVE_DELETE 审核。 */
  delete_mode?: 'direct' | 'review' | 'deny'
  delete_blocked_reason?: string | null
  /** 已软删除档案是否允许永久删除（学院本院 / 超管 + archive:purge）。 */
  can_purge?: boolean
  /** Phase 191：未归档档案的撤销能力位；普通删除不再是业务入口。 */
  can_revoke_archive?: boolean
  revoke_blocked_reason?: string | null
  /**
   * Phase 168：卡片「下载」（整档 ZIP）能力位 —— 与后端 `can_download_archive()`
   * 同一真源（状态闸 draft + 数据范围闸）。前端**不再**自己判 `status === 'draft'`。
   */
  can_download?: boolean
  /** 置灰原因（后端下发的中文串），作按钮 `title`。 */
  download_blocked_reason?: string | null
}

/** 档案详情。 */
export interface ArchiveDetail extends ArchiveRow {
  /** Phase 91b 5：协作人「确认」能力位（后端下发，前端只用不重算）。 */
  can_confirm_member?: boolean
  member_id?: number | null
  /** Phase 91b 6（乙）：不能确认时的原因，前端据此 disabled + 提示。 */
  confirm_blocked_reason?: string | null
  description: string | null
  deleted_at: string | null
  versions: ArchiveVersionRow[]
  task_item?: { id: number; item_no: number; title: string; status: string } | null
  has_online_form?: boolean
  /**
   * Phase 76 §2.3：该档案**是否配置了在线表格**（决定「材料清单」页签显隐）。
   * 维护档案按 `series_key` 的 `:form=N` 判（**不**按「已有材料带表」，否则自锁）。
   */
  has_form?: boolean
  /**
   * Phase 67：档案级**能力位**（后端在 `GET /archives/{id}` 装配）——
   * 前端只读这些字段决定按钮显隐，不再拼角色 / 权限码
   * （口径见 `docs/phase67-archive-detail-ia-v2.md` §6.1）。
   *
   * 注意：其余写操作返回体保持默认 `false`；前端写后统一重拉详情，不依赖写返回体。
   */
  can_edit_metadata?: boolean
  can_submit_project?: boolean
  can_revoke_archive?: boolean
  revoke_blocked_reason?: string | null
  can_manage_archive?: boolean
  can_review_archive?: boolean
  /**
   * 2026-11-17：「重新打开」能力位 —— 把**已归档**档案退回草稿直接编辑
   * （与「申请修改」不同：不产生新版本、不走审核，改完需重新提交归档）。
   * 与后端 `archive_service.can_reopen_archive()` 同一真源，前端不重算角色。
   */
  can_reopen?: boolean
  /** 不能重开的原因（后端中文串），作按钮 `title`。 */
  reopen_blocked_reason?: string | null
  /**
   * 2026-11-17：「认领到本室」能力位 —— 教研室主任把院系级未分配档案拉到本室
   * （`POST /archives/{id}/claim`）。与后端 `can_claim_archive()` 同一真源。
   */
  can_claim?: boolean
  claim_blocked_reason?: string | null
  /**
   * Phase 74 §3.2：能否给该档案**新增材料**（维护档案：管理员，或「负责人 + 未归档 +
   * 未过截止」）。顶部主操作「提交新材料」按它显隐。
   */
  can_add_entry?: boolean
  /**
   * Phase 76 §2.1：能否**尝试**整档「提交」（只看状态 + 身份，不设截止、不做三布尔前置）。
   * 前端据它决定顶部主操作「提交」的显隐 —— 不拼角色 / 权限码。
   * 取代 Phase 75 那个**从未装配**的 `can_submit_maintenance`（后端已移除该位）。
   */
  can_attempt_submit_maintenance?: boolean
  /**
   * Phase 74 §3.1：维护档案的**截止日期** = 该档案下全部材料 `max(deadline)`；
   * 全空 / 无材料 / 项目档案 → `null`（概览显示「未设截止」）。
   */
  deadline?: string | null
  /**
   * Phase 82 §2.1（后端 `ArchiveDetail.can_edit_form`）：能否进填报页改**至少一张**表
   * （项目档案；OWNER 全可 / CONTRIBUTOR 限 `assigned_scope`）。逐行细化看
   * `versions[].can_edit_form`。Phase 88 §2.5：「归档文件」页签行内「修改」按行内能力位显隐。
   */
  can_edit_form?: boolean
  /**
   * Phase 82 §2.1（后端 `ArchiveDetail.can_delete_version`）：能否删「表格清单」里的版本。
   * Phase 99 §5 起与**版本口径**的 `delete_mode !== 'deny'` **等值**（保留旧位不破既有前端断言）。
   * 当前版本后端不可删（400）。维护档案 / 手工档案恒 `false`。
   */
  can_delete_version?: boolean
  /**
   * Phase 99 §5（后端 `ArchiveDetail.delete_mode`）：**版本**删除裁决下发位 ——
   * `direct`（立即真删，不可恢复）/ `review`（登记待删，进档案级审核，通过才真删）/
   * `deny`（无删除权，**不渲染**删除按钮）。
   *
   * ⚠️ 档案级**只有**这三档：`draft_direct` 是**材料行**的档（见 `api/archiveEntries.ts`），
   * 草稿档案下材料可直删、**文件版本仍不可删**。前端**只读**本字段，
   * **禁止**用角色 / 权限码自拼删除规则。
   * 判据单一真源 = 后端 `archive_entry_service.version_delete_mode`。
   */
  delete_mode?: 'direct' | 'review' | 'deny'
  /**
   * Phase 96 §4.7：能否**丢弃**这份「从未提交过的草稿」（物理删、不留记录）。
   * 与后端 `_can_discard_draft()`（服务层闸门）**同源**；详情关闭时据此弹确认框。
   */
  can_discard_draft?: boolean
  /**
   * Phase 102 §4.2：归档后修改（amend）三能力位（后端 `_archive_capabilities` 装配）：
   * - `has_pending_amend`：档案是否处于「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）
   *   —— **纯档案状态位**，与登录人无关；
   * - `can_submit_amend`：能否**提交**本轮修改（修改中 + 本人是申请人）；
   * - `can_discard_amend`：能否**废弃**本轮修改（与提交口径同源）。
   * 详情主按钮「提交修改并审核 / 提交修改」读 `has_pending_amend && can_submit_amend`。
   */
  has_pending_amend?: boolean
  can_submit_amend?: boolean
  can_discard_amend?: boolean
  /**
   * Phase 99 §4（后端 `ArchiveDetail.reviewer_count` / `requires_review`）：
   * **档案级审核链**读模型 —— 「提交**这份**档案会不会进审核」。
   *
   * 提交人回落链 = `review_submitter_id` → `responsible_user_id` → `uploader_id`；
   * `requires_review ⇔ reviewer_count > 0`。
   *
   * ⚠️ 取代「用**当前登录人**的 `fetchMyReviewers('ARCHIVE')` 猜」—— 查看别人的档案时
   * 那个答案属于**看的人**，不是**这份档案**。前端只用本字段决定「提交审核 / 提交并归档」。
   * 最终裁决仍在后端 `submit_archive()` / `owner_submit_project()`。
   */
  reviewer_count?: number
  requires_review?: boolean
  /** Phase 100 §1：协作人**取消确认**能力位 / 成员 id / 阻止原因（后端下发）。 */
  can_unconfirm_member?: boolean
  unconfirm_member_id?: number | null
  unconfirm_blocked_reason?: string | null
  /**
   * Phase 100 §4：**整档下载**能力位 —— `draft` 恒 `false`（并给原因），
   * `submitted` / `archived` 且数据范围通过时为 `true`。唯一真源 = 后端
   * `archive_service.can_download_archive()`（与 `download` / `bundle-download` /
   * `batch-download` 三处服务层闸门同源）。前端据此置灰「整档下载」。
   */
  can_download?: boolean
  download_blocked_reason?: string | null
  /**
   * Phase 107：**整档「提交」的阻塞原因**（`null` = 可提交）。
   *
   * 只对**维护档案**、且只在当前用户**有提交资格**时由后端装配
   * （`can_attempt_submit_maintenance` 等价判据）；其余情况为 `null`。
   * 文案与 `POST /archives/{id}/submit-maintenance` 的 400 **同一函数**产出
   * （`archive_entry_service.submit_maintenance_blocked_reason`）—— 前端**不要**另写一份。
   * 有值 → 「提交」按钮 `disabled` + tooltip 显示本字段。
   */
  submit_maintenance_blocked_reason?: string | null
  /**
   * Phase 107：**未填写的材料 id**（表格材料里 `revision_count === 0` 的那些）。
   * 只在 `submit_maintenance_blocked_reason` 非空时非空；材料清单据此**只**高亮命中的行
   * （无此字段时前端回落本地规则：`form_id` 非空 + `revision_count === 0`）。
   */
  submit_maintenance_missing_entry_ids?: number[]
}

/**
 * Phase 154 第 2 批：**附件 API 已整体下线** —— 档案级附件列表（`/archives/{id}/attachments`）
 * 与「按材料」附件清单（`/archives/{id}/entry-attachments`）两条端点均已从后端移除，
 * 前端对应的行模型（`ArchiveAttachmentRow` / `ArchiveEntryAttachmentRow`）一并删除。
 *
 * 材料只剩两类：在线表格材料（内容在实例里）+ 文件材料（一份材料 = 一个文件，
 * 正文由 `GET /archive-entries/{id}/material-file` 读取）。
 */

export interface ArchiveVersionRow {
  /** 2026-10-05：来源表单实例 id（表格清单按它去重：一张表一行）。 */
  form_instance_id?: number | null
  id: number
  archive_id: number
  version_no: number
  file_name: string
  file_size: number
  file_type: string
  md5: string
  uploader_id: number
  uploader_name: string | null
  uploader_role?: string | null
  file_id: number | null
  conversion_status: string | null
  conversion_error: string | null
  pdf_file_id: number | null
  is_current: boolean
  remark: string | null
  created_at: string
  /**
   * Phase 82 §2.4（后端 `VersionBrief.can_edit_form`）：**逐行**「能否进填报页改这张表」。
   * 项目档案由 `form_service.project_version_capabilities` 装配（OWNER 全可 /
   * CONTRIBUTOR 限 `assigned_scope`）；维护档案恒 `false`。
   * 消费方 = **材料清单展开行**的「修改」入口（Phase 105 起原「归档文件」页签已退役）。
   */
  can_edit_form?: boolean
}

export interface ArchiveGrant {
  id: number
  user_id: number
  username?: string | null
  real_name?: string | null
  role?: string | null
  access_level: 'VIEW' | 'EDIT' | 'DOWNLOAD'
  expires_at: string | null
}

export interface ArchiveNoCheck {
  available: boolean
  reason: string | null
  message: string | null
}

/** 档案流转时间轴条目（Phase 23 阶段三 3.3）。 */
export interface ArchiveTimelineEntry {
  id: number
  operation_type: string
  operator_name: string
  operator_role?: string | null
  result: string
  detail: Record<string, unknown> | null
  created_at: string
}

/** 档案搜索参数（对齐后端 Query 定义）。 */
export interface ArchiveQuery {
  keyword?: string
  archive_no?: string
  college_id?: number
  department_id?: number
  category_id?: number
  year?: number
  responsible_user_id?: number
  uploader_id?: number
  file_type?: string
  status?: string
  /**
   * 2026-11-17：分配状态筛选 —— `unassigned` = 院系级公共池（待教研室认领）。
   * 与 `status` **正交**，两者可同时生效。
   */
  assign_status?: 'assigned' | 'unassigned'
  source?: string
  /** Phase 34：MAINTENANCE=维护档案 / PROJECT=项目档案 */
  archive_type?: string
  /**
   * Phase 327（档案检查页）：`college` = 院系档案（`department_id == college_id`）、
   * `department` = 教研室档案。
   */
  scope_kind?: 'college' | 'department'
  /**
   * Phase 346（档案检查）：按检查评级筛选。
   * `unrated` = 还没打分；`A/B/C/D` = 只看该等级。
   */
  check_level?: 'unrated' | 'A' | 'B' | 'C' | 'D'
  conversion_status?: string
  include_deleted?: boolean
  created_from?: string
  created_to?: string
  sort_by?: string
  sort_order?: 'asc' | 'desc'
  page?: number
  page_size?: number
}

/**
 * Phase 54：档案生成来源**唯一口径**（前端不再出现「年度任务 / 临时任务 / 任务生成」）。
 *
 * ```text
 * manual       手工上传   用户自己主动上传的档案
 * maintenance  维护生成   由维护档案配置生成
 * project      项目生成   由项目档案流程生成
 * ```
 */
export const ARCHIVE_SOURCES = [
  { value: 'manual', label: '手工上传' },
  { value: 'maintenance', label: '维护生成' },
  { value: 'project', label: '项目生成' },
] as const

export function archiveSourceLabel(source: string | null | undefined): string {
  return ARCHIVE_SOURCES.find((item) => item.value === source)?.label ?? '手工上传'
}

export interface ArchiveCreatePayload {
  name: string
  /** Phase 39：编号由后端生成；只有超管填了才会被采用（其余角色忽略后重新生成） */
  archive_no?: string
  /**
   * Phase 92 §A：只接受 `'PROJECT'`（项目档案）或 `''`/undefined（手工档案，
   * 不传该字段、后端落默认值）；维护档案只由维护链生成，后端对 MAINTENANCE 直接 400。
   */
  archive_type?: 'PROJECT' | ''
  /**
   * Phase 96 §0-2：「不要表格」建档传 `ATTACHMENT_ONLY`（建无表项目档案）。
   * 不传则沿用库默认（`FORM_AND_ATTACHMENT`）。
   */
  archive_mode?: 'FORM_ONLY' | 'ATTACHMENT_ONLY' | 'FORM_AND_ATTACHMENT' | null
  /** Phase 54：在线填表建档时栏目由所选表格带出，可留空由后端解析 */
  category_id?: number | null
  college_id: number
  /** Phase 54：学院管理员可以不选教研室（后端兜底到学院节点） */
  department_id?: number | null
  year: number
  responsible_user_id: number
  task_item_id?: number | null
  description?: string | null
  remark?: string | null
  /**
   * 文件（上传通道必填）。2026-10-02 起支持「在线填表建档」：
   * 不传 file 而传 form_id 时后端直接开表实例，不再要求文件。二者恰有其一。
   */
  file?: File | null
  /** 在线填表建档：选中的表 id（手工通道）。 */
  form_id?: number | null
  /** 在线填表建档：表所属学期（0 全学年 / 1 第一学期 / 2 第二学期）。 */
  term?: number | null
}

/** 新建档案返回体（含在线填表建档返回的实例 id，供前端跳转填报）。 */
export interface ArchiveCreated {
  archive_id: number
  version_id: number | null
  file_id: number | null
  conversion_status: string | null
  conversion_queued?: boolean
  task_recalculated?: boolean
  form_instance_id: number | null
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

export async function searchArchives(query: ArchiveQuery = {}): Promise<PageData<ArchiveRow>> {
  const response = await http.get<ApiEnvelope<PageData<ArchiveRow>>>('/archives', { params: query })
  return unwrap(response.data)
}

/**
 * 档案状态汇总（Phase 246）：工作台指标卡与档案中心**同一套筛选条件**下的条数。
 *
 * 后端不是另写一套统计 SQL，而是把 `/archives` 的条件逐个状态各 count 一次，
 * 所以「工作台卡片」与「档案中心 共 N 条」不可能漂。
 *
 * `year` 要与档案中心默认视图一致（当前学年），否则卡片和列表就是两个范围。
 */
export interface ArchiveStatusSummary {
  year: number | null
  archive_type: string | null
  total: number
  draft: number
  submitted: number
  archived: number
  /** 派生口径：draft + submitted + rejected（与档案中心「未归档」筛选项同一个值） */
  unarchived: number
}

export async function fetchArchiveStatusSummary(params: {
  year?: number | null
  archive_type?: 'MAINTENANCE' | 'PROJECT'
  include_deleted?: boolean
} = {}): Promise<ArchiveStatusSummary> {
  const response = await http.get<ApiEnvelope<ArchiveStatusSummary>>('/archives/status-summary', {
    params,
  })
  return unwrap(response.data)
}


/**
 * Phase 75 §2.2：**整档「提交」**（维护档案免审直通归档）。
 *
 * 逐条材料生成 `submit` 版本 + 归档 PDF，档案 → `archived`；**幂等**
 * （已归档时后端返回 200 + 当前详情，不重复生成）。
 * 不复用 `PATCH /archives/{id}` —— 那条是项目档案的状态流转闸门。
 */
/**
 * 复制上一年度档案（Phase 266）：把上一年同栏目档案的内容 / 文件补进当前档案里**还空着**的材料。
 *
 * 后端只补空材料（已有内容或已有附件的跳过），所以可以放心点第二次 —— 不会覆盖。
 */
export interface CopyPreviousYearResult {
  source_archive_id: number
  source_year: number
  source_archive_no: string
  copied_items: number
  copied_contents: number
  copied_attachments: number
  skipped_items: number
}

/** 汇总教研室档案的结果（Phase 273）。 */
export interface AggregateDepartmentsResult {
  source_count: number
  merged_archives: number[]
  skipped_archives: number[]
  merged_rows: number
  merged_files: number
}

/**
 * 汇总各教研室的同类档案（Phase 273）：把本院同栏目、同学年、其它教研室的**已填**内容与文件
 * **追加**进这份院系级档案。已汇总过的源档案会跳过（幂等）。
 */
export async function aggregateDepartments(archiveId: number): Promise<AggregateDepartmentsResult> {
  const response = await http.post<ApiEnvelope<AggregateDepartmentsResult>>(
    `/archives/${archiveId}/aggregate-departments`,
  )
  return unwrap(response.data)
}

export async function copyPreviousYearArchive(archiveId: number): Promise<CopyPreviousYearResult> {
  const response = await http.post<ApiEnvelope<CopyPreviousYearResult>>(
    `/archives/${archiveId}/copy-previous-year`,
  )
  return unwrap(response.data)
}

export async function submitMaintenanceArchive(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/submit-maintenance`,
  )
  return unwrap(response.data)
}

/** 按档案反查原表实例（用于编辑原表）。 */
/**
 * 按档案打开原表实例。
 *
 * 2026-10-05：一个档案可能有多张表 → 传 `formInstanceId` 打开**指定那张**；
 * 不传仍取第一张（旧行为不变）。
 */
export async function openArchiveFormInstance(
  archiveId: number,
  formInstanceId?: number | null,
): Promise<Record<string, unknown>> {
  const response = await http.get<ApiEnvelope<Record<string, unknown>>>(
    `/archives/${archiveId}/form-instance`,
    { params: formInstanceId ? { form_instance_id: formInstanceId } : undefined },
  )
  return unwrap(response.data)
}

/**
 * 审核员查看档案下的在线表格（清单口径）。
 *
 * `onlyChanged`（默认 `true`）→ `only_changed=true`：只列**本次改过的表**（Phase 90 §2.5.1）；
 * 项目档案归档审核要核对全量材料 → 调用方传 `false`。
 */
export async function listArchiveReviewFormInstances(
  archiveId: number,
  onlyChanged = true,
): Promise<FormInstance[]> {
  const response = await http.get<ApiEnvelope<FormInstance[]>>(
    `/archives/${archiveId}/review-form-instances`,
    { params: { only_changed: onlyChanged } },
  )
  return unwrap(response.data)
}

/**
 * 审核弹窗的**材料行**（Phase 154 §4.3）。
 *
 * 一条材料一行，`material_type` 只有 `FORM`（在线表格）/ `FILE`（文件材料）两类；
 * `change_type` 仅「归档后修改」有意义（其它类型恒 `UNCHANGED`）。
 */
export interface ReviewMaterialRow {
  material_id: number
  title: string | null
  /**
   * Phase 202：**材料编号**（`{工号}-{yyyyMMdd-HHmm}`，提交时生成）。同为空的材料
   * 只能靠它分辨 —— 表单名不是材料身份。
   */
  entry_no: string | null
  /** Phase 202：材料归属人（姓名 / 角色取自后端批量解析，前端不再自己查）。 */
  owner_user_id: number | null
  owner_name: string | null
  owner_role: string | null
  /** Phase 202：删除登记前的材料状态（仅 `DELETED` 行有值）。 */
  prev_status: string | null
  /** Phase 202：**材料稳定展示名**（后端统一生成：title → entry_no → 未命名材料 #id）。 */
  material_display_name: string
  material_type: 'FORM' | 'FILE'
  form_id: number | null
  form_no: string | null
  form_name: string | null
  form_instance_id: number | null
  change_type: 'ADDED' | 'MODIFIED' | 'DELETED' | 'UNCHANGED'
  file_name: string | null
  file_size: number | null
  revision_no: number | null
  preview_available: boolean
  status: string
}

/**
 * 审核弹窗材料清单（`GET /archives/{id}/review-materials`，Phase 154 §4）。
 *
 * 「归档后修改」只返回**发生变化 / 被删除**的材料（未变化的不铺满审核页）；
 * 归档提交返回全部材料；删除申请返回空列表（前端只显示删除说明）。
 */
export async function listArchiveReviewMaterials(
  archiveId: number,
): Promise<ReviewMaterialRow[]> {
  const response = await http.get<ApiEnvelope<ReviewMaterialRow[]>>(
    `/archives/${archiveId}/review-materials`,
  )
  return unwrap(response.data)
}

export async function openArchiveReviewFormInstance(archiveId: number): Promise<FormInstance> {
  const response = await http.get<ApiEnvelope<FormInstance>>(
    `/archives/${archiveId}/review-form-instance`,
  )
  return unwrap(response.data)
}

/** 审核员查看档案原件的预览票据。 */
export async function createArchiveReviewPreviewTicket(
  archiveId: number,
): Promise<PreviewTicket> {
  const response = await http.post<ApiEnvelope<PreviewTicket>>(
    `/archives/${archiveId}/review-preview-ticket`,
  )
  return unwrap(response.data)
}

/**
 * 取**历史版本**（`archive_revision`）渲染出的 PDF **Blob**（Phase 134：审核比对左栏用）。
 *
 * Phase 156 起与 `api/forms.ts::fetchRevisionPdfBlob` 是**同一个函数**（同一端点、
 * 同一种返回），这里只保留一个转出口给既有调用方（`TaskCenterView` 的并排对照），
 * 避免两处各写一份 `responseType: 'blob'` 的请求而悄悄漂移。
 * 首次约 5s（服务端渲染 + soffice），命中缓存毫秒；**不落**任何存储对象。
 */
export { fetchRevisionPdfBlob } from './forms'

/**
 * Phase 45：把「修改中」的归档档案**提交**（修改申请的第二段）。
 * 申请（`requestArchiveAmend`）只进入「修改中」，编辑完成后调本接口才真正提交。
 *
 * Phase 83 §2.1：后端**有审核人 → 送审**（`approved=false`）；**无审核人 → 免审直通**
 * （`approved=true`，改动立即生效）。前端据 `approved` 给两种反馈文案。
 */
export interface ArchiveAmendSubmitResult {
  archive: ArchiveDetail
  approved: boolean
}

export async function submitArchiveAmend(
  archiveId: number,
): Promise<ArchiveAmendSubmitResult> {
  const response = await http.post<ApiEnvelope<ArchiveAmendSubmitResult>>(
    `/archives/${archiveId}/amend-submit`,
  )
  return unwrap(response.data)
}

/**
 * Phase 102 §4.2/§5：**废弃**本轮「归档后修改」（两段式第一段撤销）——
 * 恢复修改前内容（本轮待删材料 / 版本按 `prev_status` 还原）并清除 review 状态。
 * 仅修改申请人本人可调（后端 `can_discard_amend()` 同源闸门，超管也不例外）。
 * 返回刷新后的详情（档案回到 `archived`、`review_kind` 清空）。
 */
export async function discardArchiveAmend(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/discard-amend`,
  )
  return unwrap(response.data)
}

/**
 * 催办当期档案（Phase 233）：输入**档案 id**，服务端按负责人合并成一人一条。
 *
 * 为什么不复用 `remindTaskItems`（任务项催办）：它要求 item 挂在 `archive_annual_task` 上，
 * 而台账档案 (`archive.task_item_id`) 多为空 —— 拿 item id 去催会整批 404。
 */
export interface ArchiveRemindResult {
  /** 实际发出的通知条数（按人合并后）。 */
  notified: number
  /** 命中的负责人个数。 */
  targets: number
  /** 因未分配 / 审核中 / 已归档被跳过的档案数。 */
  skipped_archives: number
  /** 全部命中当天去重键（今天已经催过）。 */
  deduplicated: boolean
}

export async function remindArchives(
  archiveIds: number[],
  note?: string | null,
): Promise<ArchiveRemindResult> {
  const response = await http.post<ApiEnvelope<ArchiveRemindResult>>('/archives/remind', {
    archive_ids: archiveIds,
    note: note?.trim() || null,
  })
  return unwrap(response.data)
}

export async function getArchive(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.get<ApiEnvelope<ArchiveDetail>>(`/archives/${archiveId}`)
  return unwrap(response.data)
}

/**
 * Phase 37：归档档案「修改申请」（教研室管理员发起，学院审核）。
 *
 * 后端 `POST /archives/{id}/amend-request`：只有已归档档案可申请；
 * 审核通过生成新版本（原版本保留），退回则回到申请人。
 */
export async function requestArchiveAmend(
  archiveId: number,
  payload: { reason: string; versionNote?: string | null; file?: File | null },
): Promise<ArchiveDetail> {
  const form = new FormData()
  form.append('reason', payload.reason)
  if (payload.versionNote) form.append('version_note', payload.versionNote)
  if (payload.file) form.append('file', payload.file)
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/amend-request`,
    form,
  )
  return unwrap(response.data)
}

export async function checkArchiveNo(
  archiveNo: string,
  collegeId?: number,
  excludeArchiveId?: number,
): Promise<ArchiveNoCheck> {
  const response = await http.get<ApiEnvelope<ArchiveNoCheck>>('/archives/archive-no/check', {
    params: { archive_no: archiveNo, college_id: collegeId, exclude_archive_id: excludeArchiveId },
  })
  return unwrap(response.data)
}

export async function createArchive(payload: ArchiveCreatePayload): Promise<ArchiveCreated> {
  const form = new FormData()
  form.append('name', payload.name)
  // Phase 37：编号由后端统一生成——留空即不传该字段，后端按规则生成
  // Phase 39：只有超管填的编号会被后端采用（并写审计），其余角色传了也会被忽略
  if (payload.archive_no) form.append('archive_no', payload.archive_no)
  if (payload.archive_type) form.append('archive_type', payload.archive_type)
  // Phase 54：在线填表建档的栏目由所选表格带出，可留空（后端解析）
  if (payload.category_id != null) form.append('category_id', String(payload.category_id))
  form.append('college_id', String(payload.college_id))
  // Phase 54：学院管理员可以不选教研室（不传该字段，后端归到学院节点）
  if (payload.department_id != null) form.append('department_id', String(payload.department_id))
  form.append('year', String(payload.year))
  form.append('responsible_user_id', String(payload.responsible_user_id))
  if (payload.task_item_id) form.append('task_item_id', String(payload.task_item_id))
  if (payload.description) form.append('description', payload.description)
  if (payload.remark) form.append('remark', payload.remark)
  // 文件与 form_id 二选一：在线填表建档时不带文件
  if (payload.file) form.append('file', payload.file)
  if (payload.form_id) form.append('form_id', String(payload.form_id))
  if (payload.term) form.append('term', String(payload.term))
  // Phase 96 §0-2：「不要表格」建档传 ATTACHMENT_ONLY（服务层据此放行无表路径）
  if (payload.archive_mode) form.append('archive_mode', payload.archive_mode)
  const response = await http.post<ApiEnvelope<ArchiveCreated>>('/archives', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return unwrap(response.data)
}

export async function updateArchive(
  archiveId: number,
  payload: Partial<ArchiveCreatePayload> & { status?: string },
): Promise<ArchiveDetail> {
  const body: Record<string, unknown> = { ...payload }
  delete body.file
  delete body.remark
  const response = await http.put<ApiEnvelope<ArchiveDetail>>(`/archives/${archiveId}`, body)
  return unwrap(response.data)
}

/** Phase 191：撤销未归档档案（唯一业务退出动作）。 */
export interface ArchiveRevokeResult {
  archive_id: number
  status: string
  revoked: boolean
  materials: number
  assignments: number
}

export async function revokeArchive(
  archiveId: number,
  reason: string,
): Promise<ArchiveRevokeResult> {
  const response = await http.post<ApiEnvelope<ArchiveRevokeResult>>(
    `/archives/${archiveId}/revoke`,
    { reason },
  )
  return unwrap(response.data)
}

/**
 * 2026-11-17：重新打开已归档档案 → 退回草稿（可直接编辑，改完重新提交归档）。
 * 仅超管与持 `archive:reopen` 的学院管理员可调；后端闸门 `reopen_archive()`。
 */
export async function reopenArchive(
  archiveId: number,
  reason?: string,
): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/reopen`,
    { reason: reason ?? null },
  )
  return unwrap(response.data)
}

/**
 * 2026-11-17：把**院系级未分配**档案认领到本室（教研室主任）。
 * 认领后归属改为本教研室、`assign_status` 转 `assigned`，此后只有本室可见可写。
 */
export async function claimArchive(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/claim`,
  )
  return unwrap(response.data)
}

/**
 * Phase 226（2026-11-19 用户口径）：**逐项分配** —— 把某份档案换给另一位老师。
 *
 * 只改负责人（后端连带同步 OWNER 成员行），不产生档案版本、不动审核语义；
 * 已作废 / 已删除 / 审核中的档案后端会拒绝（400），前端按钮也据此置灰。
 */
export async function assignArchive(
  archiveId: number,
  responsibleUserId: number,
): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/assign`,
    { responsible_user_id: responsibleUserId },
  )
  return unwrap(response.data)
}

/** 批量分配里「哪一条为什么没分出去」。 */
export interface ArchiveBatchAssignFailure {
  archive_id: number
  name: string | null
  reason: string
  code: number | null
}

/** 批量分配结果：成功 / 本来就是这个人（skipped）/ 失败，分开报。 */
export interface ArchiveBatchAssignResult {
  total: number
  assigned: number[]
  skipped: number[]
  failed: ArchiveBatchAssignFailure[]
}

/**
 * Phase 227（2026-11-19 用户口径）：**勾选多条 → 一次分给同一位老师**。
 *
 * 后端逐条尽力而为（每条独立 SAVEPOINT）：某条在审核中 / 已作废 / 未认领时
 * 只跳过那一条，其余照常完成，失败原因在 `failed` 里逐条回传。
 */
/** 批量取消分配的逐条结果（Phase 268）：与批量分配同构。 */
export interface ArchiveBatchUnassignResult {
  total: number
  unassigned: number[]
  skipped: number[]
  failed: { archive_id: number; name?: string | null; reason: string; code?: number | null }[]
}

/**
 * 批量取消分配（Phase 268）：把勾选的档案退回**未分配池**，之后可重新分配。
 *
 * 后端逐条尽力而为 —— 审核中 / 已作废 / 已有填报内容的会进 `failed`（带原因）。
 */
export async function batchUnassignArchives(
  archiveIds: number[],
): Promise<ArchiveBatchUnassignResult> {
  const response = await http.post<ApiEnvelope<ArchiveBatchUnassignResult>>(
    '/archives/batch-unassign',
    { archive_ids: archiveIds },
  )
  return unwrap(response.data)
}

/* ---------------------------------------------------------------- 备份 / 还原 */

/**
 * 下载档案备份包（Phase 279）：**自己数据范围内**的档案 + 材料 + 填报内容 + 附件原件，
 * 打成一个 ZIP（`manifest.json` + `files/…`）。
 */
export async function exportArchiveBackup(year?: number | null): Promise<Blob> {
  const response = await http.get<Blob>('/archives/backup/export', {
    responseType: 'blob',
    params: { year: year ?? undefined },
  })
  return response.data
}

export interface ArchiveRestoreResult {
  restored: string[]
  skipped: { archive_no: string; reason: string }[]
  files_written: number
}

/**
 * 导入备份包（Phase 279）：按 `archive_no` 判重（已存在跳过）、只还原自己范围内的，
 * 档案流程态统一还原为草稿。
 */
export async function restoreArchiveBackup(file: File): Promise<ArchiveRestoreResult> {
  const form = new FormData()
  form.append('file', file)
  const response = await http.post<ApiEnvelope<ArchiveRestoreResult>>(
    '/archives/backup/restore',
    form,
    { headers: { 'Content-Type': 'multipart/form-data' } },
  )
  return unwrap(response.data)
}

export async function batchAssignArchives(
  archiveIds: number[],
  responsibleUserId: number,
): Promise<ArchiveBatchAssignResult> {
  const response = await http.post<ApiEnvelope<ArchiveBatchAssignResult>>(
    '/archives/batch-assign',
    { archive_ids: archiveIds, responsible_user_id: responsibleUserId },
  )
  return unwrap(response.data)
}

/** 学年任务发布前的盘点（只读）：逐目标 + 合计。 */
export interface AnnualTaskTarget {
  department_id: number
  department_name: string | null
  /** `department_id === college_id` ⇒ 院系自己那套（负责人是院系管理员） */
  is_college: boolean
  total: number
  existing: number
  missing: number
  created: number
  skipped: number
}

export interface AnnualTaskPreview {
  year: number
  targets: AnnualTaskTarget[]
  total: number
  existing: number
  missing: number
}

/** 学年任务发布结果（幂等：重复发布只补缺口）。 */
export interface AnnualTaskPublishResult {
  year: number
  targets: AnnualTaskTarget[]
  total: number
  created: number
  skipped: number
  archive_ids: number[]
}

/**
 * 盘点「本学年 · 选中教研室（+ 院系本身）还缺多少项」。
 *
 * 2026-11-19 用户口径（第二轮）：发布人是**院系负责人**，一次覆盖本院多个教研室，
 * 因此入参是 `departmentIds` 列表 + `includeCollege` 开关，不是单个教研室。
 */
/** 学年任务可选栏目（Phase 277）：末级栏目清单，给「逐教研室选栏目」用。 */
export interface AnnualTaskCategory {
  id: number
  code: string | null
  name: string | null
  entry_mode: string | null
}

export async function fetchAnnualTaskCategories(): Promise<AnnualTaskCategory[]> {
  const response = await http.get<ApiEnvelope<AnnualTaskCategory[]>>(
    '/archives/annual-task/categories',
  )
  return unwrap(response.data)
}

/**
 * 每个教研室**各自做哪些栏目**（Phase 277）。
 *
 * 键是 department_id，值是 category_id 列表；**没给某个室 = 那个室做全部末级栏目**
 * （老口径），给了就只做列表里的那些 —— 解决"有的室做全部、有的室只做一部分"。
 */
export type AnnualTaskCategoryScope = Record<number, number[]>

export async function previewAnnualTask(
  year: number,
  departmentIds: number[],
  includeCollege = false,
  departmentCategories?: AnnualTaskCategoryScope,
): Promise<AnnualTaskPreview> {
  const response = await http.get<ApiEnvelope<AnnualTaskPreview>>('/archives/annual-task/preview', {
    params: {
      year,
      department_ids: departmentIds,
      include_college: includeCollege,
      // GET 不带 body，逐室栏目范围走 JSON 查询串（后端 `_parse_department_categories` 解析）
      department_categories: departmentCategories
        ? JSON.stringify(departmentCategories)
        : undefined,
    },
    // axios 默认把数组序列化成 `a[]=1&a[]=2`，FastAPI 的 list[int] Query 认的是重复 key
    paramsSerializer: { indexes: null },
  })
  return unwrap(response.data)
}

/**
 * 删除学年任务铺出来的**未填报草稿**（Phase 302）：只删本学年、`draft`、无填报痕迹的；
 * 软删，可恢复。返回 `{deleted, kept}`。
 */
export async function purgeAnnualTaskDrafts(
  year: number,
  dryRun = false,
): Promise<{ deleted: number; kept: number; archive_ids?: number[] }> {
  const response = await http.post<
    ApiEnvelope<{ deleted: number; kept: number; archive_ids?: number[] }>
  >('/archives/annual-task/purge-drafts', null, { params: { year, dry_run: dryRun } })
  return unwrap(response.data)
}

export async function publishAnnualTask(
  year: number,
  departmentIds: number[],
  includeCollege = false,
  departmentCategories?: AnnualTaskCategoryScope,
  options: { reassignExisting?: boolean } = {},
): Promise<AnnualTaskPublishResult> {
  const response = await http.post<ApiEnvelope<AnnualTaskPublishResult>>(
    '/archives/annual-task/publish',
    departmentCategories ? { department_categories: departmentCategories } : null,
    {
      params: {
        year,
        department_ids: departmentIds,
        include_college: includeCollege,
        reassign_existing: options.reassignExisting ?? false,
      },
      paramsSerializer: { indexes: null },
    },
  )
  return unwrap(response.data)
}

/** 删除结果：超管直接删；其余人转入「档案删除审核」（2026-10-01）。 */
export interface ArchiveDeleteResult {
  archive_id: number
  deleted: boolean
  review_requested: boolean
  review_kind?: string | null
  reviewers?: number[]
}

export async function deleteArchive(
  archiveId: number,
  reason?: string,
): Promise<ArchiveDeleteResult> {
  const response = await http.delete<ApiEnvelope<ArchiveDeleteResult>>(
    `/archives/${archiveId}`,
    { params: reason ? { reason } : undefined },
  )
  return unwrap(response.data)
}

/** 批量永久删除结果：只接受已软删除档案。 */
export interface ArchiveBatchPurgeResult {
  purged: number
  archive_ids: number[]
}

export async function batchPurgeArchives(
  archiveIds: number[],
): Promise<ArchiveBatchPurgeResult> {
  const response = await http.post<ApiEnvelope<ArchiveBatchPurgeResult>>(
    '/archives/batch-purge',
    { archive_ids: archiveIds },
  )
  return unwrap(response.data)
}
/** 批量删除结果：只接受已归档档案，接口为软删除。 */
export interface ArchiveBatchDeleteResult {
  deleted: number
  archive_ids: number[]
}

export async function batchDeleteArchives(
  archiveIds: number[],
  reason?: string,
): Promise<ArchiveBatchDeleteResult> {
  const response = await http.post<ApiEnvelope<ArchiveBatchDeleteResult>>(
    '/archives/batch-delete',
    {
      archive_ids: archiveIds,
      reason: reason || null,
    },
  )
  return unwrap(response.data)
}
/**
 * Phase 96 §4：「丢弃」一份**从未提交过的草稿**（物理删、**不留记录**）。
 *
 * `POST /archives/{archive_id}/discard-draft` —— 与 `DELETE /archives/{id}`
 * （软删、留记录、可恢复）**刻意分开**。后端护栏三条（`status=draft`、无
 * `archive_version`、无 `submit` 版本的 `archive_revision`）任一不满足 →
 * 400「该档案已提交、已归档，不能舍弃」；权限 = 超管 / 建档人本人。
 */
export interface ArchiveDiscardResult {
  archive_id: number
  discarded: boolean
  materials: number
  files_removed: number
}

export async function discardDraftArchive(archiveId: number): Promise<ArchiveDiscardResult> {
  const response = await http.post<ApiEnvelope<ArchiveDiscardResult>>(
    `/archives/${archiveId}/discard-draft`,
  )
  return unwrap(response.data)
}

/** Phase 141：自动清理的结果（`skipped` = 命中但判据不过 / 单条失败，均不打扰用户）。 */
export interface StaleDraftCleanupResult {
  discarded: number
  skipped: number
}

/**
 * Phase 141 §3：清掉**本人**「从未提交」的**手工草稿** —— 进「我的档案」时调一次。
 *
 * 只清本人 / 只清手工建档 / 只清从未提交；「修改中」（`ARCHIVE_AMEND_DRAFT`）**不清**。
 * **幂等**，无时间阈值（命中就清）；失败由调用方静默吞掉（下次进列表再清），
 * 因为这条路径**没有任何 UI** —— 删的是用户自己都没提交过的空草稿。
 */
export async function discardStaleDrafts(): Promise<StaleDraftCleanupResult> {
  const response = await http.post<ApiEnvelope<StaleDraftCleanupResult>>(
    '/archives/discard-stale-drafts',
  )
  return unwrap(response.data)
}

/** 档案流转时间轴（读审计日志；可见性同档案）。Phase 23 阶段三 3.3。 */
export async function getArchiveTimeline(archiveId: number): Promise<ArchiveTimelineEntry[]> {
  const response = await http.get<ApiEnvelope<ArchiveTimelineEntry[]>>(
    `/archives/${archiveId}/timeline`,
  )
  return unwrap(response.data)
}

/** 提交档案进入审核（draft → submitted）；提交 ≠ 归档。Phase 23 阶段三。 */
export async function submitArchive(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(`/archives/${archiveId}/submit`)
  return unwrap(response.data)
}

// Phase 31：撤归档确认接口 POST /archives/{id}/archive。
// 审核通过即归档完成，中间不存在「待归档」状态（见 docs/archive-status-rework.md）。

/** 审核档案：approve → archived；reject → draft（reject_reason 必填）。Phase 23 阶段三。 */
export async function reviewArchive(
  archiveId: number,
  payload: { action: 'approve' | 'reject'; reject_reason?: string | null },
): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(
    `/archives/${archiveId}/review`,
    payload,
  )
  return unwrap(response.data)
}

export async function restoreArchive(archiveId: number): Promise<ArchiveDetail> {
  const response = await http.post<ApiEnvelope<ArchiveDetail>>(`/archives/${archiveId}/restore`)
  return unwrap(response.data)
}

export async function purgeArchive(archiveId: number): Promise<Record<string, unknown>> {
  const response = await http.delete<ApiEnvelope<Record<string, unknown>>>(
    `/archives/${archiveId}/purge`,
  )
  return unwrap(response.data)
}

/**
 * 下载当前版本**原文件**（Phase 52 修复：文件名取后端 Content-Disposition ——
 * 原文件叫什么就存什么，不再硬编码 `.bin`；头缺失时回退调用方给的缺省名）。
 */
export async function downloadArchive(
  archiveId: number,
  fallbackName = `archive-${archiveId}`,
): Promise<{ blob: Blob; fileName: string }> {
  const response = await http.get(`/archives/${archiveId}/download`, { responseType: 'blob' })
  const blob = response.data as Blob
  const fileName = fileNameFromHeader(
    (response.headers?.['content-disposition'] as string | undefined) ?? undefined,
    fallbackName,
  )
  return { blob, fileName }
}

/**
 * Phase 100 §5：**整档 ZIP 下载**（`GET /archives/{id}/bundle-download`）。
 *
 * 与旧的 `downloadArchive`（只下一个当前版本文件）不同：本接口把整档打包成一个 ZIP
 * —— `manifest.json` + 负责人_姓名/材料名/current.pdf + 协作人_姓名/…，
 * **只含当前归档版本与当前附件**。填报中（draft）后端 403，
 * 前端在列表 / 详情处已置灰。
 */
export async function downloadArchiveBundle(
  archiveId: number,
  fallbackName = `archive-${archiveId}`,
): Promise<{ blob: Blob; fileName: string }> {
  let response: AxiosResponse<Blob>
  try {
    // Phase 167 §7：`silent` + 解包 —— 整档 404 / 403 的原文（如「该档案没有可下载的
    // 归档材料：材料 1105 无非空版本」）必须原样上屏，不能再落成「请求失败」。
    response = await http.get(`/archives/${archiveId}/bundle-download`, {
      responseType: 'blob',
      silent: true,
    })
  } catch (err) {
    return rethrowBlobError(err)
  }
  const blob = response.data as Blob
  const fileName = fileNameFromHeader(
    (response.headers?.['content-disposition'] as string | undefined) ?? undefined,
    `${fallbackName}.zip`,
  )
  return { blob, fileName }
}

/** 删除文件版本返回体（Phase 97 §3.6）：`pending=true` = 已登记待删（审核通过才真删）。 */
export interface DeleteArchiveVersionResult {
  archive_id: number
  version_id: number
  version_no: number
  deleted: boolean
  /** 教研走审核删除 → `true`（超管 / 学院直删 → 缺省）。 */
  pending?: boolean
  file_deleted?: boolean
  files_kept?: number[]
  deleted_files?: number
}

/**
 * **删除档案的一个文件版本**（Phase 97 §3.6 分级）。
 *
 * `DELETE /archives/{archive_id}/versions/{version_id}` —— 「归档文件」页签行内「删除」。
 * 权限由后端 `archive_entry_service.material_delete_mode` **单一真源**判定：
 * 超管（可跨院）/ 学院（本院）→ 立即真删；教研（本院本室 + 档案已归档）→ 登记待删
 * （返回体 `pending=true`，入档案级审核，通过才真删、退回则撤销待删标记）；教师 → 403。
 * **当前版本不可删**（后端 400，前端已置灰兜底）。
 */
export async function deleteArchiveVersion(
  archiveId: number,
  versionId: number,
): Promise<DeleteArchiveVersionResult> {
  const response = await http.delete<ApiEnvelope<DeleteArchiveVersionResult>>(
    `/archives/${archiveId}/versions/${versionId}`,
  )
  return unwrap(response.data)
}

export async function exportArchives(query: ArchiveQuery = {}): Promise<Blob> {
  const response = await http.get('/archives/export', { params: query, responseType: 'blob' })
  return response.data as Blob
}

export async function createArchivePreviewTicket(archiveId: number): Promise<PreviewTicket> {
  const response = await http.post<ApiEnvelope<PreviewTicket>>(
    `/archives/${archiveId}/preview-ticket`,
  )
  return unwrap(response.data)
}

export async function listGrants(archiveId: number): Promise<ArchiveGrant[]> {
  const response = await http.get<ApiEnvelope<ArchiveGrant[]>>(`/archives/${archiveId}/grants`)
  return unwrap(response.data)
}

export async function replaceGrants(
  archiveId: number,
  items: { user_id: number; access_level: string; expires_at?: string | null }[],
): Promise<ArchiveGrant[]> {
  const response = await http.put<ApiEnvelope<ArchiveGrant[]>>(`/archives/${archiveId}/grants`, {
    items,
  })
  return unwrap(response.data)
}
