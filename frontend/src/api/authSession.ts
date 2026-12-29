/**
 * 认证会话协调（Phase 184，方案见 `docs/phase184-auth-session-renewal.md`）。
 *
 * 背景：Access Token 只有 30 分钟，到期后前端原本「401 → 清令牌 → 回登录页」，
 * 多标签页还会各自刷 Refresh Cookie（后端每次刷新都**轮换**），互相把对方挤下线。
 *
 * 这里把「一次会话怎么续」收拢成一个模块，对外只暴露四件事：
 * ```text
 * ensureFreshAccessToken()   临近过期 / 401 后取一个可用令牌（页面内单飞 + 跨标签串行）
 * refreshAccessTokenSingleFlight()  只刷一次，其余调用共用同一个 Promise
 * broadcastLogout()          用户明确退出时通知所有标签页
 * installAuthSession()       注册跨标签消息处理器（main.ts 调用一次）
 * ```
 *
 * 三条硬约定：
 * 1. **跨标签只允许一个刷新在飞**（Web Locks，缺失时降级成 localStorage 锁）——
 *    Refresh Cookie 是轮换的，两边同时刷必然有一边拿着旧 Cookie 得 401。
 * 2. **刷新成功要广播**：其他标签页直接落令牌，自己不再请求 `/auth/refresh`。
 * 3. **会话失效只广播一次**：收到广播的标签页只做本地清理，不再回广播（否则来回弹）。
 */
import { refreshToken as apiRefresh } from '@/api/auth'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'
import {
  clearAccessToken,
  getAccessToken,
  isAccessTokenExpiringSoon,
  setAccessToken,
} from '@/utils/token'

/** 跨标签广播频道名（同一浏览器同一 origin 共享）。 */
export const AUTH_CHANNEL_NAME = 'tams-auth'
/** 跨标签刷新锁名（Web Locks API）。 */
export const AUTH_REFRESH_LOCK = 'tams:auth:refresh'
/**
 * 会话失效的同页 DOM 事件名 —— 实时通道与通知轮询监听它，避免互相 import。
 *
 * 定义在 `utils/sessionEvents.ts`（零依赖），这里转出去让调用方仍可只 import 本模块。
 */
export { SESSION_ENDED_EVENT }

/** localStorage 降级锁：key、持锁 TTL、最长等待。 */
const LOCAL_LOCK_KEY = 'tams.auth.refresh.lock'
const LOCAL_LOCK_TTL_MS = 15_000
const LOCAL_LOCK_WAIT_MS = 12_000

/**
 * Phase 200 §2B：**「用户已明确结束会话」的持久标记**。
 *
 * 只放内存（原来的 `sessionEnded`）挡不住新标签页 —— 新开的标签页是一份全新的模块
 * 状态，`bootstrap()` 会拿共享的 Refresh Cookie 把人**悄悄登回来**。用户明确退出后
 * 又新开一页，期望的是登录页，不是「上一个账号又自己回来了」。
 *
 * 因此这个标记要落 `localStorage`（跨标签、跨重启都还在），只在**重新登录**
 * （`markSessionActive()`，即写入活令牌）时清除。
 */
const ENDED_KEY = 'tams.auth.ended'

export type SessionEndReason = 'expired' | 'logout' | 'replaced'

/** 标签页之间传递的消息（只传令牌与类型，不传用户信息）。 */
export type AuthMessage =
  | { type: 'token-refreshed'; token: string; expiresIn: number }
  | { type: 'session-ended' }
  | { type: 'logout' }

export interface AuthSessionHandlers {
  /** 其他标签页刷新成功：本页落令牌并同步内存状态（**不要**再请求 /auth/refresh）。 */
  onTokenRefreshed?: (token: string, expiresIn: number) => void
  /** 会话结束（含其他标签页发起的退出）。 */
  onSessionEnded?: (reason: SessionEndReason) => void
}

interface LockManagerLike {
  request<T>(name: string, callback: () => Promise<T>): Promise<T>
}

type NavigatorWithLocks = Navigator & { locks?: LockManagerLike }

let inflight: Promise<string | null> | null = null
let channel: BroadcastChannel | null = null
let handlers: AuthSessionHandlers = {}
let sessionEnded = false

/** 落「明确结束」标记（存不下来就只退化成内存标记，不影响本页行为）。 */
function writeEndedFlag(reason: SessionEndReason): void {
  try {
    if (typeof localStorage === 'undefined') return
    localStorage.setItem(ENDED_KEY, JSON.stringify({ reason, at: Date.now() }))
  } catch {
    /* 隐私模式 / 配额满：只是少一层保护 */
  }
}

/** 清「明确结束」标记（重新登录 / 拿到活令牌时）。 */
function clearEndedFlag(): void {
  try {
    if (typeof localStorage === 'undefined') return
    localStorage.removeItem(ENDED_KEY)
  } catch {
    /* 同上 */
  }
}

