/**
 * 教师档案维护链路接口（Phase 24，方案见 docs/maintenance-chain.md）。
 *
 * 口径提醒（D4）：本模块读数**只服务维护进度**，不接既有任务完成率 / 考核统计。
 * 维护项提交走既有手工档案通道（D2），前端因此不需要新的审核接口。
 */
import http from './http'
import type { ApiEnvelope } from './types'

export type OwnerLevel = 'TEACHER' | 'DEPARTMENT' | 'COLLEGE'
export type MaintenanceMode = 'ONLINE' | 'ATTACHMENT' | 'MIXED'
export type FrequencyOverride = 'annual' | 'semester' | 'on_change' | 'first' | 'na'

export interface FormEntry {
  id: number
  entry_code: string
  /** 关联的原表（archive_form）；业务上新建词条必须挂表，老数据可能为空 */
  form_id: number | null
  parent_entry_id: number | null
  title: string
  owner_level: OwnerLevel | null
  maintenance_mode: MaintenanceMode | null
  frequency_override: FrequencyOverride | null
  allow_online_fill: boolean
  allow_attachment: boolean
  default_required: boolean
  default_copies: number
  active: boolean
  source_note: string | null
  // ---- 后端关联带出的展示列（Phase 30）：前端不自行拼 ----
  form_no?: string | null
  form_name?: string | null
  form_type?: string | null
  topic_id?: number | null
  topic_name?: string | null
  parent_entry_code?: string | null
  parent_entry_title?: string | null
  /** frequency_override 为空时取原表周期 */
  effective_frequency?: string | null
  form_remark?: string | null
  /** 引用计数：> 0 时只能停用不能删 */
  ref_count?: { assignment: number; item: number }
}

/** 表格列表的排序口径（Phase 30）：一律自然序，不按字符串 */
export type FormEntryOwnerLevelFilter = OwnerLevel
export type MaintenanceModeFilter = MaintenanceMode
export type FrequencyFilter = FrequencyOverride

export type MaintenanceItemStatus =
  | 'pending'
  | 'submitted'
  | 'reviewing'
  | 'rejected'
  | 'completed'
  | 'archived'
  /**
   * Phase 64：维护档案年度记录新状态机（不再走审核）。
   * Phase 68：去掉 `locked`（确认只是状态标记，`finalized` 仍可编辑；
   * 存量 `locked` 由后端读时归一为 `finalized`）。
   */
  | 'draft'
  | 'finalized'
  | 'cancelled'

/**
 * Phase 64：逻辑档案下的**年度记录**摘要（一个长期维护档案挂多条）。
 *
 * `id` = `maintenance_item.id`，即年度记录 id（`/archive-entries/{id}` 的 `entry_id`）。
 */
export interface MaintenanceEntryBrief {
  id: number
  year: number
  term: number
  status: string
  revision_count: number
  current_revision_no: number | null
}

export interface MaintenanceItem {
  id: number
  assignment_id: number | null
  form_id: number | null
  form_version_id: number | null
  entry_id: number | null
  user_id: number
  year: number
  term: number
  status: MaintenanceItemStatus
  deadline: string | null
  submitted_at: string | null
  reviewed_at: string | null
  reject_reason: string | null
  archive_id: number | null
  /** 2026-10-05：关联档案编号（详情里「关联档案」显示）。 */
  archive_no?: string | null
  /** Phase 34：MAINTENANCE（维护档案）/ PROJECT（项目档案），决定教师端操作是「提交」还是「标记完成」 */
  archive_type?: string | null
  /**
   * Phase 78 §2.1：关联**档案**状态（`draft` / `submitted` / `archived` / `void`）。
   * 教师端「我维护中的档案 / 已归档」据此分流 —— 维护档案材料提交归档后
   * 从「我维护中」**移到「已归档」**，只出现一处。
   */
  archive_status?: string | null
  /** 档案实际归档时间，用于归档列表（维护项 reviewed_at 可能为空） */
  archived_at?: string | null
  /** Phase 34：仅项目档案成员有值（archive_member.id），「标记完成」接口需要它 */
  member_id?: number | null
  form_instance_id: number | null
  /** 2026-10-05：维护配置的说明（教师端列表展示）。 */
  remark?: string | null
  /** 派生：deadline 7 天内且未终态（不落库） */
  due_soon: boolean
  overdue: boolean
  form_no: string | null
  form_name: string | null
  entry_code: string | null
  /** Phase 64：同一逻辑档案下的**全部年度记录**（2026 / 2027 / …）。 */
  entries?: MaintenanceEntryBrief[]
  /** Phase 64：当前生效的年度记录 id（年度切换的默认选中项）。 */
  current_entry_id?: number | null
  /** Phase 47：项目档案展示用（维护档案为 null）—— 项目名称 / 负责人姓名 / 我在项目里的角色。 */
  project_name?: string | null
  /** 2026-12-23：材料标题（后端 `MaintenanceItemRead.title`，如「佐证材料」）。 */
  title?: string | null
  owner_name?: string | null
  member_role?: 'OWNER' | 'CONTRIBUTOR' | null
  /**
   * Phase 87 §2.1：**立项人**（发起人）—— 与「负责人」不同：
   * 项目档案 = 立项批次创建人（`task_batch.created_by`）；维护档案 = 维护配置创建人。
   * 历史数据取不到时为 null → 列表显示「—」（**不回填**）。
   */
  initiator_id?: number | null
  initiator_name?: string | null
  /** 立项人主角色码（SUPER_ADMIN / COLLEGE_ADMIN / DEPARTMENT_ADMIN / TEACHER），供 RoleTag 渲染。 */
  initiator_role?: string | null
  /**
   * Phase 168：**档案级**能力位 —— 教师端「已归档」卡片的「下载」「删除 / 申请删除」
   * 只读这几位（后端按当前页 `archive_id` 集合批量下发，前端不拼角色 / 权限码）。
   */
  can_download?: boolean
  download_blocked_reason?: string | null
  can_delete?: boolean
  /** `direct` →「删除」；`review` →「申请删除」；`deny` / 缺省 → 不渲染删除按钮。 */
  delete_mode?: 'direct' | 'review' | 'deny' | null
  delete_blocked_reason?: string | null
  /** Phase 207：档案页不提供撤销；仅维护配置中的管理员可撤销未归档档案。 */
  can_revoke_archive?: boolean
  revoke_blocked_reason?: string | null
}

