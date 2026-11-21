/**
 * Phase 179：人员列表的两处改造。
 *
 * ```text
 * ① `showSearch=false`（教研管理员的人员页由 OrgPermissionView 接管上下文，不再给第二个搜索框）
 * ② 「所属学院 / 教研室」列只给学院管理员与超管（教研 / 教师端是常量列，纯占宽）
 * ```
 *
 * 组织列的数据来自 `UserRead` 既有的 `college_name` / `department_name`（**无后端改动**），
 * 所以这里同时钉住「列不存在」与「路径文案的四种形态」——
 * 缺教研室时不能把空白拼成 `法学院 / `，也不能在两者都缺时留白。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const auth = vi.hoisted(() => ({
  roles: ['COLLEGE_ADMIN'] as string[],
  dataScope: 'COLLEGE' as string,
  profile: {
    id: 1,
    collegeId: 10,
    departmentId: null as number | null,
    isSuper: false,
  },
  hasPermission: (_code: string): boolean => true,
}))

vi.mock('@/stores/auth', () => ({ useAuthStore: () => auth }))

const orgApi = vi.hoisted(() => ({
  fetchUsersPage: vi.fn(),
  listColleges: vi.fn(async () => [] as unknown[]),
  listRooms: vi.fn(async () => [] as unknown[]),
  getUserRoleIds: vi.fn(async () => [] as number[]),
  getEffectivePermissions: vi.fn(),
  getUserScopes: vi.fn(),
  replaceUserScopes: vi.fn(),
}))

vi.mock('@/api/organization', () => orgApi)

const adminApi = vi.hoisted(() => ({
  createUser: vi.fn(),
  updateUser: vi.fn(),
  setUserStatus: vi.fn(),
  replaceUserRoles: vi.fn(),
  resetUserPassword: vi.fn(),
  deleteUser: vi.fn(),
  exportUsers: vi.fn(),
  importUsers: vi.fn(),
  downloadImportTemplate: vi.fn(),
  listRoles: vi.fn(async () => [] as unknown[]),
  getPasswordPolicy: vi.fn(async () => ({ password_min_length: 10 })),
}))

vi.mock('@/api/admin', () => adminApi)

// 下载会碰 URL.createObjectURL（jsdom 未实现），这里只关心「是否被调用」。
// Phase 186：`fileNameFromHeader` 必须用**真实现** —— `api/admin.ts` 现在靠它从
// Content-Disposition 解文件名，整体 mock 掉会让导出名恒等于模板名。
vi.mock('@/utils/download', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/download')>()
  return { ...actual, saveBlob: vi.fn() }
})

const notify = vi.hoisted(() => ({ notifyError: vi.fn() }))
vi.mock('@/utils/notify', () => notify)

import UsersView from '@/views/UsersView.vue'
import { saveBlob } from '@/utils/download'

/** 一行人员数据：`college_name` / `department_name` 都是后端 `UserRead` 的既有字段。 */
function userRow(overrides: Record<string, unknown> = {}) {
  return {
    id: 7,
    username: 'zhangsan',
    real_name: '张三',
    employee_no: 'T0007',
    status: 1,
    college_id: 10,
    department_id: 20,
    college_name: '计算机学院',
    department_name: '软件教研室',
    roles: [{ code: 'TEACHER', name: '教师' }],
    ...overrides,
  }
}

function setAuth(
  roles: string[],
  dataScope = 'COLLEGE',
  permissions: string[] | 'all' = 'all',
): void {
  auth.roles = roles
  auth.dataScope = dataScope
  auth.profile.isSuper = roles.includes('SUPER_ADMIN')
  auth.hasPermission = (code: string) => permissions === 'all' || permissions.includes(code)
}

async function mountView(props: Record<string, unknown> = {}, rows = [userRow()]) {
  orgApi.fetchUsersPage.mockResolvedValue({ items: rows, total: rows.length })
  const wrapper = mount(UsersView, {
    props,
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  })
  await flushPromises()
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  setAuth(['COLLEGE_ADMIN'])
  auth.profile.collegeId = 10
  auth.profile.departmentId = null
})

