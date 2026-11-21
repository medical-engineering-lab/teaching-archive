/**
 * Phase 106：**材料作为唯一聚合根** —— 前端契约。
 *
 * 口径见 `docs/phase106-material-as-aggregation-root.md`：
 *
 * - §二：页签矩阵按 `has_form` 分两套 —— **Phase 154 第 2 批起收敛为一套 4 个**
 *   （附件页签整体退役，`has_form` 不再影响集合）；
 * - §三.2：材料清单**展开行四块**（内容 / 附件 / 归档文件 / 历史）；
 *   ⚠️ **Phase 108 推翻本决定**：展开行整体删除 → 内容拆成列 + tooltip，
 *   附件 / 归档文件各进一个弹窗，历史块删除（由「历史记录」页签承载）。
 *   本文件对应用例已按 Phase 108 重写，旧「展开行」断言不再保留；
 * - §三：~~附件改由「材料附件」弹窗按需直取~~ → **Phase 154 起附件挂载整体下线**：
 *   材料只有「在线表格 / 文件材料（一个文件）」，文件材料的正文走
 *   `GET /archive-entries/{id}/material-file`，写入走「上传文件 / 替换」；
 *   历史**不再行内加载**（`/archive-entries/{id}/revisions` 界面已无调用，端点保留）；
 * - §六.4/§六.5：行内「历史」块删除 → 口径统一在「历史记录」页签（管理端不显示 `save`）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'

import { resolveArchiveTabKeys, resolveDefaultTab } from '@/utils/archiveActions'

const mocks = vi.hoisted(() => {
  const entries = [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'P-151',
      year: 2026,
      term: 0,
      title: '教学活动记录表',
      entry_no: '12314-20261006',
      status: 'draft',
      raw_status: 'draft',
      user_id: 9,
      user_name: '张三',
      form_id: 7,
      form_instance_id: 187,
      deadline: null,
      remark: null,
      revision_count: 2,
      submit_count: 1,
      submitted_at: '2026-10-06 18:44',
      submitted_by: 9,
      submitted_by_name: '张三',
      current_revision_id: 12,
      current_revision_no: 2,
      current_revision_at: '2026-10-05 10:00',
      current_revision_by: 9,
      current_revision_by_name: '张三',
      pdf_version_id: 34,
      readonly_reason: null,
      member_id: 31,
      member_name: '张三',
      member_status: 'ready',
      member_role: 'OWNER',
      can_edit: true,
      can_rename: true,
      can_submit: true,
      can_finalize: true,
      can_cancel: true,
      can_reopen: false,
      can_restore: true,
      can_manage_attachments: true,
      can_delete: true,
      attachment_count: 2,
    },
  ]
  const versions = [
    {
      id: 34,
      archive_id: 151,
      version_no: 2,
      file_name: '教学活动记录表.pdf',
      file_size: 100,
      file_type: 'pdf',
      md5: 'a',
      uploader_id: 9,
      uploader_name: '张三',
      file_id: 1,
      conversion_status: 'done',
      conversion_error: null,
      pdf_file_id: null,
      is_current: true,
      remark: null,
      created_at: '2026-10-06 18:44',
      form_instance_id: 187,
    },
  ]
  const revisions = [
    {
      revision_id: 12,
      entry_id: 701,
      revision_no: 2,
      change_type: 'save',
      created_by: 9,
      created_by_name: '张三',
      created_at: '2026-10-05 10:00',
      note: null,
      is_current: true,
      has_content: true,
      pdf_version_id: null,
    },
    {
      revision_id: 11,
      entry_id: 701,
      revision_no: 1,
      change_type: 'submit',
      created_by: 9,
      created_by_name: '张三',
      created_at: '2026-10-04 10:00',
      note: null,
      is_current: false,
      has_content: true,
      pdf_version_id: 33,
    },
  ]
  return {
    entries,
    versions,
    revisions,
    ensure: vi.fn(async () => ({
      archive_id: 151,
      created: false,
      entry_id: 701,
      form_instance_id: 187,
      revision_no: 2,
      entries,
      capabilities: { can_add_entry: true, can_ensure: true },
    })),
    listEntries: vi.fn(async () => entries),
    getEntry: vi.fn(async (id: number) => ({
      ...entries.find((e) => e.entry_id === id),
      archive: { id: 151, status: 'draft' },
    })),
    listRowRevisions: vi.fn(async () => revisions),
    restoreRowRevision: vi.fn(async () => ({
      entry_id: 701,
      archive_id: 151,
      revision_no: 5,
      revision_id: 15,
      restored_from: 11,
      status: 'draft',
      pdf_version_id: null,
    })),
    downloadVersion: vi.fn(async () => undefined),
    deleteVersion: vi.fn(async () => ({ pending: false })),
    previewTicket: vi.fn(async () => ({
      ticket: 'tk-1',
      content_url: '/files/34/content?ticket=tk-1',
      expires_in: 300,
      file_type: 'pdf',
      conversion_status: 'done',
      pending: false,
      message: null,
    })),
    fetchFileContent: vi.fn(async () => new Blob(['x'])),
    previewMaterialPdf: vi.fn(async () => new Blob(['%PDF-1.7'])),
    downloadMaterialFile: vi.fn(async () => undefined),
    replaceMaterialFile: vi.fn(async () => ({
      entry_id: 701,
      attachment_id: 9100,
      file_name: '新正文.pdf',
      file_size: 9,
      revision_no: 3,
    })),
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
  }
})

vi.mock('@/api/archiveEntries', () => ({
  ensureArchiveEntries: mocks.ensure,
  listArchiveEntries: mocks.listEntries,
  getArchiveEntry: mocks.getEntry,
  downloadArchiveVersion: mocks.downloadVersion,
  listEntryRevisions: mocks.listRowRevisions,
  restoreEntryRevision: mocks.restoreRowRevision,
  // Phase 154/155：文件材料正文的读写（一份材料 = 一个文件；预览走 PDF）
  previewMaterialPdf: mocks.previewMaterialPdf,
  downloadMaterialFile: mocks.downloadMaterialFile,
  replaceMaterialFile: mocks.replaceMaterialFile,
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  deleteArchiveVersion: mocks.deleteVersion,
}))

vi.mock('@/api/files', () => ({
  createVersionPreviewTicket: mocks.previewTicket,
  retryConversion: vi.fn(async () => undefined),
  fetchFileContent: mocks.fetchFileContent,
}))

vi.mock('@/api/forms', () => ({
  // Phase 154 / Phase 156：归档件的即时渲染链仍在（材料预览取 Blob / 下载）
  fetchFormPdfBlob: vi.fn(async () => new Blob(['%PDF-1.7'], { type: 'application/pdf' })),
  downloadFormPdfRendered: vi.fn(async () => undefined),
}))

/** Phase 156：预览统一走 `usePdfPreview()`（本 spec 只关心「有没有开弹窗」）。 */
vi.mock('@/composables/usePdfPreview', () => ({
  usePdfPreview: () => mocks.pdfPreview,
}))

