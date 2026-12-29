/**
 * Phase 246（2026-12-01 用户需求）：**三个管理角色的工作台也要和档案中心对得上**。
 *
 * ```text
 * 改前（同一时刻，实测）
 *   教研室主任 TEST001  待维护 45 / 即将到期 0 / 已提交 2 / 已归档 5（材料口径，全学年）
 *                      档案中心（当学年）77 条：草稿 65 · 审核中 2 · 已归档 10
 *   院系管理员        进行中项目 0 / 待落实 0 / 待我审核 0 / 完成率 3%（11/428）
 *                      档案中心（本学院，当学年）320 条：草稿 307 · 审核中 2 · 已归档 11
 *   超级管理员 GM     待维护 0 / 即将到期 0 / 已提交 0 / 已归档 0   ← 名下 0 条维护材料
 *                      但四张卡全链到档案中心：当学年 320 条 / 全学年 653 条
 * ```
 *
 * 用户裁决（AskUserQuestion 两次答复）：**三家全部按档案中心口径统一** ——
 * 四卡改成「全部档案 / 草稿 / 审核中 / 已归档」，管理指标（进行中项目 / 待落实教研室 /
 * 待我审核 / 完成率）去项目中心与统计分析看。
 *
 * 一致性靠两件事保证：
 * 1. 后端 `GET /archives/status-summary` 不是另写的统计 SQL，而是**把 `/archives` 的
 *    筛选条件逐个状态各 count 一次**（`build_search_filters`）—— 卡片与「共 N 条」同源；
 * 2. 学年与档案中心默认视图取同一个值（`utils/currentAcademicYear.ts`：is_current → 9 月兜底）。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import { resetRealtimeQueries } from '@/utils/realtimeQueries'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const DASHBOARD = source('./views/DashboardView.vue')
const ARCHIVES_VIEW = source('./views/ArchivesView.vue')
const YEAR_UTIL = source('./utils/currentAcademicYear.ts')
const BACKEND = source('../../backend/app/api/v1/endpoints/archives.py')

const state = vi.hoisted(() => ({
  roles: ['DEPARTMENT_ADMIN'] as string[],
  summary: {
    year: 2027,
    archive_type: null,
    total: 77,
    draft: 65,
    submitted: 2,
    archived: 10,
    unarchived: 67,
  } as Record<string, unknown>,
}))

const mocks = vi.hoisted(() => ({
  fetchArchiveStatusSummary: vi.fn(),
  searchArchives: vi.fn(),
  listItems: vi.fn(),
  notifyError: vi.fn(),
}))

vi.mock('@/api/archives', () => ({
  fetchArchiveStatusSummary: mocks.fetchArchiveStatusSummary,
  searchArchives: mocks.searchArchives,
  revokeArchive: vi.fn(async () => ({})),
}))
vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: vi.fn(async () => ({ archive_id: 1, form_instance_id: null })),
  getMyMaintenanceSummary: vi.fn(async () => ({
    total: 0,
    pending: 0,
    submitted: 0,
    reviewing: 0,
    rejected: 0,
    completed: 0,
    archived: 0,
    due_soon: 0,
    overdue: 0,
  })),
  fetchMaintenanceOverview: vi.fn(async () => null),
  listAssignments: vi.fn(async () => ({ items: [], total: 0 })),
  listTaskBatches: vi.fn(async () => ({ items: [], total: 0 })),
}))
vi.mock('@/api/business', () => ({
  fetchWorkbench: vi.fn(async () => ({
    metrics: {},
    notifications: [],
    recent_submissions: [],
    recent_uploads: [],
  })),
  fetchMyTasks: vi.fn(async () => ({ review_items: [], review_archives: [] })),
}))
vi.mock('@/api/forms', () => ({ listForms: vi.fn(async () => []) }))
vi.mock('@/api/organization', () => ({ fetchUsersPage: vi.fn(async () => ({ items: [], total: 0 })) }))
vi.mock('@/api/admin', () => ({
  listAcademicYears: vi.fn(async () => [
    { id: 3, start_year: 2027, end_year: 2028, label: '2027-2028', is_current: true, status: 1 },
  ]),
}))
vi.mock('@/api/notifications', () => ({
  NOTIFICATION_LEVEL_TAGS: { INFO: 'info' },
  NOTIFICATION_TYPE_LABELS: { system: '系统' },
  markNotificationRead: vi.fn(async () => ({})),
  markAllNotificationsRead: vi.fn(async () => 0),
}))
vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))
vi.mock('@/utils/notificationBus', () => ({
  onNotificationsChanged: vi.fn(),
  emitNotificationsChanged: vi.fn(),
}))
vi.mock('@/utils/realtime', () => ({
  onRealtime: () => () => {},
  onRealtimeReady: () => () => {},
  debouncedRefresh: (refresh: () => void) => Object.assign(refresh, { cancel: () => {} }),
  startRealtime: vi.fn(),
  stopRealtime: vi.fn(),
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    roles: state.roles,
    hasPermission: () => true,
    profile: { id: 1, collegeId: 1, departmentId: 1 },
  }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import DashboardView from '@/views/DashboardView.vue'

async function mountDashboard() {
  const wrapper = mount(DashboardView, { global: { plugins: [ElementPlus] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  resetRealtimeQueries()
  state.roles = ['DEPARTMENT_ADMIN']
  state.summary = {
    year: 2027,
    archive_type: null,
    total: 77,
    draft: 65,
    submitted: 2,
    archived: 10,
    unarchived: 67,
  }
  mocks.fetchArchiveStatusSummary.mockReset()
  mocks.searchArchives.mockReset()
  mocks.listItems.mockReset()
  mocks.fetchArchiveStatusSummary.mockImplementation(async () => state.summary)
  mocks.searchArchives.mockResolvedValue({ items: [], total: 0 })
  mocks.listItems.mockResolvedValue({ items: [], total: 0 })
})

describe('Phase 246 §1 三个管理角色：四卡 = 档案中心口径', () => {
  it.each([
    ['教研室主任', ['DEPARTMENT_ADMIN']],
    ['院系管理员', ['COLLEGE_ADMIN']],
    ['超级管理员', ['SUPER_ADMIN']],
  ])('%s 的四张卡是 全部档案 / 草稿 / 审核中 / 已归档', async (_name, roles) => {
    state.roles = roles as string[]
    const wrapper = await mountDashboard()
    const labels = wrapper.findAll('.metric-label').map((node) => node.text())
    expect(labels).toEqual(['全部档案', '草稿', '审核中', '已归档'])
    const values = wrapper.findAll('.metric-value').map((node) => node.text())
    // 与 mock 的汇总一一对应（77 / 65 / 2 / 10，正是档案中心当学年的「共 N 条」）
    expect(values).toEqual(['77', '65', '2', '10'])
    expect(mocks.fetchArchiveStatusSummary).toHaveBeenCalledWith({ year: 2027 })
    wrapper.unmount()
  })

  it('点卡落到档案中心对应筛选（?tab=pending 就是 status=draft）', async () => {
    const wrapper = await mountDashboard()
    const targets = wrapper.findAllComponents({ name: 'MetricCard' }).map((card) => card.props('jump'))
    expect(targets.every(Boolean)).toBe(true)
    wrapper.unmount()
  })

  it('可点性与跳转目标写在 archiveCards 里（源码守卫）', () => {
    for (const to of ["to: '/archives'", "to: '/archives?tab=pending'", "to: '/archives?tab=submitted'", "to: '/archives?tab=archived'"]) {
      expect(DASHBOARD).toContain(to)
    }
  })
})

describe('Phase 246 §2 旧口径的卡彻底下线', () => {
  it('工作台不再有「待维护 / 即将到期 / 已提交 / 完成率」这四张旧卡', () => {
    for (const label of ['待维护', '即将到期(7天)', '学院维护完成率', '进行中项目']) {
      expect(DASHBOARD, `工作台还留着「${label}」`).not.toContain(`label: '${label}'`)
    }
  })

  it('教师分支不动（Phase 245 的合并口径还在）', () => {
    expect(DASHBOARD).toContain('buildMyArchiveRows(myArchives.value, mineItems.value)')
    expect(DASHBOARD).toContain("label: '应报'")
    expect(DASHBOARD).toContain("label: '待填报'")
  })
})

describe('Phase 246 §3 与档案中心同源（这是「一致」的技术保证）', () => {
  it('后端 status-summary 复用列表的筛选条件，不另写统计 SQL', () => {
    const start = BACKEND.indexOf('async def archive_status_summary(')
    expect(start).toBeGreaterThan(-1)
    const body = BACKEND.slice(start, BACKEND.indexOf('@router.post', start))
    expect(body).toContain('archive_service.search_archives(')
    expect(body).toContain('archive_service.build_search_filters(')
    // 五个数字：全量 / 草稿 / 审核中 / 已归档 / 未归档（派生口径）
    for (const key of ['"total"', '"draft"', '"submitted"', '"archived"', '"unarchived"']) {
      expect(body).toContain(key)
    }
  })

  it('学年判据两个页面共用一个 util（is_current → 9 月兜底）', () => {
    expect(DASHBOARD).toContain("from '@/utils/currentAcademicYear'")
    expect(ARCHIVES_VIEW).toContain("from '@/utils/currentAcademicYear'")
    expect(YEAR_UTIL).toContain('item.is_current')
    expect(YEAR_UTIL).toContain('now.getMonth() + 1 >= 9 ? now.getFullYear() : now.getFullYear() - 1')
  })

  it('教师不拉管理端汇总（各看各的）', () => {
    expect(DASHBOARD).toContain('isTeacher.value ? Promise.resolve() : loadArchiveSummary()')
  })
})
