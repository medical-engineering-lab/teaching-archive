/**
 * Phase 79：学院「项目档案」工作台（CollegeProjectPanel）界面整改。
 *
 * 覆盖 §3 的验收点：
 * - 去掉「项目下发 / 项目进度」子页签，常规直接渲染**项目进度**表格；
 * - 「+ 项目下发」按钮 → `AppFormDialog`（不点遮罩关）；
 * - 发布成功 → **关闭弹窗 + 刷新进度**（复用 `submitDispatch()`，只换容器）。
 *
 * 注：下拉选择在 jsdom 下不稳定，发布流程用 `setupState` 直接置表单值后调 `submitDispatch()`。
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  listProjects: vi.fn(
    async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
      items: [],
      total: 0,
    }),
  ),
  createProject: vi.fn(async () => ({ archive_id: 1 })),
  deleteProjectRecord: vi.fn(async () => ({ deleted: true })),
}))

vi.mock('@/api/maintenance', () => ({
  listProjects: mocks.listProjects,
  createProject: mocks.createProject,
  deleteProjectRecord: mocks.deleteProjectRecord,
  cancelProject: vi.fn(async () => ({})),
}))
vi.mock('@/api/forms', () => ({ listForms: vi.fn(async () => []) }))
// Phase 310：组件在 loadProgress 里 await 当前学年（真实 composable 会发请求，导致 loading 迟迟不结束）
vi.mock('@/composables/useCurrentAcademicYear', async () => {
  const { ref } = await import('vue')
  return {
    useCurrentAcademicYear: () => ({
      startYear: ref(2026),
      years: ref([]),
      load: async () => {},
    }),
  }
})
// Phase 309：组件在 loadProgress 里还会拉「本学年已添加档案」，这里给个空结果。
// 只 mock 组件真正用到的 5 个函数（整体 importActual 会因循环依赖炸掉）。
vi.mock('@/api/archives', () => ({
  searchArchives: vi.fn(async () => ({ items: [], total: 0 })),
  fetchAnnualTaskCategories: vi.fn(async () => []),
  previewAnnualTask: vi.fn(async () => null),
  publishAnnualTask: vi.fn(async () => ({ year: 2026, targets: [], total: 0, created: 0, skipped: 0, archive_ids: [] })),
  purgeAnnualTaskDrafts: vi.fn(async () => ({ deleted: 0, kept: 0 })),
}))
vi.mock('@/api/organization', () => ({ listRooms: vi.fn(async () => []) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { id: 1, collegeId: 10, departmentId: 20 },
    roles: ['COLLEGE_ADMIN'],
  }),
}))
vi.mock('@/utils/notify', () => ({ notifyError: vi.fn() }))

import CollegeProjectPanel from '@/components/CollegeProjectPanel.vue'
import AppFormDialog from '@/components/AppFormDialog.vue'

function factory(props: Record<string, unknown> = {}) {
  return mount(CollegeProjectPanel, {
    props,
    global: { plugins: [ElementPlus] },
  })
}

function source(): string {
  return fs.readFileSync(path.resolve(process.cwd(), 'src/components/CollegeProjectPanel.vue'), 'utf-8')
}

/** Phase 180：一张进度卡片所需的最小行数据（字段名与 `ProjectRow` 一致）。 */
function projectRow(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    archive_id: 11,
    title: '项目甲',
    year: 2026,
    term: 0,
    owner_name: '教师01',
    member_count: 3,
    ready_count: 2,
    done_count: 1,
    status: 'active',
    project_status: 'in_progress',
    deadline: '2027-06-30',
    ...overrides,
  }
}

beforeEach(() => {
  mocks.listProjects.mockClear()
  mocks.createProject.mockClear()
})

