/**
 * Phase 338：「档案检查 → 查看内容」弹窗提供**预览 / 下载 / 打印**。
 *
 * 用户原话（2026-12-05，截图 T10 培养博士研究生 弹窗）：
 *
 * > 在弹出界面提供预览，下载，打印等功能
 *
 * 三条动作的取数口径必须分清，混了就会串档 / 下错东西：
 * - **在线表格材料** → 归档件 PDF：`fetchFormPdfBlob(实例)` 预览、（`downloadFormPdfRendered`）下载、
 *   同一个 Blob 交给 `printPdfBlob` 打印；
 * - **文件材料** → 原件：预览/打印走后端 `material-preview`（Word/Excel 先转 PDF），下载仍取**原件**；
 * - 禁用 `window.open`（全站预览只走 `usePdfPreview` + `PdfPreviewDialog`，Phase 156/161 的守卫）。
 *
 * jsdom 里 `iframe.contentWindow.print()` 不可用，所以这里做**源码契约**断言，
 * 行为验证留给真机（与 phase241 单元格分支同一套处理办法）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

const VIEWER = source('./components/ArchiveContentViewer.vue')
const PRINT = source('./utils/printPdf.ts')

describe('ArchiveContentViewer：预览 / 下载 / 打印', () => {
  it('三个动作都在，且集中到标题行（不再散落在内容区）', () => {
    expect(VIEWER).toContain('@click="previewTableMaterial(item)"')
    expect(VIEWER).toContain('@click="downloadTableMaterial(item)"')
    expect(VIEWER).toContain('@click="printMaterial(item)"')
    expect(VIEWER).toContain('viewer-material-actions')
    // 文件材料三个动作同样在标题行
    expect(VIEWER).toContain('@click="previewFileMaterial(item.entry)"')
    expect(VIEWER).toContain('@click="downloadFileMaterial(item.entry)"')
  })

  it('表格材料走归档件 PDF（预览/下载/打印同一份渲染结果）', () => {
    expect(VIEWER).toContain("import {\n  downloadFormPdfRendered,\n  fetchFormPdfBlob,")
    expect(VIEWER).toContain('load: () => fetchFormPdfBlob(instanceId)')
    expect(VIEWER).toContain('downloadFormPdfRendered(instanceId')
    // 禁止退回历史 pdf_version_id（Phase 192：它会串联整档 PDF）
    expect(VIEWER).not.toContain('pdf_version_id')
    expect(VIEWER).not.toContain('downloadArchiveVersion')
  })

  it('文件材料：预览/打印转 PDF，下载仍是原件', () => {
    expect(VIEWER).toContain('previewMaterialPdf(item.entry.entry_id)')
    expect(VIEWER).toContain('downloadMaterialFile(entry.entry_id')
  })

  it('打印走隐藏 iframe，不开新标签', () => {
    expect(VIEWER).toContain("import { printPdfBlob } from '@/utils/printPdf'")
    expect(PRINT).toContain('export function printPdfBlob(')
    expect(PRINT).toContain('createObjectURL')
    expect(PRINT).toContain('contentWindow')
    expect(PRINT).toContain('.print()')
    expect(PRINT).not.toContain('window.open')
    expect(PRINT).not.toContain('document.write')
  })

  it('下载按行级能力位显隐（Phase 100：前端只读后端下发的位）', () => {
    expect(VIEWER).toContain('entry.can_download !== false')
    expect(VIEWER).toContain('entry.can_preview !== false')
  })
})
