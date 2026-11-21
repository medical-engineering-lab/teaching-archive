/**
 * Phase 161（P0）：**全站预览必须是同一个盒子**。
 *
 * 真实故障：`usePdfPreview.ts` 的 `visible` / `src` / `requestSeq` 全定义在函数体内，
 * 每个调用方（`MainLayout` / `TaskCenterView` / `ArchiveEntryContent` / `ArchiveHistoryTab`
 * / `FormFillView`）各拿一套；全站却只有一个 `<PdfPreviewDialog>`，绑的是 `MainLayout`
 * 那一套 ⇒ **页面点「预览」什么都没发生**（不改后端、不改转 PDF，纯状态不在一个盒子里）。
 *
 * 本文件钉住四件事：
 * 1. `usePdfPreview()` 多次调用返回**同一对象**，且状态在**模块作用域**（源码守卫）；
 * 2. **两个独立组件树**共享：页面树里点开 → 布局树里的弹窗立刻显示（核心回归）；
 * 3. 页面组件**卸载不会**关掉预览（因为 composable 里已没有 `onBeforeUnmount`）；
 * 4. 清理只有一个入口：`MainLayout` 卸载时 `dispose()`（回收 blob + 作废在飞请求）。
 *
 * ⚠️ 单例带来的新纪律：**用例之间必须 `__resetPdfPreviewForTest()`**，否则上一件用例
 * 残留的 `ownedBlobUrl` 会在下一件用例的 `openPdfPreview` 开头被回收（多一条 revoke 记录）。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { toRefs } from 'vue'

/** 不测 PDF 渲染，换成轻量壳（与 phase155 同一套替身）。 */
vi.mock('@/components/PdfViewer.vue', () => ({
  default: {
    name: 'PdfViewer',
    props: {
      src: { type: String, default: '' },
      height: { type: String, default: '' },
      label: { type: String, default: '' },
    },
    template: '<div class="pdf-viewer-stub" :data-src="src">{{ label }}</div>',
  },
}))

import PdfPreviewDialog from '@/components/PdfPreviewDialog.vue'
import { usePdfPreview, __resetPdfPreviewForTest } from '@/composables/usePdfPreview'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

/** 去掉注释，避免「只写在注释里」被当成实现。 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

const HOOK = stripComments(source('./composables/usePdfPreview.ts'))
const LAYOUT = stripComments(source('./layouts/MainLayout.vue'))

const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /><slot name="footer" /></div>' },
}

/* --------------------------------------------------------------- 环境桩 */

let created = 0
let revoked: string[] = []

beforeEach(() => {
  // 单例 → 每件用例前复位（不 revoke，见文件头）
  __resetPdfPreviewForTest()
  created = 0
  revoked = []
  URL.createObjectURL = vi.fn(() => {
    created += 1
    return `blob:singleton/${created}`
  }) as unknown as typeof URL.createObjectURL
  URL.revokeObjectURL = vi.fn((url: string) => {
    revoked.push(url)
  }) as unknown as typeof URL.revokeObjectURL
})

/** 手动控制的 Promise（测「只认最后一次响应」）。 */
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((resolveFn) => {
    resolve = resolveFn
  })
  return { promise, resolve }
}

/* --------------------------------------------------------------- 组件夹具 */

/**
 * 「布局壳」= 真正持有弹窗的那一层（等价 `MainLayout`）。
 *
 * 用 `toRefs(preview)` 摊到 setup 顶层 —— 与 `MainLayout` 的接法一致，
 * 也是唯一能保持响应式的写法（摊开 reactive 对象拿到的是值快照）。
 */
function mountShell() {
  const Shell = {
    components: { PdfPreviewDialog },
    setup() {
      return { ...toRefs(usePdfPreview()) }
    },
    template: `
      <div class="shell">
        <PdfPreviewDialog
          :visible="visible"
          :title="title"
          :src="src"
          :loading="loading"
          :error-text="errorText"
          :downloading="downloading"
          :download-label="downloadLabel"
          @update:visible="close"
          @closed="onDialogClosed"
          @download="runDownload"
        />
      </div>
    `,
  }
  return mount(Shell, { global: { stubs: STUBS } })
}