describe('CollegeProjectPanel（Phase 79 界面整改）', () => {
  it('不再渲染「项目下发 / 项目进度」子页签', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.find('.board-switch').exists()).toBe(false)
    // 源码层面：旧的页签状态与切换组已删除
    const raw = source()
    expect(raw).not.toContain('board-switch')
    expect(raw).not.toContain("ref<'dispatch' | 'progress'>")
  })

  it('常规直接渲染「项目进度」列表，且不再有表格', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listProjects).toHaveBeenCalled()
    expect(wrapper.text()).toContain('项目进度（本院）')
    expect(wrapper.find('table').exists()).toBe(false)
    expect(wrapper.find('.card-list').exists()).toBe(true)
  })

  it('Phase 180：三条数据 → 三张卡片，字段 / 进度 / 状态齐全', async () => {
    mocks.listProjects.mockResolvedValueOnce({
      items: [
        projectRow({ archive_id: 1, title: '项目甲' }),
        projectRow({ archive_id: 2, title: '项目乙' }),
        projectRow({ archive_id: 3, title: '项目丙' }),
      ],
      total: 3,
    })
    const wrapper = factory()
    await flushPromises()

    const cards = wrapper.findAll('.archive-row')
    expect(cards).toHaveLength(3)
    const text = cards[0].text()
    expect(text).toContain('项目甲')
    expect(text).toContain('2026-2027 全学年')
    expect(text).toContain('截止：2027-06-30')
    expect(text).toContain('负责人：教师01')
    expect(text).toContain('成员 3 · 已备齐 2 · 已归档 1')
    expect(text).toContain('进行中')
  })

  it('Phase 180：项目进度的卡片**不可点击**（不新增「点卡片看详情」）', async () => {
    mocks.listProjects.mockResolvedValueOnce({ items: [projectRow()], total: 1 })
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)
    // ArchiveCompactRow 的 clickable 默认 true —— 漏传就会多出 is-clickable 与 cursor:pointer
    expect(wrapper.find('.archive-row.is-clickable').exists()).toBe(false)
    expect(wrapper.find('.archive-row').attributes('role')).toBeUndefined()
  })

  it('Phase 180：空列表显示「暂无项目」', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(0)
    expect(wrapper.text()).toContain('暂无项目')
  })

  // Phase 324（2026-12-04 用户口径）：项目下发整体下线，下发统一走「发布学年档案任务」
  it('「+ 项目下发」入口与弹窗都已移除', async () => {
    const wrapper = factory()
    await flushPromises()
    const btn = wrapper.findAll('button').find((b) => b.text().includes('项目下发'))
    expect(btn).toBeUndefined()
    const raw = source()
    expect(raw).not.toContain('dispatchVisible')
    expect(raw).not.toContain('submitDispatch')
    expect(raw).not.toContain('title="项目下发"')
  })


  it('已提交项目：有审核权显示「去审核」，点击 emit(go-review)，不显示禁用撤销', async () => {
    mocks.listProjects.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          archive_id: 519,
          title: '已提交项目',
          year: 2027,
          term: 0,
          owner_name: '教师01',
          member_count: 3,
          ready_count: 2,
          done_count: 0,
          status: 'submitted',
          project_status: 'submitted',
          deadline: '2027-06-30',
        },
      ],
      total: 1,
    })
    const wrapper = factory({ reviewArchiveIds: [519] })
    await flushPromises()
    const reviewBtn = wrapper.findAll('button').find((b) => b.text() === '去审核')
    expect(reviewBtn).toBeTruthy()
    expect(wrapper.findAll('button').some((b) => b.text() === '撤销')).toBe(false)
    await reviewBtn!.trigger('click')
    expect(wrapper.emitted('go-review')).toHaveLength(1)
  })

  it('已提交项目：无审核权显示「待审核」，不显示禁用撤销', async () => {
    mocks.listProjects.mockResolvedValueOnce({
      items: [
        {
          id: 2,
          archive_id: 520,
          title: '待审核项目',
          year: 2027,
          term: 0,
          owner_name: '教师02',
          member_count: 3,
          ready_count: 2,
          done_count: 0,
          status: 'submitted',
          project_status: 'submitted',
          deadline: '2027-06-30',
        },
      ],
      total: 1,
    })
    const wrapper = factory({ reviewArchiveIds: [] })
    await flushPromises()
    expect(wrapper.text()).toContain('待审核')
    expect(wrapper.findAll('button').some((b) => b.text() === '撤销')).toBe(false)
  })

  it('Phase 209：只在进行中给撤销；已归档 / 已撤销给删除记录', async () => {
    mocks.listProjects.mockResolvedValueOnce({
      items: [
        projectRow({ archive_id: 1, project_status: 'in_progress' }),
        projectRow({
          archive_id: 2,
          status: 'archived',
          project_status: 'archived',
          can_delete_record: true,
        }),
        projectRow({
          archive_id: 3,
          status: 'void',
          project_status: 'cancelled',
          can_delete_record: true,
        }),
        projectRow({ archive_id: 4, status: 'submitted', project_status: 'submitted' }),
        projectRow({ archive_id: 5, status: 'submitted', project_status: 'submitted' }),
      ],
      total: 5,
    })
    // 只有 4 在待审集合里 → 去审核；5 不在 → 「待审核」标签
    const wrapper = factory({ reviewArchiveIds: [4] })
    await flushPromises()

    const cards = wrapper.findAll('.archive-row')
    expect(cards).toHaveLength(5)
    const labels = (index: number) => cards[index].findAll('button').map((b) => b.text())
    expect(labels(0)).toEqual(['撤销'])
    expect(labels(1)).toEqual(['删除记录'])
    expect(labels(2)).toEqual(['删除记录'])
    expect(labels(3)).toEqual(['去审核'])
    expect(labels(4)).toEqual([])
    expect(cards[4].text()).toContain('待审核')
  })

  // Phase 306（2026-12-04 用户口径）：发布学年任务之后，列表下面要有一张结果统计表
  it('发布学年任务后，列表下方显示「发布成功」统计表', async () => {
    const wrapper = factory()
    await flushPromises()
    const setup = (wrapper.vm as unknown as { $: { setupState: Record<string, unknown> } }).$
      .setupState

    setup.annualResult = {
      year: 2027,
      total: 188,
      created: 94,
      skipped: 94,
      archive_ids: [],
      targets: [
        {
          department_id: 1,
          department_name: '医学信息学系',
          is_college: true,
          total: 94,
          existing: 94,
          missing: 0,
          created: 0,
          skipped: 94,
        },
        {
          department_id: 2,
          department_name: '计算机应用教研室',
          is_college: false,
          total: 94,
          existing: 0,
          missing: 94,
          created: 94,
          skipped: 0,
        },
      ],
    }
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('发布成功')
    expect(text).toContain('2027 学年档案任务')
    expect(text).toContain('计算机应用教研室')
    expect(text).toContain('94')
    // 收起后不再显示
    const vm = wrapper.vm as unknown as { $: { setupState: Record<string, unknown> } }
    vm.$.setupState.annualResult = null
    await flushPromises()
    expect(wrapper.text()).not.toContain('发布成功')
  })
})
