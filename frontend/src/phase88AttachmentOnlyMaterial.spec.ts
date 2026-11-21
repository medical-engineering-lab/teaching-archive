/**
 * Phase 88：仅附件档案也走「材料 + 详情页」（上传即建材料）—— 前端契约。
 *
 * 口径见 `docs/phase88-material-instance-link.md`：
 *
 * - §2.1 附件页签「上传附件」在**仅附件档案**下**仍可用**，且走**上传即建材料**
 *   （`POST /archives/{id}/entries/upload` → `uploadArchiveEntry`），上传后材料清单出现新材料；
 * - §2.4 曾按 `has_form` 分叉顶部主按钮文案（`false` → 「上传文件」/ `true` → 「+ 新增材料」），
 *   经 Phase 121 / Phase 130 §B1 反复调整后，**Phase 240** 由用户裁决把该入口整体下线
 *   （与行内「上传文件」重复）—— 本节改为反向守卫，`hasForm` 已不是组件消费的输入。
 *
 * Phase 90 §2.3（`docs/phase90-archive-delete-list-parity-review-diff.md`）：
 * **有表项目档案**的上传入口改到附件页签的「**成员区块**」（成员维度通道），
 * 不再是「页头档案级上传块」—— 故本文件里该条的断言随之更新。
 *
 * ⚠️ 挂载本组件前必须装 Pinia（历史上组件内部 `useAuthStore()`，Phase 240 已不再调用）。
 */
import { existsSync, readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => {
  const entries = [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'P-151',
      year: 2026,
      term: 0,
      title: '成绩单.pdf',
      entry_no: null,
      status: 'draft',
      raw_status: 'draft',
      user_id: 9,
      user_name: '张三',
      form_id: null,
      form_instance_id: null,
      deadline: null,
      remark: null,
      revision_count: 1,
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
      readonly_reason: null,
      can_edit: false,
      can_rename: false,
      can_submit: true,
      can_finalize: false,
      can_cancel: false,
      can_reopen: false,
      can_restore: false,
      can_manage_attachments: false,
      can_delete: true,
      attachment_count: 1,
    },
  ]
  const ensureResult = () => ({
    archive_id: 151,
    created: false,
    entry_id: null,
    form_instance_id: null,
    revision_no: null,
    entries,
    capabilities: { can_add_entry: true, can_ensure: false },
  })
  return {
    entries,
    ensureResult,
    ensure: vi.fn(async () => ensureResult()),
    listEntries: vi.fn(async () => entries),
    getEntry: vi.fn(async () => ({ ...entries[0], archive: { id: 151 } })),
    addEntry: vi.fn(async () => ({ entry_id: 703 })),
    updateInfo: vi.fn(async () => ({ entry_id: 701 })),
    deleteEntry: vi.fn(async () => ({ deleted_revisions: 0, deleted_attachments: 0 })),
    downloadVersion: vi.fn(async () => undefined),
    /** Phase 88 §2.1：上传即建材料。 */
    uploadEntry: vi.fn(async () => ({
      entry_id: 901,
      archive_id: 151,
      title: '新上传.pdf',
      attachment_id: 5001,
      file_name: '新上传.pdf',
      file_size: 5,
    })),
    uploadAttachment: vi.fn(async () => ({ attachment_id: 5002 })),
    deleteAttachment: vi.fn(async () => ({ revision_no: 2 })),
    listArchiveAttachments: vi.fn(async () => []),
    listArchiveEntryAttachments: vi.fn(async () => []),
    downloadFormAttachment: vi.fn(async () => undefined),
    previewFormAttachmentPdf: vi.fn(async () => new Blob()),
    previewTicket: vi.fn(async () => ({ pending: false, content_url: '', file_type: 'pdf' })),
    getInstance: vi.fn(async () => ({ id: 187, fields: [] })),
    // Phase 90 §2.3：项目档案（有表）成员维度通道
    // ⚠️ 显式标注返回类型：否则空数组字面量被推断成 `never[]`，`mockResolvedValueOnce` 拒绝对象
    listProjectMembers: vi.fn(async (): Promise<unknown[]> => []),
    listProjectAttachments: vi.fn(async (): Promise<{ items: unknown[] }> => ({ items: [] })),
    uploadProjectAttachment: vi.fn(async () => ({ attachment_id: 1 })),
    deleteProjectAttachment: vi.fn(async () => ({ deleted: true })),
  }
})

