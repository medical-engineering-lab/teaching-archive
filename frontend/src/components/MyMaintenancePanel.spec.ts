/**
 * Phase 53：「我维护的档案」面板 —— 组件契约。
 *
 * 覆盖：①页面**没有**任何人员选择（不配下级）②列表走本人自服务接口。
 *
 * Phase 175 起，「新增维护档案」改成三栏配置器（与管理端共用 `MaintenanceFormPicker`），
 * 相关行为（不选表不能提交 / payload 非空 / 两种角色一致 / 结果四态）迁到
 * `phase175SelfMaintenanceConfig.spec.ts`，这里只留列表与本面板的旧契约。
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage, ElMessageBox } from 'element-plus'

const push = vi.fn()
const replace = vi.fn()
vi.mock('vue-router', () => ({
  useRouter: () => ({ push, replace }),
  // Phase 87 §2.3：本面板挂**同一份** ArchiveDetailDrawer，抽屉内部用 useRoute
  useRoute: () => ({ query: {} }),
  // Phase 138：抽屉内部还注册了 onBeforeRouteLeave（离开页面 / 路由的同一判定）
  onBeforeRouteLeave: () => undefined,
}))

const mocks = vi.hoisted(() => ({
  /**
   * Phase 178：本面板同时服务教研管理员与院系管理员（同组件、同接口）——
   * 角色做成可变桩，用来钉「两个角色渲染完全一致」。
   */
  adminRole: 'DEPARTMENT_ADMIN' as 'DEPARTMENT_ADMIN' | 'COLLEGE_ADMIN',
  selfList: vi.fn(async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
    items: [
      {
        assignment_id: 9,
        item_id: 8,
        item_status: 'pending',
        user_id: 3,
        user_name: '室管理员',
        theme_code: 'S1',
        theme_name: '教学制度',
        form_id: null,
        display_no: null,
        form_name: null,
        year: 2025,
        term: 1,
        deadline: null,
        copies: 1,
        required: true,
        remark: null,
        status: 'active',
        archive_id: null,
      },
    ],
    total: 1,
  })),
  selfCreate: vi.fn(async (): Promise<Record<string, unknown>> => ({ created: 1, items: [1] })),
  selfCancel: vi.fn(async () => ({ assignment_id: 9, status: 'cancelled' })),
  selfDelete: vi.fn(async () => ({ assignment_id: 9, deleted: true, archive_kept: null })),
  projectDelete: vi.fn(async () => ({ archive_id: 998, deleted: true })),
  selfUpdate: vi.fn(async () => ({ assignment_id: 9, deadline: null, remark: '' })),
  selfDetail: vi.fn(async () => ({ assignment_id: 9, history: [] })),
  selfStartFill: vi.fn(async () => ({ archive_id: 100, form_instance_id: 55, created: true })),
  projectSubmit: vi.fn(async (): Promise<Record<string, unknown>> => ({ ok: true })),
  projectMembers: vi.fn(async () => [
    { member_id: 7, user_id: 3, name: '王小明', role: 'OWNER', status: 'pending' },
  ]),
  projectAttachments: vi.fn(async () => ({ items: [], total: 0 })),
  uploadAttachment: vi.fn(async () => ({})),
  deleteAttachment: vi.fn(async () => ({})),
  ensureArchive: vi.fn(async () => ({ archive_id: 174, form_instance_id: null, created: false })),
}))

vi.mock('@/api/maintenance', () => ({
  listSelfAssignments: mocks.selfList,
  createSelfAssignments: mocks.selfCreate,
  cancelSelfAssignment: mocks.selfCancel,
  deleteSelfAssignmentRecord: mocks.selfDelete,
  deleteProjectRecord: mocks.projectDelete,
  updateSelfAssignment: mocks.selfUpdate,
  getSelfAssignmentDetail: mocks.selfDetail,
  startFillMaintenanceItem: mocks.selfStartFill,
  submitProject: mocks.projectSubmit,
  listProjectMembers: mocks.projectMembers,
  listProjectAttachments: mocks.projectAttachments,
  uploadProjectAttachment: mocks.uploadAttachment,
  deleteProjectAttachment: mocks.deleteAttachment,
  // Phase 87 §2.5：孤儿维护项按需补建档案
  ensureArchiveForItem: mocks.ensureArchive,
  // Phase 175：三栏选表器自己拉状态快照（本文件不测选表，给个空快照即可）
  fetchMaintenanceConfigOptions: vi.fn(async () => ({ forms: [], themes: [] })),
}))

