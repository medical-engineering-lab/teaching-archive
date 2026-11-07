/**
 * Phase 50：项目档案 详情 / 编辑（变更人员）/ 撤销 / 直建 API 契约。
 *
 * 只验证「打到哪个端点、载荷长什么样」，不碰后端。
 * 覆盖提示词测试点 6 / 7 / 8 / 9 / 10 / 11 / 12 的**前端载荷侧**。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post, put: mocks.put },
}))

import {
  cancelProject,
  createProject,
  getProjectDetail,
  listProjects,
  updateProject,
} from './maintenance'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.put.mockReset()
})

describe('Phase 50 项目列表过滤', () => {
  it('左栏：published_by=me 作为 query 传出', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [], total: 0 }))

    await listProjects({ published_by: 'me', page: 1, page_size: 50 })

    const [url, config] = mocks.get.mock.calls[0]
    expect(url).toBe('/maintenance/projects')
    expect(config).toEqual({ params: { published_by: 'me', page: 1, page_size: 50 } })
  })

  it('右栏：published_by=others（范围内非本人发布）', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [], total: 0 }))

    await listProjects({ published_by: 'others' })

    expect(mocks.get.mock.calls[0][1].params.published_by).toBe('others')
  })
})

describe('Phase 50 直建通道载荷', () => {
  it('表格模式：负责人 + 协作人 + form_ids + FORM_ONLY + 手填编号', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createProject({
      title: '教学质量项目',
      year: 2025,
      term: 1,
      category_id: 7,
      owner_user_id: 31,
      contributor_ids: [32, 33],
      archive_mode: 'FORM_ONLY',
      form_ids: [101, 102],
      archive_no: 'P-10-20-S1-202501-T001',
    })

    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/maintenance/projects')
    expect(body).toMatchObject({
      owner_user_id: 31,
      contributor_ids: [32, 33],
      archive_mode: 'FORM_ONLY',
      form_ids: [101, 102],
      archive_no: 'P-10-20-S1-202501-T001',
    })
  })

  it('无表格模式：ATTACHMENT_ONLY 且 form_ids 为空（只走附件）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 2 }))

    await createProject({
      title: '附件项目',
      year: 2025,
      category_id: 7,
      owner_user_id: 31,
      archive_mode: 'ATTACHMENT_ONLY',
      form_ids: [],
    })

    expect(mocks.post.mock.calls[0][1]).toMatchObject({
      archive_mode: 'ATTACHMENT_ONLY',
      form_ids: [],
    })
  })

  it('编号留空：archive_no 传 null（由后端自动生成）', async () => {
    mocks.post.mockResolvedValue(envelope({ archive_id: 3 }))

    await createProject({
      title: '自动编号项目',
      year: 2025,
      category_id: 7,
      owner_user_id: 31,
      archive_mode: 'FORM_ONLY',
      form_ids: [1],
      archive_no: null,
    })

    expect(mocks.post.mock.calls[0][1].archive_no).toBeNull()
  })
})

describe('Phase 50 详情 / 编辑（变更人员）/ 撤销', () => {
  it('详情打到 GET /maintenance/projects/{id}', async () => {
    mocks.get.mockResolvedValue(envelope({ archive_id: 11, members: [] }))

    await getProjectDetail(11)

    expect(mocks.get.mock.calls[0][0]).toBe('/maintenance/projects/11')
  })

  it('变更人员：PUT 且默认 keep_progress=true（保留进度）', async () => {
    mocks.put.mockResolvedValue(envelope({ changes: {} }))

    await updateProject(11, {
      owner_user_id: 9,
      contributor_ids: [8],
      keep_progress: true,
      reason: '调岗',
    })

    const [url, body] = mocks.put.mock.calls[0]
    expect(url).toBe('/maintenance/projects/11')
    expect(body).toMatchObject({
      owner_user_id: 9,
      contributor_ids: [8],
      keep_progress: true,
      reason: '调岗',
    })
  })

  it('撤销：POST cancel（不是 DELETE，记录保留）', async () => {
    mocks.post.mockResolvedValue(envelope({ status: 'void' }))

    await cancelProject(11, '项目取消')

    expect(mocks.post.mock.calls[0][0]).toBe('/maintenance/projects/11/cancel')
    expect(mocks.post.mock.calls[0][1]).toEqual({ reason: '项目取消' })
  })
})
