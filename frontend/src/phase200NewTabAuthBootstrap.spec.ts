/**
 * Phase 200 §2B：**新标签页必须先恢复会话，再让路由跑首次导航**。
 *
 * 现象：从列表点「下载 / 预览」开新标签页 → 直接被踢到 `/login?redirect=...`。
 * 根因在 `main.ts` 的启动顺序：`app.use(router)` 写在顶层，它会**立刻**触发首次
 * 导航；而 `authStore.bootstrap()`（用 Refresh Cookie 换 Access Token）在之后才跑，
 * 于是 `beforeEach` 读到的是「内存里没有令牌」⇒ 判未登录 ⇒ 跳登录页。
 *
 * 另一半是「登录页不自动恢复旧会话」这条既有约定**不能因为改了顺序而回退**：
 * 用户明确退出后，新开的标签页不许拿 Refresh Cookie 把人悄悄登回来 ——
 * 靠 `api/authSession.ts` 里持久化的 `explicitly-ended` 标记挡住。
 */

import { readFileSync } from 'node:fs'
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

import {
  __resetAuthSessionForTest,
  endSession,
  endSessionEverywhere,
  isExplicitlyEnded,
  markSessionActive,
} from '@/api/authSession'
import { useAuthStore } from '@/stores/auth'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const ME_RESULT = {
  id: 1,
  username: 'teacher01',
  real_name: '张三',
  college_id: 2,
  department_id: 3,
  roles: ['TEACHER'],
  permissions: ['archive:view'],
  data_scope: 'SELF' as const,
  is_super: false,
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  sessionStorage.clear()
  localStorage.clear()
  __resetAuthSessionForTest()
})

// ------------------------------------------------------------ ① 启动顺序

describe('Phase 200 §2B §1 启动顺序：恢复会话 → 装路由 → 挂载', () => {
  const main = source('./main.ts')

  it('`app.use(router)` 不再写在顶层（否则首次导航早于会话恢复）', () => {
    const topLevel = main.slice(0, main.indexOf('async function bootstrapAndMount'))
    expect(topLevel).not.toContain('app.use(router)')
  })

  it('bootstrap 在装路由之前，isReady 在挂载之前', () => {
    const bootstrapAt = main.indexOf('await authStore.bootstrap()')
    const useRouterAt = main.indexOf('app.use(router)')
    const readyAt = main.indexOf('await router.isReady()')
    const mountAt = main.indexOf("app.mount('#app')")
    expect(bootstrapAt).toBeGreaterThan(-1)
    expect(useRouterAt).toBeGreaterThan(bootstrapAt)
    expect(readyAt).toBeGreaterThan(useRouterAt)
    expect(mountAt).toBeGreaterThan(readyAt)
  })

  it('登录路由仍然**不**做自动恢复（只清本页会话）', () => {
    const fn = main.slice(
      main.indexOf('async function bootstrapAndMount'),
      main.indexOf("app.mount('#app')"),
    )
    expect(fn).toContain('if (onLoginRoute)')
    expect(fn).toContain('authStore.reset()')
    // 登录分支里不许出现 bootstrap
    const loginBranch = fn.slice(fn.indexOf('if (onLoginRoute)'), fn.indexOf('} else {'))
    expect(loginBranch).not.toContain('bootstrap()')
  })

  it('`installAuthSession` / 401 兜底仍在新标签页里就绪（回归）', () => {
    expect(main).toContain('installAuthSession(')
    expect(main).toContain('onUnauthorized(')
  })
})

// -------------------------------------------------- ② explicitly-ended 标记

describe('Phase 200 §2B §2 明确退出后不自动恢复', () => {
  it('主动退出 → 落持久标记', () => {
    expect(isExplicitlyEnded()).toBe(false)
    endSessionEverywhere()
    expect(isExplicitlyEnded()).toBe(true)
  })

  it('标记落在 localStorage（新标签页能读到，不是内存态）', () => {
    endSessionEverywhere()
    expect(localStorage.getItem('tams.auth.ended')).not.toBeNull()
  })

  it('重新登录（写入活令牌）→ 标记被清掉', () => {
    endSessionEverywhere()
    markSessionActive()
    expect(isExplicitlyEnded()).toBe(false)
    expect(localStorage.getItem('tams.auth.ended')).toBeNull()
  })

  it('新标签页 bootstrap：有标记就不碰 /auth/refresh', async () => {
    endSessionEverywhere()
    mocks.refreshToken.mockResolvedValue({ access_token: 'at', expires_in: 1800 })

    const store = useAuthStore()
    await store.bootstrap()

    expect(mocks.refreshToken).not.toHaveBeenCalled()
    expect(mocks.fetchMe).not.toHaveBeenCalled()
    expect(store.isAuthenticated).toBe(false)
  })

  it('没有标记时 bootstrap 正常恢复（本轮的正面路径）', async () => {
    mocks.refreshToken.mockResolvedValue({ access_token: 'at', expires_in: 1800 })
    mocks.fetchMe.mockResolvedValue(ME_RESULT)

    const store = useAuthStore()
    await store.bootstrap()

    expect(mocks.refreshToken).toHaveBeenCalledOnce()
    expect(store.isAuthenticated).toBe(true)
    expect(store.profile.realName).toBe('张三')
  })

  it('被动失效（expired）不落标记 —— 换账号时不挡路', () => {
    // 401 兜底走的是 `endSession('expired')`：Cookie 本来就死了，不需要这层闸门
    endSession('expired')
    expect(isExplicitlyEnded()).toBe(false)
  })
})
