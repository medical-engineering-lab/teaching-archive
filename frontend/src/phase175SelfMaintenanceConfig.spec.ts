/**
 * Phase 175：「我维护的档案」→「配置我的维护档案」单教师三栏配置器。
 *
 * 用户裁决（2026-10-21）：
 * - **学院管理员与教研室管理员同一套界面、同一个组件**，配置对象固定为当前登录人，
 *   不显示教师选择；组织范围仍由后端校验，前端不按角色另造规则。
 * - 旧弹窗（主题下拉 + 表格下拉 + 「不选表格 = 仅附件」）整体下线：
 *   至少选一张表才能提交，没有仅附件路径。
 * - 只配当前学年（`listAcademicYears()` 的 `is_current && status === 1`），历史学年不出现。
 *
 * 所以这里每个用例都**跑两遍**（COLLEGE_ADMIN / DEPARTMENT_ADMIN），
 * 两边看到的行为必须一字不差。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const state = vi.hoisted(() => ({
  roles: ['COLLEGE_ADMIN'] as string[],
  profile: {
    id: 7,
    username: 'zhangguanli',
    realName: '张管理',
    collegeId: 10,
    departmentId: null as number | null,
    isSuper: false,
  },
}))

const SNAPSHOT = {
  themes: [{ theme_code: 'S1', theme_name: '教学基本建设', total: 2, blocked: 0 }],
  forms: [
    {
      form_id: 101,
      display_no: 'S1-1',
      form_name: '发展史',
      theme_code: 'S1',
      theme_name: '教学基本建设',
      status: 'UNCONFIGURED',
      can_select: true,
      blocked_reason: null,
    },
    {
      form_id: 102,
      display_no: 'S1-2',
      form_name: '学院历届负责人',
      theme_code: 'S1',
      theme_name: '教学基本建设',
      status: 'UNCONFIGURED',
      can_select: true,
      blocked_reason: null,
    },
  ],
}

const mocks = vi.hoisted(() => ({
  selfList: vi.fn(async () => ({ items: [] as Record<string, unknown>[], total: 0 })),
  selfCreate: vi.fn(
    async (_payload: Record<string, unknown>): Promise<Record<string, unknown>> => ({
      created: 1,
      items: [1],
    }),
  ),
  configOptions: vi.fn(async () => SNAPSHOT as unknown),
  academicYears: vi.fn(async () => [
    { id: 2, label: '2026-2027', start_year: 2026, end_year: 2027, is_current: true, status: 1 },
    { id: 1, label: '2024-2025', start_year: 2024, end_year: 2025, is_current: false, status: 1 },
  ]),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useRoute: () => ({ query: {}, path: '/task-center' }),
  onBeforeRouteLeave: () => undefined,
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    profile: state.profile,
    roles: state.roles,
    displayName: state.profile.realName,
    hasPermission: () => true,
  }),
}))

vi.mock('@/api/admin', () => ({
  listAcademicYears: mocks.academicYears,
}))

vi.mock('@/api/maintenance', () => ({
  listSelfAssignments: mocks.selfList,
  createSelfAssignments: mocks.selfCreate,
  cancelSelfAssignment: vi.fn(async () => ({})),
  deleteSelfAssignmentRecord: vi.fn(async () => ({})),
  updateSelfAssignment: vi.fn(async () => ({})),
  getSelfAssignmentDetail: vi.fn(async () => ({})),
  ensureArchiveForItem: vi.fn(async () => ({ archive_id: 1 })),
  startFillMaintenanceItem: vi.fn(async () => ({})),
  submitProject: vi.fn(async () => ({})),
  listProjectMembers: vi.fn(async () => []),
  listProjectAttachments: vi.fn(async () => ({ items: [], total: 0 })),
  uploadProjectAttachment: vi.fn(async () => ({})),
  deleteProjectAttachment: vi.fn(async () => ({})),
  // 选表器自己拉状态快照
  fetchMaintenanceConfigOptions: mocks.configOptions,
}))

vi.mock('@/api/forms', () => ({ listForms: vi.fn(async () => []) }))

import MyMaintenancePanel from '@/components/MyMaintenancePanel.vue'

type PanelVm = {
  selectedForms: Array<{
    form_id: number
    display_no: string
    form_name: string
    theme_code?: string | null
    theme_name?: string | null
  }>
  createVisible: boolean
  submitCreate: () => Promise<void>
  openPreview: () => void
}

function factory() {
  return mount(MyMaintenancePanel, {
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  })
}

/** 弹窗 teleport 到 body：整页文本才是「用户能看到什么」。 */
function bodyText(): string {
  return document.body.textContent ?? ''
}

