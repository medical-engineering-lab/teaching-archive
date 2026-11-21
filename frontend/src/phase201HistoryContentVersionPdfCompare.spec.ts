/**
 * Phase 201：历史记录「内容版本对比」= A/B 两份内容快照各自渲染 PDF 并排。
 *
 * 覆盖（方案 §九）：
 * ① 默认 A/B = 最新 / 第二新内容版本，各拉一次 PDF；
 * ② A/B 下拉只含**传入的**内容版本（不跨材料）；
 * ③ 切换 A / B → 只重拉该侧，旧 Blob URL 立刻 revoke；
 * ④ A/B 选同一条 → **不发请求**，提示「请选择两个不同版本」；
 * ⑤ 关闭弹窗 → 两侧 Blob URL 全部 revoke；
 * ⑥ 某侧渲染失败 → 该侧占位显示原因（另一侧照常）；
 * ⑦ 少于 2 个版本 → 不打开对比，只说明原因；
 * ⑧ 全程不碰文件版本那条链（`createVersionPreviewTicket` / `archive_version`）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { readFileSync } from 'node:fs'

const mocks = vi.hoisted(() => ({
  fetchBlob: vi.fn(async (revisionId: number): Promise<Blob> => {
    if (revisionId === 99) throw new Error('该版本没有内容快照')
    return new Blob(['%PDF-1.7'], { type: 'application/pdf' })
  }),
  notifyError: vi.fn(),
}))

vi.mock('@/api/forms', () => ({ fetchRevisionPdfBlob: mocks.fetchBlob }))
vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))

import RevisionPdfCompareDialog from '@/components/RevisionPdfCompareDialog.vue'

/** jsdom 不实现 `URL.createObjectURL` / `revokeObjectURL` —— 补桩并记录调用。 */
const created: string[] = []
const revoked: string[] = []

function stubObjectUrl(): void {
  created.length = 0
  revoked.length = 0
  let seq = 0
  URL.createObjectURL = vi.fn(() => {
    const url = `blob:revision-${++seq}`
    created.push(url)
    return url
  }) as unknown as typeof URL.createObjectURL
  URL.revokeObjectURL = vi.fn((url: string) => {
    revoked.push(url)
  }) as unknown as typeof URL.revokeObjectURL
}

const REVISIONS = [
  { revision_id: 33, revision_no: 3, change_type: 'submit', created_at: '2026-10-05 10:00' },
  { revision_id: 32, revision_no: 2, change_type: 'save', created_at: '2026-10-04 10:00' },
  { revision_id: 31, revision_no: 1, change_type: 'save', created_at: '2026-10-03 10:00' },
]

interface DialogVm {
  aId: number | null
  bId: number | null
  aUrl: string
  bUrl: string
  aError: string
  bError: string
  sameSelection: boolean
  onPick: (side: 'A' | 'B', value: number | null) => void
}

function factory(props: Record<string, unknown> = {}) {
  return mount(RevisionPdfCompareDialog, {
    props: { modelValue: true, revisions: REVISIONS, ...props },
    global: { plugins: [ElementPlus], stubs: { PdfViewer: true } },
  })
}

function vmOf(wrapper: ReturnType<typeof factory>): DialogVm {
  return wrapper.vm as unknown as DialogVm
}

/** 已挂载的 PdfViewer 桩（A / B 两侧各一个）。 */
function viewers(wrapper: ReturnType<typeof factory>) {
  const stubs = wrapper.findAll('pdf-viewer-stub')
  return stubs.length ? stubs : wrapper.findAllComponents({ name: 'PdfViewer' })
}

/** 弹窗文本：Element Plus 可能把内容 teleport 到 body，两处都看。 */
function dialogText(wrapper: ReturnType<typeof factory>): string {
  return `${wrapper.text()} ${document.body.textContent ?? ''}`
}

beforeEach(() => {
  mocks.fetchBlob.mockClear()
  mocks.notifyError.mockClear()
  stubObjectUrl()
})

describe('Phase 201 §7：默认 A/B 与两侧渲染', () => {
  it('默认 A = 最新、B = 第二新，各拉一次 PDF 并各自建 Blob URL', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    expect(vm.aId).toBe(33)
    expect(vm.bId).toBe(32)
    expect(mocks.fetchBlob.mock.calls.map((call) => call[0]).sort()).toEqual([32, 33])
    expect(vm.aUrl).toBe('blob:revision-1')
    expect(vm.bUrl).toBe('blob:revision-2')
    // 两侧各自挂一个 PdfViewer（A / B），src 就是各自的 Blob URL
    const pdfs = viewers(wrapper)
    expect(pdfs).toHaveLength(2)
    expect(pdfs.map((viewer) => viewer.attributes('src'))).toEqual([
      'blob:revision-1',
      'blob:revision-2',
    ])
  })

  it('后端顺序不保证时仍按版本号倒序取 A/B', async () => {
    const wrapper = factory({ revisions: [...REVISIONS].reverse() })
    await flushPromises()
    expect(vmOf(wrapper).aId).toBe(33)
    expect(vmOf(wrapper).bId).toBe(32)
  })

  it('传入 initialAId / initialBId 且命中 → 用调用方的选择（历史页 A/B 下拉）', async () => {
    const wrapper = factory({ initialAId: 31, initialBId: 33 })
    await flushPromises()
    expect(vmOf(wrapper).aId).toBe(31)
    expect(vmOf(wrapper).bId).toBe(33)
  })

  it('传入的 initial 不在列表里 → 回落默认（不跨材料拿版本）', async () => {
    const wrapper = factory({ initialAId: 999, initialBId: null })
    await flushPromises()
    expect(vmOf(wrapper).aId).toBe(33)
    expect(vmOf(wrapper).bId).toBe(32)
    expect(mocks.fetchBlob.mock.calls.map((call) => call[0])).not.toContain(999)
  })
})

