/**
 * Phase 253（2026-12-02 用户截图，表 79-2 教学改革成果）：
 * > 序号自动生成，不需要单独填
 *
 * ```text
 * 重复表（repeating）   Phase 230 就把「序号」列从表格里摘掉了（自增行号代替），
 *                      提交时 `withSerials()` 按行号写回 1..n。
 * 单行表（composite）   一直还是个可编辑输入框 —— 只有一行，序号恒为 1，让人填毫无意义。
 * ```
 *
 * 定案：单行表同样**不渲染「序号」**，值由 `emitFlat()` 统一写 `1`；
 * 挂载时补一次（用户可能只传佐证就保存，或压根没动字段），只读/预览态不补。
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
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

function def(key: string, label: string, field_type: string): FormFieldDef {
  return { key, label, field_type, required: false, sort_order: 0 } as FormFieldDef
}

/** 表 79-2 的真实字段（第 1 个就是「序号」）。 */
const FIELDS: FormFieldDef[] = [
  def('col1', '序号', 'text'),
  def('col2', '成果名称', 'text'),
  def('col7', '佐证内容', 'attachment'),
]

function mountForm(
  modelValue: Record<string, unknown> | null,
  opts: { formType?: string; editable?: boolean } = {},
) {
  return mount(FormRenderer, {
    props: {
      fields: FIELDS,
      formType: opts.formType ?? 'composite',
      modelValue,
      editable: opts.editable ?? true,
      instanceId: 134,
    },
    global: { plugins: [ElementPlus] },
  })
}

function lastEmitted(wrapper: ReturnType<typeof mountForm>): Record<string, unknown> | null {
  const events = wrapper.emitted('update:modelValue')
  if (!events?.length) return null
  return events[events.length - 1][0] as Record<string, unknown>
}

describe('Phase 253 §1 单行表不渲染「序号」输入框', () => {
  it('字段区里没有「序号」这一行（只剩成果名称 / 佐证内容）', async () => {
    const wrapper = mountForm({ col1: null, col2: '成果一', col7: null })
    await flushPromises()
    const labels = wrapper.findAll('.el-form-item__label').map((n) => n.text().trim())
    expect(labels).not.toContain('序号')
    expect(labels).toContain('成果名称')
    expect(labels).toContain('佐证内容')
    wrapper.unmount()
  })
})

describe('Phase 253 §1b 「序 号」这种带空格的写法也要认出来', () => {
  it('label 写成「序 号」同样不给输入框，且照样自动填 1', async () => {
    const fields = [
      def('col1', '序 号', 'text'),
      def('col2', '成果名称', 'text'),
    ]
    const wrapper = mount(FormRenderer, {
      props: { fields, formType: 'composite', modelValue: { col2: '成果一' }, editable: true, instanceId: 1 },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    const labels = wrapper.findAll('.el-form-item__label').map((n) => n.text().trim())
    expect(labels).not.toContain('序 号')
    expect((wrapper.emitted('update:modelValue')?.at(-1)?.[0] as Record<string, unknown>).col1).toBe('1')
    wrapper.unmount()
  })
})

describe('Phase 253 §2 值自动带 1（含「只动别的字段」与「只挂佐证」两条路径）', () => {
  it('挂载就把 col1 补成 "1"（老数据 / 空表单都自动带）', async () => {
    const wrapper = mountForm({ col2: '成果一', col7: null })
    await flushPromises()
    expect(lastEmitted(wrapper)?.col1).toBe('1')
    wrapper.unmount()
  })

  it('改其它字段时序号不会被丢掉', async () => {
    const wrapper = mountForm({ col2: '成果一', col7: null })
    await flushPromises()
    const inputs = wrapper.findAll('input')
    // 第一个可编辑文本框现在就是「成果名称」
    await inputs[inputs.length - 1].setValue('成果二')
    await flushPromises()
    expect(lastEmitted(wrapper)?.col2).toBe('成果二')
    expect(lastEmitted(wrapper)?.col1).toBe('1')
    wrapper.unmount()
  })

  it('已有序号不是 "1"（脏数据）也会被纠正', async () => {
    const wrapper = mountForm({ col1: '9', col2: '成果一', col7: null })
    await flushPromises()
    expect(lastEmitted(wrapper)?.col1).toBe('1')
    wrapper.unmount()
  })

  it('只读态不写（不能顺手改别人的数据）', async () => {
    const wrapper = mountForm({ col2: '成果一', col7: null }, { editable: false })
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    wrapper.unmount()
  })
})

describe('Phase 253 §3 重复表口径不变（自增行号 + withSerials 写回）', () => {
  it('repeating 仍然按行号 1..n 写回，不依赖单行逻辑', async () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: FIELDS,
        formType: 'repeating',
        modelValue: { rows: [{ col1: '9', col2: '论文一', col7: null }] },
        editable: true,
        instanceId: 134,
      },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    const add = wrapper.find('.add-row')
    if (add.exists()) {
      await add.trigger('click')
      const payload = lastEmitted(wrapper) as { rows: Record<string, unknown>[] }
      expect(payload.rows[0].col1).toBe('1')
      expect(payload.rows[1].col1).toBe('2')
    }
    wrapper.unmount()
  })
})