// Phase 175：当前学年来自 `listAcademicYears()`（弹窗里只读展示）
vi.mock('@/api/admin', () => ({
  listAcademicYears: vi.fn(async () => [
    { id: 1, label: '2026-2027', start_year: 2026, end_year: 2027, is_current: true, status: 1 },
  ]),
}))

vi.mock('@/api/forms', () => ({
  listForms: vi.fn(async () => []),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    profile: { id: 3, realName: '室管理员', collegeId: 10, departmentId: 20 },
    // Phase 178：角色可变（教研 / 院系两个管理员走同一个组件，行为必须一致）
    roles: [mocks.adminRole],
    displayName: '室管理员',
    hasPermission: () => true,
  }),
}))

import MyMaintenancePanel from '@/components/MyMaintenancePanel.vue'

const STUBS = {
  'el-table-column': { template: '<div />' },
}

/** 取 mock 第一次调用的首个入参（请求 params / payload）。 */
function firstArg(fn: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  return (fn.mock.calls[0]?.[0] ?? {}) as Record<string, unknown>
}

function factory() {
  return mount(MyMaintenancePanel, {
    attachTo: document.body,
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
}

describe('我维护的档案面板', () => {
  it('没有「配置教师 / 下级人员」选择入口（只管自己）', async () => {
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    const text = wrapper.text()
    expect(text).toContain('我维护的档案')
    expect(text).not.toContain('配置教师')
    expect(text).not.toContain('教研室管理员')
    expect(wrapper.find('.teacher-radio-list').exists()).toBe(false)
  })

  it('列表只调本人自服务接口（无 user_id 参数）', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    expect(firstArg(mocks.selfList)).not.toHaveProperty('user_id')
  })

  it('Phase 209：删除记录只认后端能力位，项目与维护记录走各自接口', async () => {
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    const vm = wrapper.vm as unknown as {
      canDeleteRecord: (row: Record<string, unknown>) => boolean
      onDeleteRecord: (row: Record<string, unknown>) => Promise<void>
    }
    expect(vm.canDeleteRecord({ can_delete_record: false })).toBe(false)
    expect(vm.canDeleteRecord({ can_delete_record: true })).toBe(true)

    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    mocks.selfDelete.mockClear()
    mocks.projectDelete.mockClear()

    await vm.onDeleteRecord({
      assignment_id: 9,
      archive_id: 300,
      archive_type: 'MAINTENANCE',
      archive_status: 'archived',
      can_delete_record: true,
      form_name: '发展史',
    })
    expect(mocks.selfDelete).toHaveBeenCalledWith(9)

    await vm.onDeleteRecord({
      assignment_id: 10,
      archive_id: 998,
      archive_type: 'PROJECT',
      archive_status: 'void',
      can_delete_record: true,
      project_name: '发展史项目',
    })
    expect(mocks.projectDelete).toHaveBeenCalledWith(998)
    confirm.mockRestore()
  })

  it('Phase 163A：`revived` 不再驱动任何成功文案', async () => {
    const success = vi.spyOn(ElMessage, 'success')
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    const vm = wrapper.vm as unknown as {
      selectedForms: { form_id: number; display_no: string; form_name: string }[]
      submitCreate: () => Promise<void>
    }
    const picked = [{ form_id: 11, display_no: 'S1-1', form_name: '教研活动记录' }]
    vm.selectedForms = picked

    // 后端即便还带着 `revived: 1`（老形状），前端也不许再说「已恢复」
    mocks.selfCreate.mockResolvedValueOnce({ created: 0, revived: 1, skipped: 0, items: [9] })
    await vm.submitCreate()
    expect(success).not.toHaveBeenCalledWith('已恢复该维护档案（重新开始维护）')

    // 自愈（配置在、材料缺失）是独立的一档，文案是「补齐材料」
    success.mockClear()
    // 提交后勾选会被清空（弹窗收尾），第二次提交前重新选一张
    vm.selectedForms = picked
    mocks.selfCreate.mockResolvedValueOnce({ created: 0, revived: 0, repaired: 1, items: [9] })
    await vm.submitCreate()
    expect(success).toHaveBeenCalledWith('已补齐 1 张表的缺失材料')
    success.mockRestore()
  })
})

/**
 * Phase 151（2026-10-17 用户裁决）：宽表 → 「按学年分组的卡片」。
 *
 * 覆盖：①按学年分组、默认只展开当前学年；②已归档档案不出现；
 * ③学年 / 类型 / 状态三个下拉**只过滤已加载列表**；④每张卡只有一个主操作（填报 / 查看）。
 */
describe('Phase 151：学年分组卡片', () => {
  const cardRow = (over: Record<string, unknown>) => ({
    assignment_id: 91,
    item_id: 81,
    item_status: 'pending',
    user_id: 3,
    user_name: '室管理员',
    theme_code: 'S1',
    theme_name: '教学制度',
    form_id: 11,
    display_no: null,
    form_name: null,
    year: 2026,
    term: 0,
    deadline: '2027-08-31',
    copies: 1,
    required: true,
    remark: null,
    status: 'active',
    archive_id: 300,
    archive_type: 'MAINTENANCE',
    ...over,
  })

  const CARD_ROWS = [
    cardRow({ assignment_id: 91, item_id: 81, item_status: 'draft', display_no: 'S1-1', form_name: '发展史' }),
    cardRow({ assignment_id: 92, item_id: 82, item_status: 'finalized', display_no: 'S2-2', form_name: '集体备课' }),
    cardRow({
      assignment_id: 93,
      item_id: 83,
      item_status: 'archived',
      year: 2025,
      display_no: 'S3-3',
      form_name: '已归档档案',
    }),
  ]

  it('按学年分组、默认只展开当前学年；已归档行不渲染', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: CARD_ROWS, total: CARD_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('2026-2027 学年'))
    const text = wrapper.text()
    // 当前学年（2026）展开 → 卡片可见
    expect(text).toContain('发展史')
    expect(text).toContain('集体备课')
    // 已归档档案（2025）直接不下发到列表
    expect(text).not.toContain('已归档档案')
    expect(text).not.toContain('2025-2026 学年')
  })

  it('卡片操作区只放配置类操作（撤销 / 删除记录），档案类操作点卡片进详情', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: CARD_ROWS, total: CARD_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('发展史'))
    // Phase 152：草稿 / 已提交行都不再给「填报 / 查看」按钮 —— 那是档案类操作（详情页）
    const labels = wrapper.findAll('.archive-row__actions button').map((b) => b.text())
    expect(labels).not.toContain('填报')
    expect(labels).not.toContain('查看')
    expect(labels).toContain('撤销')
    // 卡片本身可点（进详情抽屉）
    expect(wrapper.findAll('.archive-row.is-clickable').length).toBeGreaterThan(0)
  })

  it('状态下拉只过滤已加载列表（不再把 status 塞进请求参数）', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: CARD_ROWS, total: CARD_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('发展史'))
    expect(firstArg(mocks.selfList)).not.toHaveProperty('status')
    expect(firstArg(mocks.selfList)).not.toHaveProperty('term')
    const vm = wrapper.vm as unknown as { stateFilter: string }
    vm.stateFilter = 'finalized'
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('集体备课')
    expect(wrapper.text()).not.toContain('发展史')
  })
})

