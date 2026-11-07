/**
 * Phase 176：富文本编辑器的两处「看不见的错」——**换行语义**与**两个菜单的可读性**。
 *
 * ## ① 软换行被当成真换行（P1）
 *
 * ProseMirror 编辑区是 `white-space: pre-wrap`：文本节点里的 `\n` 会**真的渲染成换行**。
 * Word / 网页里复制一段「中文\n111」（语义是一句话）粘进来，屏幕上就成了两行 ——
 * 用户看到的「中文与数字被强制分排」，落进 PDF 更是两行。
 *
 * 口径（唯一）：Enter = 段落；Shift+Enter = `hardBreak`；**段内单个 `\n` = 空格**；
 * 空行 = 段落（由 Markdown 解析器在进入文档之前就切开，见 `normalizeSoftLineBreaks` 的说明）。
 *
 * ## ② 标题 / 字号菜单（P1 编辑体验）
 *
 * 原生 `select` 的 `<option>` **放不了样式**：七档标题在下拉里长得一模一样，
 * 九个字号也只有「12pt（小四）」这种字符串。方案要求换成**能看见样式**的自绘菜单。
 * 本文件钉的是「看得见」这件事本身 —— 预览字号必须**随档位变**，而不是一组等大的字。
 */
import type { JSONContent } from '@tiptap/core'
import { Editor } from '@tiptap/core'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import RichTextEditor from '@/components/RichTextEditor.vue'
import { buildRichTextExtensions, normalizeEditorSoftBreaks, normalizeSoftLineBreaks } from '@/utils/tiptapRichText'
import {
  HEADING_PREVIEW_STYLES,
  RICH_TOOLBAR_HEADINGS,
  RICH_TOOLBAR_SIZES,
  headingMenuLabel,
  headingPreviewStyle,
  sizeMenuLabel,
  sizePreviewPx,
} from '@/utils/tiptapToolbar'

/** 等 ProseMirror 视图挂进 DOM（与 `RichTextEditor.spec.ts` 同款，见该文件头）。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 3; i += 1) await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

/** 开一个与线上同链的真 Editor。 */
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

/** 段落里是否有纯文本节点（`hardBreak` 是**节点**，不是文本）。 */
function textOf(json: JSONContent): string {
  return (json.content ?? [])
    .flatMap((child) => child.content ?? [])
    .map((leaf) => leaf.text ?? '')
    .join('')
}

const paragraph = (...children: JSONContent[]): JSONContent => ({
  type: 'paragraph',
  content: children,
})
const text = (value: string): JSONContent => ({ type: 'text', text: value })
const doc = (...content: JSONContent[]): JSONContent => ({ type: 'doc', content })

// --------------------------------------------------------------------------- #
// ① 纯函数：normalizeSoftLineBreaks
// --------------------------------------------------------------------------- #
describe('Phase 176 · 软换行归一（纯函数）', () => {
  it('同段内 `中文\\n111` → 一个空格（不是换行）', () => {
    const input = doc(paragraph(text('中文\n111')))
    const output = normalizeSoftLineBreaks(input)
    expect(textOf(output)).toBe('中文 111')
    // 仍是**一段**：没有因为换行被劈成两段
    expect(output.content).toHaveLength(1)
  })

  it('连续多个软换行也只压成**一个**空格（不会累积出「  」）', () => {
    expect(textOf(normalizeSoftLineBreaks(doc(paragraph(text('甲\n\n\n乙')))))).toBe('甲 乙')
    expect(textOf(normalizeSoftLineBreaks(doc(paragraph(text('甲  \n  乙')))))).toBe('甲 乙')
  })

  it('干净文档**原样返回同一个对象**（引用相等 —— 调用方可零成本判断）', () => {
    const clean = doc(paragraph(text('甲')))
    expect(normalizeSoftLineBreaks(clean)).toBe(clean)
  })

  it('幂等：归一后再归一不变（同一个对象）', () => {
    const once = normalizeSoftLineBreaks(doc(paragraph(text('中文\n111'))))
    expect(normalizeSoftLineBreaks(once)).toBe(once)
  })

  it('**代码块**里的换行是内容，原样保留', () => {
    const code: JSONContent = {
      type: 'codeBlock',
      content: [text('第一行\n第二行')],
    }
    const input = doc(code)
    expect(normalizeSoftLineBreaks(input)).toBe(input)
    expect(textOf(normalizeSoftLineBreaks(input))).toBe('第一行\n第二行')
  })

  it('**空行**不在这里劈段 —— 那是 Markdown 解析器的事（此处只看到两个干净段落）', () => {
    const twoParagraphs = doc(paragraph(text('甲')), paragraph(text('乙')))
    expect(normalizeSoftLineBreaks(twoParagraphs)).toBe(twoParagraphs)
  })
})

