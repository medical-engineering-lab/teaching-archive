/**
 * Phase 137（`docs/decisions/DR-011-close-means-discard.md`）—— 关闭语义反转。
 *
 * **裁决 A**：抽屉的 X / Esc **照旧弹确认框** —— 它只负责**唤出**确认框，不代表放弃。
 *  - 手工档（`can_discard_draft === true`）：**只有**「放弃并离开」按钮才丢弃草稿并关抽屉；
 *  - 「修改中」档（`has_pending_amend && can_submit_amend`）：关闭流程只承载「留 / 弃」——
 *    取消 =「继续修改」，确认 =「废弃本次修改」；
 *    **「提交本次修改」已移除**（提交只走抽屉右上角主按钮）。
 *  - 两个确认框都显式 `closeOnClickModal: false`：点灰罩不关闭，否则误点背景就等于「放弃 + 物理删」。
 *
 * ⚠️ **Phase 139（`DR-011` §12）收回本 spec 的一条**：确认框上的 ✕ / Esc 曾被当作「放弃」，
 * 现**回退为取消**（=「继续填写」/「继续修改」）—— 见 §1 与 §2 的 ④ 用例（原断言已反向钉）。
 *
 * **未采纳方案 B**（抽屉 X / Esc 直接丢）：物理删不可撤销 + Esc 误触率最高。
 *
 * ⚠️ 手工档落点在 `ArchivesView`（1462 行的视图，本仓无挂载测试台），按该目录既有惯例用
 * **源码契约**钉；抽屉壳有挂载测试台，故 §2 走**真实组件行为**（`vm.onBeforeClose` +
 * 假 `ElMessageBox.confirm` 的三种结局）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

/* ------------------------------- 手工档：源码契约 ------------------------------- */

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}


describe('Phase 208 §1：未提交手工建档关闭时丢弃', () => {
  const drawer = source('./components/ArchiveDetailDrawer.vue')

  it('抽屉读取后端 can_discard_draft 并调用 discardDraftArchive', () => {
    expect(drawer).toContain('can_discard_draft === true')
    expect(drawer).toContain('discardDraftArchive(')
    expect(drawer).toContain('档案尚未提交')
    expect(drawer).toContain('放弃并离开')
    expect(drawer).toContain('继续填写')
  })
})

/* ------------------------------ 修改中：真实组件行为 ------------------------------ */

const AMEND = {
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
  /** 「修改中」= 归档后修改的第一段（`archive.status` 仍是 `archived`）。 */
  status: 'archived',
  review_kind: 'ARCHIVE_AMEND_DRAFT',
  has_pending_amend: true,
  can_submit_amend: true,
  requires_review: true,
  reviewer_count: 1,
  current_version_id: null,
  current_version: null,
  versions: [],
  has_online_form: false,
  has_form: true,
  can_edit_metadata: false,
  can_submit_project: false,
  can_manage_archive: false,
  can_review_archive: false,
  can_attempt_submit_maintenance: false,
  created_at: '2026-10-06T10:00:00',
  updated_at: '2026-10-06T11:00:00',
  description: null,
  deleted_at: null,
}

const DRAFT = {
  ...AMEND,
  id: 151,
  status: 'draft',
  review_kind: null,
  has_pending_amend: false,
  can_submit_amend: false,
  can_discard_draft: true,
}

const mocks = vi.hoisted(() => ({
  getArchive: vi.fn(async (_id: number): Promise<unknown> => null),
  submitArchiveAmend: vi.fn(async (_id: number) => ({ approved: false })),
  discardArchiveAmend: vi.fn(async (_id: number) => ({ id: _id, review_kind: null })),
  discardDraftArchive: vi.fn(async (_id: number) => ({ archive_id: _id, discarded: true, materials: 1, files_removed: 0 })),
  noop: vi.fn(async () => ({})),
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: mocks.discardDraftArchive,
  getArchive: mocks.getArchive,
  updateArchive: mocks.noop,
  submitArchive: mocks.noop,
  reviewArchive: mocks.noop,
  requestArchiveAmend: mocks.noop,
  submitArchiveAmend: mocks.submitArchiveAmend,
  discardArchiveAmend: mocks.discardArchiveAmend,
  submitMaintenanceArchive: mocks.noop,
}))

vi.mock('@/api/maintenance', () => ({
  markMemberReady: mocks.noop,
  unconfirmProjectMember: mocks.noop,
}))

vi.mock('@/api/files', () => ({ retryConversion: mocks.noop }))
vi.mock('@/utils/archiveNavigation', () => ({ openArchiveEntryForm: mocks.noop }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { isSuper: false, id: 9 },
    roles: [],
  }),
}))
// Phase 138：抽屉内部新增 `onBeforeRouteLeave`（离开页面 / 路由的同一判定），mock 必须给全。
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => undefined) }),
  onBeforeRouteLeave: () => undefined,
}))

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

const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /></div>' },
}

interface CloseVm {
  onBeforeClose: (done: () => void) => void
}

