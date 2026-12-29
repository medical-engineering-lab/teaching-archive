/**
 * Phase 64/65/66/67/72/73/74/75：维护档案「材料面板」—— 组件契约。
 *
 * 覆盖口径（Phase 75 §2.3 收敛后）：
 * ①一个逻辑档案下多份材料，行点击切换（不跳页；无年度 radio）；
 * ②**没有**任何「提交审核 / 修改申请」入口（维护档案不走审核）；
 * ③**材料摘要区已整块删除**（`.entry-meta` / `.entry-actions` / `.entry-outcome` / `.entry-links`）；
 *   ⚠️ **Phase 108 再取消展开行** —— 材料信息改由**平表列**（内容版本 / 文件版本 / 截止）
 *   与两个弹窗（材料附件 / 文件版本）承载；行内历史块删除，由「历史记录」页签承载；
 * ④操作列**五个**：修改 · 预览 · 下载 · **附件** · 删除，全部按**行内能力位**（`row.can_*`）显隐；
 *   **改名**改由**材料名列点击**承载；**提交**升为**档案级**主操作（§2.2）；
 *   附件改由**「材料附件」弹窗**承载；作废 / 撤销取消本轮下线；
 * ⑤档案变化 / `refreshToken` 变化时重新加载；⑥内容区自己调**幂等** `ensure`；
 * ⑦`ensure` 失败时静默退化为只读列表，绝不让详情页打不开；
 * ⑧上抛 `entry-change`（详情顶部主操作条要用）——Phase 74 删摘要区时**必须保留**。
 *
 * 沿用口径：
 * ⑨（Phase 67/73，§2.3 改名为「修改」）→ 上抛 `edit-content(formInstanceId)`；无 `form_instance_id` 只提示不 emit；
 * ⑩（Phase 73 补丁 → Phase 78 §2.2 → **Phase 129**）「预览」= 看：
 * **存量**（`pdf_version_id` 非空）走**预览票据**内联打开（不落盘）；
 * **有表材料**（`form_instance_id` 非空）走**按当前内容即时渲染**（`GET /pdf/render`，DR-008）——
 * **不再上抛 `view-content`**；**仅附件材料**沿用既有回落（首个附件预览 / 无内容提示）；
 * 「下载」= 存：存量直连 `archive-versions`；有表材料走 `/pdf/download`（即时渲染后落盘）；
 * 仅附件材料仍打包附件；
 * ⑪（Phase 75 §2.2）行内**不再有**「提交 / 作废 / 撤销取消」—— 提交升为档案级主操作；
 * ⑫（Phase 74 §3.6）「删除」= 二次确认后 `DELETE`（真删不可恢复）。
 * ⑬（Phase 75 §2.3）**点材料名改名**：`can_edit` 行才响应，复用改名弹窗（只改 `title`）。
 */
import { readFileSync } from 'node:fs'

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessage, ElMessageBox, ElTooltip } from 'element-plus'

import { __resetNotifyForTest } from '@/utils/notify'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => {
  /**
   * 材料 fixture：能力字段（`can_*`）与后端 `_entry_reads` 返回一致。
   *
   * Phase 154：两类材料并存 —— 701（在线表格材料）/ 702（已提交的表格材料）/
   * 704（**文件材料**：`form_id` 与 `form_instance_id` 皆空，`attachment_count > 0`）。
   */
  const entries = [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'M-151',
      year: 2026,
      term: 0,
      title: null,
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
      submit_count: 0,
      current_revision_id: 12,
      current_revision_no: 2,
      current_revision_at: '2026-10-05 10:00',
      current_revision_by: 9,
      current_revision_by_name: '张三',
      pdf_version_id: 33,
      readonly_reason: null,
      // 负责人 + draft：可编辑 / 可提交 / 可作废 / 可删
      can_edit: true,
      // Phase 81：改名与 `can_edit` 解耦（未归档 → 可改名）
      can_rename: true,
      can_submit: true,
      can_finalize: true,
      can_cancel: true,
      can_reopen: false,
      can_restore: true,
      can_manage_attachments: true,
      can_delete: true,
      // Phase 74 §3.3：展开行「附件数」
      attachment_count: 1,
      // Phase 91 §2.4.1：协作人状态（项目档案成员；维护档案为 null）
      member_id: 31,
      member_name: '张三',
      member_status: 'ready',
    },
    {
      entry_id: 702,
      archive_id: 151,
      archive_no: 'M-151',
      year: 2027,
      term: 0,
      title: null,
      entry_no: null,
      status: 'finalized',
      raw_status: 'finalized',
      user_id: 9,
      user_name: '张三',
      form_id: 7,
      form_instance_id: 188,
      deadline: null,
      remark: null,
      revision_count: 1,
      submit_count: 1,
      submitted_at: '2026-10-06 18:44',
      submitted_by: 9,
      submitted_by_name: '张三',
      current_revision_id: 22,
      current_revision_no: 1,
      current_revision_at: '2027-09-01 09:00',
      current_revision_by: 9,
      current_revision_by_name: '张三',
      pdf_version_id: 34,
      readonly_reason: null,
      // 已确认 + 负责人本人：行内**只剩**查看 / 下载 / 提交(置灰) / 附件 / 历史
      can_edit: false,
      can_rename: false,
      can_submit: false,
      can_finalize: false,
      can_cancel: false,
      can_reopen: false,
      can_restore: false,
      can_manage_attachments: false,
      can_delete: false,
      attachment_count: 0,
      // Phase 91 §2.4.1：无成员（维护档案形态）→ 三字段全 null → 列显示「—」
      member_id: null,
      member_name: null,
      member_status: null,
    },
    {
      entry_id: 704,
      archive_id: 151,
      archive_no: 'M-151',
      year: 2026,
      term: 0,
      title: '结题报告.docx',
      entry_no: null,
      status: 'draft',
      raw_status: 'draft',
      user_id: 9,
      user_name: '张三',
      // 文件材料：没有在线表格，也没有表格实例
      form_id: null,
      form_instance_id: null,
      deadline: null,
      remark: null,
      revision_count: 1,
      submit_count: 0,
      current_revision_id: 13,
      current_revision_no: 1,
      current_revision_at: '2026-10-05 11:00',
      current_revision_by: 9,
      current_revision_by_name: '张三',
      pdf_version_id: null,
      readonly_reason: null,
      can_edit: true,
      can_rename: true,
      can_submit: true,
      can_finalize: true,
      can_cancel: true,
      can_reopen: false,
      can_restore: true,
      can_manage_attachments: false,
      can_delete: true,
      // 只有**一份**正文文件（Phase 154：一份文件材料 = 一个文件）
      attachment_count: 1,
      // 维护档案形态（无 ArchiveMember）→ 协作人状态列显示「—」，不干扰该列的计数用例
      member_id: null,
      member_name: null,
      member_status: null,
    },
  ]
  /** `ensure` 响应：entries + 档案级能力（Phase 74 起负责人也可新增材料）。 */
  const ensureResult = () => ({
    archive_id: 151,
    created: false,
    entry_id: 701,
    form_instance_id: 187,
    revision_no: 2,
    entries,
    capabilities: { can_add_entry: true, can_ensure: true },
  })
  const archiveOf = () => ({
    id: 151,
    name: '教学活动',
    archive_no: 'M-151',
    series_key: 'MAINT:college=1:department=3:owner=9:category=12:form=7',
    lifecycle_status: 'active',
    status: 'archived',
  })
  return {
    entries,
    ensureResult,
    archiveOf,
    ensure: vi.fn(async () => ensureResult()),
    listEntries: vi.fn(async () => entries),
    getEntry: vi.fn(async (entryId: number) => ({
      ...entries.find((e) => e.entry_id === entryId),
      archive: archiveOf(),
    })),
    submit: vi.fn(async () => ({
      entry_id: 701,
      archive_id: 151,
      status: 'finalized',
      title: '发展史-12314-20261006-1844',
      entry_no: '12314-20261006-1844',
      revision_no: 3,
      revision_id: 14,
      pdf_version_id: 36,
      submitted_at: '2026-10-06T18:44:00',
    })),
    reopen: vi.fn(async () => ({})),
    cancel: vi.fn(async () => ({})),
    addEntry: vi.fn(async () => ({ entry_id: 703 })),
    /** Phase 73：修改信息（只改材料名）。 */
    updateInfo: vi.fn(async () => ({
      entry_id: 701,
      archive_id: 151,
      title: '改名后的材料',
      old_title: '材料 #701',
    })),
    /** Phase 73：删除材料（真删级联；Phase 74 重新暴露入口）。 */
    deleteEntry: vi.fn(async () => ({
      entry_id: 701,
      archive_id: 151,
      deleted_revisions: 2,
      deleted_attachments: 1,
      deleted_pdf_versions: 1,
      deleted_files: 3,
    })),
    downloadVersion: vi.fn(async () => undefined),
    /**
     * Phase 129 / Phase 156：归档件按当前内容**即时渲染**（预览 / 下载），不再依赖已生成的归档 PDF。
     * 预览只取 Blob（弹窗/竞态由 `usePdfPreview` 负责）。
     */
    fetchFormPdfBlob: vi.fn(async (): Promise<Blob> => new Blob(['%PDF-1.7'], { type: 'application/pdf' })),
    downloadFormPdfRendered: vi.fn(async (): Promise<void> => undefined),
    /** Phase 78 §2.2：「预览」改走**预览票据**（内联，不落盘）。 */
    previewTicket: vi.fn(async () => ({
      ticket: 'tk-1',
      content_url: '/files/34/content?ticket=tk-1',
      expires_in: 300,
      file_type: 'pdf',
      conversion_status: 'done',
      pending: false,
      message: null,
    })),
    /** Phase 106 §三.2 ④：材料行内历史（懒加载）。 */
    listRowRevisions: vi.fn(async () => [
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
    ]),
    restoreRowRevision: vi.fn(async () => ({
      entry_id: 701,
      archive_id: 151,
      revision_no: 5,
      revision_id: 15,
      restored_from: 11,
      status: 'draft',
      pdf_version_id: null,
    })),
    /** Phase 155：预览改走 `material-preview`（返回 PDF），`material-file` 只负责下载。 */
    previewMaterialPdf: vi.fn(async (): Promise<Blob> => new Blob(['%PDF-1.7'], { type: 'application/pdf' })),
    downloadMaterialFile: vi.fn(async (): Promise<void> => undefined),
    /** Phase 154：原地换文件（`POST /archive-entries/{id}/file`）。 */
    replaceMaterialFile: vi.fn(async () => ({
      entry_id: 704,
      attachment_id: 9101,
      file_name: 'x.pdf',
      revision_no: 5,
    })),
    fetchFileContent: vi.fn(async () => new Blob(['x'])),
    /**
     * Phase 156：`usePdfPreview()` 的替身。组件只调 `openPdfPreview`，
     * 其它字段（visible / src / loading ...）保持 ref 形态即可（组件不读）。
     */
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
  submitArchiveEntry: mocks.submit,
  reopenArchiveEntry: mocks.reopen,
  cancelArchiveEntry: mocks.cancel,
  addArchiveEntry: mocks.addEntry,
  updateArchiveEntryInfo: mocks.updateInfo,
  deleteArchiveEntry: mocks.deleteEntry,
  downloadArchiveVersion: mocks.downloadVersion,
  // Phase 154/155：附件挂载下线后的单文件链路（预览走 PDF，下载拿原件）
  previewMaterialPdf: mocks.previewMaterialPdf,
  downloadMaterialFile: mocks.downloadMaterialFile,
  replaceMaterialFile: mocks.replaceMaterialFile,
  listEntryRevisions: mocks.listRowRevisions,
  restoreEntryRevision: mocks.restoreRowRevision,
}))

