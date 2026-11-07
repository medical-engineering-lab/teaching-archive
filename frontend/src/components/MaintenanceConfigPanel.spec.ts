/**
 * Phase 53：学院端「维护档案配置」范围修正 —— 组件契约。
 *
 * 覆盖：①学院端候选只含 DEPARTMENT_ADMIN（不含普通教师）②「全部」显式传
 * `role_code=DEPARTMENT_ADMIN` ③教研室端「全部」只按本室范围、不传 role_code。
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

const mocks = vi.hoisted(() => ({
  listAssignments: vi.fn(async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
    items: [],
    total: 0,
  })),
  fetchMaintenanceConfigOptions: vi.fn(),
  // Phase 172：配置器只配当前学年 —— 学年来自后端配置表，不再由前端按自然年造下拉
  listAcademicYears: vi.fn(async () => [
    {
      id: 4,
      label: '2026-2027',
      start_year: 2026,
      end_year: 2027,
      start_date: '2026-09-01',
      end_date: '2027-08-31',
      term1_start_date: '2026-09-01',
      term1_end_date: '2027-01-15',
      term1_deadline: null,
      term2_start_date: '2027-02-20',
      term2_end_date: '2027-07-10',
      term2_deadline: null,
      current_term: 1,
      is_current: true,
      status: 1,
    },
    {
      id: 3,
      label: '2025-2026',
      start_year: 2025,
      end_year: 2026,
      start_date: '2025-09-01',
      end_date: '2026-08-31',
      term1_start_date: '2025-09-01',
      term1_end_date: '2026-01-15',
      term1_deadline: null,
      term2_start_date: '2026-02-20',
      term2_end_date: '2026-07-10',
      term2_deadline: null,
      current_term: 0,
      is_current: false,
      status: 1,
    },
  ]),
  createMaintenanceAssignments: vi.fn(
    async (_payload?: { form_id?: number | null }) => ({ created: 1, items: [1] }),
  ),
  // Phase 153 C1：候选人改由**服务端按 role_code 过滤**（原先是拉 100 人再前端裁剪），
  // 故桩要像真后端一样按 role_code 过滤，否则「候选里混进普通教师」是桩的问题不是组件的。
  fetchUsersPage: vi.fn(async (params?: { role_code?: string }) => {
    const all = [
      { id: 31, username: 'da1', real_name: '室管理员甲', roles: [{ code: 'DEPARTMENT_ADMIN' }] },
      { id: 41, username: 't1', real_name: '教师甲', roles: [{ code: 'TEACHER' }] },
    ]
    const items = params?.role_code
      ? all.filter((u) => u.roles.some((r) => r.code === params.role_code))
      : all
    return { items, total: items.length }
  }),
  auth: {
    roles: ['COLLEGE_ADMIN'] as string[],
    profile: { id: 2, collegeId: 10, departmentId: null as number | null },
  },
}))

vi.mock('@/api/maintenance', () => ({
  listAssignments: mocks.listAssignments,
  fetchMaintenanceConfigOptions: mocks.fetchMaintenanceConfigOptions,
  createMaintenanceAssignments: mocks.createMaintenanceAssignments,
  getAssignmentDetail: vi.fn(async () => ({ history: [] })),
  remindAssignment: vi.fn(async () => ({ deduplicated: false })),
  reassignAssignment: vi.fn(async () => ({})),
  updateAssignmentConfig: vi.fn(async () => ({})),
  cancelAssignment: vi.fn(async () => ({})),
}))

vi.mock('@/api/organization', () => ({
  fetchUsersPage: mocks.fetchUsersPage,
  listRooms: vi.fn(async () => [{ id: 20, name: '教研室 A' }]),
}))

// 只替换学年查询，其余（类型 / 其他接口）保持真实模块
vi.mock('@/api/admin', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/admin')>()
  return { ...actual, listAcademicYears: mocks.listAcademicYears }
})

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    profile: mocks.auth.profile,
    roles: mocks.auth.roles,
    hasPermission: () => true,
  }),
}))

import MaintenanceConfigPanel from '@/components/MaintenanceConfigPanel.vue'

const STUBS = {
  // 改派弹窗里的人员下拉：本 spec 不涉及，打桩避免解析告警
  // （表格列**不能**打桩：Phase 171 配置器的行内容与状态徽标都在列插槽里）
  UserSelect: { template: '<div />' },
}

/** 取 mock 第一次调用的首个入参（请求 params）。 */
function firstArg(fn: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  return (fn.mock.calls[0]?.[0] ?? {}) as Record<string, unknown>
}