describe('Phase 179：showSearch 控制关键字框与「查询」按钮', () => {
  it('默认（showSearch 未传）= false（fail-closed）：关键字框与查询按钮都不在', async () => {
    // 2026-11-18（用户裁决）：搜索仅超管可见 —— 缺省关，忘传也不漏搜索。
    const wrapper = await mountView()
    expect(wrapper.find('input[placeholder="姓名/工号/用户名"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some((b) => b.text().includes('查询'))).toBe(false)
    wrapper.unmount()
  })

  it('showSearch=true（超管）：关键字框与查询按钮都在', async () => {
    const wrapper = await mountView({ showSearch: true })
    expect(wrapper.find('input[placeholder="姓名/工号/用户名"]').exists()).toBe(true)
    expect(wrapper.findAll('button').some((b) => b.text().includes('查询'))).toBe(true)
    wrapper.unmount()
  })

  it('showSearch=false：只去掉关键字框与查询按钮，导出 / 导入 / 新增仍在', async () => {
    const wrapper = await mountView({ showSearch: false })
    expect(wrapper.find('input[placeholder="姓名/工号/用户名"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some((b) => b.text().includes('查询'))).toBe(false)
    // 其它入口不受影响
    for (const label of ['导出', 'Excel 导入', '新增人员']) {
      expect(wrapper.findAll('button').some((b) => b.text().includes(label))).toBe(true)
    }
    wrapper.unmount()
  })

  it('showSearch=false 时仍把登录态组织作为筛选条件下发（不能因为藏了搜索框就查全库）', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT')
    auth.profile.departmentId = 20
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })
    expect(orgApi.fetchUsersPage).toHaveBeenCalledWith(
      expect.objectContaining({ college_id: 10, department_id: 20 }),
    )
    wrapper.unmount()
  })
})

describe('Phase 179：「所属学院 / 教研室」列', () => {
  it('学院管理员 → 有该列且路径为「学院 / 教研室」', async () => {
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('所属学院 / 教研室')
    expect(wrapper.text()).toContain('计算机学院 / 软件教研室')
    wrapper.unmount()
  })

  it('超管 → 同样有该列（全校列表更需要它）', async () => {
    setAuth(['SUPER_ADMIN'], 'ALL')
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('所属学院 / 教研室')
    wrapper.unmount()
  })

  it('教研室管理员 → 不渲染该列（本室列表里是常量）', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT')
    auth.profile.departmentId = 20
    const wrapper = await mountView({ collegeId: 10, departmentId: 20 })
    expect(wrapper.text()).not.toContain('所属学院 / 教研室')
    wrapper.unmount()
  })

  it('教师 → 不渲染该列', async () => {
    setAuth(['TEACHER'], 'SELF')
    const wrapper = await mountView()
    expect(wrapper.text()).not.toContain('所属学院 / 教研室')
    wrapper.unmount()
  })

  it('路径文案四种形态：都缺教研室 → 「学院 / —」；只有教研室 → 只显示教研室；都缺 → 「—」', async () => {
    const wrapper = await mountView(
      {},
      [
        userRow({ id: 1, department_name: null }),
        userRow({ id: 2, college_name: null, department_name: '软件教研室' }),
        userRow({ id: 3, college_name: null, department_name: null }),
      ],
    )
    // 逐单元格断言：整页 text() 是拼串，`计算机学院 / —` 与 `计算机学院 /` 会被正则混淆。
    const cells = wrapper.findAll('.el-table__body td').map((cell) => cell.text())
    expect(cells).toContain('计算机学院 / —')
    expect(cells).toContain('软件教研室')
    expect(cells).toContain('—')
    // 不能出现「学院 /」这种尾部悬空的分隔斜杠
    for (const cell of cells) expect(cell).not.toMatch(/\/\s*$/)
    wrapper.unmount()
  })
})

