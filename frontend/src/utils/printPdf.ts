/**
 * 打印 PDF Blob（Phase 338，2026-12-05 用户口径「弹出界面提供预览 / 下载 / 打印」）。
 *
 * ```text
 * 为什么不用开新标签再让用户自己点打印：
 *   - 全站禁止页面自己开新标签（Phase 156/161 收敛到唯一的 PdfPreviewDialog + usePdfPreview，
 *     有反向守卫测试钉着）；
 *   - 新标签里还要用户自己找打印按钮，等于没做这个功能。
 * ```
 *
 * 做法：**隐藏 iframe + 浏览器内置 PDF 阅读器 + `contentWindow.print()`**。
 * Chrome / Edge 里 iframe 加载 `blob:` 的 PDF 会走同一套内置阅读器，`print()` 直接弹系统
 * 打印对话框；Firefox 同理。不需要再把 PDF.js 的 canvas 转图片（那样会丢矢量、丢选文）。
 *
 * 生命周期：打印对话框是**模态**的，但 `print()` 不返回 Promise —— 只能在设定时间后回收
 * iframe 与 object URL（浏览器此时已把 PDF 读完，回收不影响正在进行的打印）。
 */

/** 打印对话框关掉后回收资源的宽限时间（够慢机器渲染完）。 */
const CLEANUP_DELAY_MS = 60_000

/**
 * 打印一个 PDF Blob。
 *
 * @param blob  PDF 内容（后端渲染好的归档件 / 由原件转出的 PDF）
 * @param title 仅用于 devtools 里的 iframe 标题，浏览器打印头取 PDF 自身的元信息
 */
export function printPdfBlob(blob: Blob, title = '打印'): void {
  const url = URL.createObjectURL(blob)
  const frame = document.createElement('iframe')
  frame.title = title
  frame.setAttribute('aria-hidden', 'true')
  // visibility:hidden 而不是 display:none —— 后者的 iframe 在部分浏览器里不加载 PDF
  frame.style.cssText =
    'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden'

  let disposed = false
  const dispose = (): void => {
    if (disposed) return
    disposed = true
    frame.remove()
    URL.revokeObjectURL(url)
  }

  frame.onload = () => {
    try {
      const view = frame.contentWindow
      if (!view) throw new Error('打印窗口不可用，请改用「下载」后打印')
      view.focus()
      view.print()
    } catch (err) {
      dispose()
      throw err
    }
    // 打印对话框多久关掉不可知，到点再回收
    setTimeout(dispose, CLEANUP_DELAY_MS)
  }

  frame.src = url
  document.body.appendChild(frame)
}