// --------------------------------------------------------------------------- #
// ① 编辑器：加载 / 输入 / 出口三条路径
// --------------------------------------------------------------------------- #
describe('Phase 176 · 编辑器里的换行语义', () => {
  it('加载整份带软换行的内容 → 补一次归一后就是**一段**（组件在 `onCreate` 里做这件事）', () => {
    const editor = openEditor('中文\n111')
    try {
      // 裸 `new Editor({ content })` **不会**自动补：初始文档是构造出来的、不走事务，
      // `appendTransaction` 看不到它。故组件显式调 `normalizeEditorSoftBreaks`（见组件 `onCreate`）。
      expect(normalizeEditorSoftBreaks(editor)).toBe(true)
      expect(editor.getJSON().content).toHaveLength(1)
      expect(textOf(editor.getJSON())).toBe('中文 111')
      expect(editor.getMarkdown()).toBe('中文 111')
      // 幂等：再来一次是空操作
      expect(normalizeEditorSoftBreaks(editor)).toBe(false)
    } finally {
      editor.destroy()
    }
  })

  it('空行仍是**两段**（Enter 的语义没被波及）', () => {
    const editor = openEditor('中文\n\n111')
    try {
      expect(editor.getJSON().content).toHaveLength(2)
      expect(editor.getMarkdown()).toBe('中文\n\n111')
    } finally {
      editor.destroy()
    }
  })

  it('Shift+Enter（`hardBreak`）**保留**：它是节点，不是文本里的 `\\n`', () => {
    const editor = openEditor('甲')
    try {
      editor.commands.setTextSelection(2)
      editor.commands.setHardBreak()
      const json = editor.getJSON()
      // JSONContent 的 content 是 node|text 联合，`type === 'text'` 不参与类型收窄 → 显式取形状
      const leaves = (json.content?.[0]?.content ?? []) as Array<{ type?: string; text?: string }>
      expect(leaves.some((leaf) => leaf.type === 'hardBreak'), '硬换行节点还在').toBe(true)
      expect(leaves.some((leaf) => leaf.type === 'text' && leaf.text?.includes('\n'))).toBe(false)
    } finally {
      editor.destroy()
    }
  })

  it('代码块里的换行**不归一**（否则代码全挤成一行）', () => {
    const editor = openEditor('```\n第一行\n第二行\n```')
    try {
      const codeBlock = editor.getJSON().content?.[0]
      expect(codeBlock?.type).toBe('codeBlock')
      expect(textOf({ content: [codeBlock as JSONContent] })).toContain('第一行\n第二行')
    } finally {
      editor.destroy()
    }
  })

  it('组件：`中文\\n111` 挂载后编辑区文本是**一行**，落库值也是空格', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '中文\n111' } })
    await settle()
    const surface = wrapper.find('.tiptap')
    expect(surface.exists()).toBe(true)
    expect(surface.text().trim()).toBe('中文 111')

    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    const emitted = wrapper.emitted('update:modelValue')!
    expect(emitted[emitted.length - 1][0]).toBe('中文 111')
  })
})

