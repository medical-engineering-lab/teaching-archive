/** 二进制响应落盘：后端下载/导出接口返回 Blob，统一走浏览器下载。 */

export function saveBlob(blob: Blob, fileName: string): void {
  const payload = blob instanceof Blob ? blob : new Blob([blob])
  const url = URL.createObjectURL(payload)
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', fileName || 'download')
  link.style.display = 'none'
  document.body.appendChild(link)
  // 部分 Edge 版本对未聚焦的合成 click 不执行下载，MouseEvent 更稳定。
  link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }))
  link.remove()
  // 等浏览器消费完 download 导航后再释放对象地址；同步 revoke 在 Edge/Chrome
  // 下可能让下载请求拿到空内容或直接不触发。
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** 从 Content-Disposition 中取文件名，取不到时回退给调用方。 */
export function fileNameFromHeader(header: string | undefined, fallback: string): string {
  if (!header) return fallback
  const matched = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (matched) {
    try {
      return decodeURIComponent(matched[1])
    } catch {
      return matched[1]
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  return plain ? plain[1] : fallback
}
