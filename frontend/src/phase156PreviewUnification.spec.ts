/**
 * Phase 156：**预览统一为一个弹窗** + 文件材料操作列简化。
 *
 * 交办单 §2 的背景（本文件要钉的口径）：
 *
 * ```text
 * 改之前（两套交互）
 *   文件材料         → 页面内弹窗（Phase 155 的 MaterialPreviewDialog）
 *   在线表格 / 版本 / 归档 PDF → window.open 新标签
 *
 * 改之后（一套）
 *   MainLayout 挂 <PdfPreviewDialog> 一次
 *        ↑ 所有调用点只写 usePdfPreview().openPdfPreview({ title, load, download })
 * ```
 *
 * 本文件是**跨文件的集成守卫**：
 * 1. 编排层：弹窗只在 `MainLayout` 挂一次，页面里不许再有第二个预览弹窗；
 * 2. API 层：`fetchFormPdfBlob` / `fetchRevisionPdfBlob` 只取数，不再自己开标签；
 * 3. 调用点：四个页面都走 `openPdfPreview`，且都 `await`（否则防连点失效）；
 * 4. 操作列：文件材料不再有独立「替换」，收进 `⋯`，但能力没少；
 * 5. 反向守卫：除 Phase 169 的「查看档案」新标签页跳转（`window.open(href, '_blank')`，
 *    同源 `/archives?archive_id=…`，**不是**预览通道）之外，全仓源码不许再出现
 *    `window.open` 的真实调用。
 *
 * 弹窗自身的渲染 / 竞态 / blob 回收由 `phase155MaterialPreview.spec.ts` 覆盖，这里不重复。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  // 2026-11-17：中文/空格路径下 `URL.pathname` 是百分号编码的，必须先解码，
  // 否则 readFileSync 会拿到 `%E6%A1%A3%E6%A1%88` 这种不存在的路径。
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

/** 去掉注释（避免「只写在注释里」被当成实现）。 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

const LAYOUT = source('./layouts/MainLayout.vue')
const DIALOG = source('./components/PdfPreviewDialog.vue')
const HOOK = source('./composables/usePdfPreview.ts')
const FORMS = source('./api/forms.ts')
const ARCHIVES = source('./api/archives.ts')
const ENTRY = source('./components/ArchiveEntryContent.vue')
const HISTORY = source('./components/ArchiveHistoryTab.vue')
const TASK = source('./views/TaskCenterView.vue')
const FILL = source('./views/FormFillView.vue')

/** 所有「普通预览」的调用点。 */
const CALLERS = [
  ['ArchiveEntryContent', ENTRY],
  ['ArchiveHistoryTab', HISTORY],
  ['TaskCenterView', TASK],
  ['FormFillView', FILL],
] as const

// --------------------------------------------------------------------------- #
// 1) 编排层：弹窗只挂一次
// --------------------------------------------------------------------------- #
describe('Phase 156 §2.1：全站只有一个预览弹窗（挂在布局壳上）', () => {
  it('MainLayout 挂 `<PdfPreviewDialog>` 一次，且只有它 import 这个组件', () => {
    const raw = stripComments(LAYOUT)
    expect(raw).toContain("import PdfPreviewDialog from '@/components/PdfPreviewDialog.vue'")
    // 只在模板里出现一次（自闭合标签），不是循环渲染
    expect(raw.split('<PdfPreviewDialog').length - 1).toBe(1)

    // 页面级组件都不许自己挂预览弹窗 → 否则会「叠两层 dialog」
    for (const [name, raw] of CALLERS) {
      expect(stripComments(raw), name).not.toContain('<PdfPreviewDialog')
    }
  })

  it('弹窗绑的是 `toRefs` 平铺出来的顶层 ref（不是 `pdfPreview.visible` 这种嵌套 ref）', () => {
    const raw = stripComments(LAYOUT)
    // 顶层 ref 才会被模板自动解包成值；嵌在普通对象里的 ref 会原样传给组件
    expect(raw).toContain('toRefs(pdfPreview)')
    expect(raw).toContain(':visible="pdfPreviewVisible"')
    expect(raw).toContain(':error-text="pdfPreviewErrorText"')
    // 反面：v-bind 摊开对象 / 逐字段读嵌套属性都不要
    expect(raw).not.toContain('v-bind="pdfPreview"')
    expect(raw).not.toContain(':visible="pdfPreview.visible"')
  })

  it('关闭与下载都由 composable 接管（弹窗自己不 hold 显隐状态）', () => {
    const raw = stripComments(LAYOUT)
    expect(raw).toContain('@closed="pdfPreview.onDialogClosed"')
    expect(raw).toContain('@download="pdfPreview.runDownload"')

    const dialog = stripComments(DIALOG)
    // 弹窗只上抛事件，不改自己的状态
    expect(dialog).toContain("emit('update:visible', false)")
    expect(dialog).toContain("emit('closed')")
    expect(dialog).not.toContain('const visible = ref(')
  })

  it('旧的 `MaterialPreviewDialog` 已删除（防止两套弹窗并存）', () => {
    expect(() => source('./components/MaterialPreviewDialog.vue')).toThrow()
  })
})

