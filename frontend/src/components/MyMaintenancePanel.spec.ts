/**
 * Phase 53：「我维护的档案」面板 —— 组件契约。
 *
 * 覆盖：①页面**没有**任何人员选择（不配下级）②列表走本人自服务接口。
 *
 * Phase 175 起，「新增维护档案」改成三栏配置器（与管理端共用 `MaintenanceFormPicker`），
 * 相关行为（不选表不能提交 / payload 非空 / 两种角色一致 / 结果四态）迁到
 * `phase175SelfMaintenanceConfig.spec.ts`（Phase 239 已随自配置入口一并删除），
 * 这里只留列表与本面板的契约。
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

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

describe('维护档案面板', () => {
  it('没有「配置教师 / 下级人员」选择入口（只管自己）', async () => {
    const wrapper = factory()
    await vi.waitFor(() => expect(mocks.selfList).toHaveBeenCalled())
    const text = wrapper.text()
    expect(text).toContain('维护档案')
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

  it('按学年分组、默认只展开当前学年（Phase 239：归档行不再被剔除）', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: CARD_ROWS, total: CARD_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('2026-2027 学年'))
    const text = wrapper.text()
    // 当前学年（2026）展开 → 卡片可见
    expect(text).toContain('发展史')
    expect(text).toContain('集体备课')
    // Phase 239 推翻 Phase 150 在本页的口径：归档行也要下发（否则「已归档」卡永远是 0）
    expect(firstArg(mocks.selfList)).toMatchObject({ include_archived: true })
    // 应报 = 待填报 2 + 已归档 1，四个数字都在卡上
    expect(text).toContain('应报')
    expect(text).toContain('待填报')
    expect(text).toContain('审核中')
    expect(text).toContain('已归档')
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

  it('状态统计卡只过滤已加载列表（纯前端，不把状态塞进请求参数）', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: CARD_ROWS, total: CARD_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('发展史'))
    expect(firstArg(mocks.selfList)).not.toHaveProperty('status')
    expect(firstArg(mocks.selfList)).not.toHaveProperty('term')

    // 点「已归档」→ 只剩归档那一行，且它所在学年组要自动展开（否则点了看不到东西）
    const vm = wrapper.vm as unknown as { selectStat: (key: string) => void }
    vm.selectStat('archived')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('已归档档案')
    expect(wrapper.text()).not.toContain('发展史')
    expect(wrapper.text()).not.toContain('集体备课')

    // 点回「应报」→ 三行都回来
    vm.selectStat('all')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('发展史')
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
describe('Phase 239：状态统计卡（应报 / 待填报 / 审核中 / 已归档）', () => {
  const statRow = (over: Record<string, unknown>) => ({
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
    status: 'draft',
    archive_id: 500,
    archive_status: null,
    archive_type: 'MAINTENANCE',
    ...over,
  })

  /** 四条：草稿 / 审核中（项目）/ 当年已归档 / 往年已归档。 */
  const STAT_ROWS = [
    statRow({ assignment_id: 301, item_id: 201, form_name: '草稿甲', item_status: 'draft' }),
    statRow({
      assignment_id: 302,
      item_id: 202,
      form_name: null,
      project_name: '在审项目',
      archive_type: 'PROJECT',
      item_status: 'submitted',
      status: 'submitted',
      archive_status: 'submitted',
    }),
    statRow({
      assignment_id: 303,
      item_id: 203,
      form_name: '归档丙',
      item_status: 'archived',
      status: 'archived',
      archive_status: 'archived',
    }),
    statRow({
      assignment_id: 304,
      item_id: 204,
      form_name: '往年归档丁',
      year: 2025,
      item_status: 'archived',
      status: 'archived',
      archive_status: 'archived',
    }),
  ]

  function statCards(wrapper: ReturnType<typeof factory>) {
    return wrapper.findAll('.stat-bar .stat-cell').map((el) => ({
      label: el.find('.stat-label').text(),
      count: el.find('.stat-value').text(),
    }))
  }

  it('四张卡都在；类型三段筛选已撤掉', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
    expect(statCards(wrapper)).toEqual([
      { label: '应报', count: '4' },
      { label: '待填报', count: '1' },
      { label: '审核中', count: '1' },
      { label: '已归档', count: '2' },
    ])
    // 用户要「去掉 维护档案 / 项目档案 选项」——这两段按钮不许再出现
    expect(wrapper.find('.archive-type-filter').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('请选择')
  })

  it('点「待填报」只留草稿行', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
    const vm = wrapper.vm as unknown as { selectStat: (key: string) => void }
    vm.selectStat('todo')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('草稿甲')
    expect(wrapper.text()).not.toContain('在审项目')
    expect(wrapper.text()).not.toContain('归档丙')
    // 卡片状态文案仍是「草稿」，不是把整页都写成「待填报」
    expect(wrapper.text()).toContain('草稿')
  })

  it('点「审核中」只留在审行，且状态标签是「审核中」而不是「草稿」', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
    const vm = wrapper.vm as unknown as { selectStat: (key: string) => void }
    vm.selectStat('reviewing')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('在审项目')
    expect(wrapper.text()).not.toContain('草稿甲')
    // `maintenanceCardState` 只有 4 态，会把 submitted 归成「草稿」—— Phase 239 用桶取文案修掉了
    expect(wrapper.findAll('.archive-row__side .el-tag').map((el) => el.text())).toContain('审核中')
  })

  it('点「已归档」只留归档行（含往年），并自动展开它所在的学年组', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
    // 往年那一组默认收起
    expect(wrapper.text()).not.toContain('往年归档丁')
    const vm = wrapper.vm as unknown as { selectStat: (key: string) => void }
    vm.selectStat('archived')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('归档丙')
    expect(wrapper.text()).not.toContain('草稿甲')
    expect(wrapper.text()).not.toContain('在审项目')

    // 往年那一组默认收起 → 手动展开后也应可见（切桶会重置展开态到当前学年）
    const past = wrapper
      .findAll('.year-group__title')
      .find((btn) => btn.text().includes('2025-2026'))
    expect(past, '缺少 2025-2026 学年分组').toBeTruthy()
    await past!.trigger('click')
    expect(wrapper.text()).toContain('往年归档丁')
  })

  it('学年筛选联动计数，切卡不重新请求接口', async () => {
    mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
    const before = mocks.selfList.mock.calls.length
    const vm = wrapper.vm as unknown as {
      yearFilter: number | null
      selectStat: (key: string) => void
    }

    vm.yearFilter = 2026
    await wrapper.vm.$nextTick()
    expect(statCards(wrapper)).toEqual([
      { label: '应报', count: '3' },
      { label: '待填报', count: '1' },
      { label: '审核中', count: '1' },
      { label: '已归档', count: '1' },
    ])

    vm.selectStat('archived')
    await wrapper.vm.$nextTick()
    expect(mocks.selfList.mock.calls.length).toBe(before)
  })

  it('教研管理员与院系管理员渲染完全一致（同一组件、不按角色分叉）', async () => {
    const render = async (role: 'DEPARTMENT_ADMIN' | 'COLLEGE_ADMIN') => {
      mocks.adminRole = role
      mocks.selfList.mockResolvedValueOnce({ items: STAT_ROWS, total: STAT_ROWS.length })
      const wrapper = factory()
      await vi.waitFor(() => expect(wrapper.text()).toContain('草稿甲'))
      const snapshot = {
        cards: statCards(wrapper),
        rows: wrapper.findAll('.archive-row').map((row) => row.text().replace(/\s+/g, ' ')),
        typeLabels: wrapper.findAll('.archive-row__title .el-tag').map((el) => el.text()),
      }
      wrapper.unmount()
      return snapshot
    }

    const asDepartment = await render('DEPARTMENT_ADMIN')
    const asCollege = await render('COLLEGE_ADMIN')
    expect(asCollege).toEqual(asDepartment)
    expect(asDepartment.typeLabels).toContain('维护档案')
    expect(asDepartment.typeLabels).toContain('项目档案')
    expect(asDepartment.typeLabels).not.toContain('个人档案')
    mocks.adminRole = 'DEPARTMENT_ADMIN'
  })
})
