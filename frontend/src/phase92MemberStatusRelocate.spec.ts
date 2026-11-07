/**
 * Phase 92 §J：项目档案「成员确认状态」relocate + 填报页按钮改造 —— 组件契约。
 *
 * 覆盖口径：
 * ① 项目档案（**有表 / 无表都**）→ 材料清单**下方**出现「成员确认状态」（成员 / 角色 / 状态；
 *    纯展示，无操作按钮）；
 * ② 维护档案 → **不**出现（且不拉 `listProjectMembers`）；
 * ③ 填报页：删「项目成员进度」整块；
 * ④ 档案型填报页统一为 `[保存并返回]` + 右上角「返回详情」；
 * ⑤ 「保存并返回」：有改动先落草稿再回详情，无改动直接回详情；
 * ⑥ 维护档案与项目档案同口径；提交、审核、废弃均在详情页完成。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => {
  const entries = [
    {
      entry_id: 701,
      archive_id: 151,
      archive_no: 'P-151',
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
      revision_count: 1,
      submit_count: 0,
      current_revision_id: null,
      current_revision_no: null,
      current_revision_at: null,
      current_revision_by: null,
      current_revision_by_name: null,
      pdf_version_id: null,
      readonly_reason: null,
      can_edit: true,
      can_rename: true,
      can_submit: true,
      can_finalize: false,
      can_cancel: false,
      can_reopen: false,
      can_restore: false,
      can_manage_attachments: false,
      can_delete: true,
      attachment_count: 0,
      member_id: 31,
      member_name: '张三',
      member_status: 'ready',
    },
  ]
  const ensureResult = () => ({
    archive_id: 151,
    created: false,
    entry_id: 701,
    form_instance_id: 187,
    revision_no: 1,
    entries,
    capabilities: { can_add_entry: true, can_ensure: true },
  })
  return {
    entries,
    ensureResult,
    ensure: vi.fn(async () => ensureResult()),
    listEntries: vi.fn(async () => entries),
    getEntry: vi.fn(async (entryId: number) => ({
      ...entries.find((e) => e.entry_id === entryId),
      archive: { id: 151 },
    })),
    addEntry: vi.fn(async () => ({ entry_id: 703 })),
    updateInfo: vi.fn(async () => ({ entry_id: 701 })),
    deleteEntry: vi.fn(async () => ({
      deleted_revisions: 0,
      deleted_attachments: 0,
      deleted_pdf_versions: 0,
      deleted_files: 0,
    })),
    downloadVersion: vi.fn(async () => undefined),
    uploadEntry: vi.fn(async () => ({ entry_id: 901 })),
    previewTicket: vi.fn(async () => ({
      pending: false,
      content_url: '',
      file_type: 'pdf',
    })),
    // ⚠️ 显式标注返回类型：否则空数组字面量被推断成 `never[]`，`mockResolvedValueOnce` 拒绝对象
    listProjectMembers: vi.fn(async (): Promise<unknown[]> => []),
    // ---- FormFillView ----
    getInstance: vi.fn(async (): Promise<Record<string, unknown>> => ({})),
    saveDraft: vi.fn(async () => ({
      instance_id: 187,
      editable: true,
      warnings: [],
      revision_no: 1,
    })),
    listPdfs: vi.fn(async (): Promise<unknown[]> => []),
    listAttachments: vi.fn(async (): Promise<unknown[]> => []),
    reviewers: vi.fn(async () => ({ has_reviewer: false })),
    notifyError: vi.fn(),
    push: vi.fn(async () => undefined),
    flushRichValue: false,
  }
})

vi.mock('@/api/archiveEntries', () => ({
  ensureArchiveEntries: mocks.ensure,
  listArchiveEntries: mocks.listEntries,
  getArchiveEntry: mocks.getEntry,
  addArchiveEntry: mocks.addEntry,
  updateArchiveEntryInfo: mocks.updateInfo,
  deleteArchiveEntry: mocks.deleteEntry,
  downloadArchiveVersion: mocks.downloadVersion,
  uploadArchiveEntry: mocks.uploadEntry,
  submitArchiveEntry: vi.fn(async () => ({ archive_id: 151, revision_no: 3 })),
}))

vi.mock('@/api/files', () => ({ createVersionPreviewTicket: mocks.previewTicket }))

vi.mock('@/api/maintenance', () => ({ listProjectMembers: mocks.listProjectMembers }))

vi.mock('@/api/forms', () => ({
  getFormInstance: mocks.getInstance,
  saveFormDraft: mocks.saveDraft,
  listFormPdfs: mocks.listPdfs,
  listFormAttachments: mocks.listAttachments,
  listForms: vi.fn(async (): Promise<unknown[]> => []),
  uploadFormAttachment: vi.fn(async () => ({})),
  deleteFormAttachment: vi.fn(async () => ({})),
  downloadFormAttachment: vi.fn(async () => undefined),
  downloadFormPdf: vi.fn(async () => undefined),
  generateFormPdf: vi.fn(async () => ({ pdf_no: 'P1' })),
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  submitArchive: vi.fn(async () => ({})),
  submitArchiveAmend: vi.fn(async () => ({ approved: true })),
}))
vi.mock('@/api/admin', () => ({ submitTaskItem: vi.fn(async () => ({})) }))
vi.mock('@/api/business', () => ({ fetchMyReviewers: mocks.reviewers }))
vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 9, isSuper: false }, roles: [], hasPermission: () => false }),
}))
vi.mock('@/components/FormRenderer.vue', () => ({
  default: {
    emits: ['update:modelValue'],
    methods: {
      flushRichFields(this: { $emit: (event: string, value: unknown) => void }) {
        if (mocks.flushRichValue) {
          this.$emit('update:modelValue', { rows: [{ name: '立即保存' }] })
        }
      },
    },
    template: '<div class="form-stub" />',
  },
}))
vi.mock('@/components/AppFormDialog.vue', () => ({ default: { template: '<div />' } }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { instanceId: '187' }, query: {} }),
  useRouter: () => ({ push: mocks.push }),
  onBeforeRouteLeave: () => undefined,
}))

import ArchiveEntryContent from '@/components/ArchiveEntryContent.vue'
import FormFillView from '@/views/FormFillView.vue'

const BASE_INSTANCE = {
  id: 187,
  form_id: 1,
  version_id: 11,
  task_item_id: null,
  archive_id: 151,
  entry_id: 701,
  archive_type: 'PROJECT',
  archive_status: 'draft',
  year: 2026,
  term: 0,
  form: { form_no: 'P-01', name: '项目表' },
  fields: [{ key: 'f1', label: '字段一', field_type: 'text' }],
  content: {},
  editable: true,
  readonly_reason: null,
  can_submit: true,
  can_submit_amend: false,
  member_id: null,
  item_status: 'draft',
  can_generate_pdf: false,
  updated_at: null,
}

const OWNER_AND_MATE = [
  { member_id: 77, user_id: 9, name: '李老师', role: 'OWNER', status: 'ready' },
  { member_id: 78, user_id: 10, name: '王老师', role: 'CONTRIBUTOR', status: 'pending' },
]

function mountContent(props: Record<string, unknown> = {}) {
  return mount(ArchiveEntryContent, {
    props: { archiveId: 151, ...props },
    global: { plugins: [ElementPlus] },
  })
}

function mountFill() {
  return mount(FormFillView, { global: { plugins: [ElementPlus] } })
}

function buttonTexts(wrapper: ReturnType<typeof mountFill>): string[] {
  return wrapper.findAll('button').map((b) => b.text())
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyVm = any

beforeEach(() => {
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      ;(value as { mockClear: () => void }).mockClear()
    }
  })
  // ⚠️ `content` 必须每次返回**新对象**：`FormFillView` 的 `content.value = data.content`
  // 不做拷贝，共享同一字面量会被上一个用例的 `setup.content.rows = …` 污染
  // （症状：初始快照已含改动 → `isDirty` 恒 false）。
  mocks.flushRichValue = false
  mocks.getInstance.mockImplementation(async () => ({ ...BASE_INSTANCE, content: {} }))
  mocks.saveDraft.mockImplementation(async () => ({
    instance_id: 187,
    editable: true,
    warnings: [],
    revision_no: 1,
  }))
})

describe('Phase 92 §J 详情页「成员确认状态」（材料清单下方，纯展示）', () => {
  it('① 项目档案（有表）→ 出现成员确认状态（负责人 + 协作人；已确认 / 未确认）', async () => {
    mocks.listProjectMembers.mockResolvedValueOnce(OWNER_AND_MATE)
    const wrapper = mountContent({ hasForm: true, archiveType: 'PROJECT' })
    await flushPromises()
    const html = wrapper.html()
    expect(html).toContain('成员确认状态')
    expect(html).toContain('李老师')
    expect(html).toContain('负责人')
    expect(html).toContain('已确认')
    expect(html).toContain('王老师')
    expect(html).toContain('协作人')
    expect(html).toContain('未确认')
    // 「下方」：成员区块在材料表格之后
    expect(html.indexOf('member-status-block')).toBeGreaterThan(html.indexOf('material-table'))
    expect(mocks.listProjectMembers).toHaveBeenCalledWith(151)
    // 纯展示：区块内不得出现任何按钮
    const block = wrapper.find('.member-status-block')
    expect(block.findAll('button')).toHaveLength(0)
  })

  it('② 项目档案（无表，hasForm=false）→ 同样出现', async () => {
    mocks.listProjectMembers.mockResolvedValueOnce(OWNER_AND_MATE)
    const wrapper = mountContent({ hasForm: false, archiveType: 'PROJECT' })
    await flushPromises()
    expect(wrapper.find('.member-status-block').exists()).toBe(true)
    expect(wrapper.html()).toContain('李老师')
  })

  it('③ 维护档案 → 不出现，且不拉成员接口', async () => {
    const wrapper = mountContent({ hasForm: true, archiveType: 'MAINTENANCE' })
    await flushPromises()
    expect(wrapper.find('.member-status-block').exists()).toBe(false)
    expect(mocks.listProjectMembers).not.toHaveBeenCalled()
  })

  it('③b 未传 archiveType（老调用方）→ 不出现（向后兼容）', async () => {
    const wrapper = mountContent({ hasForm: true })
    await flushPromises()
    expect(wrapper.find('.member-status-block').exists()).toBe(false)
    expect(mocks.listProjectMembers).not.toHaveBeenCalled()
  })
})

describe('填报页统一档案动作', () => {
  it('④ 填报页不再有「项目成员进度」块', async () => {
    const wrapper = mountFill()
    await flushPromises()
    expect(wrapper.text()).not.toContain('项目成员进度')
  })

  it('⑤ 项目档案 → [保存并返回] + [返回详情]；无旧保存/提交入口', async () => {
    const wrapper = mountFill()
    await flushPromises()
    const texts = buttonTexts(wrapper)
    expect(texts).toContain('保存并返回')
    expect(texts).toContain('返回详情')
    expect(texts).not.toContain('保存草稿')
    expect(texts).not.toContain('保存并退出')
    expect(texts).not.toContain('保存并提交审核')
    expect(texts).not.toContain('新增表格')
  })

  it('⑥a「保存并返回」无改动 → 直接回详情（不调保存）', async () => {
    const wrapper = mountFill()
    await flushPromises()
    const setup = (wrapper.vm as AnyVm).$.setupState
    await setup.onSaveAndReturn()
    await flushPromises()
    expect(mocks.saveDraft).not.toHaveBeenCalled()
    expect(mocks.push).toHaveBeenCalledWith({
      path: '/archives',
      query: { archive_id: '151' },
    })
  })

  it('⑥b「保存并返回」有改动 → 先保存再回详情', async () => {
    const wrapper = mountFill()
    await flushPromises()
    const setup = (wrapper.vm as AnyVm).$.setupState
    setup.content.rows = [{ name: '张三' }]
    await nextTick()
    await setup.onSaveAndReturn()
    await flushPromises()
    expect(mocks.saveDraft).toHaveBeenCalledTimes(1)
    expect(mocks.push).toHaveBeenCalledWith({
      path: '/archives',
      query: { archive_id: '151' },
    })
  })

  it('⑥d 输入后立即保存 → 先 flush 富文本，最后一次修改不会丢', async () => {
    mocks.flushRichValue = true
    const wrapper = mountFill()
    await flushPromises()
    const setup = (wrapper.vm as AnyVm).$.setupState
    await setup.onSaveAndReturn()
    await flushPromises()
    expect(mocks.saveDraft).toHaveBeenCalledTimes(1)
    expect(mocks.push).toHaveBeenCalledWith({
      path: '/archives',
      query: { archive_id: '151' },
    })
  })

  it('⑥c「保存并返回」保存失败 → 中断，不回详情', async () => {
    mocks.saveDraft.mockRejectedValueOnce(new Error('boom'))
    const wrapper = mountFill()
    await flushPromises()
    const setup = (wrapper.vm as AnyVm).$.setupState
    setup.content.rows = [{ name: '张三' }]
    await nextTick()
    await setup.onSaveAndReturn()
    await flushPromises()
    expect(mocks.saveDraft).toHaveBeenCalledTimes(1)
    expect(mocks.push).not.toHaveBeenCalled()
    expect(mocks.notifyError).toHaveBeenCalled()
  })

  it('⑦ 维护档案与项目档案同口径 → 只有 [保存并返回] + [返回详情]', async () => {
    mocks.getInstance.mockImplementation(async () => ({
      ...BASE_INSTANCE,
      content: {},
      archive_type: 'MAINTENANCE',
    }))
    const wrapper = mountFill()
    await flushPromises()
    const texts = buttonTexts(wrapper)
    expect(texts).toContain('保存并返回')
    expect(texts).toContain('返回详情')
    expect(texts).not.toContain('保存')
    expect(texts).not.toContain('保存并提交')
  })
})
