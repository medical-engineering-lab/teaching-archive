/**
 * Phase 53：「我维护的档案」与维护档案配置角色过滤 —— API 契约。
 *
 * 覆盖：自服务接口全部走 `/maintenance/self/*`、请求体**不含任何人员字段**
 * （无法代他人创建）、列表支持 status/year、学院端「全部」必须传 role_code。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const http = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}))

vi.mock('@/api/http', () => ({
  default: http,
}))

import {
  cancelSelfAssignment,
  createSelfAssignments,
  getSelfAssignmentDetail,
  listAssignments,
  listSelfAssignments,
  updateSelfAssignment,
} from '@/api/maintenance'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  http.get.mockReset()
  http.post.mockReset()
  http.put.mockReset()
})

describe('我维护的档案（自服务接口）', () => {
  it('列表走 /maintenance/self/assignments（服务端强制本人）', async () => {
    http.get.mockResolvedValue(envelope({ items: [], total: 0 }))
    await listSelfAssignments({ status: 'active' })
    const [url, config] = http.get.mock.calls[0]
    expect(url).toBe('/maintenance/self/assignments')
    expect((config as { params: { status: string } }).params.status).toBe('active')
  })

  it('新增请求体不含 user_id / user_ids（无法代他人创建）', async () => {
    http.post.mockResolvedValue(envelope({ created: 1, items: [1] }))
    await createSelfAssignments({ year: 2025, term: 1, form_ids: [11, 12] })
    const [url, body] = http.post.mock.calls[0]
    expect(url).toBe('/maintenance/self/assignments')
    const payload = body as Record<string, unknown>
    expect(payload).not.toHaveProperty('user_id')
    expect(payload).not.toHaveProperty('user_ids')
    expect(payload.form_ids).toEqual([11, 12])
  })

  it('表格留空 = 仅附件：form_ids 传空数组', async () => {
    http.post.mockResolvedValue(envelope({ created: 1, items: [2] }))
    await createSelfAssignments({ year: 2025 })
    const [, body] = http.post.mock.calls[0]
    expect((body as { form_ids: number[] }).form_ids ?? []).toEqual([])
  })

  it('截止留空传 null（后端按学年周期补默认）', async () => {
    http.post.mockResolvedValue(envelope({ created: 1, items: [3] }))
    await createSelfAssignments({ year: 2025, term: 2, deadline: null })
    const [, body] = http.post.mock.calls[0]
    expect((body as { deadline: unknown }).deadline).toBeNull()
  })

  it('详情 / 修改 / 撤销都走本人自服务路径', async () => {
    http.get.mockResolvedValue(envelope({ assignment_id: 5 }))
    http.put.mockResolvedValue(envelope({ assignment_id: 5 }))
    http.post.mockResolvedValue(envelope({ assignment_id: 5, status: 'cancelled' }))

    await getSelfAssignmentDetail(5)
    expect(http.get.mock.calls[0][0]).toBe('/maintenance/self/assignments/5')

    await updateSelfAssignment(5, { deadline: '2026-01-20', remark: null })
    const putUrl = http.put.mock.calls[0][0]
    expect(putUrl).toBe('/maintenance/self/assignments/5')

    await cancelSelfAssignment(5, '重复配置')
    expect(http.post.mock.calls[0][0]).toBe('/maintenance/self/assignments/5/cancel')
    expect(http.post.mock.calls[0][1]).toEqual({ reason: '重复配置' })
  })
})

describe('维护档案配置列表（角色过滤）', () => {
  it('学院端「全部」必须显式传 role_code=DEPARTMENT_ADMIN', async () => {
    http.get.mockResolvedValue(envelope({ items: [], total: 0 }))
    await listAssignments({ role_code: 'DEPARTMENT_ADMIN' })
    const [url, config] = http.get.mock.calls[0]
    expect(url).toBe('/maintenance/assignments')
    expect((config as { params: { role_code: string } }).params.role_code).toBe('DEPARTMENT_ADMIN')
  })

  it('选择具体人员时传 user_id', async () => {
    http.get.mockResolvedValue(envelope({ items: [], total: 0 }))
    await listAssignments({ user_id: 31 })
    const [, config] = http.get.mock.calls[0]
    const params = (config as { params: Record<string, unknown> }).params
    expect(params.user_id).toBe(31)
    expect(params.role_code).toBeUndefined()
  })
})