export interface MaintenanceSummary {
  total: number
  pending: number
  submitted: number
  reviewing: number
  rejected: number
  completed: number
  archived: number
  due_soon: number
  overdue: number
}

export interface TaskBatch {
  id: number
  batch_no: string
  title: string
  year: number
  term: number
  college_id: number
  deadline: string | null
  status: string
  description: string | null
  created_by: number | null
  department_task_count: number
}

export interface DepartmentTask {
  id: number
  batch_id: number
  college_id: number
  department_id: number
  status: string
  deadline: string | null
  accepted_at: string | null
  accepted_by: number | null
}

export interface DepartmentTaskProgress {
  department_id: number
  status: string
  total_items: number
  done_items: number
  pending_items: number
}

export interface BatchProgress {
  batch_id: number
  department_count: number
  total_items: number
  done_items: number
  by_department: Record<string, DepartmentTaskProgress>
  today: string
}

export interface MaintenanceAssignment {
  id: number
  /** Phase 27：学院「直发个人」不挂教研室任务，故可为 null */
  department_task_id: number | null
  /** Phase 27：来源可审计（DEPARTMENT_CONFIG / COLLEGE_DIRECT / SYSTEM_FALLBACK） */
  source_type: string
  source_reason: string | null
  user_id: number
  /** Phase 49：可空 = 仅附件维护 */
  form_id: number | null
  form_version_id: number | null
  entry_id: number | null
  year: number
  term: number
  copies: number
  required: boolean
  deadline: string | null
  status: string
  /** Phase 49：说明（「修改配置」可改） */
  remark?: string | null
}

/** Phase 49：「目前维护中的档案」面板行。 */
export interface MaintenanceAssignmentRow {
  /**
   * Phase 92 §I.3（候选 A）：**可空** —— 「我是成员的项目档案下、未派发的材料」为**合成行**，
   * 没有 `maintenance_assignment` 记录；这类行不得渲染依赖 assignment_id 的「撤销」。
   * Phase 209：项目终态删除按 archive_id 调用项目记录接口，不受此字段限制。
   */
  assignment_id: number | null
  item_id: number | null
  item_status: string | null
  user_id: number
  user_name: string | null
  theme_code: string | null
  theme_name: string | null
  form_id: number | null
  /** 无表格（仅附件）时为 null */
  display_no: string | null
  form_name: string | null
  year: number
  term: number
  deadline: string | null
  copies: number
  required: boolean
  remark: string | null
  status: string
  archive_id: number | null
  /** Phase 209：档案本体状态（项目档案终态判断用）。 */
  archive_status?: string | null
  /** Phase 55：MAINTENANCE=维护档案（只填报） / PROJECT=项目档案（负责人才能提交）。 */
  archive_type?: string | null
  /** 项目档案成员角色：OWNER / CONTRIBUTOR（维护档案为 null）。 */
  member_role?: string | null
  /** 2026-10-05：项目名称与实际负责人姓名。 */
  project_name?: string | null
  owner_name?: string | null
  /** 2026-10-05：配置人（判断能不能自己撤销）。 */
  created_by?: number | null
  source_type?: string | null
  /**
   * Phase 87 §2.1：**立项人**（发起人）—— 与「负责人」不同：
   * 项目档案 = 立项批次创建人（`task_batch.created_by`）；维护档案 = 维护配置创建人。
   * 历史数据取不到时为 null → 列表显示「—」（**不回填**）。
   */
  initiator_id?: number | null
  initiator_name?: string | null
  /** 立项人主角色码（SUPER_ADMIN / COLLEGE_ADMIN / DEPARTMENT_ADMIN / TEACHER），供 RoleTag 渲染。 */
  initiator_role?: string | null
  /**
   * Phase 101 §A / Phase 148：撤销 vs「作废整个档案」三态（后端唯一真源，前端只读）——
   * 最后一条材料时「撤销」由后端自动升级为整档作废，不再形成死路。
   */
  live_material_count?: number
  can_cancel_assignment?: boolean
  cancel_blocked_reason?: string | null
  can_void_archive?: boolean
  /** submitted / archived / void 时的阻止原因（前端 tooltip）。 */
  void_blocked_reason?: string | null
  /** Phase 209：仅已归档 / 已撤销记录为 true；教研与学院管理员均可清理本人记录。 */
  can_delete_record?: boolean
}

/** Phase 49：查看弹窗的历史记录（审计流水）。 */
export interface AssignmentHistoryRow {
  log_id: number
  action: string
  operator_name: string | null
  detail: Record<string, unknown> | null
  created_at: string | null
}

export interface CollegeDirectResult {
  assignment_id: number
  item_id: number
  college_id: number
  department_id: number | null
  source_type: string
  notified_user: number
  notified_department: number[]
  department_task_created: boolean
}

/** Phase 27：学院维护统计（统计分析承接任务中心的大盘能力）。 */
export interface MaintenanceOverview {
  college_id: number | null
  /** 项目数按状态分桶；by_status 是原始明细，不进计数卡片。 */
  projects: Record<string, number> & { by_status?: Record<string, number> }
  departments: {
    department_id: number
    department_name: string
    department_task_count: number
    configured: number
    direct_configured: number
    items_total: number
    pending: number
    submitted: number
    reviewing: number
    rejected: number
    completed: number
    archived: number
    completion_rate: number
  }[]
  review: { reviewing: number; archived: number }
  items: { total: number; pending: number; done: number; completion_rate: number }
  sources: Record<string, number>
}

export async function fetchMaintenanceOverview(
  collegeId?: number | null,
  departmentId?: number | null,
): Promise<MaintenanceOverview> {
  const params: Record<string, number> = {}
  if (collegeId) params.college_id = collegeId
  if (departmentId) params.department_id = departmentId
  const response = await http.get<ApiEnvelope<MaintenanceOverview>>(
    '/statistics/maintenance/overview',
    { params: Object.keys(params).length ? params : undefined },
  )
  return unwrap(response.data)
}

export async function fetchMaintenanceTeachers(params: {
  year?: number | null
  college_id?: number | null
  department_id?: number | null
  keyword?: string | null
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
}): Promise<Page<MaintenanceTeacherRow>> {
  const response = await http.get<ApiEnvelope<Page<MaintenanceTeacherRow>>>(
    '/statistics/maintenance/teachers',
    { params },
  )
  return page(response.data)
}

export interface MaintenanceTeacherRow {
  user_id: number
  user_name: string
  department_id: number | null
  department_name: string | null
  items_total: number
  done: number
  completion_rate: number
  reviewing: number
  archived: number
}

