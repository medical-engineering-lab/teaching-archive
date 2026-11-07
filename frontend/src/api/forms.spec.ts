import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post, put: mocks.put },
}))

vi.mock('@/utils/download', () => ({
  saveBlob: vi.fn(),
}))

import {
  computeMatrixCells,
  downloadFormPdf,
  fetchFormDetail,
  generateFormPdf,
  getFormInstance,
  listFormPdfs,
  matrixCellKey,
  matrixOptions,
  openTaskItemForm,
  saveFormDraft,
} from './forms'
import { saveBlob } from '@/utils/download'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.put.mockReset()
})

describe('forms API 契约（Phase 18/19）', () => {
  it('打开任务项表单：命中自动建实例端点', async () => {
    mocks.get.mockResolvedValue(envelope({ id: 7, task_item_id: 3, form_id: 9 }))
    const instance = await openTaskItemForm(3)
    expect(mocks.get).toHaveBeenCalledWith('/archive-forms/task-items/3/instance')
    expect(instance.id).toBe(7)
  })

  it('读取实例与表单详情命中资源路径', async () => {
    mocks.get.mockResolvedValue(envelope({ id: 7 }))
    await getFormInstance(7)
    expect(mocks.get).toHaveBeenCalledWith('/archive-forms/instances/7')

    mocks.get.mockResolvedValue(envelope({ id: 9, fields: [] }))
    const detail = await fetchFormDetail(9)
    expect(mocks.get).toHaveBeenCalledWith('/archive-forms/9')
    expect(detail.fields).toEqual([])
  })

  it('保存草稿：PUT draft 且 body 为 {content}', async () => {
    mocks.put.mockResolvedValue(envelope({ instance_id: 7, editable: true, warnings: [] }))
    const result = await saveFormDraft(7, { rows: [{ name: '张三' }] })
    expect(mocks.put).toHaveBeenCalledWith('/archive-forms/instances/7/draft', {
      content: { rows: [{ name: '张三' }] },
    })
    expect(result.editable).toBe(true)
  })

  it('矩阵约定：options 解析与单元格键 <行>__<列>', () => {
    const field = {
      id: 1,
      key: 'stats',
      label: '统计',
      field_type: 'matrix',
      required: true,
      options: { columns: ['合计', '50岁以上'], rows: ['年龄构成', '初级职称'] },
      sort_order: 1,
    }
    const options = matrixOptions(field)
    expect(options.columns).toEqual(['合计', '50岁以上'])
    expect(options.rows).toContain('年龄构成')
    expect(matrixCellKey('年龄构成', '合计')).toBe('年龄构成__合计')
  })

  it('归档 PDF：成果列表 / 生成 POST / Blob 落盘（Phase 21）', async () => {
    const record = {
      id: 5,
      instance_id: 7,
      version_id: 1,
      pdf_no: 'PDF-2026-18-1-000001',
      file_name: '2026-2027_第一学期_18-1_教师授课情况_张三.pdf',
      file_hash: 'a'.repeat(64),
      file_size: 12345,
      generated_by: 1,
      generated_at: '2026-09-29T10:00:00Z',
    }
    mocks.get.mockResolvedValue(envelope([record]))
    const pdfs = await listFormPdfs(7)
    expect(mocks.get).toHaveBeenCalledWith('/archive-forms/instances/7/pdf')
    expect(pdfs[0].pdf_no).toBe('PDF-2026-18-1-000001')

    mocks.post.mockResolvedValue(envelope(record))
    const generated = await generateFormPdf(7)
    expect(mocks.post).toHaveBeenCalledWith('/archive-forms/instances/7/pdf')
    await generateFormPdf(7, true)
    expect(mocks.post).toHaveBeenCalledWith('/archive-forms/instances/7/pdf', undefined, { params: { force: true } })
    expect(generated.file_name).toContain('18-1')

    mocks.get.mockResolvedValue({ data: new Blob(['pdf']) })
    await downloadFormPdf(record)
    expect(mocks.get).toHaveBeenCalledWith('/archive-forms/pdfs/5/download', {
      responseType: 'blob',
    })
    expect(saveBlob).toHaveBeenCalledTimes(1)
    const [blob, name] = (saveBlob as ReturnType<typeof vi.fn>).mock.calls[0]
    expect(blob).toBeInstanceOf(Blob)
    expect(name).toBe(record.file_name)
  })

  it('矩阵自动计算（Phase 22.6）：合计列求和、% 列 = 主列/合计', () => {
    const options = {
      auto_compute: true,
      columns: ['正高职-人数', '正高职-%', '副高职-人数', '副高职-%', '合计'],
      rows: ['理论课', '合计'],
    }
    const result = computeMatrixCells(options, {
      '理论课__正高职-人数': '10',
      '理论课__副高职-人数': '20',
    })
    expect(result['理论课__合计']).toBe('30')
    expect(result['理论课__正高职-%']).toBe('33.3')
    // 非自动计算矩阵原样返回
    const plain = computeMatrixCells({ columns: ['A'], rows: ['r'] }, { r__A: '1' })
    expect(plain).toEqual({ r__A: '1' })
  })

  it('Phase 154：表单附件 API **已从模块导出中消失**（不是禁用）', async () => {
    const mod = await import('./forms')
    for (const name of [
      'uploadFormAttachment',
      'listFormAttachments',
      'deleteFormAttachment',
      'previewFormAttachmentPdf',
      'downloadFormAttachment',
      'downloadFormAttachmentById',
    ]) {
      expect(name in mod, name + ' 应已随附件挂载下线').toBe(false)
    }
    // PDF 能力仍在（归档件按当前内容即时渲染）
    expect(typeof mod.downloadFormPdf).toBe('function')
    // Phase 156：预览 API 改名 —— 只取数（返回 Blob），开新标签的旧名已不存在
    expect(typeof mod.fetchFormPdfBlob).toBe('function')
    expect('previewFormPdf' in mod).toBe(false)
    expect('previewRevisionPdf' in mod).toBe(false)
  })
})
