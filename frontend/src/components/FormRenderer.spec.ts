import { readFileSync } from 'node:fs'

import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import FormRenderer from './FormRenderer.vue'
import RichTextField from './RichTextField.vue'
import type { FormFieldDef } from '@/api/forms'

/**
 * Phase 63 / 84 / 114：断言「是否走富文本分支」。
 * 组件根元素自带状态类 —— 编辑态 `.rich-text-editor.is-wysiwyg` / 只读态 `.rich-text-editor.is-preview`。
 * （Phase 114 由 Vditor 切到 Tiptap，`vditorStub` 替身与 `.vditor-*` 标记一并退役。）
 */

/**
 * FormRenderer 组件测试（Phase 22 前端打磨）。
 * 重点回归 22.7 的多矩阵渲染缺口：表19/77 这类多 matrix 字段必须全部渲染。
 * Phase 63 追加：只有平铺且 `options.editor === 'markdown'` 的字段走富文本。
 */

function def(key: string, label: string, field_type: string, options?: object): FormFieldDef {
  return { key, label, field_type, options, required: false, sort_order: 0 } as FormFieldDef
}

const MATRIX_19_FIELDS: FormFieldDef[] = [
  def('stats_persons', '教师授课人数统计', 'matrix', {
    auto_compute: true,
    columns: ['正高职-人数', '正高职-%', '合计'],
    rows: ['理论课', '实验实习', '合计'],
  }),
  def('stats_hours', '教师授课学时统计', 'matrix', {
    auto_compute: true,
    columns: ['正高职-学时', '正高职-%', '合计-学时'],
    rows: ['理论课', '实验实习', '合计'],
  }),
]

function mountRenderer(
  fields: FormFieldDef[],
  formType: string,
  modelValue: Record<string, unknown> | null,
) {
  return mount(FormRenderer, {
    props: { fields, formType, modelValue, editable: true },
    global: { plugins: [ElementPlus] },
  })
}

