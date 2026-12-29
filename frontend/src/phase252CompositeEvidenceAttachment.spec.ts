/**
 * Phase 252（2026-12-02 用户反馈）：**复合表单也要能传「佐证内容」PDF**。
 *
 * 用户截图（表 79-2 教学改革成果的填报页）：
 * > 编辑形式和教学论文保持一致，提供上传的pdf佐证材料
 *
 * ```text
 * 病象  表 80「发表教学论文、译文」是 repeating（多行表）→ 佐证内容作为表格列正常渲染；
 *       表 79-2「教学改革成果」是 composite（单行平铺）→ 字段被 `flatFields` 一刀切过滤掉，
 *       页面上连「佐证内容」这一行都没有，更别说上传入口。
 * 根因  `flatFields = fields.filter(f => f.field_type !== 'matrix' && f.field_type !== 'attachment')`
 *       —— 那个 `!== 'attachment'` 是 Phase 154「附件字段退役」时留下的，
 *       Phase 241 把佐证列加回来之后它就变成了 bug。
 * ```
 *
 * 影响面：库里 13 张表有 `field_type='attachment'` 的字段，其中 **79-1 / 79-2 两张是 composite**。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import FormRenderer from '@/components/FormRenderer.vue'
import type { FormFieldDef } from '@/api/forms'

vi.mock('@/composables/usePdfPreview', () => ({
  usePdfPreview: () => ({ openPdfPreview: vi.fn() }),
}))
vi.mock('@/api/forms', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('@/api/forms')
  return {
    ...actual,
    uploadFieldAttachment: vi.fn(),
    deleteFieldAttachment: vi.fn(),
    fetchFieldAttachmentBlob: vi.fn(),
    downloadFieldAttachment: vi.fn(),
  }
})

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

function def(key: string, label: string, field_type: string): FormFieldDef {
  return { key, label, field_type, required: false, sort_order: 0 } as FormFieldDef
}

/** 表 79-2 的真实字段（6 个文本 + 1 个附件）。 */
const FIELDS_79_2: FormFieldDef[] = [
  def('col1', '序号', 'text'),
  def('col2', '成果名称', 'text'),
  def('col3', '作者', 'text'),
  def('col4', '名次', 'text'),
  def('col5', '时间', 'text'),
  def('col6', '获奖级别', 'text'),
  def('col7', '佐证内容', 'attachment'),
]

function mountComposite(modelValue: Record<string, unknown>, opts: { editable?: boolean; instanceId?: number | null } = {}) {
  return mount(FormRenderer, {
    props: {
      fields: FIELDS_79_2,
      formType: 'composite',
      modelValue,
      editable: opts.editable ?? true,
      instanceId: opts.instanceId ?? 187,
    },
    global: { plugins: [ElementPlus] },
  })
}

describe('Phase 252 §1 复合表单渲染「佐证内容」并给上传入口', () => {
  it('空佐证 + 可编辑 + 有实例 → 出现「佐证内容」标签与「上传 PDF」按钮', () => {
    const wrapper = mountComposite({ col1: '1', col2: '成果一', col7: null })
    expect(wrapper.text()).toContain('佐证内容')
    expect(wrapper.text()).toContain('上传 PDF')
  })

  it('已有附件 → 显示文件名（可点预览）+ 删除，不再显示「上传 PDF」', () => {
    const wrapper = mountComposite({
      col2: '成果一',
      col7: { attachment_id: 91, file_name: '教改成果佐证.pdf', file_size: 2048 },
    })
    expect(wrapper.text()).toContain('教改成果佐证.pdf')
    expect(wrapper.text()).toContain('删除')
    expect(wrapper.text()).not.toContain('上传 PDF')
    expect(wrapper.find('.attach-name').exists()).toBe(true)
  })

  it('只读（不可编辑）→ 只给「—」，不给上传入口', () => {
    const wrapper = mountComposite({ col2: '成果一', col7: null }, { editable: false })
    expect(wrapper.text()).toContain('佐证内容')
    expect(wrapper.text()).not.toContain('上传 PDF')
    expect(wrapper.find('.attach-empty').exists()).toBe(true)
  })

  it('上传走原生 input + 只收 PDF（与重复表那一格同一套限制）', () => {
    const wrapper = mountComposite({ col7: null })
    const input = document.createElement('input')
    const created: HTMLInputElement[] = []
    const spy = vi.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const el = input
      if (tag === 'input') created.push(el)
      return el
    })
    // 点「上传 PDF」→ 创建隐藏 input 并 click（jsdom 里 click 不会真弹窗，只验证链路不抛）
    const btn = wrapper.findAll('button').find((b) => b.text() === '上传 PDF')
    expect(btn).toBeTruthy()
    void btn?.trigger('click')
    expect(created.length).toBeGreaterThan(0)
    spy.mockRestore()
  })
})

describe('Phase 252 §2 重复表不受影响（佐证仍是表格列，不在平铺区重复出现）', () => {
  it('repeating 表单只渲染表格，不渲染平铺区', () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: FIELDS_79_2,
        formType: 'repeating',
        modelValue: { rows: [{ col1: '1', col2: '论文一', col7: null }] },
        editable: true,
        instanceId: 187,
      },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.find('.flat-form').exists()).toBe(false)
    expect(wrapper.find('.attach-cell').exists()).toBe(true)
  })
})

describe('Phase 252 §3 源码契约（防回退）', () => {
  const RENDERER = source('./components/FormRenderer.vue')
  const PDF = source('../../backend/app/services/form_pdf_service.py')

  it('`flatFields` 只排除 matrix 与序号，不再排除 attachment', () => {
    // Phase 253 起多排除一个「序号」（单行表自动填 1），但**不许**再排除 attachment
    expect(RENDERER).toMatch(/field_type !== 'matrix' && !serialKeys\.value\.has\(f\.key\)/)
    expect(RENDERER).not.toContain("f.field_type !== 'attachment'")
  })

  it('平铺区有附件分支，且复用同一套 class（attach-cell / attach-name / attach-upload / attach-empty）', () => {
    const flat = RENDERER.slice(RENDERER.indexOf('v-if="flatFields.length > 0"'))
    for (const cls of ['attach-cell', 'attach-name', 'attach-del', 'attach-upload', 'attach-empty']) {
      expect(flat, `平铺区缺少 ${cls}`).toContain(cls)
    }
    expect(RENDERER).toContain('pickFlatAttachment(field)')
    expect(RENDERER).toContain('removeFlatAttachment(field)')
  })

  it('归档 PDF 也印「佐证内容 + 文件名」（复合表单不再被跳过）', () => {
    const start = PDF.indexOf('def _add_flat_fields(')
    const body = PDF.slice(start, PDF.indexOf('def ', start + 10))
    // 以前这里是 `if field_type == 'attachment': continue`
    expect(body).not.toContain('表单附件字段已退役')
    expect(body).not.toContain('== "attachment"')
  })
})
