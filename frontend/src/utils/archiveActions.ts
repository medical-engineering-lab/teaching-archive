/**
 * 档案详情「页签集合 + 顶部**唯一主操作**」的纯函数解析。
 *
 * Phase 66 建立本文件（当时的产物是「主操作 + 更多菜单」）；Phase 67 把「更多」整体删掉
 * （口径见 `docs/phase67-archive-detail-ia-v2.md` §3）：
 *
 * - 顶部**只有一个主操作**，不再有 `more` / `dangerItems`；
 * - 能力判断**全部读后端下发的 `detail.can_*`**（Phase 67 起 `ArchiveDetail` 带四个能力位），
 *   前端不再出现 `isSuper || hasPermission(...)` 拼按钮；
 * - 维护档案的主操作取决于**当前年度记录**状态（`ArchiveEntrySummary`，由
 *   `ArchiveEntryContent` 上抛），所以它仍是入参之一。
 */

import type { ArchiveDetail } from '@/api/archives'

/** 详情页页签标识。 */
export type ArchiveTabKey =
  | 'overview'
  | 'content'
  | 'history'
  | 'timeline'

/** 页签中文名。 */
export const ARCHIVE_TAB_LABELS: Record<ArchiveTabKey, string> = {
  overview: '概览',
  content: '材料清单',
  /** `archive_revision` 内容版本（按材料分组；Phase 105 起项目档案也走这里）。 */
  history: '历史记录',
  timeline: '流转记录',
}

/**
 * Phase 118（2026-10-13 用户裁决）：**档案详情抽屉**里的「档案级操作」项。
 *
 * **Phase 168（2026-10-20 用户裁决）已整体下线**：下载 / 删除 / 恢复 / 永久删除
 * 迁到**档案卡片**的 `actions` 插槽（`ArchiveCompactRow` + 各视图的 `data-action`），
 * 抽屉的 `extraActions` / `extra-action` 随之删除，故类型 `ArchiveExtraAction` 不再存在。
 * 这里保留本段说明，避免后来者又把它加回抽屉。
 */

/**
 * Phase 105 §三（方案 B）：**归档文件页签退役** —— 归档文件 / PDF / 文件版本能力并入
 * 「材料清单」的展开行与行内操作，全站只剩**一处**材料列表（不再有第二个列表）。
 *
 * **Phase 154 第 2 批：附件页签整体退役** —— 附件概念从前端彻底下线（材料只剩在线表格 /
 * 单文件两类），全类型统一四个页签：概览 · 材料清单 · 历史记录 · 流转记录。
 * 原 Phase 106 的「有表 5 个 / 无表 4 个」两套矩阵随之收敛为一套。
 */
const MATERIAL_TABS: ArchiveTabKey[] = [
  'overview',
  'content',
  'history',
  'timeline',
]

/**
 * 顶部主操作的**动作码**。由详情抽屉统一分发（见 `ArchiveDetailDrawer.runPrimaryAction`）。
 *
 * 刻意收成联合类型（而不是 `string`）：`switch` 漏分支时 `vue-tsc` 能报出来。
 */
export type ArchiveActionCode =
  /**
   * Phase 75 §2.2：维护档案：**整档「提交」**（`POST /archives/{id}/submit-maintenance`）
   * —— 取代 Phase 74 的「提交新材料（新增材料）」。
   */
  | 'submit_maintenance'
  /** 维护档案：切到「材料清单」页签（仅附件型档案回落「附件」，见抽屉分发）。 */
  | 'view_content'
  /**
   * 项目档案：提交审核 —— **草稿**与**已退回（`rejected`）重新提交**共用本动作码
   * （Phase 166：后端 `ARCHIVE_SUBMITTABLE_STATUSES` 本来就含 `rejected`，
   * `submit_archive()` 状态闸也放行，只有前端旧条件卡在 `status === 'draft'`）。
   */
  | 'submit_archive'
  /** 项目档案：审核（`can_review_archive`）。 */
  | 'review'
  /** 项目档案：审核中但本人不可审核 → 看流转记录。 */
  | 'view_timeline'
  /** Phase 91b 5：协作人「确认」（详情抽屉右上角，唯一入口） */
  | 'confirm_project_member'
  /** Phase 100 §1：协作人「**取消确认**」—— 已确认（`member.status === ready`）后
   * 回收自己材料编辑权的唯一入口。显示优先级**高于**「确认」。
   */
  | 'unconfirm_project_member'
  /**
   * Phase 102 §4.3：归档后修改的**两段式第二段**——详情页主按钮「提交修改（并审核）」。
   * 申报模式（`ARCHIVE_AMEND_DRAFT`）在填报页**只保存**，提交统一回到详情页点本按钮：
   * 有审核人 → `ARCHIVE_AMEND` 送审；无审核人 / 学院 / 超管 → 免审直接生效。
   * 显隐 = `detail.has_pending_amend && detail.can_submit_amend`（后端能力位，前端不判人）。
   */
  | 'submit_amend'

