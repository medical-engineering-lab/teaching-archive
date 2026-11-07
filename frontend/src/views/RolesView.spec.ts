import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'
import RolesView from './RolesView.vue'

/**
 * RolesView 角色权限矩阵回归（高危 BUG 守护）：
 * 后端 `GET /roles/{role_id}/permissions` 曾被返回成 `PermissionRead` 对象数组，
 * 前端当 `string[]` 消费 → 勾选态整片失配、保存时 `permission_ids` 为空 → 一键清空角色权限。
 * 现接口统一为权限码字符串数组（`normalizePermissionCodes` 兼容器旧对象数组），
 * 这里在 **http 层**打桩，让 `admin.ts` 的真实实现参与，覆盖「读 → 勾选 → 保存」全链路。
 *
 * 另覆盖两道防线：原本有权限而本次提交为空 → 必须二次确认；保存失败 → 回滚本地基线。
 */

const http = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}))

vi.mock('@/api/http', () => ({
  default: {
    get: http.get,
    post: http.post,
    put: http.put,
    patch: http.patch,
    delete: http.delete,
  },
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ hasPermission: () => true }),
}))

const PERMISSIONS = [
  { id: 11, code: 'archive:view', name: '查看档案', module: 'archive' },
  { id: 12, code: 'archive:create', name: '新增档案', module: 'archive' },
  { id: 13, code: 'user:view', name: '查看人员', module: 'user' },
]
const ROLE = { id: 3, name: '教研室管理员', code: 'DEPARTMENT_ADMIN', data_scope: 'DEPARTMENT' }

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

function mountView() {
  return mount(RolesView, {
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  })
}

/** 等待 onMounted 里的 load() 链跑完（listRoles → listPermissions → selectRole）。 */
async function mountLoaded(granted: unknown) {
  http.get.mockImplementation((url: string) => {
    if (url === '/roles') return Promise.resolve(envelope([ROLE]))
    if (url === '/permissions') return Promise.resolve(envelope(PERMISSIONS))
    if (url === '/roles/3/permissions') return Promise.resolve(envelope(granted))
    return Promise.resolve(envelope(null))
  })
  const wrapper = mountView()
  await flushPromises()
  await flushPromises()
  return wrapper
}

/** 直接写 v-model 数组（逐个点 el-checkbox 在测试环境下不可靠）。 */
async function setDraft(wrapper: VueWrapper, codes: string[]): Promise<void> {
  const group = wrapper.findComponent({ name: 'ElCheckboxGroup' })
  if (!group.exists()) throw new Error('未找到权限勾选组')
  group.setValue(codes)
  await flushPromises()
}

function checkboxes(wrapper: VueWrapper) {
  return wrapper.findAllComponents({ name: 'ElCheckbox' })
}

function checkedCodes(wrapper: VueWrapper): string[] {
  return checkboxes(wrapper)
    .filter((box) => box.classes('is-checked'))
    .map((box) => String(box.props('value') ?? box.props('label')))
}

async function clickSave(wrapper: VueWrapper): Promise<void> {
  const btn = wrapper.findAll('button').find((b) => b.text() === '保存')
  if (!btn) throw new Error('未找到保存按钮')
  await btn.trigger('click')
  await flushPromises()
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  http.get.mockResolvedValue(envelope(null))
  http.put.mockResolvedValue(envelope({ ok: true }))
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
})

describe('RolesView 权限矩阵契约', () => {
  it('新契约（code 字符串数组）：勾选态命中，改一处后保存提交对应 permission_ids', async () => {
    const wrapper = await mountLoaded(['archive:view', 'archive:create'])
    expect(checkedCodes(wrapper).sort()).toEqual(['archive:create', 'archive:view'])

    await setDraft(wrapper, ['archive:view'])
    await clickSave(wrapper)
    expect(http.put).toHaveBeenCalledWith('/roles/3/permissions', { permission_ids: [11] })
  })

  it('旧契约（PermissionRead 对象数组）：收敛成 code 后勾选一致，保存仍带 permission_ids', async () => {
    const wrapper = await mountLoaded([
      { id: 11, code: 'archive:view', name: '查看档案', module: 'archive' },
      { id: 12, code: 'archive:create', name: '新增档案', module: 'archive' },
    ])
    expect(checkedCodes(wrapper).sort()).toEqual(['archive:create', 'archive:view'])

    await setDraft(wrapper, ['archive:view', 'user:view'])
    await clickSave(wrapper)
    expect(http.put).toHaveBeenCalledWith('/roles/3/permissions', { permission_ids: [11, 13] })
  })

  it('权限净减少：只提交剩余 id，不整包覆盖成空', async () => {
    const wrapper = await mountLoaded(['archive:view', 'archive:create', 'user:view'])
    expect(checkedCodes(wrapper).sort()).toEqual(['archive:create', 'archive:view', 'user:view'])

    await setDraft(wrapper, ['archive:view', 'user:view'])
    await clickSave(wrapper)
    expect(http.put).toHaveBeenCalledWith('/roles/3/permissions', { permission_ids: [11, 13] })
  })
})

describe('RolesView 清空权限的风险确认', () => {
  it('原本有权限、本次提交为空：弹二次确认，取消（reject）则不落库', async () => {
    const wrapper = await mountLoaded(['archive:view', 'archive:create'])
    await setDraft(wrapper, [])

    vi.spyOn(ElMessageBox, 'confirm').mockRejectedValue(new Error('cancel') as never)
    await clickSave(wrapper)

    expect(ElMessageBox.confirm).toHaveBeenCalled()
    expect(http.put).not.toHaveBeenCalledWith(
      '/roles/3/permissions',
      expect.objectContaining({ permission_ids: [] }),
    )
  })

  it('确认清空后：才提交空 permission_ids', async () => {
    const wrapper = await mountLoaded(['archive:view'])
    await setDraft(wrapper, [])

    await clickSave(wrapper)
    expect(http.put).toHaveBeenCalledWith('/roles/3/permissions', { permission_ids: [] })
  })

  it('保存失败：以服务端为准回滚本地基线（重回服务端口径）', async () => {
    // 服务端口径可被测试改写：首次读到 2 项，保存失败回滚后只剩 1 项
    let serverCodes: unknown = ['archive:view', 'archive:create']
    http.get.mockImplementation((url: string) => {
      if (url === '/roles') return Promise.resolve(envelope([ROLE]))
      if (url === '/permissions') return Promise.resolve(envelope(PERMISSIONS))
      if (url === '/roles/3/permissions') return Promise.resolve(envelope(serverCodes))
      return Promise.resolve(envelope(null))
    })
    http.put.mockRejectedValue(new Error('服务端拒绝'))

    const wrapper = mountView()
    await flushPromises()
    await flushPromises()
    expect(checkedCodes(wrapper).sort()).toEqual(['archive:create', 'archive:view'])

    // 保存失败后组件会重查服务端，此时服务端口径已收窄为 1 项
    serverCodes = ['archive:view']
    await setDraft(wrapper, [])
    await clickSave(wrapper)

    expect(http.put).toHaveBeenCalledWith('/roles/3/permissions', { permission_ids: [] })
    // 回滚：重查服务端 → 只剩 archive:view 命中
    expect(checkedCodes(wrapper)).toEqual(['archive:view'])
  })
})
