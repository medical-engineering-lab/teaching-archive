/**
 * **Blob 下载请求的错误解包**（Phase 167 §7）。
 *
 * 背景：所有下载接口都是 `responseType: 'blob'`。一旦后端返回 4xx / 5xx，
 * axios 会把**错误体也包成 Blob** —— `http.ts` 的响应拦截器读到的是一个 Blob 而不是
 * `{ code, message }` 信封，`messageForCode(undefined)` 于是落成「请求失败」，
 * 后端辛苦写的「该档案没有可下载的归档材料：材料 1105 无非空版本」被整句吞掉。
 *
 * 做法：读 Blob 文本 → 解析 JSON 信封 → 用**同一个** `messageForCode` 换中文文案 →
 * 写回**原错误对象**的 `message`（保留 stack / config / response，调用方照常
 * `catch (err) { err.message }`）。
 *
 * 配套约定：这些请求一律带 `silent: true`，由页面 / 预览弹窗展示后端原文，
 * 避免拦截器先弹一次「请求失败」、随后页面再弹一次真话（用户只记住前一句）。
 */

import { messageForCode } from '@/utils/error-message'

/** 后端统一响应信封（只取错误场景用得到的三项）。 */
export interface BlobErrorEnvelope {
  code?: number
  message?: string
  data?: unknown
}

/**
 * 读出 Blob 的文本内容。
 *
 * 优先 `Blob.text()`；老浏览器 / 测试环境（jsdom 的 Blob 没有 `text`）退回 `FileReader`。
 * 两条路都失败才抛 —— 不要静默返回空串（否则「解析不出信封」和「读不到内容」没法区分）。
 */
export function readBlobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text()
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error ?? new Error('读取文件内容失败'))
    reader.readAsText(blob)
  })
}

/**
 * 把「blob 请求失败」翻成带**后端原文**的错误。
 *
 * 不是 JSON（502 的 HTML 错误页 / 空 blob）时原样抛回 —— 调用方的兜底文案仍然生效。
 * 返回 `Promise<never>`，便于在 `catch` 里直接 `return rethrowBlobError(err)`。
 */
export async function rethrowBlobError(err: unknown): Promise<never> {
  const response = (err as { response?: { data?: unknown } } | null)?.response
  const data = response?.data
  if (typeof Blob !== 'undefined' && data instanceof Blob) {
    let envelope: BlobErrorEnvelope | null = null
    try {
      envelope = JSON.parse(await readBlobText(data)) as BlobErrorEnvelope
    } catch {
      // 不是 JSON（后端 502 的 HTML 错误页 / 空 blob）→ 落回调用方的兜底
      envelope = null
    }
    if (envelope && typeof envelope === 'object' && envelope.code) {
      const message = messageForCode(envelope.code, envelope.message)
      if (err instanceof Error) {
        err.message = message
        return Promise.reject(err)
      }
      return Promise.reject(new Error(message))
    }
  }
  return Promise.reject(err)
}
