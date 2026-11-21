/**
 * Phase 241：重复表「附件列」= 一格一份佐证 PDF。
 *
 * 用户原话（截图是表81 填报页）：
 * > 增加一列佐证内容为上传PDF文件
 *
 * 口径：每行 1 个 / 非必填 / 归档 PDF 显示文件名。
 *
 * ⚠️ jsdom 里 `el-table` 不渲染真实行插槽（`$index` 为空），表格内单元格的
 * 分支断言**只能走源码契约**；取值逻辑抽到 `utils/fieldAttachment.ts` 用单测验。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { readFileSync } from 'node:fs'
import FormRenderer from '@/components/FormRenderer.vue'
import { attachmentRefOf, attachmentSizeText } from '@/utils/fieldAttachment'
import type { FormFieldDef } from '@/api/forms'

function def(key: string, label: string, field_type: string, options?: object): FormFieldDef {
  return { key, label, field_type, options, required: false, sort_order: 0 } as FormFieldDef
}

const FIELDS: FormFieldDef[] = [
  def('col1', '序号', 'text'),
  def('col2', '题目', 'text'),
  def('col8', '佐证内容', 'attachment', { accept: 'application/pdf', max_mb: 20 }),
]

const RENDERER = readFileSync(
  decodeURIComponent(new URL('./components/FormRenderer.vue', import.meta.url).pathname).replace(
    /^\/+/,
    '',
  ),
  'utf-8',
)
const FILL_VIEW = readFileSync(
  decodeURIComponent(new URL('./views/FormFillView.vue', import.meta.url).pathname).replace(
    /^\/+/,
    '',
  ),
  'utf-8',
)

describe('Phase 241：附件单元格取值（纯函数）', () => {
  it('对象形态且 attachment_id 有效 → 原样返回', () => {
    const ref = { attachment_id: 91, file_name: '多模态检索.pdf', file_size: 2048 }
    expect(attachmentRefOf({ col8: ref }, 'col8')).toEqual(ref)
  })

  it('空 / null / 老数据文本 / attachment_id=0 → 视为没有', () => {
    expect(attachmentRefOf({ col8: null }, 'col8')).toBeNull()
    expect(attachmentRefOf({ col8: '论文.pdf' }, 'col8')).toBeNull()
    expect(attachmentRefOf({ col8: { attachment_id: 0 } }, 'col8')).toBeNull()
    expect(attachmentRefOf(undefined, 'col8')).toBeNull()
  })

  it('大小文案：KB 取整最小 1，≥1MB 显示一位小数', () => {
    expect(attachmentSizeText({ attachment_id: 1, file_name: 'a.pdf', file_size: 512 })).toBe(
      '1 KB',
    )
    expect(attachmentSizeText({ attachment_id: 1, file_name: 'a.pdf', file_size: 2048 })).toBe(
      '2 KB',
    )
    expect(
      attachmentSizeText({ attachment_id: 1, file_name: 'a.pdf', file_size: 3 * 1024 * 1024 }),
    ).toBe('3.0 MB')
  })
})

describe('Phase 241：编辑态渲染上传入口', () => {
  it('可编辑 + 有实例 id：空附件格出现「上传 PDF」', () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: FIELDS,
        formType: 'repeating',
        modelValue: { rows: [{ col1: '1', col2: '论文一', col8: null }] },
        editable: true,
        instanceId: 187,
      },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.text()).toContain('上传 PDF')
  })
})

describe('Phase 241：模板分支（源码契约）', () => {
  it('附件列有独立分支：v-if 引用 → 文件名按钮；v-else-if canEdit → 上传；否则「—」', () => {
    expect(RENDERER).toContain("field.field_type === 'attachment'")
    expect(RENDERER).toContain('class="attach-cell"')
    expect(RENDERER).toContain('class="attach-name"')
    expect(RENDERER).toContain('class="attach-upload"')
    expect(RENDERER).toContain('class="attach-empty"')
    expect(RENDERER).toContain('v-else-if="canEdit"')
  })

  it('上传后回写单元格并 emit，提示「记得点保存」', () => {
    expect(RENDERER).toContain('row[field.key] = created')
    expect(RENDERER).toContain('已上传佐证 PDF，记得点「保存」')
  })

  it('替换时带上旧附件 id（后端软删旧行，不把存储撑大）', () => {
    expect(RENDERER).toContain('current?.attachment_id ?? null')
  })

  it('只接受 PDF（accept + 后缀兜底）', () => {
    expect(RENDERER).toContain("input.accept = 'application/pdf,.pdf'")
    expect(RENDERER).toContain("file.name.toLowerCase().endsWith('.pdf')")
  })

  it('填报页（编辑档案弹窗）把实例 id 传给渲染器', () => {
    expect(FILL_VIEW).toContain(':instance-id="instanceId"')
  })
})
