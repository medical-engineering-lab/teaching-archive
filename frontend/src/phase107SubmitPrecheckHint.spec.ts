/**
 * Phase 107：维护档案「提交」**前置提示** —— 前端契约。
 *
 * 口径见 `docs/phase107-submit-precheck-hint.md`：
 *
 * - §四.1/§四.2：详情下发 `submit_maintenance_blocked_reason` → 「提交」按钮
 *   `disabled` + tooltip 显示原因；为 `null` 时可点（语义仍是「入口常显 + 原因下发」）；
 * - §四.3/§四.4：材料行 `form_id` 非空 + `revision_count === 0` → 「未填写」标签；
 *   详情下发非空 `missing_entry_ids` 时**只**标命中的那几条；
 * - 回归：`blocked_reason` 不影响 修改 / 预览 / 下载 / 删除 等既有入口。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'

import { resolvePrimaryAction } from '@/utils/archiveActions'
import type { ArchiveDetail } from '@/api/archives'
import ArchivePrimaryAction from '@/components/ArchivePrimaryAction.vue'

/* ------------------------------ 打桩（材料清单） ------------------------------ */
const mocks = vi.hoisted(() => {
  const entry = (over: Record<string, unknown>) => ({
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
    revision_count: 1,
    submit_count: 0,
    submitted_at: null,
    submitted_by: null,
    submitted_by_name: null,
    current_revision_id: 12,
    current_revision_no: 1,
    current_revision_at: '2026-10-05 10:00',
    current_revision_by: 9,
    current_revision_by_name: '张三',
    pdf_version_id: 33,
    readonly_reason: null,
    member_id: null,
    member_name: null,
    member_status: null,
    member_role: null,
    can_edit: true,
    can_rename: true,
    can_submit: true,
    can_finalize: true,
    can_cancel: true,
    can_reopen: false,
    can_restore: true,
    can_manage_attachments: true,
    can_delete: true,
    attachment_count: 0,
    ...over,
  })
  const entries = [entry({ entry_id: 701 })]
  return {
    entries,
    entry,
    setEntries: (rows: unknown[]): void => {
      mocks.ensure.mockImplementationOnce(
        async () =>
          ({
            archive_id: 151,
            created: false,
            entry_id: null,
            form_instance_id: null,
            revision_no: null,
            entries: rows,
            capabilities: { can_add_entry: true, can_ensure: false },
          }) as never,
      )
    },
    ensure: vi.fn(async () => ({
      archive_id: 151,
      created: false,
      entry_id: null,
      form_instance_id: null,
      revision_no: null,
      entries,
      capabilities: { can_add_entry: true, can_ensure: false },
    })),
    listEntries: vi.fn(async () => entries),
    getEntry: vi.fn(async () => ({ ...entries[0], archive: { id: 151, status: 'draft' } })),
  }
})

vi.mock('@/api/archiveEntries', () => ({
  ensureArchiveEntries: mocks.ensure,
  listArchiveEntries: mocks.listEntries,
  getArchiveEntry: mocks.getEntry,
  listEntryAttachments: vi.fn(async () => []),
  listEntryRevisions: vi.fn(async () => []),
  uploadEntryAttachment: vi.fn(async () => ({ attachment_id: 1 })),
  deleteArchiveAttachment: vi.fn(async () => ({ revision_no: 1 })),
  restoreEntryRevision: vi.fn(async () => ({ revision_no: 1 })),
  downloadArchiveVersion: vi.fn(async () => undefined),
}))

vi.mock('@/api/archives', () => ({
  discardDraftArchive: vi.fn(async () => ({})),
  deleteArchiveVersion: vi.fn(async () => ({ pending: false })),
}))

