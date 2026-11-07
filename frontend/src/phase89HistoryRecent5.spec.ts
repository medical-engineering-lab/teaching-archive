/**
 * Phase 89：`ArchiveHistoryTab`「只显示最近 5 条 + 查看更多」。
 *
 * 口径见 `docs/phase89-history-show-recent-5.md`：
 *
 * - 每组**默认只显示最近 5 条**（按 `revision_no` 倒序），组头「共 N 个内容版本」；
 * - `N > 5` → 组尾「查看更多（N-5）」→ 展开该组全部 →「收起」；
 * - `N <= 5` → **不显示**该按钮；
 * - **绝不物理删版本**（展开后仍能看到全部历史，「删除」仍是用户主动动作）；
 * - 展开状态**按分组 key** 记录 → 多组各自独立、互不影响。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

interface RevisionRow {
  revision_id: number
  archive_id: number
  entry_id: number
  revision_no: number
  change_type: string
  note: string | null
  created_by: number
  created_by_name: string
  created_at: string
  has_content: boolean
  attachment_count: number
  pdf_version_id: number | null
  is_current: boolean
}

/** 造 N 条版本（升序 revision_no；组件内部会倒序）。 */
function revisionsFor(entryId: number, count: number): RevisionRow[] {
  return Array.from({ length: count }, (_, index) => ({
    revision_id: entryId * 100 + index,
    archive_id: 151,
    entry_id: entryId,
    revision_no: index + 1,
    change_type: 'save',
    note: null,
    created_by: 9,
    created_by_name: '张三',
    created_at: '2026-10-07 07:55',
    has_content: true,
    attachment_count: 0,
    pdf_version_id: null,
    is_current: index === count - 1,
  }))
}

function material(entryId: number, title: string | null, canDelete = true) {
  return {
    entry_id: entryId,
    archive_id: 151,
    archive_no: 'M-151',
    year: 2026,
    term: 0,
    title,
    entry_no: null,
    status: 'draft',
    raw_status: 'draft',
    user_id: 9,
    user_name: '张三',
    form_id: 3,
    form_instance_id: 187,
    deadline: null,
    remark: null,
    revision_count: 0,
    submit_count: 0,
    submitted_at: null,
    submitted_by: null,
    submitted_by_name: null,
    current_revision_id: null,
    current_revision_no: null,
    current_revision_at: null,
    current_revision_by: null,
    current_revision_by_name: null,
    pdf_version_id: null,
    can_edit: true,
    can_rename: true,
    can_submit: true,
    can_finalize: true,
    can_cancel: true,
    can_reopen: false,
    can_restore: true,
    can_manage_attachments: true,
    can_delete: canDelete,
    attachment_count: 0,
    readonly_reason: null,
  }
}

const mocks = vi.hoisted(() => ({
  listEntries: vi.fn(),
  listRevisions: vi.fn(),
  getRevision: vi.fn(async () => ({ content: null, attachments: [] })),
  restore: vi.fn(async () => ({ revision_no: 99 })),
  removeRevision: vi.fn(async () => ({ revision_no: 1, deleted_files: 0 })),
  downloadVersion: vi.fn(async () => undefined),
  getArchive: vi.fn(async () => ({ id: 151, archive_type: 'MAINTENANCE', versions: [] })),
  previewTicket: vi.fn(async () => ({ pending: false, content_url: '', file_type: null })),
  getInstance: vi.fn(async () => ({ id: 187, fields: [] })),
  // Phase 93：本 spec 只测维护档案口径（不传 archiveType）—— 档案级端点不会命中，
  // 但 mock 工厂要齐备（组件 import 了这些名字）。
  listArchiveRevisions: vi.fn(async () => ({
    archive_id: 151,
    can_restore: false,
    can_delete: false,
    items: [],
  })),
  getArchiveRevision: vi.fn(async () => ({ content: {}, attachments: [] })),
  restoreArchiveRevision: vi.fn(async () => ({ revision_no: 99 })),
  removeArchiveRevision: vi.fn(async () => ({ revision_no: 1 })),
}))

vi.mock('@/api/archiveEntries', () => ({
  listArchiveEntries: mocks.listEntries,
  listEntryRevisions: mocks.listRevisions,
  getEntryRevision: mocks.getRevision,
  restoreEntryRevision: mocks.restore,
  deleteEntryRevision: mocks.removeRevision,
  downloadArchiveVersion: mocks.downloadVersion,
  listArchiveRevisions: mocks.listArchiveRevisions,
  getArchiveRevision: mocks.getArchiveRevision,
  restoreArchiveRevision: mocks.restoreArchiveRevision,
  deleteArchiveRevision: mocks.removeArchiveRevision,
}))

vi.mock('@/api/forms', () => ({ getFormInstance: mocks.getInstance }))

vi.mock('@/api/archives', () => ({ getArchive: mocks.getArchive, discardDraftArchive: vi.fn(async () => ({})) }))

vi.mock('@/api/files', () => ({ createVersionPreviewTicket: mocks.previewTicket }))

import ArchiveHistoryTab from '@/components/ArchiveHistoryTab.vue'

/** 安装「某材料 → N 条版本」的打桩数据（`counts` 的 key = entry_id）。 */
function install(counts: Record<number, number>): void {
  const entryIds = Object.keys(counts).map(Number)
  mocks.listEntries.mockResolvedValue(
    entryIds.map((id) => material(id, id === 701 ? '教案' : id === 702 ? null : `材料${id}`)),
  )
  mocks.listRevisions.mockImplementation(async (entryId: number) =>
    revisionsFor(entryId, counts[entryId] ?? 0),
  )
}

