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
