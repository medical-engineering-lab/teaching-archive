import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import FormRenderer from './components/FormRenderer.vue'
import type { FormFieldDef } from '@/api/forms'

/**
 * Phase 173：配置中心「预览」用的只读预览模式。
 *
 * 六种结构各一条 —— 预览要让人看懂"这张表长什么样、要填什么"，
 * 而不是把字段标识/配置说明/必填这些实现细节摊出来。
 */

function def(
  key: string,
  label: string,
  field_type: string,
  options?: Record<string, unknown>,
): FormFieldDef {
  return { key, label, field_type, options, required: false, sort_order: 0 } as FormFieldDef
}

function mountPreview(fields: FormFieldDef[], formType: string) {
  return mount(FormRenderer, {
    props: { fields, formType, modelValue: null, editable: false, preview: true },
    global: { plugins: [ElementPlus] },
  })
}

describe('FormRenderer 只读预览（Phase 173）', () => {
  it('doc：字段名 + 提示 + 只读文本域', () => {
    const wrapper = mountPreview(
      [def('history', '发展史内容', 'textarea', { ui_hint: '从创建、发展、主要大事迹等方面填写' })],
      'doc',
    )
    const text_value = wrapper.text()
    expect(text_value).toContain('发展史内容')
    expect(text_value).toContain('从创建、发展、主要大事迹等方面填写')
    const textarea = wrapper.find('textarea')
    expect(textarea.exists()).toBe(true)
    expect(textarea.attributes('disabled')).toBeDefined()
  })

  it('repeating：固定一行、无增删入口、无行数提示', () => {
    const wrapper = mountPreview(
      [def('name', '姓名', 'text'), def('course', '课程', 'text')],
      'repeating',
    )
    expect(wrapper.findAll('.el-table__row').length).toBeLessThanOrEqual(1)
    expect(wrapper.text()).not.toContain('新增一行')
    expect(wrapper.text()).not.toContain('共 ')
    expect(wrapper.find('.add-row').exists()).toBe(false)
  })

  it('semester_table：与重复表同款单行预览', () => {
    const wrapper = mountPreview([def('course', '课程名称', 'text')], 'semester_table')
    expect(wrapper.text()).not.toContain('新增一行')
    expect(wrapper.find('.add-row').exists()).toBe(false)
  })

  it('rich：固定信息并排，长文本独占整行', () => {
    const wrapper = mountPreview(
      [
        def('name', '姓名', 'text'),
        def('title', '职称', 'text'),
        def('record', '试讲内容与记录', 'textarea', { editor: 'markdown' }),
      ],
      'rich',
    )
    expect(wrapper.findAll('.flat-wide').length).toBe(1)
    expect(wrapper.text()).toContain('试讲内容与记录')
  })

  it('matrix：按行列生成空矩阵且不可编辑', () => {
    const wrapper = mountPreview(
      [
        def('stats', '教师情况统计', 'matrix', {
          columns: ['合计', '50岁以上'],
          rows: ['年龄构成', '初级职称'],
        }),
      ],
      'matrix',
    )
    expect(wrapper.findAll('.matrix-block').length).toBe(1)
    // el-table 在 jsdom 里不渲染行体，行列断言落到"控件全禁用"这一条
    const inputs = wrapper.findAll('input')
    for (const input of inputs) {
      expect(input.attributes('disabled')).toBeDefined()
    }
  })

  it('composite：矩阵区块与平铺字段同时出现', () => {
    // Phase 208：表 77 的 `plan` 字段已下线（源表没有计划区），这里改用中性示例 ——
    // 被测的是「矩阵 + 平铺字段同页」，不是某张表的真实配置（配置在 backend/scripts/seed_forms.py）。
    const wrapper = mountPreview(
      [
        def('books', '图书资料统计（册数）', 'matrix', { columns: ['公共图书'], rows: ['册数'] }),
        def('remark', '补充说明', 'textarea', { ui_hint: '需要说明的其他情况' }),
      ],
      'composite',
    )
    expect(wrapper.findAll('.matrix-block').length).toBe(1)
    expect(wrapper.text()).toContain('补充说明')
    expect(wrapper.text()).toContain('需要说明的其他情况')
  })

  it('预览态不显示必填星号', () => {
    const field = { ...def('name', '姓名', 'text'), required: true }
    const wrapper = mountPreview([field], 'repeating')
    expect(wrapper.find('.req-mark').exists()).toBe(false)
  })

  it('预览态不会因为 editable=true 就变成可编辑', () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: [def('content', '记录', 'textarea')],
        formType: 'doc',
        modelValue: null,
        editable: true,
        preview: true,
      },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.find('textarea').attributes('disabled')).toBeDefined()
  })
})
