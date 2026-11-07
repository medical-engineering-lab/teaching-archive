/**
 * Phase 50：项目档案**派生状态**的展示口径（与后端 `_project_status` 一一对应）。
 *
 * 待配置 = 学院下发但没负责人；进行中 = 已配置；已提交 = 提交 / 审核中；
 * 已退回 / 已归档 / 已撤销（void）沿用档案状态。撤销 = void，不是删除。
 */
export type ProjectStatusKey =
  | 'pending_config'
  | 'in_progress'
  | 'submitted'
  | 'rejected'
  | 'archived'
  | 'cancelled'

export interface ProjectStatusMeta {
  label: string
  tag: 'info' | 'primary' | 'warning' | 'danger' | 'success'
}

export const PROJECT_STATUS_META: Record<ProjectStatusKey, ProjectStatusMeta> = {
  pending_config: { label: '待配置', tag: 'info' },
  in_progress: { label: '进行中', tag: 'primary' },
  submitted: { label: '已提交', tag: 'warning' },
  rejected: { label: '已退回', tag: 'danger' },
  archived: { label: '已归档', tag: 'success' },
  cancelled: { label: '已撤销', tag: 'info' },
}

/** 取一行项目档案的状态展示（未知派生状态回退原文，未知标签给 info）。 */
export function projectStatusMeta(row: {
  status: string
  project_status?: string | null
}): ProjectStatusMeta {
  const key = row.project_status
  if (key && key in PROJECT_STATUS_META) return PROJECT_STATUS_META[key as ProjectStatusKey]
  return { label: row.status || '—', tag: 'info' }
}

/** 待配置 / 进行中 / 已退回 允许 撤销与编辑；审核中与终态只读（后端同样强制）。 */
export function isProjectEditable(row: { project_status?: string | null }): boolean {
  return ['pending_config', 'in_progress', 'rejected'].includes(row.project_status ?? '')
}

/** 配置按钮文案只由配置维度状态决定，不再拿「有没有负责人」冒充配置进度。 */
export function projectConfigButtonText(
  row: { config_status?: string | null; project_status?: string | null },
): string {
  const configStatus = row.config_status
  if (configStatus === 'configured') return '调整配置'
  if (configStatus === 'configuring') return '继续配置'
  if (configStatus === 'pending_config') return '配置'
  // 兼容前端先上线、后端旧响应暂无 config_status 的短窗口
  return row.project_status === 'pending_config' ? '配置' : '继续配置'
}

/** 项目是否仍需配置：有负责人但配置未完成也算。 */
export function projectNeedsConfig(row: {
  config_status?: string | null
  project_status?: string | null
}): boolean {
  if (row.config_status) return row.config_status !== 'configured'
  return row.project_status === 'pending_config'
}