/** `el-dialog` 默认 teleport 到 body，测试里用直接渲染 slot 的壳替代。 */
function factory(detail: Record<string, unknown>) {
  mocks.getArchive.mockResolvedValue(detail)
  return mount(ArchiveDetailDrawer, {
    props: { visible: true, archiveId: 151 },
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
}

/** 确认框的三种结局：确认 / 取消（「继续修改」）/ 关闭（X、Esc）。 */
const confirmSpy = vi.spyOn(ElMessageBox, 'confirm')

async function closeWith(action: 'confirm' | 'cancel' | 'close'): Promise<{
  done: ReturnType<typeof vi.fn>
}> {
  confirmSpy.mockReset()
  if (action === 'confirm') confirmSpy.mockResolvedValue('confirm' as never)
  else confirmSpy.mockRejectedValue(action)

  const wrapper = factory(AMEND)
  await flushPromises()
  const done = vi.fn()
  ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
  await flushPromises()
  return { done }
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
  confirmSpy.mockReset()
  confirmSpy.mockResolvedValue('confirm' as never)
})

describe('Phase 137 §2：「修改中」档 —— 确认框只承载「留 / 弃」（Phase 139 起 ✕ / Esc = 取消）', () => {
  it('④ 确认框 ✕ / Esc → **取消**（=「继续修改」）：不废弃、不关抽屉（Phase 139 收回）', async () => {
    const { done } = await closeWith('close')
    expect(mocks.discardArchiveAmend).not.toHaveBeenCalled()
    expect(mocks.submitArchiveAmend).not.toHaveBeenCalled()
    expect(done).not.toHaveBeenCalled()
  })

  it('⑤ cancel（「继续修改」）→ 不废、不关（留在详情）', async () => {
    const { done } = await closeWith('cancel')
    expect(mocks.discardArchiveAmend).not.toHaveBeenCalled()
    expect(mocks.submitArchiveAmend).not.toHaveBeenCalled()
    expect(done).not.toHaveBeenCalled()
  })

  it('⑥ 确认（「废弃本次修改」）→ 废弃 + 关闭；提交**不再**由关闭流程承载（回归）', async () => {
    const { done } = await closeWith('confirm')
    expect(mocks.discardArchiveAmend).toHaveBeenCalledWith(151)
    expect(mocks.submitArchiveAmend).not.toHaveBeenCalled()
    expect(done).toHaveBeenCalledTimes(1)
  })

  it('两按钮：取消 =「继续修改」/ 确认 =「废弃本次修改」，且点灰罩不关闭', async () => {
    await closeWith('cancel')
    expect(confirmSpy).toHaveBeenCalledWith(
      '本轮修改还未提交。关闭将放弃本轮修改，内容会回滚到修改前。',
      '有未提交的修改',
      expect.objectContaining({
        confirmButtonText: '废弃本次修改',
        cancelButtonText: '继续修改',
        closeOnClickModal: false,
      }),
    )
    // Phase 139：不再区分 cancel / close（✕ / Esc 归 cancel ⇒ 不废弃）
    expect(confirmSpy.mock.calls[0][2]).not.toHaveProperty('distinguishCancelAndClose')
  })

  it('废弃失败 → **不关抽屉**（留在详情让用户重试）', async () => {
    mocks.discardArchiveAmend.mockRejectedValueOnce(new Error('403'))
    // Phase 139 起只有「废弃本次修改」按钮会真的调废弃 ⇒ 失败路径必须走 confirm
    const { done } = await closeWith('confirm')
    expect(done).not.toHaveBeenCalled()
  })
})

describe('Phase 208 §2：手工未提交草稿的真实关闭行为', () => {
  it('确认「放弃并离开」→ 删除草稿、通知父级并关闭', async () => {
    confirmSpy.mockResolvedValue('confirm' as never)
    const wrapper = factory(DRAFT)
    await flushPromises()
    const done = vi.fn()
    ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
    await flushPromises()

    expect(confirmSpy).toHaveBeenCalledWith(
      '这份档案还没有提交。离开后它不会被保存，也不会留下任何记录。确定要离开吗？',
      '档案尚未提交',
      expect.objectContaining({
        confirmButtonText: '放弃并离开',
        cancelButtonText: '继续填写',
        closeOnClickModal: false,
      }),
    )
    expect(mocks.discardDraftArchive).toHaveBeenCalledWith(151)
    expect(done).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('changed')).toHaveLength(1)
    wrapper.unmount()
  })

  it('取消或 ✕ / Esc → 保留草稿且不关闭', async () => {
    for (const action of ['cancel', 'close'] as const) {
      confirmSpy.mockReset()
      confirmSpy.mockRejectedValue(action)
      const wrapper = factory(DRAFT)
      await flushPromises()
      const done = vi.fn()
      ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
      await flushPromises()
      expect(mocks.discardDraftArchive).not.toHaveBeenCalled()
      expect(done).not.toHaveBeenCalled()
      wrapper.unmount()
    }
  })

  it('删除失败 → 不关闭，便于重试', async () => {
    confirmSpy.mockResolvedValue('confirm' as never)
    mocks.discardDraftArchive.mockRejectedValueOnce(new Error('500'))
    const wrapper = factory(DRAFT)
    await flushPromises()
    const done = vi.fn()
    ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
    await flushPromises()
    expect(done).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('Phase 137 §3：其余情况直接放行（回归）', () => {
  it('⑦ 既非手工草稿、也无未提交修改 → 直接 done()，不弹确认框', async () => {
    const wrapper = factory({
      ...AMEND,
      review_kind: null,
      has_pending_amend: false,
      can_submit_amend: false,
      can_discard_draft: false,
    })
    await flushPromises()
    const done = vi.fn()
    ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
    // Phase 138：`onBeforeClose` 改为 `await canClose()` 后再 `done()`（异步判定）⇒ 需等一拍
    await flushPromises()
    expect(done).toHaveBeenCalledTimes(1)
    expect(confirmSpy).not.toHaveBeenCalled()
  })
})
