/**
 * 材料 / 表单附件上传预检（Phase 22 前端打磨；Phase 115 接线到全部入口；
 * Phase 116-A1 后续：**停止**扩展名硬拦；Phase 116-(b)：扩展名判据改由后端下发）。
 *
 * ## 前端拆两层，各管各的
 *
 * | 层 | 载体 | 现在判什么 | 为什么 |
 * |---|---|---|---|
 * | **硬拦（预检）** | `attachmentUploadError` | 空文件 + > 50MB | 这两个是**代码常量**（稳定） |
 * | **软提示** | `el-upload` 的 `accept` | 后端下发的扩展名清单 | 只是选择器前置过滤，**可绕过、不作判据** |
 *
 * **扩展名不再由前端持有编译期快照** —— 它的判据在后端库配置
 * `upload.allowed_extensions`（Phase 116 A1 起材料链也改读它），**管理员随时可改**；
 * 前端若拿编译期常量当门禁，管理员一改就变成**假拒绝**（把后端本来接受的
 * 文件挡在浏览器里）。原则：**消费侧宽 —— 前端不得比后端严**。
 *
 * Phase 116-(b) 起，扩展名清单改由后端 `GET /uploads/policy` 下发（单一真源），
 * 见 `@/utils/uploadPolicy`：`accept` 从那里取、预检把下发清单作为第 3 参传入。
 *
 * ⚠️ 本判据只覆盖「材料 / 表单附件链」的三个后端端点（都走
 * `form_attachment_service.validate_upload`）：`/archives/{id}/entries/upload`、
 * `/archive-entries/{entry_id}/attachments`、`/form-attachments`。
 * **归档后修改申请附件不在其中**（`archive_service.request_amend` → `file_service.store_upload`，
 * 走全局白名单 + 全局 max_file_size）—— **不得**把本判据套到那个入口上。
 * 判据清点与合一方案见 `docs/phase116-extension-unification.md`。
 */

// 2026-12-23 用户口径：「修改上传文件大小限制为 50M」—— 与后端 `MAX_ATTACHMENT_BYTES` 同口径。
export const ATTACHMENT_MAX_BYTES = 50 * 1024 * 1024

/**
 * 上传预检：返回错误信息；`null` 表示通过。
 *
 * @param allowed 扩展名清单（**来自后端下发**，见 `@/utils/uploadPolicy`）。
 *   **不传 = 不判扩展名** —— 于是只判空文件与 50MB（消费侧宽）。
 *   传了就按清单判（含「无后缀」；大小写不敏感）。
 */
export function attachmentUploadError(
  fileName: string,
  size: number,
  allowed?: readonly string[],
  maxBytes?: number,
): string | null {
  if (allowed) {
    const dot = fileName.lastIndexOf('.')
    const extension = dot >= 0 ? fileName.slice(dot).toLowerCase() : ''
    if (!allowed.includes(extension)) {
      return `不支持的附件类型「${extension || '无后缀'}」；允许：${allowed.join(' / ')}`
    }
  }
  if (size <= 0) return '附件内容为空'
  // 2026-12-23：上限由后端下发的上传策略决定（`GET /uploads/policy` 的 `max_bytes`）：
  // 材料链 50MB；表29 佐证压缩包 100MB。取不到（不传）→ 回退 50MB 常量（从宽原则见文件头）。
  const limit = typeof maxBytes === 'number' && maxBytes > 0 ? maxBytes : ATTACHMENT_MAX_BYTES
  if (size > limit) {
    return `附件超过大小上限（${Math.round(limit / (1024 * 1024))}MB）`
  }
  return null
}

/** 人类可读大小（附件列表展示）。 */
export function formatAttachmentSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
