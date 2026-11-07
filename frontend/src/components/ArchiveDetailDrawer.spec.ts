/**
 * Phase 66/67：`ArchiveDetailDrawer`（档案详情页壳）—— 组件契约。
 *
 * 覆盖口径：
 * ①维护档案 5 页签且**默认落在「材料清单」**（保持 Phase 65「打开即 ensure」）；
 * ②项目档案 6 页签（Phase 92 §3.3-b 起含「材料清单」；Phase 87 §2.4 起含「历史记录」）且默认「概览」；
 * ③页签**懒加载**：未激活的页签不渲染（因此也不发它自己的请求）；
 * ④标题 = 编号 + 名称；
 * ⑤（Phase 67）顶部**只有一个主操作**，**没有**「更多 ▾」；
 * ⑥（Phase 67）主操作只读后端 `detail.can_*`（维护档案读年度摘要）；
 * ⑦（Phase 67）概览不再有授权块，「编辑信息」走概览事件；
 * ⑧（Phase 67）材料清单的 `edit-content` 由抽屉统一路由跳转。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

const MAINTENANCE = {
  id: 151,
  name: '教学活动',
  archive_no: 'M-151',
  archive_type: 'MAINTENANCE',
  category_id: 12,
  category_name: '教学活动',
  college_id: 1,
  college_name: '信息学院',
  department_id: 3,
  department_name: '软件教研室',
  year: 2026,
  responsible_user_id: 9,
  responsible_name: '张三',
  uploader_id: 9,
  uploader_name: '张三',
  task_item_id: null,
  task_kind: null,
  status: 'draft',
  current_version_id: null,
  current_version: null,
  versions: [],
  has_online_form: false,
  can_edit_metadata: true,
  can_submit_project: false,
  can_manage_archive: false,
  can_review_archive: false,
  /** Phase 76 §2.1：维护档案主操作「提交」的唯一依据（默认不可提交）。 */
  can_attempt_submit_maintenance: false,
  /** Phase 76 §2.3：该档案是否配置了在线表格（决定「材料清单」页签显隐）。 */
  has_form: true,
  created_at: '2026-10-06T10:00:00',
  updated_at: '2026-10-06T11:00:00',
  description: null,
  deleted_at: null,
  review_kind: null,
}

const PROJECT = {
  ...MAINTENANCE,
  id: 152,
  archive_no: 'P-152',
  archive_type: 'PROJECT',
  /** Phase 99 §4：档案级审核链读模型（提交文案的依据，取代父级 prop）。 */
  reviewer_count: 1,
  requires_review: true,
}

const mocks = vi.hoisted(() => ({
  getArchive: vi.fn(async (_id: number): Promise<unknown> => null),
  noop: vi.fn(async () => ({})),
  /** Phase 147 §3：编辑信息只保存 —— 需分别断言 updateArchive / submitArchive。 */
  updateArchive: vi.fn(async (_id: number, _payload: Record<string, unknown>) => ({})),
  submitArchive: vi.fn(async (_id: number) => ({ ...MAINTENANCE })),
  /** Phase 67：抽屉与材料清单共用同一份跳转 util（两处都调用它）。 */
  openEntryForm: vi.fn(async () => undefined),
  /** Phase 75 §2.2：抽屉主操作「提交」= 整档提交，调 `POST …/submit-maintenance`。 */
  submitMaintenance: vi.fn(async () => ({ ...MAINTENANCE, status: 'archived' })),
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  getArchive: mocks.getArchive,
  updateArchive: mocks.updateArchive,
  submitArchive: mocks.submitArchive,
  reviewArchive: mocks.noop,
  requestArchiveAmend: mocks.noop,
  submitArchiveAmend: mocks.noop,
  submitMaintenanceArchive: mocks.submitMaintenance,
}))

vi.mock('@/api/files', () => ({ retryConversion: mocks.noop }))

vi.mock('@/utils/archiveNavigation', () => ({ openArchiveEntryForm: mocks.openEntryForm }))

/** 权限可控的假 store（本 spec 只关心页签 / 主操作，不测权限矩阵）。 */
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { isSuper: false, id: 9 },
    roles: [],
  }),
}))

// Phase 138：抽屉内部注册 `onBeforeRouteLeave`（离开页面 / 路由的同一判定），mock 必须给全。
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => undefined) }),
  onBeforeRouteLeave: () => undefined,
}))

/** 页签子组件用轻量外壳替换：既避免各自的接口请求，又能断言「谁被渲染了」。 */
vi.mock('@/components/ArchiveContentTab.vue', () => ({
  default: { name: 'ArchiveContentTab', template: '<div data-test="content-tab" />' },
}))
vi.mock('@/components/ArchiveHistoryTab.vue', () => ({
  default: { name: 'ArchiveHistoryTab', template: '<div data-test="history-tab" />' },
}))
vi.mock('@/components/ArchiveTimelineTab.vue', () => ({
  default: { name: 'ArchiveTimelineTab', template: '<div data-test="timeline-tab" />' },
}))