vi.mock('@/api/archiveEntries', () => ({
  addArchiveEntry: mocks.addEntry,
  deleteArchiveAttachment: mocks.deleteAttachment,
  deleteArchiveEntry: mocks.deleteEntry,
  downloadArchiveVersion: mocks.downloadVersion,
  ensureArchiveEntries: mocks.ensure,
  getArchiveEntry: mocks.getEntry,
  getEntryRevision: vi.fn(),
  listArchiveEntries: mocks.listEntries,
  // Phase 106 §三.2：展开行「附件 / 历史」两块懒加载既有端点
  listEntryAttachments: vi.fn(async () => []),
  listEntryRevisions: vi.fn(),
  restoreEntryRevision: vi.fn(),
  updateArchiveEntryInfo: mocks.updateInfo,
  uploadArchiveEntry: mocks.uploadEntry,
  uploadEntryAttachment: mocks.uploadAttachment,
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  listArchiveAttachments: mocks.listArchiveAttachments,
  listArchiveEntryAttachments: mocks.listArchiveEntryAttachments,
}))

vi.mock('@/api/forms', () => ({
  downloadFormAttachment: mocks.downloadFormAttachment,
  getFormInstance: mocks.getInstance,
  previewFormAttachmentPdf: mocks.previewFormAttachmentPdf,
}))

vi.mock('@/api/files', () => ({
  createVersionPreviewTicket: mocks.previewTicket,
  fetchFileContent: vi.fn(async () => new Blob(['x'])),
}))

vi.mock('@/api/forms', () => ({
  previewFormAttachmentPdf: vi.fn(async () => new Blob(['x'])),
  downloadFormAttachmentById: vi.fn(async () => undefined),
}))

// Phase 90 §2.3：附件页签会拉项目成员 / 成员附件（只覆盖 4 个函数，其余保持真实实现）
vi.mock('@/api/maintenance', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/maintenance')>()
  return {
    ...actual,
    listProjectMembers: mocks.listProjectMembers,
    listProjectAttachments: mocks.listProjectAttachments,
    uploadProjectAttachment: mocks.uploadProjectAttachment,
    deleteProjectAttachment: mocks.deleteProjectAttachment,
  }
})

import ArchiveEntryContent from '@/components/ArchiveEntryContent.vue'

const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /><slot name="footer" /></div>' },
}

/**
 * `ArchiveEntryContent.vue` 源码：用于**反向钉**「`+ 新增材料 ▾` 相关符号不得回归」
 * （下拉项在弹层里懒渲染、已删除的符号也挂载不出来，只能靠源码断言）。
 */
const ENTRY_CONTENT_SRC = (() => {
  const fileUrl = new URL('./components/ArchiveEntryContent.vue', import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
})()

let pinia: ReturnType<typeof createPinia>

function contentFactory(props: Record<string, unknown> = {}) {
  return mount(ArchiveEntryContent, {
    props: { archiveId: 151, ...props },
    global: { plugins: [ElementPlus, pinia], stubs: STUBS },
  })
}

/** 取全部按钮文案。 */
function buttonTexts(wrapper: {
  findAll: (selector: string) => Array<{ text: () => string }>
}): string[] {
  return wrapper.findAll('button').map((btn) => btn.text())
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      ;(value as { mockClear: () => void }).mockClear()
    }
  })
})