/**
 * 「页面」= 只调 `usePdfPreview()` 去打开预览、**自己不挂弹窗**（等价
 * `TaskCenterView` / `ArchiveEntryContent` / `FormFillView`）。
 *
 * 关键：这是**另一棵组件树**。旧实现下它改的是自己那套状态，布局壳的弹窗纹丝不动。
 */
function mountPage() {
  const Page = {
    setup() {
      const preview = usePdfPreview()
      return {
        open: () =>
          preview.openPdfPreview({
            title: '结题报告.docx',
            load: async () => new Blob(['%PDF-1.7'], { type: 'application/pdf' }),
            download: async () => undefined,
            downloadLabel: '下载原件',
          }),
      }
    },
    template: '<button class="page-open" @click="open">预览</button>',
  }
  return mount(Page)
}

/* --------------------------------------------------------------- 1) 单例身份 */

describe('Phase 161 P0：控制器是模块级单例', () => {
  it('`usePdfPreview()` 两次调用拿到**同一个对象**', () => {
    expect(usePdfPreview()).toBe(usePdfPreview())
  })

  it('状态定义在模块作用域（不是函数体内）', () => {
    // 旧写法是 `export function usePdfPreview() { const visible = ref(false) … }`
    expect(HOOK).toMatch(/^const visible = ref\(false\)$/m)
    expect(HOOK).toMatch(/^let ownedBlobUrl = ''$/m)
    // 函数体只返回同一个实例
    expect(HOOK).toMatch(/export function usePdfPreview\(\)[^{]*\{\s*return preview\s*\}/)
    // 反向守卫：不允许在 usePdfPreview 里新建 reactive
    expect(HOOK).not.toMatch(/export function usePdfPreview\(\)[\s\S]{0,200}?reactive\(/)
  })
})

/* --------------------------------------------------------------- 2) 跨树联动 */

describe('Phase 161 P0：页面树打开 → 布局树的弹窗显示', () => {
  it('页面调 `openPdfPreview`，`MainLayout` 那份弹窗立刻显示（核心回归）', async () => {
    const shell = mountShell()
    const page = mountPage()

    const dialog = shell.findComponent(PdfPreviewDialog)
    expect(dialog.props('visible')).toBe(false)

    await page.find('button.page-open').trigger('click')
    await flushPromises()

    // 旧实现到这里 visible 仍是 false —— 用户看到的就是「点了没反应」
    expect(dialog.props('visible')).toBe(true)
    expect(dialog.props('title')).toBe('结题报告.docx')
    expect(dialog.props('src')).toBe('blob:singleton/1')
    expect(dialog.props('loading')).toBe(false)
    expect(dialog.props('downloadLabel')).toBe('下载原件')

    page.unmount()
    shell.unmount()
  })

  it('关闭后能再次打开：布局壳必须接住 `update:visible`', async () => {
    const shell = mountShell()
    const preview = usePdfPreview()
    const dialog = shell.findComponent(PdfPreviewDialog)

    await preview.openPdfPreview({ title: 'A', load: async () => 'https://x/a' })
    await flushPromises()
    expect(dialog.props('visible')).toBe(true)

    // 等价点弹窗右上角 × / 底部「关闭」——PdfPreviewDialog 上抛 update:visible(false)
    dialog.vm.$emit('update:visible', false)
    await flushPromises()
    expect(preview.visible).toBe(false)
    expect(dialog.props('visible')).toBe(false)

    // 旧实现：visible 单例仍为 true，第二次 open 不触发 prop 变化 → 弹窗永远不再出现
    await preview.openPdfPreview({ title: 'B', load: async () => 'https://x/b' })
    await flushPromises()
    expect(preview.visible).toBe(true)
    expect(dialog.props('visible')).toBe(true)
    expect(dialog.props('title')).toBe('B')

    shell.unmount()
  })

  it('布局壳自己打开也一样（同一个入口，不区分谁调）', async () => {
    const shell = mountShell()
    const preview = usePdfPreview()
    void preview.openPdfPreview({ title: '表格材料', load: async () => 'https://x/ticket/9' })
    await flushPromises()

    const dialog = shell.findComponent(PdfPreviewDialog)
    expect(dialog.props('visible')).toBe(true)
    expect(dialog.props('src')).toBe('https://x/ticket/9')
    // string 直链不建 object URL（票据自带鉴权，不能 revoke）
    expect(created).toBe(0)
    shell.unmount()
  })
})

/* --------------------------------------------------------------- 3) 卸载不清空 */

describe('Phase 161 P0：页面卸载不会关掉预览', () => {
  it('页面组件 `unmount()` 之后，布局壳的预览仍然开着', async () => {
    const shell = mountShell()
    const page = mountPage()

    await page.find('button.page-open').trigger('click')
    await flushPromises()
    expect(usePdfPreview().visible).toBe(true)

    // 等价「用户从这页切走」—— 旧实现的 onBeforeUnmount 在这里会 revoke + 关弹窗
    page.unmount()
    await flushPromises()

    expect(usePdfPreview().visible).toBe(true)
    expect(usePdfPreview().src).toBe('blob:singleton/1')
    expect(revoked).toEqual([])

    shell.unmount()
  })

  it('composable 里不再有 `onBeforeUnmount`（那会绑在「第一个调用的页面」上）', () => {
    expect(HOOK).not.toContain('onBeforeUnmount')
    expect(HOOK).toContain('function dispose()')
  })
})

/* --------------------------------------------------------------- 4) 唯一清理点 */

describe('Phase 161：清理只有一个入口', () => {
  it('`dispose()` 回收 blob 并关闭弹窗', async () => {
    const shell = mountShell()
    const preview = usePdfPreview()
    await preview.openPdfPreview({ title: 'A', load: async () => new Blob(['%PDF']) })
    await flushPromises()
    expect(created).toBe(1)

    preview.dispose()
    await flushPromises()

    expect(revoked).toEqual(['blob:singleton/1'])
    expect(preview.visible).toBe(false)
    expect(preview.src).toBe('')
    shell.unmount()
  })

  it('`MainLayout` 卸载时调 `dispose()`，且**只有它**挂弹窗', () => {
    expect(LAYOUT).toContain('pdfPreview.dispose()')
    expect(LAYOUT).toContain('<PdfPreviewDialog')
    // 关闭事件必须接回单例；只挂 @closed 不够（@closed 是动画结束，之前 visible 还是 true）
    expect(LAYOUT).toContain('@update:visible="pdfPreview.close"')
    // 反向守卫：页面里不许再各自挂一份弹窗（两套状态是这次故障的根因）
    const pages = [
      './views/TaskCenterView.vue',
      './views/ArchivesView.vue',
      './views/DashboardView.vue',
      './views/FormFillView.vue',
      './components/ArchiveEntryContent.vue',
    ]
    for (const rel of pages) {
      expect(stripComments(source(rel))).not.toContain('<PdfPreviewDialog')
    }
  })
})

/* --------------------------------------------------------------- 5) 竞态 */

describe('Phase 161：连开两份只认最后一份', () => {
  it('迟到的第一份既不覆盖 src，也不建 blob（不泄漏）', async () => {
    const preview = usePdfPreview()
    const slow = deferred<Blob>()

    void preview.openPdfPreview({ title: 'A（慢）', load: () => slow.promise })
    await preview.openPdfPreview({ title: 'B（快）', load: async () => 'https://x/ticket/b' })

    expect(preview.title).toBe('B（快）')
    expect(preview.src).toBe('https://x/ticket/b')

    slow.resolve(new Blob(['%PDF-old']))
    await flushPromises()

    // 序号已作废 → 不覆盖、不建 URL
    expect(preview.src).toBe('https://x/ticket/b')
    expect(preview.title).toBe('B（快）')
    expect(created).toBe(0)
  })

  it('加载中关闭 → 迟到响应被丢弃，弹窗保持关闭', async () => {
    const preview = usePdfPreview()
    const slow = deferred<Blob>()
    void preview.openPdfPreview({ title: 'A', load: () => slow.promise })
    expect(preview.loading).toBe(true)

    preview.close()
    slow.resolve(new Blob(['%PDF']))
    await flushPromises()

    expect(preview.visible).toBe(false)
    expect(preview.src).toBe('')
    expect(preview.loading).toBe(false)
    expect(created).toBe(0)
  })
})
