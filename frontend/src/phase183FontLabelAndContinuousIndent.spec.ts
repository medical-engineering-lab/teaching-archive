/**
 * Phase 183 · 字号**只显示中文号** + 缩进**取消两档上限**（连续步进）
 *
 * 这个文件只钉「本轮改了什么」，不与 `RichTextEditor.spec.ts` 的既有断言重复：
 *
 * 1. **字号显示层与存储层解耦** —— 界面一个 `pt` 都不出现，但落库仍是 `font-size:12pt`；
 *    16 档之外的手写字号（存量 `13pt`）显示「自定义」而**不暴露数值**。
 * 2. **缩进值域从枚举变规则** —— `level × 12pt`，`0…33` 连续；2 档不再是上限，
 *    33 档（396pt）才是，且 `36pt` / `60pt` 能读回 3 / 5 档。
 *
 * 为什么要单独一文件：这两条都是**跨层**的（工具栏显示 ↔ Markdown 存储 ↔ 存档 PDF），
 * 只看单个断言容易「界面改了、存储也改了」或者「界面改了、存储没跟上」两种错都漏。
 */

import { Editor } from '@tiptap/core'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import RichTextEditor from '@/components/RichTextEditor.vue'
import {
  BLOCK_FIRST_LINE_INDENT_STEP_PT,
  FIRST_LINE_INDENT_MAX_LEVEL,
  MAX_FIRST_LINE_INDENT_PT,
  buildRichTextExtensions,
  firstLineIndentLevelFromCss,
  firstLineIndentToken,
} from '@/utils/tiptapRichText'
import { RICH_TOOLBAR_SIZES, sizeMenuLabel, sizePreviewPx, stepFirstLineIndent } from '@/utils/tiptapToolbar'

/** 等 ProseMirror 视图挂进 DOM（与其余 spec 同款）。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 3; i += 1) await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

/** 开一个与线上同链的真 Editor（只用来验「落库形态」，不挂组件）。 */
function openEditor(content: string): Editor {
  const el = document.createElement('div')
  document.body.appendChild(el)
  return new Editor({
    element: el,
    extensions: buildRichTextExtensions(),
    content,
    contentType: 'markdown',
  })
}

/** 按 `title` 取按钮（`title` 是既有契约，`aria-label` 同值）。 */
function btn(wrapper: ReturnType<typeof mount>, title: string) {
  return wrapper.find(`button[title="${title}"]`)
}

/** 工具栏内所有用户可见文字（`pt` 泄漏就靠它兜底）。 */
function toolbarText(wrapper: ReturnType<typeof mount>): string {
  return wrapper.find('.rich-text-toolbar').text()
}

const PT_LEAK = /\d+(?:\.\d+)?\s*pt/i

describe('Phase 183 · 字号只显示中文号', () => {
  it('面板与触发器**一个 pt 都不出现**，16 档项全是中文号', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<span style="font-size:14pt">甲</span>' },
    })
    await settle()

    // 触发器：只写「四号」（按钮里还有一个 `A` 字形，故读 `.rt-menu-value`）
    const trigger = wrapper.find('button[title="字号"]')
    expect(trigger.find('.rt-menu-value').text().trim()).toBe('四号')
    expect(trigger.text()).not.toMatch(PT_LEAK)

    await trigger.trigger('click')
    await settle()

    // 面板：17 项，每一项的可见文字都是中文号，标题也只有中文号
    const items = wrapper.findAll('.rt-size-item')
    expect(items).toHaveLength(RICH_TOOLBAR_SIZES.length)
    expect(items.map((item) => item.find('.rt-size-name').text())).toEqual(
      RICH_TOOLBAR_SIZES.map((item) => sizeMenuLabel(item)),
    )
    for (const item of items) {
      expect(item.text(), '面板项不许出现 pt').not.toMatch(PT_LEAK)
      // 默认项的动作是「清除字号」，其余是「字号：<中文号>」—— 两者都不含 pt
      expect(item.attributes('title'), 'title 只有中文号').toMatch(
        /^(清除字号|字号：[\u4e00-\u9fa5]+)$/,
      )
      expect(item.attributes('aria-label'), 'aria-label 只有中文号').toMatch(
        /^(默认|[\u4e00-\u9fa5]+)$/,
      )
    }
    // 整条工具栏兜底（含触发器当前值）
    expect(toolbarText(wrapper)).not.toMatch(PT_LEAK)
  })

  it('16 档仍完整，且 **36pt 与 42pt 的 `A` 预览能区分**（分段锚点 24px vs 27px）', () => {
    expect(RICH_TOOLBAR_SIZES).toHaveLength(17) // 默认 + 16 档
    expect(RICH_TOOLBAR_SIZES.slice(1).map((item) => sizeMenuLabel(item))).toEqual([
      '初号',
      '小初',
      '一号',
      '小一',
      '二号',
      '小二',
      '三号',
      '小三',
      '四号',
      '小四',
      '五号',
      '小五',
      '六号',
      '小六',
      '七号',
      '八号',
    ])
    expect(sizePreviewPx('size-36')).toBe('24px')
    expect(sizePreviewPx('size-42')).toBe('27px')
    expect(sizePreviewPx('size-36')).not.toBe(sizePreviewPx('size-42'))
  })

  it('旧内容 `13pt`（16 档之外）→ 显示「自定义」，**不暴露数值**', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<span style="font-size:13pt">甲</span>' },
    })
    await settle()
    expect(wrapper.find('button[title="字号"] .rt-menu-value').text().trim()).toBe('自定义')
    expect(toolbarText(wrapper)).not.toMatch(PT_LEAK)
  })

  it('选「小四」→ **落库仍是 `font-size:12pt`**（显示层改了，存储层没改）', () => {
    const editor = openEditor('甲')
    try {
      editor.commands.selectAll()
      const xiaosi = RICH_TOOLBAR_SIZES.find((item) => item.id === 'size-12')!
      xiaosi.run(editor)
      expect(editor.getMarkdown()).toContain('font-size:12pt')
    } finally {
      editor.destroy()
    }
  })
})

