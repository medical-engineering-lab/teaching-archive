/**
 * Phase 184：认证续期协调器（`docs/phase184-auth-session-renewal.md`）。
 *
 * 覆盖方案里「机制」一节的五条硬约定：
 * ```text
 * 1. 保存过期时刻       → utils/token.spec.ts（本文件只用到）
 * 2. 页面内单飞          → 并发两次只打一次 /auth/refresh
 * 3. 请求前主动续期      → ensureFreshAccessToken({force:false})
 * 4. 401 后强制续期      → ensureFreshAccessToken({force:true})
 * 5. 跨标签同步          → token-refreshed / session-ended / logout 三种消息
 * ```
 *
 * `BroadcastChannel` 在 jsdom 里不一定存在，且真的建频道会跨用例串消息，
 * 所以这里用假频道：既能断言「广播了什么」，也能断言「收广播时不再请求后端」。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  refresh: vi.fn(),
}))

vi.mock('@/api/auth', () => ({
  refreshToken: mocks.refresh,
}))

import {
  __applyAuthMessageForTest,
  __resetAuthSessionForTest,
  endSession,
  endSessionEverywhere,
  ensureFreshAccessToken,
  installAuthSession,
  isSessionEnded,
  markSessionActive,
  refreshAccessTokenSingleFlight,
  type AuthMessage,
} from './authSession'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'
import {
  clearAccessToken,
  getAccessToken,
  getAccessTokenExpiresAt,
  setAccessToken,
} from '@/utils/token'

/** 假频道：记录 postMessage，供断言「广播了什么」。 */
class FakeChannel {
  static instances: FakeChannel[] = []
  posted: AuthMessage[] = []
  onmessage: ((event: MessageEvent<AuthMessage>) => void) | null = null

  constructor(public name: string) {
    FakeChannel.instances.push(this)
  }

  postMessage(message: AuthMessage): void {
    this.posted.push(message)
  }

  close(): void {
    /* 无需清理 */
  }
}

const REFRESH_RESULT = { access_token: 'at-new', token_type: 'bearer', expires_in: 1800 }

function installFakeChannel(): void {
  FakeChannel.instances = []
  vi.stubGlobal('BroadcastChannel', FakeChannel)
}

beforeEach(() => {
  sessionStorage.clear()
  localStorage.clear()
  vi.clearAllMocks()
  __resetAuthSessionForTest()
  installFakeChannel()
  mocks.refresh.mockResolvedValue(REFRESH_RESULT)
})

describe('Phase 184 单飞刷新', () => {
  it('并发两次只发一次 /auth/refresh，两个调用方拿到同一张令牌', async () => {
    const [first, second] = await Promise.all([
      refreshAccessTokenSingleFlight(),
      refreshAccessTokenSingleFlight(),
    ])

    expect(mocks.refresh).toHaveBeenCalledOnce()
    expect(first).toBe('at-new')
    expect(second).toBe('at-new')
    expect(getAccessToken()).toBe('at-new')
  })

  it('刷新成功同时写下过期时刻（已扣 60s 提前量）', async () => {
    const before = Date.now()
    await refreshAccessTokenSingleFlight()
    const expiresAt = getAccessTokenExpiresAt()

    expect(expiresAt).not.toBeNull()
    // 1800s - 60s = 1740s
    expect(expiresAt! - before).toBeGreaterThanOrEqual(1_739_000)
    expect(expiresAt! - before).toBeLessThanOrEqual(1_741_000)
  })

  it('刷新失败返回 null（不抛），且不留下卡死状态', async () => {
    mocks.refresh.mockRejectedValueOnce(new Error('401'))

    await expect(refreshAccessTokenSingleFlight()).resolves.toBeNull()
    // 下一次仍能正常发起
    mocks.refresh.mockResolvedValueOnce(REFRESH_RESULT)
    await expect(refreshAccessTokenSingleFlight()).resolves.toBe('at-new')
    expect(mocks.refresh).toHaveBeenCalledTimes(2)
  })

  it('刷新返回 40106（被另一终端挤下线）→ 会话以 replaced 原因结束', async () => {
    const onSessionEnded = vi.fn()
    installAuthSession({ onSessionEnded })
    mocks.refresh.mockRejectedValueOnce({ response: { data: { code: 40106 } } })

    await expect(refreshAccessTokenSingleFlight()).resolves.toBeNull()
    expect(onSessionEnded).toHaveBeenCalledWith('replaced')
  })

  it('刷新成功广播 token-refreshed 给其他标签页', async () => {
    installAuthSession({})
    await refreshAccessTokenSingleFlight()

    expect(FakeChannel.instances[0]?.posted).toEqual([
      { type: 'token-refreshed', token: 'at-new', expiresIn: 1800 },
    ])
  })
})