describe('Phase 201 §5：切换 A/B 只重拉该侧', () => {
  it('切换 A → 拉一次新 revision，旧 URL 立刻 revoke，B 不受影响', async () => {
    const wrapper = factory()
    await flushPromises()
    mocks.fetchBlob.mockClear()
    const oldA = vmOf(wrapper).aUrl
    const oldB = vmOf(wrapper).bUrl

    vmOf(wrapper).onPick('A', 31)
    await flushPromises()

    expect(mocks.fetchBlob.mock.calls).toEqual([[31]])
    expect(revoked).toContain(oldA)
    expect(vmOf(wrapper).aUrl).not.toBe(oldA)
    expect(vmOf(wrapper).bUrl).toBe(oldB)
    expect(revoked).not.toContain(oldB)
  })

  it('切换 B → 只动右栏', async () => {
    const wrapper = factory()
    await flushPromises()
    mocks.fetchBlob.mockClear()
    const oldA = vmOf(wrapper).aUrl

    vmOf(wrapper).onPick('B', 31)
    await flushPromises()

    expect(mocks.fetchBlob.mock.calls).toEqual([[31]])
    expect(vmOf(wrapper).aUrl).toBe(oldA)
    expect(vmOf(wrapper).bUrl).not.toBe('')
  })
})

describe('Phase 201 §5.7：A/B 相同 → 不发起对比', () => {
  it('选成同一条 → 两侧清空、不发请求、给出提示', async () => {
    const wrapper = factory()
    await flushPromises()
    mocks.fetchBlob.mockClear()

    vmOf(wrapper).onPick('B', 33) // 与 A 相同
    await flushPromises()

    const vm = vmOf(wrapper)
    expect(vm.sameSelection).toBe(true)
    expect(mocks.fetchBlob).not.toHaveBeenCalled()
    expect(vm.aUrl).toBe('')
    expect(vm.bUrl).toBe('')
    expect(dialogText(wrapper)).toContain('请选择两个不同版本')
  })
})

describe('Phase 201 §5：关闭释放 Blob', () => {
  it('关闭弹窗 → 两侧 URL 全部 revoke；再打开重新拉', async () => {
    const wrapper = factory()
    await flushPromises()
    const urls = [vmOf(wrapper).aUrl, vmOf(wrapper).bUrl]
    expect(urls.filter(Boolean)).toHaveLength(2)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    expect(revoked).toEqual(expect.arrayContaining(urls))
    expect(vmOf(wrapper).aUrl).toBe('')
    expect(vmOf(wrapper).bUrl).toBe('')

    mocks.fetchBlob.mockClear()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(mocks.fetchBlob).toHaveBeenCalledTimes(2)
  })
})

describe('Phase 201 §5.3：单侧失败不影响另一侧', () => {
  it('A 侧渲染失败 → 左栏显示原因，右栏照常', async () => {
    const wrapper = factory({
      revisions: [
        { revision_id: 99, revision_no: 2, change_type: 'submit', created_at: null },
        { revision_id: 32, revision_no: 1, change_type: 'save', created_at: null },
      ],
    })
    await flushPromises()
    const vm = vmOf(wrapper)
    expect(vm.aError).toContain('没有内容快照')
    expect(vm.aUrl).toBe('')
    expect(vm.bUrl).toBe('blob:revision-1')
    expect(dialogText(wrapper)).toContain('没有内容快照')
    expect(mocks.notifyError).toHaveBeenCalled()
  })
})

describe('Phase 201 §5.6：少于 2 个版本不打开对比', () => {
  it('只 1 个内容版本 → 只说明原因，不发任何 PDF 请求', async () => {
    const wrapper = factory({ revisions: [REVISIONS[0]] })
    await flushPromises()
    expect(mocks.fetchBlob).not.toHaveBeenCalled()
    expect(dialogText(wrapper)).toContain('仅 1 个内容版本，暂无可对比版本')
  })
})

describe('Phase 201：不碰文件版本那条链', () => {
  /** 先剥注释 —— 组件 JSDoc 会**文档化**旧概念，裸断言必误挂。 */
  function stripComments(text: string): string {
    return text
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
  }

  const source = stripComments(
    readFileSync(
      decodeURIComponent(new URL('./components/RevisionPdfCompareDialog.vue', import.meta.url).pathname).replace(
        /^\/+/,
        '',
      ),
      'utf-8',
    ),
  )

  it('数据源只有 fetchRevisionPdfBlob(revision_id)，没有预览票据 / 文件版本', () => {
    expect(source).toContain('fetchRevisionPdfBlob')
    expect(source).not.toContain('createVersionPreviewTicket')
    expect(source).not.toContain('ArchiveVersionRow')
    expect(source).not.toContain('version_id')
  })

  it('只允许在传入的 revisions 内选（不读全局 / 不跨材料）', () => {
    expect(source).toContain('props.revisions')
    expect(source).not.toContain('listArchiveEntries')
    expect(source).not.toContain('listEntryRevisions')
  })
})