/** Phase 78 §2.2：预览票据通道（原「预览 = 下载」已废）。 */
vi.mock('@/api/files', () => ({
  createVersionPreviewTicket: mocks.previewTicket,
  retryConversion: vi.fn(async () => undefined),
  fetchFileContent: mocks.fetchFileContent,
}))

/** Phase 129：按实例的即时渲染两个通道（预览 inline / 下载 attachment）。 */
vi.mock('@/api/forms', () => ({
  // Phase 156：`previewFormPdf` 拆成「只取数」的 `fetchFormPdfBlob`（弹窗由 usePdfPreview 统一）
  fetchFormPdfBlob: mocks.fetchFormPdfBlob,
  downloadFormPdfRendered: mocks.downloadFormPdfRendered,
}))

/**
 * Phase 156：组件不再自己持有预览弹窗状态，改调 `usePdfPreview().openPdfPreview(...)`。
 * 这里把 composable 整个替换成 spy，断言「打开了哪个 src、标题是什么」；
 * 弹窗本体的渲染与竞态由 `phase155MaterialPreview.spec.ts` / `phase156PreviewUnification.spec.ts` 覆盖。
 */
vi.mock('@/composables/usePdfPreview', () => ({
  usePdfPreview: () => mocks.pdfPreview,
}))

import ArchiveEntryContent from '@/components/ArchiveEntryContent.vue'

/** el-dialog 默认 teleport 到 body，测试里换成直接渲染 slot 的壳（含 footer slot）。 */
const STUBS = {
  'el-dialog': { template: '<div class="dialog-stub"><slot /><slot name="footer" /></div>' },
}

/**
 * Phase 105 §三：本组件曾新增 `useAuthStore()`（代负责人上传的权限判定）→
 * 挂载前必须装 Pinia，否则 `useAuthStore()` 直接抛错（所有用例一起红）。
 *
 * **Phase 240**：代传 / 新增材料入口下线后组件已不再 `useAuthStore()`，Pinia 仍然装上
 * （内层可能再引入 store，装着的成本为零）。
 */
const pinia = createPinia()
setActivePinia(pinia)

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveEntryContent, {
    props: { archiveId: 151, entryId: 701, ...props },
    global: { plugins: [ElementPlus, pinia], stubs: STUBS },
  })
}

type AnyRow = Record<string, unknown>

/** `<script setup>` 在测试（dev）下可经 `vm` 访问内部绑定。 */
interface ContentVm {
  entries: Array<{ entry_id: number; year: number; can_edit: boolean; can_submit: boolean }>
  detail: Record<string, unknown> | null
  canEdit: boolean
  readonlyHintText: string | null
  renameVisible: boolean
  renameForm: { title: string }
  openRename: (row: AnyRow) => void
  /** Phase 170：材料显示名 —— title → entry_no → 材料 #id。 */
  materialName: (entry: AnyRow) => string
  onMaterialNameClick: (row: AnyRow) => void
  confirmRename: () => Promise<void>
  onEditContentRow: (row: AnyRow) => void
  onPreview: (row: AnyRow) => Promise<void>
  pdfBusyEntryId: number | null
  /** Phase 156：预览弹窗状态已从本组件移除（统一在 `usePdfPreview`），故不再有 `previewVisible`。 */
  onDownloadRow: (row: AnyRow) => Promise<void>
  onDeleteRow: (row: AnyRow) => Promise<void>
}

function vmOf(wrapper: ReturnType<typeof factory>): ContentVm {
  return wrapper.vm as unknown as ContentVm
}

/** 最后一次 `entry-change` 的上抛值。 */
function lastSummary(wrapper: ReturnType<typeof factory>) {
  const events = wrapper.emitted('entry-change') as unknown[][] | undefined
  return events?.[events.length - 1]?.[0] as Record<string, unknown> | null
}

/** 行内按钮文案（排除「+ 新增材料」与弹窗 footer 的按钮）。 */
function actionTexts(wrapper: ReturnType<typeof factory>): string[] {
  return wrapper.findAll('button').map((b) => b.text())
}

