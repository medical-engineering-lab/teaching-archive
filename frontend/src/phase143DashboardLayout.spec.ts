/**
 * Phase 159：工作台版式重做 —— 覆盖并**取代** Phase 143 的版式断言。
 *
 * ```text
 * Phase 143（2026-10-17）定的是「右边缘对齐、同行等高、无重复入口」，
 * 用 132px 指标卡 + 12 栅格 + 4 张 el-card 列表实现。
 * Phase 159（2026-10-18 用户反馈「先 0 后跳、卡片空、分批冒」）推翻了这套版式：
 *   指标卡 132 → 92px，栅格 → flex，四张列表卡 → 一张 Tab 卡，
 *   `v-loading` 整页转圈 → 骨架 + 一次性就绪，通知「N 条未读」标签 → 「N 条」。
 * ```
 *
 * 仍然有效的 Phase 143 口径（本文件继续守着，不删）：
 * - **入口去重**：卡片右上角不放「去项目档案 / 去档案中心 / 通知中心」这类重复入口；
 * - **通知只留未读**；
 * - **列表最多 5 条**；
 * - **空态是一行灰字**，不是 `el-empty` 大插画。
 *
 * 原有 `DashboardView.spec.ts`（加载与实时刷新三例）与本批无交集，原样保留。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const view = readFileSync('src/views/DashboardView.vue', 'utf8')

/** 只取模板段：注释里提到「档案中心 / 通知中心」是历史说明，不该参与「入口去重」断言。 */
function templateOf(source: string): string {
  const start = source.indexOf('<template>')
  const end = source.lastIndexOf('</template>')
  return start >= 0 && end > start ? source.slice(start, end) : source
}

const template = templateOf(view)
const style = view.slice(view.indexOf('<style scoped>'))

const state = vi.hoisted(() => ({
  notifications: [] as Array<Record<string, unknown>>,
  uploads: [] as Array<Record<string, unknown>>,
  roles: ['TEACHER'] as string[],
}))