import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'
import ArchivePrimaryAction from '@/components/ArchivePrimaryAction.vue'

/** el-drawer 默认 teleport 到 body，测试里换成直接渲染 slot 的壳。 */
const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /></div>' },
}

interface DrawerVm {
  tabs: string[]
  activeTab: string
  title: string
  detail: Record<string, unknown> | null
  entrySummary: Record<string, unknown> | null
  primaryAction: { code: string; label: string } | null
  editVisible: boolean
  reviewVisible: boolean
  onEntryChange: (summary: Record<string, unknown> | null) => void
}

function factory(archiveId = 151) {
  return mount(ArchiveDetailDrawer, {
    props: { visible: true, archiveId },
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
}

function vmOf(wrapper: ReturnType<typeof factory>): DrawerVm {
  return wrapper.vm as unknown as DrawerVm
}

/** 通过主操作按钮派发动作（模拟点击）。 */
async function clickPrimary(wrapper: ReturnType<typeof factory>): Promise<void> {
  const bar = wrapper.findComponent(ArchivePrimaryAction)
  bar.vm.$emit('action', vmOf(wrapper).primaryAction?.code as string)
  await flushPromises()
}

const DRAFT_ENTRY = {
  entry_id: 701,
  year: 2026,
  term: 0,
  form_instance_id: 187,
  status: 'draft',
  can_edit: true,
  can_finalize: true,
  can_cancel: true,
  can_reopen: false,
  can_restore: true,
  can_manage_attachments: true,
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
  mocks.getArchive.mockImplementation(async (id: number) => (id === 152 ? PROJECT : MAINTENANCE))
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
})

describe('ArchiveDetailDrawer（Phase 66/67）', () => {
  it('维护档案：4 个页签（无「归档文件」/「附件」），默认落在「材料清单」', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    // Phase 154：附件页签（ArchiveAttachmentsTab）已随附件挂载下线
    expect(vm.tabs).toEqual(['overview', 'content', 'history', 'timeline'])
    expect(vm.activeTab).toBe('content')
    expect(vm.title).toBe('M-151 教学活动')
  })

  it('维护档案：默认只渲染材料清单页签（其余懒加载，不发各自请求）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.find('[data-test="content-tab"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="timeline-tab"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="attachments-tab"]').exists()).toBe(false)
  })

  it('Phase 105 §三 + Phase 154：项目档案也是 4 个页签（**无「归档文件」「附件」**），默认「概览」', async () => {
    const wrapper = factory(152)
    await flushPromises()
    const vm = vmOf(wrapper)
    expect(vm.tabs).toEqual(['overview', 'content', 'history', 'timeline'])
    expect(vm.tabs).not.toContain('outcome')
    expect(vm.activeTab).toBe('overview')
    expect(vm.title).toBe('P-152 教学活动')
    // 概览是真组件 → 应能看到档案级信息
    expect(wrapper.text()).toContain('档案编号')
  })

  it('切到其他页签后该页签才渲染（懒加载 + 保留挂载）', async () => {
    const wrapper = factory()
    await flushPromises()
    vmOf(wrapper).activeTab = 'timeline'
    await flushPromises()
    expect(wrapper.find('[data-test="timeline-tab"]').exists()).toBe(true)
    // 已激活过的材料清单页签保持挂载（Element Plus 用 v-show 保活）
    expect(wrapper.find('[data-test="content-tab"]').exists()).toBe(true)
  })

  it('Phase 67：顶部**只有**一个按钮，没有「更多」下拉', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.findComponent(ArchivePrimaryAction).exists()).toBe(true)
    expect(wrapper.find('.el-dropdown').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('更多')
  })

  it('Phase 67：概览**不再**渲染授权块', async () => {
    const wrapper = factory(152)
    await flushPromises()
    expect(wrapper.text()).not.toContain('授权')
  })

  it('Phase 76：维护档案主操作只读 `can_attempt_submit_maintenance` —— 不可提交 → 「查看内容」', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({ code: 'view_content', label: '查看内容' })

    // 上抛材料摘要**不再改变**主操作（只读档案级能力位，不读「当前材料」）
    vmOf(wrapper).onEntryChange(DRAFT_ENTRY)
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({ code: 'view_content' })
  })

  it('提交显示加载状态，阻止重复请求，完成后恢复', async () => {
    mocks.getArchive.mockResolvedValue({ ...MAINTENANCE, can_attempt_submit_maintenance: true })
    let finish!: () => void
    mocks.submitMaintenance.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ ...MAINTENANCE, status: 'archived' })
    }))
    const wrapper = factory()
    await flushPromises()
    await clickPrimary(wrapper)
    const primary = wrapper.findComponent(ArchivePrimaryAction)
    expect(primary.props('busy')).toBe(true)
    expect(primary.find('button').classes()).toContain('is-loading')
    await clickPrimary(wrapper)
    expect(mocks.submitMaintenance).toHaveBeenCalledTimes(1)
    finish()
    await flushPromises()
    expect(primary.props('busy')).toBe(false)
  })

  it('Phase 76：可尝试提交 → 主操作「提交」，点击调整档提交端点（不跳在线表格）', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...MAINTENANCE,
      can_attempt_submit_maintenance: true,
    }))
    const wrapper = factory()
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({
      code: 'submit_maintenance',
      label: '提交',
    })
    await clickPrimary(wrapper)
    await flushPromises()
    expect(mocks.submitMaintenance).toHaveBeenCalledWith(151)
    expect(wrapper.emitted('changed')).toHaveLength(1)
    // 「提交」= 整档提交，**不**跳在线表格、**不**切页签
    expect(mocks.openEntryForm).not.toHaveBeenCalled()
    expect(vmOf(wrapper).activeTab).toBe('content')
  })

  it('Phase 106 §二：仅附件型（has_form=false）→ **去掉「附件」页签**，默认「材料清单」', async () => {
    mocks.getArchive.mockImplementation(async () => ({ ...MAINTENANCE, has_form: false }))
    const wrapper = factory()
    await flushPromises()
    expect(vmOf(wrapper).tabs).toEqual(['overview', 'content', 'history', 'timeline'])
    expect(vmOf(wrapper).tabs).not.toContain('attachments')
    expect(vmOf(wrapper).activeTab).toBe('content')
    expect(wrapper.find('[data-test="content-tab"]').exists()).toBe(true)
  })

  it('Phase 105 §三：仅附件型档案点「查看内容」→ 落「材料清单」', async () => {
    mocks.getArchive.mockImplementation(async () => ({ ...MAINTENANCE, has_form: false }))
    const wrapper = factory()
    await flushPromises()
    await clickPrimary(wrapper) // primaryAction = view_content
    await flushPromises()
    expect(vmOf(wrapper).activeTab).toBe('content')
  })

  it('材料清单「填报 / 查看」仍走共享跳转 util（edit-content / view-content）', async () => {
    const wrapper = factory()
    await flushPromises()
    const tab = wrapper.findComponent({ name: 'ArchiveContentTab' })
    tab.vm.$emit('edit-content', 187)
    await flushPromises()
    expect(mocks.openEntryForm).toHaveBeenLastCalledWith(expect.anything(), {
      archiveId: 151,
      formInstanceId: 187,
      returnTab: 'content',
      returnPath: '/archives',
    })
    // Phase 161 收尾：去填报页前必须关抽屉，否则表单页会被详情抽屉盖住
    expect(wrapper.emitted('update:visible')?.at(-1)).toEqual([false])
    // 「查看」在无 PDF 时走只读预览：多带 readonly → 填报页进只读态
    tab.vm.$emit('view-content', 187)
    await flushPromises()
    expect(mocks.openEntryForm).toHaveBeenLastCalledWith(expect.anything(), {
      archiveId: 151,
      formInstanceId: 187,
      readonly: true,
      returnTab: 'content',
      returnPath: '/archives',
    })
    expect(wrapper.emitted('update:visible')?.at(-1)).toEqual([false])
  })

  it('项目档案：draft + can_submit_project → 主操作「提交项目」，点击调 submitArchive', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'draft',
      can_submit_project: true,
    }))
    const wrapper = factory(152)
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({ code: 'submit_archive' })
    await clickPrimary(wrapper)
    // Phase 147 §3 起 `submitArchive` 是独立 mock（编辑信息「只保存」要断言它**不被**调用）
    expect(mocks.submitArchive).toHaveBeenCalledTimes(1)
    expect(mocks.submitArchive).toHaveBeenCalledWith(152)
  })

  it('提交文案走**档案级** requires_review=true → 「提交审核」', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'draft',
      can_submit_project: true,
      reviewer_count: 1,
      requires_review: true,
    }))
    const wrapper = factory(152)
    await flushPromises()
    await clickPrimary(wrapper)
    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('进入审核流程'),
      '提交审核',
      { type: 'warning' },
    )
  })

  it('提交文案走**档案级** requires_review=false → 「提交并归档」', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'draft',
      can_submit_project: true,
      reviewer_count: 0,
      requires_review: false,
    }))
    const wrapper = factory(152)
    await flushPromises()
    await clickPrimary(wrapper)
    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('未配置审核人'),
      '提交并归档',
      { type: 'warning' },
    )
  })

  it('提交文案走**档案级** requires_review=true → 「提交审核」', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'draft',
      can_submit_project: true,
      reviewer_count: 1,
      requires_review: true,
    }))
    const wrapper = factory(152)
    await flushPromises()
    await clickPrimary(wrapper)
    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('进入审核流程'),
      '提交审核',
      { type: 'warning' },
    )
  })

  it('提交文案走**档案级** requires_review=false → 「提交并归档」', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'draft',
      can_submit_project: true,
      reviewer_count: 0,
      requires_review: false,
    }))
    const wrapper = factory(152)
    await flushPromises()
    await clickPrimary(wrapper)
    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('未配置审核人'),
      '提交并归档',
      { type: 'warning' },
    )
  })

  it('项目档案：submitted + can_review_archive → 主操作「审核」并打开审核弹窗', async () => {
    mocks.getArchive.mockImplementation(async () => ({
      ...PROJECT,
      status: 'submitted',
      can_review_archive: true,
    }))
    const wrapper = factory(152)
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({ code: 'review' })
    await clickPrimary(wrapper)
    expect(vmOf(wrapper).reviewVisible).toBe(true)
  })

  it('项目档案：submitted 但不可审核 → 主操作「查看审核进度」并切到流转记录', async () => {
    mocks.getArchive.mockImplementation(async () => ({ ...PROJECT, status: 'submitted' }))
    const wrapper = factory(152)
    await flushPromises()
    expect(vmOf(wrapper).primaryAction).toMatchObject({ code: 'view_timeline' })
    await clickPrimary(wrapper)
    expect(vmOf(wrapper).activeTab).toBe('timeline')
  })

  it('概览「编辑信息」（can_edit_metadata=true）→ 打开编辑弹窗', async () => {
    const wrapper = factory()
    await flushPromises()
    vmOf(wrapper).activeTab = 'overview'
    await flushPromises()
    const button = wrapper.findAll('button').find((b) => b.text().includes('编辑信息'))
    expect(button).toBeTruthy()
    await button?.trigger('click')
    expect(vmOf(wrapper).editVisible).toBe(true)
  })

  it('材料清单页签 emit `edit-content` → 抽屉统一跳转', async () => {
    const wrapper = factory()
    await flushPromises()
    wrapper.findComponent({ name: 'ArchiveContentTab' }).vm.$emit('edit-content', 187)
    await flushPromises()
    expect(mocks.openEntryForm).toHaveBeenCalledWith(expect.anything(), {
      archiveId: 151,
      formInstanceId: 187,
      returnTab: 'content',
      returnPath: '/archives',
    })
    expect(wrapper.emitted('update:visible')?.at(-1)).toEqual([false])
  })

  it('打开失败（删除 / 越权）→ 空态而不是抛错', async () => {
    mocks.getArchive.mockRejectedValueOnce(new Error('403'))
    const wrapper = factory()
    await flushPromises()
    expect(vmOf(wrapper).detail).toBeNull()
  })
})