describe('Phase 183 · 缩进连续步进（0…33）', () => {
  it('从 0 连加到 5：每档 +12pt，**2 档不再置灰**', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeDefined()

    for (const [index, token] of ['12pt', '24pt', '36pt', '48pt', '60pt'].entries()) {
      await btn(wrapper, '增加缩进').trigger('click')
      await settle()
      expect(wrapper.find('.ProseMirror').html()).toContain(`text-indent: ${token}`)
      // 2 档（index === 1）时仍可继续加 —— 这正是本轮取消的那条限制
      if (index === 1) {
        expect(btn(wrapper, '增加缩进').attributes('disabled')).toBeUndefined()
      }
    }
    // 再一路减回 0
    for (const token of ['48pt', '36pt', '24pt', '12pt']) {
      await btn(wrapper, '减少缩进').trigger('click')
      await settle()
      expect(wrapper.find('.ProseMirror').html()).toContain(`text-indent: ${token}`)
    }
    await btn(wrapper, '减少缩进').trigger('click')
    await settle()
    expect(wrapper.find('.ProseMirror').html()).not.toContain('text-indent')
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeDefined()
  })

  it('**33 档（396pt）** 置灰「增加」，**32 档（384pt）** 仍可加', async () => {
    const atMax = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:396pt">甲</p>' },
    })
    await settle()
    expect(btn(atMax, '增加缩进').attributes('disabled')).toBeDefined()
    expect(btn(atMax, '减少缩进').attributes('disabled')).toBeUndefined()

    const at32 = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:384pt">甲</p>' },
    })
    await settle()
    expect(btn(at32, '增加缩进').attributes('disabled')).toBeUndefined()
    await btn(at32, '增加缩进').trigger('click')
    await settle()
    expect(btn(at32, '增加缩进').attributes('disabled')).toBeDefined()
  })

  it('`36pt` 读回 3 档、`60pt` 读回 5 档；`40pt` / `2em` / 超上限一律不识别', () => {
    expect(firstLineIndentLevelFromCss('36pt')).toBe(3)
    expect(firstLineIndentLevelFromCss('60pt')).toBe(5)
    expect(firstLineIndentLevelFromCss('396pt')).toBe(FIRST_LINE_INDENT_MAX_LEVEL)
    for (const value of ['40pt', '2em', '408pt', '0pt', '-12pt', '12']) {
      expect(firstLineIndentLevelFromCss(value), value).toBe(0)
    }
    expect(firstLineIndentToken(3)).toBe('36pt')
    expect(firstLineIndentToken(FIRST_LINE_INDENT_MAX_LEVEL)).toBe('396pt')
    expect(firstLineIndentToken(FIRST_LINE_INDENT_MAX_LEVEL + 1)).toBeNull()
    // 单步自洽：33 × 12 = 396
    expect(BLOCK_FIRST_LINE_INDENT_STEP_PT * FIRST_LINE_INDENT_MAX_LEVEL).toBe(
      MAX_FIRST_LINE_INDENT_PT,
    )
  })

  it('存量 `text-indent:60pt` **往返逐字一致**，且能继续步进（证明真读成了 5 档）', () => {
    const html = '<p style="text-indent:60pt">甲</p>'
    const editor = openEditor(html)
    try {
      expect(editor.getMarkdown()).toBe(html)
      // 再减一档 → 48pt：说明它不是「原样透传」，而是真的读成了档位 5
      editor.commands.setTextSelection(1)
      stepFirstLineIndent(editor, -1)
      expect(editor.getMarkdown()).toBe('<p style="text-indent:48pt">甲</p>')
    } finally {
      editor.destroy()
    }
  })

  it('图标仍是 SVG（不退回「首」或 ‹› 字符）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    for (const title of ['减少缩进', '增加缩进']) {
      const button = btn(wrapper, title)
      expect(button.find('svg.rt-icon-indent').exists(), title).toBe(true)
      expect(button.text(), title).toBe('')
    }
    expect(wrapper.find('.rt-firstline').attributes('aria-label')).toBe('缩进')
  })
})
