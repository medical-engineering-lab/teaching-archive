/**
 * 文件转换状态展示（Phase 66 从 `ArchivesView.vue` 抽出，供概览 / 成果页签共用）。
 *
 * 口径（Phase 23 阶段三 3.2）：转换失败**不阻断**流程，界面可见且可重试。
 */

export const CONVERSION_LABELS: Record<string, string> = {
  pending: '待转换',
  processing: '转换中',
  success: '已转换',
  failed: '转换失败',
}

/** 转换状态中文（未知取值显示 `—`，避免出现空白单元格）。 */
export function conversionLabel(status: string | null | undefined): string {
  return (status && CONVERSION_LABELS[status]) || '—'
}

/** 转换状态 → `el-tag` 类型。 */
export function conversionTagType(status: string | null | undefined): string {
  if (status === 'success') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'processing') return 'warning'
  return 'info'
}