interface Page<T> {
  items: T[]
  total: number
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

function page<T>(payload: ApiEnvelope<Page<T>> | Page<T>): Page<T> {
  return unwrap(payload)
}

/* ---------------------------------------------------------------- 表库词条 */

// Phase 35：表库词条前端入口下线（路由 / 菜单 / 页面文件 / 唯一读取端 listFormEntries 一并删除，
// 后端 form_entry 表 / API / 权限种子保留，留待死代码阶段清理）。
export async function createFormEntry(payload: {
  entry_code: string
  form_id: number
  parent_entry_id?: number | null
  title: string
  owner_level?: OwnerLevel | null
  maintenance_mode?: MaintenanceMode | null
  frequency_override?: FrequencyOverride | null
  allow_online_fill?: boolean
  allow_attachment?: boolean
  default_required?: boolean
  default_copies?: number
  active?: boolean
  source_note?: string | null
}): Promise<FormEntry> {
  const response = await http.post<ApiEnvelope<FormEntry>>('/maintenance/form-entries', payload)
  return unwrap(response.data)
}

export async function updateFormEntry(
  entryId: number,
  payload: {
    form_id?: number | null
    parent_entry_id?: number | null
    title?: string
    owner_level?: OwnerLevel | null
    maintenance_mode?: MaintenanceMode | null
    frequency_override?: FrequencyOverride | null
    allow_online_fill?: boolean | null
    allow_attachment?: boolean | null
    default_required?: boolean | null
    default_copies?: number | null
    active?: boolean | null
    source_note?: string | null
  },
): Promise<FormEntry> {
  const response = await http.put<ApiEnvelope<FormEntry>>(
    `/maintenance/form-entries/${entryId}`,
    payload,
  )
  return unwrap(response.data)
}

export async function deleteFormEntry(entryId: number): Promise<void> {
  await http.delete(`/maintenance/form-entries/${entryId}`)
}

/* ---------------------------------------------------------------- 学院任务 */

export async function listTaskBatches(params: {
  college_id?: number
  year?: number
  status?: string
  keyword?: string
  page?: number
  page_size?: number
} = {}): Promise<Page<TaskBatch>> {
  const response = await http.get<ApiEnvelope<Page<TaskBatch>>>('/maintenance/batches', {
    params,
  })
  return page(response.data)
}

// Phase 34（方案 §8.1）：旧「学院任务 / 教研室承接」链路的批处理新建/发布/改期/进度、
// department_task 承接与进度、学院直发、逐条 assignment 维护等前端包装**全仓零引用**
// （菜单已不挂、页面已不调），随 `views/MaintenanceBatchesView.vue` 与 `/maintenance/batches`
// 路由一并删除，避免后续又把旧流程接回来。对应后端端点保留到部署后再清（见方案 §8.1）。

/* ------------------------------------------------------- 教师维护配置 / 维护项 */

// Phase 34（方案 §8.1）：`createCollegeDirect` / `updateAssignment` 全仓零引用，
// 随旧页面删除，防止把旧链路接回项目档案流程；`listAssignments` 仍被页面使用，保留。
//
// Phase 43：`createAssignments` 重新启用 —— 「维护档案配置」用它生成日常维护项。
// 与旧用法的区别：`department_task_id` 可**不传**（走「无任务直配」，不依赖学院任务）。

/** 逐条「未重复下发」的说明（Phase 163A / 165：旧账只读，判重按 scope × 档案状态）。 */
export interface CreateAssignmentsBlocked {
  user_id: number
  form_id: number | null
  /** 后端给的口径文案（`maintenance_dedupe.blocking_scope_reason`），非空 */
  reason: string
  /** Phase 165：挡路的档案 —— 下面几个字段只用于显示现场，不参与判断 */
  archive_id?: number | null
  archive_status?: string | null
  archive_no?: string | null
  deadline?: string | null
}

export interface CreateAssignmentsResult {
  created: number
  /** 已废弃（Phase 163A）：复活移除，恒 0。 */
  revived?: number
  /** Phase 98 §2 自愈补建的条数（不算复活、不算 skipped）。 */
  repaired?: number
  skipped?: number
  /** 旧账已结束（已提交 / 已归档 / 已完成 / 已撤销）而**没有**重复下发的条数。 */
  blocked?: number
  blocked_details?: CreateAssignmentsBlocked[]
  items: number[]
}

/** 生成教师维护项。重复保存由后端幂等去重 —— 终态旧账记 `blocked`，不会被复活。 */
export async function createMaintenanceAssignments(payload: {
  department_task_id?: number | null
  /** 学院端配置时指定目标教研室；教研室端不传（固定本人教研室）。 */
  target_department_id?: number | null
  user_ids: number[]
  /** Phase 49：可选 —— 不选即「仅附件」维护档案。 */
  form_id?: number | null
  entry_id?: number | null
  year: number
  term?: number
  copies?: number
  required?: boolean
  deadline?: string | null
  status?: 'draft' | 'active'
  /** Phase 49：说明（「修改配置」可改）。 */
  remark?: string | null
}): Promise<CreateAssignmentsResult> {
  const response = await http.post<ApiEnvelope<CreateAssignmentsResult>>(
    '/maintenance/assignments',
    payload,
  )
  return unwrap(response.data)
}

// --------------------------------------------------------------------------
// Phase 171 V1：单教师批量配置器（状态快照）
// --------------------------------------------------------------------------

/**
 * 一张表的可配置状态（**后端唯一真源**，前端只渲染）。
 *
 * - `UNCONFIGURED` 从未配置（可选）
 * - `IN_PROGRESS` 有在办档案 / 未建档的未完成材料（不可选）
 * - `FINALIZED_NOT_ARCHIVED` 已提交 / 审核中 / 材料已定稿未建档（不可选）
 * - `ARCHIVED` 上一轮已归档（**可选**，开新周期）
 * - `VOID` 上一轮已作废（**可选**，开新周期）
 * - `BLOCKED_DATA` 已归档但材料没做完 / 状态异常（不可选，需先修复）
 */
export type MaintenanceConfigStatus =
  | 'UNCONFIGURED'
  | 'IN_PROGRESS'
  | 'FINALIZED_NOT_ARCHIVED'
  | 'ARCHIVED'
  | 'VOID'
  | 'BLOCKED_DATA'

export interface MaintenanceConfigOption {
  form_id: number
  /** 后端拼好的 `S1-3`；缺主题 / 序号时退回 `form_no`。 */
  display_no: string
  form_name: string
  theme_code: string | null
  theme_name: string | null
  status: MaintenanceConfigStatus
  can_select: boolean
  blocked_reason: string | null
  existing_archive_id: number | null
  existing_archive_status: string | null
  existing_item_status: string | null
  deadline: string | null
}

export interface MaintenanceConfigTheme {
  theme_code: string
  theme_name: string
  total: number
  /** `can_select=false` 的表数（已配置在办 / 已提交未归档 / 数据异常）。 */
  blocked: number
}

export interface MaintenanceConfigOptions {
  teacher_id: number
  teacher_name: string | null
  college_id: number | null
  department_id: number | null
  year: number
  term: number
  themes: MaintenanceConfigTheme[]
  forms: MaintenanceConfigOption[]
}

/** 批量配置器：该教师在当前组织下全部启用表的状态快照（不分页）。 */
export async function fetchMaintenanceConfigOptions(params: {
  teacher_id: number
  year?: number
  term?: number
  target_department_id?: number | null
}): Promise<MaintenanceConfigOptions> {
  const response = await http.get<ApiEnvelope<MaintenanceConfigOptions>>(
    '/maintenance/assignments/config-options',
    { params },
  )
  return unwrap(response.data)
}

/** Phase 49：查看维护配置详情（含历史记录）。 */
export interface MaintenanceAssignmentDetail extends MaintenanceAssignmentRow {
  submitted_at: string | null
  reject_reason: string | null
  history: AssignmentHistoryRow[]
}

export async function getAssignmentDetail(
  assignmentId: number,
): Promise<MaintenanceAssignmentDetail> {
  const response = await http.get<ApiEnvelope<MaintenanceAssignmentDetail>>(
    `/maintenance/assignments/${assignmentId}`,
  )
  return unwrap(response.data)
}

/** 撤销维护配置（不删记录，状态改 cancelled）。 */
/**
 * Phase 55：删除维护配置**记录**（只删记录，不动已归档档案）。
 * 用于「已归档 / 已撤销」行的手动清理；未归档行走撤销（撤销后自动删除记录）。
 */
export async function deleteAssignmentRecord(
  assignmentId: number,
): Promise<{ assignment_id: number; deleted: boolean; archive_kept: number | null }> {
  const response = await http.delete<
    ApiEnvelope<{ assignment_id: number; deleted: boolean; archive_kept: number | null }>
  >(`/maintenance/assignments/${assignmentId}`)
  return unwrap(response.data)
}

export interface CancelAssignmentResult {
  status?: string
  archive_id?: number
  archive_status?: string
  cancelled_materials?: number
  idempotent?: boolean
}

/** 撤销维护配置；最后一份材料时后端自动升级为整档作废。 */
export async function cancelAssignment(
  assignmentId: number,
  reason: string,
): Promise<CancelAssignmentResult> {
  const response = await http.post<ApiEnvelope<CancelAssignmentResult>>(
    '/maintenance/assignments/' + assignmentId + '/cancel',
    { reason },
  )
  return unwrap(response.data)
}

/** Phase 101 §A：作废整个维护档案的返回体（档案 / 配置 / 材料三态一起收口）。 */
export interface VoidArchiveResult {
  archive_id: number
  assignment_id: number
  archive_status: string
  cancelled_materials: number
  idempotent: boolean
}

/**
 * Phase 101 §A：**作废整个维护档案**（配置页通道）。
 *
 * 只剩一份材料时「撤销」撞「至少留 1 条」保底闸 → 改走本入口：档案置 `void` +
 * 配置撤销 + 未作废材料 `cancelled`，**不物理删除**；`reason` 仅在审计里留痕。
 * 组织范围由后端强制（超管 / 本院 / 本室）。
 */
export async function voidMaintenanceArchive(
  assignmentId: number,
  reason?: string,
): Promise<VoidArchiveResult> {
  const response = await http.post<ApiEnvelope<VoidArchiveResult>>(
    `/maintenance/assignments/${assignmentId}/void-archive`,
    { reason: reason ?? null },
  )
  return unwrap(response.data)
}

/** 催办（按天去重；deduplicated=true 表示当天已催办过）。 */
export async function remindAssignment(
  assignmentId: number,
): Promise<{ notified: number; deduplicated: boolean }> {
  const response = await http.post<ApiEnvelope<{ notified: number; deduplicated: boolean }>>(
    `/maintenance/assignments/${assignmentId}/remind`,
  )
  return unwrap(response.data)
}

/** 改派：reset 重新指派（进度重置）/ keep_progress 保留改派（保留进度）。 */
export async function reassignAssignment(
  assignmentId: number,
  payload: { mode: 'reset' | 'keep_progress'; user_id: number; reason?: string | null },
): Promise<{ new_assignment_id: number; mode: string }> {
  const response = await http.post<ApiEnvelope<{ new_assignment_id: number; mode: string }>>(
    `/maintenance/assignments/${assignmentId}/reassign`,
    payload,
  )
  return unwrap(response.data)
}

/** 修改配置：只允许改 截止时间 + 说明。 */
export async function updateAssignmentConfig(
  assignmentId: number,
  payload: { deadline?: string | null; clear_deadline?: boolean; remark?: string | null },
): Promise<MaintenanceAssignmentRow> {
  const response = await http.put<ApiEnvelope<MaintenanceAssignmentRow>>(
    `/maintenance/assignments/${assignmentId}`,
    payload,
  )
  return unwrap(response.data)
}

export async function listAssignments(params: {
  department_task_id?: number
  user_id?: number
  status?: string
  year?: number
  /**
   * Phase 53：角色过滤。学院端「全部」必须传 `DEPARTMENT_ADMIN`
   * （不能简单不传 user_id —— 否则会看到本院普通教师的档案）。
   */
  role_code?: string
  /** Phase 171：配置面板专用 —— 只返回维护档案（后端排除项目档案绑定的行）。 */
  maintenance_only?: boolean
  page?: number
  page_size?: number
} = {}): Promise<Page<MaintenanceAssignmentRow>> {
  const response = await http.get<ApiEnvelope<Page<MaintenanceAssignmentRow>>>(
    '/maintenance/assignments',
    { params },
  )
  return page(response.data)
}

// --------------------------------------------------------------------------
// Phase 53：「我维护的档案」—— 学院 / 教研室管理员配置**自己**的维护档案
//
// 与「维护档案配置」（配下级）严格分离：请求体不含任何人员字段，
// 服务端强制目标用户 = 当前登录人。
// --------------------------------------------------------------------------

export interface SelfAssignmentCreatePayload {
  year: number
  term?: number
  /**
   * 表格 ID 列表（至少一张）。
   *
   * Phase 175：前端「我维护的档案」不再提供「仅附件」入口 —— 提交时恒非空。
   * 字段本身仍可空只为兼容历史调用（后端 `form_id = null` 的兼容路径没动）。
   */
  form_ids?: number[]
  deadline?: string | null
  copies?: number
  required?: boolean
  remark?: string | null
}

export interface SelfAssignmentResult {
  created: number
  /**
   * **已废弃（Phase 163A）**：复活分支整体移除，后端恒返回 0。
   *
   * 保留字段只为兼容旧响应形状；前端**不得**再据此显示「已恢复」文案。
   */
  revived?: number
  /**
   * Phase 98 §2：命中「active 配置但 item 缺失」并完成自愈的条数
   * （先回填同人 / 同表 / 同年的未挂接材料，未命中则按配置补建 item）。
   *
   * Phase 163A：自愈**不再**累加进 `revived`（那不是复活），本字段单独计数。
   */
  repaired?: number
  /** 因同一张表已有生效中的配置被幂等跳过、未重复新增的条数。 */
  skipped?: number
  /**
   * Phase 165D：被统一判重挡下来的条数（审核中 / 已归档但材料没做完 / 坏账）。
   *
   * 与 `skipped` 是两件事：`skipped` 是「本来就是你在办的那一份」，
   * `blocked` 是「这单已经不能动了，得先处理旧的」。
   */
  blocked?: number
  blocked_details?: CreateAssignmentsBlocked[]
  items: number[]
}

/**
 * 我维护的档案：列表（服务端强制只看本人）。
 *
 * Phase 239：`include_archived` —— 默认（不传 / false）沿用 Phase 150 口径，
 * 已归档档案**不下发**；「维护档案」页要展示「已归档」状态卡，必须传 true。
 */
export async function listSelfAssignments(params: {
  status?: string
  year?: number
  term?: number
  page?: number
  page_size?: number
  include_archived?: boolean
  /** Phase 322：`college` 只看院系档案 / `department` 只看教研室档案 / 不传 = 全部 */
  archive_scope?: 'college' | 'department'
} = {}): Promise<Page<MaintenanceAssignmentRow>> {
  const response = await http.get<ApiEnvelope<Page<MaintenanceAssignmentRow>>>(
    '/maintenance/self/assignments',
    { params },
  )
  return page(response.data)
}

/** 我维护的档案：新增（截止留空由后端按所选学年/学期结束日补默认）。 */
export async function createSelfAssignments(
  payload: SelfAssignmentCreatePayload,
): Promise<SelfAssignmentResult> {
  const response = await http.post<ApiEnvelope<SelfAssignmentResult>>(
    '/maintenance/self/assignments',
    payload,
  )
  return unwrap(response.data)
}

/** 我维护的档案：详情（含审计历史）。 */
export async function getSelfAssignmentDetail(
  assignmentId: number,
): Promise<MaintenanceAssignmentDetail> {
  const response = await http.get<ApiEnvelope<MaintenanceAssignmentDetail>>(
    `/maintenance/self/assignments/${assignmentId}`,
  )
  return unwrap(response.data)
}

/** 我维护的档案：修改配置（只改截止时间与说明）。 */
export async function updateSelfAssignment(
  assignmentId: number,
  payload: { deadline?: string | null; clear_deadline?: boolean; remark?: string | null },
): Promise<{ assignment_id: number; deadline: string | null; remark: string | null }> {
  const response = await http.put<
    ApiEnvelope<{ assignment_id: number; deadline: string | null; remark: string | null }>
  >(`/maintenance/self/assignments/${assignmentId}`, payload)
  return unwrap(response.data)
}

/**
 * 我维护的档案：删除记录（只删记录，保留已归档档案；不可恢复）。
 *
 * 2026-10-05（需求）：撤销只把状态改成 cancelled，记录仍留在列表里；
 * 已撤销 / 已归档的记录给一个手动清理入口。
 */
export async function deleteSelfAssignmentRecord(
  assignmentId: number,
): Promise<{ assignment_id: number; deleted: boolean; archive_kept: number | null }> {
  const response = await http.delete<
    ApiEnvelope<{ assignment_id: number; deleted: boolean; archive_kept: number | null }>
  >(`/maintenance/self/assignments/${assignmentId}`)
  return unwrap(response.data)
}

/** 我维护的档案：撤销（不删记录，状态改 cancelled）。 */
export async function cancelSelfAssignment(
  assignmentId: number,
  reason: string,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    '/maintenance/self/assignments/' + assignmentId + '/cancel',
    { reason },
  )
  return unwrap(response.data)
}