/**
 * Phase 108 → **Phase 197**：材料表**取消展开行**，且「文件版本」列已整体下线。
 *
 * 保留本函数只为**反向守卫**：现在它必须返回 `undefined`（曾经形如 `v2（共 2 个版本）`）。
 */
function versionColumnButton(wrapper: ReturnType<typeof factory>) {
  return wrapper.findAll('.material-table button').find((b) => /^v\d+/.test(b.text()))
}

/** 第 i 行（`mocks.entries` 的下标）操作列上的按钮文案。 */
function actionsOfRow(
  wrapper: ReturnType<typeof factory>,
  index: number,
): string[] {
  const rows = wrapper.findAll('.material-table .el-table__row')
  const row = rows[index]
  if (!row) return []
  return row.findAll('button').map((b) => b.text())
}

beforeEach(() => {
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      ;(value as { mockClear: () => void }).mockClear()
    }
  })
  mocks.ensure.mockImplementation(async () => mocks.ensureResult())
  // Phase 156：`pdfPreview` 是嵌套对象，上面的浅遍历清不到它内部的 spy —— 显式清
  mocks.pdfPreview.openPdfPreview.mockClear()
  mocks.pdfPreview.close.mockClear()
  mocks.pdfPreview.runDownload.mockClear()
  mocks.pdfPreview.onDialogClosed.mockClear()
  mocks.getEntry.mockImplementation(async (entryId: number) => ({
    ...mocks.entries.find((e) => e.entry_id === entryId),
    archive: mocks.archiveOf(),
  }))
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
  // Phase 131：`notifyWarning` 是**按文案 + 时间窗口**去重的（模块级 Map）——
  // 用例之间必须清掉，否则前一条用例弹过的同文案会把后一条吞掉。
  __resetNotifyForTest()
})

const SOURCE = readFileSync(
  decodeURIComponent(new URL('./ArchiveEntryContent.vue', import.meta.url).pathname).replace(/^\/+/, ''),
  'utf-8',
).replace(/\r\n/g, '\n')

