import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import FormRenderer from './components/FormRenderer.vue'
import RichTextField from '@/components/RichTextField.vue'
import type { FormFieldDef } from '@/api/forms'

/**
 * Phase 208：三张问题表整改后的**实际字段形状**在页面上长什么样。
 *
 * 字段配置的真源在后端（`backend/scripts/seed_forms.py`），这里钉的是渲染契约：
 * 后端下发什么形状，页面就得照着渲染 —— 不能让已经下线的字段（表 77 的 `plan`、
 * 表 21-2 的 `级别/备注`）还在页面上占位，也不能让表 55 继续显示成重复表格。
 *
 * 三条 fixture 就是整改后 API 实际会下发的字段列表。
 */

function def(
  key: string,
  label: string,
  field_type: string,
  options?: Record<string, unknown>,
): FormFieldDef {
  return { key, label, field_type, options, required: false, sort_order: 0 } as FormFieldDef
}

function mountForm(fields: FormFieldDef[], formType: string) {
  return mount(FormRenderer, {
    props: { fields, formType, modelValue: null, editable: false, preview: true },
    global: { plugins: [ElementPlus] },
  })
}

/** 表 77 整改后：只有两张矩阵，没有「图书资料建设计划」 */
const FORM_77_FIELDS: FormFieldDef[] = [
  def('books', '图书资料统计（册数）', 'matrix', {
    columns: ['公共图书', '专业图书', '工具书', '中文图书', '外文图书'],
    rows: ['册数'],
  }),
  def('periodicals', '期刊订阅统计', 'matrix', {
    columns: ['中文-种类', '中文-册数', '外文-种类', '外文-册数'],
    rows: ['合计'],
  }),
]

/** 表 21-2 整改后：四个字段与源表表头逐字一致，没有「级别/备注」 */
const FORM_21_2_FIELDS: FormFieldDef[] = [
  def('project', '科研项目名称', 'text'),
  def('leader', '指导教师', 'text'),
  def('members', '学生名单', 'text'),
  def('period', '起止时间', 'text'),
]

/** 表 55 整改后：doc 型单字段（源表是 1×1 书写框） */
const FORM_55_FIELDS: FormFieldDef[] = [
  def('c1', '毕业实习制度内容', 'textarea', {
    ui_hint: '填写制度、措施及相关要求',
    editor: 'markdown',
    pdf_label_mode: 'hidden',
  }),
]

describe('表单字段形状（Phase 208）', () => {
  it('表 77：两个矩阵区块，不再出现「图书资料建设计划」', () => {
    const wrapper = mountForm(FORM_77_FIELDS, 'composite')
    expect(wrapper.findAll('.matrix-block').length).toBe(2)
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.text()).toContain('图书资料统计（册数）')
    expect(wrapper.text()).toContain('期刊订阅统计')
    expect(wrapper.text()).not.toContain('图书资料建设计划')
    expect(wrapper.text()).not.toContain('思路、目标、措施')
  })

  it('表 21-2：四个真实表头字段，不再出现「级别」「备注」', () => {
    const wrapper = mountForm(FORM_21_2_FIELDS, 'repeating')
    // jsdom 里 el-table 不渲染表头行，所以按**列定义**数：序号 + 4 个字段 = 5 列。
    // 整改前是 7 列（序号 + 6 个字段），多出来的正是「级别」「备注」。
    // 「字段 label 与源表表头逐字一致」是配置层的事，由后端
    // `test_phase208_form_pdf_mapping.py::test_form212_field_set_matches_source_headers` 钉死。
    expect(wrapper.findAllComponents({ name: 'ElTableColumn' }).length).toBe(5)
    const labels = (wrapper.props('fields') as FormFieldDef[]).map((field) => field.label)
    expect(labels).toEqual(['科研项目名称', '指导教师', '学生名单', '起止时间'])
  })

  it('表 55：单文本编辑框，不再是重复表格', () => {
    const wrapper = mountForm(FORM_55_FIELDS, 'doc')
    // `c1` 配了 `editor=markdown` → 走富文本控件（其它 doc 表单字段还是 textarea）
    expect(wrapper.findComponent(RichTextField).exists()).toBe(true)
    expect(wrapper.findAll('textarea').length).toBe(0)
    expect(wrapper.find('.matrix-block').exists()).toBe(false)
    expect(wrapper.findAllComponents({ name: 'ElTableColumn' }).length).toBe(0)
    expect(wrapper.text()).toContain('毕业实习制度内容')
  })
})