describe('Phase 184 取可用令牌', () => {
  it('未进入过期窗口时不刷新，直接用现有令牌', async () => {
    setAccessToken('at-fresh', 1800)

    await expect(ensureFreshAccessToken()).resolves.toBe('at-fresh')
    expect(mocks.refresh).not.toHaveBeenCalled()
  })

  it('进入过期窗口（含 60s 提前量）时主动刷新', async () => {
    // expires_in=30s → 扣掉 60s 提前量后等于「已经过期」
    setAccessToken('at-old', 30)

    await expect(ensureFreshAccessToken()).resolves.toBe('at-new')
    expect(mocks.refresh).toHaveBeenCalledOnce()
  })

  it('force=true 时即使没过期也刷一次（令牌可能已被后端撤销）', async () => {
    setAccessToken('at-fresh', 1800)

    await expect(ensureFreshAccessToken({ force: true })).resolves.toBe('at-new')
    expect(mocks.refresh).toHaveBeenCalledOnce()
  })

  it('没有令牌且未要求强制时返回 null，不打无意义的 /auth/refresh', async () => {
    clearAccessToken()

    await expect(ensureFreshAccessToken()).resolves.toBeNull()
    expect(mocks.refresh).not.toHaveBeenCalled()
  })
})

describe('Phase 184 跨标签页同步', () => {
  it('收到 token-refreshed 只落令牌，不再请求后端', async () => {
    const onTokenRefreshed = vi.fn()
    installAuthSession({ onTokenRefreshed })

    __applyAuthMessageForTest({ type: 'token-refreshed', token: 'at-other', expiresIn: 1800 })

    expect(getAccessToken()).toBe('at-other')
    expect(onTokenRefreshed).toHaveBeenCalledWith('at-other', 1800)
    expect(mocks.refresh).not.toHaveBeenCalled()
  })

  it('收到 session-ended 清令牌、派发同页事件并回调（reason=expired）', async () => {
    const onSessionEnded = vi.fn()
    const seen: string[] = []
    const listener = (event: Event) => {
      seen.push((event as CustomEvent<{ reason: string }>).detail.reason)
    }
    window.addEventListener(SESSION_ENDED_EVENT, listener)
    installAuthSession({ onSessionEnded })
    setAccessToken('at-old', 1800)

    __applyAuthMessageForTest({ type: 'session-ended' })

    expect(getAccessToken()).toBe('')
    expect(isSessionEnded()).toBe(true)
    expect(onSessionEnded).toHaveBeenCalledWith('expired')
    expect(seen).toEqual(['expired'])
    window.removeEventListener(SESSION_ENDED_EVENT, listener)
  })

  it('收到 logout 也清本地会话，但 reason 标成 logout（不提示「登录失效」）', () => {
    const onSessionEnded = vi.fn()
    installAuthSession({ onSessionEnded })

    __applyAuthMessageForTest({ type: 'logout' })

    expect(onSessionEnded).toHaveBeenCalledWith('logout')
  })

  it('本页主动退出：广播 logout 并结束本页会话', () => {
    installAuthSession({})
    setAccessToken('at-old', 1800)

    endSessionEverywhere()

    expect(FakeChannel.instances[0]?.posted).toEqual([{ type: 'logout' }])
    expect(getAccessToken()).toBe('')
  })

  it('本页被动失效：广播 session-ended', () => {
    installAuthSession({})

    endSession('expired')

    expect(FakeChannel.instances[0]?.posted).toEqual([{ type: 'session-ended' }])
  })

  it('收到广播后不再回广播（否则两个标签页会乒乓）', () => {
    installAuthSession({})

    __applyAuthMessageForTest({ type: 'session-ended' })

    expect(FakeChannel.instances[0]?.posted).toEqual([])
  })

  it('重新登录（markSessionActive）可复位「会话已结束」闸门', () => {
    installAuthSession({})
    __applyAuthMessageForTest({ type: 'session-ended' })
    expect(isSessionEnded()).toBe(true)

    markSessionActive()

    expect(isSessionEnded()).toBe(false)
  })
})