/** Phase 101 §A：**作废整个维护档案**（本人自服务通道）—— 恒按本人收窄，与配置页同口径。 */
export async function voidSelfMaintenanceArchive(
  assignmentId: number,
  reason?: string,
): Promise<VoidArchiveResult> {
  const response = await http.post<ApiEnvelope<VoidArchiveResult>>(
    `/maintenance/self/assignments/${assignmentId}/void-archive`,
    { reason: reason ?? null },
  )
  return unwrap(response.data)
}

/**
 * Phase 55：维护项「填报」——按需建档（草稿）+ 在线表格实例，**不提交**；
 * 成功后跳 `/forms/instances/{form_instance_id}` 填报，到期由定时任务自动归档。
 */
export async function startFillMaintenanceItem(
  itemId: number,
  formId?: number | null,
): Promise<{
  archive_id: number | null
  form_instance_id: number | null
  created: boolean
}> {
  const response = await http.post<ApiEnvelope<{
    archive_id: number | null
    form_instance_id: number | null
    created: boolean
  }>>(`/maintenance/items/${itemId}/start-fill`, {}, {
    params: formId ? { form_id: formId } : undefined,
  })
  return unwrap(response.data)
}

/**
 * Phase 87 §2.5：**孤儿维护项按需补建档案**（幂等）。
 *
 * 列表点「材料/提交记录」而 `archive_id` 为空时先调它 —— 后端复用既有建档链
 * （`series_key` 去重，连调两次只建一条 archive），回填 `archive_id` 与
 * `form_instance_id`（有表的项），随后即可进详情抽屉。
 */
