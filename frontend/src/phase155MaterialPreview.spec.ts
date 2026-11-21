/**
 * Phase 155：**文件材料在线预览（B 方案 · Office → PDF）** 前端部分。
 *
 * Phase 156 起弹窗本体合并进 `PdfPreviewDialog` + `usePdfPreview`（全站唯一实现），
 * 本文件的**组件用例跟着迁过去**，但**断言口径不变** —— 这些是被用户反馈过的真实故障：
 *
 * 1. `previewMaterialPdf(entryId)` 打 `GET /archive-entries/{id}/material-preview`
 *    （`responseType: 'blob'` + `silent: true`），旧 `previewMaterialFile` 已删除；
 * 2. **失败路径透出后端原文**（Phase 155 §1 P1）—— blob 错误信封必须自己解包，
 *    否则 `http.ts` 的拦截器读不到 `code`，用户只看到一句「请求失败」；
 * 3. 弹窗：标题=材料名、`PdfViewer` 70vh、loading「正在生成预览…（首次需转换，约 5–60 秒）」、
 *    footer [下载原件][关闭]、错误显示**后端原文** + 下载、关闭时 `revokeObjectURL`；
 *    **加载中关闭 / 快速切换**时迟到响应一律丢弃（§3 P3 竞态）。
 * 4. 审核弹窗：纯文件材料的提交**不显示**「查看表格材料」；对比弹窗标题按
 *    `review_kind` 取。
 *
 * ⚠️ 反向守卫（不删旧断言，改成钉「不再那样做」）：
 * - 不再有 `window.open(blob)` 预览 Office；
 * - 不再有 `previewMaterialFile` 这个 API；
 * - 预览失败不再只显示「请求失败」。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

/** 本文件专测「不进 PDF 渲染」的那一半，把 PdfViewer 换成轻量壳。 */
vi.mock('@/components/PdfViewer.vue', () => ({
  default: {
    name: 'PdfViewer',
    props: {
      src: { type: String, default: '' },
      height: { type: String, default: '' },
      label: { type: String, default: '' },
    },
    template:
      '<div class="pdf-viewer-stub" :data-src="src" :data-height="height">{{ label }}</div>',
  },
}))

/**
 * Phase 155 §1 P1：让 `@/api/http` 的**真模块**跑（含真响应拦截器），只把 axios 换成桩。
 *
 * 调用链 `archiveEntries.ts` → `http.ts`（拦截器逻辑原样）→ axios 桩，全是生产代码。
 * 拦截器「按对象信封读 `envelope.code`」这个判断会照真实情况**失手**（因为
 * `responseType: 'blob'` 把错误体也包成了 Blob）—— 这正是 P1 要修的现场。
 */
const axiosMock = vi.hoisted(() => ({ get: vi.fn() }))

/** `http.ts` 装进来的拦截器失败回调（真代码，不是测试自写）。 */
const interceptors = vi.hoisted(() => ({
  reject: null as null | ((error: unknown) => unknown),
}))

vi.mock('axios', async () => {
  const actual = await vi.importActual<typeof import('axios')>('axios')
  const instance = {
    get: (url: string, config?: Record<string, unknown>) => axiosMock.get(url, config),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    interceptors: {
      request: { use: vi.fn() },
      response: {
        use: vi.fn((_ok: unknown, fail: (e: unknown) => unknown) => {
          interceptors.reject = fail
        }),
      },
    },
  }
  const create = () => instance
  const axios = Object.assign(() => instance, actual.default, { create })
  return { ...actual, default: axios, create }
})

const notifyMocks = vi.hoisted(() => ({ notifyError: vi.fn() }))
vi.mock('@/utils/notify', () => ({
  notifyError: notifyMocks.notifyError,
  notifyWarning: vi.fn(),
}))

/** 组件测试用这个替身（避免真的走 `saveBlob`）。`previewMaterialPdf` **保真**。 */
const mocks = vi.hoisted(() => ({
  downloadMaterialFile: vi.fn(
    async (_entryId: number, _fileName: string): Promise<void> => undefined,
  ),
}))

