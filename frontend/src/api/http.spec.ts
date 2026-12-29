import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  error: vi.fn(),
}))

vi.mock('element-plus', () => ({
  ElMessage: { error: mocks.error },
}))

import http from './http'
import { AUTH_EXPIRED_MESSAGE, onUnauthorized, setTokenRefresher } from './http'
import { clearAccessToken, setAccessToken } from '@/utils/token'
import { messageForCode } from '@/utils/error-message'
import { __resetNotifyForTest } from '@/utils/notify'

/** 用自定义 adapter 拦截请求，直接返回预置响应/错误，避免真实网络。 */
type AxiosAdapter = NonNullable<typeof http.defaults.adapter>

function useAdapter(handler: (config: Record<string, unknown>) => unknown): void {
  http.defaults.adapter = (async (config: Record<string, unknown>) =>
    handler(config)) as unknown as AxiosAdapter
}

/** 构造一个 axios 形状的错误（拦截器只看 `response.status/code` 与 `config`）。 */
function axiosError(config: Record<string, unknown>, status: number, code: number) {
  const error = new Error('request failed') as Error & {
    response: { status: number; data: { code: number; message: string } }
    config: Record<string, unknown>
    isAxiosError: boolean
  }
  error.response = { status, data: { code, message: 'x' } }
  error.config = config
  error.isAxiosError = true
  return error
}

function okResponse(config: Record<string, unknown>) {
  return {
    data: { code: 0, message: 'ok', data: null },
    status: 200,
    statusText: 'OK',
    headers: {},
    config,
  }
}

function rejectWith(status: number, code: number, message = 'x') {
  return useAdapter(async (config) => {
    const error = new Error('request failed') as Error & {
      response: { status: number; data: { code: number; message: string } }
      config: Record<string, unknown>
      isAxiosError: boolean
    }
    error.response = { status, data: { code, message } }
    error.config = config
    error.isAxiosError = true
    throw error
  })
}

beforeEach(() => {
  sessionStorage.clear()
  document.cookie = 'tams_csrf=csrf-abc; Path=/'
  mocks.error.mockClear()
  __resetNotifyForTest()
  // 模块级注入：不清理会让「401 直接结束会话」的老用例被上一条用例的 refresher 影响
  setTokenRefresher(null)
  onUnauthorized(() => {})
})