/**
 * Phase 92 §I.3（候选 A）：我是成员的**项目档案**下「未派发」的材料是**合成行**
 * （`assignment_id == null`）—— 没有 `maintenance_assignment` 记录。
 * 「撤销」依赖 `assignment_id` → 必须隐藏；项目删除走 `archive_id`，
 * 但仍只认后端 `can_delete_record`，合成行默认不放行。
 *
 * ⚠️ 2026-10-13 用户裁决：「查看」入口已随操作列下线（改为**行点击 → 档案详情抽屉**），
 * 其弹窗与分发函数**整块删除**，故原先钉「合成行点查看不调详情接口」的用例一并删除。
 */
describe('Phase 92 §I.3（候选 A）：合成行（assignment_id == null）', () => {
  /** 合成行：项目档案下未派发的材料。 */
  const SYNTHETIC_ROW = {
    assignment_id: null,
    item_id: 251,
    item_status: 'draft',
    user_id: 157,
    user_name: '协作人',
    theme_code: 'S1',
    theme_name: '教学制度',
    form_id: 88,
    display_no: 'S1-1',
    form_name: '教研活动记录',
    year: 2026,
    term: 1,
    deadline: null,
    copies: 1,
    required: false,
    remark: null,
    status: 'draft',
    archive_id: 261,
    archive_type: 'PROJECT',
    member_role: 'OWNER',
    project_name: '课程建设项目',
    owner_name: '项目负责人',
  }

  it('判定位：合成行不可撤销；删除记录仍只认后端能力位', async () => {
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    const vm = wrapper.vm as unknown as {
      canOperateAssignment: (row: Record<string, unknown>) => boolean
      canDeleteRecord: (row: Record<string, unknown>) => boolean
    }
    expect(vm.canOperateAssignment({ assignment_id: null })).toBe(false)
    expect(vm.canOperateAssignment({ assignment_id: 9 })).toBe(true)
    expect(vm.canDeleteRecord({ ...SYNTHETIC_ROW, can_delete_record: false })).toBe(false)
  })

  it('合成行点「撤销」：不发请求（双保险）', async () => {
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    mocks.selfCancel.mockClear()
    mocks.selfDelete.mockClear()
    mocks.projectDelete.mockClear()
    const vm = wrapper.vm as unknown as {
      onCancel: (row: Record<string, unknown>) => Promise<void>
      onDeleteRecord: (row: Record<string, unknown>) => Promise<void>
    }
    await vm.onCancel(SYNTHETIC_ROW)
    await vm.onDeleteRecord(SYNTHETIC_ROW)
    expect(mocks.selfCancel).not.toHaveBeenCalled()
    expect(mocks.selfDelete).not.toHaveBeenCalled()
    expect(mocks.projectDelete).not.toHaveBeenCalled()
  })
})