vi.mock('@/api/archiveEntries', async () => {
  const actual = await vi.importActual<typeof import('@/api/archiveEntries')>(
    '@/api/archiveEntries',
  )
  return {
    previewMaterialPdf: actual.previewMaterialPdf,
    downloadMaterialFile: mocks.downloadMaterialFile,
  }
})

import PdfPreviewDialog from '@/components/PdfPreviewDialog.vue'
import { usePdfPreview, __resetPdfPreviewForTest } from '@/composables/usePdfPreview'
import { toRefs } from 'vue'
import { previewMaterialPdf } from '@/api/archiveEntries'
import { messageForCode } from '@/utils/error-message'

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

const DIALOG = source('./components/PdfPreviewDialog.vue')
const HOOK = source('./composables/usePdfPreview.ts')
const API = source('./api/archiveEntries.ts')
const TASK = source('./views/TaskCenterView.vue')
const ENTRY = source('./components/ArchiveEntryContent.vue')

const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /><slot name="footer" /></div>' },
}

/**
 * Phase 156：把「打开一次预览」拆成 composable（逻辑）+ 弹窗（渲染）。
 *
 * 挂一个真实 `usePdfPreview()` 的宿主组件，把它的字段**平铺到 setup 返回值顶层**
 * 再绑给 `PdfPreviewDialog` —— 与 `MainLayout` 里的接法等价。
 *
 * ⚠️ Phase 161 起 `usePdfPreview()` 是**模块级单例**（全站一份 `visible` / `src` /
 * `ownedBlobUrl`）。所以 `factory()` 每次 mount 拿到的都是同一份状态 —— 用例之间
 * **必须**在 `beforeEach` 里 `__resetPdfPreviewForTest()`，否则上一件用例没关掉的
 * `ownedBlobUrl` 会在下一件用例的 `openPdfPreview` 开头被回收，凭空多一条
 * `revokeObjectURL` 记录（`created` 计数每件用例都从 0 开始，URL 字符串还会撞车）。
 * 复位**不 revoke**，所以不会污染「本次建了几个 URL / 回收了几个」的断言。
 *
 * 三个坑（都会让 prop 收到 `RefImpl` 对象、弹窗永远停在「正在生成预览…」）：
 * 1. `v-bind="preview"` —— 传的是含 ref 的对象，模板不会逐字段解包；
 * 2. `:visible="preview.visible"` —— **嵌套在普通对象里的 ref 不会被模板解包**
 *    （Vue 只解包 setup 返回值顶层的 ref）；
 * 3. `return { ...preview }` —— **Phase 160 起这条也废了**：`usePdfPreview()` 的返回值
 *    已改成 `reactive({...})`，摊开普通 reactive 对象拿到的是**值快照**而不是 ref，
 *    模板收到不跟着更新的常量，弹窗同样卡在「正在生成预览…」。
 * 所以现在统一走 `toRefs(preview)` —— 与 `MainLayout` 的接法完全一致，也顺便消掉了
 * `toRefs() expects a reactive object but received a plain one` 那条警告。
 */
function factory() {
  let preview!: ReturnType<typeof usePdfPreview>
  const Host = {
    components: { PdfPreviewDialog },
    setup() {
      preview = usePdfPreview()
      // toRefs(reactive(...)) → 顶层 ref，模板自动解包且保持响应式
      return { ...toRefs(preview) }
    },
    template: `
      <PdfPreviewDialog
        :visible="visible"
        :title="title"
        :src="src"
        :loading="loading"
        :error-text="errorText"
        :downloading="downloading"
        :download-label="downloadLabel"
        @closed="onDialogClosed"
        @download="runDownload"
      />
    `,
  }
  const wrapper = mount(Host, { global: { plugins: [ElementPlus], stubs: STUBS } })
  return { wrapper, get preview() { return preview } }
}

/** 打开「文件材料」预览（Phase 155 场景：`material-preview` 返回 PDF）。 */
async function openMaterial(entryId = 8801, fileName = '结题报告.docx') {
  const ctx = factory()
  void ctx.preview.openPdfPreview({
    title: fileName,
    load: () => previewMaterialPdf(entryId),
    download: () => mocks.downloadMaterialFile(entryId, fileName),
    downloadLabel: '下载原件',
  })
  await flushPromises()
  return ctx
}