/**
 * Phase 147 §3（2026-10-17 裁决）：「编辑信息」**只保存** ——
 * 不再顺手 `submitArchive`（送审统一走「提交项目 / 提交修改并审核」），
 * 也不再偷偷把 `status` 写成 `draft`。
 */
interface EditVm {
  editForm: Record<string, unknown>
  openEditInfo: () => void
  submitArchiveEdit: () => Promise<void>
}

describe('ArchiveDetailDrawer（Phase 147 §3：编辑信息只保存）', () => {
  it('submitArchiveEdit：只调 updateArchive，**不调** submitArchive，payload 不含 status', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as EditVm
    vm.openEditInfo()
    await flushPromises()
    vm.editForm.name = '改过的名字'

    await vm.submitArchiveEdit()
    await flushPromises()

    expect(mocks.updateArchive).toHaveBeenCalledTimes(1)
    const [id, payload] = mocks.updateArchive.mock.calls[0]
    expect(id).toBe(151)
    expect(payload).toMatchObject({ name: '改过的名字' })
    // 不偷偷改状态：payload **不含** status
    expect(Object.prototype.hasOwnProperty.call(payload, 'status')).toBe(false)
    // 不再顺手送审
    expect(mocks.submitArchive).not.toHaveBeenCalled()
  })

  it('保存失败 → 不送审、不关弹窗（提示「保存失败」）', async () => {
    mocks.updateArchive.mockRejectedValueOnce(new Error('403 无权编辑该档案信息'))
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as EditVm & { editVisible: boolean }
    vm.openEditInfo()
    await flushPromises()

    await vm.submitArchiveEdit()
    await flushPromises()

    expect(mocks.submitArchive).not.toHaveBeenCalled()
    expect(vm.editVisible).toBe(true)
  })
})