function factory(roles: string[], profile: { id: number; collegeId: number; departmentId: number | null }) {
  mocks.auth.roles = roles
  mocks.auth.profile = profile
  mocks.listAssignments.mockClear()
  mocks.fetchUsersPage.mockClear()
  return mount(MaintenanceConfigPanel, {
    attachTo: document.body,
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
}

describe('学院端维护档案配置范围', () => {
  it('候选只显示 DEPARTMENT_ADMIN，不显示普通教师', async () => {
    const wrapper = factory(['COLLEGE_ADMIN'], { id: 2, collegeId: 10, departmentId: null })
    await vi.waitFor(() => expect(mocks.fetchUsersPage).toHaveBeenCalled())
    const params = firstArg(mocks.fetchUsersPage)
    expect(params.college_id).toBe(10)
    // Phase 153 C1：角色过滤**在服务端**（原先靠前端裁剪，超过 100 人的候选会消失）
    expect(params.role_code).toBe('DEPARTMENT_ADMIN')
    const text = wrapper.text()
    expect(text).toContain('室管理员甲')
    expect(text).not.toContain('教师甲')
  })

  it('「全部」显式传 role_code=DEPARTMENT_ADMIN（不是不传参）', async () => {
    factory(['COLLEGE_ADMIN'], { id: 2, collegeId: 10, departmentId: null })
    await vi.waitFor(() => expect(mocks.listAssignments).toHaveBeenCalled())
    const params = firstArg(mocks.listAssignments)
    expect(params.role_code).toBe('DEPARTMENT_ADMIN')
    expect(params.user_id).toBeUndefined()
    // Phase 171：配置面板只拉维护档案（项目档案走项目页签）
    expect(params.maintenance_only).toBe(true)
  })

  it('教研室端候选人同样由服务端按 role_code=TEACHER 直查', async () => {
    factory(['TEACHER'], { id: 7, collegeId: 10, departmentId: 20 })
    await vi.waitFor(() => expect(mocks.fetchUsersPage).toHaveBeenCalled())
    const params = firstArg(mocks.fetchUsersPage)
    expect(params.role_code).toBe('TEACHER')
    expect(params.department_id).toBe(20)
  })
})

describe('项目类型 / 项目名（2026-10-05 新加；2026-10-17 卡片化修订）', () => {
  it('卡片显示类型标签 + 编号/名称，并按学年分组（宽表已下线）', async () => {
    mocks.listAssignments.mockResolvedValueOnce({
      items: [
        {
          assignment_id: 1,
          item_id: 11,
          item_status: 'draft',
          user_id: 31,
          user_name: '室管理员甲',
          theme_code: 'S1',
          theme_name: '教学制度',
          form_id: 11,
          display_no: 'S1-1',
          form_name: '发展史',
          year: 2026,
          term: 0,
          deadline: '2027-08-31',
          copies: 1,
          required: true,
          remark: null,
          status: 'active',
          archive_id: null,
        },
      ],
      total: 1,
    })
    const wrapper = factory(['COLLEGE_ADMIN'], { id: 2, collegeId: 10, departmentId: null })
    await vi.waitFor(() => expect(wrapper.text()).toContain('S1-1'))
    const text = wrapper.text()
    expect(text).toContain('维护档案')
    expect(text).toContain('发展史')
    expect(text).toContain('负责人：室管理员甲')
    expect(text).toContain('2026-2027 学年')
    expect(text).toContain('草稿')
    // 宽表 / 旧状态文案已下线
    expect(text).not.toContain('项目类型')
    expect(text).not.toContain('维护中')
  })

  it('撤销不留记录：配置页固定只查生效中，不再显示状态筛选', async () => {
    const wrapper = factory(['COLLEGE_ADMIN'], { id: 2, collegeId: 10, departmentId: null })
    await vi.waitFor(() => expect(mocks.listAssignments).toHaveBeenCalled())
    expect(firstArg(mocks.listAssignments).status).toBe('active')
    expect(wrapper.text()).not.toContain('已撤销')
    expect(wrapper.find('.status-select').exists()).toBe(false)
  })
})

describe('教研室端维护档案配置范围', () => {
  it('「全部」只按本室范围，不传 role_code', async () => {
    factory(['DEPARTMENT_ADMIN'], { id: 3, collegeId: 10, departmentId: 20 })
    await vi.waitFor(() => expect(mocks.listAssignments).toHaveBeenCalled())
    const params = firstArg(mocks.listAssignments)
    expect(params.role_code).toBeUndefined()
    expect(params.user_id).toBeUndefined()
    expect(firstArg(mocks.fetchUsersPage).department_id).toBe(20)
  })
})

/* ========================================================================== */
/* Phase 171 V1：三栏批量配置器                                                */
/* ========================================================================== */

const CONFIG_OPTIONS = {
  teacher_id: 31,
  teacher_name: '室管理员甲',
  college_id: 10,
  department_id: 20,
  year: 2026,
  term: 0,
  themes: [
    { theme_code: 'S1', theme_name: '教学建设', total: 2, blocked: 1 },
    { theme_code: 'S2', theme_name: '科学研究', total: 2, blocked: 1 },
  ],
  forms: [
    {
      form_id: 41,
      display_no: 'S1-1',
      form_name: '课程建设规划',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'UNCONFIGURED',
      can_select: true,
      blocked_reason: null,
      existing_archive_id: null,
      existing_archive_status: null,
      existing_item_status: null,
      deadline: null,
    },
    {
      form_id: 42,
      display_no: 'S1-2',
      form_name: '教学团队建设',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'IN_PROGRESS',
      can_select: false,
      blocked_reason: '该表已有在办维护档案，无需重复配置',
      existing_archive_id: 900,
      existing_archive_status: 'draft',
      existing_item_status: 'pending',
      deadline: '2026-12-31',
    },
    {
      form_id: 51,
      display_no: 'S2-1',
      form_name: '科研项目申报',
      theme_code: 'S2',
      theme_name: '科学研究',
      status: 'ARCHIVED',
      can_select: true,
      blocked_reason: null,
      existing_archive_id: 901,
      existing_archive_status: 'archived',
      existing_item_status: 'archived',
      deadline: '2026-06-30',
    },
    {
      form_id: 52,
      display_no: 'S2-2',
      form_name: '科研成果转化',
      theme_code: 'S2',
      theme_name: '科学研究',
      status: 'BLOCKED_DATA',
      can_select: false,
      blocked_reason: '档案已归档但仍有未完成材料，请先修复',
      existing_archive_id: 902,
      existing_archive_status: 'archived',
      existing_item_status: 'draft',
      deadline: null,
    },
  ],
}

/** 选中教师 → 点「新增配置」→ 等快照到位。 */
async function openConfigurator(options: unknown = CONFIG_OPTIONS) {
  mocks.fetchMaintenanceConfigOptions.mockResolvedValue(options)
  const wrapper = factory(['COLLEGE_ADMIN'], { id: 2, collegeId: 10, departmentId: null })
  await vi.waitFor(() => expect(mocks.fetchUsersPage).toHaveBeenCalled())
  const radio = wrapper
    .findAll('.el-radio')
    .find((item) => item.text().includes('室管理员甲'))
  expect(radio).toBeTruthy()
  await radio!.find('input').setValue(true)
  const addButton = wrapper.findAll('button').find((item) => item.text().includes('新增配置'))
  expect(addButton).toBeTruthy()
  await addButton!.trigger('click')
  await vi.waitFor(() =>
    expect(mocks.fetchMaintenanceConfigOptions).toHaveBeenCalledWith(
      expect.objectContaining({ teacher_id: 31 }),
    ),
  )
  // 等首张表渲染出来（不同夹具的首行不同，按夹具自己取）
  const firstForm = (options as { forms: { form_name: string }[] }).forms[0]?.form_name
  await vi.waitFor(() => expect(wrapper.text()).toContain(firstForm))
  return wrapper
}

function headerCheckbox(wrapper: ReturnType<typeof factory>) {
  return wrapper.find('.cfg-forms .el-table__header input[type="checkbox"]')
}

describe('Phase 171：三栏批量配置器', () => {
  it('打开即拉状态快照：主题计数、六态徽标、置灰原因都在', async () => {
    const wrapper = await openConfigurator()
    const params = firstArg(mocks.fetchMaintenanceConfigOptions)
    expect(params.teacher_id).toBe(31)
    expect(params.year).toBe(2026)
    expect(params.term).toBe(0)
    // 学院端未选教研室 → 不传目标教研室（后端按教师归属推导）
    expect(params.target_department_id).toBeNull()

    const text = wrapper.text()
    // 左栏：可选 / 总数（S1 有一张在办 → 可选 1/2）
    expect(text).toContain('可选 1/2')
    // 中栏：当前主题（S1）的表格与状态
    expect(text).toContain('课程建设规划')
    // Phase 172：UNCONFIGURED 对用户就是「可配置」
    expect(text).toContain('可配置')
    expect(text).toContain('该表已有在办维护档案，无需重复配置')
    // 不可选行被置灰（class 由 row-class-name 打上）
    expect(wrapper.findAll('.cfg-row--disabled').length).toBe(1)
  })

  it('全选只勾可选行，切主题不丢已选', async () => {
    const wrapper = await openConfigurator()
    await headerCheckbox(wrapper).setValue(true)
    await vi.waitFor(() => expect(wrapper.find('.cfg-selected').text()).toContain('已选 1 张'))
    // 置灰行（S1-2）不会被选上
    expect(wrapper.find('.cfg-selected').text()).not.toContain('教学团队建设')

    const s2 = wrapper.findAll('.cfg-theme').find((item) => item.text().includes('S2'))
    await s2!.trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('科研项目申报'))
    expect(wrapper.find('.cfg-selected').text()).toContain('已选 1 张')

    await headerCheckbox(wrapper).setValue(true)
    await vi.waitFor(() => expect(wrapper.find('.cfg-selected').text()).toContain('已选 2 张'))
    const selectedText = wrapper.find('.cfg-selected').text()
    expect(selectedText).toContain('课程建设规划')
    expect(selectedText).toContain('科研项目申报')
    expect(selectedText).not.toContain('科研成果转化')
  })

  it('搜索跨主题命中，并在中栏补「主题」列', async () => {
    const wrapper = await openConfigurator()
    await wrapper.find('.cfg-search input').setValue('转化')
    await vi.waitFor(() => expect(wrapper.text()).toContain('搜索结果（1）'))
    expect(wrapper.text()).toContain('科研成果转化')
    expect(wrapper.text()).not.toContain('课程建设规划')
    expect(wrapper.text()).toContain('科学研究')
  })

  it('预览按主题分组；逐表提交时单表失败不中断，并在结果里分开交代', async () => {
    const wrapper = await openConfigurator()
    await headerCheckbox(wrapper).setValue(true)
    const s2 = wrapper.findAll('.cfg-theme').find((item) => item.text().includes('S2'))
    await s2!.trigger('click')
    await headerCheckbox(wrapper).setValue(true)
    await vi.waitFor(() => expect(wrapper.find('.cfg-selected').text()).toContain('已选 2 张'))

    const previewButton = wrapper
      .findAll('button')
      .find((item) => item.text().includes('预览并提交'))
    await previewButton!.trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('提交前预览'))
    expect(wrapper.text()).toContain('教学建设（1）')
    expect(wrapper.text()).toContain('科学研究（1）')

    // 41 失败、51 成功：验证「逐表 try/catch」
    mocks.createMaintenanceAssignments.mockImplementation(
      async (payload?: { form_id?: number | null }) => {
        if (payload?.form_id === 41) throw new Error('网络错误')
        return { created: 1, skipped: 0, blocked: 0, items: [1] }
      },
    )

    const submitButton = wrapper
      .findAll('button')
      .find((item) => item.text().includes('确认提交 2 张'))
    await submitButton!.trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('提交结果'))
    const text = wrapper.text()
    expect(text).toContain('提交失败')
    expect(text).toContain('网络错误')
    // 第二张仍然被提交（失败没有中断循环）
    expect(mocks.createMaintenanceAssignments).toHaveBeenCalledTimes(2)
    expect(text).toContain('已生成')
  })
})