/**
 * 等文案出现（`FileReader` 是异步的：blob 信封解析要多跑几个微/宏任务）。
 *
 * `flushPromises` 只清微任务队列，FileReader 的 `onload` 是宏任务 —— 单靠它不够，
 * 所以这里轮询到出现为止（最多 ~1s），避免测试变成「跑得快才过」的脆弱用例。
 */
async function waitForText(
  target: { text: () => string },
  needle: string,
  timeoutMs = 1000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await flushPromises()
    if (target.text().includes(needle)) return
    await new Promise((r) => setTimeout(r, 10))
  }
  throw new Error(`等待文案超时：${needle}；当前文本：${target.text()}`)
}

/** jsdom 不实现 `URL.createObjectURL` / `revokeObjectURL` —— 补上桩（并记录调用）。 */
const objectUrls = vi.hoisted(() => ({ created: 0, revoked: [] as string[] }))

/** 每个用例默认的成功响应（个别用例自己 `mock*Once` 覆盖）。 */
const PDF_RESPONSE = { data: new Blob(['%PDF-1.7'], { type: 'application/pdf' }) }

beforeEach(() => {
  // Phase 161：预览是模块级单例 → 每件用例前复位（不 revoke，见文件头说明）
  __resetPdfPreviewForTest()
  mocks.downloadMaterialFile.mockClear()
  notifyMocks.notifyError.mockClear()
  axiosMock.get.mockReset()
  axiosMock.get.mockResolvedValue(PDF_RESPONSE)
  objectUrls.created = 0
  objectUrls.revoked = []
  URL.createObjectURL = vi.fn(() => {
    objectUrls.created += 1
    return `blob:mock/${objectUrls.created}`
  }) as unknown as typeof URL.createObjectURL
  URL.revokeObjectURL = vi.fn((url: string) => {
    objectUrls.revoked.push(url)
  }) as unknown as typeof URL.revokeObjectURL
})

/**
 * 造一个「真实形状」的 axios 失败：
 * `response.data` 是 **Blob**（后端 JSON 信封被 `responseType: 'blob'` 包住了），
 * 并且**先过一遍 `http.ts` 装的响应拦截器**，模拟生产调用链。
 */
async function failWithBlobEnvelope(code: number, message: string, status = 422): Promise<Error> {
  const error = Object.assign(new Error(`Request failed with status code ${status}`), {
    config: { method: 'get' },
    response: {
      status,
      data: new Blob([JSON.stringify({ code, message, data: null })], {
        type: 'application/json',
      }),
    },
    isAxiosError: true,
  })
  // 走一遍真拦截器（它 reject 原对象，这里只关心副作用：message / toast）
  try {
    await interceptors.reject?.(error)
  } catch {
    /* 预期：拦截器 reject */
  }
  return error
}

