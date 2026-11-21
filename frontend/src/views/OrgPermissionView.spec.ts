/**
 * Phase 54：组织页签文案 —— 学院管理员端显示「成员」，教研室管理员端仍显示「本教研室成员」。
 *
 * 只验证页签文案（不挂载真实的组织 / 人员表格，这里用空壳替换）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  tree: [] as unknown[],
  fetchTree: vi.fn(async (): Promise<unknown[]> => []),
}))

vi.mock('@/api/organization', () => ({
  fetchDepartmentTree: mocks.fetchTree,
}))

/** Phase 60：捕获订阅回调，验证「收到 org-users 事件 → 重拉组织树」。 */
const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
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

vi.mock('@/views/OrganizationView.vue', () => ({
  default: {
    name: 'OrganizationViewStub',
    props: ['initialTab', 'collegeId', 'readOnlyOrg', 'showSearch'],
    template: '<div class="org-stub" />',
  },
}))
/**
 * Phase 179：人员列表要能被断言「收到了什么 props」（`show-search` / 组织 id），
 * 所以 stub 必须声明 props + name —— 否则 `findComponent` 找不到，也读不到 props。
 */
vi.mock('@/views/UsersView.vue', () => ({
  default: {
    name: 'UsersViewStub',
    props: ['collegeId', 'departmentId', 'searchKeyword', 'showSearch'],
    template: '<div class="users-stub" />',
  },
}))

const QUERY = vi.hoisted(() => ({ value: {} as Record<string, string> }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: QUERY.value }),
  useRouter: () => ({ replace: vi.fn(async () => undefined) }),
}))

const ROLES = { value: ['TEACHER'] as string[] }

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    roles: ROLES.value,
    profile: { id: 1, collegeId: 10, departmentId: 20 },
    hasPermission: () => true,
    displayName: '我',
  }),
}))

import OrgPermissionView from '@/views/OrgPermissionView.vue'

function factory(roles: string[]) {
  ROLES.value = roles
  return mount(OrgPermissionView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  mocks.fetchTree.mockImplementation(async () => mocks.tree)
  mocks.fetchTree.mockClear()
  mocks.tree = []
  QUERY.value = {}
  rt.topics = {}
  rt.ready = []
})

/** 一个「学院 → 教研室」树：子节点故意不带 parent_id（复现后端旧载荷）。 */
const TREE_WITH_NULL_PARENT = [
  {
    id: 1,
    parent_id: null,
    name: '计算机学院',
    code: 'C1',
    type: 'COLLEGE',
    status: 1,
    children: [
      { id: 3, parent_id: null, name: '软件教研室', code: 'R1', type: 'ROOM', status: 1 },
    ],
  },
]

describe('OrgPermissionView 点组织树筛选人员', () => {
  it('子节点 parent_id 缺失时也能定位到所属学院（不能拿教研室 id 当学院 id）', async () => {
    mocks.tree = TREE_WITH_NULL_PARENT
    const wrapper = factory(['COLLEGE_ADMIN'])
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      onNodeClick: (node: Record<string, unknown>) => void
      selectedCollegeId: number | null
      selectedDepartmentId: number | null
      activeTab: string
    }
    vm.onNodeClick({ id: 3, parent_id: null, type: 'ROOM', name: '软件教研室' })
    expect(vm.selectedCollegeId).toBe(1)
    expect(vm.selectedDepartmentId).toBe(3)
    expect(vm.activeTab).toBe('members')
    mocks.tree = []
  })

  it('点学院 → 组织页签、只看本院、清空教研室条件', async () => {
    mocks.tree = TREE_WITH_NULL_PARENT
    const wrapper = factory(['COLLEGE_ADMIN'])
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      onNodeClick: (node: Record<string, unknown>) => void
      selectedCollegeId: number | null
      selectedDepartmentId: number | null
      activeTab: string
    }
    vm.onNodeClick({ id: 1, parent_id: null, type: 'COLLEGE', name: '计算机学院' })
    expect(vm.selectedCollegeId).toBe(1)
    expect(vm.selectedDepartmentId).toBeNull()
    expect(vm.activeTab).toBe('org')
    mocks.tree = []
  })
})

describe('OrgPermissionView 页签文案', () => {
  it('学院管理员端显示「成员」，不再显示「本教研室成员」', async () => {
    const wrapper = factory(['COLLEGE_ADMIN'])
    await flushPromises()
    expect(wrapper.text()).toContain('成员')
    expect(wrapper.text()).not.toContain('本教研室成员')
  })

  it('教研室管理员端不再有页签文案（Phase 179 已瘦身为纯人员列表）', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    expect(wrapper.text()).not.toContain('本教研室成员')
    expect(wrapper.text()).not.toContain('组织信息')
  })

  it('教师端仍显示「本教研室成员」（只在教研室上下文里看人）', async () => {
    const wrapper = factory(['TEACHER'])
    await flushPromises()
    expect(wrapper.text()).toContain('本教研室成员')
  })
})

