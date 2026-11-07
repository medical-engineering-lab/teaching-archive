/**
 * `ArchiveHistoryTab`（历史版本页签）—— 组件契约。
 *
 * Phase 66：该页签只负责**内容快照**（`archive_revision`）这条线，
 * 与档案的**文件 / PDF 版本**（「成果」页签）是两个维度。
 *
 * Phase 75 §2.5：**按材料分组** + **删除记录**（仅非当前版本）
 * → Phase 197：字段差异表替换为文件版本 A/B 双栏 PDF 对比
 * → **Phase 201（本档）**：材料内对比**只认内容版本** —— 每组「内容版本对比：A ↔ B 对比」
 *   打开 `RevisionPdfCompareDialog`；文件版本对比 / 「管理文件版本」整体下线。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

const mocks = vi.hoisted(() => ({
  // 显式声明返回类型：否则类型从**首个对象字面量**推断，后续用例补 `can_preview`
  // 等可选位会被 tsc 判为「未知属性」（TS2353）。
  listEntries: vi.fn(async (): Promise<Array<Record<string, unknown>>> => [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'M-151',
      year: 2026,
      term: 0,
      title: '教案',
      entry_no: null,
      status: 'draft',
      raw_status: 'draft',
      user_id: 9,
      user_name: '张三',
      form_id: 3,
      form_instance_id: 187,
      deadline: null,
      remark: null,
      revision_count: 2,
      submit_count: 0,
      submitted_at: null,
      submitted_by: null,
      submitted_by_name: null,
      current_revision_id: 12,
      current_revision_no: 2,
      current_revision_at: null,
      current_revision_by: null,
      current_revision_by_name: null,
      pdf_version_id: null,
      can_edit: true,
      can_submit: true,
      can_finalize: true,
      can_cancel: true,
      can_reopen: false,
      can_restore: true,
      can_manage_attachments: true,
      can_delete: true,
      attachment_count: 0,
      readonly_reason: null,
    },
    {
      entry_id: 702,
      archive_id: 151,
      archive_no: 'M-151',
      year: 2026,
      term: 0,
      title: null,
      entry_no: null,
      status: 'finalized',
      raw_status: 'finalized',
      user_id: 9,
      user_name: '张三',
      form_id: 4,
      form_instance_id: 188,
      deadline: null,
      remark: null,
      revision_count: 1,
      submit_count: 1,
      submitted_at: null,
      submitted_by: null,
      submitted_by_name: null,
      current_revision_id: 21,
      current_revision_no: 1,
      current_revision_at: null,
      current_revision_by: null,
      current_revision_by_name: null,
      pdf_version_id: null,
      can_edit: false,
      can_submit: false,
      can_finalize: false,
      can_cancel: false,
      can_reopen: false,
      can_restore: false,
      can_manage_attachments: false,
      // 已归档且非管理员 → 不可删（Phase 75 §2.5 按材料能力位）
      can_delete: false,
      attachment_count: 0,
      readonly_reason: 'maintenance_archived',
    },
  ]),
  listRevisions: vi.fn(async (entryId: number): Promise<Array<Record<string, unknown>>> => {
    if (entryId === 702) {
      return [
        {
          revision_id: 21,
          archive_id: 151,
          entry_id: 702,
          revision_no: 1,
          change_type: 'submit',
          note: '第一次提交',
          created_by: 9,
          created_by_name: '张三',
          created_at: '2026-10-06 10:00',
          has_content: true,
          attachment_count: 0,
          pdf_version_id: 41,
          is_current: true,
        },
      ]
    }
    return [
      {
        revision_id: 11,
        archive_id: 151,
        entry_id: 701,
        revision_no: 1,
        change_type: 'restore',
        note: '初版',
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-01 09:00',
        has_content: true,
        attachment_count: 0,
        pdf_version_id: 31,
        is_current: false,
      },
      {
        revision_id: 12,
        archive_id: 151,
        entry_id: 701,
        revision_no: 2,
        change_type: 'attachment',
        note: null,
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-05 10:00',
        has_content: true,
        attachment_count: 1,
        pdf_version_id: 33,
        is_current: true,
      },
    ]
  }),
  getRevision: vi.fn(async () => ({
    revision_id: 11,
    archive_id: 151,
    entry_id: 701,
    revision_no: 1,
    change_type: 'restore',
    note: null,
    created_by: 9,
    created_by_name: '张三',
    created_at: '2026-10-01 09:00',
    has_content: true,
    attachment_count: 0,
    pdf_version_id: 31,
    is_current: false,
    content: { a: '值1' },
    attachments: [],
  })),
  restore: vi.fn(async () => ({
    entry_id: 701,
    archive_id: 151,
    revision_no: 4,
    revision_id: 14,
    restored_from: 11,
    status: 'draft',
    pdf_version_id: 36,
  })),
  removeRevision: vi.fn(async () => ({
    entry_id: 701,
    archive_id: 151,
    revision_id: 11,
    revision_no: 1,
    pdf_version_id: 31,
    deleted_files: 1,
    current_revision_no: 2,
  })),
  downloadVersion: vi.fn(async () => undefined),
  // Phase 93 §4：项目档案历史 = **档案级内容版本**（`archive_revision`，聚合内容）
  listArchiveRevisions: vi.fn(
    async (_archiveId: number): Promise<Record<string, unknown>> => ({
      archive_id: 151,
      can_restore: true,
      can_delete: true,
      items: [
        {
          revision_id: 81,
          archive_id: 151,
          revision_no: 1,
          change_type: 'save',
          note: '初版',
          pdf_version_id: null,
          created_by: 9,
          created_by_name: '张三',
          created_at: '2026-10-08 09:00',
          attachment_count: 0,
          has_content: true,
          is_current: false,
        },
        {
          revision_id: 82,
          archive_id: 151,
          revision_no: 2,
          change_type: 'submit',
          note: null,
          pdf_version_id: 88,
          created_by: 9,
          created_by_name: '张三',
          created_at: '2026-10-08 10:00',
          attachment_count: 0,
          has_content: true,
          is_current: true,
        },
      ],
    }),
  ),
  restoreArchiveRevision: vi.fn(
    async (): Promise<Record<string, unknown>> => ({
      archive_id: 151,
      revision_id: 83,
      revision_no: 3,
      restored_from: 1,
      instances_restored: 1,
    }),
  ),
  removeArchiveRevision: vi.fn(
    async (): Promise<Record<string, unknown>> => ({
      archive_id: 151,
      revision_id: 81,
      revision_no: 1,
      current_revision_no: 2,
      pdf_version_kept: false,
    }),
  ),
  getInstance: vi.fn(async () => ({
    id: 187,
    fields: [{ key: 'a', label: '字段A', field_type: 'text' }],
  })),
  // Phase 134 / Phase 156：历史版本预览改走「按该版本内容**实时渲染 PDF**」这条读路径，
  // 且只取 Blob（弹窗 + 竞态由 `usePdfPreview` 负责）。
  fetchRevisionPdfBlob: vi.fn(
    async (_revisionId: number): Promise<Blob> =>
      new Blob(['%PDF-1.7'], { type: 'application/pdf' }),
  ),
  // 「无权限访问该资源」这类**误报**是本批要钉的反面 —— 断言「一条失败不弹红字」。
  notifyError: vi.fn(),
  /** Phase 156：`usePdfPreview()` 的替身（组件只调 `openPdfPreview`）。 */
  pdfPreview: {
    visible: { value: false },
    title: { value: '' },
    src: { value: '' },
    loading: { value: false },
    errorText: { value: '' },
    downloading: { value: false },
    downloadLabel: { value: '' },
    openPdfPreview: vi.fn(async (_options: Record<string, unknown>): Promise<void> => undefined),
    close: vi.fn(),
    runDownload: vi.fn(async () => undefined),
    onDialogClosed: vi.fn(),
  },
}))

vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))

vi.mock('@/api/archiveEntries', () => ({
  listArchiveEntries: mocks.listEntries,
  listEntryRevisions: mocks.listRevisions,
  getEntryRevision: mocks.getRevision,
  restoreEntryRevision: mocks.restore,
  deleteEntryRevision: mocks.removeRevision,
  downloadArchiveVersion: mocks.downloadVersion,
  listArchiveRevisions: mocks.listArchiveRevisions,
  restoreArchiveRevision: mocks.restoreArchiveRevision,
  deleteArchiveRevision: mocks.removeArchiveRevision,
}))

vi.mock('@/api/forms', () => ({
  getFormInstance: mocks.getInstance,
  // Phase 156：`previewRevisionPdf` → `fetchRevisionPdfBlob`（弹窗由 usePdfPreview 统一）
  fetchRevisionPdfBlob: mocks.fetchRevisionPdfBlob,
}))

/** Phase 156：历史版本预览不再开新标签，改调 `usePdfPreview().openPdfPreview(...)`。 */
vi.mock('@/composables/usePdfPreview', () => ({
  usePdfPreview: () => mocks.pdfPreview,
}))

import ArchiveHistoryTab from '@/components/ArchiveHistoryTab.vue'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveHistoryTab, {
    props: { archiveId: 151, archiveNo: 'M-151', ...props },
    global: {
      plugins: [ElementPlus],
      // 对比弹窗里的 PdfViewer 不用真跑（jsdom 没有 pdfjs 的运行环境）
      stubs: { PdfViewer: true },
    },
  })
}