/* ========================================================================== */
/* Phase 172：配置器状态语义收口（六态 → 四态 · 只配当前学年 · 无仅附件入口）      */
/* ========================================================================== */

/**
 * 六态各一行，顺序 = 表格渲染顺序：61 可配置 / 62 上一轮结束（ARCHIVED）/
 * 63 上一轮作废（VOID）/ 64 在办 / 65 待归档 / 66 数据异常。
 *
 * ⚠️ `blocked_reason` 是**后端透传文案**，这里刻意选不含「已归档 / 未配置 / 已作废」的措辞，
 * 否则「页面不出现这三个词」的断言会被后端文案误伤（那是信息，不是状态标签）。
 */
const STATUS_OPTIONS = {
  teacher_id: 31,
  teacher_name: '室管理员甲',
  college_id: 10,
  department_id: 20,
  year: 2026,
  term: 0,
  themes: [{ theme_code: 'S1', theme_name: '教学建设', total: 6, blocked: 3 }],
  forms: [
    {
      form_id: 61,
      display_no: 'S1-1',
      form_name: '空白新表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'UNCONFIGURED',
      can_select: true,
      blocked_reason: null,
      existing_archive_id: null,
      existing_archive_status: null,
      existing_item_status: null,
      deadline: null,
    },
    {
      form_id: 62,
      display_no: 'S1-2',
      form_name: '旧周期结束的表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'ARCHIVED',
      can_select: true,
      blocked_reason: null,
      existing_archive_id: 901,
      existing_archive_status: 'archived',
      existing_item_status: 'archived',
      deadline: null,
    },
    {
      form_id: 63,
      display_no: 'S1-3',
      form_name: '旧周期作废的表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'VOID',
      can_select: true,
      blocked_reason: null,
      existing_archive_id: 902,
      existing_archive_status: 'void',
      existing_item_status: 'cancelled',
      deadline: null,
    },
    {
      form_id: 64,
      display_no: 'S1-4',
      form_name: '在办的表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'IN_PROGRESS',
      can_select: false,
      blocked_reason: '该表已有在办维护档案，无需重复配置',
      existing_archive_id: 903,
      existing_archive_status: 'draft',
      existing_item_status: 'pending',
      deadline: null,
    },
    {
      form_id: 65,
      display_no: 'S1-5',
      form_name: '未归档的表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'FINALIZED_NOT_ARCHIVED',
      can_select: false,
      blocked_reason: '该表已有未完成的维护档案，归档后再配置新周期',
      existing_archive_id: 904,
      existing_archive_status: 'submitted',
      existing_item_status: 'finalized',
      deadline: null,
    },
    {
      form_id: 66,
      display_no: 'S1-6',
      form_name: '数据不一致的表',
      theme_code: 'S1',
      theme_name: '教学建设',
      status: 'BLOCKED_DATA',
      can_select: false,
      blocked_reason: '档案状态与材料不一致，请先修复',
      existing_archive_id: 905,
      existing_archive_status: 'archived',
      existing_item_status: 'draft',
      deadline: null,
    },
  ],
}

