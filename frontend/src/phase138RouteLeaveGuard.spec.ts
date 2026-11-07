/**
 * Phase 138（`docs/decisions/DR-011-close-means-discard.md` §11）—— 离开页面 / 路由也要受
 * 「关闭 = 放弃」约束。
 *
 * **洞在哪**：抽屉是**组件状态**（`detailArchiveId` + `detailVisible`），不是路由 ——
 * 浏览器后退 / 点菜单 → `ArchivesView` 卸载 → 抽屉随组件销毁，`el-dialog` 的 `before-close`
 * **一次都不会跑**，从未提交的手工草稿就这样留在库里。
 *
 * **补法**（两个出口、同一个判定 `canClose()`）：
 *  - `onBeforeRouteLeave` → 返回 `false` 即**取消导航**（可拦截，故 props 契约从回调式
 *    `beforeClose(done, canDiscardDraft)` 升级为 `beforeCloseAsync(canDiscardDraft) → Promise<boolean>`）；
 *  - `beforeunload`（F5 / 关标签页）→ **只原生提示、不丢弃**（浏览器不允许卸载时跑异步请求，
 *    这是已知差异，见 DR-011 §11；不要用 `sendBeacon` 补）。
 *
 * 本 spec 用 **`importOriginal` 部分 mock** 保住 `vue-router` 其余导出，只把
 * `onBeforeRouteLeave` 换成一个「把守卫回调收进数组」的桩，然后**手动调用**它 ——
 * 断言的必须是**返回值**（`false` = 导航真的被取消），不是「没报错」。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

/** 被收集到的路由守卫（`onBeforeRouteLeave` 的回调）。 */
type LeaveGuard = () => boolean | Promise<boolean>

const routerMock = vi.hoisted(() => ({ guards: [] as unknown[], push: vi.fn(async () => undefined) }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRouter: () => ({ push: routerMock.push }),
    // 只有一个参数（守卫回调）—— 组件里的写法是 `onBeforeRouteLeave(() => canClose())`
    onBeforeRouteLeave: (guard: unknown) => {
      routerMock.guards.push(guard)
    },
  }
})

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
  requestAmend: mocks.noop,
  requestArchiveAmend: mocks.noop,
  submitArchiveAmend: mocks.submitArchiveAmend,
  discardArchiveAmend: mocks.discardArchiveAmend,
  submitMaintenanceArchive: mocks.noop,
}))

vi.mock('@/api/maintenance', () => ({
  markMemberReady: mocks.noop,
  unconfirmProjectMember: mocks.noop,
}))

vi.mock('@/utils/archiveNavigation', () => ({ openArchiveEntryForm: mocks.noop }))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { isSuper: false, id: 9 },
    roles: [],
  }),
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