// --------------------------------------------------------------------------- #
// 2) API 层：只取数，不决定打开方式
// --------------------------------------------------------------------------- #
describe('Phase 156 §2.2：API 只返回 Blob，「怎么展示」不归它管', () => {
  it('`previewFormPdf` / `previewRevisionPdf` 改名并只返回 Blob', () => {
    const raw = stripComments(FORMS)
    expect(raw).toContain('export async function fetchFormPdfBlob')
    expect(raw).toContain('export async function fetchRevisionPdfBlob')
    expect(raw).toMatch(/fetchFormPdfBlob[\s\S]{0,200}responseType: 'blob'/)
    expect(raw).toMatch(/fetchRevisionPdfBlob[\s\S]{0,200}responseType: 'blob'/)
    // 旧名字彻底退役（否则谁都能再从 API 层开一个标签页）
    expect(raw).not.toContain('export async function previewFormPdf')
    expect(raw).not.toContain('export async function previewRevisionPdf')
  })

  it('API 层不再出现 createObjectURL / window.open / setTimeout(revoke)', () => {
    for (const [name, raw] of [
      ['forms.ts', stripComments(FORMS)],
      ['archives.ts', stripComments(ARCHIVES)],
    ] as const) {
      expect(raw, name).not.toContain('window.open')
      expect(raw, name).not.toContain('createObjectURL')
      expect(raw, name).not.toContain('revokeObjectURL')
    }
  })

  it('`archives.ts` 的 `fetchRevisionPdfBlob` 与 forms 是同一个实现（转出口，不各写一份）', () => {
    const raw = stripComments(ARCHIVES)
    expect(raw).toContain("export { fetchRevisionPdfBlob } from './forms'")
    // 反面：不许再内联一份 `responseType: 'blob'` 的同端点请求
    expect(raw).not.toContain('/archive-forms/revisions/')
  })

  it('`previewMaterialPdf`（文件材料）沿用单文件通道，未被顺手改掉', () => {
    const raw = stripComments(source('./api/archiveEntries.ts'))
    expect(raw).toContain('export async function previewMaterialPdf')
    expect(raw).toContain('/material-preview')
  })
})

// --------------------------------------------------------------------------- #
// 3) 调用点：四个页面都走同一个弹窗，且都 await
// --------------------------------------------------------------------------- #
describe('Phase 156 §2.3：四个调用点都走 `openPdfPreview`', () => {
  it('都 import 了 composable，且都真的调了 `openPdfPreview`', () => {
    for (const [name, raw] of CALLERS) {
      const code = stripComments(raw)
      expect(code, name).toContain('usePdfPreview')
      expect(code, name).toContain('openPdfPreview')
    }
  })

  it('调用点必须 `await`（`void` 掉会让行级防连点在取数期间失效）', () => {
    for (const [name, raw] of CALLERS) {
      const code = stripComments(raw)
      expect(code, name).not.toContain('void pdfPreview.openPdfPreview')
      expect(code, name).toContain('await pdfPreview.openPdfPreview')
    }
  })

  it('原来的三种「非弹窗」做法都不许回来', () => {
    for (const [name, raw] of CALLERS) {
      // Phase 169 改向：先摘掉「查看档案」的新标签页跳转（同源 URL，不是预览通道），
      // 剩下的才按「预览不许开新页」判定。
      const code = stripComments(raw).split("window.open(href, '_blank')").join('')
      // ① 新标签页 ② 把 Blob 直接甩给 a 标签 ③ 本地 MaterialPreviewDialog
      expect(code, name).not.toContain('window.open')
      expect(code, name).not.toContain('MaterialPreviewDialog')
      expect(code, name).not.toContain('previewMaterialFile')
    }
  })

  it('进度提示沿用弹窗的 loading，不再各页自造「正在渲染」遮罩', () => {
    const dialog = stripComments(DIALOG)
    expect(dialog).toContain('正在生成预览…（首次需转换，约 5–60 秒）')
    expect(dialog).toContain('v-loading="loading"')
    // `PdfViewer` 用 70vh（不是定高 520），保证弹窗里能看全一页
    expect(dialog).toContain('height="70vh"')
  })
})