vi.mock('@/api/maintenance', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/maintenance')>()
  return { ...actual, listProjectMembers: vi.fn(async () => []), ensureArchiveForItem: vi.fn() }
})

import ArchiveEntryContent from '@/components/ArchiveEntryContent.vue'

const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /><slot name="footer" /></div>' },
}

let pinia: ReturnType<typeof createPinia>

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveEntryContent, {
    props: {
      archiveId: 151,
      archiveType: 'PROJECT',
      archiveStatus: 'draft',
      hasForm: true,
      versions: mocks.versions,
      ...props,
    },
    global: { plugins: [ElementPlus, pinia], stubs: STUBS },
  })
}

type Wrapper = ReturnType<typeof factory>

/**
 * Phase 108：材料表**取消展开行** —— 附件 / 归档文件两块改由操作列 / 列按钮打开的
 * **弹窗**承载，历史块删除（由「历史记录」页签承载）。
 *
 * ⚠️ Phase 197：「文件版本」列与弹窗已整体下线，本函数只保留为**反向守卫**。
 */
function versionColumnButton(wrapper: Wrapper) {
  return wrapper.findAll('.material-table button').find((b) => /^v\d+/.test(b.text()))
}

/** 读源码（源码审查用；Windows 下去掉 URL 前导斜杠）。 */
function sourceOf(rel: string): string {
  return readFileSync(decodeURIComponent(new URL(rel, import.meta.url).pathname).replace(/^\/+/, ''), 'utf-8')
}

/** 去掉注释再断言（组件 JSDoc 会文档化旧符号，裸断言会误红）。 */
function codeOf(rel: string): string {
  return sourceOf(rel)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

/** 让 `ensureArchiveEntries` 返回指定材料集（组件首屏读的是它）。 */
function factoryWithEntries(rows: unknown[], props: Record<string, unknown> = {}) {
  mocks.ensure.mockResolvedValueOnce({
    archive_id: 151,
    created: false,
    entry_id: 701,
    form_instance_id: 187,
    revision_no: 2,
    entries: rows,
    capabilities: { can_add_entry: true, can_ensure: true },
  } as never)
  return factory(props)
}

function buttonTexts(wrapper: Wrapper): string[] {
  return wrapper.findAll('button').map((b) => b.text())
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      (value as { mockClear: () => void }).mockClear()
    }
  })
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
})