// --------------------------------------------------------------------------- #
// 1) 失败路径：透出后端原文（Phase 155 §1 P1）
// --------------------------------------------------------------------------- #
describe('Phase 155 §1：预览失败透出后端原文（P1）', () => {
  it('jsdom 的 Blob 没有 `text()` —— 必须退回 `FileReader` 也能读出后端原文', async () => {
    // 防回归：实现里如果只写 `blob.text()`，jsdom 下会抛 TypeError 被 catch 吞掉，
    // 又回到「请求失败」（本仓已有先例：vitest 里 jsdom Blob 无 text 方法）。
    const b = new Blob(['{"code":1}'], { type: 'application/json' })
    expect(b instanceof Blob).toBe(true)
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(40400, '材料文件不存在', 404),
    )
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect((err as Error).message).toBe('材料文件不存在')
  })

  it('请求带 `silent: true`（错误由弹窗内展示，不弹全局 toast）', async () => {
    await previewMaterialPdf(8801)
    expect(axiosMock.get).toHaveBeenCalledWith(
      '/archive-entries/8801/material-preview',
      expect.objectContaining({ responseType: 'blob', silent: true }),
    )
  })

  it('`silent` 真的起作用：拦截器拿到 `silent: true` 时不弹 toast', async () => {
    // 直接调真拦截器（不经过 `failWithBlobEnvelope`，那个会先跑一遍拦截器）
    const error = Object.assign(new Error('Request failed with status code 422'), {
      config: { method: 'get', silent: true },
      response: {
        status: 422,
        data: new Blob(['{"code":41002,"message":"不支持该类型"}']),
      },
    })
    try {
      await interceptors.reject?.(error)
    } catch {
      /* 预期 reject 原对象 */
    }
    expect(notifyMocks.notifyError).not.toHaveBeenCalled()
  })

  it('Blob 错误信封 → `messageForCode` 换中文，写回 err.message', async () => {
    // 415 类型不支持：后端原文是「该文件类型不支持在线预览，请下载原件」，
    // 但 41002 在 FILE_MESSAGES 里有统一文案 → 用统一文案（口径一致优先）
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(41002, '该文件类型不支持在线预览，请下载原件'),
    )
    const err = await previewMaterialPdf(8801).then(
      () => null,
      (e: Error) => e,
    )
    expect(err).toBeTruthy()
    expect(err!.message).toBe(messageForCode(41002, '该文件类型不支持在线预览，请下载原件'))
    expect(err!.message).toBe('文件类型不被允许')
  })

  it('41010 页数过多 → 「文件页数过多，请下载原件」（不再落成「请求失败」）', async () => {
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(41010, '预览页数超过上限（200 页），请下载原件'),
    )
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect((err as Error).message).toBe('文件页数过多，请下载原件')
  })

  it('表里没有固定文案的业务码 → 透出**后端原文**', async () => {
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(40000, '该材料是在线表格材料，没有可预览的文件'),
    )
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect((err as Error).message).toBe('该材料是在线表格材料，没有可预览的文件')
  })

  it('404 材料文件不存在 → 也是后端原文', async () => {
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(40400, '材料文件不存在', 404),
    )
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect((err as Error).message).toBe('材料文件不存在')
  })

  it('保留**原错误对象**（stack / response 不丢，调用方还能判状态码）', async () => {
    const original = await failWithBlobEnvelope(40400, '材料文件不存在', 404)
    axiosMock.get.mockRejectedValueOnce(original)
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect(err).toBe(original)
    expect((err as unknown as { response: { status: number } }).response.status).toBe(404)
  })

  it('错误体不是 JSON（502 HTML / 空 blob）→ 不抛二次异常，落回兜底', async () => {
    axiosMock.get.mockRejectedValueOnce(
      Object.assign(new Error('Request failed with status code 502'), {
        config: { method: 'get', silent: true },
        response: { status: 502, data: new Blob(['<html>Bad Gateway</html>']) },
      }),
    )
    const err = await previewMaterialPdf(8801).catch((e: Error) => e)
    expect(err).toBeInstanceOf(Error)
    // 解析不出信封 → 保持原 message（axios 原文），不会变成 undefined / 抛 SyntaxError
    expect((err as Error).message).toContain('502')
  })

  it('成功路径不受影响：仍是 Blob（`responseType` 不能改成 json）', async () => {
    const pdf = new Blob(['%PDF-1.7'], { type: 'application/pdf' })
    axiosMock.get.mockResolvedValueOnce({ data: pdf })
    await expect(previewMaterialPdf(8801)).resolves.toBe(pdf)
  })

  it('拦截器读不到 Blob 里的 code —— 证明 P1 的根因真实存在', async () => {
    const error = Object.assign(new Error('Request failed with status code 422'), {
      config: { method: 'get' }, // 无 silent → 拦截器会改 message + 弹 toast
      response: { status: 422, data: new Blob(['{"code":41002,"message":"x"}']) },
    })
    try {
      await interceptors.reject?.(error)
    } catch {
      /* 预期 reject 原对象 */
    }
    // 拦截器只能给出「请求失败」：它看到的 envelope 是 Blob，`envelope?.code` = undefined
    expect((error as Error).message).toBe('请求失败')
    expect(notifyMocks.notifyError).toHaveBeenCalledWith('请求失败', { force: false })
  })

  it('Phase 167 §7 改向：`material-file` 下载也解包 Blob 错误（不再只显示「请求失败」）', () => {
    // 本单（Phase 155）当时只修了预览，下载端点是刻意保留的「未动」；
    // **Phase 167 §7** 把下载统一收进来：`silent` 关掉拦截器那句「请求失败」，
    // 由 `rethrowBlobError` 把后端原文写回 `err.message`，页面再原样展示。
    const raw = stripComments(API)
    const idx = raw.indexOf('export async function downloadMaterialFile')
    expect(idx).toBeGreaterThan(-1)
    const body = raw.slice(idx, idx + 800)
    expect(body).toContain('material-file')
    expect(body).toContain('silent: true')
    expect(body).toContain('rethrowBlobError')
  })
})

