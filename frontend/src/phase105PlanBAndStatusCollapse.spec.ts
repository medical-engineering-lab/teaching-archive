/**
 * Phase 105：**项目档案「方案 B」**（归档文件页签退役）+ 材料状态收口 —— 前端契约。
 *
 * 口径见 `docs/phase105-archive-planB-and-status-collapse.md`：
 *
 * - §三：归档文件 / PDF / 文件版本能力并入**材料清单**（原在展开行）——
 *   **Phase 108 取消展开行**后改由「文件版本」列 + 「文件版本」弹窗承载
 *   （弹窗内给出版本对比 / 转换失败重试 / 删除档位）；
 *   ⚠️ **Phase 197 起该列与弹窗整体下线**，能力迁往「历史记录」页签的材料组
 *   （逐版本下载进对比弹窗 A/B 两侧；删除 + 转换重试进「管理文件版本」）
 *   → 本文件对应用例改为**防复活**，行为级覆盖见 `phase197HistoryFileVersionCompare.spec.ts`；
 *   有表材料按 `form_instance_id` 关联文件版本，无表材料按 `entry_pdf_version_id`
 *   （**不再**按 `pdf_version_id` 回落整档当前版本 —— Phase 192 修的串档 bug）；
 * - §三：归档后「申请修改」入口由页签迁到材料清单头部 —— ⚠️ **该入口已在 Phase 83 下线**，
 *   `phase91b` 明确「不补」；`canRequestAmend` / `request-amend` 仅作调用方兼容保留，
 *   模板**不渲染**按钮（本文件对应用例为**存量红**，见 §三 用例）；
 * - §三：**文件版本删除档位**（`deleteMode`）随能力搬进弹窗，`deny` 不渲染；
 *   Phase 197 起该 prop 只存在于 `ArchiveHistoryTab`；
 * - §四.5/§四.6：**负责人不显示「未确认」**、**已归档后不显示「未确认」**；
 * - §七.6：旧档案级历史**只读**（回退 / 删除入口下线）——源码审查钉住。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => {
  const entries = [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'P-151',
      year: 2026,
      term: 0,
      title: '教学活动记录表',
      entry_no: null,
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
      member_status: 'pending',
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
      attachment_count: 1,
    },
  ]
  /** 该材料的两个文件版本（`form_instance_id=187` → 有表材料按实例关联）。 */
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
    {
      id: 33,
      archive_id: 151,
      version_no: 1,
      file_name: '教学活动记录表.pdf',
      file_size: 90,
      file_type: 'pdf',
      md5: 'b',
      uploader_id: 9,
      uploader_name: '张三',
      file_id: 2,
      conversion_status: 'done',
      conversion_error: null,
      pdf_file_id: null,
      is_current: false,
      remark: null,
      created_at: '2026-10-05 10:00',
      form_instance_id: 187,
    },
  ]
  return {
    entries,
    versions,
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
      archive: { id: 151, status: 'archived' },
    })),
    submit: vi.fn(async () => ({})),
    reopen: vi.fn(async () => ({})),
    cancel: vi.fn(async () => ({})),
    addEntry: vi.fn(async () => ({ entry_id: 703 })),
    updateInfo: vi.fn(async () => ({})),
    deleteEntry: vi.fn(async () => ({ entry_id: 701 })),
    uploadEntry: vi.fn(async () => ({ entry_id: 704 })),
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
    // Phase 106 §三.2：展开行四块的懒加载（附件 / 历史）
    listRowAttachments: vi.fn(async () => []),
    listRowRevisions: vi.fn(async () => []),
    uploadRowAttachment: vi.fn(async () => ({ attachment_id: 1 })),
    deleteRowAttachment: vi.fn(async () => ({ revision_no: 1 })),
    restoreRowRevision: vi.fn(async () => ({ revision_no: 1 })),
  }
})

