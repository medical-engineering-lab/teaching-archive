/**
 * Phase 50：项目档案工作台（ProjectArchiveBoard）纯组件测试。
 *
 * 覆盖提示词测试点 1（顶部两个选项切换）与「新增项目档案」入口；
 * 行内操作分流逻辑在 utils/projectStatus.spec.ts 验证（el-table 作用域插槽在 jsdom
 * 下不稳定，参照 TeacherArchiveTabs.spec 的做法不在表格内点按钮）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  listProjects: vi.fn(
    async (
      _params: Record<string, unknown> = {},
    ): Promise<{ items: Record<string, unknown>[]; total: number }> => ({ items: [], total: 0 }),
  ),
  getProjectDetail: vi.fn(async (_archiveId: number): Promise<Record<string, unknown>> => ({
    members: [],
  })),
}))

vi.mock('@/api/maintenance', () => ({
  listProjects: mocks.listProjects,
  createProject: vi.fn(async () => ({ archive_id: 1 })),
  getProjectDetail: mocks.getProjectDetail,
  updateProject: vi.fn(async () => ({})),
  cancelProject: vi.fn(async () => ({})),
  deleteProjectRecord: vi.fn(async () => ({ deleted: true })),
}))

vi.mock('@/api/forms', () => ({
  listForms: vi.fn(async () => []),
}))

vi.mock('@/api/organization', () => ({
  fetchUsersPage: vi.fn(async () => ({ items: [], total: 0 })),
}))

vi.mock('@/api/business', () => ({
  fetchCategoryTree: vi.fn(async () => []),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { id: 1, collegeId: 10, departmentId: 20 },
    roles: ['DEPARTMENT_ADMIN'],
  }),
}))

// UserSelect / ProjectConfigPanel 是重组件（远程搜索 / 全套配置面板），空壳替换
vi.mock('@/components/UserSelect.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/components/ProjectConfigPanel.vue', () => ({
  default: { template: '<div />', emits: ['configured'] },
}))

import ProjectArchiveBoard from '@/components/ProjectArchiveBoard.vue'

function factory() {
  return mount(ProjectArchiveBoard, {
    global: { plugins: [ElementPlus] },
  })
}

/** Phase 180：一张卡片所需的最小行数据（字段名与 `ProjectRow` 一致）。 */
function projectRow(overrides: Record<string, unknown> = {}) {
  return {
    archive_id: 11,
    project_id: 1,
    title: '项目甲',
    archive_no: 'ARC-11',
    year: 2026,
    term: 0,
    status: 'active',
    deadline: '2027-06-30',
    owner_user_id: 9,
    owner_name: '教研管理员',
    creator_name: '院系管理员',
    member_count: 3,
    ready_count: 2,
    done_count: 1,
    project_status: 'in_progress',
    ...overrides,
  }
}

/** 左栏（published_by=me）与右栏（others）分别回不同数据。 */
function mockLists(mine: Record<string, unknown>[], college: Record<string, unknown>[] = []) {
  mocks.listProjects.mockImplementation(
    async (params: Record<string, unknown> = {}) =>
      params.published_by === 'me'
        ? { items: mine, total: mine.length }
        : { items: college, total: college.length },
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockLists([], [])
})

describe('ProjectArchiveBoard 顶部两个选项', () => {
  it('渲染「我发布的项目档案」与「学院的项目档案」两个切换项', () => {
    const wrapper = factory()
    expect(wrapper.text()).toContain('我发布的项目档案')
    expect(wrapper.text()).toContain('学院的项目档案')
  })

  it('默认聚焦左栏，并按 published_by=me / others 各拉一次列表', async () => {
    const wrapper = factory()
    await vi.waitFor(() => {
      expect(mocks.listProjects).toHaveBeenCalled()
    })
    const calls = (
      mocks.listProjects.mock.calls as unknown as [{ published_by?: string }][]
    ).map((c) => c[0]?.published_by)
    expect(calls).toContain('me')
    expect(calls).toContain('others')
    expect(wrapper.text()).toContain('我发布的项目档案')
  })

  it('左栏有「新增项目档案」按钮（有 dispatch/config 权限时）', () => {
    const wrapper = factory()
    const create = wrapper.findAll('button').filter((b) => b.text().includes('新增项目档案'))
    expect(create.length).toBe(1)
  })

  /**
   * Phase 54：新增项目档案弹窗**不再出现「档案栏目」**（栏目由所选表格自动带出，
   * 无表格模式由后端兜底）。el-dialog 内容 teleport 到 body、jsdom 断言不稳定，
   * 这里直接读组件源码断言：模板里不得再出现该字段与 categoryOptions。
   */
  it('新增弹窗不再出现「档案栏目」字段', async () => {
    const wrapper = factory()
    await flushPromises()
    wrapper.unmount()

    const fs = await import('node:fs')
    const fileUrl = new URL('./ProjectArchiveBoard.vue', import.meta.url)
    const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
    const raw = fs.readFileSync(filePath, 'utf-8')
    expect(raw).toContain('新增项目档案')
    expect(raw).not.toContain('档案栏目')
    expect(raw).not.toContain('categoryOptions')
  })
})

