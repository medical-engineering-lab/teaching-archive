/**
 * 年度记录「内容 / 版本」的展示工具（Phase 66）。
 *
 * 从 `ArchiveEntryContent.vue` 抽出的**纯展示逻辑**，供两个页签共用（不复制）：
 * - `ArchiveContentTab`（「材料清单」页签，经 `ArchiveEntryContent`）；
 * - `ArchiveHistoryTab`（历史版本页签：版本预览 / 对比 / 回退）。
 *
 * 口径：维护档案「历史版本」= **内容快照**（`archive_revision`），与档案的
 * **文件/PDF 版本**（`detail.versions`，归「成果」页签）是两个维度，不合并。
 */

import { getFormInstance } from '@/api/forms'

/** 字段值 → 单行可读文本（对象 / 数组按 JSON 展示，不丢信息）。 */
export function formatEntryCell(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value || '—'
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

/** 版本内容 → 「字段行」列表（label 优先，读不到标签时退化为 key）。 */
export function entryContentRows(
  content: Record<string, unknown> | null | undefined,
  labels: Record<string, string>,
): { key: string; label: string; text: string }[] {
  if (!content) return []
  return Object.keys(content).map((key) => ({
    key,
    label: labels[key] ?? key,
    text: formatEntryCell(content[key]),
  }))
}

/** 两版内容对比行：取 key 并集，标出有变化的（按 key 排序保证稳定）。 */
export function entryDiffRows(
  a: Record<string, unknown> | null | undefined,
  b: Record<string, unknown> | null | undefined,
  labels: Record<string, string>,
): { key: string; label: string; left: string; right: string; changed: boolean }[] {
  const left = a ?? {}
  const right = b ?? {}
  const keys = [...new Set([...Object.keys(left), ...Object.keys(right)])].sort()
  return keys.map((key) => {
    const leftText = formatEntryCell(left[key])
    const rightText = formatEntryCell(right[key])
    return {
      key,
      label: labels[key] ?? key,
      left: leftText,
      right: rightText,
      changed: leftText !== rightText,
    }
  })
}

/** 版本类型中文（保存 / 提交 / 回退 / 附件）。 */
export function entryRevisionTypeLabel(changeType: string | null | undefined): string {
  if (changeType === 'submit') return '提交'
  if (changeType === 'restore') return '回退'
  if (changeType === 'attachment') return '附件'
  return '保存'
}

/**
 * 读某表单实例的「字段 key → 中文 label」映射。
 *
 * 读不到实例（无在线表 / 网络失败）时返回空对象 —— 调用方退化为显示 key，**不阻断**。
 */
export async function loadEntryFieldLabels(
  instanceId: number | null | undefined,
): Promise<Record<string, string>> {
  if (!instanceId) return {}
  try {
    const instance = await getFormInstance(instanceId)
    const map: Record<string, string> = {}
    for (const field of instance.fields ?? []) map[field.key] = field.label
    return map
  } catch {
    return {}
  }
}
