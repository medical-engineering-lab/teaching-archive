/**
 * Phase 63 / 84 / 114：结构化富文本字段组件契约。
 *
 * 覆盖：①可编辑态渲染编辑器（`wysiwyg`）②只读态渲染**只读实例**（不是把编辑器禁用）
 * ③v-model 双向透传 ④高度默认 480px（Phase 118 由 360px 加高）⑤同页多字段 `editorId` 唯一（互不串内容）
 * ⑥扩展链 / 工具栏白名单 / 只读实现已收进 `RichTextEditor`（本组件不自己建编辑器）。
 *
 * Phase 114：编辑引擎由 Vditor 换 Tiptap，**本组件代码零改动**（这正是切换的验收点之一）；
 * 故本 spec 只把断言骨架从 `.vditor-*` 换成组件根元素的状态类。
 */
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import RichTextField from './RichTextField.vue'

/** 等 ProseMirror 视图挂进 DOM（见 `RichTextEditor.spec.ts` 同款说明）。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 3; i += 1) await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

describe('RichTextField', () => {
  it('可编辑态渲染编辑器，只读态渲染只读实例', async () => {
    const editable = mount(RichTextField, {
      props: { modelValue: '# 标题', editable: true },
    })
    await settle()
    expect(editable.find('.rich-text-editor.is-wysiwyg').exists()).toBe(true)
    expect(editable.find('.rich-text-editor.is-preview').exists()).toBe(false)

    const readonly = mount(RichTextField, {
      props: { modelValue: '# 标题', editable: false },
    })
    await settle()
    expect(readonly.find('.rich-text-editor.is-preview').exists()).toBe(true)
    expect(readonly.find('.rich-text-editor.is-wysiwyg').exists()).toBe(false)
    // 只读态**没有工具栏**（旧版靠 Vditor.preview，新版靠 Tiptap editable:false）
    expect(readonly.find('.rich-text-toolbar').exists()).toBe(false)
  })

  it('高度默认 480px（Phase 118 由 360px 加高），可覆盖', async () => {
    const a = mount(RichTextField, { props: { modelValue: '', editable: true } })
    await settle()
    expect(a.find('.rich-text-body').attributes('style')).toContain('480px')

    const b = mount(RichTextField, { props: { modelValue: '', editable: true, height: '500px' } })
    await settle()
    expect(b.find('.rich-text-body').attributes('style')).toContain('500px')
  })

  it('v-model 双向透传（空值归一为空串）', async () => {
    const wrapper = mount(RichTextField, { props: { modelValue: null, editable: true } })
    await settle()
    await wrapper.find('.rt-btn[title="分隔线（---）"]').trigger('click')
    await settle()
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toBeTruthy()
    expect(emitted![emitted!.length - 1][0]).toContain('---')
  })

  it('flush 透传编辑器当前值', async () => {
    const wrapper = mount(RichTextField, { props: { modelValue: '甲\n\n乙', editable: true } })
    await settle()
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['甲\n\n乙']])
  })

  it('editorId 透传到宿主；未传时按序号兜底且**同页唯一**', () => {
    const a = mount(RichTextField, { props: { modelValue: '', editable: true } })
    const b = mount(RichTextField, { props: { modelValue: '', editable: true } })
    const idA = a.find('.rich-text-editor').attributes('id')
    const idB = b.find('.rich-text-editor').attributes('id')
    expect(idA).toBeTruthy()
    expect(idB).toBeTruthy()
    expect(idA).not.toBe(idB)

    const c = mount(RichTextField, {
      props: { modelValue: '', editable: true, editorId: 'rich-history' },
    })
    expect(c.find('.rich-text-editor').attributes('id')).toBe('rich-history')
  })
})