// --------------------------------------------------------------------------- //
// Phase 181：导入模板 3 列 / 5 列与校验预览
// --------------------------------------------------------------------------- //
afterEach(() => {
  // Element Plus 的 MessageBox 用 teleport 挂在 body 上，unmount 不会收走
  document.body.innerHTML = ''
})

function bodyText(): string {
  return document.body.textContent ?? ''
}

function bodyButtons(): HTMLButtonElement[] {
  return Array.from(document.querySelectorAll('button'))
}

const previewRow = {
  row: 2,
  employee_no: 'E300',
  real_name: '王五',
  username: 'wangwu',
  org_path: '计算机学院 / 软件教研室',
  role_names: '教师',
}

async function openImportDialog(): Promise<void> {
  const button = bodyButtons().find((b) => b.textContent?.includes('Excel 导入'))
  expect(button).toBeTruthy()
  button!.click()
  await flushPromises()
}

function pickFile(): void {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement
  expect(input).toBeTruthy()
  Object.defineProperty(input, 'files', {
    value: [new File(['x'], 'users.xlsx')],
    configurable: true,
  })
  input.dispatchEvent(new Event('change'))
}

describe('Phase 181：模板档位与下载提示', () => {
  it('学院管理员 → 按钮文案「导入模板（5 列）」', async () => {
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('导入模板（5 列）')
    wrapper.unmount()
  })

  it('超管 → 同样是 5 列', async () => {
    setAuth(['SUPER_ADMIN'], 'ALL')
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('导入模板（5 列）')
    wrapper.unmount()
  })

  it('教研室管理员 → 3 列', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT')
    auth.profile.departmentId = 20
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })
    expect(wrapper.text()).toContain('导入模板（3 列）')
    expect(wrapper.text()).not.toContain('导入模板（5 列）')
    wrapper.unmount()
  })

  it('下载前先给说明，确认后才真的下载', async () => {
    const wrapper = await mountView()
    const button = wrapper
      .findAll('button')
      .find((b) => b.text().includes('导入模板（5 列）'))
    expect(button).toBeTruthy()
    await button!.trigger('click')
    await flushPromises()
    // 说明弹窗出现，但还没下载
    expect(bodyText()).toContain('模板 5 列')
    expect(adminApi.downloadImportTemplate).not.toHaveBeenCalled()

    const confirm = document.querySelector(
      '.el-message-box__btns .el-button--primary',
    ) as HTMLButtonElement | null
    expect(confirm).toBeTruthy()
    confirm!.click()
    await flushPromises()
    expect(adminApi.downloadImportTemplate).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('导入弹窗按数据范围给不同提示：学院提示下拉，教研提示由系统补齐', async () => {
    const wrapper = await mountView()
    await openImportDialog()
    expect(bodyText()).toContain('归属必填，角色留空默认「教师」')
    wrapper.unmount()

    document.body.innerHTML = ''
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT')
    auth.profile.departmentId = 20
    const deptWrapper = await mountView({
      showSearch: false,
      collegeId: 10,
      departmentId: 20,
    })
    await openImportDialog()
    expect(bodyText()).toContain('本模板只有 3 列')
    deptWrapper.unmount()
  })
})

describe('Phase 181：校验预览的「归属 / 角色」表', () => {
  it('preview 有值时渲染行号 / 工号 / 姓名 / 用户名 / 归属 / 角色', async () => {
    adminApi.importUsers.mockResolvedValue({
      total: 1,
      valid: 1,
      created: 0,
      dry_run: true,
      errors: [],
      preview: [previewRow],
    })
    const wrapper = await mountView()
    await openImportDialog()
    pickFile()
    await flushPromises()

    const previewButton = bodyButtons().find((b) => b.textContent?.includes('校验预览'))
    expect(previewButton).toBeTruthy()
    previewButton!.click()
    await flushPromises()

    expect(bodyText()).toContain('校验通过的行')
    expect(bodyText()).toContain('计算机学院 / 软件教研室')
    expect(bodyText()).toContain('王五')
    // 表头六列都在
    for (const label of ['工号', '姓名', '用户名', '归属', '角色']) {
      expect(bodyText()).toContain(label)
    }
    wrapper.unmount()
  })

  it('preview 为空（确认导入 / 老响应体）→ 不渲染预览表，只显示错误明细', async () => {
    adminApi.importUsers.mockResolvedValue({
      total: 1,
      valid: 0,
      created: 0,
      dry_run: false,
      errors: [{ row: 2, field: '用户名', message: '用户名已存在' }],
      preview: [],
    })
    const wrapper = await mountView()
    await openImportDialog()
    pickFile()
    await flushPromises()

    const confirmButton = bodyButtons().find((b) => b.textContent?.includes('确认导入'))
    expect(confirmButton).toBeTruthy()
    confirmButton!.click()
    await flushPromises()

    expect(bodyText()).not.toContain('校验通过的行')
    expect(bodyText()).toContain('用户名已存在')
    wrapper.unmount()
  })
})