/**
 * jsdom 不实现 Blob URL —— 对比弹窗会用到，补桩。
 * （revoke 的时机由 `phase201HistoryContentVersionPdfCompare.spec.ts` 专门钉。）
 */
function stubObjectUrl(): void {
  let seq = 0
  URL.createObjectURL = vi.fn(
    () => `blob:revision-${++seq}`,
  ) as unknown as typeof URL.createObjectURL
  URL.revokeObjectURL = vi.fn() as unknown as typeof URL.revokeObjectURL
}

interface Group {
  entry_id: number
  title: string
  canRestore: boolean
  canDelete: boolean
  revisions: Array<{ revision_id: number; revision_no: number; is_current: boolean }>
}

interface HistoryVm {
  groups: Group[]
  materials: Array<{ entry_id: number }>
  /** Phase 134：行级渲染键（`entry-revision:<id>` / `archive-revision:<id>`），兼作防连点凭据。 */
  previewingKeys: string[]
  archiveRevisions: Array<{ revision_id: number; has_content?: boolean }>
  onPreview: (row: unknown) => Promise<void>
  onPreviewArchiveRevision: (row: unknown) => Promise<void>
  onRestore: (row: unknown) => Promise<void>
  onDeleteRevision: (row: unknown) => Promise<void>
  /** Phase 201：内容版本对比（A/B 两个 `archive_revision`）。 */
  compareVisible: boolean
  compareTitle: string
  compareRevisions: Array<{ revision_id: number; revision_no: number }>
  /** 每组的 A/B 选择（`entry_id → { a, b }`），默认最新 / 第二新。 */
  comparePicks: Record<number, { a: number | null; b: number | null }>
}

function vmOf(wrapper: ReturnType<typeof factory>): HistoryVm {
  return wrapper.vm as unknown as HistoryVm
}

/** 取某材料的版本行（真实挂载的 rows 对象，便于直接喂给事件处理器）。 */
function rowAt(wrapper: ReturnType<typeof factory>, entryId: number, revisionNo: number) {
  const group = vmOf(wrapper).groups.find((g) => g.entry_id === entryId)
  return group?.revisions.find((r) => r.revision_no === revisionNo)
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => {
    // `mocks.pdfPreview` 是嵌套对象（不是 spy），浅层遍历要跳过它，改由下面显式清理
    const cleanable = mock as unknown as { mockClear?: () => void }
    if (typeof cleanable.mockClear === 'function') cleanable.mockClear()
  })
  mocks.pdfPreview.openPdfPreview.mockClear()
  mocks.pdfPreview.close.mockClear()
  mocks.pdfPreview.runDownload.mockClear()
  mocks.pdfPreview.onDialogClosed.mockClear()
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
  stubObjectUrl()
})