vi.mock('@/api/archiveEntries', () => ({
  ensureArchiveEntries: mocks.ensure,
  listArchiveEntries: mocks.listEntries,
  getArchiveEntry: mocks.getEntry,
  addArchiveEntry: mocks.addEntry,
  updateArchiveEntryInfo: mocks.updateInfo,
  deleteArchiveEntry: mocks.deleteEntry,
  uploadArchiveEntry: mocks.uploadEntry,
  submitArchiveEntry: mocks.submit,
  reopenArchiveEntry: mocks.reopen,
  cancelArchiveEntry: mocks.cancel,
  downloadArchiveVersion: mocks.downloadVersion,
  listEntryAttachments: mocks.listRowAttachments,
  listEntryRevisions: mocks.listRowRevisions,
  uploadEntryAttachment: mocks.uploadRowAttachment,
  deleteArchiveAttachment: mocks.deleteRowAttachment,
  restoreEntryRevision: mocks.restoreRowRevision,
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  deleteArchiveVersion: mocks.deleteVersion,
}))

vi.mock('@/api/files', () => ({
  createVersionPreviewTicket: mocks.previewTicket,
  retryConversion: vi.fn(async () => undefined),
  fetchFileContent: vi.fn(async () => new Blob(['x'])),
}))

vi.mock('@/api/forms', () => ({
  previewFormAttachmentPdf: vi.fn(async () => new Blob(['x'])),
  downloadFormAttachmentById: vi.fn(async () => undefined),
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
      hasForm: true,
      ...props,
    },
    global: { plugins: [ElementPlus, pinia], stubs: STUBS },
  })
}

type Wrapper = ReturnType<typeof factory>

/**
 * Phase 108 → **Phase 197**：「文件版本」列已整体下线，本函数只保留为**反向守卫**
 * （必须返回 `undefined`；曾形如 `v2（共 2 个版本）`）。
 */
function versionColumnButton(wrapper: Wrapper) {
  return wrapper.findAll('.material-table button').find((b) => /^v\d+/.test(b.text()))
}

function buttonTexts(wrapper: Wrapper): string[] {
  return wrapper.findAll('button').map((b) => b.text())
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      ;(value as { mockClear: () => void }).mockClear()
    }
  })
  mocks.ensure.mockImplementation(async () => ({
    archive_id: 151,
    created: false,
    entry_id: 701,
    form_instance_id: 187,
    revision_no: 2,
    entries: mocks.entries,
    capabilities: { can_add_entry: true, can_ensure: true },
  }))
  mocks.getEntry.mockImplementation(async (id: number) => ({
    ...mocks.entries.find((e) => e.entry_id === id),
    archive: { id: 151, status: 'archived' },
  }))
  // 删除版本 / 删除材料等写操作都要过二次确认 → 统一 mock 成「确认」
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
})

/**
 * Phase 105 §三 把「归档文件」页签的能力并入材料清单；**Phase 197 又把它整体迁到
 * 「历史记录」页签的材料组**（`ArchiveEntryContent` 的「文件版本」列 / 弹窗 / 版本对比全部下线，
 * 逐版本下载进对比弹窗 A/B 两侧，删除 + 转换重试进材料组「管理文件版本」）。
 *
 * 行为级覆盖见 `phase197HistoryFileVersionCompare.spec.ts`；本组只做**防复活**（源码 / DOM 双向）。
 */
describe('Phase 105 §三：归档文件能力并入材料清单（Phase 197 起迁往「历史记录」）', () => {
  it('材料清单**不再**有「文件版本」列：找不到 `v2（共 N 个版本）` 按钮，也没有弹窗容器', async () => {
    const wrapper = factory()
    await flushPromises()
    // Phase 108：文件版本曾从展开行搬进「文件版本」列；Phase 197 起该列不存在
    expect(versionColumnButton(wrapper)).toBeUndefined()
    expect(wrapper.find('.version-dialog-body').exists()).toBe(false)
    // 表头不再出现「文件版本」（只有「内容版本」这条并存的链）
    expect(wrapper.find('.material-table').text()).not.toContain('文件版本')
  })

  it('文件版本的四个能力整块交棒：本组件不再声明任何相关状态 / 方法', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as Record<string, unknown>
    for (const gone of [
      'versionsOf',
      'versionSummary',
      'versionDialogVisible',
      'openVersionDialog',
      'onDownloadDialogVersion',
      'onDeleteVersion',
      'onRetryConversion',
      'isCurrentVersion',
      'canDeleteVersions',
      'compareVisible',
      'openCompare',
    ]) {
      expect(vm[gone], `ArchiveEntryContent 不应再有 ${gone}`).toBeUndefined()
    }
    // 操作列也不再出现「版本对比」（Phase 106 §三.3 曾从操作列搬进弹窗，Phase 197 整体下线）
    expect(buttonTexts(wrapper)).not.toContain('版本对比')
  })
})