// --------------------------------------------------------------------------- //
// Phase 186：人员导出（按钮显隐 / 筛选条件 / 文件名 / 错误处理）
// --------------------------------------------------------------------------- //
describe('Phase 186：人员导出', () => {
  function exportButton(wrapper: Awaited<ReturnType<typeof mountView>>) {
    return wrapper.findAll('button').find((button) => button.text().includes('导出'))
  }

  it('没有 user:export → 不渲染导出按钮（不再让人点了才吃 403）', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT', ['user:view', 'user:import'])
    auth.profile.departmentId = 20
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })
    expect(exportButton(wrapper)).toBeUndefined()
    wrapper.unmount()
  })

  it('有 user:export → 渲染导出按钮', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT', ['user:view', 'user:export'])
    auth.profile.departmentId = 20
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })
    expect(exportButton(wrapper)).toBeTruthy()
    wrapper.unmount()
  })

  it('showSearch=false 的教研页面仍然有导出（藏的是搜索框，不是导出）', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT', ['user:view', 'user:export'])
    auth.profile.departmentId = 20
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })
    expect(wrapper.find('input[placeholder="姓名/工号/用户名"]').exists()).toBe(false)
    expect(exportButton(wrapper)).toBeTruthy()
    wrapper.unmount()
  })

  it('导出参数与列表一致：带固定 college_id / department_id', async () => {
    setAuth(['DEPARTMENT_ADMIN'], 'DEPARTMENT', ['user:view', 'user:export'])
    auth.profile.departmentId = 20
    adminApi.exportUsers.mockResolvedValue({
      blob: new Blob(['x']),
      fileName: '人员清单_软件教研室_20261023.xlsx',
    })
    const wrapper = await mountView({ showSearch: false, collegeId: 10, departmentId: 20 })

    await exportButton(wrapper)!.trigger('click')
    await flushPromises()

    // 与列表同一套参数（列表那次调用由 mountView 触发）
    const listQuery = orgApi.fetchUsersPage.mock.calls[0][0]
    const exportQuery = adminApi.exportUsers.mock.calls[0][0]
    expect(exportQuery).toEqual({
      keyword: listQuery.keyword,
      college_id: listQuery.college_id,
      department_id: listQuery.department_id,
    })
    expect(exportQuery).toMatchObject({ college_id: 10, department_id: 20 })
    // 文件名用后端给的那份，不再写死 users.xlsx
    expect(vi.mocked(saveBlob)).toHaveBeenCalledWith(
      expect.anything(),
      '人员清单_软件教研室_20261023.xlsx',
    )
    wrapper.unmount()
  })

  it('导出失败 → 中文提示，不落盘、不抛未捕获异常', async () => {
    setAuth(['COLLEGE_ADMIN'], 'COLLEGE', ['user:view', 'user:export'])
    adminApi.exportUsers.mockRejectedValue(new Error('没有权限执行该操作'))
    const wrapper = await mountView()

    await expect(exportButton(wrapper)!.trigger('click')).resolves.toBeUndefined()
    await flushPromises()

    expect(notify.notifyError).toHaveBeenCalledWith('没有权限执行该操作')
    expect(vi.mocked(saveBlob)).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
