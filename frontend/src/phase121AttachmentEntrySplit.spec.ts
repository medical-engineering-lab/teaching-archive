/**
 * Phase 121 曾钉「填报页附件区块的两条通道（任务附件 / 原表 attachment 字段）」；
 * **Phase 154 第 2 批已把整块附件从填报页下线** ——
 *
 * 产品模型只剩两类材料：
 * - **在线表格材料**：只有表格字段，填报页不再有「任务附件」；
 * - **文件材料**：一份材料 = 一个文件，在材料清单里「上传 / 替换」，不走填报页。
 *
 * 因此原 c1–c4（两条通道都渲染附件区块）与 d1–d3（原表 attachment 字段映射不许删）
 * 的断言**随功能删除而失效**——属【用例过时】，不是删断言：本文件改写为「已下线」守卫，
 * 谁再把附件区加回填报页，这里就会红。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  // ⚠️ 显式标注返回类型：否则空数组字面量被推断成 `never[]`，`mockResolvedValueOnce` 会拒绝对象
  getInstance: vi.fn(async (): Promise<Record<string, unknown>> => ({})),
  saveDraft: vi.fn(async () => ({
    instance_id: 187,
    editable: true,
    warnings: [],
    revision_no: 1,
  })),
  listPdfs: vi.fn(async (): Promise<unknown[]> => []),
  reviewers: vi.fn(async () => ({ has_reviewer: false })),
  push: vi.fn(async () => undefined),
  notifyError: vi.fn(),
}))

vi.mock('@/api/forms', () => ({
  getFormInstance: mocks.getInstance,
  saveFormDraft: mocks.saveDraft,
  listFormPdfs: mocks.listPdfs,
  downloadFormPdf: vi.fn(async () => undefined),
  downloadFormPdfRendered: vi.fn(async () => undefined),
  previewFormPdf: vi.fn(async () => undefined),
  generateFormPdf: vi.fn(async () => ({ pdf_no: 'P1' })),
}))

vi.mock('@/api/admin', () => ({ submitTaskItem: vi.fn(async () => ({})) }))

vi.mock('@/api/archiveEntries', () => ({
  getArchiveEntry: vi.fn(async () => ({ can_delete: false, delete_mode: 'deny' })),
  deleteArchiveEntry: vi.fn(async () => ({})),
}))

vi.mock('@/api/business', () => ({ fetchMyReviewers: mocks.reviewers }))
vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 9 }, roles: [], hasPermission: () => false }),
}))
vi.mock('@/components/FormRenderer.vue', () => ({
  default: { template: '<div class="form-stub" />' },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { instanceId: '187' }, query: {} }),
  useRouter: () => ({ push: mocks.push }),
  onBeforeRouteLeave: () => undefined,
}))

import FormFillView from '@/views/FormFillView.vue'

const BASE = {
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
} as const

function mountFill() {
  return mount(FormFillView, { global: { plugins: [ElementPlus] } })
}

function instanceOf(overrides: Record<string, unknown>) {
  return { ...BASE, content: {}, ...overrides }
}

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/**
 * 去掉注释再断言 —— 组件 JSDoc 会**文档化**旧符号（「这里不再有 attachmentSections」），
 * 裸断言会把这类说明文字当成实现而误红。
 */
function code(rel: string): string {
  return source(rel)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockClear())
  // ⚠️ 每次返回**新对象**：FormFillView 的 `content.value = data.content` 不做拷贝
  mocks.getInstance.mockImplementation(async () => instanceOf({}))
})

describe('Phase 154 第 2 批：填报页**没有任何附件区**', () => {
  it('即便原表带 `attachment` 字段，也不渲染附件区块 / 上传按钮 / 允许类型提示', async () => {
    mocks.getInstance.mockImplementation(async () =>
      instanceOf({
        fields: [
          { key: 'f1', label: '字段一', field_type: 'text' },
          { key: 'att1', label: '教学任务书原件', field_type: 'attachment' },
        ],
      }),
    )
    const wrapper = mountFill()
    await flushPromises()

    expect(wrapper.findAll('.attachment-block')).toHaveLength(0)
    expect(wrapper.findAll('.attachment-label')).toHaveLength(0)
    const text = wrapper.text()
    expect(text).not.toContain('任务附件')
    expect(text).not.toContain('上传附件')
    // 附件卡片头部的「允许：pdf / doc(x)…」提示随之消失
    expect(text).not.toContain('允许：pdf')
  })

  it('任务通道（`archive_id` 为空）同样没有附件区 —— 通道差异不再影响填报页', async () => {
    mocks.getInstance.mockImplementation(async () => instanceOf({ archive_id: null }))
    const wrapper = mountFill()
    await flushPromises()
    expect(wrapper.findAll('.attachment-block')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('任务附件')
  })
})

describe('Phase 154：附件相关的脚本 / 常量 / 接口一律不许回流（源码反向断言）', () => {
  it('FormFillView 不再有附件区块的任何实现', () => {
    const raw = code('./views/FormFillView.vue')
    for (const banned of [
      'attachmentSections',
      'attachmentFields',
      'onUploadAttachment',
      'onDeleteAttachment',
      'attachmentsOf',
      'triggerUpload',
      'GENERAL_ATTACHMENT_KEY',
      '__task_attachment__',
    ]) {
      expect(raw).not.toContain(banned)
    }
  })

  it('填报页不再从 API 层引附件函数（模块里也已没有它们）', () => {
    const view = code('./views/FormFillView.vue')
    const api = code('./api/forms.ts')
    for (const name of [
      'listFormAttachments',
      'uploadFormAttachment',
      'deleteFormAttachment',
      'downloadFormAttachment',
    ]) {
      expect(view).not.toContain(name)
      expect(api).not.toContain(`export async function ${name}`)
    }
    // 归档件的预览 / 下载仍在（DR-008：按当前内容即时渲染）
    // Phase 156：`previewFormPdf` 拆成「只取数」的 `fetchFormPdfBlob`（弹窗由 usePdfPreview 统一）
    expect(view).toContain('fetchFormPdfBlob')
    expect(view).toContain('downloadFormPdfRendered')
  })
})