/**
 * 本浏览器是否被用户**明确结束**过会话。
 *
 * `bootstrap()` 先问这一句 —— 为真就**不拿 Refresh Cookie 自动恢复**，
 * 老老实实停在未登录态等用户重新登录。
 */
export function isExplicitlyEnded(): boolean {
  try {
    if (typeof localStorage === 'undefined') return false
    return localStorage.getItem(ENDED_KEY) !== null
  } catch {
    return false
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/**
 * 广播一条消息。
 *
 * **只在频道已建立时发**（频道由 `installAuthSession()` 在应用启动时建好）：
 * 这样单元测试里不会凭空创建一个 `BroadcastChannel` 把进程挂住，
 * 也不会出现「还没装好就开始广播」的半初始化状态。
 */
function postMessage(message: AuthMessage): void {
  if (!channel) return
  try {
    channel.postMessage(message)
  } catch {
    /* 序列化失败 / 频道已关闭：广播是增强，不是必需 */
  }
}

/** 懒建频道：模块加载阶段不碰 BroadcastChannel（测试环境可能没有）。 */
function ensureChannel(): BroadcastChannel | null {
  if (channel) return channel
  if (typeof BroadcastChannel === 'undefined') return null
  try {
    channel = new BroadcastChannel(AUTH_CHANNEL_NAME)
    channel.onmessage = (event: MessageEvent<AuthMessage>) => {
      const data = event.data
      if (!data || typeof data !== 'object' || typeof data.type !== 'string') return
      applyIncoming(data)
    }
  } catch {
    channel = null
  }
  return channel
}

/** 处理来自**其他标签页**的消息（本页广播出去的消息不会回环到这里）。 */
function applyIncoming(message: AuthMessage): void {
  if (message.type === 'token-refreshed') {
    if (!message.token) return
    setAccessToken(message.token, message.expiresIn)
    sessionEnded = false
    handlers.onTokenRefreshed?.(message.token, message.expiresIn)
    return
  }
  // session-ended / logout：本页只做本地清理，绝不回广播（否则两个标签页会乒乓）
  endSessionLocal(message.type === 'logout' ? 'logout' : 'expired')
}

function endSessionLocal(reason: SessionEndReason): void {
  const alreadyEnded = sessionEnded
  sessionEnded = true
  clearAccessToken()
  // Phase 200 §2B：**主动退出**要落持久标记 —— 新标签页不得替用户把人登回来。
  // 被动失效（`expired`）不落：Refresh Cookie 本来就死了，恢复必然失败，
  // 硬记下来只会在换账号时挡路。
  if (reason === 'logout') writeEndedFlag(reason)
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(SESSION_ENDED_EVENT, { detail: { reason } }))
  }
  if (!alreadyEnded) handlers.onSessionEnded?.(reason)
}

/** 注册跨标签消息处理（`main.ts` 启动时调一次；重复注册以最后一次为准）。 */
export function installAuthSession(next: AuthSessionHandlers): void {
  handlers = { ...next }
  ensureChannel()
}

/** 登录成功 / 收到新令牌后调用：把「会话已结束」的闸门复位，并清掉持久标记。 */
export function markSessionActive(): void {
  sessionEnded = false
  clearEndedFlag()
}

export function isSessionEnded(): boolean {
  return sessionEnded
}

/**
 * 页面内单飞：并发的多个请求只产生一次 `/auth/refresh`。
 *
 * 失败返回 `null`（**不抛**）：调用方（请求拦截器 / 响应拦截器）只需要知道
 * 「有没有拿到新令牌」，抛异常会让每个调用点都写一遍 try/catch。
 */
export function refreshAccessTokenSingleFlight(): Promise<string | null> {
  if (inflight) return inflight
  inflight = (async (): Promise<string | null> => {
    try {
      const result = await apiRefresh()
      setAccessToken(result.access_token, result.expires_in)
      sessionEnded = false
      postMessage({
        type: 'token-refreshed',
        token: result.access_token,
        expiresIn: result.expires_in,
      })
      return result.access_token
    } catch (err) {
      // 40106：账号已在另一终端登录，旧 Refresh 已被撤销 —— 这是明确原因，
      // 不能和普通 Cookie 过期混成一句「登录状态已失效」。
      const code = (err as { response?: { data?: { code?: number } } })?.response?.data?.code
      if (code === 40106) endSession('replaced')
      return null
    } finally {
      inflight = null
    }
  })()
  return inflight
}

/**
 * 取一个可用令牌。
 *
 * - `force=false`（请求前主动续期）：只在「即将过期」时才刷；未进入窗口直接返回现有令牌。
 * - `force=true`（401 之后）：即使没过期也刷一次（令牌可能被服务端提前撤销）。
 *
 * 拿到跨标签锁后会**再看一眼令牌**：若别的标签页刚刷完，直接用它的结果，不重复请求。
 */