/** 手工档：从未提交过的草稿（后端能力位 `can_discard_draft`）。 */
const DRAFT = {
  id: 691,
  name: '2026 教学档案',
  archive_no: 'M-691',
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
  review_kind: null,
  has_pending_amend: false,
  can_submit_amend: false,
  can_discard_draft: true,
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

/** 「修改中」：归档后修改的第一段（`archive.status` 仍是 `archived`）。 */
const AMEND = {
  ...DRAFT,
  id: 151,
  status: 'archived',
  review_kind: 'ARCHIVE_AMEND_DRAFT',
  has_pending_amend: true,
  can_submit_amend: true,
  can_discard_draft: false,
}

interface DrawerVm {
  onBeforeClose: (done: () => void) => void
  onSubmitAmendFromDetail: (confirmed?: boolean) => Promise<boolean>
}

const confirmSpy = vi.spyOn(ElMessageBox, 'confirm')

/** 触发一次 `beforeunload`（`cancelable` 才能读出 `defaultPrevented`）。 */
function fireBeforeUnload(): Event {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event
}

/** 挂载抽屉并取回它在 setup 里注册的路由守卫。 */
async function mountWith(
  detail: Record<string, unknown> | null,
  extraProps: Record<string, unknown> = {},
): Promise<{ wrapper: ReturnType<typeof mount>; guard: LeaveGuard }> {
  routerMock.guards.length = 0
  mocks.getArchive.mockResolvedValue(detail)
  const wrapper = mount(ArchiveDetailDrawer, {
    props: { visible: true, archiveId: 691, ...extraProps },
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
  await flushPromises()
  expect(routerMock.guards).toHaveLength(1)
  return { wrapper, guard: routerMock.guards[0] as LeaveGuard }
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
  confirmSpy.mockReset()
  confirmSpy.mockResolvedValue('confirm' as never)
  routerMock.push.mockClear()
})

describe('Phase 138 §1：路由守卫与关闭按钮共用 canClose()', () => {
  it('① 没打开任何档案（detail 为 null）→ 守卫放行', async () => {
    const { wrapper, guard } = await mountWith(null)
    expect(await guard()).toBe(true)
    expect(confirmSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('② 手工草稿确认离开 → 删除草稿并放行', async () => {
    const { wrapper, guard } = await mountWith(DRAFT)
    expect(await guard()).toBe(true)
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(mocks.discardDraftArchive).toHaveBeenCalledWith(691)
    wrapper.unmount()
  })

  it('③ 手工草稿取消离开 → 保留草稿并阻止导航', async () => {
    confirmSpy.mockRejectedValue('cancel')
    const { wrapper, guard } = await mountWith(DRAFT)
    expect(await guard()).toBe(false)
    expect(mocks.discardDraftArchive).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('Phase 138 §2：「修改中」档 —— 守卫里也只弹**一次**确认框', () => {
  it('④ 确认框「取消」（继续修改）→ `false`，且**不**废弃本轮修改', async () => {
    confirmSpy.mockRejectedValue('cancel')
    const { wrapper, guard } = await mountWith(AMEND)
    expect(await guard()).toBe(false)
    expect(mocks.discardArchiveAmend).not.toHaveBeenCalled()
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('⑤ 确认框 ✕ / Esc（Phase 139 起 = 取消）→ `false`（**导航被取消**）、不废弃', async () => {
    confirmSpy.mockRejectedValue('close')
    const { wrapper, guard } = await mountWith(AMEND)
    // 断言的必须是**返回值**：false 才会让 vue-router 取消导航（不是「没报错」）
    expect(await guard()).toBe(false)
    expect(mocks.discardArchiveAmend).not.toHaveBeenCalled()
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('⑥ 废弃失败 → 不放行（留在详情重试，别把未废弃的改动带走）', async () => {
    confirmSpy.mockResolvedValue('confirm' as never)
    mocks.discardArchiveAmend.mockRejectedValueOnce(new Error('403'))
    const { wrapper, guard } = await mountWith(AMEND)
    expect(await guard()).toBe(false)
    wrapper.unmount()
  })
})

describe('Phase 138 §3：提交 / 废弃进行中 → 拦下（不弹窗、不放行）', () => {
  it('⑦ `amendSubmitting` 为真时守卫返回 `false`', async () => {
    // 走真实入口把 amendSubmitting 置真：提交请求挂起不返回
    let release: ((value: { approved: boolean }) => void) | undefined
    mocks.submitArchiveAmend.mockImplementation(
      () =>
        new Promise<{ approved: boolean }>((resolve) => {
          release = resolve
        }),
    )
    const { wrapper, guard } = await mountWith(AMEND)
    void (wrapper.vm as unknown as DrawerVm).onSubmitAmendFromDetail(true)
    await flushPromises()

    expect(await guard()).toBe(false)
    expect(confirmSpy).not.toHaveBeenCalled()

    release?.({ approved: false })
    await flushPromises()
    wrapper.unmount()
  })
})

describe('Phase 138 §4：beforeunload 只保护未提交修改', () => {
  it('⑧ 手工未提交草稿触发原生卸载提示，但卸载期间不调用删除接口', async () => {
    const { wrapper } = await mountWith(DRAFT)
    const event = fireBeforeUnload()
    expect(event.defaultPrevented).toBe(true)
    expect(mocks.discardDraftArchive).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('⑨ 「修改中」档仍提示有未提交改动', async () => {
    const { wrapper } = await mountWith(AMEND)
    expect(fireBeforeUnload().defaultPrevented).toBe(true)
    wrapper.unmount()
  })

  it('⑩ 普通已归档档案不打断刷新', async () => {
    const { wrapper } = await mountWith({
      ...DRAFT,
      status: 'archived',
      can_discard_draft: false,
    })
    expect(fireBeforeUnload().defaultPrevented).toBe(false)
    wrapper.unmount()
  })

  it('⑪ 卸载后监听器被移除', async () => {
    const { wrapper } = await mountWith(AMEND)
    wrapper.unmount()
    expect(fireBeforeUnload().defaultPrevented).toBe(false)
  })
})

describe('Phase 138 §5：抽屉 before-close 仍走同一个 canClose()', () => {
  it('⑫ 手工草稿确认关闭 → 丢弃后 done() 放行', async () => {
    const { wrapper } = await mountWith(DRAFT)
    const done = vi.fn()
    ;(wrapper.vm as unknown as DrawerVm).onBeforeClose(done)
    await flushPromises()
    expect(mocks.discardDraftArchive).toHaveBeenCalledWith(691)
    expect(done).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('⑬ 修改中取消关闭时 done() 不调用', async () => {
    confirmSpy.mockRejectedValue('cancel')
    const { wrapper } = await mountWith(AMEND)
    const done = vi.fn()
    ;(wrapper.vm as unknown as DrawerVm).onBeforeClose(done)
    await flushPromises()
    expect(done).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