vi.mock('@/api/business', () => ({
  fetchWorkbench: vi.fn(async () => ({
    metrics: { pending_count: 0, reviewing_count: 0, completion_rate: 0 },
    notifications: state.notifications,
    recent_submissions: [],
    recent_uploads: state.uploads,
  })),
  fetchMyTasks: vi.fn(async () => ({ review_items: [], review_archives: [] })),
}))
vi.mock('@/api/archives', () => ({
  // Phase 245：教师指标卡与「待我处理」改读「我负责的项目档案」，工作台会真发这条查询
  searchArchives: vi.fn(async () => ({ items: [], total: 0 })),
  // Phase 246：管理角色四卡改读档案状态汇总（与档案中心同一套筛选条件）
  fetchArchiveStatusSummary: vi.fn(async () => ({
    year: 2027,
    archive_type: null,
    total: 0,
    draft: 0,
    submitted: 0,
    archived: 0,
    unarchived: 0,
  })),
}))
vi.mock('@/api/admin', () => ({
  listAcademicYears: vi.fn(async () => [
    { id: 3, start_year: 2027, end_year: 2028, label: '2027-2028', is_current: true, status: 1 },
  ]),
}))
vi.mock('@/api/maintenance', () => ({
  fetchMaintenanceOverview: vi.fn(async () => null),
  getMyMaintenanceSummary: vi.fn(async () => ({
    pending: 0,
    due_soon: 0,
    submitted: 0,
    reviewing: 0,
    rejected: 0,
    archived: 0,
  })),
  listMyMaintenanceItems: vi.fn(async () => ({ items: [], total: 0 })),
  listAssignments: vi.fn(async () => ({ items: [], total: 0 })),
  listTaskBatches: vi.fn(async () => ({ items: [], total: 0 })),
}))
vi.mock('@/api/forms', () => ({ listForms: vi.fn(async () => []) }))
vi.mock('@/api/organization', () => ({
  fetchUsersPage: vi.fn(async () => ({ items: [], total: 0 })),
}))
vi.mock('@/api/notifications', () => ({
  NOTIFICATION_LEVEL_TAGS: { INFO: 'info', info: 'info' },
  NOTIFICATION_TYPE_LABELS: { system: '系统' },
  markNotificationRead: vi.fn(async () => ({ is_read: true, read_at: null })),
  markAllNotificationsRead: vi.fn(async () => 0),
}))
vi.mock('@/utils/maintenanceStatus', () => ({
  batchStatusLabel: () => '',
  batchStatusTag: () => 'info',
  maintenanceCardStateLabel: () => '待填报',
  maintenanceStatusLabel: () => '',
  maintenanceStatusTag: () => 'info',
  // Phase 245：`utils/myArchives` 会调它算状态桶 —— mock 里漏了就是 undefined 调用
  resolveArchiveStatBucket: () => 'todo',
  termLabel: (year: number) => `${year}-${Number(year) + 1}`,
  termWord: () => '全学年',
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ roles: state.roles, hasPermission: () => true }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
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

import DashboardView from '@/views/DashboardView.vue'

function factory() {
  return mount(DashboardView, { global: { plugins: [ElementPlus] } })
}

function notice(id: number, message: string, isRead: boolean) {
  return {
    id,
    level: 'INFO',
    type: 'system',
    title: message,
    message,
    is_read: isRead,
    created_at: '2026-10-17T09:00:00',
  }
}

beforeEach(() => {
  state.notifications = []
  state.uploads = []
  state.roles = ['TEACHER']
})

/* ------------------------------------------------------------ 入口去重（Phase 143 口径，保留） */

describe('入口去重（Phase 143 口径，Phase 159 继续守）', () => {
  it('① 重复入口文案已从模板里消失', () => {
    for (const label of ['去项目档案', '去档案配置', '通知中心', '去任务中心']) {
      expect(template).not.toContain(label)
    }
  })

  it('①′ 指标卡副信息可以带「去查看」类提示，但**不是按钮**', () => {
    // Phase 159：入口收进指标卡的 hint（整卡可点），不再有 right-top 的 el-button
    expect(template).not.toMatch(/panel-head[\s\S]{0,200}<el-button/)
  })
})

/* ------------------------------------------------------------ 版式（Phase 159 推翻 Phase 143） */

describe('Phase 159 版式：紧凑 + 骨架 + 一次就绪', () => {
  it('① 指标条是 flex 等分，卡片 92px（不再是 132px）', () => {
    expect(style).toMatch(/\.metric-strip\s*\{[^}]*display:\s*flex/)
    expect(style).not.toContain('132px')
    // 92px 在 MetricCard 组件里
    const card = readFileSync('src/components/dashboard/MetricCard.vue', 'utf8')
    expect(card).toMatch(/height:\s*92px/)
    expect(card).toMatch(/font-size:\s*28px/)
  })

  it('② 不再是 el-row/el-col 栅格（改 flex 分栏 2/3 + 1/3）', () => {
    expect(template).not.toContain(':lg="14"')
    expect(template).not.toContain(':lg="8"')
    expect(style).toMatch(/\.pane-main\s*\{[^}]*flex:\s*2 1/)
    expect(style).toMatch(/\.pane-side\s*\{[^}]*flex:\s*1 1/)
  })

  it('③ 最近动态只有**一张**卡（四个「最近 XX」合并成 Tab）', () => {
    expect(template.match(/RecentActivityCard/g) ?? []).toHaveLength(1)
    // 旧的四张卡文案不再作为独立卡片标题出现
    expect(template).not.toContain('<span>最近提交记录</span>')
    expect(template).not.toContain('<span>最近归档记录</span>')
    expect(template).not.toContain('<span>最近待审核记录</span>')
  })

  /**
   * 2026-11-18 用户裁决「普通教师端不显示最近动态」。
   *
   * 判据必须是 `isTeacher`（roles 含 TEACHER），**不能**用 `isMine`
   * （`maintenance:self:view`）—— 那个权限学院管理员（Phase 27）与教研室管理员（Phase 53）
   * 也有，用它会连主任和学院端一起藏掉。
   */
  it('③′ 教师端整块隐藏最近动态，且判据不是 `isMine`', () => {
    expect(template).toMatch(/<section v-if="!isTeacher" class="pane pane-wide">[\s\S]{0,220}RecentActivityCard/)
    expect(template).not.toMatch(/<section v-if="!isMine" class="pane pane-wide">/)
  })

  it('③″ 教师身份下挂载后，页面上找不到最近动态（有数据也不显示）', async () => {
    state.roles = ['TEACHER']
    state.uploads = [
      {
        archive_id: 1,
        name: '台账-T81 发表科技论文、译文',
        archive_no: 'M-1',
        category_name: '师资',
        created_at: '2026-11-18T09:00:00',
      },
    ]

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.findAll('.tab-chip')).toHaveLength(0)
    expect(wrapper.find('.activity-row').exists()).toBe(false)
    wrapper.unmount()
  })

  it('③‴ 教研室主任端仍然渲染（只藏教师，不藏管理端）', async () => {
    state.roles = ['DEPARTMENT_ADMIN']

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.findAll('.tab-chip').length).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('④ 空态是一行灰字，没有 el-empty 大插画', () => {
    expect(template).not.toContain('el-empty')
    const queue = readFileSync('src/components/dashboard/ActionQueue.vue', 'utf8')
    expect(queue).toContain("class=\"empty-line\"")
    expect(queue).toMatch(/color:\s*#909399/)
  })

  it('⑤ 加载中渲染骨架，**不渲染 0**（v-if="!ready" 分支先出现）', () => {
    expect(template).toContain('v-if="!ready"')
    expect(template).toContain('metric-skeleton')
    // 旧实现的整页转圈已删除
    expect(template).not.toContain('v-loading="loading"')
  })
})

/* ------------------------------------------------------------ 通知只留未读 */

describe('未读通知（Phase 143 口径「只留未读」，Phase 159 改展示文案）', () => {
  it('⑥ 一条已读 + 一条未读 → DOM 只出现未读那条', async () => {
    state.notifications = [notice(1, '已读的提醒', true), notice(2, '未读的批复', false)]

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.text()).toContain('未读的批复')
    expect(wrapper.text()).not.toContain('已读的提醒')
    // Phase 159：标题右侧改「1 条」（原「1 条未读」—— 卡片标题已是「未读通知」，重复）
    expect(wrapper.text()).toContain('1 条')
    wrapper.unmount()
  })

  it('⑥′ 全部已读 → 一行灰字「没有未读通知」（不是空白）', async () => {
    state.notifications = [notice(1, '都看过了', true)]

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.text()).toContain('没有未读通知')
    expect(wrapper.text()).not.toContain('都看过了')
    wrapper.unmount()
  })

  it('⑥″ 非教师版同样只留未读', async () => {
    state.roles = ['DEPARTMENT_ADMIN']
    state.notifications = [notice(1, '已读的提醒', true), notice(2, '未读的批复', false)]

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.text()).toContain('未读的批复')
    expect(wrapper.text()).not.toContain('已读的提醒')
    wrapper.unmount()
  })
})