describe('http 拦截器', () => {
  it('请求自动附带 Authorization 与双提交 CSRF 头', async () => {
    setAccessToken('at-123')
    let seen: Record<string, unknown> = {}
    useAdapter((config) => {
      seen = config
      return {
        data: { code: 0, message: 'ok', data: null },
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
      }
    })
    await http.post('/ping')
    expect((seen.headers as Record<string, string>).Authorization).toBe('Bearer at-123')
    expect((seen.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-abc')
    clearAccessToken()
  })

  it('401 清除 Access Token 并触发 onUnauthorized，且不重复弹错', async () => {
    setAccessToken('at-123')
    const handler = vi.fn()
    const { onUnauthorized } = await import('./http')
    onUnauthorized(handler)
    rejectWith(401, 40100)

    await expect(http.get('/auth/me')).rejects.toThrow()
    expect(handler).toHaveBeenCalledOnce()
    expect(sessionStorage.getItem('tams.access_token')).toBeNull()
    expect(mocks.error).not.toHaveBeenCalled()
  })

  it('40106（被另一终端挤下线）不再刷新、直接结束会话并给出专属提示', async () => {
    setAccessToken('at-123')
    const refresher = vi.fn(async () => 'at-new')
    setTokenRefresher(refresher)
    const handler = vi.fn()
    onUnauthorized(handler)
    rejectWith(401, 40106)

    await expect(http.get('/archives')).rejects.toThrow('该账号已在其他终端登录，请重新登录')
    expect(refresher).not.toHaveBeenCalled()
    expect(handler).toHaveBeenCalledOnce()
    expect(sessionStorage.getItem('tams.access_token')).toBeNull()
  })

  it('非 401 业务错误走 messageForCode 提示且保留令牌', async () => {
    setAccessToken('at-123')
    rejectWith(403, 40301)

    await expect(http.get('/archives')).rejects.toThrow()
    expect(mocks.error).toHaveBeenCalledWith('无权限访问该资源')
    expect(sessionStorage.getItem('tams.access_token')).toBe('at-123')
  })

  it('silent 请求失败时不弹全局提示（用于下拉候选/后台加载）', async () => {
    rejectWith(422, 0)

    await expect(http.get('/rooms', { silent: true })).rejects.toThrow()
    expect(mocks.error).not.toHaveBeenCalled()
  })

  it('P0-3：一次失败只弹一条（拦截器弹完，组件复用同文案再弹会被吞）', async () => {
    rejectWith(409, 40901)

    await expect(http.get('/archives/86/restore')).rejects.toThrow()
    const shown = mocks.error.mock.calls[0]?.[0] as string
    expect(shown).toBe('x')

    // 组件 catch 里调的是同一个去重入口（后端业务文案原样透出，不重复弹）
    const { notifyError } = await import('@/utils/notify')
    notifyError(shown)
    expect(mocks.error).toHaveBeenCalledTimes(1)
  })

  it('#2 写操作失败每次都弹（POST 连点两次都要有反馈）', async () => {
    rejectWith(409, 40901, '编号已被占用-写')

    await expect(http.post('/archives')).rejects.toThrow()
    await expect(http.post('/archives')).rejects.toThrow()
    expect(mocks.error).toHaveBeenCalledTimes(2)
  })

  it('#2 GET 加载失败仍去重（同文案只弹一次，避免后台重拉刷屏）', async () => {
    rejectWith(409, 40901, '加载失败-读')

    await expect(http.get('/archives')).rejects.toThrow()
    await expect(http.get('/archives')).rejects.toThrow()
    expect(mocks.error).toHaveBeenCalledTimes(1)
  })

  it('messageForCode 覆盖文件与权限错误码并回退 fallback', () => {
    expect(messageForCode(41009)).toBe('预览凭证已过期，请重新打开预览')
    expect(messageForCode(40910)).toBe('版本冲突，请刷新后重试')
    expect(messageForCode(40302)).toBe('无权限访问该资源')
    expect(messageForCode(99999, '自定义')).toBe('自定义')
    expect(messageForCode(99999)).toBe('请求失败')
  })

  it('Phase 92 §3：只有真 403 说「无权限」，400 / 404 透出后端原文', () => {
    const stateCopy = '该材料尚未生成可填写的表格，请刷新或联系管理员'
    // 400：本来就走 fallback（回归钉子）
    expect(messageForCode(40001, stateCopy)).toBe(stateCopy)
    // 404：此前被硬编码吞成「资源不存在或无权查看」→ 状态问题被读成权限问题
    expect(messageForCode(40400, stateCopy)).toBe(stateCopy)
    // 拿不到后端 message 时才回退通用文案
    expect(messageForCode(40400)).toBe('资源不存在或无权查看')
    expect(messageForCode(40400, '   ')).toBe('资源不存在或无权查看')
    // 真 403 三码仍然收口成同一句（不放宽）
    expect(messageForCode(40300, '无权编辑该档案')).toBe('无权限访问该资源')
    expect(messageForCode(40301, '无权限修改该材料')).toBe('无权限访问该资源')
  })
})

/**
 * Phase 184：令牌续期（`docs/phase184-auth-session-renewal.md`）。
 *
 * 这里改的是**行为契约**，不是实现细节：
 * ```text
 * 过期前主动续期 → 401 后单飞刷新 + 重放一次 → 仍失败才结束会话（中文提示）
 * 认证端点不参与上述流程（否则恢复流程会自己打断自己）
 * ```
 * `tokenRefresher` 在测试里是**假的**：真正的「谁去刷新、怎么跨标签串行」在
 * `api/authSession.spec.ts` 里测，本文件只关心拦截器的调度。
 */
describe('http 拦截器 · Phase 184 续期', () => {
  it('临近过期时请求前主动续期，并用新令牌发请求', async () => {
    // expires_in=30s → 扣掉 60s 提前量后已进入刷新窗口
    setAccessToken('at-old', 30)
    const refresher = vi.fn(async () => {
      setAccessToken('at-new', 1800)
      return 'at-new'
    })
    setTokenRefresher(refresher)

    let authorization = ''
    useAdapter((config) => {
      authorization = (config.headers as Record<string, string>).Authorization
      return okResponse(config)
    })

    await http.get('/archives')

    expect(refresher).toHaveBeenCalledWith({ force: false })
    expect(authorization).toBe('Bearer at-new')
  })

  it('401 后刷新一次并重放原请求（重放时带的是新令牌）', async () => {
    setAccessToken('at-old', 1800)
    const refresher = vi.fn(async () => {
      setAccessToken('at-new', 1800)
      return 'at-new'
    })
    setTokenRefresher(refresher)

    const seen: string[] = []
    http.defaults.adapter = (async (config: Record<string, unknown>) => {
      seen.push((config.headers as Record<string, string>).Authorization)
      if (seen.length === 1) throw axiosError(config, 401, 40100)
      return okResponse(config)
    }) as unknown as AxiosAdapter

    const response = await http.get('/archives')

    expect(response.status).toBe(200)
    expect(seen).toEqual(['Bearer at-old', 'Bearer at-new'])
    expect(refresher).toHaveBeenCalledOnce()
    expect(refresher).toHaveBeenCalledWith({ force: true })
  })

  it('重放后仍 401 → 不再重试，结束会话并给中文提示', async () => {
    setAccessToken('at-old', 1800)
    const refresher = vi.fn(async () => 'at-new')
    setTokenRefresher(refresher)
    const handler = vi.fn()
    onUnauthorized(handler)

    let calls = 0
    http.defaults.adapter = (async (config: Record<string, unknown>) => {
      calls += 1
      throw axiosError(config, 401, 40100)
    }) as unknown as AxiosAdapter

    await expect(http.get('/archives')).rejects.toThrow(AUTH_EXPIRED_MESSAGE)
    // 原请求 + 一次重放 = 2；刷新只做一次（否则 401 会打成死循环）
    expect(calls).toBe(2)
    expect(refresher).toHaveBeenCalledOnce()
    expect(handler).toHaveBeenCalledOnce()
    expect(sessionStorage.getItem('tams.access_token')).toBeNull()
  })

  it('认证端点的 401 既不续期也不跳登录（交给登录页 / 会话协调器）', async () => {
    const refresher = vi.fn(async () => 'at-new')
    setTokenRefresher(refresher)
    const handler = vi.fn()
    onUnauthorized(handler)
    rejectWith(401, 40100)

    await expect(http.post('/auth/refresh')).rejects.toThrow()
    await expect(http.post('/auth/login')).rejects.toThrow()

    expect(refresher).not.toHaveBeenCalled()
    expect(handler).not.toHaveBeenCalled()
  })

  it('主动续期失败不阻塞请求：继续用旧令牌发出，交给 401 分支收口', async () => {
    setAccessToken('at-old', 30)
    setTokenRefresher(vi.fn(async () => null))

    let authorization = ''
    useAdapter((config) => {
      authorization = (config.headers as Record<string, string>).Authorization
      return okResponse(config)
    })

    await http.get('/archives')

    expect(authorization).toBe('Bearer at-old')
  })
})