vi.mock('@/api/files', () => ({
  createVersionPreviewTicket: vi.fn(async () => ({})),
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

let pinia: ReturnType<typeof createPinia>

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  Object.values(mocks).forEach((value) => {
    if (typeof value === 'function' && 'mockClear' in value) {
      ;(value as { mockClear: () => void }).mockClear()
    }
  })
})

/* ------------------------------ ① 主操作置灰 ------------------------------ */
function detail(over: Record<string, unknown> = {}): ArchiveDetail {
  return {
    id: 151,
    name: '教学活动',
    archive_no: 'M-151',
    archive_type: 'MAINTENANCE',
    status: 'draft',
    can_attempt_submit_maintenance: true,
    ...over,
  } as unknown as ArchiveDetail
}

describe('Phase 107 §四.1/§四.2：「提交」按后端原因置灰', () => {
  it('有 blocked_reason → disabled + disabledReason（按钮仍在，只是点不动）', () => {
    const action = resolvePrimaryAction({
      detail: detail({ submit_maintenance_blocked_reason: '还有 2 份材料未填写，无法提交' }),
      entry: null,
    })
    expect(action).toMatchObject({
      code: 'submit_maintenance',
      label: '提交',
      disabled: true,
      disabledReason: '还有 2 份材料未填写，无法提交',
    })
  })

  it('blocked_reason 为 null → 可点、无原因', () => {
    const action = resolvePrimaryAction({
      detail: detail({ submit_maintenance_blocked_reason: null }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'submit_maintenance', disabled: false })
    expect(action?.disabledReason).toBeUndefined()
  })

  it('老后端未下发该字段（undefined）→ 可点（向后兼容，不回归成恒灰）', () => {
    const action = resolvePrimaryAction({ detail: detail(), entry: null })
    expect(action).toMatchObject({ code: 'submit_maintenance', disabled: false })
  })

  it('无提交资格（can_attempt=false）→ 仍回落「查看内容」（不被本改动影响）', () => {
    const action = resolvePrimaryAction({
      detail: detail({ can_attempt_submit_maintenance: false }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'view_content' })
  })

  it('源码审查：`submit_maintenance` 分支确实读了 blocked_reason', async () => {
    const { readFileSync } = await import('node:fs')
    const raw = readFileSync(
      decodeURIComponent(new URL('./utils/archiveActions.ts', import.meta.url).pathname).replace(/^\/+/, ''),
      'utf-8',
    )
    expect(raw).toContain('detail.submit_maintenance_blocked_reason')
  })
})

/* ------------------------------ ② 按钮 + tooltip 渲染 ------------------------------ */
describe('Phase 107 §四.1：置灰时外面包 tooltip 显示原因', () => {
  function factory(action: Record<string, unknown> | null, busy = false) {
    return mount(ArchivePrimaryAction, {
      props: { action: action as never, busy },
      global: { plugins: [ElementPlus] },
    })
  }

  it('disabled + reason → 按钮 disabled，且 tooltip 承载原因文案', async () => {
    const wrapper = factory({
      code: 'submit_maintenance',
      label: '提交',
      type: 'primary',
      disabled: true,
      disabledReason: '还有 2 份材料未填写，无法提交',
    })
    await flushPromises()
    const button = wrapper.find('button')
    expect(button.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('提交')
    // tooltip 的内容以 title 形式落在按钮上（el-tooltip 的 popper 在 jsdom 里不渲染）
    expect(button.attributes('title')).toBe('还有 2 份材料未填写，无法提交')
  })

  it('未置灰 → 按钮可点、无 title', async () => {
    const wrapper = factory({ code: 'submit_maintenance', label: '提交' })
    await flushPromises()
    const button = wrapper.find('button')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.attributes('title')).toBeUndefined()
  })

  it('回归：`busy` 仍能置灰（且不因无原因而报错）', async () => {
    const wrapper = factory({ code: 'submit_archive', label: '提交项目' }, true)
    await flushPromises()
    expect(wrapper.find('button').attributes('disabled')).toBeDefined()
  })
})

/* ------------------------------ ③ 材料行「未填写」标记 ------------------------------ */
function contentFactory(props: Record<string, unknown> = {}) {
  return mount(ArchiveEntryContent, {
    props: { archiveId: 151, archiveType: 'MAINTENANCE', hasForm: true, versions: [], ...props },
    global: {
      plugins: [ElementPlus, pinia],
      stubs: { 'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' } },
    },
  })
}

describe('Phase 107 §四.3/§四.4：材料行「未填写」标记', () => {
  it('表格材料且 revision_count === 0 → 显示「未填写」', async () => {
    mocks.setEntries([mocks.entry({ entry_id: 701, revision_count: 0, current_revision_no: null })])
    const wrapper = contentFactory()
    await flushPromises()
    expect(wrapper.find('.unfilled-tag').exists()).toBe(true)
    expect(wrapper.find('.unfilled-tag').text()).toBe('未填写')
  })

  it('表格材料已有版本 → **不**显示', async () => {
    mocks.setEntries([mocks.entry({ entry_id: 701, revision_count: 3 })])
    const wrapper = contentFactory()
    await flushPromises()
    expect(wrapper.find('.unfilled-tag').exists()).toBe(false)
  })

  it('附件型材料（form_id 为空）→ **不**显示（它的「有无内容」看附件）', async () => {
    mocks.setEntries([
      mocks.entry({ entry_id: 701, form_id: null, form_instance_id: null, revision_count: 0 }),
    ])
    const wrapper = contentFactory()
    await flushPromises()
    expect(wrapper.find('.unfilled-tag').exists()).toBe(false)
  })

  it('下发 missingEntryIds 非空 → **只**标命中的那条', async () => {
    mocks.setEntries([
      mocks.entry({ entry_id: 701, revision_count: 0, current_revision_no: null }),
      mocks.entry({ entry_id: 702, revision_count: 0, current_revision_no: null, user_id: 10 }),
    ])
    const wrapper = contentFactory({ missingEntryIds: [702] })
    await flushPromises()
    const tags = wrapper.findAll('.unfilled-tag')
    expect(tags).toHaveLength(1)
    // 命中的是 702（第二行）
    const rows = wrapper.findAll('tbody tr')
    expect(rows[1].text()).toContain('未填写')
    expect(rows[0].text()).not.toContain('未填写')
  })

  it('未下发 missingEntryIds（空数组）→ 回落本地规则（都标）', async () => {
    mocks.setEntries([
      mocks.entry({ entry_id: 701, revision_count: 0, current_revision_no: null }),
      mocks.entry({ entry_id: 702, revision_count: 0, current_revision_no: null, user_id: 10 }),
    ])
    const wrapper = contentFactory({ missingEntryIds: [] })
    await flushPromises()
    expect(wrapper.findAll('.unfilled-tag')).toHaveLength(2)
  })

  it('回归：「未填写」不影响 修改 / 预览 / 下载 / 删除 入口', async () => {
    mocks.setEntries([mocks.entry({ entry_id: 701, revision_count: 0, current_revision_no: null })])
    const wrapper = contentFactory()
    await flushPromises()
    const texts = wrapper.findAll('button').map((b) => b.text())
    expect(texts).toContain('修改')
    expect(texts).toContain('预览')
    expect(texts).toContain('下载')
    expect(texts).toContain('删除')
  })
})
