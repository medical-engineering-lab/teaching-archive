/**
 * Phase 51：学院项目下发表单（截止默认提示 + 教研室主任负责选项）与改派 API 契约。
 *
 * 覆盖验收点 3 / 4（主任选项存在与默认不勾选）、截止日期**非必填**（不阻止空值提交）、
 * 改派接口两模式载荷（验收点 9 / 10 / 11 的载荷侧）。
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

import { createProject, reassignProject } from '@/api/maintenance'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  http.get.mockReset()
  http.post.mockReset()
  http.put.mockReset()
})

describe('Phase 51 项目下发载荷', () => {
  it('截止日期可留空：deadline 传 null（后端按学年配置自动写入）', async () => {
    http.post.mockResolvedValue(envelope({ archive_id: 1 }))

    await createProject({
      title: '教学质量项目',
      year: 2025,
      term: 1,
      category_id: 7,
      department_ids: [20],
      deadline: null,
      use_director: false,
    })

    const [url, body] = http.post.mock.calls[0]
    expect(url).toBe('/maintenance/projects')
    expect((body as { deadline: unknown }).deadline).toBeNull()
    expect((body as { use_director: unknown }).use_director).toBe(false)
  })

  it('手工截止优先：deadline 原样传出', async () => {
    http.post.mockResolvedValue(envelope({ archive_id: 2 }))

    await createProject({
      title: 'x',
      year: 2025,
      category_id: 7,
      department_ids: [20],
      deadline: '2026-03-01',
    })

    expect((http.post.mock.calls[0][1] as { deadline: string }).deadline).toBe('2026-03-01')
  })

  it('勾选主任负责：use_director=true，多教研室逐室返回 archives', async () => {
    http.post.mockResolvedValue(
      envelope({
        count: 2,
        archive_id: 11,
        archives: [
          { archive_id: 11, department_id: 20, owner_user_id: 31 },
          { archive_id: 12, department_id: 21, owner_user_id: 32 },
        ],
      }),
    )

    const created = await createProject({
      title: 'x',
      year: 2025,
      category_id: 7,
      department_ids: [20, 21],
      use_director: true,
    })

    expect((http.post.mock.calls[0][1] as { use_director: unknown }).use_director).toBe(true)
    expect(created.archives).toHaveLength(2)
    expect(created.archives?.map((a) => a.owner_user_id)).toEqual([31, 32])
  })
})

describe('Phase 51 改派载荷（两模式显式区分）', () => {
  it('重新指派 reset：不保留进度', async () => {
    http.post.mockResolvedValue(envelope({ mode: 'reset' }))

    await reassignProject(11, { user_id: 9, mode: 'reset', reason: '调岗' })

    const [url, body] = http.post.mock.calls[0]
    expect(url).toBe('/maintenance/projects/11/reassign')
    expect(body).toMatchObject({ user_id: 9, mode: 'reset', reason: '调岗' })
  })

  it('保留改派 keep_progress：进度带走', async () => {
    http.post.mockResolvedValue(envelope({ mode: 'keep_progress' }))

    await reassignProject(11, { user_id: 9, mode: 'keep_progress' })

    expect(http.post.mock.calls[0][1]).toMatchObject({ user_id: 9, mode: 'keep_progress' })
  })
})