/** 中栏某一行（按编号定位）。 */
function rowOf(wrapper: ReturnType<typeof factory>, no: string) {
  return wrapper
    .findAll('.cfg-forms .el-table__body tr')
    .find((row) => row.text().includes(no))
}

/** 一行里最后一格 = 「说明」列。 */
function rowHintOf(wrapper: ReturnType<typeof factory>, no: string): string {
  const row = rowOf(wrapper, no)
  expect(row, `找不到 ${no} 行`).toBeTruthy()
  const cells = row!.findAll('td').map((cell) => cell.text())
  return cells[cells.length - 1] ?? ''
}

describe('Phase 172：六态收敛成四态', () => {
  it('UNCONFIGURED / ARCHIVED / VOID 一律「可配置」，另三态各自独立', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const tags = wrapper.findAll('.cfg-forms .el-tag').map((tag) => tag.text())
    expect(tags).toEqual(['可配置', '可配置', '可配置', '维护中', '待归档', '不可配置'])
  })

  it('中栏不再出现「未配置 / 已归档 / 已作废」三个词，只剩四种操作状态', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const body = wrapper.find('.cfg-columns').text()
    for (const legacy of ['未配置', '已归档', '已作废']) {
      expect(body, legacy).not.toContain(legacy)
    }
    for (const label of ['可配置', '维护中', '待归档', '不可配置']) {
      expect(body, label).toContain(label)
    }
  })

  it('上一轮已结束的行：说明列是「—」，不再解释上一轮怎么结束的', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    expect(rowHintOf(wrapper, 'S1-2')).toBe('—')
    expect(rowHintOf(wrapper, 'S1-3')).toBe('—')
    const text = wrapper.find('.cfg-columns').text()
    expect(text).not.toContain('上一轮')
    expect(text).not.toContain('可开新周期')
  })

  it('维护中 / 待归档 透出后端原因；待归档无原因时给一句归档说明', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    expect(rowHintOf(wrapper, 'S1-4')).toBe('该表已有在办维护档案，无需重复配置')
    expect(rowHintOf(wrapper, 'S1-5')).toBe('该表已有未完成的维护档案，归档后再配置新周期')
  })

  it('不可配置：标签是「不可配置」，说明列展示后端给的具体原因', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const row = rowOf(wrapper, 'S1-6')
    expect(row!.text()).toContain('不可配置')
    expect(rowHintOf(wrapper, 'S1-6')).toBe('档案状态与材料不一致，请先修复')
    // 不可选 → 置灰
    expect(row!.classes()).toContain('cfg-row--disabled')
  })

  it('左栏计数带「可选」前缀，不会被读成重复数量', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const theme = wrapper.findAll('.cfg-theme').find((item) => item.text().includes('S1'))
    expect(theme!.text()).toContain('可选 3/6')
  })

  it('「仅附件档案」入口已下线（前端不再出现该按钮与文案）', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    expect(wrapper.text()).not.toContain('仅附件档案')
    const footer = wrapper.find('.cfg-footer')
    expect(footer.exists()).toBe(true)
    expect(footer.text()).not.toContain('仅附件')
  })
})