describe('ArchiveEntryContent 材料面板（Phase 64/65/66/72/74）', () => {
  it('Phase 65：自己调幂等 ensure 拿材料（不再另发一次 list）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.ensure).toHaveBeenCalledWith(151)
    expect(mocks.listEntries).not.toHaveBeenCalled()
    expect(vmOf(wrapper).entries.map((e) => e.year)).toEqual([2026, 2027, 2026])
  })

  it('ensure 失败（无编辑权 / 旧档异常）→ 静默退化为只读列表', async () => {
    mocks.ensure.mockRejectedValueOnce(new Error('403'))
    const wrapper = factory()
    await flushPromises()
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
    expect(vmOf(wrapper).entries.map((e) => e.year)).toEqual([2026, 2027, 2026])
    // Phase 240：能力位 `can_add_entry` 已无 UI 消费点 —— 退化后照样只有只读的列表
    expect(actionTexts(wrapper).some((text) => text.includes('新增材料'))).toBe(false)
  })

  it('Phase 72：材料列表渲染多份材料（无年度 radio / 「共 N 个年度」提示）', async () => {
    const wrapper = factory()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('材料列表')
    expect(text).toContain('材料 #701')
    expect(text).toContain('材料 #702')
    expect(text).not.toContain('共 2 个年度')
    expect(wrapper.find('.el-radio-group').exists()).toBe(false)
  })

  it('Phase 170：材料显示名 = title → entry_no → 材料 #id（不再直接掉到自增主键）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    const base = mocks.entries[0]

    // ① 有标题 → 标题优先（编号存在也不影响）
    expect(vm.materialName({ ...base, title: '发展史', entry_no: '1234-20261019-2009' })).toBe('发展史')
    // ② 无标题（草稿常见）→ 落正式编号，而不是 `材料 #701`
    expect(vm.materialName({ ...base, title: null, entry_no: '1234-20261019-2009' })).toBe(
      '1234-20261019-2009',
    )
    // ③ 标题与编号都没有 → 才回落 `材料 #id`
    expect(vm.materialName({ ...base, title: null, entry_no: null })).toBe('材料 #701')
    // ④ 纯空白串按「空」处理（与 downloadFileName 的 trim 口径一致）
    expect(vm.materialName({ ...base, title: '  ', entry_no: '1234-20261019-2009' })).toBe(
      '1234-20261019-2009',
    )
  })

  it('**没有**任何提交审核入口（维护档案不走审核）', async () => {
    const wrapper = factory()
    await flushPromises()
    const text = wrapper.text()
    expect(text).not.toContain('提交审核')
    expect(text).not.toContain('修改申请')
  })

  it('Phase 74 §3.3：摘要区四块不再渲染，「保存 / 编辑内容 / 打印 / 下载当前 PDF / 管理附件」全部下线', async () => {
    const wrapper = factory()
    await flushPromises()
    for (const cls of ['.entry-meta', '.entry-actions', '.entry-outcome', '.entry-links']) {
      expect(wrapper.find(cls).exists()).toBe(false)
    }
    const texts = actionTexts(wrapper)
    // 注：`保存` 不在此列 —— 它是「修改信息」弹窗（stub 常驻渲染）底部的确认按钮，
    // 不是摘要区那个「保存」。摘要区是否还在，由上面四个 class 断言把关。
    for (const gone of ['编辑内容', '下载当前 PDF', '打印', '管理附件', '查看历史记录']) {
      expect(texts.some((t) => t.includes(gone))).toBe(false)
    }
  })

  it('Phase 208：手工建档历史材料 form_id 为空但实例存在 → 不显示「上传文件」', async () => {
    const anomalous = {
      ...mocks.entries[0],
      form_id: null,
      form_instance_id: 187,
      attachment_count: 0,
      title: '发展史',
    }
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [anomalous],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const actions = actionsOfRow(wrapper, 0)
    expect(actions).toContain('修改')
    expect(actions).not.toContain('上传文件')
  })

  /**
   * Phase 246（2026-12-02 用户截图反馈）：上传类栏目（`entry_mode=UPLOAD`，如 T51 考教分离制度）
   * 铺出来的是**空文件材料** —— 没有表、没有实例、也还没传文件。
   *
   * 此时「修改」是个死按钮：点进去只弹「该材料未绑定表格，无法编辑内容」，
   * 把「点错按钮」说成「数据坏了」。这类行只该有「上传文件」和「删除」。
   */
  it('Phase 246：空文件材料（上传类栏目）只给「上传文件 / 删除」，不给「修改 / 预览 / 下载」', async () => {
    const emptyFile = {
      ...mocks.entries[2],
      entry_id: 801,
      title: 'T51 考教分离制度',
      form_id: null,
      form_instance_id: null,
      attachment_count: 0,
      revision_count: 0,
      current_revision_id: null,
      current_revision_no: null,
      pdf_version_id: null,
      can_preview: false,
      can_edit: true,
      can_delete: true,
      delete_mode: 'draft_direct',
    }
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [emptyFile],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const actions = actionsOfRow(wrapper, 0)
    // Phase 267：「复制上一年档案」是**整档**动作，挂在第一行的操作列（与上传/删除同一行）
    expect(actions).toEqual(['上传文件', '删除', '复制上一年档案'])
    expect(actions).not.toContain('修改')
    expect(actions).not.toContain('下载')

    // 就算有别的入口误调，也只给「下一步做什么」，且不跳空白填报页
    const vm = vmOf(wrapper)
    vm.onEditContentRow(emptyFile)
    await flushPromises()
    expect(wrapper.emitted('edit-content')).toBeUndefined()
    // 文案必须指向上传文件（源码守卫：别再退回「该材料未绑定表格」这种数据坏了的口吻）
    expect(SOURCE).toContain('这是文件材料（上传类栏目），请用同一行的「上传文件」')
  })

  it('Phase 108 §三（Phase 154 修订）：材料表是**零嵌套平表**，文件材料的正文直接走单文件链路', async () => {
    const wrapper = factory()
    await flushPromises()
    // DoD ①：DOM 里没有展开列 / 展开图标
    expect(wrapper.find('.el-table__expand-icon').exists()).toBe(false)
    expect(wrapper.find('.entry-expand').exists()).toBe(false)
    // DoD ②：全组件只有材料表这一张 el-table
    expect(wrapper.findAll('.el-table').length).toBe(1)
    // DoD ③：打开详情**不**按行懒加载历史；也不再有任何「附件列表」请求
    expect(mocks.listRowRevisions).not.toHaveBeenCalled()
    // Phase 161：文件材料行不再有「替换」/`⋯` 换文件入口；只有空材料才有「上传文件」。
    const fileActions = actionsOfRow(wrapper, 2)
    expect(fileActions).not.toContain('替换')
    expect(fileActions).not.toContain('⋯')
    expect(fileActions).not.toContain('附件')
    expect(wrapper.find('.attach-dialog-body').exists()).toBe(false)
    // 原①块「内容」拆成列：内容版本 / 截止
    const table = wrapper.find('.material-table')
    expect(table.text()).toContain('内容版本')
    expect(table.text()).toContain('截止')
    expect(table.text()).toContain('v2')
    // Phase 197：**「文件版本」列已下线** —— 文件版本对比 / 逐版本下载 / 删除 / 转换重试
    // 整体搬到「历史记录」页签的材料组入口（本页签零文件版本入口）。
    expect(table.text()).not.toContain('文件版本')
    // 常态**不渲染状态标签**
    expect(wrapper.find('.abnormal-tag').exists()).toBe(false)
  })

  it('Phase 197：「文件版本」列与弹窗整体下线（四个能力在历史记录页签，本页签零残留）', async () => {
    const versions = [
      { id: 34, archive_id: 151, version_no: 2, file_name: '教案.pdf', file_size: 100, file_type: 'pdf', md5: 'a', uploader_id: 9, uploader_name: '张三', file_id: 1, conversion_status: 'done', conversion_error: null, pdf_file_id: null, is_current: true, remark: null, created_at: '2026-10-06 18:44', form_instance_id: 187 },
      { id: 33, archive_id: 151, version_no: 1, file_name: '教案.pdf', file_size: 90, file_type: 'pdf', md5: 'b', uploader_id: 9, uploader_name: '张三', file_id: 2, conversion_status: 'done', conversion_error: null, pdf_file_id: null, is_current: false, remark: null, created_at: '2026-10-05 10:00', form_instance_id: 187 },
    ]
    const wrapper = factory({ versions })
    await flushPromises()
    // 列没了 → 找不到「v2（共 N 个版本）」按钮
    expect(versionColumnButton(wrapper)).toBeUndefined()
    // 弹窗容器与内部方法一并退役（防复活）
    expect(wrapper.find('.version-dialog-body').exists()).toBe(false)
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.versionDialogVisible).toBeUndefined()
    expect(vm.openVersionDialog).toBeUndefined()
    expect(vm.versionsOf).toBeUndefined()
  })

  it('Phase 108 §四.3（Phase 154 / Phase 156 取代）：旧成员通道行只读的方法已删除，一份文件材料只有一个正文文件', async () => {
    const wrapper = factory()
    await flushPromises()
    // 旧断言读 `canDeleteRowAttachment`（附件弹窗里区分「材料附件 / 旧成员通道」）——
    // 附件挂载下线后该方法一并删除，改为钉住新模型：
    // ① 旧方法不存在（不许悄悄找回来）；② 文件材料行没有「替换」/「附件」/`⋯`；
    // ③ 有表材料行**没有**任何文件入口（在线表格材料不能挂文件）。
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.canDeleteRowAttachment).toBeUndefined()
    const fileActions = actionsOfRow(wrapper, 2)
    expect(fileActions.filter((t) => t === '替换').length).toBe(0)
    expect(fileActions).not.toContain('附件')
    expect(fileActions).not.toContain('⋯')
    const tableActions = actionsOfRow(wrapper, 0)
    expect(tableActions).not.toContain('附件')
    expect(tableActions).not.toContain('替换')
    expect(tableActions).not.toContain('上传文件')
    expect(tableActions).not.toContain('⋯')
  })

  it('Phase 74 §3.3：材料列表**仍是唯一**的表格（附件 / 历史版本表在各自页签）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.findAll('.el-table').length).toBe(1)
    expect(wrapper.text()).not.toContain('历史记录\n')
  })

  it('Phase 161：操作列四个基础动作（文件材料不再有 `⋯` 换文件入口），按行内能力位显隐', async () => {
    const wrapper = factory()
    await flushPromises()
    const texts = actionTexts(wrapper)
    // 701（有表、can_edit / can_delete 皆 true）：修改 / 预览 / 下载 / 删除（**无**文件入口）
    const tableRow = actionsOfRow(wrapper, 0)
    // Phase 267：第一行多一个整档动作「复制上一年档案」（其余行没有）
    expect(tableRow).toEqual(['修改', '预览', '下载', '删除', '复制上一年档案'])
    // 704（文件材料、can_edit / can_delete 皆 true）：**没有「修改」**（Phase 246：
    // 它没有在线表格，点了只弹「该材料未绑定表格」）；已有文件所以仍有 预览 / 下载。
    const fileRow = actionsOfRow(wrapper, 2)
    expect(fileRow).toEqual(['预览', '下载', '删除'])
    expect(fileRow).not.toContain('修改')
    expect(fileRow).not.toContain('替换')
    // 702（can_edit / can_delete 皆 false）：只剩 预览 / 下载
    const finalizedRow = actionsOfRow(wrapper, 1)
    expect(finalizedRow).toEqual(['预览', '下载'])
    // Phase 154：「附件」按钮整体下线（不论哪一行）
    expect(texts.some((t) => t === '附件')).toBe(false)
    // Phase 74 的九个里，剩下几个彻底退场（提交升为档案级；历史进页签）
    for (const gone of ['填报', '查看', '提交', '历史', '作废']) {
      expect(texts.some((t) => t === gone)).toBe(false)
    }
    expect(texts.some((t) => t.includes('撤销取消'))).toBe(false)
  })

  it('Phase 161：已有文件的文件材料不再有「重新上传文件」入口', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.onFileMaterialCommand).toBeUndefined()
    expect(actionsOfRow(wrapper, 2)).not.toContain('⋯')
    expect(wrapper.text()).not.toContain('重新上传文件')
  })

  it('Phase 75 §2.3：can_edit=false 的行不渲染「修改」；can_delete=false 不渲染「删除」', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      entries: Array<{ entry_id: number; can_edit: boolean; can_delete: boolean }>
    }
    expect(vm.entries.map((e) => e.can_edit)).toEqual([true, false, true])
    expect(vm.entries.map((e) => e.can_delete)).toEqual([true, false, true])
    const texts = actionTexts(wrapper)
    // 701（有表）可编辑可删；702 不可；704 是文件材料 —— Phase 246 起不再渲染「修改」
    expect(texts.filter((t) => t === '修改').length).toBe(1)
    expect(texts.filter((t) => t === '删除').length).toBe(2)
  })

  it('Phase 66：上抛 entry-change 摘要（状态 + can_* + form_instance_id）—— Phase 74 删摘要区后仍要抛', async () => {
    const wrapper = factory()
    await flushPromises()
    // Phase 154：摘要已不带 `can_manage_attachments`（附件挂载下线后无 UI 消费点）
    expect(lastSummary(wrapper)).toMatchObject({
      entry_id: 701,
      year: 2026,
      term: 0,
      form_instance_id: 187,
      status: 'draft',
      can_edit: true,
      can_finalize: true,
      can_restore: true,
    })
    expect(lastSummary(wrapper)).not.toHaveProperty('can_manage_attachments')
  })

  it('Phase 66：无材料时上抛 null（操作条不残留旧状态）', async () => {
    mocks.ensure.mockImplementationOnce(async () => ({
      ...mocks.ensureResult(),
      entries: [],
    }))
    const wrapper = factory({ entryId: null })
    await flushPromises()
    expect(lastSummary(wrapper)).toBeNull()
  })

  it('Phase 71/74：只读提示（后端 readonly_reason）仍在表格下方渲染一行', async () => {
    mocks.getEntry.mockImplementationOnce(
      async () =>
        ({
          ...mocks.entries[1],
          can_edit: false,
          readonly_reason: 'maintenance_archived',
          archive: mocks.archiveOf(),
        }) as never,
    )
    const wrapper = factory({ entryId: 702 })
    await flushPromises()
    expect(vmOf(wrapper).readonlyHintText).toContain('档案已归档')
    expect(wrapper.find('.readonly-hint').text()).toContain('档案已归档')
  })

  it('切换档案（archiveId 变化）→ 重新加载该档案的材料', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.ensure).toHaveBeenCalledWith(151)
    await wrapper.setProps({ archiveId: 152, entryId: null })
    await flushPromises()
    expect(mocks.ensure).toHaveBeenCalledWith(152)
  })

  it('Phase 65：refreshToken 变化 → 重载（详情抽屉实时刷新）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(mocks.ensure).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ refreshToken: 1 })
    await flushPromises()
    expect(mocks.ensure).toHaveBeenCalledTimes(2)
  })

  /* ------------------------- 行内「填报 / 修改 / 查看 / 下载」 ------------------------- */

  it('Phase 75 §2.3：「修改」= 按行进填报页改内容（上抛 edit-content）', async () => {
    const wrapper = factory()
    await flushPromises()
    const button = wrapper.findAll('button').find((b) => b.text() === '修改')
    expect(button).toBeTruthy()
    await button?.trigger('click')
    expect(wrapper.emitted('edit-content')).toEqual([[187]])
  })

  it('Phase 75 §2.3：无 form_instance_id →「修改」只提示，不 emit（不跳空白页）', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [{ ...mocks.entries[0], form_instance_id: null }],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    vm.onEditContentRow({ ...mocks.entries[0], form_instance_id: null })
    await flushPromises()
    expect(wrapper.emitted('edit-content')).toBeUndefined()
  })

  it('Phase 78 §2.2 / Phase 156：预览 = 有归档 PDF 走预览票据并交给统一弹窗（不再 window.open）', async () => {
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 702,
      form_instance_id: 188,
      pdf_version_id: 34,
      title: null,
    })
    await flushPromises()
    expect(mocks.previewTicket).toHaveBeenCalledWith(34)
    // Phase 156：票据直链原样作为弹窗的 `src`（PDF.js 分段加载，不包 Blob）
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<string>
    }
    expect(opened).toBeTruthy()
    await expect(opened.load()).resolves.toBe('/files/34/content?ticket=tk-1')
    expect(openSpy).not.toHaveBeenCalled()
    // 预览不落盘：下载接口**不该**被调
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
    expect(wrapper.emitted('view-content')).toBeUndefined()
    openSpy.mockRestore()
  })

  it('Phase 78 §2.2：票据 pending（未转换完）→ 只告警，不打开也不下载', async () => {
    mocks.previewTicket.mockResolvedValueOnce({
      ticket: null,
      content_url: null,
      expires_in: 0,
      file_type: 'docx',
      conversion_status: 'converting',
      pending: true,
      message: '文件正在转换中，请稍后重试',
    } as never)
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 702,
      form_instance_id: 188,
      pdf_version_id: 34,
      title: null,
    })
    await flushPromises()
    expect(openSpy).not.toHaveBeenCalled()
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })

  // 标题保留 `Phase 129：查看 = 无归档 PDF 但有表` 前缀：DR-008 的锚点是**标题子串**，
  // 加 `Phase 156` 后缀可以，塞进前缀会把锚点撑断（_check_dr_anchors.py 会判悬空）。
  it('Phase 129：查看 = 无归档 PDF 但有表 → 交给弹窗按当前内容即时渲染，不再上抛 view-content（Phase 156）', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 701,
      form_instance_id: 187,
      pdf_version_id: null,
      title: null,
    })
    await flushPromises()
    // Phase 156：`previewFormPdf` → `fetchFormPdfBlob`，且**由弹窗的 load 惰性调用**
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<Blob>
    }
    await opened.load()
    expect(mocks.fetchFormPdfBlob).toHaveBeenCalledWith(187)
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
    // DR-008：归档件改由后端按当前内容渲染 —— 前端不再回落只读预览
    expect(wrapper.emitted('view-content')).toBeUndefined()
  })

  it('Phase 129：预览渲染中连点同一行 → 只打开一个预览，防连点（首次转换很贵）（Phase 156）', async () => {
    mocks.pdfPreview.openPdfPreview.mockClear()
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    const row = { entry_id: 701, form_instance_id: 187, pdf_version_id: null, title: null }
    // 两个调用在同一个 tick 里发起：`pdfBusyEntryId` 同步置位 → 第二次被挡掉
    const first = vm.onPreview(row)
    const second = vm.onPreview(row)
    await Promise.all([first, second])
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    // 结束（busy 复位）后可再次触发
    await vm.onPreview(row)
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(2)
  })

  it('Phase 73：查看 = 无 PDF 且未绑在线表 → 只提示，不 emit', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 701,
      form_instance_id: null,
      pdf_version_id: null,
      title: null,
    })
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
    expect(wrapper.emitted('view-content')).toBeUndefined()
  })

  it('Phase 131：预览「还没填写」的材料 → 提示说清**成因 + 下一步**（不再是一句「没有可查看的内容」）', async () => {
    // 为什么改：旧文案把两种成因混在一起 —— ① 有表但还没人开始填；② 仅附件材料没附件。
    // 用户看到「没有可查看的内容」不知道**该去填表还是该去传附件**（2026-10-16 用户反馈）。
    const warn = vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({}) as never)
    const wrapper = factory()
    await flushPromises()
    const base = { entry_id: 701, form_instance_id: null, pdf_version_id: null, title: null }

    // ⓐ 有表 + 本行有「修改」（`can_edit`）→ 指到「修改」
    // Phase 154：文案去掉「也没有附件」（两类材料不再混说）
    await vmOf(wrapper).onPreview({ ...base, form_id: 22, can_edit: true })
    expect(warn).toHaveBeenLastCalledWith(
      '该材料还没填写内容。点「修改」填写并保存后即可预览。',
    )

    // ⓑ 有表但这行**没有**「修改」（学院管理员看别人的材料）→ 不许指一个点不到的按钮
    await vmOf(wrapper).onPreview({ ...base, form_id: 22, can_edit: false })
    expect(warn).toHaveBeenLastCalledWith(
      '该材料还没填写内容。待材料归属人填写保存后即可预览。',
    )

    // ⓒ 无表（文件材料还没上传）+ 本人可编辑 → 指到**行内**「上传文件」
    //    （Phase 240：「+ 新增材料 ▾」入口已下线，文案随之改指向真实存在的按钮）
    await vmOf(wrapper).onPreview({ ...base, form_id: null, can_edit: true })
    expect(warn).toHaveBeenLastCalledWith(
      '该材料还没有上传文件。点该行的「上传文件」上传后即可预览。',
    )

    // ⓓ 无表 + 不可编辑（看别人的材料）→ 不许指一个点不到的按钮
    await vmOf(wrapper).onPreview({ ...base, form_id: null, can_edit: false })
    expect(warn).toHaveBeenLastCalledWith(
      '该材料还没有上传文件。待材料归属人上传文件后即可预览。',
    )

    warn.mockRestore()
  })

  it('Phase 131：连点同一行 → 同文案提示**只弹一条**（治截图里叠 4 条黄条）', async () => {
    const warn = vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({}) as never)
    const wrapper = factory()
    await flushPromises()
    const row = {
      entry_id: 701,
      form_instance_id: null,
      pdf_version_id: null,
      title: null,
      form_id: 22,
      can_edit: true,
    }
    await vmOf(wrapper).onPreview(row)
    await vmOf(wrapper).onPreview(row)
    await vmOf(wrapper).onPreview(row)
    expect(warn).toHaveBeenCalledTimes(1)
    warn.mockRestore()
  })

  it('Phase 155 / Phase 156：文件材料预览 → 交给统一弹窗，数据源是 `material-preview`（不再 window.open 原件）', async () => {
    mocks.pdfPreview.openPdfPreview.mockClear()
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      ...mocks.entries[0],
      entry_id: 704,
      form_instance_id: null,
      pdf_version_id: null,
      attachment_count: 1,
      title: '结题报告',
    })
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      title: string
      downloadLabel: string
      load: () => Promise<Blob>
    }
    expect(opened.title).toBe('结题报告')
    expect(opened.downloadLabel).toBe('下载原件')
    // 预览的数据源是 `material-preview`（后端转 PDF），不再是 `material-file`
    await opened.load()
    expect(mocks.previewMaterialPdf).toHaveBeenCalledWith(704)
    expect(openSpy).not.toHaveBeenCalled()
    expect(wrapper.emitted('view-content')).toBeUndefined()
    openSpy.mockRestore()
  })

  it('Phase 155 / Phase 156：文件材料没有正文文件时不弹预览，给「先上传」的提示', async () => {
    mocks.pdfPreview.openPdfPreview.mockClear()
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      ...mocks.entries[0],
      entry_id: 704,
      form_instance_id: null,
      pdf_version_id: null,
      attachment_count: 0,
      form_id: null,
    })
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).not.toHaveBeenCalled()
  })

  // --------------------------------------------------------------------------- #
  // Phase 192：预览目标按 `preview_kind` 分流（材料预览与整档 PDF 拆分语义）
  // --------------------------------------------------------------------------- #
  it('Phase 192：preview_kind=entry_pdf → 预览材料自己的 PDF（entry_pdf_version_id），不碰整档 pdf_version_id', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 702,
      form_instance_id: 188,
      // 项目档负责人行：pdf_version_id 回落整档（555）—— 预览**绝不能**用它
      pdf_version_id: 555,
      archive_pdf_version_id: 555,
      entry_pdf_version_id: 901,
      preview_kind: 'entry_pdf',
      preview_target_id: 901,
      title: null,
    })
    await flushPromises()
    expect(mocks.previewTicket).toHaveBeenCalledWith(901)
    expect(mocks.previewTicket).not.toHaveBeenCalledWith(555)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<string>
    }
    expect(opened).toBeTruthy()
    await expect(opened.load()).resolves.toBe('/files/34/content?ticket=tk-1')
  })

  it('Phase 192：preview_kind=form_instance → 按当前内容即时渲染（不再先看 pdf_version_id）', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 701,
      form_instance_id: 187,
      pdf_version_id: 555,
      entry_pdf_version_id: null,
      preview_kind: 'form_instance',
      preview_target_id: 187,
      title: null,
    })
    await flushPromises()
    expect(mocks.previewTicket).not.toHaveBeenCalled()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<Blob>
    }
    await opened.load()
    expect(mocks.fetchFormPdfBlob).toHaveBeenCalledWith(187)
  })

  it('Phase 192：preview_kind=material_file → 文件材料预览（material-preview）', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 704,
      form_instance_id: null,
      pdf_version_id: null,
      attachment_count: 1,
      preview_kind: 'material_file',
      preview_target_id: 704,
      title: '结题报告',
    })
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).toHaveBeenCalledTimes(1)
    const opened = mocks.pdfPreview.openPdfPreview.mock.calls[0]?.[0] as {
      load: () => Promise<Blob>
    }
    await opened.load()
    expect(mocks.previewMaterialPdf).toHaveBeenCalledWith(704)
    expect(mocks.previewTicket).not.toHaveBeenCalled()
  })

  it('Phase 192：preview_kind=none → 不发起**任何**预览请求，只提示后端下发的 blocked 原因', async () => {
    const warn = vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({}) as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onPreview({
      entry_id: 705,
      form_instance_id: null,
      pdf_version_id: 555, // 即便整档回落存在，none 也不得打开任何东西
      preview_kind: 'none',
      preview_target_id: null,
      preview_blocked_reason: '该材料尚未填写内容',
      form_id: 22,
      title: null,
    })
    await flushPromises()
    expect(mocks.pdfPreview.openPdfPreview).not.toHaveBeenCalled()
    expect(mocks.previewTicket).not.toHaveBeenCalled()
    expect(mocks.fetchFormPdfBlob).not.toHaveBeenCalled()
    expect(mocks.previewMaterialPdf).not.toHaveBeenCalled()
    expect(warn).toHaveBeenCalledWith('该材料尚未填写内容')
    warn.mockRestore()
  })

  it('Phase 192：can_preview=false（新材料没填）→ 行内不渲染「预览」按钮', async () => {
    mocks.ensure.mockImplementationOnce(async () => ({
      ...mocks.ensureResult(),
      entries: [
        // 新材料：无 PDF、无实例 → 后端 can_preview=false（Phase 192 收紧后）
        { ...mocks.entries[0], entry_id: 706, can_preview: false },
      ],
    }))
    const wrapper = factory()
    await flushPromises()
    expect(actionsOfRow(wrapper, 0)).not.toContain('预览')
    expect(actionsOfRow(wrapper, 0)).toContain('下载')
  })

  it('Phase 192：整档下载兼容不变 —— 行内「下载」仍用原 pdf_version_id（回落整档）', async () => {
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDownloadRow({
      entry_id: 702,
      form_instance_id: 188,
      pdf_version_id: 555,
      archive_pdf_version_id: 555,
      preview_kind: 'none',
      title: null,
    })
    await flushPromises()
    expect(mocks.downloadVersion).toHaveBeenCalledWith(555, '材料 #702.pdf')
  })

  it('Phase 73 补丁 2：下载 = 有归档 PDF 直连下载，文件名 材料名 > 编号 > 材料 #id', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)

    await vm.onDownloadRow({ entry_id: 702, entry_no: null, pdf_version_id: 34, title: null })
    expect(mocks.downloadVersion).toHaveBeenCalledWith(34, '材料 #702.pdf')
    expect(wrapper.emitted('view-content')).toBeUndefined()

    await vm.onDownloadRow({
      entry_id: 702,
      entry_no: '1234-20261006-2123',
      pdf_version_id: 34,
      title: '发展史',
    })
    expect(mocks.downloadVersion).toHaveBeenLastCalledWith(34, '发展史.pdf')

    await vm.onDownloadRow({
      entry_id: 702,
      entry_no: '1234-20261006-2123',
      pdf_version_id: 34,
      title: null,
    })
    expect(mocks.downloadVersion).toHaveBeenLastCalledWith(34, '1234-20261006-2123.pdf')
  })

  it('Phase 129：无归档 PDF 但有表 → 材料行下载走即时渲染（不再打包附件）', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [{ ...mocks.entries[0], pdf_version_id: null }],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const download = wrapper.findAll('button').find((b) => b.text() === '下载')
    expect(download).toBeTruthy()
    expect(download?.attributes('disabled')).toBeUndefined()
    await download?.trigger('click')
    expect(mocks.downloadVersion).not.toHaveBeenCalled()
    expect(mocks.downloadFormPdfRendered).toHaveBeenCalledWith(187, '材料 #701.pdf')
    expect(mocks.downloadMaterialFile).not.toHaveBeenCalled()
  })

  it('Phase 129（Phase 154 取代）：无 PDF 且未绑在线表 → 文件材料走**单文件下载**（不再打包附件）', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [{ ...mocks.entries[0], pdf_version_id: null, form_instance_id: null }],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const download = wrapper.findAll('button').find((b) => b.text() === '下载')
    expect(download).toBeTruthy()
    await download?.trigger('click')
    // Phase 154：`GET /archive-entries/{id}/material-file` 单文件下载
    expect(mocks.downloadMaterialFile).toHaveBeenCalledWith(
      mocks.entries[0].entry_id,
      '材料 #701',
    )
    expect(mocks.downloadFormPdfRendered).not.toHaveBeenCalled()
  })

  /* --------------- Phase 75 §2.3：改名走材料名列；行内不再有提交 / 作废 --------------- */

  it('Phase 75 §2.2/§2.3：行内**不再**有「提交 / 作废 / 撤销取消」（提交升为档案级）', async () => {
    const wrapper = factory()
    await flushPromises()
    const texts = actionTexts(wrapper)
    expect(texts.some((t) => t.includes('提交'))).toBe(false)
    expect(texts.some((t) => t === '作废')).toBe(false)
    expect(texts.some((t) => t.includes('撤销取消'))).toBe(false)
    expect(wrapper.emitted('submit-entry')).toBeUndefined()
    expect(wrapper.emitted('go-attachments')).toBeUndefined()
    expect(wrapper.emitted('go-history')).toBeUndefined()
  })

  it('Phase 75 §2.3 / Phase 81：点材料名（can_rename 行）→ 打开改名弹窗，确认后 PATCH 并重载', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    expect(vm.renameVisible).toBe(false)
    vm.onMaterialNameClick({ ...mocks.entries[0] })
    await flushPromises()
    expect(vm.renameVisible).toBe(true)
    expect(vm.renameForm.title).toBe('材料 #701')

    vm.renameForm.title = '改名后的材料'
    await vm.confirmRename()
    await flushPromises()
    expect(mocks.updateInfo).toHaveBeenCalledWith(701, { title: '改名后的材料' })
    // 改完重载列表
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
  })

  it('Phase 75 §2.3 / Phase 81：can_rename=false 的行点材料名不响应（只展示名字）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    vm.onMaterialNameClick({ ...mocks.entries[1] })
    await flushPromises()
    expect(vm.renameVisible).toBe(false)
  })

  it('Phase 81：can_edit=true 但 can_rename=false（归档未进「修改中」）→ 点材料名不响应', async () => {
    // 归档 + 管理员：`can_edit` 仍为 true（那是进填报页改内容用的），但**改名**属
    // 「编辑类写入」，必须先进「修改中」→ 入口读 `can_rename`，不会「能点但 403」。
    const wrapper = factory()
    await flushPromises()
    const vm = vmOf(wrapper)
    vm.onMaterialNameClick({ ...mocks.entries[0], can_edit: true, can_rename: false })
    await flushPromises()
    expect(vm.renameVisible).toBe(false)
    expect(mocks.updateInfo).not.toHaveBeenCalled()
  })

  it('Phase 81：材料名列的「可编辑」样式 / 编辑图标只认 can_rename', async () => {
    const wrapper = factory()
    await flushPromises()
    const names = wrapper.findAll('.material-name')
    expect(names.length).toBe(3)
    expect(names[0].classes()).toContain('is-editable')
    expect(names[1].classes()).not.toContain('is-editable')
    // 文件材料（704）同样按 can_rename 判定
    expect(names[2].classes()).toContain('is-editable')
  })

  it('Phase 74 §3.6：删除 = 二次确认（含「不可恢复」）→ DELETE → 重载列表', async () => {
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRow({ ...mocks.entries[0], entry_id: 702 })
    await flushPromises()
    expect(String(confirm.mock.calls[0]?.[0])).toContain('不可恢复')
    expect(mocks.deleteEntry).toHaveBeenCalledWith(702)
    expect(mocks.listEntries).toHaveBeenCalledWith(151)
  })

  it('Phase 74 §3.6：取消确认 → 不发 DELETE', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel' as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRow({ ...mocks.entries[0] })
    await flushPromises()
    expect(mocks.deleteEntry).not.toHaveBeenCalled()
  })

  it('Phase 146（DR-013）：review 模式只登记待删 → 提示去点「提交修改并审核」', async () => {
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const success = vi.spyOn(ElMessage, 'success').mockReturnValue({} as never)
    // 新后端口径：pending=True / submitted=False（不再自动送审）
    mocks.deleteEntry.mockResolvedValueOnce({
      entry_id: 702,
      archive_id: 151,
      cancelled: true,
      pending: true,
      submitted: false,
      deleted_revisions: 0,
      deleted_attachments: 0,
      deleted_pdf_versions: 0,
      deleted_files: 0,
      transferred_to: null,
    } as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRow({ ...mocks.entries[0], entry_id: 702, delete_mode: 'review' })
    await flushPromises()
    // 确认框：说清「已标记删除」+ 送审入口是右上角按钮
    const confirmText = String(confirm.mock.calls[0]?.[0])
    expect(confirmText).toContain('已删除')
    expect(confirmText).toContain('提交修改并审核')
    expect(confirmText).not.toContain('进入档案级审核')
    // 成功提示：不能再说「删除申请已提交」
    const texts = success.mock.calls.map((call) => String(call[0]))
    expect(texts.some((text) => text.includes('提交修改并审核'))).toBe(true)
    expect(texts.some((text) => text.includes('删除申请已提交'))).toBe(false)
  })

  it('v3 §1.1：删除返回 transferred_to → toast 告知「配置已转至〈材料名〉」（不加二次确认）', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const info = vi.spyOn(ElMessage, 'info').mockReturnValue({} as never)
    mocks.deleteEntry.mockResolvedValueOnce({
      entry_id: 702,
      archive_id: 151,
      deleted_revisions: 1,
      deleted_attachments: 0,
      deleted_pdf_versions: 0,
      deleted_files: 0,
      transferred_to: { item_id: 703, title: '发展史-2' },
    } as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRow({ ...mocks.entries[0], entry_id: 702 })
    await flushPromises()
    const texts = info.mock.calls.map((call) => String(call[0]))
    expect(texts.some((text) => text.includes('关联维护配置已转至'))).toBe(true)
    expect(texts.some((text) => text.includes('发展史-2'))).toBe(true)
    // **告知**，不是二次确认：只弹了一次确认框（就是上面那个 mock）
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
  })

  it('v3 §1.1：未发生转移 → **不**弹「已转至」提示（防误报）', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const info = vi.spyOn(ElMessage, 'info').mockReturnValue({} as never)
    const wrapper = factory()
    await flushPromises()
    await vmOf(wrapper).onDeleteRow({ ...mocks.entries[0], entry_id: 702 })
    await flushPromises()
    const texts = info.mock.calls.map((call) => String(call[0]))
    expect(texts.some((text) => text.includes('关联维护配置已转至'))).toBe(false)
  })

  /* ---------------------------------------------------------------------------
   * Phase 240：「+ 新增材料 ▾」入口整体下线（用户裁决：与行内「上传文件」重复）
   * ------------------------------------------------------------------------- */

  it('Phase 240：头部**不再**渲染「+ 新增材料」下拉与隐藏的 el-upload', async () => {
    // ensure 仍下发 can_add_entry=true（后端能力位不动），界面也**不认**它
    mocks.ensure.mockImplementation(async () => ({
      ...mocks.ensureResult(),
      capabilities: { can_add_entry: true, can_ensure: true },
    }))
    const wrapper = factory()
    await flushPromises()
    const buttons = actionTexts(wrapper)
    expect(buttons.some((text) => text.includes('新增材料'))).toBe(false)
    expect(buttons.some((text) => text.includes('上传文件建材料'))).toBe(false)
    expect(wrapper.find('.material-actions .el-upload').exists()).toBe(false)
    expect(wrapper.find('.material-actions .el-dropdown').exists()).toBe(false)
  })

  it('Phase 240：新建材料弹窗与提交函数一并下线（`add_archive_entry` 前端零调用）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as Record<string, unknown>
    for (const key of [
      'canAddEntry',
      'allowAddEntry',
      'addVisible',
      'addForm',
      'openAdd',
      'submitAdd',
      'onAddMaterialCommand',
      'onUploadMaterial',
      'attachmentOnly',
    ]) {
      expect(vm[key]).toBeUndefined()
    }
    expect(mocks.addEntry).not.toHaveBeenCalled()
  })

  it('Phase 240：空态文案不再引导「点 + 新增材料开始」', async () => {
    mocks.ensure.mockImplementation(async () => ({ ...mocks.ensureResult(), entries: [] }))
    const wrapper = factory()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('尚无材料（由系统按任务自动生成）')
    expect(text).not.toContain('点「+ 新增材料」开始')
  })

  it('Phase 240：「下载空白表模板」保留（头部唯一剩余的入口）', async () => {
    const wrapper = factory({ hasTemplate: true, categoryCode: 'T02' })
    await flushPromises()
    const btn = wrapper
      .findAll('.material-actions button')
      .find((b) => b.text().includes('下载空白表模板'))
    expect(btn).toBeTruthy()
  })

  it('Phase 240：文件材料的上传入口只剩**行内**「上传文件」（且只对空材料出现）', async () => {
    const wrapper = factory()
    await flushPromises()
    // 701 是有表材料（form_id=22，无附件）→ 行内不出「上传文件」
    // 702 是文件材料且有文件 → Phase 161 起也不出
    expect(
      wrapper.findAll('.material-table button').some((b) => b.text().includes('上传文件')),
    ).toBe(false)
  })
})

