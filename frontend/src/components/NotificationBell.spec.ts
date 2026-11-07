/**
 * Phase 60（P0-2）：通知铃铛实时刷新契约。
 *
 * 覆盖：①挂载即拉未读数与最近通知 ②订阅 `notifications` 主题，收到事件立刻重拉
 * ③重连（`onRealtimeReady`）时补拉一次。轮询仍保留作兜底，不在本用例内断言。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  unread: vi.fn(async () => ({ unread: 3 })),
  list: vi.fn(async () => ({ items: [], total: 0 })),
}))

const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
}))

vi.mock('@/api/notifications', () => ({
  fetchUnreadCount: mocks.unread,
  listNotifications: mocks.list,
  markAllNotificationsRead: vi.fn(async () => 0),
  markNotificationRead: vi.fn(async () => ({ is_read: true, read_at: null })),
  NOTIFICATION_LEVEL_TAGS: {},
  NOTIFICATION_TYPE_LABELS: {},
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ roles: ['TEACHER'] }),
}))

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/utils/notificationBus', () => ({ emitNotificationsChanged: vi.fn() }))
vi.mock('@/utils/realtime', () => ({
  onRealtime: (topic: string, handler: () => void) => {
    rt.topics[topic] = handler
    return () => {
      delete rt.topics[topic]
    }
  },
  onRealtimeReady: (handler: () => void) => {
    rt.ready.push(handler)
    return () => {}
  },
  debouncedRefresh: (refresh: () => void) => Object.assign(refresh, { cancel: () => {} }),
  startRealtime: vi.fn(),
  stopRealtime: vi.fn(),
}))

import NotificationBell from '@/components/NotificationBell.vue'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'

function factory() {
  return mount(NotificationBell, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  mocks.unread.mockClear()
  mocks.list.mockClear()
  rt.topics = {}
  rt.ready = []
})

describe('通知铃铛实时刷新', () => {
  it('挂载即拉未读数与最近通知', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.unread).toHaveBeenCalled())
    expect(mocks.list).toHaveBeenCalled()
  })

  it('订阅 notifications 主题，收到事件立刻重拉', async () => {
    factory()
    await vi.waitFor(() => expect(rt.topics.notifications).toBeTruthy())

    mocks.unread.mockClear()
    rt.topics.notifications()
    await vi.waitFor(() => expect(mocks.unread).toHaveBeenCalledTimes(1))
  })

  it('通道就绪 / 重连时补拉一次', async () => {
    factory()
    await vi.waitFor(() => expect(rt.ready.length).toBeGreaterThan(0))

    mocks.unread.mockClear()
    rt.ready.forEach((handler) => handler())
    await vi.waitFor(() => expect(mocks.unread).toHaveBeenCalledTimes(1))
  })

  /**
   * Phase 184：会话失效后停止轮询。
   *
   * 令牌过期后，每 120 秒的轮询会一直带着死令牌打 `unread-count`，每次换回一个 401。
   * 用户此时已经在登录页，后台还在稳定制造错误。
   */
  it('会话失效后停止轮询与实时刷新（不再制造 401）', async () => {
    vi.useFakeTimers()
    try {
      factory()
      await vi.advanceTimersByTimeAsync(1)
      expect(mocks.unread).toHaveBeenCalledTimes(1)

      window.dispatchEvent(new CustomEvent(SESSION_ENDED_EVENT))

      mocks.unread.mockClear()
      // 轮询间隔 120s：推进 4 分钟，正常应触发 2 次；失效后必须一次都不发
      await vi.advanceTimersByTimeAsync(240_000)
      expect(mocks.unread).not.toHaveBeenCalled()

      // 实时事件与「重连补拉」也不该再拉
      rt.topics.notifications?.()
      rt.ready.forEach((handler) => handler())
      await vi.advanceTimersByTimeAsync(1)
      expect(mocks.unread).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })
})
