/**
 * Phase 264（2026-12-02 用户裁决，附两张截图：表 77 填报页 304 行 / 材料清单的内容表）：
 *
 * > 所有有表格的地方实现分页每页默认显示 20 行
 *
 * ```text
 * 病象  表 77 导入 304 本书后，填报页一次铺 1500+ 个输入框（首屏 5–7 秒），
 *       材料清单里的内容表同样一屏滚不到头。
 * 定案  统一 `TablePager`（每页 20 行、超过 20 才出现）+ `utils/tablePager` 三个纯函数；
 *       已接入：FormRenderer 重复表 / MaterialContentTable / 材料清单 / 历史记录整档表 / 归档 PDF 表。
 * ```
 *
 * ⚠️ 重复表最容易出错的是**下标**：表格绑的是当页切片，而行内写操作改的是 `rows` 的**全局下标**，
 * 所以模板里必须 `pageOffset + $index`。本文件用"第 2 页改值"的用例把它钉死。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import FormRenderer from '@/components/FormRenderer.vue'
import MaterialContentTable from '@/components/MaterialContentTable.vue'
import TablePager from '@/components/TablePager.vue'
import {
  clampPage,
  DEFAULT_TABLE_PAGE_SIZE,
  pageCount,
  slicePage,
  useTablePageSize,
} from '@/utils/tablePager'
import type { FormFieldDef, FormInstance } from '@/api/forms'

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

function def(key: string, label: string, field_type = 'text'): FormFieldDef {
  return { key, label, field_type, required: false, sort_order: 0 } as FormFieldDef
}

describe('Phase 264 §1 纯函数：每页 20 行', () => {
  it('slicePage 按页切；pageCount 至少 1；clampPage 夹住越界', () => {
    const rows = Array.from({ length: 45 }, (_, i) => i + 1)
    expect(slicePage(rows, 1)).toHaveLength(20)
    expect(slicePage(rows, 1)[0]).toBe(1)
    expect(slicePage(rows, 2)[0]).toBe(21)
    expect(slicePage(rows, 3)).toEqual([41, 42, 43, 44, 45])
    expect(pageCount(0)).toBe(1)
    expect(pageCount(20)).toBe(1)
    expect(pageCount(21)).toBe(2)
    expect(clampPage(9, 45)).toBe(3)
    expect(clampPage(0, 45)).toBe(1)
  })
})

describe('Phase 264 §2 TablePager：Phase 349 起有数据就渲染', () => {
  const factory = (total: number) =>
    mount(TablePager, { props: { total, page: 1 }, global: { plugins: [ElementPlus] } })

  it('0 条才隐藏；1 条起就渲染分页条（Phase 349 用户要求：超过 20 条必须看得到分页）', () => {
    expect(factory(0).find('.table-pager').exists()).toBe(false)
    expect(factory(1).find('.table-pager').exists()).toBe(true)
    expect(factory(20).find('.table-pager').exists()).toBe(true)
  })

  it('21 行一共 2 页，点第 2 页抛 update:page', async () => {
    const wrapper = factory(21)
    expect(wrapper.find('.table-pager').exists()).toBe(true)
    const items = wrapper.findAll('.el-pager li')
    expect(items).toHaveLength(2)
    // 点第 2 页 → 抛 update:page
    await items[1].trigger('click')
    expect(wrapper.emitted('update:page')?.[0]).toEqual([2])
  })
})

describe('Phase 264 §3 重复表（FormRenderer）：一页 20 行，且改的是正确的那一行', () => {
  const FIELDS = [def('col1', '名称')]
  const rowsOf = (n: number) => Array.from({ length: n }, (_, i) => ({ col1: `第${i + 1}本` }))

  function mountTable(content: { rows: Record<string, unknown>[] }) {
    return mount(FormRenderer, {
      props: { fields: FIELDS, formType: 'repeating', modelValue: content, editable: true, instanceId: 1 },
      global: { plugins: [ElementPlus] },
    })
  }

  it('25 行 → 首屏 20 行 + 分页条；第 2 页 5 行', async () => {
    const wrapper = mountTable({ rows: rowsOf(25) })
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(20)
    const pager = wrapper.find('.table-pager')
    expect(pager.exists()).toBe(true)

    await wrapper.findAll('.el-pager li')[1].trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(5)
    wrapper.unmount()
  })

  it('第 2 页改值落到**全局第 21 行**（不是当页第 1 行）', async () => {
    const wrapper = mountTable({ rows: rowsOf(25) })
    await flushPromises()
    await wrapper.findAll('.el-pager li')[1].trigger('click')
    await flushPromises()
    const firstInput = wrapper.find('.el-table__body tbody tr input')
    await firstInput.setValue('改过的书名')
    await flushPromises()
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toBeTruthy()
    const payload = emitted![emitted!.length - 1][0] as { rows: Record<string, unknown>[] }
    expect(payload.rows[20].col1).toBe('改过的书名')
    expect(payload.rows[0].col1).toBe('第1本')
    wrapper.unmount()
  })

  it('「新增一行」自动跳到最后一页（否则点了看不到新行）', async () => {
    const wrapper = mountTable({ rows: rowsOf(20) })
    await flushPromises()
    await wrapper.find('.add-row').trigger('click')
    await flushPromises()
    // 21 行 → 第 2 页，当页 1 行
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(1)
    wrapper.unmount()
  })
})

describe('Phase 264 §4 材料清单内容表也分页', () => {
  const instanceOf = (n: number): FormInstance =>
    ({
      id: 1,
      form: { id: 77, form_no: '77', name: '图书资料', form_type: 'repeating' },
      fields: [def('name', '名称')],
      content: { rows: Array.from({ length: n }, (_, i) => ({ name: `书${i + 1}` })) },
    }) as unknown as FormInstance

  it('25 行 → 首屏 20 行 + 分页条', async () => {
    const wrapper = mount(MaterialContentTable, {
      props: { instance: instanceOf(25) },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(20)
    expect(wrapper.find('.table-pager').exists()).toBe(true)
    wrapper.unmount()
  })

  it('12 行 → 全部显示，但分页条仍渲染（Phase 349：有数据就显示分页）', async () => {
    const wrapper = mount(MaterialContentTable, {
      props: { instance: instanceOf(12) },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(12)
    expect(wrapper.find('.table-pager').exists()).toBe(true)
    wrapper.unmount()
  })
})


/**
 * Phase 265（2026-12-02 用户跟进）：「加个 page-size 的入口」。
 *
 * 每页条数是**全站共享的一份**（`useTablePageSize`，写 sessionStorage —— Phase 349 起不跨会话）：
 * 在表 77 选了 50 条/页，切到材料清单 / 历史记录也还是 50；同一标签页刷新仍记得，
 * 重开浏览器回到默认 20 条/页。
 */