describe('Phase 154：页签矩阵收敛为一套（附件页签退役）', () => {
  const FOUR = ['overview', 'content', 'history', 'timeline']

  it('有表 / 无表都是 4 个页签，且都没有「附件」页签', () => {
    expect(resolveArchiveTabKeys('PROJECT', { hasForm: false })).toEqual(FOUR)
    expect(resolveArchiveTabKeys('PROJECT', { hasForm: true })).toEqual(FOUR)
    expect(resolveArchiveTabKeys('MAINTENANCE', { hasForm: true })).not.toContain('attachments')
    expect(resolveArchiveTabKeys(undefined)).toEqual(FOUR)
  })

  it('默认页签判据不变：无表落「材料清单」，项目档案落「概览」', () => {
    expect(resolveDefaultTab('PROJECT', { hasForm: false })).toBe('content')
    expect(resolveDefaultTab('MAINTENANCE', { hasForm: false })).toBe('content')
    expect(resolveDefaultTab('PROJECT', { hasForm: true })).toBe('overview')
  })
})

describe('Phase 108 §三（推翻 Phase 106 §三.2）：平表 + 弹窗，无展开行', () => {
  it('DOM 里**没有**展开图标 / 展开区，材料表零嵌套（全组件 `.el-table` 总数 1）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.find('.el-table__expand-icon').exists()).toBe(false)
    expect(wrapper.find('.entry-expand').exists()).toBe(false)
    // 全组件只有材料表这一张 el-table（两个弹窗关闭时不渲染 → 零嵌套）
    expect(wrapper.findAll('.el-table').length).toBe(1)
    expect(wrapper.find('.material-table').findAll('.el-table').length).toBe(0)
  })

  it('**不**按行懒加载历史（打开详情零额外请求；附件已无行级请求可发）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listRowRevisions).not.toHaveBeenCalled()
    expect(wrapper.find('.expand-attach-table').exists()).toBe(false)
    expect(wrapper.find('.expand-history-table').exists()).toBe(false)
  })

  it('**没有**「附件」按钮 / 材料附件弹窗（Phase 154：附件挂载下线）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(buttonTexts(wrapper)).not.toContain('附件')
    expect(wrapper.find('.attach-dialog-body').exists()).toBe(false)
  })

  it('历史块行内删除 —— 本组件不再拉 `.../revisions`（由「历史记录」页签承载）', async () => {
    const wrapper = factory()
    await flushPromises()
    // Phase 197：连「文件版本」弹窗都已下线 → 本组件再无任何行级懒加载入口
    expect(wrapper.find('.version-dialog-body').exists()).toBe(false)
    expect(mocks.listRowRevisions).not.toHaveBeenCalled()
  })

  it('Phase 197：「文件版本」列与版本对比弹窗整体下线（能力在「历史记录」页签）', async () => {
    const wrapper = factory({
      versions: [
        mocks.versions[0],
        { ...mocks.versions[0], id: 33, version_no: 1, is_current: false },
      ],
    })
    await flushPromises()
    // 操作列从来没有「版本对比」（Phase 106 §三.3）
    expect(buttonTexts(wrapper)).not.toContain('版本对比')
    // 列按钮也没了：找不到 `v2（共 2 个版本）`
    expect(versionColumnButton(wrapper)).toBeUndefined()
    expect(wrapper.find('.version-dialog-body').exists()).toBe(false)
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.versionDialogVisible).toBeUndefined()
    expect(vm.compareVisible).toBeUndefined()
  })
})