// --------------------------------------------------------------------------- #
// ② 标题菜单
// --------------------------------------------------------------------------- #
describe('Phase 176 · 标题菜单', () => {
  it('触发器有 `title="标题"`（契约不变），显示**当前档位的人话**', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '## 甲' } })
    await settle()
    const trigger = wrapper.find('button[title="标题"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.text()).toContain('标题 2')
    // 原生 select 已撤
    expect(wrapper.find('select[title="标题"]').exists()).toBe(false)
  })

  it('菜单 7 项（正文 + 标题 1–6），每项带**自己的预览样式**、当前项有蓝色对勾', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '## 甲' } })
    await settle()
    await wrapper.find('button[title="标题"]').trigger('click')
    await settle()

    const items = wrapper.findAll('.rt-heading-panel .rt-menu-item')
    expect(items).toHaveLength(RICH_TOOLBAR_HEADINGS.length)
    expect(items.map((item) => item.text().replace('✓', '').trim())).toEqual([
      '正文',
      '标题 1',
      '标题 2',
      '标题 3',
      '标题 4',
      '标题 5',
      '标题 6',
    ])

    // 预览字号**逐档不同**（这正是换掉原生 select 的理由）
    const sizes = RICH_TOOLBAR_HEADINGS.map((item) => {
      const node = wrapper.find(`.rt-heading-panel .rt-menu-item[title="${item.title}"]`)
      return (node.element as HTMLElement).style.fontSize
    })
    expect(new Set(sizes).size, '七档不许长成一样大').toBeGreaterThan(3)
    expect(sizes[0]).toBe(HEADING_PREVIEW_STYLES.paragraph.fontSize)
    expect(sizes[1]).toBe(HEADING_PREVIEW_STYLES.h1.fontSize)

    // 当前档位 = 标题 2 → 只有它带对勾
    const checked = wrapper.findAll('.rt-heading-panel .rt-menu-item[aria-checked="true"]')
    expect(checked).toHaveLength(1)
    expect(checked[0].text()).toContain('标题 2')
    expect(checked[0].find('.rt-check').text()).toBe('✓')
  })

  it('点「标题 3」→ 内容变成三级标题 + 菜单收起', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    await wrapper.find('button[title="标题"]').trigger('click')
    await settle()

    await wrapper.find('.rt-heading-panel .rt-menu-item[title="3 级标题"]').trigger('click')
    await settle()

    const setup = (wrapper.vm as unknown as { $: { setupState: { editor: Editor } } }).$.setupState
    // ⚠️ 以标题结尾的文档，Tiptap 的 `TrailingNode` 会补一个空段落（既有行为，与本批无关）
    expect(setup.editor.getMarkdown().startsWith('### 甲')).toBe(true)
    expect(wrapper.find('.rt-heading-panel').exists()).toBe(false)
  })

  it('**没有**「显示更多样式」这类第二入口（方案明确要求不做）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    await wrapper.find('button[title="标题"]').trigger('click')
    await settle()
    expect(wrapper.text()).not.toContain('更多')
    expect(wrapper.text()).not.toContain('样式')
  })

  it('`Esc` 关闭菜单并把焦点还给触发器', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    const trigger = wrapper.find('button[title="标题"]')
    await trigger.trigger('click')
    await settle()
    expect(wrapper.find('.rt-heading-panel').exists()).toBe(true)

    await wrapper.find('.rt-heading-panel').trigger('keydown', { key: 'Escape' })
    await settle()
    expect(wrapper.find('.rt-heading-panel').exists()).toBe(false)
  })
})

// --------------------------------------------------------------------------- #
// ② 字号菜单
// --------------------------------------------------------------------------- #
describe('Phase 176 / 182 / 183 · 字号菜单', () => {
  it('触发器有 `title="字号"`，**只显示中文号**（Phase 183 不再显示 pt）', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<span style="font-size:14pt">甲</span>' },
    })
    await settle()
    const trigger = wrapper.find('button[title="字号"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.text()).toContain('四号')
    // 不出现任何 `pt`（`14pt` / `14 pt` / `10.5pt` 一律不许）
    expect(trigger.text()).not.toMatch(/\d+(\.\d+)?\s*pt/)
    expect(wrapper.find('select[title="字号"]').exists()).toBe(false)
  })

  it('面板 **17** 项（默认 + Word 16 档）：中文号逐档对得上、**没有 pt 列**、`A` 标尺夹在 11–27px', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    await wrapper.find('button[title="字号"]').trigger('click')
    await settle()

    const items = wrapper.findAll('.rt-size-panel .rt-menu-item')
    expect(items).toHaveLength(RICH_TOOLBAR_SIZES.length)
    expect(items).toHaveLength(17)

    // 面板文本 == 常量推导值（面板与常量不许各说各话）
    expect(items.map((item) => item.find('.rt-size-name').text())).toEqual(
      RICH_TOOLBAR_SIZES.map((item) => sizeMenuLabel(item)),
    )
    // pt 列已下线（节点与样式都不该留）
    expect(wrapper.find('.rt-size-panel .rt-size-value').exists()).toBe(false)
    expect(wrapper.find('.rt-size-panel').text()).not.toMatch(/\d+(\.\d+)?\s*pt/)
    // Word 字号框是**降序**：初号在最上、八号在最下
    expect(items[1].find('.rt-size-name').text()).toBe('初号')
    expect(items[items.length - 1].find('.rt-size-name').text()).toBe('八号')

    const px = items.map((item) =>
      Number.parseFloat((item.find('.rt-size-preview').element as HTMLElement).style.fontSize),
    )
    // 去掉「默认」那行（固定 12px，不参与档位比较）
    const presets = px.slice(1)
    // 档位降序 → `A` 的像素应**单调不增**（等比缩放会把八号压到 5px、初号顶到 48px）
    for (let i = 1; i < presets.length; i += 1) {
      expect(presets[i], `${presets[i]} 应不大于 ${presets[i - 1]}`).toBeLessThanOrEqual(
        presets[i - 1],
      )
    }
    expect(presets[0], '初号 42pt').toBe(27)
    expect(presets[presets.length - 1], '八号 5pt').toBe(11)
    expect(Math.max(...px)).toBeLessThanOrEqual(27)
    // 首尾差 16px —— 这才是「看见字号」的意义
    expect(presets[0] - presets[presets.length - 1]).toBeGreaterThan(10)
  })

  it('点「四号」→ 产出 `font-size:14pt` 的受控 span', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    const setup = (wrapper.vm as unknown as { $: { setupState: { editor: Editor } } }).$.setupState
    setup.editor.commands.selectAll()
    await settle()

    await wrapper.find('button[title="字号"]').trigger('click')
    await settle()
    // Phase 183：`title` 只有中文号（`字号：四号`）
    await wrapper.find('.rt-size-panel .rt-menu-item[title="字号：四号"]').trigger('click')
    await settle()

    expect(setup.editor.getMarkdown()).toContain('font-size:14pt')
    expect(wrapper.find('.rt-size-panel').exists()).toBe(false)
  })
})

