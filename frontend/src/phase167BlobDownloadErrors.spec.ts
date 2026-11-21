/**
 * Phase 167 §7：**所有 Blob 下载错误解包**（后端原文上屏，不再只说「请求失败」）。
 *
 * 现场：下载接口都是 `responseType: 'blob'`，后端 4xx 的错误体也被包成 Blob；
 * `http.ts` 的响应拦截器读到 Blob 而不是 `{ code, message }`，`messageForCode(undefined)`
 * 落成「请求失败」。于是「该档案没有可下载的归档材料：材料 1105 无非空版本」这种
 * 可执行的提示被整句吞掉。
 *
 * 做法（Phase 167）：五个下载 / 预览函数统一 `silent: true` + `rethrowBlobError()`，
 * 由页面 catch 后展示 `err.message`（= 后端原文经同一个 `messageForCode` 换中文）。
 *
 * 本 spec 走**真模块**（`api/*.ts` + `http.ts`），只把 axios 换成桩，断言的是生产代码。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const axiosMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))

vi.mock('axios', async () => {
  const actual = await vi.importActual<typeof import('axios')>('axios')
  const instance = {
    get: (url: string, config?: Record<string, unknown>) => axiosMock.get(url, config),
    post: (...args: unknown[]) => axiosMock.post(...args),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    interceptors: {
      request: { use: vi.fn() },
      response: { use: vi.fn() },
    },
  }
  const create = () => instance
  const axios = Object.assign(() => instance, actual.default, { create })
  return { ...actual, default: axios, create }
})

const saveBlobMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/download', async () => {
  const actual = await vi.importActual<typeof import('@/utils/download')>('@/utils/download')
  // 只替掉「落盘」这一步，`fileNameFromHeader` 等纯函数用真实现
  return { ...actual, saveBlob: saveBlobMock }
})

const notifyMocks = vi.hoisted(() => ({ notifyError: vi.fn() }))
vi.mock('@/utils/notify', () => ({
  notifyError: notifyMocks.notifyError,
  notifyWarning: vi.fn(),
}))

import { downloadMaterialFile, downloadArchiveVersion } from '@/api/archiveEntries'
import { downloadArchiveBundle } from '@/api/archives'
import { downloadFormPdfRendered, fetchRevisionPdfBlob } from '@/api/forms'
import { __resetPdfPreviewForTest, usePdfPreview } from '@/composables/usePdfPreview'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

/** 后端信封被 `responseType: 'blob'` 包住的失败对象。 */
function blobFailure(code: number, message: string, status = 404): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    config: { method: 'get' },
    response: {
      status,
      data: new Blob([JSON.stringify({ code, message, data: null })], {
        type: 'application/json',
      }),
    },
    isAxiosError: true,
  })
}

const BUNDLE_MSG = '该档案没有可下载的归档材料：材料 1105 无非空版本'

beforeEach(() => {
  axiosMock.get.mockReset()
  saveBlobMock.mockReset()
  notifyMocks.notifyError.mockReset()
  __resetPdfPreviewForTest()
})

// --------------------------------------------------------------------------- #
// 1) 五个入口：把后端原文透出来
// --------------------------------------------------------------------------- #
describe('Phase 167 §7 下载失败 → 后端原文', () => {
  it('整档下载失败显示后端原文（不再「请求失败」）', async () => {
    axiosMock.get.mockRejectedValueOnce(blobFailure(40400, BUNDLE_MSG))
    await expect(downloadArchiveBundle(704, 'M-C-1')).rejects.toThrow(BUNDLE_MSG)
  })

  it('文件材料下载失败显示后端原文', async () => {
    axiosMock.get.mockRejectedValueOnce(blobFailure(40400, '材料文件不存在'))
    await expect(downloadMaterialFile(1106, '截图.png')).rejects.toThrow('材料文件不存在')
  })

  it('表格 PDF 下载失败显示后端原文', async () => {
    axiosMock.get.mockRejectedValueOnce(blobFailure(41008, '文件格式转换失败，请重试'))
    await expect(downloadFormPdfRendered(195, 'x.pdf')).rejects.toThrow('文件格式转换失败，请重试')
  })

  it('历史版本 PDF 下载失败显示后端原文', async () => {
    axiosMock.get.mockRejectedValueOnce(blobFailure(40400, '该版本没有 PDF'))
    await expect(downloadArchiveVersion(1396, 'v4.pdf')).rejects.toThrow('该版本没有 PDF')
  })

  it('历史版本预览（fetchRevisionPdfBlob）失败显示后端原文', async () => {
    axiosMock.get.mockRejectedValueOnce(blobFailure(41005, '文件不存在或已被清理'))
    await expect(fetchRevisionPdfBlob(1396)).rejects.toThrow('文件不存在或已被清理')
  })

  it('非 JSON 错误体（502 HTML / 空 blob）→ 原样抛，不冒充后端文案', async () => {
    const err = Object.assign(new Error('Request failed with status code 502'), {
      response: { status: 502, data: new Blob(['<html>bad gateway</html>'], { type: 'text/html' }) },
    })
    axiosMock.get.mockRejectedValueOnce(err)
    await expect(downloadArchiveBundle(704)).rejects.toThrow('Request failed with status code 502')
  })

  it('错误对象本身被保留（stack / config 不丢）', async () => {
    const original = blobFailure(40400, BUNDLE_MSG)
    axiosMock.get.mockRejectedValueOnce(original)
    await downloadArchiveBundle(704).catch(() => undefined)
    expect(original.message).toBe(BUNDLE_MSG)
  })
})

