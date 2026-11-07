import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post },
}))

import {
  ARCHIVE_SOURCES,
  archiveSourceLabel,
  createArchive,
  requestArchiveAmend,
} from './archives'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
})

describe('Phase 37 归档修改申请 API', () => {
  it('走 amend-request 端点并把必填原因放进 FormData', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 7, status: 'submitted' }))

    await requestArchiveAmend(7, { reason: '  内容有误，需要更正  ' })

    expect(mocks.post).toHaveBeenCalledTimes(1)
    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/archives/7/amend-request')
    expect(body).toBeInstanceOf(FormData)
    // 原因由调用方传入，服务端要求非空
    expect((body as FormData).get('reason')).toBe('  内容有误，需要更正  ')
    // 未给版本说明/文件时不应带上对应字段
    expect((body as FormData).get('version_note')).toBeNull()
    expect((body as FormData).get('file')).toBeNull()
  })

  it('带上版本说明与新版本文件', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 7, status: 'submitted' }))
    const file = new File(['demo'], '修正说明.docx')

    await requestArchiveAmend(7, { reason: '更正', versionNote: 'v2 说明', file })

    const [, body] = mocks.post.mock.calls[0]
    expect((body as FormData).get('version_note')).toBe('v2 说明')
    expect((body as FormData).get('file')).toBe(file)
  })
})

describe('Phase 37 建档编号留空', () => {
  it('archive_no 为空时不提交该字段（由后端生成）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createArchive({
      name: '测试档案',
      archive_no: '',
      category_id: 1,
      college_id: 1,
      department_id: 2,
      year: 2026,
      responsible_user_id: 9,
    })

    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/archives')
    expect((body as FormData).get('archive_no')).toBeNull()
    expect((body as FormData).get('name')).toBe('测试档案')
  })

  it('显式传入编号时按传入值提交（兼容旧调用方）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createArchive({
      name: '测试档案',
      archive_no: 'M-C01-R02-S1-202600-1001',
      category_id: 1,
      college_id: 1,
      department_id: 2,
      year: 2026,
      responsible_user_id: 9,
    })

    const [, body] = mocks.post.mock.calls[0]
    expect((body as FormData).get('archive_no')).toBe('M-C01-R02-S1-202600-1001')
  })
})

// Phase 54：学院管理员可以不选教研室；在线填表的栏目可留空由后端解析
describe('Phase 54 建档：教研室与栏目可留空', () => {
  it('不传 department_id 时不带该字段（后端归到学院节点）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createArchive({
      name: '学院级档案',
      category_id: 3,
      college_id: 10,
      department_id: undefined,
      year: 2026,
      responsible_user_id: 9,
    })

    const [, body] = mocks.post.mock.calls[0]
    expect((body as FormData).get('department_id')).toBeNull()
    expect((body as FormData).get('college_id')).toBe('10')
  })

  it('在线填表建档不传栏目时也不带该字段（由后端按表解析）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createArchive({
      name: '在线填表档案',
      category_id: undefined,
      college_id: 10,
      department_id: 20,
      year: 2026,
      responsible_user_id: 9,
      form_id: 5,
    })

    const [, body] = mocks.post.mock.calls[0]
    expect((body as FormData).get('category_id')).toBeNull()
    expect((body as FormData).get('form_id')).toBe('5')
  })
})

describe('Phase 54 档案来源统一命名', () => {
  it('只有三个来源，且不再出现「年度任务 / 临时任务 / 任务生成」', () => {
    const labels = ARCHIVE_SOURCES.map((item) => item.label)
    expect(labels).toEqual(['手工上传', '维护生成', '项目生成'])
    const values = ARCHIVE_SOURCES.map((item) => item.value)
    expect(values).toEqual(['manual', 'maintenance', 'project'])
    expect(labels.join()).not.toContain('年度任务')
    expect(labels.join()).not.toContain('临时任务')
  })

  it('未知来源统一按「手工上传」展示', () => {
    expect(archiveSourceLabel('manual')).toBe('手工上传')
    expect(archiveSourceLabel('maintenance')).toBe('维护生成')
    expect(archiveSourceLabel('project')).toBe('项目生成')
    expect(archiveSourceLabel(null)).toBe('手工上传')
    expect(archiveSourceLabel(undefined)).toBe('手工上传')
  })
})
