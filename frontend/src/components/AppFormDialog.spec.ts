/**
 * Phase 79：表单类弹窗外壳 `AppFormDialog` 的属性契约。
 *
 * 断言它「固定不点遮罩关 / 不 ESC 关」，同时 props / slots / $attrs 全透传，
 * 用法与 `el-dialog` 一致（把标签名换掉即可）。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import AppFormDialog from '@/components/AppFormDialog.vue'

function factory(props: Record<string, unknown> = {}, slots: Record<string, string> = {}) {
  // 注意：el-dialog 内容**懒渲染**（modelValue 由 false→true 才渲染 body），
  // 所以统一先以 false 挂载，需要「打开」的用例再 setProps 切 true。
  return mount(AppFormDialog, {
    props: { modelValue: false, ...props },
    slots,
    global: { plugins: [ElementPlus] },
  })
}

describe('AppFormDialog（Phase 79）', () => {
  it('默认：不点遮罩关、不 ESC 关', () => {
    const wrapper = factory()
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    expect(dialog.props('closeOnClickModal')).toBe(false)
    expect(dialog.props('closeOnPressEscape')).toBe(false)
  })

  it('可显式覆盖为「允许关闭」', () => {
    const wrapper = factory({ closeOnClickModal: true, closeOnPressEscape: true })
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    expect(dialog.props('closeOnClickModal')).toBe(true)
    expect(dialog.props('closeOnPressEscape')).toBe(true)
  })

  it('title / width / 默认 slot / footer slot / $attrs 透传', async () => {
    const wrapper = factory(
      { title: 'T', width: '70%', appendToBody: false },
      { default: '<p class="body-x">hi</p>', footer: '<span class="foot-x">f</span>' },
    )
    await wrapper.setProps({ modelValue: true })
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    expect(dialog.props('title')).toBe('T')
    expect(dialog.props('width')).toBe('70%')
    expect(wrapper.find('.body-x').exists()).toBe(true)
    expect(wrapper.find('.foot-x').exists()).toBe(true)
  })

  it('内部 el-dialog 的 update:modelValue 会冒泡出去', async () => {
    const wrapper = factory()
    wrapper.findComponent({ name: 'ElDialog' }).vm.$emit('update:modelValue', false)
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
