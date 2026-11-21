/**
 * Phase 139（`docs/decisions/DR-011-close-means-discard.md` §12）—— 「反转的反转」：
 * **确认框上的 ✕ / Esc 回退为「取消」**，只有按钮才删。
 *
 * 三层语义（别混）：
 * 1. **抽屉**的 X / Esc → **唤出**确认框（不代表放弃，Phase 137 保留）；
 * 2. **确认框**的 ✕ / Esc → **取消**（手工档 = 继续填写；修改中 = 继续修改）—— **不删、不关**；
 * 3. **按钮**（「放弃并离开」/「废弃本次修改」）→ 才执行物理删除 / 回滚。
 *
 * 为什么收回 Phase 137 的「✕ = 放弃」：✕ 的通用语义就是取消，而这条路径是**物理删、不可撤销**，
 * 误触率最高。`closeOnClickModal: false`、路由离开守卫、`beforeunload` 三条**全部保留**。
 *
 * 落点两处（都只是「关掉区分」）：`ArchivesView::beforeCloseAsync`（手工档）与
 * `ArchiveDetailDrawer::canClose`（「修改中」档）—— `distinguishCancelAndClose` 已移除，
 * `catch` 一律 `return false`。手工档落点在 1472 行的视图里（本仓无挂载测试台），
 * 按该目录既有惯例用**源码契约**钉；「修改中」档走**真实组件行为**。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

/** 与同目录其余 spec 一致：源码审查前**先剥注释**（JSDoc 会文档化符号，裸断言必误挂）。 */
function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

describe('Phase 208 §1：手工未提交草稿关闭确认仍由抽屉负责', () => {
  const drawer = source('./components/ArchiveDetailDrawer.vue')

  it('确认框仍只有「放弃并离开 / 继续填写」两个按钮', () => {
    expect(drawer).toContain('discardDraftArchive(')
    expect(drawer).toContain('档案尚未提交')
    expect(drawer).toContain('放弃并离开')
    expect(drawer).toContain('继续填写')
    expect(drawer).toContain('if (await canClose()) done()')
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
  can_discard_draft: false,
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

const mocks = vi.hoisted(() => ({
  getArchive: vi.fn(async (_id: number): Promise<unknown> => null),
  submitArchiveAmend: vi.fn(async (_id: number) => ({ approved: false })),
  discardArchiveAmend: vi.fn(async (_id: number) => ({ id: _id, review_kind: null })),
  noop: vi.fn(async () => ({})),
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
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
// 抽屉内部有 `onBeforeRouteLeave`（Phase 138），部分 mock 必须给全，否则 setup 里调 undefined 直接炸。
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

const confirmSpy = vi.spyOn(ElMessageBox, 'confirm')

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
  confirmSpy.mockReset()
})

describe('Phase 139 §2：「修改中」档 —— 确认框 ✕ / Esc = 取消（不废弃、抽屉不关）', () => {
  it('✕ / Esc（`close`）→ 不调 discardArchiveAmend、不关抽屉；且确认框不再区分 cancel / close', async () => {
    // 用户点确认框右上角 ✕ 时，Element Plus reject 的是 `'close'`（distinguish 开关决定这个字面量）
    confirmSpy.mockRejectedValue('close')
    mocks.getArchive.mockResolvedValue(AMEND)
    const wrapper = mount(ArchiveDetailDrawer, {
      props: { visible: true, archiveId: 151 },
      global: { plugins: [ElementPlus], stubs: STUBS },
    })
    await flushPromises()

    const done = vi.fn()
    ;(wrapper.vm as unknown as CloseVm).onBeforeClose(done)
    await flushPromises()

    // 不废弃 = 不删；不 done() = 抽屉不关
    expect(mocks.discardArchiveAmend).not.toHaveBeenCalled()
    expect(mocks.submitArchiveAmend).not.toHaveBeenCalled()
    expect(done).not.toHaveBeenCalled()
    // 关键：确认框不再要求区分 cancel / close（否则 `'close'` 又会被人接成「放弃」）
    expect(confirmSpy.mock.calls[0][2]).not.toHaveProperty('distinguishCancelAndClose')
    expect(confirmSpy.mock.calls[0][2]).toMatchObject({ closeOnClickModal: false })

    wrapper.unmount()
  })
})
