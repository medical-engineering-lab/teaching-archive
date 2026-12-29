/**
 * 维护项状态展示映射（Phase 25 方案第四章「我的档案」）。
 *
 * 口径见 `docs/maintenance-chain.md` 与 `docs/phase64-maintenance-archive-rework.md`：
 *
 * Phase 64 起，**维护档案不再走审核**，年度记录只有一套本地状态；
 * Phase 68 起**去掉锁定**（口径见 `docs/phase68-maintenance-unlock-and-entry-attachments.md`）：
 * ```
 * draft 填报中 →（确认）finalized 已提交
 *   finalized → draft（再次编辑自动回退；逾期也照填，不锁）
 *   任意非取消状态 → cancelled（管理员可撤销取消回 draft）
 * ```
 * **没有 `locked`**：存量 `locked` 由后端读时归一为 `finalized`、由迁移 0052 落库归一。
 * 旧状态（pending/submitted/reviewing/rejected/completed/archived）仅为**存量数据**保留标签，
 * 项目档案协作人链路仍在使用（见 `docs/maintenance-project.md`）。
 * 与既有任务项 `utils/taskStatus.ts` 是两套语义，因此单独维护一份标签。
 */

export type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

export const MAINTENANCE_STATUS_LABELS: Record<string, string> = {
  // Phase 64 年度记录状态机（维护档案主用）；Phase 68 去掉 `locked`
  // Phase 105 §八.3：`draft` 文案由「填报中」改「草稿」—— 与 `archive.status` 的
  // `draft 草稿` 对齐，不再自造一套说法（「填报中」是**动作**，不是状态）。
  draft: '草稿',
  // Phase 153 C3（2026-10-18 用户裁决）：`finalized` 文案由「已确认」改「已提交」——
  // 与两个维护面板的卡片口径统一，全站只留一种说法。
  finalized: '已提交',
  cancelled: '已取消',
  // ⚠️ 存量兼容标签：迁移 0052 归一前，个别接口可能仍回原始 `locked`；
  // 归一后（后端读时即转 `finalized`）这条永不命中。
  locked: '已锁定',
  // 存量 / 项目协作人链路
  pending: '待维护',
  submitted: '已提交',
  reviewing: '审核中',
  rejected: '已退回',
  completed: '已完成',
  archived: '已归档',
}

export const MAINTENANCE_STATUS_TAGS: Record<string, TagType> = {
  draft: 'info',
  finalized: 'success',
  locked: 'warning',
  cancelled: 'info',
  pending: 'info',
  submitted: 'warning',
  reviewing: 'primary',
  rejected: 'danger',
  completed: 'success',
  archived: 'success',
}

/**
 * 可继续编辑（填报）的年度记录状态。
 *
 * Phase 68：**维护档案没有锁定** —— 「确认」只是状态标记，教师随时可以继续编辑，
 * 保存后状态自动回退 `draft` 并新增一条 `archive_revision`。
 * 真正不能编辑的只有 `cancelled`（需管理员「撤销取消」）。
 */
export const EDITABLE_MAINTENANCE_STATUSES = ['draft', 'finalized']

/**
 * 旧口径「可提交审核」的维护项状态 —— **维护档案已不使用**。
 *
 * 保留导出仅为兼容既有测试 / 项目协作人历史链路（`pending/rejected`）。
 */
export const SUBMITTABLE_MAINTENANCE_STATUSES = ['pending', 'rejected', 'draft']

export function maintenanceStatusLabel(status: string): string {
  return MAINTENANCE_STATUS_LABELS[status] ?? status
}

export function maintenanceStatusTag(status: string): TagType {
  return MAINTENANCE_STATUS_TAGS[status] ?? 'info'
}

/**
 * 状态归一（与后端 `archive_entry_service.normalize_status` 同规则）。
 *
 * Phase 68：维护档案年度记录只有 `draft / finalized / cancelled`；
 * 存量 `pending`/`rejected` 视为 `draft`，`submitted`/`reviewing`/`archived`/`locked`
 * 视为 `finalized`（与后端 `archive_entry_service._STATUS_ALIASES` 同规则）。
 * 前端列表拿到的是库内原始值，分桶前必须先归一，否则存量归档行会掉页签。
 */
export const MAINTENANCE_STATUS_ALIASES: Record<string, string> = {
  pending: 'draft',
  rejected: 'draft',
  submitted: 'finalized',
  reviewing: 'finalized',
  ready: 'finalized',
  completed: 'finalized',
  archived: 'finalized',
  // Phase 68：存量 `locked` 就是「已确认」（有内容），不再是「锁定」
  locked: 'finalized',
}