export async function ensureArchiveForItem(itemId: number): Promise<{
  archive_id: number | null
  form_instance_id: number | null
  created: boolean
}> {
  const response = await http.post<
    ApiEnvelope<{
      archive_id: number | null
      form_instance_id: number | null
      created: boolean
    }>
  >(`/maintenance/items/${itemId}/ensure-archive`, {})
  return unwrap(response.data)
}

export async function listMyMaintenanceItems(params: {
  status?: string
  page?: number
  page_size?: number
} = {}): Promise<Page<MaintenanceItem>> {
  const response = await http.get<ApiEnvelope<Page<MaintenanceItem>>>('/maintenance/mine', {
    params,
  })
  return page(response.data)
}

export async function getMyMaintenanceSummary(): Promise<MaintenanceSummary> {
  const response = await http.get<ApiEnvelope<MaintenanceSummary>>('/maintenance/summary')
  return unwrap(response.data)
}

/**
 * Phase 157：工作台页签计数汇总（`GET /maintenance/workbench-summary`）。
 *
 * 页签红点**唯一**的数据来源 —— 不要在各面板 `load()` 后回调自己数：
 * 三个页签各拉一次全量列表既浪费，计数口径也会和列表本身漂（分组、去重、排已归档）。
 *
 * 三项**各自独立**（不同页签），**不要**合并成一个「总数」：
 * - `pending_review`：待我审核（后端按**审核授权**收口，不是权限码）；
 * - `pending_config`：项目档案里「待配置」（下发了但没负责人）；
 * - `my_pending`：我在维护、且需要我动手（待维护 / 草稿 / 被退回）。
 *
 * 权限：`maintenance:self:view` 或 `maintenance:project:view` 任一即可（无新权限码）；
 * 无相应授权时那一项为 0。
 */
