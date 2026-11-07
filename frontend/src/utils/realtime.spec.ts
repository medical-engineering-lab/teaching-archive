/**
 * Phase 59：实时事件通道（项目中心用）—— 只做「变更信号」的订阅与重连契约。
 *
 * 覆盖：①一次性票据建立 SSE；②按 topic 分发 + `__ready__` 兜底刷新；③坏帧不断流；
 * ④无 token 不连接；⑤断线后按退避重连且**重新取票**（不复用一次性票）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  ticket: vi.fn(async () => ({ ticket: 't-1', expires_in: 60 })),
  token: vi.fn(() => 'access-token'),
}))

vi.mock('@/api/events', () => ({ fetchRealtimeTicket: mocks.ticket }))
vi.mock('@/utils/token', () => ({ getAccessToken: mocks.token }))
vi.mock('@/api/http', () => ({ API_BASE_URL: '/api/v1', default: {} }))

import {
  __resetRealtimeForTest,
  debouncedRefresh,
  onRealtime,
  onRealtimeReady,
  startRealtime,
  stopRealtime,
} from '@/utils/realtime'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'

class FakeEventSource {
  static instances: FakeEventSource[] = []
  url: string
  closed = false
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onerror: (() => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  close(): void {
    this.closed = true
  }
}

beforeEach(() => {
  __resetRealtimeForTest()
  FakeEventSource.instances = []
  mocks.ticket.mockClear()
  mocks.token.mockReturnValue('access-token')
  vi.stubGlobal('EventSource', FakeEventSource)
})

describe('realtime 事件通道', () => {
  it('用一次性票据建立 SSE 连接', async () => {
    startRealtime()
    await vi.waitFor(() => expect(FakeEventSource.instances.length).toBe(1))
    expect(mocks.ticket).toHaveBeenCalledTimes(1)
    expect(FakeEventSource.instances[0].url).toContain('/events/stream?ticket=t-1')
    stopRealtime()
  })

  it('按 topic 分发事件；__ready__ 触发兜底刷新；坏帧忽略', async () => {
    const seen: string[] = []
    let ready = 0
    onRealtime('task-center', (event) => seen.push(`${event.topic}:${event.action}`))
    onRealtimeReady(() => {
      ready += 1
    })
    startRealtime()
    await vi.waitFor(() => expect(FakeEventSource.instances.length).toBe(1))
    const es = FakeEventSource.instances[0]
    es.onmessage?.({ data: JSON.stringify({ topic: 'task-center', action: 'submitted' }) })
    es.onmessage?.({ data: JSON.stringify({ topic: 'other', action: 'x' }) })
    es.onmessage?.({ data: JSON.stringify({ topic: '__ready__', action: 'connected' }) })
    es.onmessage?.({ data: '{broken' })

    expect(seen).toEqual(['task-center:submitted'])
    expect(ready).toBe(1)
    stopRealtime()
  })

  it('未登录（无 token）不建立连接', () => {
    mocks.token.mockReturnValue('')
    startRealtime()
    expect(FakeEventSource.instances.length).toBe(0)
  })

  it('取消订阅后不再收到事件', async () => {
    let hits = 0
    const off = onRealtime('task-center', () => {
      hits += 1
    })
    startRealtime()
    await vi.waitFor(() => expect(FakeEventSource.instances.length).toBe(1))
    FakeEventSource.instances[0].onmessage?.({
      data: JSON.stringify({ topic: 'task-center', action: 'a' }),
    })
    off()
    FakeEventSource.instances[0].onmessage?.({
      data: JSON.stringify({ topic: 'task-center', action: 'b' }),
    })
    expect(hits).toBe(1)
    stopRealtime()
  })

  it('断线后按退避重连并重新取票（不复用一次性票）', async () => {
    vi.useFakeTimers()
    try {
      startRealtime()
      await vi.advanceTimersByTimeAsync(0)
      expect(FakeEventSource.instances.length).toBe(1)

      FakeEventSource.instances[0].onerror?.()
      expect(FakeEventSource.instances[0].closed).toBe(true)

      await vi.advanceTimersByTimeAsync(1000)
      expect(mocks.ticket.mock.calls.length).toBeGreaterThanOrEqual(2)
      expect(FakeEventSource.instances.length).toBe(2)
    } finally {
      stopRealtime()
      vi.useRealTimers()
    }
  })

  it('debouncedRefresh 把连发合并成一次，cancel 后不再触发', () => {
    vi.useFakeTimers()
    try {
      const refresh = vi.fn()
      const run = debouncedRefresh(refresh, 300)

      run()
      run()
      run()
      expect(refresh).not.toHaveBeenCalled()

      vi.advanceTimersByTime(300)
      expect(refresh).toHaveBeenCalledTimes(1)

      run()
      run.cancel()
      vi.advanceTimersByTime(1000)
      expect(refresh).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  /**
   * Phase 184：会话失效后必须闭嘴。
   *
   * 原来的 `catch → scheduleRetry()` 会带着已死的令牌每 1/2/4…30 秒重取一次票，
   * 用户已经在登录页了，后台还在稳定刷 401。
   */
  it('会话失效后断开连接，不再按退避重连', async () => {
    vi.useFakeTimers()
    try {
      startRealtime()
      await vi.advanceTimersByTimeAsync(0)
      expect(FakeEventSource.instances.length).toBe(1)

      window.dispatchEvent(new CustomEvent(SESSION_ENDED_EVENT))
      expect(FakeEventSource.instances[0].closed).toBe(true)

      const ticketCalls = mocks.ticket.mock.calls.length
      await vi.advanceTimersByTimeAsync(60_000)
      expect(mocks.ticket.mock.calls.length).toBe(ticketCalls)
      expect(FakeEventSource.instances.length).toBe(1)
    } finally {
      stopRealtime()
      vi.useRealTimers()
    }
  })

  it('取票阶段就失效（401）：不再排重试', async () => {
    mocks.ticket.mockRejectedValueOnce(new Error('401'))
    vi.useFakeTimers()
    try {
      startRealtime()
      await vi.advanceTimersByTimeAsync(0)
      expect(FakeEventSource.instances.length).toBe(0)

      window.dispatchEvent(new CustomEvent(SESSION_ENDED_EVENT))
      await vi.advanceTimersByTimeAsync(60_000)

      expect(mocks.ticket).toHaveBeenCalledTimes(1)
      expect(FakeEventSource.instances.length).toBe(0)
    } finally {
      stopRealtime()
      vi.useRealTimers()
    }
  })
})