// --------------------------------------------------------------------------- #
// 1b) 弹窗显示后端原文
// --------------------------------------------------------------------------- #
describe('Phase 155 §1：弹窗显示后端原文（不再是一句「请求失败」）', () => {
  it('加载失败 → 弹窗内出现后端文案', async () => {
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(40400, '材料文件不存在', 404),
    )
    const { wrapper } = await openMaterial()
    await waitForText(wrapper, '材料文件不存在')
    // 反向守卫：不能再是「请求失败」这四个字
    expect(wrapper.text()).not.toContain('请求失败')
  })
})

// --------------------------------------------------------------------------- #
// 2) API 层（结构守卫）
// --------------------------------------------------------------------------- #
describe('Phase 155 §2.1：API 只有 "PDF 预览" + "原件下载"', () => {
  it('`previewMaterialPdf` 打 `/material-preview`，blob 响应', () => {
    const raw = stripComments(API)
    expect(raw).toContain('export async function previewMaterialPdf')
    expect(raw).toContain('/archive-entries/${entryId}/material-preview')
    expect(raw).toMatch(/previewMaterialPdf[\s\S]{0,400}responseType:\s*'blob'/)
  })

  it('旧 `previewMaterialFile` 已删除（反向守卫）', () => {
    const raw = stripComments(API)
    expect(raw).not.toContain('export async function previewMaterialFile')
    expect(raw).not.toContain('window.open')
  })

  it('下载仍走 `material-file`（拿原件，文件名取响应头）', () => {
    const raw = stripComments(API)
    expect(raw).toContain('export async function downloadMaterialFile')
    expect(raw).toMatch(/downloadMaterialFile[\s\S]{0,400}material-file/)
    expect(raw).toContain("filename\\*=UTF-8''")
  })
})