// --------------------------------------------------------------------------- #
// 2) 成功路径：文件名 / 结构不变
// --------------------------------------------------------------------------- #
describe('Phase 167 §7 成功下载不受影响', () => {
  it('整档下载：文件名仍取 Content-Disposition', async () => {
    const blob = new Blob(['zip'], { type: 'application/zip' })
    axiosMock.get.mockResolvedValueOnce({
      data: blob,
      headers: {
        'content-disposition': `attachment; filename*=UTF-8''${encodeURIComponent('M-C-1_学院.zip')}`,
      },
    })
    const result = await downloadArchiveBundle(704, 'M-C-1')
    expect(result.blob).toBe(blob)
    expect(result.fileName).toBe('M-C-1_学院.zip')
  })

  it('文件材料下载：落盘名取响应头，blob 原样', async () => {
    const blob = new Blob(['png'])
    axiosMock.get.mockResolvedValueOnce({
      data: blob,
      headers: {
        'content-disposition': `attachment; filename*=UTF-8''${encodeURIComponent('屏幕截图 2026-10-04 222021.png')}`,
      },
    })
    await downloadMaterialFile(1106, 'fallback.png')
    expect(saveBlobMock).toHaveBeenCalledWith(blob, '屏幕截图 2026-10-04 222021.png')
  })

  it('历史版本下载：落盘名仍用调用方给的名字', async () => {
    const blob = new Blob(['pdf'])
    axiosMock.get.mockResolvedValueOnce({ data: blob, headers: {} })
    await downloadArchiveVersion(1396, '发展史-v4.pdf')
    expect(saveBlobMock).toHaveBeenCalledWith(blob, '发展史-v4.pdf')
  })
})

// --------------------------------------------------------------------------- #
// 3) 预览弹窗的「下载」按钮：silent 之后必须自己上屏
// --------------------------------------------------------------------------- #
describe('Phase 167 §7 预览弹窗下载失败也要有提示', () => {
  it('runDownload 捕获后用后端原文提示（不再静默）', async () => {
    const preview = usePdfPreview()
    await preview.openPdfPreview({
      title: '发展史.pdf',
      load: async () => 'blob:preview',
      download: async () => {
        throw new Error(BUNDLE_MSG)
      },
    })
    await preview.runDownload()
    expect(notifyMocks.notifyError).toHaveBeenCalledWith(BUNDLE_MSG, { force: true })
    // 失败不残留「下载中」态，用户可再点
    expect(preview.downloading).toBe(false)
  })
})

// --------------------------------------------------------------------------- #
// 4) 源码守卫：五个入口都走同一套，不许各写一份
// --------------------------------------------------------------------------- #
describe('Phase 167 §7 源码守卫', () => {
  const archives = source('./api/archives.ts')
  const entries = source('./api/archiveEntries.ts')
  const forms = source('./api/forms.ts')
  const blobError = source('./api/blobError.ts')

  it('共用解包只在 blobError.ts 里实现一次', () => {
    expect(blobError).toContain('export async function rethrowBlobError')
    expect(blobError).toContain("from '@/utils/error-message'")
    // 不再有第二份本地副本
    expect(entries).not.toContain('async function rethrowBlobError')
    expect(archives).not.toContain('async function rethrowBlobError')
    expect(forms).not.toContain('async function rethrowBlobError')
    for (const raw of [entries, archives, forms]) {
      expect(raw).toContain("from './blobError'")
    }
  })

  it('五个下载 / 预览入口都 `silent: true` 且接了 rethrowBlobError', () => {
    const cases: Array<[string, string]> = [
      [archives, 'downloadArchiveBundle'],
      [entries, 'downloadMaterialFile'],
      [entries, 'downloadArchiveVersion'],
      [forms, 'downloadFormPdfRendered'],
      [forms, 'fetchRevisionPdfBlob'],
    ]
    for (const [raw, name] of cases) {
      const start = raw.indexOf(`export async function ${name}`)
      expect(start, name).toBeGreaterThan(-1)
      const body = raw.slice(start, start + 900)
      expect(body, name).toContain('silent: true')
      expect(body, name).toContain('rethrowBlobError')
    }
  })

  it('不再有「只加 responseType 不带 silent」的下载请求（防回退）', () => {
    for (const raw of [entries, archives, forms]) {
      // 允许 `downloadFormPdf(record)` 这类非方案内函数保留旧写法，这里只查被点名的五个
      const guarded = ['downloadArchiveBundle', 'downloadMaterialFile', 'downloadArchiveVersion']
      for (const name of guarded) {
        const start = raw.indexOf(`export async function ${name}`)
        if (start < 0) continue
        const body = raw.slice(start, start + 900)
        expect(body, name).not.toMatch(/responseType: 'blob',\s*\n\s*\}\)/)
      }
    }
  })
})