/**
 * Phase 178：档案类型改成**显式三段筛选**（`全部 / 维护档案 / 项目档案`）。
 *
 * 覆盖：①三段出现、原来的「请选择」弱入口消失；②个人只显示个人（含 `archive_type`
 * 为 null 的老数据）、项目只显示项目；③与学年 + 状态组合；④切筛选**不再调接口**；
 * ⑤教研管理员与院系管理员渲染完全一致。
 */
describe('Phase 178：档案类型三段筛选', () => {
  const typeRow = (over: Record<string, unknown>) => ({
    assignment_id: 300,
    item_id: 200,
    item_status: 'draft',
    user_id: 3,
    user_name: '室管理员',
    theme_code: 'S1',
    theme_name: '教学制度',
    form_id: 11,
    display_no: 'S1-1',
    form_name: '发展史',
    year: 2026,
    term: 0,
    deadline: null,
    copies: 1,
    required: true,
    remark: null,
    status: 'active',
    archive_id: 500,
    archive_type: 'MAINTENANCE',
    ...over,
  })

  /** 三条 2026 行：个人 / 老数据（`archive_type` 为 null）/ 项目。 */
  const TYPE_ROWS = [
    typeRow({ assignment_id: 301, item_id: 201, form_name: '个人A' }),
    typeRow({ assignment_id: 302, item_id: 202, form_name: '个人B老数据', archive_type: null }),
    typeRow({
      assignment_id: 303,
      item_id: 203,
      form_name: null,
      archive_type: 'PROJECT',
      project_name: '课程建设项目',
    }),
  ]

  /** 取三段按钮的可见文案（把换行/缩进折成单个空格）。 */
  function typeTabs(wrapper: ReturnType<typeof factory>): string[] {
    return wrapper
      .findAll('.archive-type-filter [role="tab"]')
      .map((tab) => tab.text().replace(/\s+/g, ' '))
  }

  it('出现三段筛选且不再有「请选择」；计数按已加载列表算', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: TYPE_ROWS, total: TYPE_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('个人A'))
    expect(typeTabs(wrapper)).toEqual(['全部 (3)', '维护档案 (2)', '项目档案 (1)'])
    // 原来的类型 el-select 空值显示「请选择」—— 这个弱入口必须消失
    expect(wrapper.text()).not.toContain('请选择')
    // 默认「全部」：个人与项目同屏
    expect(wrapper.text()).toContain('个人A')
    expect(wrapper.text()).toContain('课程建设项目')
  })

  it('选「维护档案」只留个人（`archive_type` 为 null 的老数据也算个人）', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: TYPE_ROWS, total: TYPE_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('个人A'))
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'personal'
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('个人A')
    expect(wrapper.text()).toContain('个人B老数据')
    expect(wrapper.text()).not.toContain('课程建设项目')
  })

  it('选「项目档案」只留项目', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: TYPE_ROWS, total: TYPE_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('个人A'))
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'project'
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('课程建设项目')
    expect(wrapper.text()).not.toContain('个人A')
    expect(wrapper.text()).not.toContain('个人B老数据')
  })

  it('学年 + 状态 + 类型可组合，计数随学年 / 状态联动', async () => {
    const rows = [
      typeRow({ assignment_id: 311, item_id: 211, form_name: '个人草稿', item_status: 'draft' }),
      typeRow({
        assignment_id: 312,
        item_id: 212,
        form_name: null,
        project_name: '当年项目',
        archive_type: 'PROJECT',
        item_status: 'finalized',
      }),
      typeRow({
        assignment_id: 313,
        item_id: 213,
        form_name: null,
        project_name: '往年项目',
        archive_type: 'PROJECT',
        item_status: 'draft',
        year: 2025,
      }),
    ]
    mocks.selfList.mockResolvedValueOnce({ items: rows, total: rows.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('个人草稿'))
    const vm = wrapper.vm as unknown as {
      typeFilter: string
      yearFilter: number | null
      stateFilter: string
    }

    // 不限学年：3 条（2025 那一组默认收起，但计数按全体算）
    expect(typeTabs(wrapper)).toEqual(['全部 (3)', '维护档案 (1)', '项目档案 (2)'])

    // 限定 2026 → 计数联动
    vm.yearFilter = 2026
    await wrapper.vm.$nextTick()
    expect(typeTabs(wrapper)).toEqual(['全部 (2)', '维护档案 (1)', '项目档案 (1)'])
    expect(wrapper.text()).not.toContain('往年项目')

    // 再叠类型：只剩当年的项目
    vm.typeFilter = 'project'
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('当年项目')
    expect(wrapper.text()).not.toContain('个人草稿')

    // 再叠状态：项目是已提交，草稿状态下应一份都不剩
    vm.stateFilter = 'draft'
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).not.toContain('当年项目')
    expect(wrapper.text()).toContain('没有符合筛选条件的档案')
  })

  it('切换类型筛选不重新请求接口（纯前端过滤）', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: TYPE_ROWS, total: TYPE_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('个人A'))
    const before = mocks.selfList.mock.calls.length
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'personal'
    await wrapper.vm.$nextTick()
    vm.typeFilter = 'project'
    await wrapper.vm.$nextTick()
    expect(mocks.selfList.mock.calls.length).toBe(before)
  })

  it('教研管理员与院系管理员渲染完全一致（同一组件、不按角色分叉）', async () => {
    const render = async (role: 'DEPARTMENT_ADMIN' | 'COLLEGE_ADMIN') => {
      mocks.adminRole = role
      mocks.selfList.mockResolvedValueOnce({ items: TYPE_ROWS, total: TYPE_ROWS.length })
      const wrapper = factory()
      await vi.waitFor(() => expect(wrapper.text()).toContain('个人A'))
      const snapshot = {
        tabs: typeTabs(wrapper),
        cards: wrapper.findAll('.archive-row').map((row) => row.text().replace(/\s+/g, ' ')),
        // 卡片标题行里的 el-tag 就是类型标签（本面板没有 detailExtra 插槽；
        // el-tag 外层有 transition，所以用后代选择器而不是 `>`）
        typeLabels: wrapper.findAll('.archive-row__title .el-tag').map((el) => el.text()),
      }
      wrapper.unmount()
      return snapshot
    }

    const asDepartment = await render('DEPARTMENT_ADMIN')
    const asCollege = await render('COLLEGE_ADMIN')
    expect(asCollege).toEqual(asDepartment)
    // 卡片类型标签也已从「个人档案」改成「维护档案」，与筛选文案同源
    expect(asDepartment.typeLabels).toContain('维护档案')
    expect(asDepartment.typeLabels).toContain('项目档案')
    expect(asDepartment.typeLabels).not.toContain('个人档案')
    mocks.adminRole = 'DEPARTMENT_ADMIN'
  })
})
