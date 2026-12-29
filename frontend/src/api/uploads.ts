import http from './http'
import type { ApiEnvelope } from './types'

/** 上传入口：与后端 `uploads.py` 的 `entry` 取值一一对应。 */
export type UploadEntry = 'material' | 'attachment' | 'amend'

/** 材料用途（2026-12-23）：`evidence` = 表29 佐证材料行（只收压缩包）。 */
export type UploadPurpose = 'evidence'

/** 后端下发的「入口级上传策略」：该入口真正使用的那份扩展名 + 上限。 */
export interface UploadPolicy {
  allowed_extensions: string[]
  max_bytes: number
}

/**
 * 拉取上传策略（Phase 116-(b)）：`GET /uploads/policy?entry=...`，**登录即可读**。
 *
 * 单一真源 —— 前端不再持有编译期扩展名快照，`accept` 与预检都从这里取，
 * 与后端**同一份**。取失败由调用方（`@/utils/uploadPolicy`）一律从宽。
 *
 * `purpose` 可选：传 `evidence` 时后端返回佐证压缩包专用策略（优先于 `entry`）。
 */
export async function fetchUploadPolicy(
  entry: UploadEntry,
  purpose?: UploadPurpose,
): Promise<UploadPolicy> {
  const response = await http.get<ApiEnvelope<UploadPolicy>>('/uploads/policy', {
    params: purpose ? { entry, purpose } : { entry },
    silent: true,
  })
  return response.data.data as UploadPolicy
}
