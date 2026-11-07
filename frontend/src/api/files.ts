import http from './http'
import type { ApiEnvelope } from './types'

/** 预览/打印票据（Phase 11 契约）。 */
export interface PreviewTicket {
  ticket: string | null
  content_url: string | null
  expires_in: number
  file_type: string | null
  conversion_status: string | null
  pending: boolean
  message: string | null
}

/** 转换状态（Phase 10 契约）。 */
export interface ConversionStatus {
  file_id: number
  archive_id: number | null
  file_kind: string
  file_type: string
  conversion_status: string
  conversion_error: string | null
  error_code: number | null
  attempt: number
  started_at: string | null
  next_retry_at: string | null
  pdf_file_id: number | null
  pages: number | null
  preview_available: boolean
  retry_allowed: boolean
  max_retries: number
}

/** 签发档案当前版本预览票据；Office 未转换完成时 pending=true 且无票据。 */
export async function createArchivePreviewTicket(archiveId: number): Promise<PreviewTicket> {
  const response = await http.post<ApiEnvelope<PreviewTicket>>(
    `/archives/${archiveId}/preview-ticket`
  )
  return response.data.data as PreviewTicket
}

/** 签发指定版本预览票据。 */
export async function createVersionPreviewTicket(versionId: number): Promise<PreviewTicket> {
  const response = await http.post<ApiEnvelope<PreviewTicket>>(
    `/archive-versions/${versionId}/preview-ticket`
  )
  return response.data.data as PreviewTicket
}

/** 查询转换状态与错误摘要。 */
export async function fetchConversionStatus(fileId: number): Promise<ConversionStatus> {
  const response = await http.get<ApiEnvelope<ConversionStatus>>(`/files/${fileId}/conversion`)
  return response.data.data as ConversionStatus
}

/** 重试失败的转换。 */
export async function retryConversion(fileId: number): Promise<void> {
  await http.post(`/files/${fileId}/conversion/retry`)
}

/**
 * 用票据流式读取内容（PDF.js / 图片预览）。
 *
 * 票据路径无需 Authorization；PDF.js 分段加载时对同一 URL 发起 Range 请求，
 * 后端返回 206/416。返回原始 Blob 交由 `<object>`/PDF.js 渲染。
 */
export async function fetchContentWithTicket(fileId: number, ticket: string): Promise<Blob> {
  const response = await http.get(`/files/${fileId}/content`, {
    params: { ticket },
    responseType: 'blob',
  })
  return response.data as Blob
}

/** 批量下载（同步小批量 ZIP）。 */
export async function batchDownloadArchives(archiveIds: number[]): Promise<Blob> {
  const response = await http.post('/archives/batch-download', { archive_ids: archiveIds }, {
    responseType: 'blob',
  })
  return response.data as Blob
}

/**
 * Phase 91 §2.5.3：直接读取文件内容（成员附件预览 / 下载共用入口）。
 *
 * 与 `fetchContentWithTicket` 走同一个后端 `GET /files/{file_id}/content`，
 * 但不带票据（依赖会话鉴权 + `archive:download` 权限校验）；返回原文件 Blob。
 */
export async function fetchFileContent(fileId: number): Promise<Blob> {
  const response = await http.get(`/files/${fileId}/content`, {
    responseType: 'blob',
  })
  return response.data as Blob
}