describe('ArchiveHistoryTab 历史版本（Phase 75 §2.5 分组口径）', () => {
  it('按材料分组加载：材料清单 + 逐材料版本', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
    expect(mocks.listRevisions).toHaveBeenCalledWith(701)
    expect(mocks.listRevisions).toHaveBeenCalledWith(702)
    const groups = vmOf(wrapper).groups
    expect(groups).toHaveLength(2)
    expect(groups[0].title).toBe('教案')
    // 未命名材料回落「材料 #id」
    expect(groups[1].title).toBe('材料 #702')
    // 组内版本号倒序
    expect(groups[0].revisions.map((r) => r.revision_no)).toEqual([2, 1])
  })

  it('版本类型中文化：restore → 回退 / attachment → 附件', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.text()).toContain('回退')
    expect(wrapper.text()).toContain('附件')
  })

  /**
   * Phase 134：预览从「拉内容 → 字段级两列渲染（弹窗）」改为
   * 「按该版本内容**实时渲染 PDF** → Blob 内联打开」—— 与「当前内容预览」同一条路。
   *
   * 反面：**不再**拉 `/revisions` 详情（那正是本批退役的字段级渲染数据源）。
   */
  it('预览材料版本 → 交给统一弹窗，懒调 fetchRevisionPdfBlob(revision_id)（不再拉详情、不再开新标签）', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview(rowAt(wrapper, 701, 1))
    await flushPromises()
    // Phase 156：`previewRevisionPdf` → `fetchRevisionPdfBlob`，且由弹窗的 `load` 惰性调用
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      title: string
      load: () => Promise<Blob>
    }
    expect(opened.title).toBe('v1 内容快照')
    await opened.load()
    expect(mocks.fetchRevisionPdfBlob).toHaveBeenCalledWith(11)
    expect(mocks.getRevision).not.toHaveBeenCalled()
    expect(document.body.textContent).not.toContain('历史版本预览')
    // 渲染结束 → 行级 loading 复位
    expect(vmOf(wrapper).previewingKeys).toEqual([])
  })

  it('渲染中连点 → 只打开一个预览（防连点；首次约 5s，叠点会叠出一串 soffice）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    const row = rowAt(wrapper, 701, 1)
    // 同一 tick 内两次：`previewingKeys` 同步置位 → 第二次被挡
    const first = vm.onPreview(row)
    const second = vm.onPreview(row)
    await Promise.all([first, second])
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    expect(vm.previewingKeys).toEqual([])
    // 渲染结束后**再点仍可用**（防连点不是永久锁死）
    await vm.onPreview(row)
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(2)
  })

  it('has_content=false 的版本 → 按钮置灰、且**不发请求**', async () => {
    mocks.listRevisions.mockResolvedValueOnce([
      {
        revision_id: 61,
        archive_id: 151,
        entry_id: 701,
        revision_no: 9,
        change_type: 'attachment',
        note: null,
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-09 09:00',
        has_content: false,
        attachment_count: 0,
        pdf_version_id: null,
        is_current: true,
      },
    ])
    const wrapper = factory()
    await flushPromises()
    const previewBtns = wrapper.findAll('button').filter((b) => b.text() === '预览')
    // 701 的 v9 无内容 → 置灰；702 的 v1 有内容 → 可点
    expect(previewBtns.filter((b) => b.attributes('disabled') !== undefined)).toHaveLength(1)
    // 直调处理器同样不发请求（置灰之外再兜一层）
    await vmOf(wrapper).onPreview(rowAt(wrapper, 701, 9))
    expect(mocks.pdfPreview.openPdfPreview).not.toHaveBeenCalled()
  })

  it('历史记录不再提供当时 PDF 入口', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.text()).not.toContain('当时 PDF')
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
  })

  it('整档与材料版本预览走**同一个通道**（都按该版本内容实时渲染 PDF）', async () => {
    const wrapper = factory({ archiveType: 'PROJECT' })
    await flushPromises()
    const vm = vmOf(wrapper)
    await vm.onPreviewArchiveRevision(vm.archiveRevisions[0])
    await flushPromises()
    const archiveCall = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<Blob>
    }
    await archiveCall.load()
    expect(mocks.fetchRevisionPdfBlob).toHaveBeenLastCalledWith(81)
    await vm.onPreview(rowAt(wrapper, 701, 1))
    await flushPromises()
    const entryCall = mocks.pdfPreview.openPdfPreview.mock.calls[1]?.[0] as {
      load: () => Promise<Blob>
    }
    await entryCall.load()
    expect(mocks.fetchRevisionPdfBlob).toHaveBeenLastCalledWith(11)
    // 「历史版本预览」弹窗整块退役
    expect(document.body.textContent).not.toContain('历史版本预览')
    expect(wrapper.text()).not.toContain('当时 PDF')
  })

  it('回退：二次确认后调接口并通知父级刷新', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onRestore(rowAt(wrapper, 701, 1))
    await flushPromises()
    expect(mocks.restore).toHaveBeenCalledWith(701, 11)
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('删除记录（非当前版本）：二次确认后调 DELETE 并通知父级刷新', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRevision(rowAt(wrapper, 701, 1))
    await flushPromises()
    expect(mocks.removeRevision).toHaveBeenCalledWith(701, 11)
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('当前版本不出删除按钮；can_delete=false 的材料也不出删除按钮', async () => {
    const wrapper = factory()
    await flushPromises()
    const delBtns = wrapper.findAll('button').filter((b) => b.text() === '删除')
    // 只有 701 的 v1（v2 是当前版本；702 不可删）
    expect(delBtns).toHaveLength(1)
  })

  it('can_restore=false 的材料 →「恢复」按钮禁用', async () => {
    const wrapper = factory()
    await flushPromises()
    const restoreBtns = wrapper.findAll('button').filter((b) => b.text() === '回退')
    // 701（可回退）有 2 个版本 → 2 个可用；702（不可回退）1 个版本 → 1 个置灰
    expect(restoreBtns).toHaveLength(3)
    expect(restoreBtns.filter((b) => b.attributes('disabled') === undefined)).toHaveLength(1)
    expect(restoreBtns.filter((b) => b.attributes('disabled') !== undefined)).toHaveLength(2)
  })

  it('Phase 201：材料组底部是「内容版本对比」，A/B 默认最新/第二新，不跨材料', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    // 旧字段差异表 / 文件版本入口整块退役
    expect(wrapper.find('.diff-bar').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('材料内对比')
    expect(wrapper.text()).not.toContain('文件版本对比')
    expect(wrapper.text()).not.toContain('管理文件版本')

    const bars = wrapper.findAll('.content-version-bar')
    expect(bars).toHaveLength(2)
    expect(bars[0].text()).toContain('内容版本对比')

    // 701 的两个内容版本（v2 / v1）→ 默认 A = v2（revision 12）、B = v1（revision 11）
    expect(vm.comparePicks[701]).toEqual({ a: 12, b: 11 })
    // 702 只有 1 个版本 → 给原因、不给可选下拉
    expect(vm.comparePicks[702]).toEqual({ a: 21, b: null })
    expect(bars[1].text()).toContain('仅 1 个内容版本，暂无可对比版本')
  })

  it('Phase 201：点「对比」→ 只带该材料组的内容版本打开弹窗', async () => {
    const wrapper = factory()
    await flushPromises()
    const bar = wrapper.findAll('.content-version-bar')[0]
    const compareBtn = bar.findAll('button').find((b) => b.text() === '对比')
    expect(compareBtn?.attributes('disabled')).toBeUndefined()
    await compareBtn?.trigger('click')
    await flushPromises()

    const vm = vmOf(wrapper)
    expect(vm.compareVisible).toBe(true)
    // 精确切片：只有 701 的两条，不混入 702
    expect(vm.compareRevisions.map((rev) => rev.revision_id)).toEqual([12, 11])
    // A/B 用的是材料组里选中的那两条
    expect(vm.compareTitle).toContain('内容版本对比')
    expect(vm.compareTitle).toContain('教案')
  })

  it('Phase 201：A/B 选成同一条 → 按钮禁用并提示（不发对比）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    // 直接把 B 改成与 A 相同 → 组内按钮置灰 + 文案
    vm.comparePicks = { ...vm.comparePicks, 701: { a: 12, b: 12 } }
    await flushPromises()
    const bar = wrapper.findAll('.content-version-bar')[0]
    const compareBtn = bar.findAll('button').find((b) => b.text() === '对比')
    expect(compareBtn?.attributes('disabled')).toBeDefined()
    expect(bar.text()).toContain('请选择两个不同版本')
    await compareBtn?.trigger('click')
    await flushPromises()
    expect(vm.compareVisible).toBe(false)
  })

  it('无 archiveId → 空态且不发请求', async () => {
    const wrapper = factory({ archiveId: null })
    await flushPromises()
    expect(mocks.listEntries).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('尚无内容版本')
  })

  it('换档案（archiveId 变化）→ 重新加载材料与版本', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listEntries).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ archiveId: 152 })
    await flushPromises()
    expect(mocks.listEntries).toHaveBeenCalledTimes(2)
    expect(mocks.listEntries).toHaveBeenLastCalledWith(152)
  })

  /**
   * 误报修复（一）：**不该发的请求不发**。
   *
   * 协作人对**别人**的材料只有元数据（Phase 100 §3 行级 `can_preview=false`），
   * 它的 `/revisions` 必被后端拒（`40302 DATA_SCOPE_DENIED` → 「无权限访问该资源」）。
   * 判据与材料清单**同一处**（`can_preview !== false`），不再无谓请求、也不再撞 403。
   */
  it('can_preview=false 的材料**不发** revisions 请求（与材料清单同一判据）', async () => {
    mocks.listEntries.mockResolvedValueOnce([
      { entry_id: 701, title: '教案', can_restore: true, can_delete: true, form_instance_id: 187 },
      // 别人的材料：只有元数据 → 行级能力位 false
      {
        entry_id: 780,
        title: '别人的材料',
        can_restore: false,
        can_delete: false,
        form_instance_id: 190,
        can_preview: false,
      },
    ])
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listRevisions).toHaveBeenCalledWith(701)
    expect(mocks.listRevisions).not.toHaveBeenCalledWith(780)
    expect(mocks.listRevisions).toHaveBeenCalledTimes(1)
    // 材料清单本身仍在（展示语义不变），只是没有版本 → 不进 groups
    expect(vmOf(wrapper).materials.map((m) => m.entry_id)).toEqual([701, 780])
    expect(vmOf(wrapper).groups.map((g) => g.entry_id)).toEqual([701])
    // 不再弹「无权限访问该资源」
    expect(mocks.notifyError).not.toHaveBeenCalled()
  })

  /**
   * 误报修复（二）：**一条失败绝不清空整页**（比弹红字更糟的失败模式）。
   *
   * 这里刻意让 780 仍可预览（`can_preview` 未下发）→ 会被拉版本 → 请求 reject（模拟 403）。
   * 期望：701 的数据**照常显示**，页面不被清空（旧实现 `Promise.all` 一 reject 就三数组全清空）。
   * 这也是防回归：将来后端权限变严 / 出现脏数据，同样一条 403 不得再清空整页。
   */
  it('某条材料的 revisions 请求失败（403）→ 其余材料照常显示，整页不清空', async () => {
    mocks.listEntries.mockResolvedValueOnce([
      { entry_id: 701, title: '教案', can_restore: true, can_delete: true, form_instance_id: 187 },
      { entry_id: 780, title: '别人的材料', can_restore: true, can_delete: true, form_instance_id: 190 },
    ])
    mocks.listRevisions
      .mockResolvedValueOnce([
        {
          revision_id: 11,
          archive_id: 151,
          entry_id: 701,
          revision_no: 1,
          change_type: 'submit',
          note: '初版',
          created_by: 9,
          created_by_name: '张三',
          created_at: '2026-10-01 09:00',
          has_content: true,
          attachment_count: 0,
          pdf_version_id: 31,
          is_current: true,
        },
      ])
      .mockRejectedValueOnce(new Error('无权限访问该资源'))
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listRevisions).toHaveBeenCalledWith(701)
    expect(mocks.listRevisions).toHaveBeenCalledWith(780)
    // 材料清单未被清空；701 的版本照常展示；失败的 780 只是不进 groups
    expect(vmOf(wrapper).materials.map((m) => m.entry_id)).toEqual([701, 780])
    expect(vmOf(wrapper).groups.map((g) => g.entry_id)).toEqual([701])
    expect(wrapper.text()).toContain('教案')
    // 逐条兜底是**静默**降级（不发红字），与「不发该请求」的目的一致
    expect(mocks.notifyError).not.toHaveBeenCalled()
  })
})