describe('ArchiveEntryContent 材料面板（Phase 91 §2.3/§2.4 编号提交人列 + 协作人状态列）', () => {
  it('§2.3.3：列头为「提交人 / 归属人」（未提交时该列显示归属人，单一「提交人」名不副实）', async () => {
    const wrapper = factory()
    await flushPromises()
    expect(wrapper.text()).toContain('提交人 / 归属人')
  })

  it('§2.4.2：渲染「协作人状态」列 —— 有成员显示姓名 + 状态标签，无成员显示「—」', async () => {
    const wrapper = factory()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('协作人状态')
    // 701：member_status=ready → 姓名 + 「已确认」
    const cells = wrapper.findAll('.member-cell')
    expect(cells.length).toBe(1)
    expect(cells[0].text()).toContain('张三')
    expect(cells[0].text()).toContain('已确认')
    // 702：无成员 → 该列显示「—」（不渲染 member-cell）
  })

  it('§2.4.2：状态标签全枚举映射（ready/pending/draft/returned，不新增枚举值）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      memberStatusText: (s: string) => string
      memberStatusTagType: (s: string) => string
    }
    expect(vm.memberStatusText('ready')).toBe('已确认')
    expect(vm.memberStatusText('pending')).toBe('未确认')
    expect(vm.memberStatusText('draft')).toBe('填写中')
    expect(vm.memberStatusText('returned')).toBe('已退回')
    expect(vm.memberStatusTagType('ready')).toBe('success')
    expect(vm.memberStatusTagType('pending')).toBe('info')
    expect(vm.memberStatusTagType('draft')).toBe('warning')
    expect(vm.memberStatusTagType('returned')).toBe('danger')
  })

  it('§2.4.2：pending / returned 状态渲染对应文案与标签颜色', async () => {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: [
            { ...mocks.entries[0], member_status: 'pending' },
            { ...mocks.entries[1], member_id: 32, member_name: '李四', member_status: 'returned' },
          ],
        }) as never,
    )
    const wrapper = factory()
    await flushPromises()
    const cells = wrapper.findAll('.member-cell')
    expect(cells.length).toBe(2)
    expect(cells[0].text()).toContain('未确认')
    expect(cells[1].text()).toContain('李四')
    expect(cells[1].text()).toContain('已退回')
  })
})

