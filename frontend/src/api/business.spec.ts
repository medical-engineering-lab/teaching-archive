import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post, put: mocks.put, delete: mocks.del },
}))

import { searchArchives, createArchive, getArchive, downloadArchive } from './archives'
import {
  fetchCategoryTree,
  fetchMyTasks,
  fetchDashboardSummary,
  fetchWorkbench,
  listTasks,
} from './business'
import { listOperationLogs } from './logs'
import { listColleges } from './organization'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.put.mockReset()
  mocks.del.mockReset()
})

describe('archives API 契约', () => {
  it('搜索参数与分页直接透传', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [{ id: 1 }], total: 1, page: 2, page_size: 20 }))
    const result = await searchArchives({ keyword: '大纲', year: 2026, page: 2, page_size: 20 })
    expect(mocks.get).toHaveBeenCalledWith('/archives', {
      params: { keyword: '大纲', year: 2026, page: 2, page_size: 20 },
    })
    expect(result.total).toBe(1)
  })

  it('新建档案走 multipart 表单且包含文件', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))
    const file = new File(['x'], 'a.pdf', { type: 'application/pdf' })
    await createArchive({
      name: '教学大纲',
      archive_no: 'DB2026-001',
      category_id: 3,
      college_id: 1,
      department_id: 2,
      year: 2026,
      responsible_user_id: 5,
      file,
    })
    const [url, body, config] = mocks.post.mock.calls[0]
    expect(url).toBe('/archives')
    expect(body).toBeInstanceOf(FormData)
    expect((body as FormData).get('archive_no')).toBe('DB2026-001')
    expect((body as FormData).get('file')).toBe(file)
    expect(config.headers['Content-Type']).toBe('multipart/form-data')
  })

  it('详情与下载命中资源路径', async () => {
    mocks.get.mockResolvedValueOnce(envelope({ id: 7 }))
    await getArchive(7)
    expect(mocks.get).toHaveBeenCalledWith('/archives/7')

    const blob = new Blob(['pdf'])
    mocks.get.mockResolvedValueOnce({
      data: blob,
      headers: { 'content-disposition': "attachment; filename*=UTF-8''%E6%88%AA%E5%9B%BE.png" },
    })
    const result = await downloadArchive(7)
    expect(mocks.get).toHaveBeenCalledWith('/archives/7/download', { responseType: 'blob' })
    // Phase 52：返回 { blob, fileName }，文件名取 Content-Disposition（原文件名）
    expect(result.blob).toBe(blob)
    expect(result.fileName).toBe('截图.png')
  })

  it('下载缺 Content-Disposition 时回退调用方缺省名', async () => {
    const blob = new Blob(['pdf'])
    mocks.get.mockResolvedValueOnce({ data: blob, headers: {} })
    const result = await downloadArchive(7, 'archive-7')
    expect(result.fileName).toBe('archive-7')
  })
})

describe('business / logs / organization 契约', () => {
  it('栏目树与我的任务', async () => {
    mocks.get.mockResolvedValueOnce(envelope([{ id: 1, children: [] }]))
    await fetchCategoryTree()
    expect(mocks.get).toHaveBeenCalledWith('/archive-categories/tree')

    // 后端 MyTasksResult = { tasks, items }（按学期展示需读 tasks 里的 term_name）
    mocks.get.mockResolvedValueOnce(envelope({ tasks: [], items: [] }))
    await fetchMyTasks(2026)
    expect(mocks.get).toHaveBeenCalledWith('/archive-tasks/my', { params: { year: 2026 } })
  })

  it('任务列表透传学期(term)筛选：0 全学年 / 1 第一学期 / 2 第二学期', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [], total: 0, page: 1, page_size: 20 }))
    await listTasks({ year: 2026, term: 1, status: 'pending', page: 1, page_size: 20 })
    expect(mocks.get).toHaveBeenCalledWith('/archive-tasks', {
      params: { year: 2026, term: 1, status: 'pending', page: 1, page_size: 20 },
    })
  })

  it('Dashboard 概要无需参数', async () => {
    mocks.get.mockResolvedValue(envelope({ total_archives: 3, completion_rate: 66.7 }))
    const result = await fetchDashboardSummary()
    expect(mocks.get).toHaveBeenCalledWith('/dashboard/summary')
    expect(result.total_archives).toBe(3)
  })

  it('工作台聚合命中 /dashboard/workbench（单次请求取全首页）', async () => {
    mocks.get.mockResolvedValue(
      envelope({
        metrics: { pending_count: 3, completion_rate: 30 },
        due_soon_count: 5,
        my_items: [{ item_id: 1 }],
        recent_submissions: [],
        recent_rejections: [],
        recent_uploads: [],
        notifications: [],
        generated_at: '2026-09-29T01:00:00+00:00',
      }),
    )
    const workbench = await fetchWorkbench()
    expect(mocks.get).toHaveBeenCalledWith('/dashboard/workbench')
    expect(workbench.due_soon_count).toBe(5)
    expect(workbench.metrics.pending_count).toBe(3)
  })

  it('操作日志过滤参数透传', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [], total: 0, page: 1, page_size: 20 }))
    await listOperationLogs({ module: 'archive', result: 'FAILED', page: 1, page_size: 20 })
    expect(mocks.get).toHaveBeenCalledWith('/operation-logs', {
      params: { module: 'archive', result: 'FAILED', page: 1, page_size: 20 },
    })
  })

  it('组织列表命中学院/教研室端点', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [{ id: 1 }], total: 1, page: 1, page_size: 100 }))
    await listColleges('计算机')
    expect(mocks.get).toHaveBeenCalledWith('/colleges', {
      params: { keyword: '计算机', page: 1, page_size: 100 },
      silent: true,
    })
  })
})
