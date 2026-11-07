import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post },
}))

import {
  fetchUnreadCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  NOTIFICATION_TYPE_KEYS,
  NOTIFICATION_TYPE_LABELS,
  remindTaskItems,
} from './notifications'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
})

describe('notifications API 契约（Phase 16.6）', () => {
  it('列表：已读过滤与分页透传', async () => {
    mocks.get.mockResolvedValue(envelope({ items: [], total: 0, page: 1, page_size: 20 }))
    await listNotifications({ is_read: false, page: 2, page_size: 20 })
    expect(mocks.get).toHaveBeenCalledWith('/notifications', {
      params: { is_read: false, page: 2, page_size: 20 },
    })
  })

  it('未读数与单条已读命中个人资源端点', async () => {
    mocks.get.mockResolvedValue(envelope({ unread: 3, by_type: { item_overdue: 2 } }))
    const count = await fetchUnreadCount()
    expect(mocks.get).toHaveBeenCalledWith('/notifications/unread-count')
    expect(count.unread).toBe(3)

    mocks.post.mockResolvedValue(envelope({ id: 7, is_read: true }))
    await markNotificationRead(7)
    expect(mocks.post).toHaveBeenCalledWith('/notifications/7/read')
  })

  it('全部已读返回受影响条数', async () => {
    mocks.post.mockResolvedValue(envelope({ updated: 5 }))
    expect(await markAllNotificationsRead()).toBe(5)
    expect(mocks.post).toHaveBeenCalledWith('/notifications/read-all')
  })

  it('催办：note 去空白、空串转 null，body 字段名是 item_ids', async () => {
    mocks.post.mockResolvedValue(envelope({ created: 2, skipped: 1 }))
    await remindTaskItems([11, 12], '  请本周补齐  ')
    expect(mocks.post).toHaveBeenCalledWith('/notifications/remind', {
      item_ids: [11, 12],
      note: '请本周补齐',
    })

    await remindTaskItems([13], '   ')
    expect(mocks.post).toHaveBeenLastCalledWith('/notifications/remind', {
      item_ids: [13],
      note: null,
    })
  })
})

/**
 * Phase 157：类型标签必须与后端 `NotificationType` **逐条齐平**。
 *
 * 漏一个的后果不是崩，而是界面把 `maintenance_auto_submitted` 这种原文当标签显示 ——
 * 不报错、不告警，只能靠人眼发现。所以把它钉成断言。
 */
describe('通知类型标签（Phase 157）', () => {
  /** 后端 `app/models/enums.py::NotificationType` 的十个值，逐个抄在这里。 */
  const BACKEND_TYPES = [
    'item_due',
    'item_overdue',
    'item_rejected',
    'review_pending',
    'manual_remind',
    'review_chain_missing',
    'task_assigned',
    'maintenance_assigned',
    'maintenance_auto_submitted',
    'project_dispatched',
  ]

  it('十个枚举与映射表一一齐平（不多不少）', () => {
    expect([...NOTIFICATION_TYPE_KEYS].sort()).toEqual([...BACKEND_TYPES].sort())
    expect(Object.keys(NOTIFICATION_TYPE_LABELS).sort()).toEqual([...BACKEND_TYPES].sort())
  })

  it('每个类型都有中文标签，且不再回落成 snake_case 原文', () => {
    for (const type of BACKEND_TYPES) {
      const label = NOTIFICATION_TYPE_LABELS[type]
      expect(label, `缺 ${type} 的中文标签`).toBeTruthy()
      expect(label).not.toBe(type)
      // 标签里不应出现下划线（那就是把枚举值当中文用了）
      expect(label).not.toContain('_')
    }
  })

  it('重点补齐的两个类型文案固定', () => {
    expect(NOTIFICATION_TYPE_LABELS.maintenance_assigned).toBe('维护任务分配')
    expect(NOTIFICATION_TYPE_LABELS.maintenance_auto_submitted).toBe('自动提交')
    expect(NOTIFICATION_TYPE_LABELS.project_dispatched).toBe('项目下发')
  })
})