describe('ProjectArchiveBoard 卡片化（Phase 180）', () => {
  it('两栏各 3 条 → 各 3 张卡片；列表区不再有表格', async () => {
    mockLists(
      [
        projectRow({ archive_id: 1, title: '甲' }),
        projectRow({ archive_id: 2, title: '乙' }),
        projectRow({ archive_id: 3, title: '丙' }),
      ],
      [
        projectRow({ archive_id: 4, title: '丁' }),
        projectRow({ archive_id: 5, title: '戊' }),
        projectRow({ archive_id: 6, title: '己' }),
      ],
    )
    const wrapper = factory()
    await flushPromises()

    const panes = wrapper.findAll('.board-pane')
    expect(panes).toHaveLength(2)
    expect(panes[0].findAll('.archive-row')).toHaveLength(3)
    expect(panes[1].findAll('.archive-row')).toHaveLength(3)
    // 列表区域已无表格（详情抽屉里的成员表不算）
    expect(wrapper.find('.board-pane table').exists()).toBe(false)

    const card = panes[0].findAll('.archive-row')[0].text()
    expect(card).toContain('甲')
    expect(card).toContain('2026-2027 全学年')
    expect(card).toContain('截止：2027-06-30')
    expect(card).toContain('立项人：院系管理员')
    expect(card).toContain('负责人：教研管理员')
    expect(card).toContain('进行中')
  })

  it('点卡片空白区 → 仍打开原详情（调 getProjectDetail）', async () => {
    mockLists([projectRow({ archive_id: 519 })])
    const wrapper = factory()
    await flushPromises()

    await wrapper.find('.board-pane .archive-row').trigger('click')
    expect(mocks.getProjectDetail).toHaveBeenCalledWith(519)
  })

  it('操作区点击不外溢：点操作区不会打开详情', async () => {
    mockLists([projectRow({ archive_id: 520 })])
    const wrapper = factory()
    await flushPromises()

    const card = wrapper.find('.board-pane .archive-row')
    await card.find('.archive-row__actions').trigger('click')
    expect(mocks.getProjectDetail).not.toHaveBeenCalled()
  })

  it('配置按钮文案仍由 config_status 决定（配置 / 继续配置 / 调整配置）', async () => {
    mockLists(
      [],
      [
        projectRow({
          archive_id: 11,
          config_status: 'pending_config',
          project_status: 'pending_config',
        }),
        projectRow({ archive_id: 12, config_status: 'configuring', project_status: 'in_progress' }),
        projectRow({ archive_id: 13, config_status: 'configured', project_status: 'in_progress' }),
      ],
    )
    const wrapper = factory()
    await flushPromises()

    const college = wrapper.findAll('.board-pane')[1]
    const labels = college
      .findAll('.archive-row')
      .map((card) => card.findAll('button').map((b) => b.text()))
    expect(labels[0]).toContain('配置')
    expect(labels[1]).toContain('继续配置')
    expect(labels[2]).toContain('调整配置')
  })

  it('红点口径不变：config_status=configuring 也算「待配置」', async () => {
    mockLists(
      [],
      [projectRow({ archive_id: 77, config_status: 'configuring', project_status: 'in_progress' })],
    )
    const wrapper = factory()
    await flushPromises()

    const events = wrapper.emitted('dot-state') as [{ pendingConfigIds: number[] }][]
    expect(events.length).toBeGreaterThan(0)
    expect(events[events.length - 1][0].pendingConfigIds).toContain(77)
  })

  it('空列表显示「暂无项目」', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(0)
    expect(wrapper.text()).toContain('暂无项目')
  })
})
