/**
 * Phase 157：通知列表组件化 + 页签红点统一（`docs/phase157-notification-and-dot.md`）。
 *
 * 这一组是**契约型**用例：锁住「三处共用一份列表」「类型标签不再露出 snake_case」
 * 「红点只表示待我处理且 0 不显示」这几条一旦破就会静默退化的口径。
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import NotificationItem from '@/components/NotificationItem.vue'
import NotificationList from '@/components/NotificationList.vue'
import { NOTIFICATION_TYPE_LABELS, type NotificationRow } from '@/api/notifications'

/* ------------------------------------------------------------------ helpers */

function row(overrides: Partial<NotificationRow> = {}): NotificationRow {
  return {
    id: 1,
    type: 'item_due',
    level: 'INFO',
    title: '材料将于 3 天后截止',
    message: '《课程教学大纲》需在 10-21 前提交',
    ref_type: null,
    ref_id: null,
    is_read: false,
    read_at: null,
    created_at: '2026-10-18T09:30:00',
    ...overrides,
  }
}

function mountItem(overrides: Partial<NotificationRow> = {}) {
  return mount(NotificationItem, {
    props: { item: row(overrides) },
    global: { plugins: [ElementPlus] },
  })
}

const SRC = (rel: string) =>
  readFileSync(resolve(process.cwd(), 'src', rel), 'utf-8')

/* ------------------------------------------------------- NotificationItem */

describe('NotificationItem：单条渲染口径', () => {
  it('未读 → 有红点 + 标题加粗类', () => {
    const wrapper = mountItem({ is_read: false })
    expect(wrapper.find('.notification-dot').exists()).toBe(true)
    expect(wrapper.find('.notification-item').classes()).toContain('unread')
  })

  it('已读 → 无红点、无 unread 类', () => {
    const wrapper = mountItem({ is_read: true })
    expect(wrapper.find('.notification-dot').exists()).toBe(false)
    expect(wrapper.find('.notification-item').classes()).not.toContain('unread')
  })

  it('点击 emit read（只上报，不自己做副作用）', async () => {
    const wrapper = mountItem()
    await wrapper.find('.notification-item').trigger('click')
    expect(wrapper.emitted('read')).toHaveLength(1)
    expect((wrapper.emitted('read')![0] as [NotificationRow])[0].id).toBe(1)
  })

  it('时间压成 MM-DD HH:mm（列表里不出现年份与 T）', () => {
    const wrapper = mountItem({ created_at: '2026-10-18T09:30:00' })
    const text = wrapper.find('.notification-time').text()
    expect(text).toBe('10-18 09:30')
    expect(text).not.toContain('T')
    expect(text).not.toContain('2026')
  })

  it('九个类型全部渲染中文标签，不出现 snake_case 原文', async () => {
    for (const type of Object.keys(NOTIFICATION_TYPE_LABELS)) {
      const wrapper = mountItem({ type: type as NotificationRow['type'] })
      const tagText = wrapper.find('.el-tag').text()
      expect(tagText, `类型 ${type} 显示成原文了`).not.toContain('_')
      expect(tagText).toBe(NOTIFICATION_TYPE_LABELS[type])
      wrapper.unmount()
    }
  })

  it('重点：maintenance_auto_submitted / maintenance_assigned 不再露出原文', () => {
    const auto = mountItem({ type: 'maintenance_auto_submitted' })
    expect(auto.text()).toContain('自动提交')
    expect(auto.text()).not.toContain('maintenance_auto_submitted')

    const assigned = mountItem({ type: 'maintenance_assigned' })
    expect(assigned.text()).toContain('维护任务分配')
    expect(assigned.text()).not.toContain('maintenance_assigned')
  })

  it('未知类型才回落原文（防御，不是常态）', () => {
    const wrapper = mountItem({ type: 'brand_new_type' as NotificationRow['type'] })
    expect(wrapper.text()).toContain('brand_new_type')
  })

  it('正文为空时不渲染 message 节点（不留一行空白）', () => {
    const wrapper = mountItem({ message: '' })
    expect(wrapper.find('.notification-message').exists()).toBe(false)
  })
})

/* ------------------------------------------------------- NotificationList */