/**
 * Phase 88 §2.4 → Phase 121 → Phase 130 §B1 一直在调「材料清单头部的建材料入口怎么摆」；
 * **Phase 240** 用户裁决 `+ 新增材料 ▾` 与行内「上传文件」**重复** → 入口整体下线。
 *
 * ⚠️ 本 describe 的旧断言（两种档案形态下都看得到「+ 新增材料」下拉、`onUploadMaterial`
 * 直调上传）是**被本批有意推翻的**旧行为 —— 属【用例过时】，已同步为新口径（不是删断言）。
 */
describe('Phase 240：「+ 新增材料 ▾」入口整体下线（推翻 Phase 130 §B1）', () => {
  it('⑫a **仅附件档案**（hasForm=false）→ 不再有「+ 新增材料」', async () => {
    const wrapper = contentFactory({ hasForm: false })
    await flushPromises()
    expect(buttonTexts(wrapper).some((text) => text.includes('新增材料'))).toBe(false)
  })

  it('⑫b **有表档案**（hasForm=true）→ 同样没有（入口不再按档案形态分叉）', async () => {
    const wrapper = contentFactory({ hasForm: true })
    await flushPromises()
    expect(buttonTexts(wrapper).some((text) => text.includes('新增材料'))).toBe(false)
  })

  it('⑫b′ **未传 hasForm** → 也没有（Boolean prop 缺省陷阱已无关：组件不再读 hasForm）', async () => {
    const wrapper = contentFactory()
    await flushPromises()
    expect(buttonTexts(wrapper).some((text) => text.includes('新增材料'))).toBe(false)
    expect(ENTRY_CONTENT_SRC).not.toContain('attachmentOnly')
  })

  it('上传能力没被删 —— 收敛到行内「上传文件」（原地挂正文，不新建材料）', () => {
    // ⚠️ 断言只看**代码形态**（函数声明 / 调用），历史注释里会提到被删的符号
    expect(ENTRY_CONTENT_SRC).not.toContain('async function onUploadMaterial(')
    expect(ENTRY_CONTENT_SRC).not.toContain('uploadArchiveEntry(')
    expect(ENTRY_CONTENT_SRC).toContain('triggerReplaceFile')
    expect(ENTRY_CONTENT_SRC).toContain('replaceMaterialFile(')
  })
})

/**
 * Phase 154 第 2 批：**附件页签整体退役** —— 附件概念从前端与旧接口彻底下线。
 *
 * 原「附件页签只读（无上传 / 无删除 / 成员区块）」的四条用例随组件删除而失效，
 * 这里改为钉住「组件与旧接口都不在了」，防止有人把它加回来。
 */
describe('Phase 154：附件页签已下线', () => {
  it('`ArchiveAttachmentsTab.vue` 已删除，抽屉也不再挂载附件页签', () => {
    const tabUrl = new URL('./components/ArchiveAttachmentsTab.vue', import.meta.url)
    expect(existsSync(decodeURIComponent(tabUrl.pathname).replace(/^\/+/, ''))).toBe(false)

    const drawerUrl = new URL('./components/ArchiveDetailDrawer.vue', import.meta.url)
    const drawer = readFileSync(decodeURIComponent(drawerUrl.pathname).replace(/^\/+/, ''), 'utf-8')
    expect(drawer).not.toContain('ArchiveAttachmentsTab')
    // 抽屉只剩四个页签：概览 / 材料清单 / 历史记录 / 流转记录
    expect(drawer).not.toContain("'attachments'")
  })

  it('前端 API 层不再有附件函数（是删除，不是禁用）', () => {
    const apiUrl = new URL('./api/archiveEntries.ts', import.meta.url)
    const api = readFileSync(decodeURIComponent(apiUrl.pathname).replace(/^\/+/, ''), 'utf-8')
    for (const name of [
      'listEntryAttachments',
      'uploadEntryAttachment',
      'deleteArchiveAttachment',
      'downloadEntryAttachments',
    ]) {
      expect(api).not.toContain(`export async function ${name}`)
    }
    // 文件材料的单文件正文通道仍在（一份材料 = 一个文件）
    expect(api).toContain('export async function replaceMaterialFile')
    expect(api).toContain('export async function downloadMaterialFile')
  })
})