/** 顶部主操作。 */
export interface ArchiveAction {
  code: ArchiveActionCode
  label: string
  /** `el-button` 的 type。 */
  type?: 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'default'
  /** Phase 91b 6（乙）：入口常显，条件不满足时禁用并给出原因。 */
  disabled?: boolean
  disabledReason?: string
}

/** 当前材料摘要（`ArchiveEntryContent` 上抛的最小投影）。 */
export interface ArchiveEntrySummary {
  entry_id: number
  /** 学年（起始年）与学期 —— 历史记录 / 附件页签标题与来源列要用（Phase 72 起仅内部用）。 */
  year?: number
  term?: number
  /** 材料名（Phase 72；未命名时为 null）。 */
  title?: string | null
  /** 该材料绑定的表单实例（历史记录页按它取字段中文名，省一次详情请求）。 */
  form_instance_id?: number | null
  status: string
  can_edit: boolean
  /** Phase 72：能否提交（保存/提交分离后的独立能力位）。 */
  can_submit?: boolean
  can_finalize: boolean
  can_cancel: boolean
  can_reopen: boolean
  can_restore: boolean
}

export interface ArchiveActionInput {
  /** Phase 91b 6（乙）：不能确认的原因（后端下发）。 */
  confirm_blocked_reason?: string | null
  /** Phase 91b 5：协作人确认能力位（后端下发，前端不重算）。 */
  can_confirm_member?: boolean
  member_id?: number | null
  /** Phase 100 §1：协作人**取消确认**能力位（后端下发，前端不重算）。 */
  can_unconfirm_member?: boolean
  /** Phase 100 §1：不能取消确认的原因（如档案已提交 / 已归档 → 按钮置灰 + tooltip）。 */
  unconfirm_blocked_reason?: string | null
  /**
   * Phase 96 §0-5：当前用户**是否配置了档案审核人**
   * （`fetchMyReviewers('ARCHIVE').has_reviewer`）。**仅**用于教研提交文案两档切换；
   * 后端在提交时再终判。
   */
  hasReviewer?: boolean
  /**
   * Phase 96 §0-5：当前用户是否**教研**（`maintenance:configure` 且非超管 ——
   * Phase 95 §35.2 的判别键）。**仅**用于提交文案，不参与按钮显隐
   * （显隐仍由后端能力位决定，前端不拼角色）。
   */
  deptAdmin?: boolean
  detail: ArchiveDetail
  /**
   * 当前年度记录（维护档案才有；未就绪 / 无记录时为 null）。
   *
   * Phase 76 §2.1：维护档案主操作改读**档案级** `detail.can_attempt_submit_maintenance`，
   * 本字段 **不参与主操作解析** —— 仍保留在入参里（抽屉与其它页签按它取「当前材料」），
   * 便于后续主操作需要当前材料时不必改调用方。
   */
  entry: ArchiveEntrySummary | null
}

/**
 * 该档案下可见的页签。
 *
 * **Phase 154 第 2 批**：附件页签退役后，页签集合与档案类型 / `has_form` **都无关** ——
 * 恒为四个（概览 · 材料清单 · 历史记录 · 流转记录）。`archiveType` / `opts` 仅为
 * 兼容既有调用方保留（不再影响结果）。
 */
export function resolveArchiveTabKeys(
  archiveType?: string | null,
  opts?: { hasForm?: boolean },
): ArchiveTabKey[] {
  void archiveType
  void opts
  return [...MATERIAL_TABS]
}

/**
 * 默认页签。
 *
 * - **无表档案**（`hasForm === false`）→ 「材料清单」（它只有「上传文件」一个动作，
 *   材料清单是唯一主视图；也避免落到已被移除的「附件」页签）；
 * - **有表维护档案** → 「材料清单」；
 * - **有表项目档案** → 「概览」；
 * - 其余（历史档案）→ 「概览」。
 */
