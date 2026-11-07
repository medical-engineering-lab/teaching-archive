/**
 * Phase 175：三栏选表器（`MaintenanceFormPicker`）—— 管理端与「我维护的档案」共用。
 *
 * 这里钉的是「选表规则」本身，两个父组件都不参与：
 * - 主题导航：默认落在第一个还有可选表的主题；切主题不影响已选；
 * - 搜索：跨主题命中，点左栏即退出搜索；
 * - 全选：只加可选行，置灰行（维护中 / 待归档 / 不可配置）永不进已选；
 * - 状态徽标：界面只有四种说法（可配置 / 维护中 / 待归档 / 不可配置）。
 *
 * 快照由后端一次下发，前端不做判重推导 —— 所以这里的 `can_select` 就是唯一依据。
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const SNAPSHOT = {
  themes: [
    { theme_code: 'S1', theme_name: '教学基本建设', total: 2, blocked: 1 },
    { theme_code: 'S3', theme_name: '课程教学', total: 2, blocked: 1 },
  ],
  forms: [
    {
      form_id: 101,
      display_no: 'S1-1',
      form_name: '发展史',
      theme_code: 'S1',
      theme_name: '教学基本建设',
      status: 'UNCONFIGURED',
      can_select: true,
      blocked_reason: null,
    },
    {
      form_id: 102,
      display_no: 'S1-2',
      form_name: '学院历届负责人',
      theme_code: 'S1',
      theme_name: '教学基本建设',
      status: 'IN_PROGRESS',
      can_select: false,
      blocked_reason: null,
    },
    {
      form_id: 103,
      display_no: 'S3-1',
      form_name: '课程开设情况',
      theme_code: 'S3',
      theme_name: '课程教学',
      status: 'FINALIZED_NOT_ARCHIVED',
      can_select: false,
      blocked_reason: null,
    },
    {
      form_id: 104,
      display_no: 'S3-2',
      form_name: '教材建设',
      theme_code: 'S3',
      theme_name: '课程教学',
      status: 'BLOCKED_DATA',
      can_select: false,
      blocked_reason: '该表本学年不适用',
    },
    {
      form_id: 105,
      display_no: 'S3-3',
      form_name: '实践教学',
      theme_code: 'S3',
      theme_name: '课程教学',
      status: 'ARCHIVED',
      can_select: true,
      blocked_reason: null,
    },
  ],
}

const fetchOptions = vi.hoisted(() => vi.fn(async () => SNAPSHOT as unknown))

vi.mock('@/api/maintenance', () => ({
  fetchMaintenanceConfigOptions: fetchOptions,
}))

import MaintenanceFormPicker from '@/components/MaintenanceFormPicker.vue'

function mountPicker(modelValue: number[] = []) {
  return mount(MaintenanceFormPicker, {
    props: { modelValue, teacherId: 7, year: 2026, term: 0 },
    global: { plugins: [ElementPlus] },
  })
}

/** 当前中栏渲染出的编号列表。 */
function visibleNos(wrapper: ReturnType<typeof mountPicker>): string[] {
  return wrapper.findAll('.cfg-forms .el-table__row').map((row) => row.text())
}

/** 某一行里的勾选框（el-table 的行内第一个 checkbox）。 */
function rowCheckbox(wrapper: ReturnType<typeof mountPicker>, index: number) {
  return wrapper.findAll('.cfg-forms .el-table__row')[index].find('input[type="checkbox"]')
}

describe('Phase 175 · 三栏选表器', () => {
  it('默认落在第一个还有可选表的主题，左栏给出「可选 X/Y」', async () => {
    const wrapper = mountPicker()
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('可选 1/2')
    // el-table 的行内容要多等一拍才落 DOM
    await vi.waitFor(() => expect(visibleNos(wrapper).join(' ')).toContain('S1-1'))
    expect(visibleNos(wrapper).join(' ')).not.toContain('S3-1')
  })

  it('切主题换中栏，但不丢已选（跨主题保留）', async () => {
    const wrapper = mountPicker([101])
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()

    // 勾选 S1 主题里的第二张可选表（这里先勾另一张：S3-3 属于 S3）
    const s3 = wrapper.findAll('.cfg-theme').find((b) => b.text().includes('S3'))
    await s3!.trigger('click')
    await wrapper.vm.$nextTick()
    expect(visibleNos(wrapper).join(' ')).toContain('S3-1')

    // 已选清单仍是在 S1 勾的那张
    expect(wrapper.find('.cfg-selected').text()).toContain('发展史')
    expect(wrapper.find('.cfg-selected').text()).toContain('已选 1 张')
  })

  it('搜索跨主题命中，点左栏主题即退出搜索', async () => {
    const wrapper = mountPicker()
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()

    await wrapper.find('.cfg-search input').setValue('实践')
    await wrapper.vm.$nextTick()
    // 跨主题命中：结果里出现 S3 的表，且多出「主题」列内容
    expect(visibleNos(wrapper).join(' ')).toContain('S3-3')
    expect(wrapper.text()).toContain('搜索结果（1）')

    const s1 = wrapper.findAll('.cfg-theme').find((b) => b.text().includes('S1'))
    await s1!.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).not.toContain('搜索结果')
    expect(visibleNos(wrapper).join(' ')).toContain('S1-1')
  })

  it('全选只勾可选行：维护中 / 待归档 / 不可配置一律不进已选', async () => {
    const wrapper = mountPicker()
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()

    const s3 = wrapper.findAll('.cfg-theme').find((b) => b.text().includes('S3'))
    await s3!.trigger('click')
    await wrapper.vm.$nextTick()

    // 表头全选框
    const header = wrapper.find('.cfg-forms thead input[type="checkbox"]')
    await header.setValue(true)
    await wrapper.vm.$nextTick()
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted?.at(-1)?.[0]).toEqual([105])
  })

  it('置灰行不可勾（维护中 / 待归档 / 不可配置）', async () => {
    const wrapper = mountPicker()
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()
    // S1 主题：第 0 行可勾，第 1 行「维护中」置灰
    await vi.waitFor(() => expect(wrapper.findAll('.cfg-row--disabled').length).toBe(1))
    expect(rowCheckbox(wrapper, 0).attributes('disabled')).toBeUndefined()
    expect(rowCheckbox(wrapper, 1).attributes('disabled')).toBeDefined()
  })

  it('状态只用四种说法，且不可配置行透出后端给的原因', async () => {
    const wrapper = mountPicker()
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()
    const s3 = wrapper.findAll('.cfg-theme').find((b) => b.text().includes('S3'))
    await s3!.trigger('click')
    await wrapper.vm.$nextTick()

    const text = wrapper.text()
    expect(text).toContain('可配置')
    expect(text).toContain('待归档')
    expect(text).toContain('不可配置')
    expect(text).toContain('该表本学年不适用')
    for (const legacy of ['未配置', '已归档', '已作废', '数据异常']) {
      expect(text).not.toContain(legacy)
    }
  })

  it('快照里已不受理的已选（不可选 / 不存在）会被清掉', async () => {
    const wrapper = mountPicker([102, 999])
    await vi.waitFor(() => expect(fetchOptions).toHaveBeenCalled())
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toEqual([])
  })

  it('没有配置对象就不拉快照', async () => {
    fetchOptions.mockClear()
    mount(MaintenanceFormPicker, {
      props: { modelValue: [], teacherId: null, year: 2026, term: 0 },
      global: { plugins: [ElementPlus] },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(fetchOptions).not.toHaveBeenCalled()
  })
})