describe('Phase 172：截止日期自动兜底提示', () => {
  it('日期框 placeholder 说「留空自动设置」，下方三行说明与后端分档一致', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const input = wrapper.find('.cfg-deadline__input input')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('留空则按学年或学期结束日自动设置')

    const hint = wrapper.find('.cfg-deadline__hint').text()
    expect(hint).toContain('全学年取学年结束日')
    expect(hint).toContain('第一学期取第一学期结束日')
    expect(hint).toContain('第二学期取第二学期结束日')
  })

  it('提交预览：截止日期留空时说明按所选学年/学期结束日自动设置', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    await headerCheckbox(wrapper).setValue(true)
    const previewButton = wrapper
      .findAll('button')
      .find((item) => item.text().includes('预览并提交'))
    await previewButton!.trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('提交前预览'))
    expect(wrapper.text()).toContain('按所选学年/学期结束日自动设置')
    expect(wrapper.text()).not.toContain('按学年周期')
  })
})

describe('Phase 172：只配当前学年', () => {
  it('学年不是下拉，只读展示当前学年；历史学年不出现', async () => {
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    const head = wrapper.find('.cfg-head')
    expect(head.text()).toContain('当前学年：2026-2027')
    // 历史学年（2025-2026）不得出现在配置器顶部
    expect(head.text()).not.toContain('2025-2026')
    // 顶部不再有学年下拉（学期仍用 radio）
    expect(head.findAll('.el-select').length).toBe(0)
    expect(head.findAll('.el-radio').length).toBe(3)
  })

  it('快照与提交都用当前学年的 start_year', async () => {
    mocks.createMaintenanceAssignments.mockClear()
    const wrapper = await openConfigurator(STATUS_OPTIONS)
    // 快照：打开时按当前学年取（不是自然年兜底）
    expect(firstArg(mocks.fetchMaintenanceConfigOptions).year).toBe(2026)

    await headerCheckbox(wrapper).setValue(true)
    const previewButton = wrapper
      .findAll('button')
      .find((item) => item.text().includes('预览并提交'))
    await previewButton!.trigger('click')
    const submitButton = wrapper
      .findAll('button')
      .find((item) => item.text().includes('确认提交 3 张'))
    await submitButton!.trigger('click')
    await vi.waitFor(() => expect(mocks.createMaintenanceAssignments).toHaveBeenCalled())
    expect(mocks.createMaintenanceAssignments).toHaveBeenCalledWith(
      expect.objectContaining({ year: 2026 }),
    )
  })
})