export interface WorkbenchSummary {
  pending_review: number
  pending_config: number
  my_pending: number
}

export async function fetchWorkbenchSummary(): Promise<WorkbenchSummary> {
  const response = await http.get<ApiEnvelope<WorkbenchSummary>>(
    '/maintenance/workbench-summary',
  )
  const data = unwrap(response.data)
  return {
    pending_review: Number(data?.pending_review ?? 0) || 0,
    pending_config: Number(data?.pending_config ?? 0) || 0,
    my_pending: Number(data?.my_pending ?? 0) || 0,
  }
}

export async function submitMaintenanceItem(
  itemId: number,
  remark?: string | null,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/items/${itemId}/submit`,
    { remark: remark ?? null },
  )
  return unwrap(response.data)
}

// --------------------------------------------------------------------------
// Phase 34：档案体系重构（维护档案管理员操作 + 项目档案）
// --------------------------------------------------------------------------

export interface MaintenanceItemOverride {
  /** item_ids 可批量：一个协作人通常挂多张表，一次动作要落到他名下全部维护项。 */
  item_ids?: number[]
  /**
   * Phase 68：只剩 `extend`（延期）。
   *
   * `makeup`（补交）在后端是存量空操作（只写 `late_allowed`，而截止根本不读它），
   * 且「截止不再锁内容」后补交无意义；`reopen`（重新开放）已由年度记录的
   * 「撤销取消」（`reopenArchiveEntry`）取代 —— 维护档案没有锁定可开。
   */
  action: 'extend'
  /** 延期必填新截止日期（只用于提醒 / 排序 / 统计，**不控制可编辑性**）。 */
  deadline?: string | null
  reason?: string | null
}

/** 项目档案一行（学院/教研室项目中心列表）。 */
export interface ProjectRow {
  archive_id: number
  project_id: number
  title: string
  archive_no: string
  year: number
  term: number | null
  status: string
  /** Phase 47：项目档案模式（三态）。 */
  archive_mode?: ArchiveMode | null
  /** 学院立项时已选主题；教研室只能在此主题下继续选表。 */
  category_id?: number | null
  /** 学院/超管立项时锁定主题、模式和截止日期（**Phase 69 起废弃**，改用 capabilities）。 */
  config_locked?: boolean
  /** Phase 69：配置维度状态（配置页读它；列表仍读派生的 project_status）。 */
  config_status?: ProjectConfigStatus
  /** 项目说明：首次配置保存后只读保留。 */
  config_remark?: string | null
  /** 说明栏是否锁定：只有已生成维护项（真的配置过）才为 true。 */
  remark_locked?: boolean
  /** 学院/立项时已配置的表格；非空时项目配置只读展示。 */
  form_ids?: number[]
  /** 2026-10-05：教研室已选表（维护项上的 form_id）——仅用于回显。 */
  selected_form_ids?: number[]
  deadline: string | null
  owner_user_id: number | null
  owner_name: string | null
  member_count: number
  ready_count: number
  done_count: number
  /** Phase 50：立项人（task_batch.created_by）与说明。 */
  created_by?: number | null
  creator_name?: string | null
  description?: string | null
  /** Phase 50：项目级派生状态（待配置/进行中/已提交/已退回/已归档/已撤销）。 */
  project_status?: ProjectStatus
  /** Phase 209：仅已归档 / 已撤销项目为 true；教研与学院管理员均可清理。 */
  can_delete_record?: boolean
}

/** Phase 50：项目级派生状态（后端 `_project_status` 派生，不改 archive.status 枚举）。 */
export type ProjectStatus =
  | 'pending_config'
  | 'in_progress'
  | 'submitted'
  | 'rejected'
  | 'archived'
  | 'cancelled'

export interface ProjectListParams {
  year?: number
  status?: string
  keyword?: string
  /** Phase 50：me=只看本人发布（左栏）；others=范围内非本人发布（右栏）。 */
  published_by?: 'me' | 'others'
  page?: number
  page_size?: number
}

/** 项目档案列表（学院看本院、教研室看本室承接的项目）。 */
export async function listProjects(params: ProjectListParams = {}): Promise<Page<ProjectRow>> {
  const response = await http.get<ApiEnvelope<Page<ProjectRow>>>('/maintenance/projects', {
    params,
  })
  return page(response.data)
}

/** 管理员**延期**（Phase 68 只剩这一种动作；写日志 + 通知维护人）。 */
export async function overrideMaintenanceItem(
  itemId: number,
  payload: MaintenanceItemOverride,
): Promise<Record<string, unknown>> {
  const response = await http.patch<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/items/${itemId}/override`,
    payload,
  )
  return unwrap(response.data)
}

