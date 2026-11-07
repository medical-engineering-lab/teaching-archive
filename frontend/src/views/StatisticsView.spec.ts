/**
 * Phase 60 / P1-2：统计分析实时刷新契约。
 *
 * 覆盖：①挂载即加载概览 ②收到 `archives` / `task-center` 事件后 **5s 节流**（同一轮
 * 连续变更只刷最后一次——一次归档会连带触发 4~5 个统计接口）③重连时补拉一次。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  overview: vi.fn(),
  trends: vi.fn(),
  missing: vi.fn(),
  colleges: vi.fn(),
  departments: vi.fn(),
  maintenance: vi.fn(),
  teachers: vi.fn(),
}))

vi.mock('@/api/business', () => ({
  fetchStatisticsOverview: mocks.overview,
  fetchStatisticsTrends: mocks.trends,
  fetchStatisticsMissing: mocks.missing,
  fetchStatisticsColleges: mocks.colleges,
  fetchStatisticsDepartments: mocks.departments,
}))

vi.mock('@/api/maintenance', () => ({
  fetchMaintenanceOverview: mocks.maintenance,
  fetchMaintenanceTeachers: mocks.teachers,
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    roles: ['COLLEGE_ADMIN'],
    dataScope: 'COLLEGE',
    profile: { id: 7, collegeId: 10, departmentId: null, isSuper: false },
    hasPermission: () => true,
  }),
}))

/** 捕获订阅回调，但保留真实的 `debouncedRefresh`（要断言 5s 节流）。 */
const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
}))

vi.mock('@/utils/realtime', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/realtime')>()
  return {
    ...actual,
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
  }
})

import StatisticsView from '@/views/StatisticsView.vue'

function factory() {
  return mount(StatisticsView, {
    global: { plugins: [ElementPlus], stubs: { EChart: true, 'el-table-column': true } },
  })
}

beforeEach(() => {
  mocks.overview.mockResolvedValue({
    year: 2026,
    total_count: 1,
    completed_count: 1,
    completion_rate: 100,
    pending_count: 0,
    reviewing_count: 0,
    rejected_count: 0,
    overdue_count: 0,
  })
  mocks.trends.mockResolvedValue({ points: [] })
  mocks.missing.mockResolvedValue({ rows: [], total: 0 })
  mocks.colleges.mockResolvedValue({ rows: [], total: 0 })
  mocks.departments.mockResolvedValue({ rows: [], total: 0 })
  mocks.maintenance.mockResolvedValue({ sources: {} })
  mocks.teachers.mockResolvedValue({ items: [], total: 0 })
  rt.topics = {}
  rt.ready = []
})

afterEach(() => {
  vi.useRealTimers()
})

describe('统计分析实时刷新', () => {
  it('挂载即加载概览', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.overview).toHaveBeenCalled())
  })

  it('收到事件后 5s 内最多刷一次（节流）', async () => {
    vi.useFakeTimers()
    factory()
    await vi.advanceTimersByTimeAsync(0)
    // 挂载阶段会按返回的学年再拉一轮（既有行为），这里只关心「事件触发的刷新次数」
    expect(mocks.overview.mock.calls.length).toBeGreaterThanOrEqual(1)
    expect(rt.topics.archives).toBeTruthy()
    expect(rt.topics['task-center']).toBeTruthy()

    mocks.overview.mockClear()
    rt.topics.archives()
    rt.topics['task-center']()
    await vi.advanceTimersByTimeAsync(4999)
    expect(mocks.overview).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.overview).toHaveBeenCalledTimes(1)
  })

  it('通道就绪 / 重连时补拉一次', async () => {
    vi.useFakeTimers()
    factory()
    await vi.advanceTimersByTimeAsync(0)
    expect(rt.ready.length).toBeGreaterThan(0)

    mocks.overview.mockClear()
    rt.ready.forEach((handler) => handler())
    await vi.advanceTimersByTimeAsync(5000)
    expect(mocks.overview).toHaveBeenCalledTimes(1)
  })
})
