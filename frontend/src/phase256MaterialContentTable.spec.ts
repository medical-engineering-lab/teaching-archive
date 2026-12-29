/**
 * Phase 256（2026-12-02 用户截图，材料清单页）：
 *
 * > 将成员状态移到概览中，增加一个表格功能，显示填入的信息 + 佐证材料
 *
 * 两件事：
 * 1. 「成员确认状态」从**材料清单**挪到**概览**页签（档案级状态，和具体材料无关）；
 * 2. 材料清单下方新增**当前选中材料**的内容表：一行一条记录、一列一个字段，
 *    佐证字段出文件名（点了内联预览）—— 不用进填报页、也不用等 soffit 渲染 PDF。
 *
 * 成员状态那半边由 `phase92MemberStatusRelocate.spec.ts` 守（改写后钉概览页签）。
 * 本文件管第 2 件：内容表本身的行列口径与佐证列。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import MaterialContentTable from '@/components/MaterialContentTable.vue'
import type { FormInstance } from '@/api/forms'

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

function instanceOf(
  formType: string,
  fields: Array<{ key: string; label: string; field_type: string }>,
  content: Record<string, unknown>,
): FormInstance {
  return {
    id: 1,
    form: { id: 57, form_no: '79-2', name: '教学改革成果', form_type: formType },
    fields: fields.map((f) => ({ ...f, required: false, sort_order: 0 })),
    content,
  } as unknown as FormInstance
}

const FIELDS_79_2 = [
  { key: 'col1', label: '序号', field_type: 'text' },
  { key: 'col2', label: '成果名称', field_type: 'text' },
  { key: 'col3', label: '作者', field_type: 'text' },
  { key: 'col7', label: '佐证内容', field_type: 'attachment' },
]

function mountTable(instance: FormInstance) {
  return mount(MaterialContentTable, {
    props: { instance },
    global: { plugins: [ElementPlus] },
  })
}

describe('Phase 256 §1 单行表（composite）：一条记录，一列一个字段', () => {
  it('字段值铺成一行；「序号」列不渲染（行号已表达，Phase 253 同口径）', async () => {
    const wrapper = mountTable(
      instanceOf('composite', FIELDS_79_2, {
        col1: '1',
        col2: '教改成果一',
        col3: '张三',
        col7: null,
      }),
    )
    await flushPromises()
    const header = wrapper.find('.el-table__header').text()
    expect(header).toContain('成果名称')
    expect(header).toContain('作者')
    expect(header).toContain('佐证内容')
    expect(header).not.toContain('序号')
    const body = wrapper.find('.el-table__body').text()
    expect(body).toContain('教改成果一')
    expect(body).toContain('张三')
    wrapper.unmount()
  })

  it('空内容 → 一行灰字提示，不渲染空表', async () => {
    const wrapper = mountTable(instanceOf('composite', FIELDS_79_2, {}))
    await flushPromises()
    expect(wrapper.text()).toContain('还没有填写内容')
    expect(wrapper.find('.material-content-table').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('Phase 256 §2 佐证材料：出文件名，点了能预览', () => {
  it('附件单元格显示文件名（不是 dict 字面量）', async () => {
    const wrapper = mountTable(
      instanceOf('composite', FIELDS_79_2, {
        col2: '教改成果一',
        col7: { attachment_id: 91, file_name: '教改佐证.pdf', file_size: 2048 },
      }),
    )
    await flushPromises()
    expect(wrapper.text()).toContain('教改佐证.pdf')
    expect(wrapper.text()).not.toContain('attachment_id')
    expect(wrapper.find('.attach-name').exists()).toBe(true)
    wrapper.unmount()
  })

  it('没传佐证 → 该格是「—」', async () => {
    const wrapper = mountTable(
      instanceOf('composite', FIELDS_79_2, { col2: '教改成果一', col7: null }),
    )
    await flushPromises()
    expect(wrapper.find('.attach-name').exists()).toBe(false)
    expect(wrapper.find('.material-content-table').text()).toContain('—')
    wrapper.unmount()
  })
})

describe('Phase 256 §3 行表（repeating）：多行 + 行号列', () => {
  it('两行数据都渲染，「序号」由行号列承担', async () => {
    const wrapper = mountTable(
      instanceOf(
        'repeating',
        [
          { key: 'col1', label: '序号', field_type: 'text' },
          { key: 'col2', label: '题目', field_type: 'text' },
        ],
        { rows: [{ col1: '1', col2: '论文一' }, { col1: '2', col2: '论文二' }] },
      ),
    )
    await flushPromises()
    const text = wrapper.find('.el-table__body').text()
    expect(text).toContain('论文一')
    expect(text).toContain('论文二')
    // 表头出现**一次**「序号」——那是行号列；字段里的「序号」不再重复渲染（Phase 253 口径）
    const header = wrapper.find('.el-table__header').text()
    expect(header.split('序号').length - 1).toBe(1)
    wrapper.unmount()
  })
})

describe('Phase 256 §4 接线：材料清单切换到哪份材料就显示哪份内容', () => {
  const ENTRY = readFileSync(
    decodeURIComponent(new URL('./components/ArchiveEntryContent.vue', import.meta.url).pathname).replace(
      /^\/+/,
      '',
    ),
    'utf-8',
  ).replace(/\r\n/g, '\n')

  it('选中材料时按 form_instance_id 拉实例，文件材料不拉', () => {
    expect(ENTRY).toContain('loadActiveInstance')
    expect(ENTRY).toContain('getFormInstance(Number(instanceId))')
    expect(ENTRY).toContain('const instanceId = entry?.form_instance_id')
  })

  it('材料清单下方渲染内容表，取不到时给一句提示（不空白）', () => {
    expect(ENTRY).toContain('<MaterialContentTable v-if="activeInstance" :instance="activeInstance" />')
    expect(ENTRY).toContain('该材料为文件材料或还没有填写内容')
    expect(ENTRY).toContain('当前材料：')
  })
})
