import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import FormRenderer from './components/FormRenderer.vue'
import type { FormFieldDef } from '@/api/forms'

/**
 * Phase 230：字段取值约束在**页面上的形状**。
 *
 * 用户口径（贴的是表 7 硕士生导师填写区）：「系统中这些内容都需要做限定不然容易填错」——
 * 截图现场是 `性别` 自由文本、`出生年月` 一行 `1990-1-1` 一行 `1900000000`、
 * `职称`/`最后学历` 手打、`起止时间` 无任何格式提示、`序号` 与自增行号重复且可编辑。
 *
 * 后端真源在 `backend/app/core/form_field_constraints.py`（播种 + 存量迁移 + 校验共用），
 * 这里钉渲染契约：下发 `select` 就得是下拉、下发 `date` 就得是日期选择器、
 * 下发 `number` 就得是数字框、`options.placeholder` 要落到输入框上、
 * `options.choices` 要变成选项。
 *
 * 注：jsdom 里 `el-table` 不渲染行单元格，所以「控件形状」用平铺表单（doc 表）验证 ——
 * 两种模式共用同一套 `field_type` 分支；重复表特有的「序号只读」用提交载荷 + 源码守住。
 */

function def(
  key: string,
  label: string,
  field_type: string,
  options?: Record<string, unknown>,
): FormFieldDef {
  return { key, label, field_type, options, required: false, sort_order: 0 } as FormFieldDef
}

const GENDERS = ['男', '女']
const TITLES = ['教授', '副教授', '讲师']
const PERIOD_HINT = '格式：2020-09 至 2024-06（在任填「至今」，可只写年月）'
// Phase 337：出生年月由 date 改为「text + 只到年月」（用户：「出生日期到月就可以」）
const BIRTH_PATTERN = '^\\d{4}[.\\-/](0?[1-9]|1[0-2])$'
const BIRTH_HINT = '格式：1971.02（只到年月）'

const FLAT_FIELDS: FormFieldDef[] = [
  def('gender', '性别', 'select', { choices: GENDERS }),
  def('birth', '出生年月', 'text', { pattern: BIRTH_PATTERN, placeholder: BIRTH_HINT }),
  def('title', '职称', 'select', { choices: TITLES }),
  def('tenure', '起止时间', 'text', { pattern: '^\\d{4}$', placeholder: PERIOD_HINT }),
  def('graduates', '毕业生数', 'number'),
]

const FLAT_VALUE = {
  gender: '男',
  birth: '1990.01',
  title: '副教授',
  tenure: '',
  graduates: 2,
}

/** 表 7 v1 收紧后的字段形状（与库里 `version_id=12` 实际下发一致） */
const FORM_7_FIELDS: FormFieldDef[] = [
  def('col1', '序号', 'text'),
  def('col2', '姓名', 'text'),
  def('col3', '性别', 'select', { choices: GENDERS }),
  def('col4', '出生年月', 'text', { pattern: BIRTH_PATTERN, placeholder: BIRTH_HINT }),
  def('col5', '职称', 'select', { choices: TITLES }),
  def('col6', '最后学历', 'select', { choices: ['博士', '硕士', '本科'] }),
  def('col7', '起止时间', 'text', { placeholder: PERIOD_HINT }),
  def('col8', '毕业生数', 'number'),
]

function mountForm(
  fields: FormFieldDef[],
  formType: string,
  modelValue: Record<string, unknown> | null,
  editable = true,
) {
  return mount(FormRenderer, {
    props: { fields, formType, modelValue, editable, preview: false },
    global: { plugins: [ElementPlus] },
  })
}

describe('字段取值约束（Phase 230）', () => {
  it('枚举字段渲染成下拉，选项来自 options.choices', () => {
    const wrapper = mountForm(FLAT_FIELDS, 'doc', FLAT_VALUE)
    const selects = wrapper.findAllComponents({ name: 'ElSelect' })
    expect(selects.length).toBe(2)
    expect(selects[0].props('modelValue')).toBe('男')
    const options = selects[0].findAllComponents({ name: 'ElOption' }).map((o) => o.props('value'))
    expect(options).toEqual(GENDERS)
  })

  it('出生年月只到年月（文本框 + 格式提示，不再有日期选择器），毕业生数是数字框', () => {
    const wrapper = mountForm(FLAT_FIELDS, 'doc', FLAT_VALUE)
    // Phase 337：date 控件会把「日」逼出来（渲染成 1990-01-01），已改为 text + pattern
    expect(wrapper.findAllComponents({ name: 'ElDatePicker' }).length).toBe(0)

    const birthInput = wrapper.find(`input[placeholder="${BIRTH_HINT}"]`)
    expect(birthInput.exists()).toBe(true)
    expect((birthInput.element as HTMLInputElement).value).toBe('1990.01')

    const numbers = wrapper.findAllComponents({ name: 'ElInputNumber' })
    expect(numbers.length).toBe(1)
    expect(numbers[0].props('modelValue')).toBe(2)
  })

  it('有固定写法的文本字段把格式要求挂成 placeholder', () => {
    const wrapper = mountForm(FLAT_FIELDS, 'doc', FLAT_VALUE)
    const hinted = wrapper
      .findAll('input')
      .filter((input) => (input.attributes('placeholder') ?? '').includes('2020-09'))
    expect(hinted.length).toBe(1)
    expect(hinted[0].attributes('placeholder')).toBe(PERIOD_HINT)
  })

  it('重复表不再出现第二个「序号」列，提交时按行号自动写回', async () => {
    const wrapper = mountForm(FORM_7_FIELDS, 'repeating', {
      rows: [{ col1: '9', col2: '张三', col3: '男', col8: 2 }],
    })

    // 8 个字段里有 1 个是「序号」→ 列 = 自增行号 1 + 字段 7 + 操作 1 = 9
    // （整改前是 10：两个「序号」并排）
    expect(wrapper.findAllComponents({ name: 'ElTableColumn' }).length).toBe(9)

    await wrapper.find('.add-row').trigger('click')
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toBeTruthy()
    const payload = emitted![emitted!.length - 1][0] as { rows: Record<string, unknown>[] }
    expect(payload.rows.length).toBe(2)
    // 原来那行填的是 9，提交时被行号纠正（PDF 的「序号」照样有值）
    expect(payload.rows[0].col1).toBe('1')
    expect(payload.rows[1].col1).toBe('2')
  })
})