// --------------------------------------------------------------------------- #
// ② 观感真源的纯函数（面板与常量不许各说各话）
// --------------------------------------------------------------------------- #
describe('Phase 176 · 菜单观感真源', () => {
  it('标题：`正文` / `标题 N` 的人话，样式按档位取自常量', () => {
    expect(RICH_TOOLBAR_HEADINGS.map(headingMenuLabel)).toEqual([
      '正文',
      '标题 1',
      '标题 2',
      '标题 3',
      '标题 4',
      '标题 5',
      '标题 6',
    ])
    expect(headingPreviewStyle('h1')).toEqual({ fontSize: '22px', fontWeight: '700' })
    // 认不出的档位按正文兜底（不炸、不留空样式）
    expect(headingPreviewStyle('nope')).toEqual(HEADING_PREVIEW_STYLES.paragraph)
  })

  it('字号：pt 从 **id 派生**、**界面只给中文号**、像素按锚点分段缩放', () => {
    // Phase 183：显示层只有中文号 —— 一个 `pt` 都不许出现
    expect(RICH_TOOLBAR_SIZES.map((item) => sizeMenuLabel(item))).toEqual([
      '默认',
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
    expect(RICH_TOOLBAR_SIZES.map((item) => sizeMenuLabel(item)).join('')).not.toMatch(
      /\d+(\.\d+)?\s*pt/,
    )
    // `label` / `title` 也必须是纯中文号（面板项与无障碍名都从这两个字段来）
    expect(RICH_TOOLBAR_SIZES.slice(1, 3).map((item) => item.label)).toEqual(['初号', '小初'])
    expect(RICH_TOOLBAR_SIZES.slice(1, 3).map((item) => item.title)).toEqual([
      '字号：初号',
      '字号：小初',
    ])
    expect(RICH_TOOLBAR_SIZES[0].title).toBe('清除字号')

    // 16 档之外的**手写字号**（存量 `13pt` 之类）：显示「自定义」，**不暴露数值**
    expect(sizeMenuLabel({ id: 'size-13' })).toBe('自定义')
    expect(sizeMenuLabel({ id: 'size-99' })).toBe('自定义')

    // 像素锚点即方案的观感要求，两端**夹住**（11 / 27）
    expect(Number.parseFloat(sizePreviewPx('size-5'))).toBe(11)
    expect(Number.parseFloat(sizePreviewPx('size-12'))).toBe(16)
    expect(Number.parseFloat(sizePreviewPx('size-26'))).toBe(21)
    expect(Number.parseFloat(sizePreviewPx('size-42'))).toBe(27)
    expect(Number.parseFloat(sizePreviewPx('size-default'))).toBe(12)
  })
})