// --------------------------------------------------------------------------- #
// 4) 弹窗本身的三种状态（加载 / 出错 / 就绪）
// --------------------------------------------------------------------------- #
describe('Phase 156 §2.4：弹窗的三种状态口径', () => {
  it('`src` 就绪才渲染 PdfViewer；出错显示后端原文 + 可下载原件', () => {
    const dialog = stripComments(DIALOG)
    expect(dialog).toContain('<PdfViewer v-if="src"')
    expect(dialog).toContain('v-else-if="errorText"')
    expect(dialog).toContain(':sub-title="errorText"')
    // 兜底占位：既没 src 也没错误时，用户看到的是「正在生成」而不是空白
    expect(dialog).toContain('pdf-preview-placeholder')
  })

  it('`src` 支持 blob（现场生成）与字符串（预览票据直链）两种形态', () => {
    const hook = stripComments(HOOK)
    expect(hook).toContain('typeof result === \'string\'')
    expect(hook).toContain('URL.createObjectURL')
    // 自己建的 URL 才回收（票据直链不能 revoke）
    expect(hook).toContain('ownedBlobUrl')
  })

  it('错误不做二次改写：`err.message` 原样上屏', () => {
    const hook = stripComments(HOOK)
    expect(hook).toContain('errorText.value = err instanceof Error ? err.message')
  })
})

// --------------------------------------------------------------------------- #
// 5) 文件材料操作列：已有文件不再提供重新上传
// --------------------------------------------------------------------------- #
describe('Phase 161：已有文件不再有「重新上传文件」入口', () => {
  it('已有文件没有 `⋯` / 重新上传；空材料仍保留「上传文件」', () => {
    const raw = stripComments(ENTRY)
    expect(raw).not.toContain(
      'isFileMaterial(row) && row.can_edit && row.attachment_count > 0',
    )
    expect(raw).not.toContain('重新上传文件')
    expect(raw).not.toContain('onFileMaterialCommand')
    // 空材料的上传入口仍在（否则永远没法上传第一份文件）
    expect(raw).toContain('上传文件')
  })

  it('空材料上传链路仍保留（同一 `replaceMaterialFile`）', () => {
    const raw = stripComments(ENTRY)
    expect(raw).toContain('async function onReplaceFile')
    expect(raw).toContain('replaceMaterialFile')
    expect(raw).toContain('function triggerReplaceFile')
  })

  it('在线表格材料没有任何文件入口（内容在填报页）', () => {
    const raw = stripComments(ENTRY)
    // Phase 234：守卫末尾多了 `&& !isReadonly`（档案中心分配视图的只读态），其余不变。
    const GUARD = 'v-if="isFileMaterial(row) && row.can_edit && row.attachment_count === 0'
    expect(raw).toContain(GUARD)
    // 「上传文件」按钮就在那条 `attachment_count === 0` 的守卫下
    const idx = raw.indexOf(GUARD)
    expect(idx).toBeGreaterThan(-1)
    expect(raw.slice(idx, idx + 400)).toContain('上传文件')
  })
})

// --------------------------------------------------------------------------- #
// 6) 反向守卫：全仓不许再有 `window.open`（除 Phase 169 的「查看档案」跳转）
// --------------------------------------------------------------------------- #
describe('Phase 156 反向守卫', () => {
  it('.vue / .ts 里不再有 window.open 的真实调用（注释除外）', () => {
    const files = [
      LAYOUT,
      DIALOG,
      HOOK,
      FORMS,
      ARCHIVES,
      ENTRY,
      HISTORY,
      TASK,
      FILL,
      source('./components/PdfViewer.vue'),
    ]
    for (const raw of files) {
      // Phase 169 改向：`window.open` 有且只有**一处**合法用途 —— 删除审核弹窗的
      // 「查看档案」在新标签页打开 `/archives?archive_id=…`（`viewArchiveForReview`）。
      // 本守卫原本要钉的是「不许用 `window.open` 做预览」，不是这个 URL 跳转：
      // 先精确摘掉那一处调用，再要求其余位置零残留。
      const withoutArchiveTab = stripComments(raw)
        .split("window.open(href, '_blank')")
        .join('')
      expect(withoutArchiveTab).not.toContain('window.open')
    }
  })

  it('审核的双栏对比弹窗仍在（那不是「普通预览」，不能被顺手合并掉）', () => {
    const raw = stripComments(TASK)
    expect(raw).toContain('openArchiveCompare')
  })
})
