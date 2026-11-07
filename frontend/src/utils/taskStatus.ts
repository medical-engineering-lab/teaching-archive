/**
 * 任务与任务项状态的展示映射（Phase 16.4 审核闭环）。
 *
 * 口径见 `docs/database.md`：
 * - 任务项：`pending 待提交 → submitted 已提交 →(受理) reviewing 待审核 →(通过) completed 已完成`；
 *   `submitted/reviewing →(退回) rejected 已退回`（可重提）；另有 `overdue 已逾期`、`waived 已豁免`、`cancelled 已取消`。
 * - 任务汇总：`pending 进行中 / partial 部分完成 / completed 已完成 / overdue 已逾期 / cancelled 已取消`。
 * 仅 `completed`（审核通过）计入完成率。
 */

export type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

export const TASK_ITEM_STATUS_LABELS: Record<string, string> = {
  pending: '待提交',
  submitted: '已提交',
  reviewing: '待审核',
  rejected: '已退回',
  completed: '已完成',
  overdue: '已逾期',
  waived: '已豁免',
  cancelled: '已取消',
}

export const TASK_ITEM_STATUS_TAGS: Record<string, TagType> = {
  pending: 'info',
  submitted: 'warning',
  reviewing: 'primary',
  rejected: 'danger',
  completed: 'success',
  overdue: 'danger',
  waived: 'info',
  cancelled: 'info',
}

export const TASK_STATUS_LABELS: Record<string, string> = {
  pending: '进行中',
  partial: '部分完成',
  completed: '已完成',
  overdue: '已逾期',
  cancelled: '已取消',
}

export const TASK_STATUS_TAGS: Record<string, TagType> = {
  pending: 'info',
  partial: 'warning',
  completed: 'success',
  overdue: 'danger',
  cancelled: 'info',
}

/** 学期展示名（后端也会下发 `term_name`，此处用于筛选下拉）。 */
export const TERM_OPTIONS: { label: string; value: 0 | 1 | 2 }[] = [
  { label: '全学年', value: 0 },
  { label: '第一学期', value: 1 },
  { label: '第二学期', value: 2 },
]

/** 可提交的任务项状态（与后端 `submit_item` 前置一致）。 */
export const SUBMITTABLE_ITEM_STATUSES = ['pending', 'overdue', 'rejected'] as const

export function itemStatusLabel(status: string): string {
  return TASK_ITEM_STATUS_LABELS[status] ?? status
}

export function itemStatusTag(status: string): TagType {
  return TASK_ITEM_STATUS_TAGS[status] ?? 'info'
}

export function taskStatusLabel(status: string): string {
  return TASK_STATUS_LABELS[status] ?? status
}

export function taskStatusTag(status: string): TagType {
  return TASK_STATUS_TAGS[status] ?? 'info'
}

export function canSubmitItem(status: string): boolean {
  return (SUBMITTABLE_ITEM_STATUSES as readonly string[]).includes(status)
}