// --------------------------------------------------------------------------- #
// 3) 弹窗组件本身（Phase 156：合并进 PdfPreviewDialog）
// --------------------------------------------------------------------------- #
describe('Phase 155 §2.2 / Phase 156：PdfPreviewDialog', () => {
  it('标题 = 材料名；PdfViewer 高度 70vh', async () => {
    const { wrapper } = await openMaterial()
    // `el-dialog` 在本 spec 里被 stub 成不含标题的 div，所以断言落在**传进去的 prop** 上
    // （比断言 DOM 文本更准确：标题就是 dialog 的 title）。
    expect(wrapper.findComponent(PdfPreviewDialog).props('title')).toBe('结题报告.docx')
    const viewer = wrapper.find('.pdf-viewer-stub')
    expect(viewer.exists()).toBe(true)
    expect(viewer.attributes('data-height')).toBe('70vh')
  })

  it('打开即请求预览 PDF（带 silent）', async () => {
    await openMaterial()
    expect(axiosMock.get).toHaveBeenCalledWith(
      '/archive-entries/8801/material-preview',
      expect.objectContaining({ responseType: 'blob', silent: true }),
    )
  })

  it('loading 文案带「首次需转换」', () => {
    expect(DIALOG).toContain('正在生成预览…（首次需转换，约 5–60 秒）')
    expect(DIALOG).toContain('v-loading="loading"')
    expect(DIALOG).toContain('element-loading-text')
  })

  it('footer = [下载原件][关闭]', async () => {
    const { wrapper } = await openMaterial()
    const texts = wrapper.findAll('button').map((b) => b.text())
    expect(texts).toContain('下载原件')
    expect(texts).toContain('关闭')
  })

  it('「下载原件」走 `downloadMaterialFile`（不是预览端点）', async () => {
    const { wrapper } = await openMaterial()
    axiosMock.get.mockClear()
    const btn = wrapper.findAll('button').find((b) => b.text() === '下载原件')
    await btn!.trigger('click')
    await flushPromises()
    expect(mocks.downloadMaterialFile).toHaveBeenCalledWith(8801, '结题报告.docx')
    expect(axiosMock.get).not.toHaveBeenCalledWith(
      expect.stringContaining('material-preview'),
      expect.anything(),
    )
  })

  it('失败时显示**后端原文** + [下载原件]', async () => {
    axiosMock.get.mockRejectedValueOnce(
      await failWithBlobEnvelope(41002, '该文件类型不支持在线预览，请下载原件'),
    )
    const { wrapper } = await openMaterial()
    await waitForText(wrapper, '文件类型不被允许')
    expect(wrapper.text()).not.toContain('请求失败')
    expect(wrapper.text()).toContain('下载原件')
    expect(wrapper.find('.pdf-viewer-stub').exists()).toBe(false)
  })

  it('关闭时回收 blob URL（`revokeObjectURL`）', async () => {
    const { wrapper, preview } = await openMaterial()
    expect(objectUrls.created).toBe(1)
    expect(objectUrls.revoked).toEqual([])

    preview.close()
    await flushPromises()
    expect(objectUrls.revoked).toEqual(['blob:mock/1'])

    await wrapper.setProps({})
  })

  it('关闭 = 上抛 `update:visible(false)`（不做自己的显隐状态）', async () => {
    const { wrapper } = await openMaterial()
    const close = wrapper.findAll('button').find((b) => b.text() === '关闭')
    await close!.trigger('click')
    await flushPromises()
    const dialog = wrapper.findComponent(PdfPreviewDialog)
    expect(dialog.emitted('update:visible')?.[0]).toEqual([false])
  })

  it('关闭后重开同一材料会重新拉（旧 blob 已回收）', async () => {
    const { preview } = await openMaterial()
    preview.close()
    await flushPromises()
    await openMaterial()
    // Phase 161：`usePdfPreview()` 是单例，两次 open 命中同一份状态 ——
    // 但「重开 = 重新 load + 新建 URL」这条口径不变：关掉的 blob 已回收，
    // 第二次必须重新建 URL（不能复用已 revoke 的地址）。
    expect(objectUrls.created).toBe(2)
    expect(objectUrls.revoked).toEqual(['blob:mock/1'])
  })
})

