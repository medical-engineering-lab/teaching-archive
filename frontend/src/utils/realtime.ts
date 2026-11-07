/**
 * 实时事件通道（Phase 59，方案见 `docs/phase59-realtime.md`）。
 *
 * 服务端**只推「变更信号」**，这里负责：
 * ```text
 * 取一次性票据 → 建立 SSE 长连接 → 断线指数退避重连 → 按 topic 分发给订阅者
 * ```
 * 三条硬约定：
 * 1. **只做「该刷新了」的通知**，具体数据仍由各页面调自己的 REST 接口（权限在后端）。
 * 2. **重连后补拉一次**：Redis pub/sub 不持久化，断线期间事件必然丢，
 *    所以每次连上（含重连）都会触发 `onRealtimeReady` 订阅者做一次兜底刷新。
 * 3. **连不上就静默降级**：不弹错、不影响任何已有功能，各页面原有的轮询/手动刷新照旧。
 *
 * Phase 184（认证续期）：**会话结束后必须闭嘴**。
 * 取票据（`/events/ticket`）走的是 axios，401 时会被拦截器判成「会话已失效」；
 * 但这里原本的 `catch → scheduleRetry()` 会带着已死的令牌每 1/2/4…30 秒重来一遍，
 * 既刷屏 401，也让用户以为「页面一直在后台干活」。所以：
 * ```text
 * 听到 tams:auth:session-ended → 立刻 stopRealtime() 并立起 sessionEnded 闸门
 * sessionEnded 期间：connect() 直接返回、scheduleRetry() 不再排期
 * 重新登录（页面壳重新挂载 → startRealtime()）才把闸门复位
 * ```
 */
import { fetchRealtimeTicket } from '@/api/events'
import { API_BASE_URL } from '@/api/http'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'
import { getAccessToken } from '@/utils/token'

export interface RealtimeEvent {
  topic: string
  action: string
  entity?: string
  id?: number
  ts?: number
}

export type RealtimeHandler = (event: RealtimeEvent) => void
export type RealtimeReadyHandler = () => void

/** 连接就绪（含重连）时触发的兜底刷新订阅者。 */
const readyHandlers = new Set<RealtimeReadyHandler>()
/** 按 topic 分发的订阅者。 */
const topicHandlers = new Map<string, Set<RealtimeHandler>>()

const MAX_BACKOFF_MS = 30_000
const BASE_BACKOFF_MS = 1_000

let source: EventSource | null = null
let retryTimer: ReturnType<typeof setTimeout> | null = null
let attempt = 0
let running = false
/** Phase 184：会话已结束 → 不再建连、不再退避重试（直到下次 `startRealtime()`）。 */
let sessionEnded = false
/** 会话失效监听的安装标记（幂等，避免重复 addEventListener）。 */
let sessionBridgeInstalled = false

/** 订阅某个主题的变更事件；返回取消订阅函数。 */
export function onRealtime(topic: string, handler: RealtimeHandler): () => void {
  const set = topicHandlers.get(topic) ?? new Set<RealtimeHandler>()
  set.add(handler)
  topicHandlers.set(topic, set)
  return () => {
    set.delete(handler)
  }
}

/** 订阅「通道已就绪 / 已重连」——用于做一次兜底全量刷新。 */
export function onRealtimeReady(handler: RealtimeReadyHandler): () => void {
  readyHandlers.add(handler)
  return () => {
    readyHandlers.delete(handler)
  }
}

/**
 * 把「刷新」包成防抖（Phase 60）：同一轮写操作会同时产生「topic 事件 + 重连补拉」，
 * 页面里又常订阅多个主题 —— 不合并就会连打多轮请求（统计/列表接口尤其吃不消）。
 *
 * 返回值本身就是要传给 `onRealtime` / `onRealtimeReady` 的回调；组件卸载时必须
 * 调 `cancel()`，否则定时器会在组件销毁后仍触发一次刷新。
 */
export interface DebouncedRefresh {
  (): void
  cancel: () => void
}

export function debouncedRefresh(refresh: () => void, delayMs = 300): DebouncedRefresh {
  let timer: ReturnType<typeof setTimeout> | null = null
  const run = (() => {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      refresh()
    }, delayMs)
  }) as DebouncedRefresh
  run.cancel = () => {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }
  return run
}

function dispatch(event: RealtimeEvent): void {
  if (event.topic === '__ready__') {
    for (const handler of readyHandlers) handler()
    return
  }
  for (const handler of topicHandlers.get(event.topic) ?? []) handler(event)
}

function clearRetry(): void {
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
}

function scheduleRetry(): void {
  if (!running || sessionEnded) return
  clearRetry()
  const delay = Math.min(BASE_BACKOFF_MS * 2 ** attempt, MAX_BACKOFF_MS)
  attempt += 1
  retryTimer = setTimeout(() => {
    retryTimer = null
    void connect()
  }, delay)
}

function closeSource(): void {
  if (source) {
    source.close()
    source = null
  }
}

async function connect(): Promise<void> {
  if (!running || sessionEnded) return
  closeSource()
  try {
    // 票据一次性：每次（重）连都要重新取，浏览器自带的自动重连会复用旧票 → 必须自己控制
    const { ticket } = await fetchRealtimeTicket()
    // 取票期间会话可能已经结束（401 → 广播 → 闸门落下），别再建连
    if (!running || sessionEnded) return
    const url = `${API_BASE_URL}/events/stream?ticket=${encodeURIComponent(ticket)}`
    const es = new EventSource(url, { withCredentials: true })
    source = es
    es.onopen = () => {
      attempt = 0
    }
    es.onmessage = (message: MessageEvent<string>) => {
      try {
        dispatch(JSON.parse(message.data) as RealtimeEvent)
      } catch {
        /* 坏帧忽略，不断流 */
      }
    }
    es.onerror = () => {
      // 交给自己的退避重连：关闭后浏览器不再自动重试，避免拿旧票死循环
      closeSource()
      scheduleRetry()
    }
  } catch {
    // 会话失效时取票必然 401：不排重试，等用户重新登录（页面壳重挂 → startRealtime）
    if (sessionEnded) return
    scheduleRetry()
  }
}

/**
 * 会话失效的监听（只装一次）。
 *
 * 用 **DOM 事件** 而不是直接 import 会话协调器：那样会成环
 * （`realtime → authSession → api/auth → http`），也让本模块的单测要跟着 mock 一长串。
 */
function installSessionBridge(): void {
  if (sessionBridgeInstalled || typeof window === 'undefined') return
  sessionBridgeInstalled = true
  window.addEventListener(SESSION_ENDED_EVENT, () => {
    sessionEnded = true
    stopRealtime()
  })
}

/** 启动实时通道（已登录的页面壳调用）；可重复调用。 */
export function startRealtime(): void {
  if (typeof window === 'undefined' || typeof EventSource === 'undefined') return
  if (!getAccessToken()) return
  // 重新登录后页面壳会再调一次：这里才是闸门的唯一复位点
  sessionEnded = false
  installSessionBridge()
  if (running) return
  running = true
  attempt = 0
  void connect()
}

/** 停止实时通道（退出登录 / 会话失效 / 卸载页面壳调用）。 */
export function stopRealtime(): void {
  running = false
  clearRetry()
  closeSource()
  attempt = 0
}

/** 仅供测试：重置内部状态与订阅表。 */
export function __resetRealtimeForTest(): void {
  stopRealtime()
  sessionEnded = false
  readyHandlers.clear()
  topicHandlers.clear()
}