function factory() {
  return mount(ArchiveHistoryTab, {
    props: { archiveId: 151, archiveNo: 'M-151' },
    global: { plugins: [ElementPlus] },
  })
}

interface HistoryVm {
  groups: Array<{ entry_id: number; revisions: RevisionRow[] }>
  isExpanded: (key: string) => boolean
  toggleExpanded: (key: string) => void
  visibleRevisions: (group: { entry_id: number; revisions: RevisionRow[] }) => RevisionRow[]
  hiddenCount: (group: { entry_id: number; revisions: RevisionRow[] }) => number
}

function vmOf(wrapper: ReturnType<typeof factory>): HistoryVm {
  return wrapper.vm as unknown as HistoryVm
}

/** 渲染出的行数（每行至少一个「预览」按钮）。 */
function rowCount(wrapper: ReturnType<typeof factory>): number {
  return wrapper.findAll('button').filter((btn) => btn.text() === '预览').length
}

function buttonWithText(wrapper: ReturnType<typeof factory>, text: string) {
  return wrapper.findAll('button').find((btn) => btn.text() === text)
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
})

describe('ArchiveHistoryTab「只显示最近 5 条 + 查看更多」（Phase 89）', () => {
  it('N = 3 → 全显示、**不出现**「查看更多」', async () => {
    install({ 701: 3, 702: 3 })
    const wrapper = factory()
    await flushPromises()

    expect(rowCount(wrapper)).toBe(6)
    expect(wrapper.findAll('button').some((btn) => btn.text().startsWith('查看更多'))).toBe(false)
    expect(wrapper.text()).toContain('共 3 个内容版本')
  })

  it('N = 19 → 默认 5 条 + 「查看更多（14）」；展开 19 条 + 「收起」；再点回 5 条', async () => {
    install({ 701: 19, 702: 3 })
    const wrapper = factory()
    await flushPromises()

    // 默认：701 只展示 5 条 + 702 的 3 条
    expect(rowCount(wrapper)).toBe(8)
    expect(wrapper.text()).toContain('共 19 个内容版本')
    expect(buttonWithText(wrapper, '查看更多（14）')).toBeTruthy()
    // 组内倒序：最近 5 条 = v19…v15
    expect(vmOf(wrapper).visibleRevisions(vmOf(wrapper).groups[0]).map((r) => r.revision_no)).toEqual(
      [19, 18, 17, 16, 15],
    )

    // 展开 → 全部 19 条 + 3 条
    await buttonWithText(wrapper, '查看更多（14）')!.trigger('click')
    await flushPromises()
    expect(rowCount(wrapper)).toBe(22)
    expect(buttonWithText(wrapper, '收起')).toBeTruthy()
    // **不删版本**：19 条一条不少
    expect(vmOf(wrapper).groups[0].revisions).toHaveLength(19)

    // 收起 → 回到 5 条
    await buttonWithText(wrapper, '收起')!.trigger('click')
    await flushPromises()
    expect(rowCount(wrapper)).toBe(8)
    expect(buttonWithText(wrapper, '查看更多（14）')).toBeTruthy()
  })

  it('多个分组各自独立折叠：展开一组不影响另一组', async () => {
    install({ 701: 19, 702: 7 })
    const wrapper = factory()
    await flushPromises()

    const vm = vmOf(wrapper)
    expect(rowCount(wrapper)).toBe(10)
    expect(buttonWithText(wrapper, '查看更多（14）')).toBeTruthy()
    expect(buttonWithText(wrapper, '查看更多（2）')).toBeTruthy()

    // 只展开 702
    await buttonWithText(wrapper, '查看更多（2）')!.trigger('click')
    await flushPromises()
    expect(rowCount(wrapper)).toBe(5 + 7)
    expect(vm.isExpanded('entry:702')).toBe(true)
    expect(vm.isExpanded('entry:701')).toBe(false)
    // 701 的按钮文案不变（互不影响）
    expect(buttonWithText(wrapper, '查看更多（14）')).toBeTruthy()

    // 再展开 701 → 两组都全展开
    await buttonWithText(wrapper, '查看更多（14）')!.trigger('click')
    await flushPromises()
    expect(rowCount(wrapper)).toBe(19 + 7)
    expect(wrapper.findAll('button').filter((btn) => btn.text() === '收起')).toHaveLength(2)
  })

  it('回归：展开后「删除」仍只对**非当前版本**可见（且版本没被删掉）', async () => {
    install({ 701: 19, 702: 3 })
    mocks.listEntries.mockResolvedValue([
      material(701, '教案', true),
      material(702, null, false),
    ])
    const wrapper = factory()
    await flushPromises()

    // 默认折叠时：701 的 5 条里有 4 条非当前版本可删
    expect(wrapper.findAll('button').filter((btn) => btn.text() === '删除')).toHaveLength(4)

    await buttonWithText(wrapper, '查看更多（14）')!.trigger('click')
    await flushPromises()

    // 展开后：701 的 19 条中 18 条非当前版本（当前版本 = v19，无删除按钮）；702 不可删
    expect(wrapper.findAll('button').filter((btn) => btn.text() === '删除')).toHaveLength(18)
    expect(mocks.removeRevision).not.toHaveBeenCalled()
  })

  it('重新加载（换档案）→ 回到「只显示 5 条」', async () => {
    install({ 701: 19, 702: 3 })
    const wrapper = factory()
    await flushPromises()

    await buttonWithText(wrapper, '查看更多（14）')!.trigger('click')
    await flushPromises()
    expect(rowCount(wrapper)).toBe(22)

    await wrapper.setProps({ archiveId: 152 })
    await flushPromises()
    expect(rowCount(wrapper)).toBe(8)
    expect(vmOf(wrapper).isExpanded('entry:701')).toBe(false)
  })
})