// --------------------------------------------------------------------------- #
// 4) Phase 155 §3：竞态 —— 只认最后一次请求（P3）
// --------------------------------------------------------------------------- #
describe('Phase 155 §3：预览加载中的关闭 / 切换不被迟到响应污染（P3）', () => {
  /** 可控的请求：每次调用返回手动 resolve 的 promise，并记下 url。 */
  function deferred() {
    const q: Array<{ url: string; resolve: (r: unknown) => void }> = []
    axiosMock.get.mockImplementation(
      (url: string) =>
        new Promise((resolve) => {
          q.push({ url, resolve: (r) => resolve(r) })
        }),
    )
    return q
  }

  it('加载中关闭 → 迟到的响应不建 URL（不泄漏 blob）', async () => {
    const q = deferred()
    const { wrapper, preview } = factory()
    void preview.openPdfPreview({
      title: '结题报告.docx',
      load: () => previewMaterialPdf(8801),
    })
    await flushPromises()
    expect(q).toHaveLength(1)

    preview.close()
    await flushPromises()

    q[0].resolve(PDF_RESPONSE)
    await flushPromises()
    expect(objectUrls.created).toBe(0)
    expect(wrapper.find('.pdf-viewer-stub').exists()).toBe(false)
  })

  it('加载中关闭 → 迟到的**失败**也不往已关闭的弹窗写错误', async () => {
    axiosMock.get.mockImplementation(
      () => new Promise((_resolve, reject) => setTimeout(() => reject(new Error('boom')), 0)),
    )
    const { wrapper, preview } = factory()
    void preview.openPdfPreview({ title: 'x', load: () => previewMaterialPdf(8801) })
    await flushPromises()
    preview.close()
    await new Promise((r) => setTimeout(r, 10))
    await flushPromises()
    expect(wrapper.text()).not.toContain('boom')
  })

  it('快速切换材料 → 旧请求（后到）不覆盖新材料的 PDF', async () => {
    const q = deferred()
    const { preview } = factory()
    void preview.openPdfPreview({ title: 'A', load: () => previewMaterialPdf(8801) })
    await flushPromises()

    // 切到材料 8802（第一次请求还在飞）
    void preview.openPdfPreview({ title: 'B', load: () => previewMaterialPdf(8802) })
    await flushPromises()
    expect(q).toHaveLength(2)
    expect(q[1].url).toContain('8802')

    // 新请求先回 → 显示新材料
    q[1].resolve(PDF_RESPONSE)
    await flushPromises()
    expect(objectUrls.created).toBe(1)

    // 旧请求后回 → 必须被丢弃（不能把 src 换成旧材料）
    q[0].resolve(PDF_RESPONSE)
    await flushPromises()
    expect(objectUrls.created).toBe(1)
    expect(objectUrls.revoked).toEqual([])
  })

  it('旧请求先结束不能关掉新请求的 loading（finally 也要判序号）', async () => {
    const q = deferred()
    const { preview } = factory()
    void preview.openPdfPreview({ title: 'A', load: () => previewMaterialPdf(8801) })
    await flushPromises()
    void preview.openPdfPreview({ title: 'B', load: () => previewMaterialPdf(8802) })
    await flushPromises()

    // 旧请求（8801）先回 → loading 必须仍为 true（8802 还没回）
    q[0].resolve(PDF_RESPONSE)
    await flushPromises()
    // Phase 160：`usePdfPreview()` 返回值改成 `reactive({...})` 了，字段被自动解包成值，
    // 所以断言**不再**取 `.value`（早先是裸普通对象 + Ref，才需要 `.value`）。
    expect(preview.loading).toBe(true)

    q[1].resolve(PDF_RESPONSE)
    await flushPromises()
    expect(preview.loading).toBe(false)
    expect(objectUrls.created).toBe(1)
  })

  it('源码守卫：`requestSeq` 在 `openPdfPreview` / `close` / `onDialogClosed` 里都递增', () => {
    const raw = stripComments(HOOK)
    expect(raw).toContain('let requestSeq = 0')
    expect(raw).toMatch(/requestSeq \+= 1/) // open / close 各一次
    expect(raw).toMatch(/const seq = requestSeq/)
    // await 之后必须判序号
    expect(raw).toMatch(/await options\.load\(\)[\s\S]{0,300}seq !== requestSeq/)
    // 三处递增：open、close、onDialogClosed、卸载
    const occurrences = raw.split('requestSeq += 1').length - 1
    expect(occurrences).toBeGreaterThanOrEqual(4)
    const closedFn = raw.slice(raw.indexOf('function onDialogClosed'))
    expect(closedFn.slice(0, 300)).toContain('requestSeq += 1')
    const closeFn = raw.slice(raw.indexOf('function close()'))
    expect(closeFn.slice(0, 300)).toContain('requestSeq += 1')
  })

  it('源码守卫：`load` 抛错时把**后端原文**写进 `errorText`，不改写', () => {
    const raw = stripComments(HOOK)
    expect(raw).toMatch(/errorText\.value = err instanceof Error \? err\.message/)
  })
})