describe('Phase 105 §三：申请修改 / 文件版本删除（原归档文件页签能力）', () => {
  it('⚠️ 2026-10-13：`canRequestAmend` → 「申请修改」入口**已下线**（Phase 83 下线 / phase91b 不补）', async () => {
    const wrapper = factory({ canRequestAmend: true })
    await flushPromises()
    // 本文件头注早已写明：「该入口已在 Phase 83 下线…模板**不渲染**按钮（本用例为存量红）」。
    // 本次按「spec 追上实现」把它改成断言**已下线**。
    expect(wrapper.findAll('button').some((b) => b.text() === '申请修改')).toBe(false)
    expect(wrapper.emitted('request-amend')).toBeFalsy()
  })

  /**
   * 文件版本删除的三个档位用例（deny / review / direct + 调 `deleteArchiveVersion`）
   * 曾随能力迁往「历史记录」（`phase197HistoryFileVersionCompare.spec.ts`），
   * **Phase 201 起该能力整体下线**（历史记录只比内容版本，`phase201` 那套 spec 接手）。
   * 这里只钉住「材料清单**不再**有这条路径」，避免两套入口并存后档位判定漂移。
   */
  it('文件版本删除路径已不在材料清单：`deleteMode` prop 与删除入口一并退役', () => {
    const raw = readFileSync(
      decodeURIComponent(new URL('./components/ArchiveEntryContent.vue', import.meta.url).pathname).replace(
        /^\/+/,
        '',
      ),
      'utf-8',
    )
    expect(raw).not.toContain("deleteMode?: 'direct' | 'review' | 'deny'")
    expect(raw).not.toContain('canDeleteVersions')
    expect(raw).not.toContain('.version-dialog-body')
    expect(raw).not.toContain('deleteArchiveVersion')
  })
})

describe('Phase 105 §四.5/§四.6：协作状态展示口径', () => {
  it('负责人（member_role=OWNER）的「未确认」**不渲染**（负责人不需对自己确认）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.find('.member-cell').exists()).toBe(false)
  })

  it('协作人（CONTRIBUTOR）+ 未确认 → 照常渲染「未确认」', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          archive_id: 151,
          created: false,
          entry_id: 701,
          form_instance_id: 187,
          revision_no: 2,
          entries: [
            { ...mocks.entries[0], member_role: 'CONTRIBUTOR', member_status: 'pending' },
          ],
          capabilities: { can_add_entry: true, can_ensure: true },
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const cell = wrapper.find('.member-cell')
    expect(cell.exists()).toBe(true)
    expect(cell.text()).toContain('未确认')
  })

  it('**档案已归档 / 已作废后**不再显示「未确认」（确认阶段已过）', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          archive_id: 151,
          created: false,
          entry_id: 701,
          form_instance_id: 187,
          revision_no: 2,
          entries: [
            { ...mocks.entries[0], member_role: 'CONTRIBUTOR', member_status: 'pending' },
          ],
          capabilities: { can_add_entry: true, can_ensure: true },
        }) as never,
    )
    const wrapper = factory({ archiveStatus: 'archived' })
    await flushPromises()
    expect(wrapper.find('.member-cell').exists()).toBe(false)
  })
})

describe('Phase 105 §七.6：档案级历史（⚠️ 2026-10-13 推翻：只读 → 可回退 / 删除）', () => {
  it('`ArchiveHistoryTab` 的档案级历史**现有**「回退 / 删除」入口（Phase 108 §6.3 整档提交与回退记录）', async () => {
    const { readFileSync } = await import('node:fs')
    const fileUrl = new URL('./components/ArchiveHistoryTab.vue', import.meta.url)
    const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
    const raw = readFileSync(filePath, 'utf-8')
    // 区块已改名 + 可回退 / 删除（本用例原为「只读，不参与新流程」的 not.toContain 反向钉法）
    expect(raw).toContain('整档提交与回退记录')
    expect(raw).toContain('restoreArchiveRevision')
    expect(raw).toContain('deleteArchiveRevision')
  })
})
