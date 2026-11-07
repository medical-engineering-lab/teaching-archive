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

import { listRolePermissions, normalizePermissionCodes } from './admin'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
})

describe('角色权限读取契约 /roles/{id}/permissions', () => {
  it('新契约：后端返回权限码字符串数组', async () => {
    mocks.get.mockResolvedValue(envelope(['archive:view', 'archive:create', 'archive:delete']))
    const codes = await listRolePermissions(3)
    expect(mocks.get).toHaveBeenCalledWith('/roles/3/permissions')
    expect(codes).toEqual(['archive:view', 'archive:create', 'archive:delete'])
  })

  it('兼容旧契约：PermissionRead 对象数组收敛成 code（否则勾选态全丢）', async () => {
    mocks.get.mockResolvedValue(
      envelope([
        { id: 1, code: 'archive:view', name: '查看档案', module: 'archive', action: 'view' },
        { id: 2, code: 'archive:create', name: '新增档案', module: 'archive', action: 'create' },
      ]),
    )
    const codes = await listRolePermissions(3)
    expect(codes).toEqual(['archive:view', 'archive:create'])
  })

  it('脏数据不进数组：null / 空串 / 非字符串对象一律丢弃', async () => {
    mocks.get.mockResolvedValue(
      envelope(['archive:view', null, '', undefined, 42, { code: '' }, { code: 'archive:create' }]),
    )
    const codes = await listRolePermissions(3)
    expect(codes).toEqual(['archive:view', 'archive:create'])
  })

  it('响应为空对象或 null 时返回空数组（不抛）', async () => {
    mocks.get.mockResolvedValue(envelope(null))
    expect(await listRolePermissions(3)).toEqual([])
  })
})

describe('normalizePermissionCodes 纯函数', () => {
  it('非数组输入返回空数组', () => {
    expect(normalizePermissionCodes(undefined)).toEqual([])
    expect(normalizePermissionCodes('archive:view')).toEqual([])
    expect(normalizePermissionCodes({ code: 'archive:view' })).toEqual([])
  })

  it('混合输入按 code 取值并去重保留顺序', () => {
    expect(
      normalizePermissionCodes([
        'a',
        { code: 'b' },
        { code: 'b' },
        { code: '' },
        { code: null },
        null,
      ]),
    ).toEqual(['a', 'b', 'b'])
  })
})