describe('NotificationList：列表与空态', () => {
  it('按 items 渲染等量行', () => {
    const wrapper = mount(NotificationList, {
      props: { items: [row({ id: 1 }), row({ id: 2 }), row({ id: 3 })] },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.findAllComponents(NotificationItem)).toHaveLength(3)
  })

  it('空列表显示「暂无通知」', () => {
    const wrapper = mount(NotificationList, {
      props: { items: [] },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.text()).toContain('暂无通知')
  })

  it('空态文案可覆盖', () => {
    const wrapper = mount(NotificationList, {
      props: { items: [], emptyText: '没有待处理通知' },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.text()).toContain('没有待处理通知')
  })

  it('子项 emit read 时向上透传（父级只需接一次）', async () => {
    const wrapper = mount(NotificationList, {
      props: { items: [row({ id: 42 })] },
      global: { plugins: [ElementPlus] },
    })
    await wrapper.find('.notification-item').trigger('click')
    expect(wrapper.emitted('read')).toHaveLength(1)
    expect((wrapper.emitted('read')![0] as [NotificationRow])[0].id).toBe(42)
  })

  it('列表自身**不限高**（高度归容器，抽屉里才不会被截成 380px）', () => {
    // 只看样式块：注释里提到 `max-height` 是解释「为什么这里不加」，不算违反
    const style = SRC('components/NotificationList.vue').split('<style', 1)[1] ?? ''
    expect(style).not.toContain('max-height')
    expect(style).not.toContain('380px')
  })
})

/* ------------------------------------------- 三处共用同一份列表（源码契约） */

describe('铃铛 / 教师抽屉 / 通知中心 共用同一份列表', () => {
  const NOTIFICATION_BELL = SRC('components/NotificationBell.vue')
  const NOTIFICATIONS_VIEW = SRC('views/NotificationsView.vue')

  it('两处都 import 了 NotificationList', () => {
    expect(NOTIFICATION_BELL).toContain("from '@/components/NotificationList.vue'")
    expect(NOTIFICATIONS_VIEW).toContain("from '@/components/NotificationList.vue'")
  })

  it('不再各写一遍列表模板（不直接渲染 NotificationItem / 不自己拼 li 列表）', () => {
    for (const source of [NOTIFICATION_BELL, NOTIFICATIONS_VIEW]) {
      expect(source).not.toContain('NotificationItem.vue')
      expect(source).not.toMatch(/<li\b/)
      expect(source).not.toContain('bell-item')
    }
  })

  it('铃铛不再自己维护类型标签映射（统一走 api/notifications）', () => {
    expect(NOTIFICATION_BELL).not.toContain('NOTIFICATION_TYPE_LABELS')
    expect(NOTIFICATION_BELL).not.toContain('NOTIFICATION_LEVEL_TAGS')
  })

  it('铃铛紧凑预览是 5 条，popover 宽度自适应', () => {
    expect(NOTIFICATION_BELL).toContain('RECENT_LIMIT = 5')
    // Phase 158：抽屉已删（宽度随抽屉一起走），popover 宽度写死 420
    expect(NOTIFICATION_BELL).toContain('width="420"')
    expect(NOTIFICATION_BELL).not.toContain('el-drawer')
    // popover 限高 420（只有它限高）
    expect(NOTIFICATION_BELL).toContain('max-height: 420px')
  })

  it('通知中心：状态 + 类型各**一个** placeholder="全部"（原来塞了两个）', () => {
    // 去掉注释再数：注释里会引用这个属性名（「这里原有一个重复的…」）
    const code = NOTIFICATIONS_VIEW.split('\n')
      .filter((line) => !line.trim().startsWith('<!--') && !line.trim().startsWith('//'))
      .filter((line) => !line.trim().startsWith('*'))
      .join('\n')
    const count = (code.match(/placeholder="全部"/g) ?? []).length
    expect(count).toBe(2)
    // 同一行里不应该再出现两个（那正是 Phase 157 修掉的重复属性）
    const duplicated = code.split('\n').filter(
      (line) => (line.match(/placeholder="全部"/g) ?? []).length > 1,
    )
    expect(duplicated).toEqual([])
  })

  it('通知中心类型筛选说明是「已拉取全部后筛选」', () => {
    expect(NOTIFICATIONS_VIEW).toContain('fetchAllPages')
    expect(NOTIFICATIONS_VIEW).toContain('已拉取全部通知后筛选')
  })
})

/* ------------------------------------------------ 红点：只有待我处理才红 */

/**
 * ⚠️ **Phase 158 已推翻** Phase 157 的「数字红点」口径：
 * 红点不再表示「待办数量」，而是「自上次查看后出现了新东西」，且**不再显示任何数字**。
 * 判定 / 存储的完整用例见 `phase158NewDot.spec.ts`；这里只保留「数字 badge 已彻底消失」
 * 与「Phase 157 遗留物已清干净」这两条守卫，防止旧实现被误恢复。
 */
describe('页签红点口径（Phase 158 起：只有小圆点、没有数字）', () => {
  const TEACHER_TABS = SRC('components/TeacherArchiveTabs.vue')
  const TASK_CENTER = SRC('views/TaskCenterView.vue')

  it('两处都**不再**有数字 badge（`:value=` / `type="danger"` / `<el-badge`）', () => {
    for (const [name, source] of [
      ['TeacherArchiveTabs', TEACHER_TABS],
      ['TaskCenterView', TASK_CENTER],
    ] as const) {
      expect(source, `${name} 还有数字 badge`).not.toContain('<el-badge')
      // 只认 badge 才是违规：`:value="year"` 之类（下拉框）是正常用法
      const badgeValue = source.split('\n').filter((line) => line.includes(':value='))
      expect(badgeValue.filter((line) => line.includes('el-badge')), `${name} 还在传 badge :value`)
        .toEqual([])
    }
  })

  it('任务中心仍然用统一的小圆点组件 TabDot', () => {
    // Phase 244：教师端四页签合并成「我的档案」，页签红点随之整体下线（没有页签可点灯），
    // 故本组件不再引用 TabDot —— 反向断言在这里钉住，防止把小圆点又挂回来。
    expect(TEACHER_TABS).not.toContain("from '@/components/TabDot.vue'")
    expect(TEACHER_TABS).not.toContain('<TabDot')
    expect(TASK_CENTER).toContain("from '@/components/TabDot.vue'")
    expect(TASK_CENTER).toContain('<TabDot :show=')
  })

  it('Phase 157 的汇总计数接口已从任务中心移除（红点不再依赖计数）', () => {
    expect(TASK_CENTER).not.toContain('fetchWorkbenchSummary')
    expect(TASK_CENTER).not.toContain('loadWorkbenchCounts')
    expect(TASK_CENTER).not.toContain('pendingReviewCount')
    expect(TASK_CENTER).not.toContain('myPendingCount')
  })

  it('实时事件仍然会重算红点（数据刷新后重新比对已看记录）', () => {
    // Phase 161：不再有 `offTaskCenter = onRealtime('task-center', scheduleRefresh)` ——
    // 订阅交给查询层（`REALTIME_TOPICS` 里必须含 task-center），但口径不变：
    // **数据落地之后必须重算红点**，否则「别人新增了我却不亮」。
    expect(TASK_CENTER).toContain("from '@/utils/realtimeQueries'")
    expect(TASK_CENTER).not.toMatch(/from '@\/utils\/realtime'/)
    expect(TASK_CENTER).toMatch(/REALTIME_TOPICS = \[[^\]]*'task-center'[^\]]*\]/)
    // apply（结果落地）→ refreshDots()
    expect(TASK_CENTER).toMatch(/apply: \(payload\) => \{[\s\S]{0,600}?refreshDots\(\)/)
    // 子面板 dot-state 上报也会重算
    expect(TASK_CENTER).toContain('onBoardDotState')
    expect(TASK_CENTER).toContain('onCollegeDotState')
    expect(TASK_CENTER).toContain('refreshDots()')
  })
})

/* ------------------------------------------- 通知的跳转（只做 archive） */

describe('通知点击跳转：只做有把握的 archive', () => {
  const NOTIFICATION_BELL = SRC('components/NotificationBell.vue')
  const NOTIFICATIONS_VIEW = SRC('views/NotificationsView.vue')

  it('两处都只认 ref_type === archive', () => {
    for (const source of [NOTIFICATION_BELL, NOTIFICATIONS_VIEW]) {
      expect(source).toContain("item.ref_type === 'archive'")
      expect(source).toContain('/archives?archive_id=')
    }
  })

  it('不硬猜其它 ref_type 的路由（只看代码，不看注释）', () => {
    for (const source of [NOTIFICATION_BELL, NOTIFICATIONS_VIEW]) {
      // 去掉注释行再断言：注释里会提到这些类型名（说明「本轮不猜」），不算违规
      const code = source
        .split('\n')
        .filter((line) => !line.trim().startsWith('//') && !line.trim().startsWith('*'))
        .join('\n')
      expect(code).not.toContain("'maintenance_item'")
      expect(code).not.toContain("'archive_task_item'")
    }
  })
})

/* ------------------------------------------------------------------ 汇总 API */

describe('fetchWorkbenchSummary：三项计数（Phase 157；Phase 158 起前端不再调用）', () => {
  it('命中 /maintenance/workbench-summary 并把缺项归零（接口仍保留，红点不用它）', async () => {
    vi.resetModules()
    const get = vi.fn()
    vi.doMock('./api/http', () => ({ default: { get, post: vi.fn() } }))
    get.mockResolvedValue({
      data: { code: 0, message: 'ok', data: { pending_review: 3, my_pending: 1 } },
    })
    const { fetchWorkbenchSummary } = await import('@/api/maintenance')
    const summary = await fetchWorkbenchSummary()
    expect(get).toHaveBeenCalledWith('/maintenance/workbench-summary')
    expect(summary).toEqual({ pending_review: 3, pending_config: 0, my_pending: 1 })
    vi.doUnmock('./api/http')
    vi.resetModules()
  })
})