describe('Phase 154 §3：文件材料的正文只有一条读写路径（替换 / 上传文件）', () => {
  /** 文件材料（`form_id IS NULL`）+ 一条在线表格材料。 */
  const fileEntry = {
    ...mocks.entries[0],
    entry_id: 702,
    title: '立项申报书.docx',
    form_id: null,
    form_instance_id: null,
    attachment_count: 1,
    can_edit: true,
  }
  const formEntry = mocks.entries[0]

  it('在线表格材料**没有**文件入口（内容在填报页）', async () => {
    const wrapper = factory()
    await flushPromises()
    const texts = buttonTexts(wrapper)
    expect(texts).not.toContain('替换')
    expect(texts).not.toContain('上传文件')
  })

  it('已有文件的文件材料不再有「替换」/`⋯` 重新上传入口', async () => {
    const wrapper = factoryWithEntries([fileEntry])
    await flushPromises()
    expect(buttonTexts(wrapper)).not.toContain('替换')
    expect(buttonTexts(wrapper)).not.toContain('⋯')
    expect(wrapper.text()).not.toContain('重新上传文件')
  })

  it('空文件材料的首份上传仍走 `replaceMaterialFile`', async () => {
    const empty = { ...fileEntry, attachment_count: 0 }
    const wrapper = factoryWithEntries([empty])
    await flushPromises()
    expect(buttonTexts(wrapper)).toContain('上传文件')

    const vm = wrapper.vm as unknown as {
      onReplaceFile: (row: unknown, file: File) => Promise<void>
    }
    const file = new File(['x'], 'a.pdf', { type: 'application/pdf' })
    await vm.onReplaceFile(empty, file)
    await flushPromises()
    expect(mocks.replaceMaterialFile).toHaveBeenCalledWith(702, file)
    expect(mocks.listEntries).toHaveBeenCalled()
  })

  it('任何行都不再有「附件」按钮 / 附件接口调用', async () => {
    const wrapper = factoryWithEntries([formEntry, fileEntry])
    await flushPromises()
    expect(buttonTexts(wrapper)).not.toContain('附件')
    const raw = codeOf('./components/ArchiveEntryContent.vue')
    for (const banned of [
      'listEntryAttachments',
      'uploadEntryAttachment',
      'deleteArchiveAttachment',
      'can_manage_attachments',
    ]) {
      expect(raw).not.toContain(banned)
    }
  })
})

describe('Phase 108 §六.4/§六.5：行内「历史」块删除，「历史记录」页签承接（回退缺口钉住）', () => {
  it('① 材料面板不再拉 / 不再回退 revisions（`listEntryRevisions` / `restoreEntryRevision` 全清）', () => {
    const raw = sourceOf('./components/ArchiveEntryContent.vue')
    expect(raw).not.toContain('listEntryRevisions')
    expect(raw).not.toContain('restoreEntryRevision')
  })

  it('② 行内历史的折叠常量与样式块一并删除（`visibleRevisions` / `ROW_HISTORY_LIMIT` / `.expand-history-table`）', () => {
    const raw = sourceOf('./components/ArchiveEntryContent.vue')
    expect(raw).not.toContain('visibleRevisions')
    expect(raw).not.toContain('ROW_HISTORY_LIMIT')
    expect(raw).not.toContain('.expand-history-table')
  })

  it('③ 「历史记录」页签仍是**唯一**的回退入口（`restoreEntryRevision` 在其源码里）', () => {
    const raw = sourceOf('./components/ArchiveHistoryTab.vue')
    expect(raw).toContain('restoreEntryRevision')
  })

  it('④ 「历史记录」页签保留管理端 / 教师端的 `management` 分流口径', () => {
    const raw = sourceOf('./components/ArchiveHistoryTab.vue')
    expect(raw).toContain('management')
  })
})

describe('Phase 154：读模型契约（一份材料 = 一个文件）', () => {
  it('`ArchiveEntryAttachment` 行模型已随附件下线删除', () => {
    const raw = readFileSync(
      decodeURIComponent(new URL('./api/archiveEntries.ts', import.meta.url).pathname).replace(/^\/+/, ''),
      'utf-8',
    )
    // ⚠️ 只钉**行模型**；ArchiveEntryAttachmentSnapshot（revision 的历史快照）仍在 ——
    // 历史 manifest 不回写，旧历史要能追溯。
    expect(raw).not.toContain('export interface ArchiveEntryAttachment {')
    expect(raw).not.toContain('legacy?: boolean')
    // 单文件通道：预览（Phase 155 起走 `material-preview` 返回 PDF）/ 下载 / 替换
    expect(raw).toContain('export async function fetchMaterialFile')
    expect(raw).toContain('export async function previewMaterialPdf')
    expect(raw).toContain('export async function downloadMaterialFile')
    expect(raw).toContain('export async function replaceMaterialFile')
    // Phase 155 反向守卫：不再有「拿原件 window.open」的预览（Office 只会被下载）
    expect(raw).not.toContain('export async function previewMaterialFile')
    expect(raw).not.toContain('window.open')
  })

  it('Phase 197：「文件版本」弹窗也已下线（附件弹窗容器类同样不复存在）', () => {
    const raw = sourceOf('./components/ArchiveEntryContent.vue')
    // 迁移链：归档文件页签 →（Phase 105 §三）材料清单列 + 弹窗 →（Phase 197）历史记录页签。
    // 本组件两个容器类都不许留（能力已整体交棒）。
    expect(raw).not.toContain('version-dialog-body')
    expect(raw).not.toContain('attach-dialog-body')
    expect(raw).not.toContain('.expand-block {')
    expect(raw).not.toContain('expand-attach-table')
    expect(raw).not.toContain('expand-version-table')
    expect(raw).not.toContain('expand-history-table')
  })
})