/**
 * Phase 104：项目档案历史改为**按材料分组**，与维护档案对齐。
 *
 * 数据链同时保留：
 * - 材料 revision（按材料分组展示）；
 * - 档案级 revision（整档提交 / 审核通过）。
 *
 * 管理端（`management=true`）过滤 `save` 草稿版本，只保留最终提交 / 回退 / 附件变更。
 */
describe('ArchiveHistoryTab 项目档案历史按材料对齐维护档案', () => {
  const PROJECT = { archiveType: 'PROJECT' }

  interface ProjectVm {
    groups: Array<{ entry_id: number; revisions: Array<{ change_type: string }> }>
    archiveRevisions: Array<Record<string, unknown>>
    canRestoreArchive: boolean
    canDeleteArchive: boolean
  }

  function projectVm(wrapper: ReturnType<typeof factory>): ProjectVm {
    return wrapper.vm as unknown as ProjectVm
  }

  it('按 archive_type=PROJECT 分流 → 同时读档案级版本和材料版本，并渲染材料分组', async () => {
    const wrapper = factory(PROJECT)
    await flushPromises()
    expect(mocks.listArchiveRevisions).toHaveBeenCalledWith(151)
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
    expect(mocks.listRevisions).toHaveBeenCalledWith(701)
    expect(mocks.listRevisions).toHaveBeenCalledWith(702)
    const vm = projectVm(wrapper)
    expect(vm.archiveRevisions.map((r) => r.revision_no)).toEqual([1, 2])
    expect(vm.canRestoreArchive).toBe(true)
    expect(vm.canDeleteArchive).toBe(true)
    expect(wrapper.text()).toContain('整档提交与回退记录')
    expect(wrapper.findAll('button').filter((b) => b.text() === '删除')).toHaveLength(2)
    expect(vm.groups.map((group) => group.entry_id)).toEqual([701, 702])
    expect(wrapper.text()).toContain('教案')
    expect(wrapper.text()).toContain('材料 #702')
  })

  it('管理端保留保存版本，版本链完整可追溯', async () => {
    mocks.listRevisions.mockResolvedValueOnce([
      {
        revision_id: 11,
        archive_id: 151,
        entry_id: 701,
        revision_no: 1,
        change_type: 'save',
        note: '草稿',
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-01 09:00',
        has_content: true,
        attachment_count: 0,
        pdf_version_id: null,
        is_current: false,
      },
      {
        revision_id: 12,
        archive_id: 151,
        entry_id: 701,
        revision_no: 2,
        change_type: 'submit',
        note: '提交',
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-02 09:00',
        has_content: true,
        attachment_count: 0,
        pdf_version_id: 31,
        is_current: true,
      },
    ])
    const wrapper = factory({ ...PROJECT, management: true })
    await flushPromises()
    const vm = projectVm(wrapper)
    const types = vm.groups.flatMap((group) => group.revisions.map((rev) => rev.change_type))
    expect(types).toContain('save')
    expect(types).toContain('submit')
  })

  it('教师端仍显示自己的 save 草稿版本', async () => {
    mocks.listRevisions.mockResolvedValueOnce([
      {
        revision_id: 11,
        archive_id: 151,
        entry_id: 701,
        revision_no: 1,
        change_type: 'save',
        note: '草稿',
        created_by: 9,
        created_by_name: '张三',
        created_at: '2026-10-01 09:00',
        has_content: true,
        attachment_count: 0,
        pdf_version_id: null,
        is_current: true,
      },
    ])
    const wrapper = factory(PROJECT)
    await flushPromises()
    const vm = projectVm(wrapper)
    const types = vm.groups.flatMap((group) => group.revisions.map((rev) => rev.change_type))
    expect(types).toContain('save')
  })

  it('维护档案不调档案级端点（回归：两条链互不影响）', async () => {
    factory()
    await flushPromises()
    expect(mocks.listArchiveRevisions).not.toHaveBeenCalled()
    expect(mocks.listRevisions).toHaveBeenCalled()
  })
})
