/**
 * 2026-10-05：预览分流 —— 图片必须走 <img>。
 *
 * 背景：`PdfViewer` 渲染不了图片，它的 iframe 兜底会被 `X-Frame-Options: DENY` 拒载
 * （页面直接报「拒绝连接」）。所以判定函数必须覆盖常见图片后缀且大小写不敏感。
 */
import { describe, expect, it } from 'vitest'

import { isImagePreview } from '@/utils/preview'

describe('isImagePreview', () => {
  it('常见图片后缀都算图片（大小写不敏感）', () => {
    for (const t of ['png', 'PNG', 'jpg', 'jpeg', 'gif', 'webp', 'bmp']) {
      expect(isImagePreview(t)).toBe(true)
    }
  })

  it('PDF / Office / 空值不算图片', () => {
    for (const t of ['pdf', 'docx', 'xlsx', '', null, undefined]) {
      expect(isImagePreview(t)).toBe(false)
    }
  })
})