export interface ProjectCreatePayload {
  title: string
  year: number
  term?: number
  college_id?: number | null
  /**
   * Phase 54：新增项目档案弹窗**不再让用户选栏目** —— 后端按所选表格自动解析
   * （表格模式取第一张表的栏目；无表格模式退到第一个一级主题）。可留空。
   */
  category_id?: number | null
  /**
   * 2026-11-19：「档案类别」= 一级栏目（S1–S9）的 id。
   * 传了 = 学院定了类别（落档到该类别，并锁 category_id → 教研室只能在该类别下选表）；
   * 不传 = 选「全部」，不限类别（类别不锁，教研室可自由选表）。
   */
  topic_id?: number | null
  department_ids?: number[]
  owner_user_id?: number | null
  deadline?: string | null
  description?: string | null
  /** Phase 50：直建通道 —— 协作人（可多个，不含负责人）。 */
  contributor_ids?: number[]
  /**
   * Phase 50：档案模式（`FORM_ONLY` 在线填表 / `ATTACHMENT_ONLY` 仅文件 / `FORM_AND_ATTACHMENT` 两可）。
   *
   * 2026-11-19：学院下发时不再选表，「完成形式」单选也下线 —— 学院下发一律传
   * `FORM_AND_ATTACHMENT`（表由教研室在「项目配置」选）。**不能省略该字段**：
   * 后端缺省按 `FORM_ONLY` 处理，而 `FORM_ONLY` 必须带 `form_ids`。
   */
  archive_mode?: ArchiveMode | null
  /** Phase 50：表格模式下的表格多选（每张表默认归属负责人）。学院下发已不再传。 */
  form_ids?: number[]
  /** Phase 50：档案编号（留空自动生成；手填后端校验唯一 + 格式）。 */
  archive_no?: string | null
  /**
   * Phase 51：勾选「教研室主任为负责人」——下发多个教研室时按室分别各建一份项目、
   * 各取各自主任（DEPARTMENT_ADMIN）；某室没有主任后端明确报错。
   * 不勾选：负责人仍由教研室在「项目配置」里指定。
   */
  use_director?: boolean
}

/** 新建项目档案（学院「项目下发」/ 直建通道）。 */
export async function createProject(payload: ProjectCreatePayload): Promise<{
  batch_id: number
  archive_id: number
  owner_user_id: number
  member_count: number
  /** Phase 51：勾选主任负责时逐室返回（department_id + owner_user_id）。 */
  count?: number
  archives?: {
    archive_id: number
    batch_id: number
    department_id: number
    owner_user_id: number
  }[]
}> {
  const response = await http.post<ApiEnvelope<{
    batch_id: number
    archive_id: number
    owner_user_id: number
    member_count: number
  }>>('/maintenance/projects', payload)
  return unwrap(response.data)
}

// --------------------------------------------------------------------------
// Phase 50：项目档案 详情 / 编辑（变更人员）/ 撤销
// --------------------------------------------------------------------------

/** 项目档案详情（列表行字段 + 全量成员维护状态）。 */
export interface ProjectDetail extends ProjectRow {
  members: ProjectMember[]
}

export async function getProjectDetail(archiveId: number): Promise<ProjectDetail> {
  const response = await http.get<ApiEnvelope<ProjectDetail>>(
    `/maintenance/projects/${archiveId}`,
  )
  return unwrap(response.data)
}

export interface ProjectUpdatePayload {
  /** 更换负责人（不传 = 不变）。 */
  owner_user_id?: number | null
  /** 协作人全量替换（undefined = 不调整；[] = 清空）。 */
  contributor_ids?: number[] | null
  deadline?: string | null
  clear_deadline?: boolean
  description?: string | null
  /** 默认 true 保留维护进度；false 必须先二次确认（原负责人未提交项作废重建）。 */
  keep_progress?: boolean
  reason?: string | null
}

/** 编辑项目档案 / 变更人员（后端强制组织范围 + 审计 + 通知）。 */
export async function updateProject(
  archiveId: number,
  payload: ProjectUpdatePayload,
): Promise<Record<string, unknown>> {
  const response = await http.put<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}`,
    payload,
  )
  return unwrap(response.data)
}

/** 撤销项目档案（不是删除：状态改 void；审核中的项目后端拒绝）。 */
/** 2026-10-05：删除项目记录（永久删除，不可恢复；仅已归档 / 已撤销）。 */
export async function deleteProjectRecord(archiveId: number): Promise<Record<string, unknown>> {
  const response = await http.delete<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/record`,
  )
  return unwrap(response.data)
}

export async function cancelProject(
  archiveId: number,
  reason: string,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    '/maintenance/projects/' + archiveId + '/cancel',
    { reason },
  )
  return unwrap(response.data)
}

/** Phase 51：项目改派的两种显式模式（与维护配置改派同口径）。 */
export type ProjectReassignMode = 'reset' | 'keep_progress'

export interface ProjectReassignPayload {
  /** 新负责人（换谁）。 */
  user_id: number
  /** reset=重新指派（清空原负责人进度，新负责人从 pending 开始）；keep_progress=保留改派（进度原样带走）。 */
  mode: ProjectReassignMode
  reason?: string | null
}

/** 项目档案改派负责人（后端强制组织范围 + 审计 + 通知新旧负责人）。 */
export async function reassignProject(
  archiveId: number,
  payload: ProjectReassignPayload,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/reassign`,
    payload,
  )
  return unwrap(response.data)
}

/** Phase 47：三态项目档案模式（在线填表 / 仅附件 / 两者都允许）。 */
export type ArchiveMode = 'FORM_ONLY' | 'ATTACHMENT_ONLY' | 'FORM_AND_ATTACHMENT'

/** Phase 47：一张表指定给一个人（逐表逐人）。 */
export interface ProjectConfigFormItem {
  form_id: number
  user_id: number
  entry_id?: number | null
  required?: boolean | null
  copies?: number | null
}

export interface ProjectConfigPayload {
  /** 旧口径（笛卡尔）—— Phase 47 起优先用 `form_items`。 */
  form_ids?: number[]
  user_ids?: number[]
  /** Phase 47：逐表逐人（每张表指定归属人）。 */
  form_items?: ProjectConfigFormItem[]
  /** Phase 47：指定 / 改派项目负责人（缺省沿用现有 OWNER）。 */
  owner_user_id?: number | null
  /** Phase 47：协作人（不含负责人）。 */
  member_ids?: number[]
  /** Phase 47：模式三态；缺省沿用档案当前值。 */
  archive_mode?: ArchiveMode | null
  entry_id?: number | null
  year?: number | null
  term?: number
  copies?: number
  required?: boolean
  deadline?: string | null
  /** 2026-10-05：写给教师的项目说明。 */
  remark?: string | null
}

/** 项目配置：选表 + 选教师 → 生成教师维护项（**旧全量通道**，Phase 69 起推荐用 PATCH）。 */
export async function configureProject(
  archiveId: number,
  payload: ProjectConfigPayload,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/config`,
    payload,
  )
  return unwrap(response.data)
}