/**
 * Phase 103 §5：材料状态**派生显示**（`docs/phase103-maintenance-material-dedup.md`）。
 *
 * 背景：`item 259` 有 `v11`、5 次提交，`maintenance_item.status` 却是 `draft`
 * （维护档案的内部口径），原实现直接渲染成「填报中」→ 用户理解错误。
 * 现在按事实派生：`cancelled` → 已删除；有 submit 版本 → 已提交；其余 → 未提交。
 */
/**
 * Phase 105 §四：材料状态**只显示异常态**。
 *
 * 推翻 Phase 103 §5 的「未提交 / 已提交」派生 —— 用户明确要求常态不展示状态标签，
 * 只保留异常态「已删除」（数据库字段 `maintenance_item.status` 不动）。
 */
describe('ArchiveEntryContent 材料面板（Phase 105 §四 只显示异常态）', () => {
  /** 用自定义材料列表覆盖本次 `ensure` 的返回。 */
  function withEntries(rows: unknown[]): void {
    mocks.ensure.mockImplementationOnce(
      async () =>
        ({
          ...mocks.ensureResult(),
          entries: rows,
        }) as never,
    )
  }

  it('§四.2/§四.3：draft / finalized **都不渲染状态标签**（既无「填报中」也无「未提交 / 已提交」）', async () => {
    for (const status of ['draft', 'finalized']) {
      withEntries([{ ...mocks.entries[0], status, submit_count: 3 }])
      const wrapper = factory()
      await flushPromises()
      // Phase 195：「已删除」标签从展开行①块搬到**材料名列**（`.material-name-cell`）
      const cell = wrapper.find('.material-name-cell')
      expect(cell.exists(), status).toBe(true)
      expect(cell.find('.abnormal-tag').exists(), status).toBe(false)
      expect(cell.text(), status).not.toContain('填报中')
      expect(cell.text(), status).not.toContain('未提交')
      expect(cell.text(), status).not.toContain('已提交')
      expect(cell.text(), status).not.toContain('已删除')
    }
  })

  it('§四.3：cancelled → 材料名列渲染「已删除」（唯一保留的材料状态标签）', async () => {
    withEntries([{ ...mocks.entries[0], status: 'cancelled', submit_count: 5 }])
    const wrapper = factory()
    await flushPromises()
    const cell = wrapper.find('.material-name-cell')
    expect(cell.find('.abnormal-tag').exists()).toBe(true)
    expect(cell.find('.abnormal-tag').text()).toBe('已删除')
    expect(cell.text()).not.toContain('填报中')
  })

  it('§四：真实材料 v11 / 5 次提交 / 有 PDF —— 内容版本列显 v11，状态位不渲染', async () => {
    withEntries([
      {
        ...mocks.entries[0],
        status: 'draft',
        submit_count: 5,
        current_revision_no: 11,
        pdf_version_id: 34,
        submitted_at: '2026-10-06 18:44',
        attachment_count: 0,
      },
    ])
    const wrapper = factory()
    await flushPromises()
    // 内容版本列（Phase 108 新增）显示 v11
    expect(wrapper.find('.material-table').text()).toContain('v11')
    // 提交次数并入「提交时间」列 tooltip（Phase 108）
    const tip = wrapper
      .findAllComponents(ElTooltip)
      .find((t) => String(t.props('content') ?? '').includes('提交 5 次'))
    expect(tip).toBeTruthy()
    // 状态位不渲染（材料名列只有名字）
    expect(wrapper.find('.material-name-cell').find('.abnormal-tag').exists()).toBe(false)
    expect(wrapper.find('.material-name-cell').text()).not.toContain('填报中')
  })

  it('§四：`entryAbnormalStatus` 只对 cancelled 返回异常态（纯函数口径）', async () => {
    const wrapper = factory()
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      entryAbnormalStatus: (e: Record<string, unknown>) => string | null
    }
    expect(vm.entryAbnormalStatus({ status: 'cancelled' })).toBe('cancelled')
    expect(vm.entryAbnormalStatus({ status: 'draft' })).toBeNull()
    expect(vm.entryAbnormalStatus({ status: 'finalized' })).toBeNull()
  })
})
