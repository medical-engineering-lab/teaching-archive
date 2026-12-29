/**
 * Phase 241：表格「附件列」的前端取值助手。
 *
 * 单元格里存的是 `{attachment_id, file_name, file_size}`（上传接口原样回写）；
 * 老数据 / 未上传时可能是 `null`、空串，甚至历史文本 —— 这里统一收敛成
 * `FieldAttachmentRef | null`，模板只判真假，不再散写 `typeof`。
 *
 * 抽成纯函数是为了能测：jsdom 里 `el-table` 不渲染真实行插槽（`$index` 为空），
 * 表格内单元格的分支只能靠源码契约钉，取值逻辑放这里用单测验。
 */
import type { FieldAttachmentRef } from '@/api/forms'

/** 取某行某列的附件引用；不是对象（老数据 / 空）就是没有。 */
export function attachmentRefOf(
  row: Record<string, unknown> | undefined,
  fieldKey: string,
): FieldAttachmentRef | null {
  const raw = row?.[fieldKey]
  if (raw && typeof raw === 'object' && 'attachment_id' in (raw as Record<string, unknown>)) {
    const ref = raw as unknown as FieldAttachmentRef
    return ref.attachment_id ? ref : null
  }
  return null
}

/** 文件大小文案：≥1MB 显示一位小数，其余取整 KB（最小 1 KB）。 */
export function attachmentSizeText(ref: FieldAttachmentRef): string {
  const kb = ref.file_size / 1024
  return kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(kb))} KB`
}

/**
 * Phase 353（2026-12-23 用户反馈）：**同一个人连续的几行共用一份 PDF（合集）**。
 *
 * 取行 `row` 在「分组列」`groupKey` 上的值：字符串/数字直接转字符串；数组（多选）用
 * `|` 连起来。空 / 缺失 → `''`（视为**没有分组成员**，不参与共享 —— 避免把一堆
 * 还没填「听课教师」的空行全绑到同一个「空」组里）。
 */
export function shareGroupKeyOf(
  row: Record<string, unknown> | undefined,
  groupKey: string,
): string {
  const raw = row?.[groupKey]
  if (raw === null || raw === undefined) return ''
  if (Array.isArray(raw)) {
    return raw
      .map((part) => String(part ?? '').trim())
      .filter((part) => part.length > 0)
      .join('|')
  }
  return String(raw).trim()
}

/**
 * 行 `index`（`rows[index]`）的**连续同组区间** `[start, end]`（闭区间）：
 * 向上/向下扩展，直到「分组键值相同且非空」不再成立。
 *
 * - 分组键值 `''` → `null`（该行不参与共享）；
 * - `rows[index]` 不存在 → `null`；
 * - 只有一行成组（上下都不同）→ 仍返回 `[index, index]`（调用方判 `start===end` 即可）。
 */
export function contiguousShareGroup(
  rows: Record<string, unknown>[],
  index: number,
  groupKey: string,
): { start: number; end: number } | null {
  const value = shareGroupKeyOf(rows[index], groupKey)
  if (!value) return null
  let start = index
  let end = index
  while (start > 0 && shareGroupKeyOf(rows[start - 1], groupKey) === value) start -= 1
  while (end < rows.length - 1 && shareGroupKeyOf(rows[end + 1], groupKey) === value) end += 1
  return { start, end }
}

/** 共享组内是否**已有别的行**引用了同一个附件 id（决定删除时是否只清引用不软删附件）。 */
export function isSharedAttachment(
  rows: Record<string, unknown>[],
  index: number,
  fieldKey: string,
  attachmentId: number,
): boolean {
  return rows.some((row, i) => {
    if (i === index) return false
    const ref = attachmentRefOf(row, fieldKey)
    return ref !== null && ref.attachment_id === attachmentId
  })
}