// ---------------------------------------------------------------------------
// Phase 69：字段级配置（字段来源 + 字段能力）
// ---------------------------------------------------------------------------

/** 字段来源类型。COLLEGE / ADMIN / OVERRIDE 会**锁定**该字段。 */
export type ConfigSourceKind = 'COLLEGE' | 'DEPARTMENT' | 'ADMIN' | 'OVERRIDE' | 'SYSTEM'

/** 一个配置字段的来源（谁在什么时候定下来的）。 */
export interface ConfigSource {
  source: ConfigSourceKind
  by?: number | null
  at?: string | null
}

/** Phase 69：字段级能力 —— 前端**只按这些位**决定按钮 / 输入框显隐。 */
export interface ProjectCapabilities {
  can_edit_mode: boolean
  can_edit_category: boolean
  can_edit_form_scope: boolean
  can_edit_form_assignment: boolean
  can_edit_owner: boolean
  can_edit_members: boolean
  can_edit_deadline: boolean
  can_edit_remark: boolean
}

/** 配置维度状态（与流程维度 `ProjectStatus` 并列，不是一个东西）。 */
export type ProjectConfigStatus = 'pending_config' | 'configuring' | 'configured'

/** `GET /maintenance/projects/{archiveId}/config` 返回。 */
export interface ProjectConfigRead {
  archive_id: number
  archive_mode: ArchiveMode | null
  category_id: number | null
  form_ids: number[]
  /** 逐表负责人（实时从 maintenance_item 聚合，不落库）。 */
  form_items: { form_id: number; user_id: number }[]
  owner_user_id: number | null
  member_ids: number[]
  deadline: string | null
  remark: string | null
  config_status: ProjectConfigStatus
  config_sources: Record<string, ConfigSource>
  capabilities: ProjectCapabilities
}

/** `PATCH /maintenance/projects/{archiveId}/config` 载荷：字段全可选，只发改动的。 */
export interface ProjectConfigPatchPayload {
  archive_mode?: ArchiveMode | null
  owner_user_id?: number | null
  member_ids?: number[]
  form_items?: ProjectConfigFormItem[]
  form_ids?: number[]
  user_ids?: number[]
  deadline?: string | null
  remark?: string | null
  year?: number | null
  term?: number
  copies?: number
  required?: boolean
}

/** Phase 69：读取项目字段级配置（当前值 + 字段来源 + 字段能力）。 */
export async function getProjectConfig(archiveId: number): Promise<ProjectConfigRead> {
  const response = await http.get<ApiEnvelope<ProjectConfigRead>>(
    `/maintenance/projects/${archiveId}/config`,
  )
  return unwrap(response.data)
}

/** Phase 69：部分更新项目配置（只发实际改动的字段；改学院已锁字段 → 403）。 */
export async function patchProjectConfig(
  archiveId: number,
  payload: ProjectConfigPatchPayload,
): Promise<Record<string, unknown>> {
  const response = await http.patch<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/config`,
    payload,
  )
  return unwrap(response.data)
}

export interface ProjectMember {
  /** archive_member 主键（标记完成 / 重新开放要用），不是 user_id。 */
  member_id: number
  user_id: number
  name: string | null
  role: 'OWNER' | 'CONTRIBUTOR'
  status: string
  assigned_scope: { form_id: number; entry_id?: number | null }[]
  /** 该成员名下维护项主键，管理端「延期」按它批量下发。 */
  item_ids: number[]
  item_count: number
  ready_count: number
  archived_count: number
  /** Phase 47：该成员已上传的附件数（附件模式下判断"交没交"）。 */
  attachment_count?: number
}

/** 项目档案成员与各自维护状态（负责人看全部，协作人只看自己）。 */
export async function listProjectMembers(
  archiveId: number,
): Promise<ProjectMember[]> {
  const response = await http.get<ApiEnvelope<ProjectMember[]>>(
    `/maintenance/projects/${archiveId}/members`,
  )
  return unwrap(response.data)
}

/** 协作人标记自己那部分完成（不能提交审核）。 */
export async function markMemberReady(
  archiveId: number,
  memberId: number,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/members/${memberId}/ready`,
    {},
  )
  return unwrap(response.data)
}

/**
 * Phase 100 §1：协作人**取消确认** —— 把自己那份材料退回「未确认」，恢复编辑 / 删除。
 *
 * 仅本人；档案已提交 / 已归档时后端 400。对应
 * `POST /maintenance/projects/{archive_id}/members/{member_id}/unconfirm`。
 */
export async function unconfirmProjectMember(
  archiveId: number,
  memberId: number,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/members/${memberId}/unconfirm`,
    {},
  )
  return unwrap(response.data)
}

/**
 * Phase 154 第 2 批：**项目档案的「成员维度附件」API 已整体下线**。
 *
 * 旧链路（`archive_member_attachment`）自 Phase 106 起只读、生产 0 行；成员交没交东西
 * 改由**文件材料**（`maintenance_item` + `archive_form_attachment`）统计。
 * 三个端点（列表 / 上传 / 删除）连同 `ProjectAttachment` 行模型一并从后端移除，
 * 前端这里不再有对应封装 —— 上传仍走「上传文件即建材料」。
 */

/**
 * Phase 154 第 2 批：`submitProject()` 已删除 —— 全仓**无调用方**（只有 spec 里的 mock）。
 *
 * 负责人提交走 A 通道 `/archives/{id}/submit`（`ArchiveDetailDrawer` 的「提交项目」），
 * 口径见 DR-010 修订：有审核人 → 进入审核；无审核人 → 直接归档。
 */

/** 审核退回后负责人重新开放协作人的维护权限。 */
export async function reopenProjectMembers(
  archiveId: number,
  memberIds: number[] = [],
  reason?: string | null,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/maintenance/projects/${archiveId}/reopen`,
    { member_ids: memberIds, reason: reason ?? null },
  )
  return unwrap(response.data)
}