export async function ensureFreshAccessToken(
  options: { force?: boolean } = {},
): Promise<string | null> {
  const force = options.force === true
  if (!force && !isAccessTokenExpiringSoon()) {
    return getAccessToken() || null
  }
  const seen = getAccessToken()
  return withRefreshLock(async () => {
    const current = getAccessToken()
    // 等锁期间别的标签页已经刷新过：令牌变了且不再临近过期 → 直接用
    if (current && current !== seen && !isAccessTokenExpiringSoon()) return current
    if (!force && current && !isAccessTokenExpiringSoon()) return current
    return refreshAccessTokenSingleFlight()
  })
}

/** 用户明确退出：广播给所有标签页，并结束本页会话。 */
export function endSessionEverywhere(): void {
  postMessage({ type: 'logout' })
  endSessionLocal('logout')
}

/** 会话被动失效（Refresh Cookie 也过期 / 被撤销）：广播 + 结束本页会话。 */
export function endSession(reason: SessionEndReason = 'expired'): void {
  postMessage({ type: reason === 'logout' ? 'logout' : 'session-ended' })
  endSessionLocal(reason)
}

/** 跨标签刷新锁：优先 Web Locks，缺失时退到 localStorage 租约锁。 */
async function withRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  const locks = (typeof navigator === 'undefined'
    ? undefined
    : (navigator as NavigatorWithLocks).locks)
  if (locks && typeof locks.request === 'function') {
    return locks.request(AUTH_REFRESH_LOCK, task)
  }
  return withLocalStorageLock(task)
}

/**
 * localStorage 租约锁（Web Locks 不可用时的降级）。
 *
 * 约定：锁值 = `{ owner, expiresAt }`；持锁方崩溃没释放时，`expiresAt` 到点即被抢占。
 * 等锁超时（`LOCAL_LOCK_WAIT_MS`）后**放行本次刷新** —— 宁可多刷一次，
 * 也不能让「锁没抢到」变成「页面永远拿不到新令牌」。
 */
async function withLocalStorageLock<T>(task: () => Promise<T>): Promise<T> {
  if (typeof localStorage === 'undefined') return task()
  const owner = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  const deadline = Date.now() + LOCAL_LOCK_WAIT_MS
  let held = false
  while (Date.now() < deadline) {
    let raw: string | null = null
    try {
      raw = localStorage.getItem(LOCAL_LOCK_KEY)
    } catch {
      return task()
    }
    if (!raw) {
      held = tryHoldLocalLock(owner)
    } else {
      const current = parseLock(raw)
      // 租约过期 = 上一个持锁页已崩：直接抢占，避免锁永久卡死
      if (current === null || current.expiresAt <= Date.now()) held = tryHoldLocalLock(owner)
    }
    if (held) break
    await sleep(60 + Math.floor(Math.random() * 60))
  }
  if (!held) return task()
  try {
    return await task()
  } finally {
    try {
      const raw = localStorage.getItem(LOCAL_LOCK_KEY)
      const current = raw ? parseLock(raw) : null
      if (current && current.owner === owner) localStorage.removeItem(LOCAL_LOCK_KEY)
    } catch {
      /* 释放失败交给租约过期 */
    }
  }
}

function tryHoldLocalLock(owner: string): boolean {
  try {
    localStorage.setItem(
      LOCAL_LOCK_KEY,
      JSON.stringify({ owner, expiresAt: Date.now() + LOCAL_LOCK_TTL_MS }),
    )
    const raw = localStorage.getItem(LOCAL_LOCK_KEY)
    const current = raw ? parseLock(raw) : null
    // 写入后回读：两个标签页同时写时，只有一个能读到自己的 owner
    return current !== null && current.owner === owner
  } catch {
    return false
  }
}

function parseLock(raw: string): { owner: string; expiresAt: number } | null {
  try {
    const parsed = JSON.parse(raw) as { owner?: unknown; expiresAt?: unknown }
    if (typeof parsed.owner !== 'string' || typeof parsed.expiresAt !== 'number') return null
    return { owner: parsed.owner, expiresAt: parsed.expiresAt }
  } catch {
    return null
  }
}

/** 仅供测试：注入「其他标签页发来的消息」。 */
export function __applyAuthMessageForTest(message: AuthMessage): void {
  applyIncoming(message)
}

/** 仅供测试：清空模块级状态（单飞 Promise、频道、处理器）。 */
export function __resetAuthSessionForTest(): void {
  inflight = null
  handlers = {}
  sessionEnded = false
  if (channel) {
    try {
      channel.close()
    } catch {
      /* 已关闭 */
    }
    channel = null
  }
  try {
    localStorage.removeItem(LOCAL_LOCK_KEY)
    localStorage.removeItem(ENDED_KEY)
  } catch {
    /* localStorage 不可用 */
  }
}