async function openDialog(wrapper: ReturnType<typeof factory>): Promise<void> {
  await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
  const open = wrapper.findAll('button').find((b) => b.text().includes('配置我的维护档案'))
  expect(open, '缺少「配置我的维护档案」入口').toBeTruthy()
  await open!.trigger('click')
  await vi.waitFor(() => expect(bodyText()).toContain('配置对象：'))
}

/** 提交按钮（footer 里那个「预览并提交（N）」）。 */
function submitButton(wrapper: ReturnType<typeof factory>) {
  return wrapper.findAll('button').find((b) => b.text().includes('预览并提交'))
}

beforeEach(() => {
  document.body.innerHTML = ''
  mocks.selfList.mockClear()
  mocks.selfCreate.mockClear()
  mocks.selfCreate.mockImplementation(async () => ({ created: 1, items: [1] }))
})

afterEach(() => {
  document.body.innerHTML = ''
})

describe.each([
  ['学院管理员', 'COLLEGE_ADMIN'],
  ['教研室管理员', 'DEPARTMENT_ADMIN'],
])('Phase 175 · 我维护的档案配置器（%s）', (_label, role) => {
  beforeEach(() => {
    state.roles = [role]
    state.profile =
      role === 'COLLEGE_ADMIN'
        ? {
            id: 7,
            username: 'zhangguanli',
            realName: '张管理',
            collegeId: 10,
            departmentId: null,
            isSuper: false,
          }
        : {
            id: 21,
            username: 'shiguanli',
            realName: '李管理',
            collegeId: 10,
            departmentId: 20,
            isSuper: false,
          }
  })

  it('弹窗是「配置我的维护档案」：配置对象＝当前登录人，没有教师选择', async () => {
    const wrapper = factory()
    await openDialog(wrapper)
    const text = bodyText()
    expect(text).toContain('配置我的维护档案')
    expect(text).toContain(`配置对象：${state.profile.realName}`)
    expect(text).toContain('当前登录人')
    // 没有任何「选教师 / 选人员」控件
    expect(text).not.toContain('配置教师')
    expect(wrapper.find('.teacher-radio-list').exists()).toBe(false)
    // 旧入口整块下线
    expect(text).not.toContain('仅附件')
    expect(text).not.toContain('仅文件')
    expect(text).not.toContain('不选表格')
  })

  it('学年只读显示当前学年，历史学年不出现', async () => {
    const wrapper = factory()
    await openDialog(wrapper)
    const text = bodyText()
    expect(text).toContain('当前学年：')
    expect(text).toContain('2026-2027')
    expect(text).not.toContain('2024-2025')
  })

  it('没选表：提交按钮禁用，直接调用也不发请求', async () => {
    const wrapper = factory()
    await openDialog(wrapper)
    const button = submitButton(wrapper)
    expect(button).toBeTruthy()
    expect(button!.attributes('disabled')).toBeDefined()

    await (wrapper.vm as unknown as PanelVm).submitCreate()
    expect(mocks.selfCreate).not.toHaveBeenCalled()
  })

  it('预览：张数与按主题分组的清单一致', async () => {
    const wrapper = factory()
    await openDialog(wrapper)
    const vm = wrapper.vm as unknown as PanelVm
    vm.selectedForms = [
      { form_id: 101, display_no: 'S1-1', form_name: '发展史', theme_code: 'S1', theme_name: '教学基本建设' },
      { form_id: 102, display_no: 'S1-2', form_name: '学院历届负责人', theme_code: 'S1', theme_name: '教学基本建设' },
    ]
    await wrapper.vm.$nextTick()
    vm.openPreview()
    await vi.waitFor(() => expect(bodyText()).toContain('共选择'))
    const text = bodyText()
    expect(text).toContain('共选择')
    expect(text).toContain('2 张')
    expect(text).toContain('S1 教学基本建设（2）')
    expect(text).toContain('发展史')
    expect(text).toContain('学院历届负责人')
  })

  it('提交：一次 form_ids（非空），year 取当前学年 start_year', async () => {
    const wrapper = factory()
    await openDialog(wrapper)
    const before = mocks.selfList.mock.calls.length
    const vm = wrapper.vm as unknown as PanelVm
    vm.selectedForms = [
      { form_id: 101, display_no: 'S1-1', form_name: '发展史', theme_code: 'S1', theme_name: '教学基本建设' },
      { form_id: 102, display_no: 'S1-2', form_name: '学院历届负责人', theme_code: 'S1', theme_name: '教学基本建设' },
    ]
    await vm.submitCreate()

    expect(mocks.selfCreate).toHaveBeenCalledTimes(1)
    const payload = mocks.selfCreate.mock.calls[0][0]
    expect(payload).toMatchObject({
      year: 2026,
      term: 0,
      form_ids: [101, 102],
      deadline: null,
      required: true,
      remark: null,
    })
    // 没有人员字段 —— 配的是自己，后端按登录人取
    expect(payload).not.toHaveProperty('user_ids')
    expect(payload).not.toHaveProperty('user_id')
    // 成功后刷新列表（红点由 loadRows 内的 emitDotState 一并重算）
    expect(mocks.selfList.mock.calls.length).toBeGreaterThan(before)
  })

  it('结果：blocked 逐条给表名与原因', async () => {
    mocks.selfCreate.mockImplementationOnce(async () => ({
      created: 1,
      skipped: 0,
      blocked: 1,
      blocked_details: [
        {
          user_id: state.profile.id,
          form_id: 102,
          reason: '该表已有维护中的档案',
          archive_no: 'DA-2026-0007',
          archive_status: 'reviewing',
        },
      ],
      items: [1],
    }))
    const wrapper = factory()
    await openDialog(wrapper)
    const vm = wrapper.vm as unknown as PanelVm
    vm.selectedForms = [
      { form_id: 101, display_no: 'S1-1', form_name: '发展史', theme_code: 'S1', theme_name: '教学基本建设' },
      { form_id: 102, display_no: 'S1-2', form_name: '学院历届负责人', theme_code: 'S1', theme_name: '教学基本建设' },
    ]
    await vm.submitCreate()

    await vi.waitFor(() => expect(bodyText()).toContain('未创建（旧档案挡路）'))
    const text = bodyText()
    expect(text).toContain('学院历届负责人')
    expect(text).toContain('该表已有维护中的档案')
    expect(text).toContain('档案号 DA-2026-0007')
    expect(text).toContain('当前状态：审核中')
  })

  it('结果：请求失败如实报失败，不伪装成成功', async () => {
    mocks.selfCreate.mockImplementationOnce(async () => {
      throw new Error('网络异常')
    })
    const wrapper = factory()
    await openDialog(wrapper)
    const vm = wrapper.vm as unknown as PanelVm
    vm.selectedForms = [
      { form_id: 101, display_no: 'S1-1', form_name: '发展史', theme_code: 'S1', theme_name: '教学基本建设' },
    ]
    await vm.submitCreate()

    await vi.waitFor(() => expect(bodyText()).toContain('提交失败'))
    expect(bodyText()).toContain('网络异常')
  })
})
