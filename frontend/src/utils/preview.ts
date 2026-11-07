/**
 * 预览分流（2026-10-05）。
 *
 * 背景：`PdfViewer` 解析不了非 PDF（图片会被渲染成禁止图标），它的兜底是
 * `<iframe :src>`；而 nginx 对 `/api/` 响应带 `X-Frame-Options: DENY`，
 * iframe 会被浏览器直接拒载（页面报「拒绝连接」）。
 *
 * 所以**原文件是图片时必须走 `<img>`**，与档案详情的做法保持一致；
 * 其余（PDF / 转换后的 PDF）仍交给 `PdfViewer`。
 */
const IMAGE_TYPES = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'])

export function isImagePreview(fileType: string | null | undefined): boolean {
  return !!fileType && IMAGE_TYPES.has(fileType.toLowerCase())
}
