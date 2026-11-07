/**
 * Phase 60（P0-2）：通知中心实时刷新契约。
 *
 * 覆盖：①挂载即加载列表 ②订阅 `notifications` 主题，收到事件按**当前筛选/页码**重拉
 * ③通道就绪（重连）时补拉一次。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  list: vi.fn(async () => ({ items: [], total: 0 })),
}))

const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
}))

vi.mock('@/api/notifications', () => ({
  listNotifications: mocks.list,
  markAllNotificationsRead: vi.fn(async () => 0),
  markNotificationRead: vi.fn(async () => ({ is_read: true, read_at: null })),
  NOTIFICATION_LEVEL_TAGS: {},
  NOTIFICATION_TYPE_LABELS: { system: '系统' },
}))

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

import NotificationsView from '@/views/NotificationsView.vue'

function factory() {
  return mount(NotificationsView, {
    global: { plugins: [ElementPlus], stubs: { 'el-table-column': { template: '<div />' } } },
  })
}

beforeEach(() => {
  mocks.list.mockClear()
  rt.topics = {}
  rt.ready = []
})

describe('通知中心实时刷新', () => {
  it('挂载即加载列表', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.list).toHaveBeenCalled())
  })

  it('收到 notifications 事件按当前条件重拉', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(rt.topics.notifications).toBeTruthy())

    rt.topics.notifications()
    await vi.waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2))
  })

  it('通道就绪 / 重连时补拉一次', async () => {
    factory()
    await vi.waitFor(() => expect(rt.ready.length).toBeGreaterThan(0))
    mocks.list.mockClear()

    rt.ready.forEach((handler) => handler())
    await vi.waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(1))
  })
})