export function resolveDefaultTab(
  archiveType: string | null | undefined,
  opts?: { hasForm?: boolean },
): ArchiveTabKey {
  const hasForm = opts?.hasForm
  if (hasForm === false) return 'content'
  if (archiveType === 'PROJECT') return 'overview'
  if (archiveType === 'MAINTENANCE') return 'content'
  return 'overview'
}

/**
 * 维护档案主操作（Phase 76 §2.1 改写；Phase 83 §2.2 删掉「提交修改」例外）。
 *
 * 「提交新材料（新增材料）」已废 —— 主操作 = **「提交」= 整档提交**
 * （`POST /archives/{id}/submit-maintenance`：逐条材料生成 submit 版本 + PDF，档案进归档）。
 *
 * **恒为「提交」** —— 只读后端档案级能力位 `detail.can_attempt_submit_maintenance`
 * （维护档案 + 未归档 + 本人负责 / 管理员），**不设截止**；
 * 但**三布尔前置不满足时置灰**（Phase 107）：新版后端在详情里下发
 * `detail.submit_maintenance_blocked_reason`，前端据此 `disabled` + tooltip 说明原因，
 * 不再出现「按钮能点、一点就 400」。原因文案与提交接口的 400 同源。
 * 仅「已归档 / 非本人」才退化为「查看内容」。
 *
 * ⚠️ Phase 75 读的 `can_submit_maintenance` **后端从未装配**（`ArchiveDetail` 上没这个字段）
 * → 恒 `undefined` → 该位置**永远**显示「查看内容」（P75 验收 #1 端到端不可通过的根因）。
 * 本轮后端新增并**真装配** `can_attempt_submit_maintenance`，旧位已废弃移除。
 *
 * Phase 102 §4.3：**「提交修改」回到详情页**——Phase 83 曾因「只看状态不看人、非申请人
 * 一点就 403」把详情页的提交修改入口删掉、唯一入口收进填报页；现在显隐改由
 * `can_submit_amend`（修改中 + 本人申请人）把关，且优先级**高于**「提交」（见 `amendPrimary`）。
 */
/**
 * Phase 102 §4.3：**两段式第二段**的主按钮（维护 / 项目共用）。
 *
 * 申报模式（`review_kind=ARCHIVE_AMEND_DRAFT`）下填报页只「保存」，提交入口**回到详情页**：
 * 按钮显隐 = `has_pending_amend && can_submit_amend`（后端能力位——「修改中」**且本人是申请人**），
 * 文案按**该档案的审核链**分两档（`requires_review`，Phase 99 §4 读模型）：
 * 有审核人 →「提交修改并审核」（送 `ARCHIVE_AMEND`）；无 →「提交修改」（免审直接生效）。
 *
 * 优先级**最高**（高于「提交」/「查看内容」）——
 * 处于修改中的档案整档提交本来就被 Phase 101 闸门拦下，主按钮给提交修改才不误导。
 */
function amendPrimary(detail: ArchiveDetail): ArchiveAction | null {
  if (detail.has_pending_amend && detail.can_submit_amend) {
    return {
      code: 'submit_amend',
      label: detail.requires_review ? '提交修改并审核' : '提交修改',
      type: 'primary',
    }
  }
  return null
}

function maintenancePrimary(detail: ArchiveDetail): ArchiveAction {
  // Phase 102 §4.3：待提交修改 > 提交 > 查看审核进度 > 查看内容
  const amend = amendPrimary(detail)
  if (amend) return amend
  if (detail.can_attempt_submit_maintenance) {
    // Phase 107：**入口常显 + 前置不满足时置灰** ——
    // `can_attempt_submit_maintenance` 只看「状态 + 身份」（语义不变），
    // 前置（有没有材料 / 每份是否都填过 / 仅附件型有没有附件）由后端
    // `submit_maintenance_blocked_reason` 单独下发；有值即 `disabled` + tooltip，
    // 不再「点了才 400」。原因文案与提交接口的 400 **同一函数**产出。
    const blocked = detail.submit_maintenance_blocked_reason ?? null
    return {
      code: 'submit_maintenance',
      label: '提交',
      type: 'primary',
      disabled: Boolean(blocked),
      disabledReason: blocked ?? undefined,
    }
  }
  // Phase 101 §B：**审核中**（submitted / reviewing）→ 只显示「查看审核进度」。
  // 后端已禁止此时整档提交（`review_kind` 非空 / status=submitted 一律闸门拦下），
  // 前端不再回落成误导性的「查看内容」。
  const status = String(detail.status)
  if (status === 'submitted' || status === 'reviewing') {
    return { code: 'view_timeline', label: '查看审核进度', type: 'primary' }
  }
  // 已归档 / 非本人：没有提交入口，主操作退化为「查看内容」
  // （在别的页签时能把用户带回「材料清单」；已在其中时点击无副作用）。
  // Phase 83 §2.2：归档后修改的提交只在填报页，详情页不给任何提交入口。
  return { code: 'view_content', label: '查看内容', type: 'primary' }
}

