/**
 * Phase 245（2026-12-01）：教师端**工作台与档案中心必须是同一份数据**。
 *
 * ```text
 * 病象
 *   同一时刻、同一个人：
 *     工作台指标卡  已归档 1   ← GET /maintenance/summary（只数材料，total 10）
 *     档案中心状态卡 已归档 17  ← 档案骨架 + 材料挂靠（26 行）
 *   原因不是谁算错，而是**分母不同**：2027 学年这位教师 23 份项目档案里只有 7 条材料，
 *   只数材料必然漏掉没材料的档案（上传类栏目靠 Phase 238 回填才有材料）。
 *
 * 修法
 *   把「合并 + 分桶」抽成 `utils/myArchives.ts` 的纯函数，两个页面都调它：
 *   同一份查询（responsible=我 ∧ PROJECT + listMyMaintenanceItems）、同一个合并方式、
 *   同一个状态桶 —— 数字想不一致都难。
 * ```
 *
 * 本文件钉三件事：
 * 1. 工作台教师分支**不再**调 `/maintenance/summary`（那个口径只数材料）；
 * 2. 同一份数据下，两处四张卡的数字**逐个相等**（行为断言，不是源码审查）；
 * 3. 「待我处理」改用合并行（标题是档案名，点进去带 `archive_id` 深链）。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import { resetRealtimeQueries } from '@/utils/realtimeQueries'

/** 源码审查：中文路径下 `URL.pathname` 是百分号编码的，必须先解码 */
function readSource(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const mocks = vi.hoisted(() => ({
  searchArchives: vi.fn(),
  listItems: vi.fn(),
  ensureArchive: vi.fn(),
  summary: vi.fn(),
  notifyError: vi.fn(),
  push: vi.fn(),
}))

vi.mock('@/api/archives', () => ({
  searchArchives: mocks.searchArchives,
  revokeArchive: vi.fn(async () => ({})),
}))
vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: mocks.ensureArchive,
  getMyMaintenanceSummary: mocks.summary,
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
vi.mock('@/api/notifications', () => ({
  NOTIFICATION_LEVEL_TAGS: { INFO: 'info' },
  NOTIFICATION_TYPE_LABELS: { system: '系统' },
  markNotificationRead: vi.fn(async () => ({})),
  markAllNotificationsRead: vi.fn(async () => 0),
}))
vi.mock('@/utils/currentAcademicYear', () => ({
  // Phase 259：首屏默认只看当前学年 —— 测试里固定成 2027（fixture 的学年），
  // 否则 jsdom 下 API 取不到会按 9 月兜底成 2026，行全被筛掉。
  resolveCurrentAcademicYear: async () => 2027,
  fallbackAcademicYear: () => 2027,
  pickCurrentStartYear: () => 2027,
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
    roles: ['TEACHER'],
    hasPermission: () => true,
    profile: { id: 7, collegeId: 1, departmentId: 1 },
  }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))

import DashboardView from '@/views/DashboardView.vue'
import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'

function archive(partial: Record<string, unknown>): Record<string, unknown> {
  return {
    id: 1,
    name: 'T01 发展史',
    archive_no: 'A-001',
    category_id: 1,
    category_name: '发展史',
    college_id: 1,
    college_name: null,
    department_id: 1,
    department_name: '计算机应用教研室',
    year: 2027,
    responsible_user_id: 7,
    responsible_name: '么建欣',
    uploader_id: null,
    uploader_name: null,
    task_item_id: null,
    task_kind: null,
    status: 'draft',
    assign_status: 'assigned',
    archive_type: 'PROJECT',
    current_version_id: null,
    created_at: '2026-09-01T00:00:00Z',
    can_revoke_archive: false,
    can_download: false,
    ...partial,
  }
}

function item(partial: Record<string, unknown>): Record<string, unknown> {
  return {
    id: 100,
    assignment_id: 10,
    form_id: 1,
    form_version_id: 1,
    entry_id: null,
    user_id: 7,
    year: 2027,
    term: 0,
    status: 'draft',
    deadline: '2027-06-30',
    submitted_at: null,
    reviewed_at: null,
    reject_reason: null,
    archive_id: 1,
    archive_type: 'PROJECT',
    archive_status: 'draft',
    form_instance_id: null,
    due_soon: false,
    overdue: false,
    form_no: 'T01',
    form_name: '发展史',
    entry_code: null,
    ...partial,
  }
}

/**
 * 一份「典型教师学年」的数据：3 份档案里只有 1 份带材料（另外两份是上传类栏目，
 * 没材料照样是待填报 / 已归档），外加 1 条维护档案材料。
 *
 * 期望四桶：应报 4 / 待填报 2 / 审核中 1 / 已归档 1
 * —— 「只数材料」的旧口径会得到 total 2（待填报 2）。
 */
function seed() {
  mocks.searchArchives.mockResolvedValue({
    items: [
      archive({ id: 1, status: 'draft', name: 'T01 发展史' }),
      archive({ id: 2, status: 'submitted', name: 'T02 教学活动' }),
      archive({ id: 3, status: 'archived', name: 'T03 教师任课情况' }),
    ],
    total: 3,
  })
  mocks.listItems.mockResolvedValue({
    items: [
      item({ id: 101, archive_id: 1, status: 'draft', archive_status: 'draft' }),
      item({
        id: 102,
        archive_id: 99,
        archive_type: 'MAINTENANCE',
        status: 'pending',
        archive_status: 'draft',
        project_name: '信息-基础工作量统计表',
      }),
    ],
    total: 2,
  })
}

async function mountDashboard() {
  const wrapper = mount(DashboardView, { global: { plugins: [ElementPlus] } })
  await flushPromises()
  return wrapper
}

async function mountPanel() {
  const wrapper = mount(TeacherArchiveTabs, { global: { plugins: [ElementPlus] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  resetRealtimeQueries()
  for (const fn of Object.values(mocks)) {
    if (typeof fn === 'function' && 'mockReset' in fn) fn.mockReset()
  }
  mocks.summary.mockResolvedValue({
    total: 0,
    pending: 0,
    submitted: 0,
    reviewing: 0,
    rejected: 0,
    completed: 0,
    archived: 0,
    due_soon: 0,
    overdue: 0,
  })
  seed()
})

describe('Phase 245 §1 工作台教师分支不再用「只数材料」的口径', () => {
  it('指标卡标签与档案中心四张状态卡同名', async () => {
    const wrapper = await mountDashboard()
    const labels = wrapper.findAll('.metric-label').map((node) => node.text())
    expect(labels).toEqual(['应报', '待填报', '审核中', '已归档'])
    wrapper.unmount()
  })

  it('不再调 `getMyMaintenanceSummary`（教师分支已改读档案）', async () => {
    const wrapper = await mountDashboard()
    expect(mocks.summary).not.toHaveBeenCalled()
    // 数据来自与档案中心同一个查询条件
    expect(mocks.searchArchives).toHaveBeenCalledWith(
      expect.objectContaining({ responsible_user_id: 7, archive_type: 'PROJECT' }),
    )
    wrapper.unmount()
  })
})

describe('Phase 245 §2 同一份数据 → 两处数字逐个相等', () => {
  it('工作台四张指标卡 === 档案中心四张状态卡', async () => {
    const dashboard = await mountDashboard()
    const dashboardValues = dashboard.findAll('.metric-value').map((node) => node.text())

    const panel = await mountPanel()
    const panelValues = panel.findAll('.stat-value').map((node) => node.text())

    expect(dashboardValues).toEqual(['4', '2', '1', '1'])
    expect(panelValues).toEqual(dashboardValues)

    dashboard.unmount()
    panel.unmount()
  })

  it('档案中心列表行数 === 「应报」', async () => {
    const panel = await mountPanel()
    expect(panel.findAll('.archive-row')).toHaveLength(4)
    panel.unmount()
  })
})

describe('Phase 245 §3 待我处理 = 档案中心的待填报行', () => {
  it('标题用档案名（不是表名），且覆盖「没有材料」的档案', async () => {
    const wrapper = await mountDashboard()
    const titles = wrapper.findAll('.action-title').map((node) => node.text())
    expect(titles).toContain('T01 发展史')
    expect(titles).toContain('信息-基础工作量统计表')
    expect(titles).toHaveLength(2)
    wrapper.unmount()
  })

  it('点行落到该档案的「材料清单」深链（与档案中心点行同一个去处）', async () => {
    const wrapper = await mountDashboard()
    const rows = wrapper.findAll('.action-row')
    expect(rows).toHaveLength(2)
    // 逾期优先 → 两条都没逾期，按档案 id 倒序：id=99 的维护项排前面（archiveId null → 退回 ?tab=pending）
    const first = rows[0]
    await first.trigger('click')
    expect(mocks.push).toHaveBeenCalled()
    const target = String(mocks.push.mock.calls[0][0])
    expect(target.startsWith('/archives')).toBe(true)
    wrapper.unmount()
  })

  it('有档案 id 的行走 `archive_id` + `tab=content`', async () => {
    mocks.listItems.mockResolvedValue({ items: [], total: 0 })
    const wrapper = await mountDashboard()
    await wrapper.findAll('.action-row')[0].trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/archives?archive_id=1&tab=content')
    wrapper.unmount()
  })
})

describe('Phase 245 §4 唯一真源（源码守卫）', () => {
  const DASHBOARD = readSource('./views/DashboardView.vue')
  const PANEL = readSource('./components/TeacherArchiveTabs.vue')
  const MERGE = readSource('./utils/myArchives.ts')

  it('两个页面都调 `buildMyArchiveRows` / `countArchiveBuckets`，谁也不自己合并', () => {
    expect(PANEL).toContain('buildMyArchiveRows(archives.value, items.value)')
    expect(DASHBOARD).toContain('buildMyArchiveRows(myArchives.value, mineItems.value)')
    expect(DASHBOARD).toContain('countArchiveBuckets(myRows.value)')
    expect(MERGE).toContain('export function buildMyArchiveRows(')
    expect(MERGE).toContain('export function countArchiveBuckets(')
  })

  it('教师分支的四张卡换成「应报 / 待填报 / 审核中 / 已归档」，不再有旧口径的卡', () => {
    // 只切教师那一段（Phase 246 起管理角色统一走 `archiveCards`，教师段以它收尾）
    const start = DASHBOARD.indexOf('if (isTeacher.value) {')
    const end = DASHBOARD.indexOf('return archiveCards.value', start)
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)
    const block = DASHBOARD.slice(start, end)
    for (const label of ['应报', '待填报', '审核中', '已归档']) {
      expect(block).toContain(`label: '${label}'`)
    }
    for (const label of ['待维护', '即将到期(7天)', '已提交']) {
      expect(block).not.toContain(`label: '${label}'`)
    }
  })
})