describe('FormRenderer', () => {
  it('渲染全部矩阵字段（表19 双矩阵回归）', () => {
    const wrapper = mountRenderer(MATRIX_19_FIELDS, 'matrix', null)
    const blocks = wrapper.findAll('.matrix-block')
    expect(blocks.length).toBe(2)
    expect(wrapper.text()).toContain('教师授课人数统计')
    expect(wrapper.text()).toContain('教师授课学时统计')
  })

  it('auto_compute 矩阵显示系统计算提示与配置（单元格逻辑由 forms.spec 覆盖）', () => {
    // jsdom 中 el-table 不渲染行体，故 DOM 断言仅落在表格之外的稳定结构；
    // 42.9% 等计算结果断言见 src/api/forms.spec.ts 的 computeMatrixCells 用例。
    const wrapper = mountRenderer(MATRIX_19_FIELDS, 'matrix', {
      cells: { '理论课__正高职-人数': '3', '理论课__正高职-学时': '4' },
    })
    expect(wrapper.text()).toContain('合计与百分比由系统自动计算，只需填写基础数字')
    // 列头在 el-table 内（jsdom 不渲染行体/表头），列定义断言由 forms.spec 的
    // matrixOptions/computeMatrixCells 用例与后端 seed 测试覆盖
  })

  it('只读渲染**不出现「给填写者的提示」**（2026-10-16 审核弹窗反馈）', () => {
    // 用户截图：审核比对里满屏灰字「数值」被当成了数据 —— 真相是 `el-input` 的
    // `placeholder` 在 `disabled` 下**仍然渲染**；同一处还有「只须填写基础数字」那句提示。
    // 审核人根本改不了内容，这两样都是噪音 → 只读一律不显示。单独立一条钉住。
    const readonly = mount(FormRenderer, {
      props: { fields: MATRIX_19_FIELDS, formType: 'matrix', modelValue: null, editable: false },
      global: { plugins: [ElementPlus] },
    })
    expect(readonly.text()).not.toContain('合计与百分比由系统自动计算')
    const editable = mount(FormRenderer, {
      props: { fields: MATRIX_19_FIELDS, formType: 'matrix', modelValue: null, editable: true },
      global: { plugins: [ElementPlus] },
    })
    expect(editable.text()).toContain('合计与百分比由系统自动计算')
  })

  it('只读渲染的单元格**不带占位文案**（`数值` 只能出现在可编辑态）', () => {
    // ⚠️ jsdom 里 `el-table` 不渲染行体 → 单元格属性只能查**源码**（本仓既有做法）。
    // 钉住：placeholder 必须**条件化**，且不许退回写死的 `placeholder="数值"`。
    const fileUrl = new URL('./FormRenderer.vue', import.meta.url)
    const source = readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
    expect(source).toContain(":placeholder=\"editable ? '数值' : ''\"")
    expect(source, '不许退回写死占位').not.toContain('placeholder="数值"')
  })

  it('重复表：新增一行 emits rows，行数提示同步', async () => {
    const fields = [def('name', '姓名', 'text'), def('tenure', '起止年月', 'text')]
    const wrapper = mountRenderer(fields, 'repeating', null)
    expect(wrapper.text()).toContain('共 0 行')
    await wrapper.findAll('button').find((b) => b.text() === '新增一行')!.trigger('click')
    const emitted = wrapper.emitted('update:modelValue')!
    const last = emitted[emitted.length - 1][0] as { rows: unknown[] }
    expect(last.rows.length).toBe(1)
    expect(wrapper.text()).toContain('共 1 行')
  })

  it('字段未配置时显示空态防御', () => {
    const wrapper = mountRenderer([], 'doc', null)
    expect(wrapper.text()).toContain('该表未配置字段')
  })

  it('composite 表矩阵与平铺字段并存渲染（表77 回归）', () => {
    const fields = [
      ...MATRIX_19_FIELDS.map((f) => ({ ...f })),
      def('plan', '思路、目标、措施', 'textarea'),
    ]
    const wrapper = mountRenderer(fields, 'composite', null)
    expect(wrapper.findAll('.matrix-block').length).toBe(2)
    expect(wrapper.text()).toContain('思路、目标、措施')
  })

  // ------------------------- Phase 63 / 84：结构化富文本 ------------------------- //
  it('平铺字段配置 editor=markdown 时走富文本分支', () => {
    const fields = [def('history', '创建、发展、主要大事迹', 'textarea', { editor: 'markdown' })]
    const wrapper = mountRenderer(fields, 'doc', { history: '# 发展' })
    expect(wrapper.findComponent(RichTextField).exists()).toBe(true)
    expect(wrapper.find('.rich-text-editor.is-wysiwyg').exists()).toBe(true)
  })

  it('未配置 markdown 的平铺字段仍走普通 textarea', () => {
    const fields = [def('summary', '教学检查总结', 'textarea')]
    const wrapper = mountRenderer(fields, 'doc', { summary: '纯文本' })
    expect(wrapper.findComponent(RichTextField).exists()).toBe(false)
    expect(wrapper.find('.rich-text-editor.is-wysiwyg').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(true)
  })

  it('重复表行内单元格即使配了 markdown 也不启用富文本（关键回归）', () => {
    const fields = [def('name', '姓名', 'text'), def('content', '内容', 'textarea', { editor: 'markdown' })]
    const wrapper = mountRenderer(fields, 'repeating', null)
    // 重复表走 el-table，单元格不渲染富文本编辑器
    expect(wrapper.findComponent(RichTextField).exists()).toBe(false)
    expect(wrapper.find('.rich-text-editor.is-wysiwyg').exists()).toBe(false)
  })

  it('矩阵单元格即使配了 markdown 也不启用富文本（关键回归）', () => {
    const fields = [
      def('stats', '统计', 'matrix', {
        columns: ['合计'],
        rows: ['行1'],
        editor: 'markdown',
      }),
    ]
    const wrapper = mountRenderer(fields, 'matrix', { cells: { 行1__合计: '1' } })
    expect(wrapper.findComponent(RichTextField).exists()).toBe(false)
    expect(wrapper.find('.rich-text-editor.is-wysiwyg').exists()).toBe(false)
  })

  it('只读态富文本字段渲染只读实例（Tiptap readonly）而非编辑器', () => {
    const fields = [def('history', '发展史', 'textarea', { editor: 'markdown' })]
    const wrapper = mount(FormRenderer, {
      props: { fields, formType: 'doc', modelValue: { history: '# 发展' }, editable: false },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.findComponent(RichTextField).exists()).toBe(true)
    expect(wrapper.find('.rich-text-editor.is-preview').exists()).toBe(true)
    expect(wrapper.find('.rich-text-editor.is-wysiwyg').exists()).toBe(false)
  })
})
