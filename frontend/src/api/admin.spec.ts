import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  del: vi.fn(),
}))

vi.mock('./http', () => ({
  default: {
    get: mocks.get,
    post: mocks.post,
    put: mocks.put,
    patch: mocks.patch,
    delete: mocks.del,
  },
}))

import {
  importUsers,
  assignTaskItems,
  recalculateTask,
  updateSystemConfig,
  setCategoryStatus,
  moveCategory,
  replaceResponsibles,
  createUser,
  submitTaskItem,
  reviewTaskItem,
  createCategory,
} from './admin'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.put.mockReset()
  mocks.patch.mockReset()
  mocks.del.mockReset()
})

describe('admin API 契约', () => {
  it('导入人员：multipart + dry_run 查询参数', async () => {
    mocks.post.mockResolvedValue(envelope({ total: 3, valid: 2, created: 0, dry_run: true, errors: [] }))
    const file = new File(['x'], 'users.xlsx')
    const result = await importUsers(file, 'Tams@2026init', true)
    const [url, body, config] = mocks.post.mock.calls[0]
    expect(url).toBe('/users/import')
    expect((body as FormData).get('default_password')).toBe('Tams@2026init')
    expect(config.params).toEqual({ dry_run: true })
    expect(result.dry_run).toBe(true)
  })

  it('改派任务项：assignments 结构与模式透传', async () => {
    mocks.post.mockResolvedValue(envelope({ updated: 2 }))
    await assignTaskItems({
      year: 2026,
      assignments: [{ item_ids: [1, 2], responsible_user_id: 9 }],
      mode: 'replace',
    })
    expect(mocks.post).toHaveBeenCalledWith('/archive-task-items/assign', {
      year: 2026,
      assignments: [{ item_ids: [1, 2], responsible_user_id: 9 }],
      mode: 'replace',
    })
  })

  it('重算任务命中固定端点', async () => {
    mocks.post.mockResolvedValue(envelope({ recalculated: true }))
    await recalculateTask(5)
    expect(mocks.post).toHaveBeenCalledWith('/archive-tasks/5/recalculate')
  })

  it('系统配置更新只提交 value', async () => {
    mocks.put.mockResolvedValue(envelope({ config_key: 'upload.max_file_size', value: 50 }))
    await updateSystemConfig('upload.max_file_size', 50)
    expect(mocks.put).toHaveBeenCalledWith('/system/configs/upload.max_file_size', { value: 50 })
  })

  it('栏目启停与移动的负载', async () => {
    mocks.patch.mockResolvedValue(envelope({ id: 3 }))
    await setCategoryStatus(3, 0)
    expect(mocks.patch).toHaveBeenCalledWith('/archive-categories/3/status', { status: 0 })

    await moveCategory(3, null)
    expect(mocks.patch).toHaveBeenCalledWith('/archive-categories/3/move', { parent_id: null })
  })

  it('替换栏目负责人：字段名必须是 responsibles（传 items 会清空负责人）', async () => {
    mocks.put.mockResolvedValue(envelope([]))
    await replaceResponsibles(7, [{ user_id: 3, is_primary: true }])
    expect(mocks.put).toHaveBeenCalledWith('/archive-categories/7/responsibles', {
      responsibles: [{ user_id: 3, is_primary: true }],
    })
  })

  it('新增人员：必须提交后端必填的 employee_no 与 password', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 1 }))
    await createUser({
      username: 'u1',
      employee_no: 'E001',
      real_name: '张三',
      password: 'Tams@2026init',
    })
    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/users')
    expect(body).toMatchObject({
      username: 'u1',
      employee_no: 'E001',
      real_name: '张三',
      password: 'Tams@2026init',
    })
  })

  it('提交任务项：命中 submit 端点且不带 body', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 3, status: 'submitted' }))
    const result = await submitTaskItem(3)
    expect(mocks.post).toHaveBeenCalledWith('/archive-task-items/3/submit')
    expect(result.status).toBe('submitted')
  })

  it('审核任务项：action 与退回原因透传（reject 必须带原因）', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 3, status: 'completed' }))
    await reviewTaskItem(3, 'approve')
    expect(mocks.post).toHaveBeenCalledWith('/archive-task-items/3/review', {
      action: 'approve',
      reject_reason: null,
    })

    await reviewTaskItem(3, 'reject', '附件不是最终版本')
    expect(mocks.post).toHaveBeenLastCalledWith('/archive-task-items/3/review', {
      action: 'reject',
      reject_reason: '附件不是最终版本',
    })
  })

  it('新增栏目：填报周期透传（后端 FormFrequency 枚举）', async () => {
    mocks.post.mockResolvedValue(envelope({ id: 1 }))
    await createCategory({ name: '教师任课情况', code: 'T18-1', form_frequency: 'semester' })
    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/archive-categories')
    expect(body).toMatchObject({ code: 'T18-1', form_frequency: 'semester' })
  })
})