describe('Phase 265 每页条数入口（20 / 50 / 100，全站共享 + 会话内记住）', () => {
  beforeEach(() => {
    useTablePageSize().resetPageSize()
  })

  it('默认 20，可选 20 / 50 / 100，选完写进 sessionStorage', () => {
    const { pageSize, options, setPageSize } = useTablePageSize()
    expect(pageSize.value).toBe(DEFAULT_TABLE_PAGE_SIZE)
    expect([...options]).toEqual([20, 50, 100])
    setPageSize(50)
    expect(pageSize.value).toBe(50)
    expect(sessionStorage.getItem('tams:table-page-size')).toBe('50')
  })

  it('非法值忽略（只有三档可选）', () => {
    const { pageSize, setPageSize } = useTablePageSize()
    setPageSize(37)
    expect(pageSize.value).toBe(20)
  })

  it('分页条里有「条/页」下拉，选 50 会抛 size-change 并把页码夹回范围', async () => {
    const wrapper = mount(TablePager, {
      props: { total: 200, page: 10 },
      global: { plugins: [ElementPlus] },
    })
    // 20 条/页时 10 页；换成 50 条/页只剩 4 页 → 页码应被夹到 4
    // （el-pagination 的「条/页」下拉最终抛的是 `size-change`，不是 v-model）
    const pager = wrapper.findComponent({ name: 'ElPagination' })
    expect(pager.props('pageSizes')).toEqual([20, 50, 100])
    await pager.vm.$emit('size-change', 50)
    expect(wrapper.emitted('update:page')?.at(-1)).toEqual([4])
    expect(useTablePageSize().pageSize.value).toBe(50)
    wrapper.unmount()
  })

  it('表里跟着变：120 行，20 条/页 6 页 → 切 50 条/页 3 页、当页 50 行', async () => {
    const fields = [def('col1', '名称')]
    const rows = Array.from({ length: 120 }, (_, i) => ({ col1: `第${i + 1}本` }))
    const wrapper = mount(FormRenderer, {
      props: { fields, formType: 'repeating', modelValue: { rows }, editable: true, instanceId: 1 },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(20)

    useTablePageSize().setPageSize(50)
    await flushPromises()
    expect(wrapper.findAll('.el-table__body tbody tr')).toHaveLength(50)
    expect(wrapper.findAll('.el-pager li').length).toBeLessThanOrEqual(3)
    wrapper.unmount()
  })
})
