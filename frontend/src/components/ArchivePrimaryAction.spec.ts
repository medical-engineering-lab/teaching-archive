/**
 * Phase 67：`ArchivePrimaryAction` —— 顶部**唯一**主操作按钮的组件契约。
 *
 * 口径见 `docs/phase67-archive-detail-ia-v2.md` §3：档案类型 · 状态 · 编号 后面
 * **只有一个**按钮，不再有「更多 ▾」下拉。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import ArchivePrimaryAction from '@/components/ArchivePrimaryAction.vue'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchivePrimaryAction, {
    props: { action: null, ...props },
    global: { plugins: [ElementPlus] },
  })
}

describe('ArchivePrimaryAction（Phase 67）', () => {
  it('action 为 null → 不渲染任何按钮（顶部只留标题与状态）', () => {
    const wrapper = factory()
    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
  })

  it('渲染**只有一个**按钮，文案取 action.label', () => {
    const wrapper = factory({
      action: { code: 'continue_fill', label: '继续填写', type: 'primary' },
    })
    const buttons = wrapper.findAll('button')
    expect(buttons).toHaveLength(1)
    expect(buttons[0]?.text()).toBe('继续填写')
  })

  it('点击 emit `action(code)`', async () => {
    const wrapper = factory({ action: { code: 'submit_archive', label: '提交项目' } })
    await wrapper.find('button').trigger('click')
    expect(wrapper.emitted('action')).toEqual([['submit_archive']])
  })

  it('type 缺省时用 primary；给定 warning 时生效', () => {
    const fallback = factory({ action: { code: 'view_content', label: '查看内容' } })
    expect(fallback.find('button').classes()).toContain('el-button--primary')

    const warning = factory({
      action: { code: 'review', label: '审核', type: 'warning' },
    })
    expect(warning.find('button').classes()).toContain('el-button--warning')
  })

  it('busy → 按钮置灰（防连点）', () => {
    const wrapper = factory({
      action: { code: 'submit_archive', label: '提交项目' },
      busy: true,
    })
    expect(wrapper.find('button').attributes('disabled')).toBeDefined()
    expect(wrapper.find('button').classes()).toContain('is-loading')
  })

  it('渲染结构里**没有**「更多」下拉', () => {
    const wrapper = factory({ action: { code: 'view_outcome', label: '查看归档文件' } })
    expect(wrapper.text()).not.toContain('更多')
    expect(wrapper.find('.el-dropdown').exists()).toBe(false)
  })
})
