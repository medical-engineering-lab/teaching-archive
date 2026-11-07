/**
 * Phase 60（P0-3）：工作台实时刷新契约。
 *
 * 覆盖：①挂载即加载工作台 ②收到 `task-center` 事件后按当前角色重跑加载分支
 * ③通道就绪（重连）时补拉一次。后端零改动，本页只订阅已有主题。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { MaintenanceItem } from '@/api/maintenance'

const mocks = vi.hoisted(() => ({
  workbench: vi.fn(async () => ({
    metrics: { pending_count: 0, reviewing_count: 0, completion_rate: 0 },
    notifications: [],
    recent_submissions: [],
    recent_uploads: [],
  })),
  mySummary: vi.fn(async () => ({
    pending: 0,
    due_soon: 0,
    submitted: 0,
    reviewing: 0,
    rejected: 0,
    archived: 0,
  })),
  myItems: vi.fn(async (): Promise<{ items: MaintenanceItem[]; total: number }> => ({ items: [], total: 0 })),
  routerPush: vi.fn(),
}))

const auth = vi.hoisted(() => ({
  roles: ['TEACHER'] as string[],
  dataScope: 'SELF',
  hasPermission: () => true,
  profile: {
    id: 1,
    isSuper: false,
    collegeId: 1,
    departmentId: 1,
  },
}))

const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
}))

vi.mock('@/api/business', () => ({
  fetchWorkbench: mocks.workbench,
  fetchMyTasks: vi.fn(async () => ({ review_items: [], review_archives: [] })),
}))
vi.mock('@/api/maintenance', () => ({
  fetchMaintenanceOverview: vi.fn(async () => null),
  getMyMaintenanceSummary: mocks.mySummary,
  listMyMaintenanceItems: mocks.myItems,
  listAssignments: vi.fn(async () => ({ items: [], total: 0 })),
  listTaskBatches: vi.fn(async () => ({ items: [], total: 0 })),
}))
vi.mock('@/api/forms', () => ({ listForms: vi.fn(async () => []) }))
vi.mock('@/api/organization', () => ({
  fetchUsersPage: vi.fn(async () => ({ items: [], total: 0 })),
}))
vi.mock('@/api/notifications', () => ({
  NOTIFICATION_LEVEL_TAGS: {},
  NOTIFICATION_TYPE_LABELS: {},
}))
vi.mock('@/utils/taskStatus', () => ({
  itemStatusLabel: () => '',
  itemStatusTag: () => 'info',
}))
vi.mock('@/utils/maintenanceStatus', () => ({
  batchStatusLabel: () => '',
  batchStatusTag: () => 'info',
  maintenanceStatusLabel: () => '',
  maintenanceStatusTag: () => 'info',
  termLabel: () => '',
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => auth,
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.routerPush }) }))
vi.mock('@/utils/notificationBus', () => ({ onNotificationsChanged: vi.fn() }))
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

import DashboardView from '@/views/DashboardView.vue'
import { resetRealtimeQueries } from '@/utils/realtimeQueries'

function factory() {
  return mount(DashboardView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  mocks.workbench.mockClear()
  mocks.mySummary.mockClear()
  mocks.myItems.mockClear()
  mocks.routerPush.mockClear()
  auth.roles = ['TEACHER']
  auth.dataScope = 'SELF'
  rt.topics = {}
  rt.ready = []
  // Phase 161：订阅由 `utils/realtimeQueries` 统一建立（模块单例，一个主题全局只订一条）。
  // 不在这里清空，第二件用例挂载时不会重新订阅，`rt.topics` 里就取不到 handler。
  resetRealtimeQueries()
})

describe('工作台实时刷新', () => {
  it('挂载即加载工作台与本人维护数据', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.workbench).toHaveBeenCalled())
    expect(mocks.myItems).toHaveBeenCalled()
  })

  it('收到 task-center 事件后重跑加载分支', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.workbench).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(rt.topics['task-center']).toBeTruthy())

    rt.topics['task-center']()
    await vi.waitFor(() => expect(mocks.workbench).toHaveBeenCalledTimes(2))
    expect(mocks.myItems).toHaveBeenCalledTimes(2)
  })

  it('首次就绪不重复拉；重连（第二次 ready）补拉一次', async () => {
    factory()
    await vi.waitFor(() => expect(rt.ready.length).toBeGreaterThan(0))
    mocks.workbench.mockClear()

    // 首次 ready = 刚连上：首屏请求已经在飞 / 刚完成，不补拉
    rt.ready.forEach((handler) => handler())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(mocks.workbench).not.toHaveBeenCalled()

    // 第二次 = 重连：补拉一次
    rt.ready.forEach((handler) => handler())
    await vi.waitFor(() => expect(mocks.workbench).toHaveBeenCalledTimes(1))
  })
})

describe('工作台待维护跳转', () => {
  it('教研：先去我维护的档案，并深链自动打开对应档案详情', async () => {
    auth.roles = ['DEPARTMENT_ADMIN']
    auth.dataScope = 'DEPARTMENT'
    mocks.myItems.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          assignment_id: 1,
          form_id: 1,
          form_version_id: 1,
          entry_id: 1,
          user_id: 3,
          year: 2026,
          term: 0,
          status: 'draft',
          deadline: '2027-08-31',
          submitted_at: null,
          reviewed_at: null,
          reject_reason: null,
          archive_id: 1,
          form_instance_id: 244,
          due_soon: false,
          overdue: false,
          form_no: '1',
          form_name: '发展史',
          entry_code: '12321',
        },
      ],
      total: 1,
    })

    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('发展史'))
    const fill = wrapper.findAll('button').find((button) => button.text() === '去填报')
    expect(fill).toBeTruthy()
    await fill?.trigger('click')

    expect(mocks.routerPush).toHaveBeenCalledWith(
      '/task-center?tab=my-maintenance&archive_id=1&detail_tab=content',
    )
    wrapper.unmount()
  })
})