/* ------------------------------------------------------------ 最多 5 条 */

describe('列表最多 5 条（Phase 143 口径，Phase 159 继续守）', () => {
  it('⑦ 8 条归档记录 → 最近动态里只渲染 5 条', async () => {
    // 2026-11-18：教师端整块隐藏「最近动态」，这条改用教研室主任视角继续守「最多 5 条」
    state.roles = ['DEPARTMENT_ADMIN']
    state.uploads = Array.from({ length: 8 }, (_, i) => ({
      archive_id: i + 1,
      name: `档案 ${i + 1}`,
      archive_no: `A-${i + 1}`,
      category_name: '教学',
      created_at: '2026-10-17T09:00:00',
    }))

    const wrapper = factory()
    await flushPromises()

    // 默认 Tab 是「最近提交」（空），切到「最近归档」才看得到这 5 条
    const chips = wrapper.findAll('.tab-chip')
    const archiveChip = chips.find((c) => c.text() === '最近归档')
    expect(archiveChip).toBeTruthy()
    await archiveChip!.trigger('click')
    expect(wrapper.findAll('.activity-row')).toHaveLength(5)
    wrapper.unmount()
  })

  it('⑦′ 8 条未读通知 → 只渲染 5 条', async () => {
    state.notifications = Array.from({ length: 8 }, (_, i) => notice(i + 1, `通知 ${i + 1}`, false))

    const wrapper = factory()
    await flushPromises()

    expect(wrapper.findAll('.notice-row')).toHaveLength(5)
    expect(wrapper.text()).toContain('8 条')
    wrapper.unmount()
  })
})
