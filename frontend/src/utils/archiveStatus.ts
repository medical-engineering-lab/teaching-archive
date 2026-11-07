/**
 * 档案状态展示映射（Phase 66 抽出，供**列表页与详情页共用**，不再各写一套）。
 *
 * 口径（`docs/archive-status-rework.md`、`docs/frontend.md`）：档案状态只有
 * `draft 草稿 / submitted 审核中 / archived 已归档 / void 已撤销`，
 * **不存在 `normal`**；「未归档」是派生口径（`draft + submitted`），不是状态值。
 *
 * Phase 200 §2A：**`rejected` 不再是档案状态** —— 退回不写 `archive.status`
 * （首次提交退回落 `draft`，删除 / 修改申请退回回 `prev_status` / `archived`）。
 * 「已退回」是**审核结论**，不是档案状态，也不再出现在管理端状态筛选中；
 * 历史 API 的 rejected 判据仅为兼容保留，前端不参与计算，也不给它配状态标签。
 *
 * Phase 164（用户 2026-10-19 裁决）：`void` 的中文文案 **「已作废」→「已撤销」**。
 *
 * 为什么不删这个状态值：**项目档案的撤销仍在用 `void`**（维护档案的「撤销」已经
 * 改成整档物理删除，不再产生 `void`）。只改文案、`value` 不动，避免存量数据与
 * 后端枚举对不上。
 *
 * ⚠️ 别和**材料级**的「已作废」混起来：`maintenance_item.status = cancelled`
 * 在 `ArchiveEntryContent` 里仍显示「已作废」（那是材料被撤销取消，不是档案状态）。
 */

export const ARCHIVE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  submitted: '审核中',
  archived: '已归档',
  void: '已撤销',
}

export const ARCHIVE_STATUS_TAGS: Record<string, string> = {
  draft: 'info',
  submitted: 'warning',
  archived: 'success',
  void: 'danger',
}

/**
 * 派生口径「未归档」的构成状态（Phase 200 §2A：`rejected` 已剔除）。
 *
 * 与后端 `archive_repository._UNARCHIVED_ARCHIVE_STATUSES` 同一份口径。
 */
export const UNARCHIVED_STATUSES = ['draft', 'submitted']

/** 状态中文（未收录的取值原样返回，后端加值不会静默变空白）。 */
export function archiveStatusText(status: string | undefined | null): string {
  if (!status) return '-'
  return ARCHIVE_STATUS_LABELS[status] ?? status
}

/** 状态 → `el-tag` 类型。 */
export function archiveStatusTag(status: string | undefined | null): string {
  if (!status) return 'info'
  if (UNARCHIVED_STATUSES.includes(status)) return 'info'
  return ARCHIVE_STATUS_TAGS[status] ?? 'info'
}

/*
 * Phase 130 §A5：「修改中」**显式化**。
 *
 * `archive.review_kind === 'ARCHIVE_AMEND_DRAFT'`（归档后修改草稿）此前**只在详情抽屉里
 * 驱动一个按钮** —— tag / 列表 / 概览卡片**都不显示**，于是全库已有的若干档案其实处于
 * 一种「**隐藏的修改中**」。Phase 130 让「建材料」也进这个状态（§A2）后，更多档案会进来，
 * 不显式化就是**静默状态变更**（违背《当前口径》§0.1）—— 故 tag / 列表状态列统一标注。
 */

/** 档案是否处于「归档后修改草稿」（= 修改中）。 */
export function isAmendDraft(reviewKind: string | null | undefined): boolean {
  return reviewKind === 'ARCHIVE_AMEND_DRAFT'
}

/** 状态文案 + 「修改中」后缀（如 `已归档 · 修改中`）。 */
export function archiveStatusTextWithAmend(
  status: string | undefined | null,
  reviewKind?: string | null,
): string {
  const base = archiveStatusText(status)
  return isAmendDraft(reviewKind) ? `${base} · 修改中` : base
}

/** 状态 → `el-tag` 类型（「修改中」用 `warning`，与「审核中」同色系，别被当成纯成功态）。 */
export function archiveStatusTagWithAmend(
  status: string | undefined | null,
  reviewKind?: string | null,
): string {
  return isAmendDraft(reviewKind) ? 'warning' : archiveStatusTag(status)
}

/**
 * 档案类型中文（Phase 34：维护档案 / 项目档案；历史数据为 null）。
 */
export function archiveTypeLabel(archiveType: string | null | undefined): string {
  if (archiveType === 'MAINTENANCE') return '维护档案'
  if (archiveType === 'PROJECT') return '项目档案'
  return '历史档案'
}

/*
 * Phase 105 §八.2：**删除** `maintenanceStatusText()`。
 *
 * 原实现把维护档案的 `draft` 显示成「进行中」，但 `archive.status` 只有 5 个值
 * （`draft 草稿 / submitted 审核中 / rejected 已退回 / archived 已归档 / void 已撤销`），
 * 维护档案的 `draft` 就该显示「草稿」—— 多一个别名只会让人以为存在第 6 种状态。
 * 三处调用（`ArchiveDetailDrawer` / `ArchivesView` / `ArchiveOverviewTab`）统一改用
 * `archiveStatusText`；项目档案派生的「进行中」只留在 `utils/projectStatus.ts`
 * （项目管理状态），不进档案状态标签。
 */
