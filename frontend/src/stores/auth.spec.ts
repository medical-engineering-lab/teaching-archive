import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  login: vi.fn(),
  refreshToken: vi.fn(),
  logout: vi.fn(),
  fetchMe: vi.fn(),
  changePassword: vi.fn(),
}))

vi.mock('@/api/auth', () => ({
  login: mocks.login,
  refreshToken: mocks.refreshToken,
  logout: mocks.logout,
  fetchMe: mocks.fetchMe,
  changePassword: mocks.changePassword,
}))

import { useAuthStore } from './auth'

const LOGIN_RESULT = {
  access_token: 'at',
  token_type: 'bearer',
  expires_in: 1800,
  user: { id: 1, username: 'teacher01', realName: '张三' },
  roles: ['TEACHER'],
  permissions: ['archive:view'],
  data_scope: 'SELF' as const,
}

const ME_RESULT = {
  id: 1,
  username: 'teacher01',
  real_name: '张三',
  college_id: 2,
  department_id: 3,
  roles: ['TEACHER'],
  permissions: ['archive:view', 'archive:create'],
  data_scope: 'DEPARTMENT' as const,
  is_super: false,
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  sessionStorage.clear()
})

describe('useAuthStore', () => {
  it('login 写入令牌并将后端蛇形字段映射为前端驼峰', async () => {
    mocks.login.mockResolvedValue(LOGIN_RESULT)
    mocks.fetchMe.mockResolvedValue(ME_RESULT)

    const store = useAuthStore()
    await store.login({ username: 'teacher01', password: 'secret' })

    expect(store.isAuthenticated).toBe(true)
    expect(store.profile.realName).toBe('张三')
    expect(store.profile.collegeId).toBe(2)
    expect(store.profile.departmentId).toBe(3)
    expect(store.profile.isSuper).toBe(false)
    expect(store.dataScope).toBe('DEPARTMENT')
    expect(store.permissions).toContain('archive:create')
    expect(mocks.login).toHaveBeenCalledWith({ username: 'teacher01', password: 'secret' })
  })

  it('bootstrap 无 Refresh Cookie 时保持未登录且不拉取档案', async () => {
    mocks.refreshToken.mockRejectedValue(new Error('no session'))

    const store = useAuthStore()
    await store.bootstrap()

    expect(store.isAuthenticated).toBe(false)
    expect(mocks.fetchMe).not.toHaveBeenCalled()
  })

  it('logout 先通知后端再清理本地会话', async () => {
    mocks.login.mockResolvedValue(LOGIN_RESULT)
    mocks.fetchMe.mockResolvedValue(ME_RESULT)
    mocks.logout.mockResolvedValue(undefined)

    const store = useAuthStore()
    await store.login({ username: 'teacher01', password: 'secret' })
    await store.logout()

    expect(store.isAuthenticated).toBe(false)
    expect(mocks.logout).toHaveBeenCalledOnce()
  })

  it('changePassword 成功后撤销全部本地会话', async () => {
    mocks.login.mockResolvedValue(LOGIN_RESULT)
    mocks.fetchMe.mockResolvedValue(ME_RESULT)
    mocks.changePassword.mockResolvedValue(undefined)

    const store = useAuthStore()
    await store.login({ username: 'teacher01', password: 'secret' })
    await store.changePassword('old', 'newpassword12')

    expect(store.isAuthenticated).toBe(false)
    expect(mocks.changePassword).toHaveBeenCalledWith({
      old_password: 'old',
      new_password: 'newpassword12',
    })
  })

  it('hasPermission / hasAnyPermission 基于权限集合判定', async () => {
    mocks.login.mockResolvedValue(LOGIN_RESULT)
    mocks.fetchMe.mockResolvedValue(ME_RESULT)

    const store = useAuthStore()
    await store.login({ username: 'teacher01', password: 'secret' })

    expect(store.hasPermission('archive:view')).toBe(true)
    expect(store.hasPermission('archive:delete')).toBe(false)
    expect(store.hasAnyPermission(['archive:delete', 'archive:create'])).toBe(true)
    expect(store.hasAnyPermission(['archive:delete', 'archive:purge'])).toBe(false)
  })
})