describe('Phase 179：纯教研管理员的人员页瘦身', () => {
  /** 页面上的三个控件：统一搜索卡 / 组织树 / 页签。 */
  function controls(wrapper: ReturnType<typeof factory>) {
    return {
      search: wrapper.find('.search-bar').exists(),
      tree: wrapper.find('.el-tree').exists(),
      tabs: wrapper.find('.el-tabs').exists(),
      users: wrapper.findComponent({ name: 'UsersViewStub' }).exists(),
    }
  }

  it('只有人员列表：搜索卡 / 组织树 / 页签全部不渲染', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    expect(controls(wrapper)).toEqual({ search: false, tree: false, tabs: false, users: true })
  })

  it('不再请求 /departments/tree（组织树是纯噪声，别为它白付一次请求）', async () => {
    factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    expect(mocks.fetchTree).not.toHaveBeenCalled()
  })

  it('人员列表拿到登录态组织 + 关闭自带搜索框', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    const users = wrapper.findComponent({ name: 'UsersViewStub' })
    expect(users.props('showSearch')).toBe(false)
    expect(users.props('collegeId')).toBe(10)
    expect(users.props('departmentId')).toBe(20)
  })

  it('旧链接 ?tab=org 回落到人员（没有页签可切）', async () => {
    QUERY.value = { tab: 'org' }
    const wrapper = factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    expect((wrapper.vm as unknown as { activeTab: string }).activeTab).toBe('members')
  })

  it('学院管理员保持完整形态：组织树 + 页签；搜索收归超管（搜索卡与子视图搜索框都不给）', async () => {
    // 2026-11-18（用户裁决）：搜索功能仅超管可见 —— 学院管理员只浏览不搜索。
    const wrapper = factory(['COLLEGE_ADMIN'])
    await flushPromises()
    expect(controls(wrapper)).toEqual({ search: false, tree: true, tabs: true, users: true })
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(false)
    expect(wrapper.findComponent({ name: 'OrganizationViewStub' }).props('showSearch')).toBe(false)
  })

  it('多角色账号（教研 + 学院）不算纯教研，保持完整形态（树 + 页签，仍无搜索）', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN'])
    await flushPromises()
    expect(controls(wrapper)).toEqual({ search: false, tree: true, tabs: true, users: true })
  })

  it('实时刷新：纯教研收到 org-users 事件也不重拉组织树', async () => {
    factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    await vi.waitFor(() => expect(rt.topics['org-users']).toBeTruthy())
    mocks.fetchTree.mockClear()
    rt.topics['org-users']()
    rt.ready.forEach((handler) => handler())
    await flushPromises()
    expect(mocks.fetchTree).not.toHaveBeenCalled()
  })
})

describe('2026-11-18：搜索功能仅超管可见（用户裁决）', () => {
  it('超管：统一搜索卡在，两个子视图都收到 showSearch=true', async () => {
    const wrapper = factory(['SUPER_ADMIN'])
    await flushPromises()
    expect(wrapper.find('.search-bar').exists()).toBe(true)
    // 两个页签内容都会挂载（el-tab-pane 非 lazy），OrganizationView / UsersView 各一个实例
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(true)
    expect(wrapper.findComponent({ name: 'OrganizationViewStub' }).props('showSearch')).toBe(true)
  })

  it('学院管理员：搜索卡不渲染，子视图 showSearch=false', async () => {
    const wrapper = factory(['COLLEGE_ADMIN'])
    await flushPromises()
    expect(wrapper.find('.search-bar').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(false)
    expect(wrapper.findComponent({ name: 'OrganizationViewStub' }).props('showSearch')).toBe(false)
  })

  it('教师：同样只浏览不搜索', async () => {
    const wrapper = factory(['TEACHER'])
    await flushPromises()
    expect(wrapper.find('.search-bar').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(false)
    expect(wrapper.findComponent({ name: 'OrganizationViewStub' }).props('showSearch')).toBe(false)
  })

  it('多角色（教研 + 学院）不是超管，也不给搜索', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN'])
    await flushPromises()
    expect(wrapper.find('.search-bar').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(false)
    expect(wrapper.findComponent({ name: 'OrganizationViewStub' }).props('showSearch')).toBe(false)
  })

  it('纯教研分支的人员列表保持 showSearch=false（既有瘦身不受影响）', async () => {
    const wrapper = factory(['DEPARTMENT_ADMIN'])
    await flushPromises()
    expect(wrapper.find('.search-bar').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'UsersViewStub' }).props('showSearch')).toBe(false)
  })
})

describe('OrgPermissionView 实时刷新（Phase 60 / P2-2）', () => {
  it('订阅 org-users，收到事件后重拉组织树；重连时补拉', async () => {
    mocks.tree = TREE_WITH_NULL_PARENT
    factory(['COLLEGE_ADMIN'])
    await flushPromises()
    await vi.waitFor(() => expect(rt.topics['org-users']).toBeTruthy())

    mocks.fetchTree.mockClear()
    rt.topics['org-users']()
    await vi.waitFor(() => expect(mocks.fetchTree).toHaveBeenCalled())

    mocks.fetchTree.mockClear()
    rt.ready.forEach((handler) => handler())
    await vi.waitFor(() => expect(mocks.fetchTree).toHaveBeenCalled())
    mocks.tree = []
  })
})