export function normalizeMaintenanceStatus(status: string | null | undefined): string {
  const value = String(status ?? '')
  return MAINTENANCE_STATUS_ALIASES[value] ?? value
}

/** 只取学期词（不带年份）：卡片分组头已给学年，卡内不再重复年份。 */
export function termWord(term: number): string {
  return term === 1 ? '第一学期' : term === 2 ? '第二学期' : '全学年'
}

/** 学年学期文案：`year` 存起始年，展示 `start-(start+1)`。 */
export function termLabel(year: number, term: number): string {
  return `${year}-${Number(year) + 1} ${termWord(term)}`
}

/* ---------------------------------------------------------------------------
 * Phase 151（2026-10-17 用户裁决）：两个维护面板的**统一状态口径**
 *
 * 页面只展示三态 —— **待维护 / 草稿 / 已提交**（配置记录另有「已撤销」）。
 * 列表里**不再出现** `active`、`已确认`、`维护中` 这类内部值 / 旧说法。
 *
 * ⚠️ Phase 151 时 `MAINTENANCE_STATUS_LABELS` 明确**不动**（教师端仍渲染「已确认」）；
 * **Phase 153 C3（2026-10-18 用户裁决）推翻这一条**：`finalized` 的两处文案统一为
 * 「已提交」，全站只留一种说法。两套枚举结构不变，只是 label 值对齐。
 * ------------------------------------------------------------------------- */

export type MaintenanceCardState = 'pending' | 'draft' | 'finalized' | 'cancelled'

const CARD_STATE_LABELS: Record<MaintenanceCardState, string> = {
  pending: '待维护',
  draft: '草稿',
  finalized: '已提交',
  cancelled: '已撤销',
}

const CARD_STATE_TAGS: Record<MaintenanceCardState, TagType> = {
  pending: 'info',
  draft: 'warning',
  finalized: 'success',
  cancelled: 'info',
}

/**
 * 卡片状态归一：
 *
 * - 配置记录被撤销（`assignment.status === 'cancelled'`）→ `cancelled`；
 * - 没有材料（`item_status` 为空 / `pending`）→ `pending`（待维护）；
 * - 存量 `submitted / reviewing / completed / archived / locked` → `finalized`（已提交）；
 * - 其余有内容的状态 → `draft`（草稿）。
 */
export function maintenanceCardState(
  itemStatus: string | null | undefined,
  assignmentStatus?: string | null,
): MaintenanceCardState {
  if (String(assignmentStatus ?? '') === 'cancelled') return 'cancelled'
  const raw = String(itemStatus ?? '')
  if (!raw || raw === 'pending') return 'pending'
  if (raw === 'cancelled') return 'cancelled'
  return normalizeMaintenanceStatus(raw) === 'finalized' ? 'finalized' : 'draft'
}

export function maintenanceCardStateLabel(
  itemStatus: string | null | undefined,
  assignmentStatus?: string | null,
): string {
  return CARD_STATE_LABELS[maintenanceCardState(itemStatus, assignmentStatus)]
}

export function maintenanceCardStateTag(
  itemStatus: string | null | undefined,
  assignmentStatus?: string | null,
): TagType {
  return CARD_STATE_TAGS[maintenanceCardState(itemStatus, assignmentStatus)]
}

/* ---------------------------------------------------------------------------
 * Phase 157：页签红点（「待我处理」）口径
 *
 * 统一规则：**红色 = 待我处理；灰色 = 数量信息；0 = 不显示**。
 * 判定要**只认「还需要我动手」**的那一段，不要把「已提交待别人审」也算进来。
 * ------------------------------------------------------------------------- */

/**
 * 一条维护配置是否「待我处理」——
 *
 * - 已撤销（`cancelled`）→ **不算**（作废 ≠ 待办）；
 * - 待维护（还没开始填）/ 草稿（填了一半）/ 被退回（要改）→ **算**；
 * - 已提交（在审或已归档，等别人）→ **不算**。
 *
 * 用途：「我维护的档案」页签红点、`/maintenance/workbench-summary` 的 `my_pending`
 * （后端同名逻辑 `_is_pending_item_status`，两边要同口径）。
 */
export function isPendingMaintenanceStatus(
  itemStatus: string | null | undefined,
  assignmentStatus?: string | null,
): boolean {
  const state = maintenanceCardState(itemStatus, assignmentStatus)
  return state === 'pending' || state === 'draft'
}