// --------------------------------------------------------------------------- #
// 5) 接入点：都走统一弹窗，都不再 window.open
// --------------------------------------------------------------------------- #
describe('Phase 155 §6.1 / Phase 156：一处实现、多处接入', () => {
  it('两处都引 `usePdfPreview`，都不再 `previewMaterialFile` / `window.open(blob)`', () => {
    for (const [name, raw] of [
      ['TaskCenterView', stripComments(TASK)],
      ['ArchiveEntryContent', stripComments(ENTRY)],
    ] as const) {
      expect(raw, name).toContain('usePdfPreview')
      expect(raw, name).not.toContain('previewMaterialFile')
      // Phase 169 改向：`window.open` 只放行删除审核的「查看档案」那一处
      // **地址跳转**（`window.open(href, '_blank')`）—— 本条守卫钉的是
      // 「不许用它预览 blob / Office 原件」，所以先精确摘掉那一处再要求零残留。
      const withoutArchiveTab = raw.split("window.open(href, '_blank')").join('')
      expect(withoutArchiveTab, name).not.toContain('window.open')
    }
  })

  it('TaskCenterView 的 `onPreviewReviewFile` 走 `openPdfPreview`（不再本地弹窗 / window.open）', () => {
    const raw = stripComments(TASK)
    const idx = raw.indexOf('function onPreviewReviewFile')
    expect(idx).toBeGreaterThan(-1)
    const body = raw.slice(idx, idx + 400)
    expect(body).toContain('openPdfPreview')
    expect(body).not.toContain('window.open')
    expect(body).not.toContain('previewDialogVisible')
  })

  it('ArchiveEntryContent 的文件材料行预览 → 统一弹窗（不是 window.open）', () => {
    const raw = stripComments(ENTRY)
    const idx = raw.indexOf('if (row.attachment_count > 0)')
    expect(idx).toBeGreaterThan(-1)
    const body = raw.slice(idx, idx + 400)
    expect(body).toContain('openPdfPreview')
    expect(body).toContain('previewMaterialPdf')
    expect(body).not.toContain('previewMaterialFile')
    expect(body).not.toContain('window.open')
  })
})

// --------------------------------------------------------------------------- #
// 6) 审核弹窗顺带修空白
// --------------------------------------------------------------------------- #
describe('Phase 155 §2.3 / 2026-11-20：审核弹窗里的表格内容直接可见', () => {
  it('区块标题不再挂「查看表格材料」（它和材料行的「查看」是同一个弹窗）', () => {
    const raw = stripComments(TASK)
    // 2026-11-20 用户口径：审核界面两个查看重复 → 内容内联，标题旁不再有按钮
    expect(raw).not.toContain('查看表格材料')
    expect(raw).not.toContain('查看本次修改')
    expect(raw).not.toContain('hasFormMaterial')
    // 反向守卫：旧的「没有可展示的表格内容」这句话不再存在
    expect(raw).not.toContain('没有可展示的表格内容')
    // 旧文案「查看本次提交的材料」也不再出现
    expect(raw).not.toContain('查看本次提交的材料')
  })

  it('填报内容内联渲染，且只在真有 FORM 材料时才拉实例', () => {
    const raw = stripComments(TASK)
    expect(raw).toContain('review-material-form')
    expect(raw).toContain('inlineFormFor(row)')
    const idx = raw.indexOf('if (reviewMaterials.value.some((row) => row.material_type')
    expect(idx).toBeGreaterThan(-1)
    const body = raw.slice(idx, idx + 260)
    expect(body).toContain('loadReviewFormInstances')
  })

  it('对比弹窗标题按 `review_kind` 取', () => {
    const raw = stripComments(TASK)
    const idx = raw.indexOf('const compareDialogTitle')
    expect(idx).toBeGreaterThan(-1)
    const body = raw.slice(idx, idx + 600)
    expect(body).toContain("'ARCHIVE_AMEND'")
    expect(body).toContain('原件与本次修改')
    expect(body).toContain('本次提交的表格材料')
    // 模板里绑的是 computed，不再写死标题
    expect(raw).toContain(':title="compareDialogTitle"')
    expect(raw).not.toContain('title="档案审核：原件与修改件"')
  })
})

// --------------------------------------------------------------------------- #
// 7) preview_available 置灰 + tooltip
// --------------------------------------------------------------------------- #
describe('Phase 155 §2.4：不支持的类型置灰「预览」', () => {
  it('审核清单行按 `preview_available` 置灰，并给 tooltip 文案', () => {
    const raw = stripComments(TASK)
    expect(raw).toContain(':disabled="!row.preview_available"')
    expect(raw).toContain('该类型不支持在线预览，请下载')
  })

  it('置灰只影响「预览」，不影响「下载」', () => {
    const raw = stripComments(TASK)
    const idx = raw.indexOf('onDownloadReviewFile(row)')
    expect(idx).toBeGreaterThan(-1)
    // 下载按钮所在那段不应带 preview_available 的 disabled
    const start = raw.lastIndexOf('<el-button', idx)
    const seg = raw.slice(start, idx + 60)
    expect(seg).not.toContain('preview_available')
  })
})
