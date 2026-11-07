/**
 * Phase 88：仅附件档案也走「材料 + 详情页」（上传即建材料）—— 前端契约。
 *
 * 口径见 `docs/phase88-material-instance-link.md`：
 *
 * - §2.4 主按钮文案：`has_form = false` → 「**上传文件**」；`true` → 「+ 新增材料」；
 * - §2.1 附件页签「上传附件」在**仅附件档案**下**仍可用**，且走**上传即建材料**
 *   （`POST /archives/{id}/entries/upload` → `uploadArchiveEntry`），上传后材料清单出现新材料；
 * - ⚠️ **未传 `hasForm`** 必须与「明确 `false`」区分（Vue 的 Boolean prop「缺省即 false」陷阱）——
 *   未传能力的调用方不能莫名看到「上传文件 / 上传附件」。
 *
 * Phase 90 §2.3（`docs/phase90-archive-delete-list-parity-review-diff.md`）：
 * **有表项目档案**的上传入口改到附件页签的「**成员区块**」（成员维度通道），
 * 不再是「页头档案级上传块」—— 故本文件里该条的断言随之更新。
 *
 * ⚠️ `ArchiveAttachmentsTab` 会 `useAuthStore()` → 挂载前必须装 Pinia。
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
 * `ArchiveEntryContent.vue` 源码（Phase 130 §B1）：两个建材料入口**合并**成一个
 * `+ 新增材料 ▾` 下拉 —— 下拉菜单项在**弹层里懒渲染**（未展开时不在 DOM），
 * 故「两项都在」用**源码反向钉**（谁再砍掉任一项谁红），而非挂载断言。
 */
const ENTRY_CONTENT_SRC = (() => {
  const fileUrl = new URL('./components/ArchiveEntryContent.vue', import.meta.url)
  const filePath = fileUrl.pathname.replace(/^\/+/, '')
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
 * Phase 121 曾把两个建材料入口**按档案形态分叉**（「上传文件」只在仅附件档案出现）；
 * **Phase 130 §B1（甲）推翻该分叉** —— 两个入口**合并**成一个 `+ 新增材料 ▾` 下拉，
 * 两种档案形态都常驻（“上传文件建材料”是有表档案里也**需要**的入口：
 * 后端 `upload_archive_entry_with_file` 对已归档也放行）。
 *
 * ⚠️ 本 describe 的旧断言（`hasForm=false` → 有「上传文件」无「+ 新增材料」；`hasForm=true` →
 * 无「上传文件」）是**被本批有意推翻的**旧行为 —— 属【用例过时】，已同步为新口径（不是删断言）。
 */
describe('Phase 88 §2.4 / Phase 105 §三/§五 / Phase 121 / Phase 130 §B1：材料清单的两个建材料入口', () => {
  it('⑫a **仅附件档案**（hasForm=false）→ 触发按钮显「+ 新增材料」，且下拉**只**含「上传文件建材料」一项', async () => {
    const wrapper = contentFactory({ hasForm: false })
    await flushPromises()
    const texts = buttonTexts(wrapper)
    // Phase 130 §B1：入口合并成一个下拉触发器 → 按钮文案统一为「+ 新增材料」
    expect(texts.some((text) => text.includes('新增材料'))).toBe(true)
    // 下拉两项显隐靠**源码钉**：无表档案**没有**「新建空白材料（绑表）」（该项 `!attachmentOnly`），
    // 但「上传文件建材料」两项档案**共有**。
    expect(ENTRY_CONTENT_SRC).toContain('<el-dropdown-item v-if="!attachmentOnly" command="form">')
    expect(ENTRY_CONTENT_SRC).toContain('上传文件建材料')
  })

  it('⑫b **有表档案**（hasForm=true）→ 下拉**两项都在**（新建空白材料 + 上传文件建材料）← Phase 130 §B1 恢复', async () => {
    const wrapper = contentFactory({ hasForm: true })
    await flushPromises()
    const texts = buttonTexts(wrapper)
    expect(texts.some((text) => text.includes('新增材料'))).toBe(true)
    // 「有表档案下两种建材料入口都存在」= 用户 C-h 的**反向钉**：谁再砍掉任一项谁红。
    expect(ENTRY_CONTENT_SRC).toContain('<el-dropdown-item v-if="!attachmentOnly" command="form">')
    expect(ENTRY_CONTENT_SRC).toContain('上传文件建材料')
  })

  it('⑫b′ ⚠️ **未传 hasForm** → 按「有表」口径（Boolean prop 缺省陷阱：未传 ≠ false，不许因此只留上传项）', async () => {
    const wrapper = contentFactory()
    await flushPromises()
    const texts = buttonTexts(wrapper)
    expect(texts.some((text) => text.includes('新增材料'))).toBe(true)
    // 未传 hasForm → `attachmentOnly = (undefined === false) = false` → 「新建空白材料（绑表）」该项照常渲染
    expect(ENTRY_CONTENT_SRC).toContain('<el-dropdown-item v-if="!attachmentOnly" command="form">')
  })

  it('hasForm=false 时上传文件 → 走「上传即建材料」并刷新选中新材料', async () => {
    const wrapper = contentFactory({ hasForm: false })
    await flushPromises()
    const file = new File(['hello'], '新上传.pdf', { type: 'application/pdf' })
    const vm = wrapper.vm as unknown as {
      onUploadMaterial: (payload: { raw: File }) => Promise<void>
    }
    await vm.onUploadMaterial({ raw: file })
    await flushPromises()
    // Phase 105 §三：第 4 参 = 代负责人上传的 ownerUserId（非管理员 / 非代传时为 null）
    expect(mocks.uploadEntry).toHaveBeenCalledWith(151, file, null, null)
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
    expect(mocks.getEntry).toHaveBeenCalledWith(901)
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
    expect(existsSync(tabUrl.pathname.replace(/^\/+/, ''))).toBe(false)

    const drawerUrl = new URL('./components/ArchiveDetailDrawer.vue', import.meta.url)
    const drawer = readFileSync(drawerUrl.pathname.replace(/^\/+/, ''), 'utf-8')
    expect(drawer).not.toContain('ArchiveAttachmentsTab')
    // 抽屉只剩四个页签：概览 / 材料清单 / 历史记录 / 流转记录
    expect(drawer).not.toContain("'attachments'")
  })

  it('前端 API 层不再有附件函数（是删除，不是禁用）', () => {
    const apiUrl = new URL('./api/archiveEntries.ts', import.meta.url)
    const api = readFileSync(apiUrl.pathname.replace(/^\/+/, ''), 'utf-8')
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