/* ---------------------------------------------------------------------------
 * 状态桶（Phase 239 建立于面板内 / Phase 244 抽成纯函数共用）
 * ------------------------------------------------------------------------- */

/**
 * 一行属于哪个「状态桶」—— 四张可点击统计卡（应报 / 待填报 / 审核中 / 已归档）的口径。
 *
 * **档案级优先、材料级兜底**：项目档案提交后档案进 `submitted`，而材料可能还停在
 * `draft`，只看材料会把「等审核」显示成「待填报」。
 *
 * - `cancelled`：材料作废 —— **不计入应报**；
 * - `archived`：关联档案已归档，或材料终态（老数据没有档案状态）；
 * - `reviewing`：档案 / 材料处于审核中；
 * - `todo`：其余 —— 「待填报」。
 *
 * ⚠️ 两个入口必须共用这一个函数（管理端 `MyMaintenancePanel` 与教师端「我的档案」），
 * 各自再写一份的话，同一份数据在两处的卡片数字就会对不上。
 */
export type ArchiveStatBucket = 'todo' | 'reviewing' | 'archived' | 'cancelled'

export function resolveArchiveStatBucket(input: {
  /** 材料状态（`maintenance_item.status`） */
  materialStatus?: string | null
  /** 档案状态（材料行上的 `status`，即 `archive.status`） */
  archiveStatus?: string | null
  /** 后端下发的关联档案最新状态（`row.archive_status`） */
  archiveLiveStatus?: string | null
}): ArchiveStatBucket {
  const material = String(input.materialStatus ?? '')
  const archive = String(input.archiveStatus ?? '')
  const live = String(input.archiveLiveStatus ?? '')
  if (material === 'cancelled' || archive === 'cancelled') return 'cancelled'
  if (live === 'archived' || material === 'archived' || archive === 'archived') {
    return 'archived'
  }
  if (
    archive === 'submitted' ||
    archive === 'reviewing' ||
    material === 'submitted' ||
    material === 'reviewing'
  ) {
    return 'reviewing'
  }
  return 'todo'
}

/* ---------------------------------------------------------------------------
 * Phase 27 学院项目 / 教研室承接状态口径（方案第十四章）
 * ------------------------------------------------------------------------- */

/** 学院项目（`task_batch`）：草稿 → 已发布 → 进行中 / 部分完成 → 已完成。 */
export const BATCH_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  published: '已发布',
  in_progress: '进行中',
  partial: '部分完成',
  completed: '已完成',
  cancelled: '已取消',
}

/** 教研室承接（`department_task`）：待接收 → 已接收 / 进行中 → 已完成。 */
export const DEPARTMENT_TASK_STATUS_LABELS: Record<string, string> = {
  pending: '待接收',
  accepted: '已接收',
  in_progress: '进行中',
  completed: '已完成',
  cancelled: '已取消',
}

export function batchStatusLabel(status: string): string {
  return BATCH_STATUS_LABELS[status] ?? status
}

export function batchStatusTag(status: string): TagType {
  if (status === 'completed') return 'success'
  if (status === 'cancelled') return 'info'
  if (status === 'draft') return 'info'
  return 'primary'
}

export function departmentTaskStatusLabel(status: string): string {
  return DEPARTMENT_TASK_STATUS_LABELS[status] ?? status
}

/* ---------------------------------------------------------------------------
 * Phase 47 项目档案模式（三态，与后端 `ArchiveMode` 一致）
 * ------------------------------------------------------------------------- */

export const ARCHIVE_MODE_LABELS: Record<string, string> = {
  FORM_ONLY: '在线填表',
  ATTACHMENT_ONLY: '仅上传附件',
  FORM_AND_ATTACHMENT: '填表 + 附件',
}

export function archiveModeLabel(mode: string | null | undefined): string {
  if (!mode) return '—'
  return ARCHIVE_MODE_LABELS[mode] ?? mode
}

/** 维护项来源（方案第十三章）：默认链路 / 学院直发 / 系统派生。 */
export const ITEM_SOURCE_LABELS: Record<string, string> = {
  DEPARTMENT_CONFIG: '教研室配置',
  COLLEGE_DIRECT: '学院直发',
  SYSTEM_FALLBACK: '系统派生',
}

export function itemSourceLabel(sourceType: string): string {
  return ITEM_SOURCE_LABELS[sourceType] ?? sourceType
}