/**
 * 项目档案主操作：按档案状态 + 后端能力位。
 *
 * Phase 96 §0-5：草稿提交的**文案**按角色 + 审核配置分档 —— **教研**（`deptAdmin`）
 * 有审核配置 →「提交审核档案」，无 →「提交档案」；学院 / 超管 / 教师沿用「提交项目」。
 * 只改**文案**，不改显隐（显隐仍看 `can_submit_project`）。
 *
 * **Phase 200 §2A 取代 Phase 166**：`rejected` 不再是档案状态 —— 退回后档案落 `draft`
 * （首次提交）或回到 `archived`（删除 / 修改申请），所以「退回后再提交」**就是草稿提交**，
 * 不需要再单独认 `rejected`，也不再出现「重新提交」这套文案（用户从退回通知里知道原因）。
 *
 * 能力位为假（例如协作人 `can_submit_project === false`）时仍是「查看内容」——
 * **不给协作人提交入口**，与旧口径一致。
 */
function projectPrimary(
  detail: ArchiveDetail,
  opts?: { hasReviewer?: boolean; deptAdmin?: boolean },
): ArchiveAction {
  const status = String(detail.status)
  const canSubmit = Boolean(detail.can_submit_project)

  // Phase 102 §4.3：待提交修改 > 提交项目 > 审核 > 查看归档文件
  // （Phase 83 曾删掉详情页的「提交修改」—— 那是**只看状态不看人**导致非申请人 403；
  //   现在按钮显隐由 `can_submit_amend`（= 修改中 + 本人申请人）把关，重新回到详情页。）
  const amend = amendPrimary(detail)
  if (amend) return amend
  // Phase 200 §2A：只有草稿可提交 —— 退回后档案本身就是草稿，文案不再区分「首提 / 重提」
  if (status === 'draft' && canSubmit) {
    if (opts?.deptAdmin) {
      return {
        code: 'submit_archive',
        label: opts.hasReviewer ? '提交审核档案' : '提交档案',
        type: 'primary',
      }
    }
    return { code: 'submit_archive', label: '提交项目', type: 'primary' }
  }
  if (status === 'submitted') {
    return detail.can_review_archive
      ? { code: 'review', label: '审核', type: 'primary' }
      : { code: 'view_timeline', label: '查看审核进度', type: 'primary' }
  }
  // Phase 105 §三：归档文件页签退役 → 项目档案已归档 / 只读时的回落主操作 =「查看内容」
  // （与维护档案同口径；「上传文件」在材料清单页签内，Phase 240 起「+ 新增材料」已下线）。
  return { code: 'view_content', label: '查看内容', type: 'primary' }
}

/**
 * 解析顶部**唯一**主操作；没有任何合理动作时返回 `null`（顶部只留标题与状态标签）。
 *
 * Phase 100 §1：项目档案协作人的优先级 = **取消确认 > 确认 > 提交项目 > 查看归档文件**。
 */
export function resolvePrimaryAction(input: ArchiveActionInput): ArchiveAction | null {
  // Phase 100 §1：已确认的协作人 → 主操作「取消确认」（档案已提交 / 已归档时置灰说明原因）。
  if (input.can_unconfirm_member || input.unconfirm_blocked_reason)
    return {
      code: 'unconfirm_project_member',
      label: '取消确认',
      type: 'info',
      disabled: !input.can_unconfirm_member,
      disabledReason: input.unconfirm_blocked_reason ?? undefined,
    }
  // Phase 91b 5：优先级 **确认 > 提交项目 > 查看归档文件**
  if (input.can_confirm_member)
    return {
      code: 'confirm_project_member',
      label: '确认',
      type: 'primary',
      disabled: Boolean(input.confirm_blocked_reason),
      disabledReason: input.confirm_blocked_reason ?? undefined,
    }
  if (input.detail.archive_type === 'MAINTENANCE') {
    return maintenancePrimary(input.detail)
  }
  return projectPrimary(input.detail, {
    hasReviewer: input.hasReviewer === true,
    deptAdmin: input.deptAdmin === true,
  })
}
