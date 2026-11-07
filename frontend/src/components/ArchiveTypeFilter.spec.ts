/**
 * Phase 178：`ArchiveTypeFilter` —— 三段类型筛选的组件契约。
 *
 * 这个组件是「弱入口」的替代品：原先管理端那个 `el-select` 没设 placeholder，
 * 空值显示「请选择」，用户看不出这里能按类型筛。改成三段按钮后：
 *
 * ```text
 * 全部 (12) | 维护档案 (9) | 项目档案 (3)
 * ```
 *
 * 边界：**只负责 UI** —— 不请求接口、不查询、不分页、不分组，只 `emit`。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import ArchiveTypeFilter from '@/components/ArchiveTypeFilter.vue'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveTypeFilter, {
    props: { modelValue: 'all', ...props },
  })
}

/** 三段的可见文本（含括号计数）。 */
function labels(wrapper: ReturnType<typeof factory>): string[] {
  return wrapper.findAll('[role="tab"]').map((b) => b.text().replace(/\s+/g, ' '))
}

describe('Phase 178：ArchiveTypeFilter', () => {
  it('渲染三段，顺序为 全部 / 维护档案 / 项目档案', () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('[role="tab"]')
    expect(buttons).toHaveLength(3)
    expect(buttons.map((b) => b.attributes('data-type'))).toEqual(['all', 'personal', 'project'])
    expect(labels(wrapper)).toEqual(['全部', '维护档案', '项目档案'])
  })

  it('不传 counts 时不渲染括号（不是 (0)、也不是 (undefined)）', () => {
    const wrapper = factory()
    const text = wrapper.text()
    expect(text).not.toContain('(')
    expect(text).not.toContain('undefined')
    expect(wrapper.findAll('.archive-type-filter__count')).toHaveLength(0)
  })

  it('传 counts 时三段各自显示计数（含 0）', () => {
    const wrapper = factory({ counts: { all: 12, personal: 9, project: 0 } })
    expect(labels(wrapper)).toEqual(['全部 (12)', '维护档案 (9)', '项目档案 (0)'])
  })

  it('点击某一段 emit update:modelValue', async () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('[role="tab"]')
    await buttons[1].trigger('click')
    await buttons[2].trigger('click')
    expect(wrapper.emitted('update:modelValue')).toEqual([['personal'], ['project']])
  })

  it('选中态用 aria-selected + .is-active 标出（默认 all）', () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('[role="tab"]')
    expect(buttons[0].attributes('aria-selected')).toBe('true')
    expect(buttons[0].classes()).toContain('is-active')
    expect(buttons[1].attributes('aria-selected')).toBe('false')
    expect(buttons[1].classes()).not.toContain('is-active')

    const project = factory({ modelValue: 'project' })
    const projectButtons = project.findAll('[role="tab"]')
    expect(projectButtons[2].attributes('aria-selected')).toBe('true')
    expect(projectButtons.map((b) => b.classes().includes('is-active'))).toEqual([
      false,
      false,
      true,
    ])
  })

  it('按钮是 button[type=button]（不触发表单提交）', () => {
    const wrapper = factory()
    for (const button of wrapper.findAll('[role="tab"]')) {
      expect(button.element.tagName).toBe('BUTTON')
      expect(button.attributes('type')).toBe('button')
    }
  })
})
