/**
 * Phase 114：富文本编辑器统一入口 `RichTextEditor` 的契约（Tiptap 版，取代 Phase 84 的 Vditor 版）。
 *
 * ## 本文件守什么
 *
 * 切换的**硬要求 = 对外契约一字未改**，所以上半部分钉的是**契约**：
 * ① props（`modelValue` / `mode` / `height` / `editorId` / `placeholder`）
 * ② emits（`update:modelValue`）③ expose（`flush()`）—— 三者任一破了，三个消费方就跟着破。
 *
 * 下半部分钉的是**切换后的新事实**：
 * ④ 值恒为 **Markdown**（不是 HTML）⑤ 只读态 = Tiptap 只读实例（无工具栏、不可编辑）
 * ⑥ 工具栏可用性来自 **`editor.can()`**（不是一张写死的 Vditor key 表）
 * ⑦ 白名单与禁用集无交集 + 扩展链里 `textAlign` **只开三档**（Phase 114-C 段落对齐；
 *    PDF 走样的防线转守 图片 / 任务列表 等后端渲染不出的能力）。
 * ⑧ 工具栏的**段落三维**：档位**全部由 `BLOCK_*` 常量派生**、产出**后端白名单内**的
 *    块级 `<p style>`（Phase 114-C Step C）。
 * ⑨ **三个维度各有「零档」**（对齐 `left` / 缩进 `0` / 行距 `1`）：零档**不产出**声明，
 *    三者同时为零 → **整条 `<p style>` 不产出**
 *    （Phase 114-C 零档裁决 —— `left` 是**第三个**非 canonical 形态，《当前口径》§5.5）。
 *
 * ## Phase 118（编辑器体验批）追加
 *
 * ⑩ **显示层与契约层分离**：按钮视觉 = `glyph`（B / I / U / S / `<>`）或 `icon`，
 *    `label` 降级为 `aria-label`。**`title` 仍是契约** —— 上半部分全部用例都按
 *    `.rt-btn[title="…"]` 选按钮，故它们本身就是「契约没被改坏」的证据。
 * ⑪ **撤销 / 重做**：`history` 组，可用性来自 `editor.can().undo()` / `.redo()`。
 * ⑫ **表格编辑下拉**：`RICH_TOOLBAR_TABLE_ITEMS`，**仅当光标在表格内**可用
 *    （Phase 120 起「可用」由 `:disabled` 改为 **`v-if` 渐进显露**，见 ⑭）；
 *    且**只做 GFM 能表达的操作**（合并 / 拆分单元格**永久不做** —— 反向断言钉住）。
 *
 * ## Phase 119（链接交互批）追加
 *
 * ⑬ **链接 = Word 式**（弹窗只问地址，链接文字由**选区**决定），故：
 *    ① 文案不再教 Markdown 源码语法（`[文本](url)` 用户看不见，且与真实交互不符）；
 *    ② **空选区**（且不在已有链接内）→ 明确提示，**不弹地址框**、**不改内容**；
 *    ③ 光标停在**已有链接内**必须**放行**（那是「改地址」的唯一路径，预填 `href`）；
 *    ④ 弹窗**必须**带上「归档 PDF 里只剩纯文字」那句说明（存储留 URL、归档丢 URL）。
 *
 * ## Phase 120（工具栏下拉观感批）追加 —— 纯显示层，**零逻辑改动**
 *
 * ⑭ **表格下拉改「渐进显露」**：不在表格里时**整块不渲染**（连分隔线一起，否则留一条孤线），
 *    插了表格才出现。旧写法是常驻 + `disabled`，实测「永远灰着一条」最显乱；
 *    而它出现时正是用户需要它的时候 —— 比常驻禁用更好懂，**且能力一个没少**
 *    （`canEditTable` 判据一字未动，只是从 `:disabled` 挪到 `v-if`）。
 * ⑮ **文案缩短 + 尺寸统一**：中性项「默认（无段落格式）」→「默认」、「默认色」→「自动」、
 *    「默认字号」→「默认」；四个下拉同高（26px，与 `.rt-btn` 对齐）、同 `min-width`。
 *    ⚠️ 可见标签**一个都没删**，只降级为小号灰字 —— 删了「段落」显示「默认」时
 *    **没人猜得出它是段落格式**，「颜色」显示「自动」也容易被误认。
 *
 * ## Phase 121（工具栏观感 ②）追加 —— 换载体 / 自绘箭头 / 编辑区留白
 *
 * ⑯ **「颜色」由原生 `select` 换自绘色板**（一屏铺开；档位数见 ㉑）：
 *    原生 `<option>` 渲染色块不可靠、高矮也与本排控件对不齐。⚠️ **值域一字未动**
 *    （仍是 `RICH_TOOLBAR_COLORS` 那份清单），换的只是**载体**；a11y 属性（`title` /
 *    `aria-label` / `aria-pressed` / `aria-expanded`）**全部保留**。
 *    故本文件里凡「`option` 个数 / `option` 文案」的颜色断言都是【**用例过时**】——
 *    已同步为「色块数 / 色块 `aria-label`」（**不是删断言**）。
 * ⑰ 原生下拉去掉浏览器默认箭头、改**自绘同款箭头**（`--rt-caret` 单一来源）；
 *    编辑区四周留白由 `8px 12px` → `24px 20px`。二者都是纯 CSS，由 ⑯ 的用例附带看守。
 *
 * ## Phase 127（工具栏右侧重设计）追加 —— 段落拆三块 + 控件图标化
 *
 * ⑱ **段落不再是一个含 `<optgroup>` 的下拉**：对齐 = **独立按钮组**（自绘 SVG 三条横线，
 *    激活态 `.is-active` 与 B/I/U 同款），缩进 / 行距 = **各自独立下拉**。覆盖：
 *    ⓐ 三个对齐按钮齐备、图标是自绘 SVG、激活态跟着光标走；
 *    ⓑ **三维各自显示当前值**（本批核心：居中 + 缩进 72pt + 1.5 倍行距 → 按钮高亮「居中」、
 *    缩进下拉「72pt」、行距下拉「1.5 倍」）；
 *    ⓒ 缩进 / 行距下拉各 4 / 3 项、**一个 `<optgroup>` 都没有**；
 *    ⓓ 往返不回归（**独立**已由 `tiptapRichText.roundtrip.spec.ts` 守，本文件不重复）；
 *    ⓔ **源码反向断言**（纯 DOM 断言抓不到「改回来」，故直接审模板源码）。
 *    ⇒ 旧的两条用例（「段落是**一个**下拉、档位==常量推导值」与「选左对齐后回到中性项」）
 *    **前提已被取代**，改为上述 ⓐⓑⓒⓔ（**不是删断言**）。
 * ⑲ **控件图标化**：三个下拉的前导小号灰字标签换成图标 / 字形（统一形态
 *    `[图标/字形] [当前值] ▾`）。⚠️ `title` 是**定位契约** —— 用例一律按
 *    `select[title="…"]` 选控件（**不再**按 `.rt-select-label` 文本找）。
 *    注意：可见标签**不是被删掉、是被图标顶替**（图标 + `aria-label` 承载同一个「这是什么」）；
 *    故 `.rt-select-label` 的用例属【用例过时】→ 已同步为「按 title 定位 + 前导视觉在场」。
 *
 * ## Phase 131（标题段落属性 + 色板扩档）追加
 *
 * ⑳ **标题（H1–H6）也能挂段落三维** —— 落库形态 `<hN style="…">`，与 `<p style="…">`
 *    **同构**（同值域、同声明顺序、同样「判空即交回上游」）。覆盖：
 *    ⓐ 标题里三档都生效、零档消失、三维全零 → 退回 `## ` 旧形态；
 *    ⓑ H1–H6 六档都能挂（**档位不许丢**）；
 *    ⓒ 存量 `<hN style>` 能读回（往返逐字一致）；
 *    ⓓ **置灰判据是「能力」不是「是不是正文」** —— 标题里不灰、代码块里灰；
 *    ⓔ **源码反向断言**：命令里不许再写死 `'paragraph'` 落点（防回退成静默 no-op）。
 *    ⇒ 本轮修的是 2026-10-16 用户报告的「有标题的段落，缩进 / 行距用不了」。
 * ㉑ **颜色由 10 档扩到 50 档**（10 基色 × 5 深浅，同 Word「主题颜色」网格布局）：
 *    基色 10 档的 id / label / value **逐字未改**（锚点），深浅档由白混比**派生**；
 *    仍是「**预设 ≠ 值域上限**」—— 后端认任意合法 CSS 颜色，加档**不动后端**。
 *
 * ## 为什么需要 `settle()`
 *
 * `EditorContent` 把 ProseMirror 视图挂进 DOM 是**异步**的（`onMounted` 之后还有一个宏任务），
 * 只 `await nextTick()` 拿不到 `.tiptap`。这不是实现缺陷 —— 浏览器里同样一拍，肉眼不可见；
 * 但测试必须显式等它，否则会误判成「编辑器没渲染」。
 */
import { readFileSync } from 'node:fs'

import { Editor } from '@tiptap/core'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * Phase 119：`link` 分支会弹 `ElMessageBox.prompt` / `ElMessage.warning` ——
 * 测试里**必须**替掉，否则 jsdom 下真弹一个看不见的弹窗（且 `prompt` 永不 resolve）。
 * 只替这两个导出（组件也只用这两个），与 `notify.spec.ts` 同款最小替身。
 */
const linkMock = vi.hoisted(() => ({
  prompt:
    vi.fn<
      (
        message: unknown,
        title: string,
        options: { inputValue?: string },
      ) => Promise<{ value: string }>
    >(),
  warning: vi.fn<(message: unknown) => void>(),
}))
vi.mock('element-plus', () => ({
  ElMessage: { warning: linkMock.warning },
  ElMessageBox: { prompt: linkMock.prompt },
}))

import {
  BLOCK_ALIGNMENTS,
  BLOCK_FIRST_LINE_INDENT_STEP_PT,
  BLOCK_INDENT_TOKENS,
  BLOCK_LINE_HEIGHT_TOKENS,
  FIRST_LINE_INDENT_MAX_LEVEL,
  MAX_FIRST_LINE_INDENT_PT,
  buildRichTextExtensions,
  firstLineIndentLevelFromCss,
  firstLineIndentToken,
} from '@/utils/tiptapRichText'
import {
  COLOR_TINT_RATIOS,
  RICH_COLOR_PRESETS,
  RICH_LINK_ARCHIVE_NOTE,
  RICH_LINK_EMPTY_SELECTION_TIP,
  RICH_LINK_PROMPT_MESSAGE,
  RICH_LINK_TITLE,
  RICH_TOOLBAR_COLORS,
  RICH_TOOLBAR_FORBIDDEN_IDS,
  RICH_TOOLBAR_ITEMS,
  RICH_TOOLBAR_PARAGRAPH,
  RICH_TOOLBAR_PARAGRAPH_ALIGN,
  RICH_TOOLBAR_PARAGRAPH_FIRST_LINE,
  RICH_TOOLBAR_PARAGRAPH_INDENT,
  RICH_TOOLBAR_PARAGRAPH_ITEMS,
  RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT,
  RICH_TOOLBAR_PARAGRAPH_NEUTRAL_IDS,
  RICH_TOOLBAR_SIZES,
  RICH_TOOLBAR_TABLE_ITEMS,
} from '@/utils/tiptapToolbar'

import RichTextEditor from './RichTextEditor.vue'

/**
 * 段落档位的**全表**（含「整段缩进」）。
 *
 * Phase 176 起「整段缩进」（`margin-left`）**用户端入口已下线** —— 它不在
 * `RICH_TOOLBAR_PARAGRAPH` 里，故也不在 `RICH_TOOLBAR_PARAGRAPH_ITEMS` 里。
 * 但它是**存量形态**（历史内容里的 `margin-left:36pt` 还要能读回、能进 PDF），
 * 故往返 / 读回类用例仍要能取到它的命令 —— 用这张并表取，**不是**把入口加回去。
 */
const PARAGRAPH_ITEM_POOL = [...RICH_TOOLBAR_PARAGRAPH_ITEMS, ...RICH_TOOLBAR_PARAGRAPH_INDENT]

const paragraphItem = (id: string) => PARAGRAPH_ITEM_POOL.find((i) => i.id === id)

/** 等 ProseMirror 视图挂进 DOM（`await nextTick()` 不够，见文件头）。 */
async function settle(): Promise<void> {
  for (let i = 0; i < 3; i += 1) await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

const btn = (wrapper: ReturnType<typeof mount>, title: string) =>
  wrapper.find(`.rt-btn[title="${title}"]`)

/**
 * Phase 121：展开自绘色板。
 *
 * 面板是 `v-if`（没开时**不在 DOM 里**），故「色块数 / 色块文案」这类断言必须先展开；
 * 展开点 = 触发器（`.rt-color-trigger`）。
 */
async function openColorPanel(wrapper: ReturnType<typeof mount>): Promise<void> {
  await wrapper.find('.rt-color-trigger').trigger('click')
  await settle()
}

/**
 * Phase 176：**按 `title` 找菜单触发器**。
 *
 * `title` 仍是**定位契约** —— 标题 / 字号 / 段落对齐 / 段落行距四者从原生 `select`
 * 换成了自绘弹层（`button.rt-menu-trigger`），控件名**一个字没改**，故这里只换选择器。
 * 「缩进」不再有下拉（两颗粒图标按钮，见 `btn(wrapper, '减少缩进')`）。
 */
function menuTrigger(wrapper: ReturnType<typeof mount>, title: string) {
  return wrapper.find(`button.rt-menu-trigger[title="${title}"]`)
}

/** 展开某个菜单（面板是 `v-if`：没开时**不在 DOM 里**）。 */
async function openMenuPanel(wrapper: ReturnType<typeof mount>, title: string): Promise<void> {
  await menuTrigger(wrapper, title).trigger('click')
  await settle()
}

/**
 * Phase 127：**源码反向断言**用 —— 读**磁盘上的组件源码**（与
 * `phase98MaterialIntegrity.spec.ts` 同款）。注释里的字眼不算数，故配 `stripComments`。
 */
function editorSource(): string {
  const fileUrl = new URL('./RichTextEditor.vue', import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

/** 去掉 JS 块 / 行注释与 HTML 注释 —— 只审**真正会渲染**的内容。 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

/** 开一个与线上同链的真 Editor（工具栏项的函数断言用）。 */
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

/**
 * 取**组件内那个** Editor 实例（`script setup` 的绑定经 `setupState` 取，见 `CollegeProjectPanel.spec.ts`）。
 *
 * 为什么需要：链接交互的结果**取决于选区**（空选区 vs 选中文字 vs 光标在链接内），
 * 而选区只能通过 Editor 的命令摆出来（jsdom 里没有真实鼠标）。
 */
function editorOf(wrapper: ReturnType<typeof mount>): Editor {
  const setupState = (wrapper.vm as unknown as { $: { setupState: Record<string, unknown> } }).$
    .setupState
  return setupState.editor as Editor
}

/** 最后一次 `update:modelValue` 的值（不预设它一定发生过）。 */
function lastValue(wrapper: ReturnType<typeof mount>): string {
  const emitted = wrapper.emitted('update:modelValue') ?? []
  expect(emitted.length, '应至少回传过一次').toBeGreaterThan(0)
  return emitted[emitted.length - 1][0] as string
}

/**
 * 把弹窗 `message` 取成可断言的纯文本。
 *
 * `ElMessageBox.prompt` 的 `message` 是 **VNode**（字符串里 `\n` 不生效，故组件用 `h()` 拼），
 * 只能自己下钻 `children`；这里只做「取文本」这一件事。
 */
function vnodeText(node: unknown): string {
  if (node === null || node === undefined || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(vnodeText).join('')
  return vnodeText((node as { children?: unknown }).children)
}

describe('RichTextEditor · 对外契约（切换后必须一字未改）', () => {
  it('编辑态渲染真编辑器 + 工具栏，根元素类为 is-wysiwyg', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '# 标题' } })
    await settle()
    expect(wrapper.find('.rich-text-editor').classes()).toContain('is-wysiwyg')
    expect(wrapper.find('.rich-text-toolbar').exists()).toBe(true)
    const surface = wrapper.find('.tiptap')
    expect(surface.exists()).toBe(true)
    expect(surface.attributes('contenteditable')).toBe('true')
    expect(wrapper.find('.rt-btn').exists()).toBe(true)
  })

  it("mode='preview' 渲染只读实例（无工具栏、不可编辑），根元素类为 is-preview", async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '**粗**', mode: 'preview' } })
    await settle()
    expect(wrapper.find('.rich-text-editor').classes()).toContain('is-preview')
    expect(wrapper.find('.rich-text-toolbar').exists()).toBe(false)
    const surface = wrapper.find('.tiptap')
    expect(surface.exists()).toBe(true)
    expect(surface.attributes('contenteditable')).toBe('false')
    // 只读态照样把 Markdown 渲染出来（与编辑态同一套渲染规则）
    expect(surface.html()).toContain('<strong>粗</strong>')
  })

  it('只读态不参与 v-model（flush 空操作），与旧 Vditor.preview 行为一致', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '**粗**', mode: 'preview' } })
    await settle()
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('modelValue 为 null/undefined 时归一为空串（不炸在 undefined 上）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: null } })
    await settle()
    expect(wrapper.find('.tiptap').exists()).toBe(true)
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['']])
  })

  it('flush() 强制回传编辑器当前值（保存前防丢最后一次输入）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲\n\n乙' } })
    await settle()
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['甲\n\n乙']])
  })

  it('失焦同样强制回传（blur → flush）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲\n\n乙' } })
    await settle()
    await wrapper.find('.tiptap').trigger('blur')
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['甲\n\n乙']])
  })

  it('外部改值同步进编辑器，且**不回声**（setContent 不触发 update:modelValue）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: 'a' } })
    await settle()
    await wrapper.setProps({ modelValue: 'b' })
    await settle()
    // 回写自己不该再 emit 一次，否则父组件会被自己的值「顶」成脏
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['b']])
  })

  it('height 透传到编辑区（只读态忽略，按内容自适应）', async () => {
    const editable = mount(RichTextEditor, { props: { modelValue: '', height: '280px' } })
    await settle()
    expect(editable.find('.rich-text-body').attributes('style')).toContain('280px')

    const readonly = mount(RichTextEditor, {
      props: { modelValue: '', mode: 'preview', height: '280px' },
    })
    await settle()
    expect(readonly.find('.rich-text-body').attributes('style')).toBeUndefined()
  })

  it('编辑区和预览区自动折行，汉字与长数字串都按宽度换行', () => {
    const code = stripComments(editorSource())
    expect(code, 'Tiptap 必须恢复 pre-wrap 自动折行').toMatch(
      /\.rich-text-editor\s*:deep\(\.tiptap\)\s*\{[^}]*white-space:\s*pre-wrap;/s,
    )
    expect(code, '无空格长串必须在必要时断行').toMatch(
      /\.rich-text-editor\s*:deep\(\.tiptap\)\s*\{[^}]*overflow-wrap:\s*anywhere;/s,
    )
    expect(code, '长数字串必须从当前行直接断行，不能整串被推到下一行').toMatch(
      /\.rich-text-editor\s*:deep\(\.tiptap\)\s*\{[^}]*word-break:\s*break-all;/s,
    )
  })

  it('editorId 透传到宿主；未传时按序号兜底且同页唯一', async () => {
    const a = mount(RichTextEditor, { props: { modelValue: '' } })
    const b = mount(RichTextEditor, { props: { modelValue: '' } })
    const idA = a.find('.rich-text-editor').attributes('id')
    const idB = b.find('.rich-text-editor').attributes('id')
    expect(idA).toBeTruthy()
    expect(idB).toBeTruthy()
    expect(idA).not.toBe(idB)

    const c = mount(RichTextEditor, { props: { modelValue: '', editorId: 'rich-history' } })
    expect(c.find('.rich-text-editor').attributes('id')).toBe('rich-history')
  })

  it('placeholder 落到 Tiptap 的占位属性上（仅空文档）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '', placeholder: '请输入说明' } })
    await settle()
    const html = wrapper.find('.tiptap').html()
    expect(html).toContain('is-editor-empty')
    expect(html).toContain('data-placeholder="请输入说明"')
  })
})

describe('RichTextEditor · 切换后的新事实', () => {
  it('工具栏改内容后回传的是 **Markdown**，不是 HTML', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '' } })
    await settle()
    await btn(wrapper, '插入表格（3×3，含表头）').trigger('click')
    await settle()
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toBeTruthy()
    const value = emitted![emitted!.length - 1][0] as string
    expect(value).toContain('| --- |')
    expect(value).not.toContain('<table')
  })

  it('按钮可用性来自 editor.can()：代码块内「粗体」置灰', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '' } })
    await settle()
    expect(btn(wrapper, '粗体（**x**）').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '代码块').trigger('click')
    await settle()
    // 代码块节点不允许任何 mark —— can() 是 schema 的直接结论，不是写死的表
    expect(btn(wrapper, '粗体（**x**）').attributes('disabled')).toBeDefined()
  })

  it('按钮按压态来自 editor.isActive()', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '样例文本' } })
    await settle()
    expect(btn(wrapper, '无序列表').classes()).not.toContain('is-active')
    await btn(wrapper, '无序列表').trigger('click')
    await settle()
    expect(btn(wrapper, '无序列表').classes()).toContain('is-active')
  })

  it('白名单与禁用集无交集；扩展链里 textAlign **只开三档**，且无 图片 / 任务列表（PDF 走样的防线）', () => {
    const ids = RICH_TOOLBAR_ITEMS.map((i) => i.id)
    expect(ids.filter((id) => RICH_TOOLBAR_FORBIDDEN_IDS.includes(id))).toEqual([])

    // 看**展开后**的链（Kit 类扩展的 `.name` 是 kit 名，子扩展要挂进 Editor 才展开）
    const editor = openEditor('')
    try {
      const names = editor.extensionManager.extensions.map((e) => e.name)
      // Phase 114-C：对齐是**有意**开放的能力（落库为块级 `<p style="text-align:…">`，
      // 后端 `form_pdf_service.py` 的 `_BLOCK_ALIGN` 认它）；但**只开三档** ——
      // `justify` 溜进来后端不认、落 PDF 会静默退化，故这里连**配置值**一起钉死。
      const textAlign = editor.extensionManager.extensions.find((e) => e.name === 'textAlign')
      expect(textAlign, '扩展链里应有 textAlign（Phase 114-C 段落对齐）').toBeTruthy()
      expect(
        (textAlign?.options as { alignments?: string[] }).alignments,
        'textAlign 只许三档，不得含 justify',
      ).toEqual(['left', 'center', 'right'])
      for (const forbidden of ['image', 'taskList', 'taskItem']) {
        expect(names, `扩展链里不该有 ${forbidden}`).not.toContain(forbidden)
      }
      expect(names).toContain('table')
      expect(names).toContain('markdown')
      expect(names).toContain('underline')
    } finally {
      editor.destroy()
    }
  })

  it('每个工具项的 can() 都能在真 Editor 上求值，且产物是白名单内形态', () => {
    const editor = openEditor('样例文本')
    try {
      editor.commands.setTextSelection(2)
      for (const item of RICH_TOOLBAR_ITEMS) {
        expect(typeof item.can(editor), `${item.id}.can 应返回 boolean`).toBe('boolean')
      }
      // 下划线必须出 `<u>`（不是 Tiptap 默认的 `++…++`），颜色/字号必须出受控 span
      // （必须先选中文字：光标态下 toggleUnderline 只是「给后续输入挂 stored mark」，不改已存在文本）
      const underline = RICH_TOOLBAR_ITEMS.find((i) => i.id === 'underline')!
      editor.commands.selectAll()
      underline.run(editor)
      expect(editor.getMarkdown()).toBe('<u>样例文本</u>')
      expect(editor.getMarkdown()).not.toContain('++')

      const red = RICH_TOOLBAR_COLORS.find((i) => i.id === 'color-red')!
      editor.commands.selectAll()
      red.run(editor)
      expect(editor.getMarkdown()).toContain('color:#ff0000')
    } finally {
      editor.destroy()
    }
  })

  it('DR-005：落库出口按 C 档归一（≥2 连续空行 → 1 个，且**不产出 `&nbsp;`**）', async () => {
    // 依据：decisions/DR-005 裁决补记①（2026-10-14 用户裁决 C 档）+ 当前口径.md §5.4。
    // 为什么要在**组件层**再钉一次：归一函数写得再对，`flush()` 忘了过它也白搭 ——
    // 落库值照样带 `&nbsp;`，而后端白名单不认该实体 → 归档 PDF 印出字面文本。
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲\n\n\n\n\n\n乙' } })
    await settle()
    ;(wrapper.vm as unknown as { flush: () => void }).flush()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['甲\n\n乙']])
  })
})

describe('RichTextEditor · 段落四维（Phase 114-C；Phase 127 拆组；Phase 182 改叫「缩进」）', () => {
  it('选项**全部由值域常量派生**（工具栏里不抄字面量）', () => {
    // Phase 176：只剩三组 —— 「整段缩进」的用户端入口已下线（见下面最后两行断言）
    expect(RICH_TOOLBAR_PARAGRAPH.map((g) => g.id)).toEqual(['firstLine', 'align', 'lineHeight'])
    // Phase 182：组名跟用户文案统一 —— 「首行」→「缩进」（id 仍是 `firstLine`，不动存量）
    expect(RICH_TOOLBAR_PARAGRAPH.map((g) => g.label)).toEqual(['缩进', '对齐', '行距'])
    // 载体：缩进 = 两颗粒按钮；对齐 / 行距 = 图标按钮 + 弹层
    expect(RICH_TOOLBAR_PARAGRAPH.map((g) => g.kind)).toEqual([
      'buttons',
      'dropdown',
      'dropdown',
    ])
    expect(RICH_TOOLBAR_PARAGRAPH_ALIGN.map((i) => i.id)).toEqual(
      BLOCK_ALIGNMENTS.map((value) => `align-${value}`),
    )
    // 缩进（2026-10-16；Phase 182 统一文案；Phase 183 取消两档上限）：零档 + 0…33 —— 按上限**生成**
    const firstLineIds = Array.from(
      { length: FIRST_LINE_INDENT_MAX_LEVEL + 1 },
      (_, level) => `firstLine-${level}`,
    )
    expect(RICH_TOOLBAR_PARAGRAPH_FIRST_LINE.map((i) => i.id)).toEqual(firstLineIds)
    // 34 项 = 0 + 33 档（Phase 183 前是 3 项）—— 少一项就说明上限被写回 2 了
    expect(RICH_TOOLBAR_PARAGRAPH_FIRST_LINE).toHaveLength(FIRST_LINE_INDENT_MAX_LEVEL + 1)
    expect(RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT.map((i) => i.id)).toEqual(
      BLOCK_LINE_HEIGHT_TOKENS.map((value) => `lineHeight-${value}`),
    )
    // 展平 = 各组按序拼接 —— 常量一改，这里自动跟着变；抄字面量就会在这里断掉
    expect(RICH_TOOLBAR_PARAGRAPH_ITEMS.map((i) => i.id)).toEqual([
      ...firstLineIds,
      ...BLOCK_ALIGNMENTS.map((value) => `align-${value}`),
      ...BLOCK_LINE_HEIGHT_TOKENS.map((value) => `lineHeight-${value}`),
    ])
    // 零档 id：Phase 127 **语义不变**（仍是「该维没设」的等价物）
    expect(RICH_TOOLBAR_PARAGRAPH_NEUTRAL_IDS).toEqual([
      'align-left',
      'indent-0',
      'firstLine-0',
      'lineHeight-1',
    ])
    // 反向：**整段缩进**不在工具栏段组里（入口已下线），但**值域本身仍在** ——
    // 存量 `margin-left` 的读回与 PDF 渲染都靠它，删了就断链
    expect(RICH_TOOLBAR_PARAGRAPH.map((g) => g.id)).not.toContain('indent')
    expect(RICH_TOOLBAR_PARAGRAPH_ITEMS.map((i) => i.id).some((id) => id.startsWith('indent-')))
      .toBe(false)
    expect(RICH_TOOLBAR_PARAGRAPH_INDENT.map((i) => i.id)).toEqual([
      'indent-0',
      ...BLOCK_INDENT_TOKENS.map((_, index) => `indent-${index + 1}`),
    ])
  })

  it('与禁用集**无交集**，且 `justify` 永久留在禁用集里', () => {
    const ids = RICH_TOOLBAR_PARAGRAPH_ITEMS.map((i) => i.id)
    expect(ids.filter((id) => RICH_TOOLBAR_FORBIDDEN_IDS.includes(id))).toEqual([])
    expect(RICH_TOOLBAR_FORBIDDEN_IDS).toContain('justify')
  })

  it('每个段落档位的 can() 都能在真 Editor 上求值', () => {
    const editor = openEditor('样例文本')
    try {
      editor.commands.setTextSelection(2)
      // 含已下线入口的「整段缩进」—— 它的命令仍要可用（存量内容还得能改）
      for (const item of PARAGRAPH_ITEM_POOL) {
        expect(typeof item.can(editor), `${item.id}.can 应返回 boolean`).toBe('boolean')
      }
    } finally {
      editor.destroy()
    }
  })

  it('应用后产出**后端白名单内**的块级形态（逐档 + 组合 + 回到中性）', () => {
    /**
     * 在**新文档**上依次应用若干档位，返回 Markdown。
     * 每例各起一个 Editor —— 三个维度**互相独立**（改了缩进不该动对齐），
     * 复用同一个 Editor 会让上一例的残留混进来、断言就变成假的。
     */
    const applyAll = (...ids: string[]): string => {
      const editor = openEditor('甲')
      try {
        for (const id of ids) {
          const item = paragraphItem(id)
          expect(item, `找不到段落档位 ${id}`).toBeTruthy()
          editor.commands.setTextSelection(1)
          item!.run(editor)
        }
        return editor.getMarkdown()
      } finally {
        editor.destroy()
      }
    }
    // 单档：一律 `<p style="…">`
    expect(applyAll('align-center')).toBe('<p style="text-align:center">甲</p>')
    expect(applyAll('indent-2')).toBe('<p style="margin-left:72pt">甲</p>')
    expect(applyAll('lineHeight-1.5')).toBe('<p style="line-height:1.5">甲</p>')
    // 组合：**一个**标签，声明顺序固定 text-align → margin-left → line-height
    expect(applyAll('align-right', 'indent-2', 'lineHeight-1.5')).toBe(
      '<p style="text-align:right;margin-left:72pt;line-height:1.5">甲</p>',
    )
    // 回到**零档** → 该声明**消失**（不是留个空壳；另外两维不受影响）
    expect(applyAll('align-right', 'indent-2', 'lineHeight-1.5', 'indent-0')).toBe(
      '<p style="text-align:right;line-height:1.5">甲</p>',
    )
    expect(applyAll('align-right', 'lineHeight-1')).toBe('<p style="text-align:right">甲</p>')
    // 对齐的零档 = 「左对齐」：与「什么都没设」等价 → **不产出** `text-align`
    // （`left` 是**第三个**非 canonical 形态，与 `indent: 0` / `line-height: 1` 同族）
    expect(applyAll('align-left')).toBe('甲')
    // 三维**同时为零** → **整条 `<p style>` 不产出**
    expect(applyAll('align-left', 'indent-0', 'lineHeight-1')).toBe('甲')
  })

  const ALIGN_LABELS = ['左对齐', '居中', '右对齐'] as const

  it('ⓐ 对齐 = **图标按钮 + 弹层**（三条横线自绘），选中即执行且收起', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()

    // 触发器：自绘 SVG（三条横线）—— 不是图标库里的现成项
    const trigger = menuTrigger(wrapper, '段落对齐')
    expect(trigger.exists()).toBe(true)
    expect(trigger.find('svg.rt-icon-align').findAll('line')).toHaveLength(3)

    await openMenuPanel(wrapper, '段落对齐')
    const items = wrapper.findAll('.rt-align-panel .rt-menu-item')
    expect(items).toHaveLength(3)
    expect(items.map((item) => item.find('.rt-menu-item-label').text())).toEqual([
      ...ALIGN_LABELS,
    ])
    // 弹层里每一项**自己带方向的 SVG**（几何与触发器同源）
    for (const item of items) {
      expect(item.find('svg.rt-icon-align').findAll('line'), item.text()).toHaveLength(3)
    }
    // 未设对齐 → 勾在「左对齐」（`left` 是零档，落库归一删除，但方向默认就是左）
    expect(wrapper.find('.rt-align-panel .rt-menu-item.is-active').text()).toContain('左对齐')

    await items[1].trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('<p style="text-align:center">甲</p>')
    expect(wrapper.find('.rt-align-panel').exists(), '选完自动收起').toBe(false)
  })

  it('ⓐb 光标落在**存量居中段落**里 → 触发器画的是「居中」（不靠刚点过）', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-align:center">甲</p>' },
    })
    await settle()
    editorOf(wrapper).commands.setTextSelection(1)
    await settle()

    // 中间那条短线的左端：齐左 = 2 / 居中 = 4 / 齐右 = 6（可用宽 12、线宽 8）
    const middle = menuTrigger(wrapper, '段落对齐').findAll('line')[1]
    expect(middle.attributes('x1')).toBe('4')

    await openMenuPanel(wrapper, '段落对齐')
    expect(wrapper.find('.rt-align-panel .rt-menu-item.is-active').text()).toContain('居中')
  })

  it('ⓑ **各维各自显示当前值**：居中 + 1.5 倍行距（+ 存量 margin-left 仍读得回）', async () => {
    // 旧结构的病根：唯一那个下拉只能显示**一个**「最具体」值，其余维是隐式状态。
    // Phase 176：整段缩进**不再有控件**，故这里只对「对齐 / 行距」两个入口断言；
    // `margin-left` 的读回由本文件后面的往返用例守（入口下线 ≠ 值丢失）。
    const markdown = '<p style="text-align:center;margin-left:72pt;line-height:1.5">甲</p>'
    const wrapper = mount(RichTextEditor, { props: { modelValue: markdown } })
    await settle()
    editorOf(wrapper).commands.setTextSelection(1)
    await settle()

    // ① 对齐 → 触发器上的横线画的是「居中」
    expect(menuTrigger(wrapper, '段落对齐').findAll('line')[1].attributes('x1')).toBe('4')

    // ② 行距 → **自己那个**触发器显示 1.5 倍
    expect(menuTrigger(wrapper, '段落行距').text()).toContain('1.5 倍')
    await openMenuPanel(wrapper, '段落行距')
    expect(wrapper.find('.rt-lineheight-panel .rt-menu-item.is-active').text()).toContain('1.5 倍')

    // ③ 存量 margin-left 读回后**原样写回**（72pt 那一段没被动过）
    expect(editorOf(wrapper).getMarkdown()).toBe(markdown)
  })

  it('ⓒ 行距弹层 3 项、**没有任何 `<optgroup>`**；整段缩进**没有入口**', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()

    expect(wrapper.find('select[title="段落缩进"]').exists(), '整段缩进入口已下线').toBe(false)
    expect(menuTrigger(wrapper, '段落缩进').exists()).toBe(false)

    await openMenuPanel(wrapper, '段落行距')
    const items = wrapper.findAll('.rt-lineheight-panel .rt-menu-item')
    expect(items).toHaveLength(3)
    expect(items.map((item) => item.find('.rt-menu-item-label').text())).toEqual([
      '单倍',
      '1.5 倍',
      '2 倍',
    ])
    expect(wrapper.findAll('optgroup'), '不再是混排下拉').toHaveLength(0)
  })

  it('ⓔ **源码反向断言**：混排下拉与整段缩进入口不许回流', () => {
    // 为什么直接审源码：DOM 断言只能证明「现在长这样」，抓不到「被人改回混排下拉」；
    // 而混排下拉的回归**不会报错**、只在用户用的时候才难受 —— 必须钉在源码上。
    const code = stripComments(editorSource())
    expect(code, '模板里不许再有 `<optgroup>`').not.toContain('<optgroup')
    expect(code, '旧的中性下拉兜底（取「最具体项」）已删').not.toContain('activeParagraphId')
    expect(code, '小号灰字标签已被前导图标顶替').not.toContain('rt-select-label')
    // 三条正向锚点：对齐弹层 + 行距弹层 + 首行步进**都在**
    expect(code).toContain('RICH_TOOLBAR_PARAGRAPH_ALIGN')
    expect(code).toContain('RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT')
    expect(code).toContain('stepFirstLineIndent')
    // 反向：**整段缩进**的入口（那颗 `»` 图标与常量）已从组件里彻底移除
    expect(code, '整段缩进入口已下线').not.toContain('RICH_TOOLBAR_PARAGRAPH_INDENT')
    expect(code).not.toContain('IconIndent')
  })

  it('存量「默认值形态」保存后**归一消失**（非 canonical：text-align:left / margin-left:0pt / line-height:1）', () => {
    // 依据：《当前口径》§5.5「非 canonical 形态 = 三个默认值」—— **默认值不是内容**。
    // 这三个值的正确行为是**归一**，故语料里**不许**把它们写成「保真」用例（Step D）。
    const normalize = (md: string): string => {
      const editor = openEditor(md)
      try {
        return editor.getMarkdown()
      } finally {
        editor.destroy()
      }
    }
    expect(normalize('<p style="text-align:left">甲</p>')).toBe('甲')
    expect(normalize('<p style="margin-left:0pt">甲</p>')).toBe('甲')
    expect(normalize('<p style="line-height:1">甲</p>')).toBe('甲')
    // 2026-10-16：`text-indent`（首行）的零档同理（`text-indent:0pt` 不是 canonical，保存后消失）
    expect(normalize('<p style="text-indent:0pt">甲</p>')).toBe('甲')
    expect(normalize('<p style="text-align:left;line-height:1">甲</p>')).toBe('甲')
    // 对照：非零档**保真**（「归一」不是「一律清空」）
    expect(normalize('<p style="text-align:center">甲</p>')).toBe(
      '<p style="text-align:center">甲</p>',
    )
  })
})

describe('RichTextEditor · Phase 131（标题也能挂段落属性 + 色板扩档）', () => {
  // 含已下线的「整段缩进」—— 存量的 `margin-left` 仍要能改、能写回
  const byId = (id: string) => paragraphItem(id)!

  /**
   * 在**新文档**上依次应用若干档位后返回 Markdown。
   * 每例各起一个 Editor —— 段落三维**互相独立**，复用同一个会让上一例的残留混进来。
   */
  const applyOn = (markdown: string, ...ids: string[]): string => {
    const editor = openEditor(markdown)
    try {
      for (const id of ids) {
        const item = byId(id)
        expect(item, `找不到档位 ${id}`).toBeTruthy()
        item.run(editor)
      }
      return editor.getMarkdown()
    } finally {
      editor.destroy()
    }
  }

  it('⑳ 标题里三档**都生效**，产出 `<hN style>` 且声明顺序与 `<p>` 同款', () => {
    // 2026-10-16 用户报告：光标在标题里时对齐按钮**置灰**、缩进 / 行距下拉**能点但没反应**
    //（根因 = 命令写死 `updateAttributes('paragraph')`，在标题上落空且不报错）。
    // ⚠️ 文档一律用「标题 + 正文」的真实形态：Tiptap 的 `TrailingNode` 会在**以标题结尾**
    // 的文档后补一个空段落（既有行为，与本批无关），带尾随正文就不受它影响。
    const doc = '## 甲\n\n乙'
    expect(applyOn(doc, 'align-center')).toBe('<h2 style="text-align:center">甲</h2>\n\n乙')
    expect(applyOn(doc, 'indent-2')).toBe('<h2 style="margin-left:72pt">甲</h2>\n\n乙')
    expect(applyOn(doc, 'lineHeight-1.5')).toBe('<h2 style="line-height:1.5">甲</h2>\n\n乙')
    // 组合：**一个**标签，顺序固定 text-align → margin-left → line-height（与 `<p>` 同）
    expect(applyOn(doc, 'align-right', 'indent-2', 'lineHeight-2')).toBe(
      '<h2 style="text-align:right;margin-left:72pt;line-height:2">甲</h2>\n\n乙',
    )
    // 回到零档 → 该声明消失（不是留个空壳）
    expect(applyOn(doc, 'align-right', 'indent-2', 'indent-0')).toBe(
      '<h2 style="text-align:right">甲</h2>\n\n乙',
    )
    // 三维**同时为零** → **整条** `<hN style>` 不产出，退回 `## ` 旧形态
    expect(applyOn(doc, 'align-left', 'indent-0', 'lineHeight-1')).toBe(doc)
  })

  it('⑳b H1–H6 **六档**都能挂（档位不许丢）；无属性时旧形态逐字不变', () => {
    for (let level = 1; level <= 6; level += 1) {
      const atx = `${'#'.repeat(level)} 甲`
      // 档位是靠 `Heading` 自带的 `level` 属性 —— 丢掉它就会「六个标题全变 H1」
      expect(applyOn(`${atx}\n\n乙`, 'indent-1')).toBe(
        `<h${level} style="margin-left:36pt">甲</h${level}>\n\n乙`,
      )
      // 无块级属性 → **交回上游**的 `## `，绝不是 `<hN>` 空壳
      expect(applyOn(atx)).toBe(atx)
    }
  })

  it('⑳c 存量 `<hN style>` 能读回（往返逐字一致）—— 后端 Phase 125-A2 吃同一形态', () => {
    for (const md of [
      '<h1 style="text-align:center">甲</h1>',
      '<h3 style="margin-left:108pt;line-height:2">甲</h3>',
      '<h6 style="text-align:right">甲</h6>',
    ]) {
      expect(applyOn(md), md).toBe(md)
    }
    // 非 canonical 的默认值形态：标题同样**归一消失**（与 `<p>` 同口径）
    expect(applyOn('<h2 style="text-align:left">甲</h2>')).toBe('## 甲')
    expect(applyOn('<h2 style="line-height:1">甲</h2>')).toBe('## 甲')
  })

  it('⑳d 置灰判据是**能力**不是「是不是正文」：标题里可用、代码块里置灰', async () => {
    const inHeading = mount(RichTextEditor, { props: { modelValue: '## 甲' } })
    await settle()
    // 光标默认在文首（= 标题内）
    expect(menuTrigger(inHeading, '段落行距').attributes('disabled')).toBeUndefined()
    expect(
      btn(inHeading, '增加缩进').attributes('disabled'),
      'Phase 176：缩进是两颗粒按钮，判据同源',
    ).toBeUndefined()
    expect(byId('indent-2').can(editorOf(inHeading))).toBe(true)

    const inCode = mount(RichTextEditor, { props: { modelValue: '```\n甲\n```' } })
    await settle()
    // 代码块挂不了块级属性 → 行距 / 缩进**都置灰**（而不是「能点但没反应」）
    expect(menuTrigger(inCode, '段落行距').attributes('disabled')).toBeDefined()
    expect(menuTrigger(inCode, '段落对齐').attributes('disabled')).toBeDefined()
    expect(btn(inCode, '增加缩进').attributes('disabled')).toBeDefined()
    expect(btn(inCode, '减少缩进').attributes('disabled')).toBeDefined()
  })

  it('⑳e **源码反向断言**：段落三维命令里不许再写死 `\'paragraph\'` 落点', () => {
    // 为什么审源码：写死后的失败是**静默的**（不报错、不改内容），DOM 断言抓不到「被改回去」。
    const fileUrl = new URL('../utils/tiptapToolbar.ts', import.meta.url)
    const code = stripComments(readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8'))
    expect(code, '落点必须走 currentBlockType()').not.toContain("updateAttributes('paragraph'")
    expect(code, '读当前档位同理').not.toContain("getAttributes('paragraph'")
    expect(code).toContain('export function currentBlockType')
    expect(code).toContain('export function canApplyBlockStyle')
  })

  it('㉑ 色板 50 档 = 10 基色 × 5 深浅：id / value 全唯一、hex 全小写、基色锚点未动', async () => {
    const BASE_IDS = [
      'color-darkred',
      'color-red',
      'color-orange',
      'color-yellow',
      'color-green',
      'color-darkgreen',
      'color-blue',
      'color-darkblue',
      'color-purple',
      'color-gray',
    ] as const
    expect(COLOR_TINT_RATIOS, '5 行深浅').toHaveLength(5)
    expect(RICH_COLOR_PRESETS).toHaveLength(50)
    expect(new Set(RICH_COLOR_PRESETS.map((p) => p.id)).size, 'id 不许重复').toBe(50)
    expect(new Set(RICH_COLOR_PRESETS.map((p) => p.value)).size, '色值不许重复').toBe(50)
    expect(
      RICH_COLOR_PRESETS.every((p) => /^#[0-9a-f]{6}$/.test(p.value)),
      'hex 一律小写（与存量同形，便于字节比对）',
    ).toBe(true)

    // 第一行 = Phase 118 那 10 档，**id 逐字未改**（锚点，改名就是改存量认知）
    expect(RICH_COLOR_PRESETS.slice(0, 10).map((p) => p.id)).toEqual([...BASE_IDS])
    expect(RICH_COLOR_PRESETS[1].value, 'color-red 锚点一字未改').toBe('#ff0000')
    // **列 = 基色**：第二行（浅 20%）对每个基色都要有一项 —— 面板 CSS 是 10 列，靠这条对上
    expect(RICH_COLOR_PRESETS.slice(10, 20).map((p) => p.id)).toEqual(
      BASE_IDS.map((id) => `${id}-t20`),
    )

    // 组件：色块数 == 常量推导值（预设与 UI 不会各说各话）
    const wrapper = mount(RichTextEditor, { props: { modelValue: '' } })
    await settle()
    await openColorPanel(wrapper)
    expect(wrapper.findAll('.rt-color-swatch')).toHaveLength(RICH_TOOLBAR_COLORS.length)
    expect(wrapper.findAll('.rt-color-swatch')).toHaveLength(51)
  })

  it('2026-10-16 首行 `text-indent`：与「整段缩进」`margin-left` **互不干扰**（Phase 182 文案统一为「缩进」）', () => {
    // 用户实测反馈：原来那个「缩进」是 `margin-left`（**整段**左缩进）→ 长串折行后**每一行**
    // 都被推右（「两行都缩进、左边空一片」）。`text-indent`（首行）**只推第一行**。
    const apply = (...ids: string[]): string => {
      const editor = openEditor('甲')
      try {
        for (const id of ids) {
          const item = paragraphItem(id)
          expect(item, `找不到档位 ${id}`).toBeTruthy()
          editor.commands.setTextSelection(1)
          item!.run(editor)
        }
        return editor.getMarkdown()
      } finally {
        editor.destroy()
      }
    }
    // 逐档产出自己的 token（Phase 183：档位 = 12pt 的整数倍，值域来自 `firstLineIndentToken()`）
    expect(apply('firstLine-1')).toBe('<p style="text-indent:12pt">甲</p>')
    expect(apply('firstLine-2')).toBe('<p style="text-indent:24pt">甲</p>')
    expect(apply('firstLine-3')).toBe('<p style="text-indent:36pt">甲</p>')
    expect(apply('firstLine-5')).toBe('<p style="text-indent:60pt">甲</p>')
    // 零档 → **不产出**（与另三个默认值同族）
    expect(apply('firstLine-2', 'firstLine-0')).toBe('甲')
    // 与整段缩进**并存**：`text-indent` **追加在末尾** ⇒ 既有形态
    //（`text-align` → `margin-left` → `line-height`）**逐字不变**
    expect(apply('indent-2', 'firstLine-2')).toBe(
      '<p style="margin-left:72pt;text-indent:24pt">甲</p>',
    )
    expect(apply('align-right', 'indent-1', 'lineHeight-1.5', 'firstLine-1')).toBe(
      '<p style="text-align:right;margin-left:36pt;line-height:1.5;text-indent:12pt">甲</p>',
    )
    // 互不干扰：动首行不碰另外三维；动整段缩进也不碰首行
    expect(apply('align-center', 'firstLine-1', 'firstLine-0')).toBe(
      '<p style="text-align:center">甲</p>',
    )
    expect(apply('firstLine-1', 'indent-1')).toBe(
      '<p style="margin-left:36pt;text-indent:12pt">甲</p>',
    )
  })

  it('Phase 176 / 182 / 183 缩进：**两颗粒图标按钮连续步进**（0→1→2→3→4→5），2 档不再置灰', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()

    // 初始 0 → 「减少」置灰、「增加」可用
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeDefined()
    expect(btn(wrapper, '增加缩进').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '增加缩进').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('<p style="text-indent:12pt">甲</p>')
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '增加缩进').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('<p style="text-indent:24pt">甲</p>')
    // ⚠️ Phase 183 的核心：**2 档不再置灰**（旧口径到这里就停了）
    expect(
      btn(wrapper, '增加缩进').attributes('disabled'),
      '2 档时「增加缩进」必须仍可用',
    ).toBeUndefined()

    // 3 / 4 / 5 档继续加 —— 每档 +12pt（36 / 48 / 60pt）
    for (const [level, token] of [
      [3, '36pt'],
      [4, '48pt'],
      [5, '60pt'],
    ] as const) {
      await btn(wrapper, '增加缩进').trigger('click')
      await settle()
      expect(editorOf(wrapper).getMarkdown(), `${level} 档`).toBe(
        `<p style="text-indent:${token}">甲</p>`,
      )
    }

    // 再一路减回 0（4 → 3 → 2 → 1 → 0）
    for (const token of ['48pt', '36pt', '24pt', '12pt']) {
      await btn(wrapper, '减少缩进').trigger('click')
      await settle()
      expect(editorOf(wrapper).getMarkdown()).toBe(`<p style="text-indent:${token}">甲</p>`)
    }
    await btn(wrapper, '减少缩进').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('甲')
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeDefined()
  })

  it('Phase 183 缩进：上限 **33 档（396pt）** 置灰「增加」，**32 档（384pt）仍可加**', async () => {
    const atMax = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:396pt">甲</p>' },
    })
    await settle()
    expect(btn(atMax, '增加缩进').attributes('disabled'), '33 档是上限').toBeDefined()
    expect(btn(atMax, '减少缩进').attributes('disabled')).toBeUndefined()

    const at32 = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:384pt">甲</p>' },
    })
    await settle()
    expect(btn(at32, '增加缩进').attributes('disabled'), '32 档还能加').toBeUndefined()

    await btn(at32, '增加缩进').trigger('click')
    await settle()
    // 从 32 加到 33 → 正好落在上限 396pt，不越界
    expect(editorOf(at32).getMarkdown()).toBe('<p style="text-indent:396pt">甲</p>')
    expect(btn(at32, '增加缩进').attributes('disabled')).toBeDefined()
  })

  it('Phase 183 值域：**36pt / 60pt 读回 3 / 5 档**，非整档与 `em` 一律 0', () => {
    // 读回（`text-indent` → 档位）
    expect(firstLineIndentLevelFromCss('36pt')).toBe(3)
    expect(firstLineIndentLevelFromCss('60pt')).toBe(5)
    expect(firstLineIndentLevelFromCss('396pt')).toBe(FIRST_LINE_INDENT_MAX_LEVEL)
    // 不合法：非 12 的整数倍 / em / 超上限 / 零档 / 负值
    for (const value of ['40pt', '2em', '420pt', '0pt', '-12pt', '12', 'pt']) {
      expect(firstLineIndentLevelFromCss(value), value).toBe(0)
    }
    // 正向（档位 → token）
    expect(firstLineIndentToken(1)).toBe('12pt')
    expect(firstLineIndentToken(3)).toBe('36pt')
    expect(firstLineIndentToken(33)).toBe('396pt')
    expect(firstLineIndentToken(34)).toBeNull()
    expect(firstLineIndentToken(0)).toBeNull()
    // 单步规则自洽：33 × 12 = 396（改了任一端，这条会先断）
    expect(BLOCK_FIRST_LINE_INDENT_STEP_PT * FIRST_LINE_INDENT_MAX_LEVEL).toBe(
      MAX_FIRST_LINE_INDENT_PT,
    )
  })

  it('Phase 183 缩进：**存量 3 档以上**（`text-indent:60pt`）也能读回并继续加减', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:60pt">甲</p>' },
    })
    await settle()
    // 5 档：两颗都可用（既不是 0 也不是上限）—— 说明档位真的**读出来了**
    expect(btn(wrapper, '增加缩进').attributes('disabled')).toBeUndefined()
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '减少缩进').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('<p style="text-indent:48pt">甲</p>')
  })

  it('Phase 176 / 182 缩进：**存量 `text-indent:24pt` 读成档位 2**（不再是上限）', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '<p style="text-indent:24pt">甲</p>' },
    })
    await settle()
    // 2 档：两颗都可用 —— Phase 183 前这里「增加」是灰的
    expect(btn(wrapper, '增加缩进').attributes('disabled')).toBeUndefined()
    expect(btn(wrapper, '减少缩进').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '减少缩进').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toBe('<p style="text-indent:12pt">甲</p>')
  })

  it('Phase 182 缩进按钮：**纯图标**（无裸露文字）、左右箭头方向相反、组上有 `aria-label="缩进"`', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()

    // ① 用户可见文案统一成「缩进」——「首行缩进」四个字一个都不许留
    expect(wrapper.text()).not.toContain('首行缩进')

    // ② 两颗粒都是**图标**：有 svg、没有文字字形、按钮自身**一个字都没有**
    for (const title of ['减少缩进', '增加缩进']) {
      const button = btn(wrapper, title)
      expect(button.find('svg.rt-icon-indent').exists(), title).toBe(true)
      expect(button.find('.rt-glyph').exists(), title).toBe(false)
      expect(button.text(), title).toBe('')
      // `title` 与 `aria-label` 同值（前者是定位契约，后者是无障碍名）
      expect(button.attributes('aria-label')).toBe(title)
    }

    // ③ 两颗箭头方向**相反**（同一张图镜像：减少朝左 / 增加朝右）
    const arrows = wrapper.findAll('.rt-icon-indent polyline').map((p) => p.attributes('points'))
    expect(arrows).toHaveLength(2)
    expect(arrows[0]).not.toBe(arrows[1])

    // ④ 组容器带语义：屏幕阅读器读到的是「缩进」这一组，而不是两颗无名按钮
    const group = wrapper.find('.rt-firstline')
    expect(group.attributes('role')).toBe('group')
    expect(group.attributes('aria-label')).toBe('缩进')
    expect(group.text(), '整组不许有裸露文字').toBe('')
  })
})

describe('RichTextEditor · Phase 118 编辑器体验批（图标化 / 撤销重做 / 表格编辑 / 值域）', () => {
  it('⑩ 图标化：B / I / U / S 用字母字形，其余按钮用图标；`title` 契约保留、`label` 落到 `aria-label`', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '' } })
    await settle()

    // 字母族：字形就是 Word 按钮上的那四个字母 —— **不给它们找图标**（找不到比字母更好的）
    for (const [title, glyph] of [
      ['粗体（**x**）', 'B'],
      ['斜体（*x*）', 'I'],
      ['下划线（<u>x</u>）', 'U'],
      ['删除线（~~x~~）', 'S'],
      ['行内代码（`x`）', '<>'],
    ] as const) {
      expect(btn(wrapper, title).find('.rt-glyph').text(), title).toBe(glyph)
    }
    // 字母各自带自己的样式：B 加粗 / I 斜体 / U 下划线 / S 删除线
    expect(btn(wrapper, '粗体（**x**）').find('.rt-glyph').classes()).toContain('rt-glyph-bold')
    expect(btn(wrapper, '斜体（*x*）').find('.rt-glyph').classes()).toContain('rt-glyph-italic')
    expect(btn(wrapper, '下划线（<u>x</u>）').find('.rt-glyph').classes()).toContain(
      'rt-glyph-underline',
    )
    expect(btn(wrapper, '删除线（~~x~~）').find('.rt-glyph').classes()).toContain('rt-glyph-strike')

    // 图标族：语义按钮渲染 svg 图标，且**不再有裸露文字**（文字只留在 title / aria-label）
    for (const title of [
      '无序列表',
      '有序列表',
      '引用块',
      '代码块',
      '分隔线（---）',
      // Phase 119：链接按钮的 title 改过（旧值教 Markdown 源码语法）→ 从常量取，不抄字面量
      RICH_LINK_TITLE,
      '插入表格（3×3，含表头）',
      '清除所选文字的格式',
      '撤销（Ctrl+Z）',
      '重做（Ctrl+Y）',
    ]) {
      const button = btn(wrapper, title)
      expect(button.find('.rt-icon').exists(), title).toBe(true)
      expect(button.find('.rt-glyph').exists(), title).toBe(false)
      expect(button.text(), title).toBe('')
    }

    // 契约恒是 title；label 仍在（aria-label）——「万一有人还按文字找」
    expect(btn(wrapper, '粗体（**x**）').attributes('title')).toBe('粗体（**x**）')
    expect(btn(wrapper, '粗体（**x**）').attributes('aria-label')).toBe('粗体')
    expect(btn(wrapper, '无序列表').attributes('aria-label')).toBe('无序列表')
  })

  it('⑪ 撤销 / 重做：初始都不可用；改一次后可撤销；撤销后「重做」转为可用', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    expect(btn(wrapper, '撤销（Ctrl+Z）').attributes('disabled')).toBeDefined()
    expect(btn(wrapper, '重做（Ctrl+Y）').attributes('disabled')).toBeDefined()

    await btn(wrapper, '分隔线（---）').trigger('click')
    await settle()
    expect(btn(wrapper, '撤销（Ctrl+Z）').attributes('disabled')).toBeUndefined()

    await btn(wrapper, '撤销（Ctrl+Z）').trigger('click')
    await settle()
    // 可撤销的栈空了 → 撤销重新置灰；同时「重做」有了内容
    expect(btn(wrapper, '撤销（Ctrl+Z）').attributes('disabled')).toBeDefined()
    expect(btn(wrapper, '重做（Ctrl+Y）').attributes('disabled')).toBeUndefined()
  })

  it('⑫ 表格编辑下拉：**只做 GFM 表达得了的操作**（无合并 / 拆分），且**不在表格内不渲染**', async () => {
    // 结构性反向断言 —— 比「点一遍」更硬：合并 / 拆分单元格做了就是
    // 「编辑器里合并了、存下来丢了、归档 PDF 里没合并」的**静默退化**（GFM 表达不了）。
    expect(RICH_TOOLBAR_TABLE_ITEMS.map((i) => i.id)).toEqual([
      'table-add-row-before',
      'table-add-row-after',
      'table-delete-row',
      'table-add-col-before',
      'table-add-col-after',
      'table-delete-col',
      'table-delete',
    ])
    expect(
      RICH_TOOLBAR_TABLE_ITEMS.some((i) => /merge|split/i.test(i.id)),
      '合并 / 拆分单元格永久不做（GFM 表格表达不了）',
    ).toBe(false)
    expect(
      RICH_TOOLBAR_TABLE_ITEMS.map((i) => i.id).filter((id) =>
        RICH_TOOLBAR_FORBIDDEN_IDS.includes(id),
      ),
    ).toEqual([])

    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    /**
     * 找「表格操作」下拉。
     *
     * ⚠️ Phase 120 起**不能按 `.rt-select-label` 文本找** —— 它已没有可见标签
     * （占位项「表格操作」本身就自明），且不在表格里时**整块不渲染**。
     * 故改用「有没有那条一次性命令的 option」当定位锚；不在表格里时返回 `undefined`。
     */
    const picker = () =>
      wrapper
        .findAll('.rt-select')
        .find((g) => g.find('option[value="table-add-row-after"]').exists())

    // 光标不在表格里 → **整块不渲染**（不是「渲染了但 disabled」；Phase 120 ⑭）
    expect(picker(), '不在表格内不该有表格下拉').toBeUndefined()

    await btn(wrapper, '插入表格（3×3，含表头）').trigger('click')
    await settle()
    expect(picker(), '在表格内应渲染').toBeTruthy()
    expect(picker()!.find('select').attributes('disabled')).toBeUndefined()
    expect(picker()!.findAll('option')).toHaveLength(RICH_TOOLBAR_TABLE_ITEMS.length + 1)

    const rows = () => {
      const emitted = wrapper.emitted('update:modelValue')!
      return (emitted[emitted.length - 1][0] as string)
        .split('\n')
        .filter((line) => line.includes('|')).length
    }
    const before = rows()
    await picker()!.find('select').setValue('table-add-row-after')
    await settle()
    expect(rows()).toBe(before + 1)
    // 跑完**复位**成占位项：这些是一次性命令，不是「档位」，不该停在上次点的那条上
    expect((picker()!.find('select').element as HTMLSelectElement).value).toBe('')
  })

  it('⑭ 表格下拉「渐进显露」：不在表格内整块不渲染（连分隔线一起），在表格内才出现，移出后又消失', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    const picker = () =>
      wrapper
        .findAll('.rt-select')
        .find((g) => g.find('option[value="table-add-row-after"]').exists())
    // 工具栏上的分隔线不止表格那一条（**按钮组之间**也有）—— 故只断言**增减**，不写死总数
    const sepCount = () => wrapper.findAll('.rt-sep').length

    // ① 表格外：**没有这一块** —— 也不是「灰着占位」
    expect(picker()).toBeUndefined()
    // Phase 176：标题 / 字号 / 对齐 / 行距 = **4 个自绘菜单**（颜色是自绘色板，不进这组）
    expect(wrapper.findAll('button.rt-menu-trigger')).toHaveLength(4)
    expect(wrapper.findAll('.rt-select'), '表格外一个原生 select 都没有').toHaveLength(0)
    expect(wrapper.find('.rt-color-trigger .rt-color-dot').exists()).toBe(true)
    // 表格块前那条分隔线是**块的一部分**，必须跟着一起走 —— 否则会留一条**孤线**
    const sepsOutOfTable = sepCount()

    // ② 光标落进表格：出现且**可用**（`canEditTable` 判据不变，只是从 `:disabled` 挪到 `v-if`）
    await btn(wrapper, '插入表格（3×3，含表头）').trigger('click')
    await settle()
    expect(picker()).toBeTruthy()
    // 表格内 = 表外 0 个 + 「表格操作」下拉本身 = **1**
    expect(wrapper.findAll('.rt-select')).toHaveLength(1)
    expect(sepCount(), '表格块自带的那条分隔线也一起出现').toBe(sepsOutOfTable + 1)

    // ③ 撤销插入（表格没了）→ 整块**又消失**，不留残影
    await btn(wrapper, '撤销（Ctrl+Z）').trigger('click')
    await settle()
    expect(picker()).toBeUndefined()
    expect(sepCount(), '分隔线不留孤线').toBe(sepsOutOfTable)
  })

  it('⑮ 文案收敛 + Phase 127 起标签换**前导图标**（可见标签由图标顶替，不是删能力）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()

    // Phase 127 起「段落」不再是一个下拉 → 那条撑宽控件的旧长文案**永久绝迹**
    expect(wrapper.text(), '旧长文案已绝迹').not.toContain('默认（无段落格式）')

    // 「默认色」「默认字号」是与控件重复的同义项 → 自动 / 默认
    expect(RICH_TOOLBAR_COLORS.find((i) => i.id === 'color-default')!.label).toBe('自动')
    expect(RICH_TOOLBAR_SIZES.find((i) => i.id === 'size-default')!.label).toBe('默认')
    // Phase 176：字号档位从**面板**里看（原生 select 已撤）
    await openMenuPanel(wrapper, '字号')
    expect(wrapper.findAll('.rt-size-item')[0].text()).toContain('默认')
    // 颜色已换载体（Phase 121）→ 文案从**色板**里看（先展开面板）
    await openColorPanel(wrapper)
    const none = wrapper.find('.rt-color-swatch.is-none')
    expect(none.exists()).toBe(true)
    expect(none.attributes('aria-label')).toBe('自动')

    // Phase 127 / 176：小号灰字标签**已全部**换成前导视觉（图标 / 字形 `A`）——
    // 「这是什么」由**图标 + aria-label** 承载，故旧文字标签不许回流
    expect(wrapper.findAll('.rt-select-label'), '旧文字标签不许回流').toHaveLength(0)
    expect(menuTrigger(wrapper, '标题').find('.rt-icon').exists()).toBe(true)
    expect(menuTrigger(wrapper, '字号').find('.rt-glyph').text()).toBe('A')
  })

  it('⑫b 表格命令的 can() 在真 Editor 上：表格外一律 false、表格内一律 true', () => {
    const editor = openEditor('甲')
    try {
      for (const item of RICH_TOOLBAR_TABLE_ITEMS) {
        expect(typeof item.can(editor), `${item.id}.can 应返回 boolean`).toBe('boolean')
        expect(item.can(editor), `${item.id} 在表格外应不可用`).toBe(false)
      }
      editor.commands.insertTable({ rows: 3, cols: 3, withHeaderRow: true })
      for (const item of RICH_TOOLBAR_TABLE_ITEMS) {
        expect(item.can(editor), `${item.id} 在表格内应可用`).toBe(true)
      }
    } finally {
      editor.destroy()
    }
  })

  it('⑤ 颜色 **50** 档 / 字号 **16** 档是「预设」而非值域上限；产出的 span 仍是后端认的形态', () => {
    // Phase 131：颜色由 10 档扩到 **50 档**（10 基色 × 5 深浅，见 ㉑）
    expect(RICH_TOOLBAR_COLORS.filter((i) => i.id !== 'color-default')).toHaveLength(50)
    expect(RICH_TOOLBAR_COLORS, '色板 = 自动 + 50 档').toHaveLength(51)
    // Phase 182：字号由 8 档扩到 **Word 标准 16 档**（初号 42pt → 八号 5pt）
    expect(RICH_TOOLBAR_SIZES.filter((i) => i.id !== 'size-default')).toHaveLength(16)
    // 既有锚点不许动：`color-red` 仍是 `#ff0000`（大小写对 PDF 无影响，但存量字节是它）
    expect(RICH_TOOLBAR_COLORS.find((i) => i.id === 'color-red')!.title).toBe('文字颜色：红')

    const editor = openEditor('样例文本')
    try {
      const purple = RICH_TOOLBAR_COLORS.find((i) => i.id === 'color-purple')!
      editor.commands.selectAll()
      purple.run(editor)
      expect(editor.getMarkdown()).toContain('color:#7030a0')

      const wuhao = RICH_TOOLBAR_SIZES.find((i) => i.id === 'size-10.5')!
      editor.commands.selectAll()
      wuhao.run(editor)
      // 小数 pt 照原样写出（后端 `_size_to_pt` 按 float 解析）
      expect(editor.getMarkdown()).toContain('font-size:10.5pt')

      // Phase 182：**极值端**（初号 42pt / 八号 5pt / 六号 7.5pt）同样产出原样 token ——
      // 16 档只是菜单档位，不是值域上限；后端一个都不许"认不出"
      for (const [id, token] of [
        ['size-42', '42pt'],
        ['size-5', '5pt'],
        ['size-7.5', '7.5pt'],
      ] as const) {
        const item = RICH_TOOLBAR_SIZES.find((i) => i.id === id)!
        editor.commands.selectAll()
        item.run(editor)
        expect(editor.getMarkdown(), id).toContain(`font-size:${token}`)
      }
    } finally {
      editor.destroy()
    }
  })

  it('⑤b 组件里色板 / 字号面板的档位数 == 常量推导值（预设与 UI 不会各说各话）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    // Phase 121：颜色的载体是**色板**（原生 select 已撤）→ 这里数**色块**（不是 option）
    await openColorPanel(wrapper)
    expect(wrapper.findAll('.rt-color-swatch')).toHaveLength(RICH_TOOLBAR_COLORS.length)

    // Phase 176：字号从原生 select 换成**自绘面板** → 数面板项
    // Phase 183：每项 = 「A 标尺 + 中文号 + 勾选」—— **不再有 pt 那一列**
    await openMenuPanel(wrapper, '字号')
    const sizeItems = wrapper.findAll('.rt-size-item')
    expect(sizeItems).toHaveLength(RICH_TOOLBAR_SIZES.length)
    expect(sizeItems.map((i) => i.find('.rt-size-name').text())).toEqual([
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
    // pt 列已下线：既没有节点、面板文本里也不许出现任何 `pt`
    expect(wrapper.findAll('.rt-size-value')).toHaveLength(0)
    expect(wrapper.find('.rt-size-panel').text()).not.toMatch(/\d+(\.\d+)?pt/)
  })

  it('⑯ Phase 121：颜色换成**自绘色板**载体 —— 值域一字未动 + a11y 保留 + 选中真的落内容', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    // ① 载体换了：颜色那一组是**自绘色板**（组里没有 `select`）；
    //    Phase 176 起标题 / 字号 / 对齐 / 行距全是自绘弹层 → 工具栏里**一个原生 `select` 都没有**
    expect(wrapper.findAll('select')).toHaveLength(0)
    expect(wrapper.find('.rt-color-trigger').exists()).toBe(true)
    expect(wrapper.find('.rt-color-panel').exists()).toBe(false)

    await openColorPanel(wrapper)

    // ② 值域一字未动：色块数 == `RICH_TOOLBAR_COLORS`（自动 + 50 档），且**一一对应**
    const swatches = wrapper.findAll('.rt-color-swatch')
    expect(swatches).toHaveLength(RICH_TOOLBAR_COLORS.length)
    expect(swatches.map((s) => s.attributes('aria-label'))).toEqual(
      RICH_TOOLBAR_COLORS.map((i) => i.label),
    )

    // ③ 色块**真的带色**（不是一排空方块）：hex 来自预设真源
    //    （jsdom 把 `backgroundColor: '#7030a0'` 归一成 `rgb(112, 48, 160)`，两种写法都认）
    expect(wrapper.find('.rt-color-swatch[aria-label="紫"]').attributes('style')).toMatch(
      /#7030a0|rgb\(112, 48, 160\)/,
    )

    // ④ a11y 保留：触发器有名字 / 展开态；每个色块 title + aria-label + aria-pressed（且反映状态）
    const trigger = wrapper.find('.rt-color-trigger')
    expect(trigger.attributes('aria-label')).toContain('文字颜色')
    expect(trigger.attributes('aria-haspopup')).toBe('true')
    expect(trigger.attributes('aria-expanded')).toBe('true')
    for (const s of swatches) {
      expect(s.attributes('title'), '色块仍以 title 为契约').toBeTruthy()
      expect(s.attributes('aria-label')).toBeTruthy()
      expect(s.attributes('aria-pressed')).toBeDefined()
    }
    // 未着色 → 「自动」是当前档位
    expect(wrapper.find('.rt-color-swatch.is-none').attributes('aria-pressed')).toBe('true')

    // ⑤ 点一个颜色 → 命令真的跑到内容上（不是只改 UI），且面板自动收起
    editorOf(wrapper).commands.selectAll()
    await settle()
    await wrapper.find('.rt-color-swatch[aria-label="紫"]').trigger('click')
    await settle()
    expect(editorOf(wrapper).getMarkdown()).toContain('color:#7030a0')
    expect(wrapper.find('.rt-color-panel').exists()).toBe(false)
  })
})

describe('RichTextEditor · Phase 119 链接交互（文案对齐真实交互 / 空选区提示 / 归档说明）', () => {
  beforeEach(() => {
    linkMock.prompt.mockReset()
    linkMock.warning.mockReset()
  })

  it('⑬a 文案：title 说的是**真实交互**（先选文字、再填地址），不再教看不见的 Markdown 源码语法', () => {
    const link = RICH_TOOLBAR_ITEMS.find((i) => i.id === 'link')!
    expect(link.title).toBe(RICH_LINK_TITLE)
    // 病根就是这句：`[文本](url)` 是**源码写法**，可这是所见即所得编辑器
    expect(link.title).not.toContain('[文本](url)')
    for (const copy of [link.title, RICH_LINK_PROMPT_MESSAGE, RICH_LINK_EMPTY_SELECTION_TIP]) {
      expect(copy, '用户可见的文案里不许再出现 Markdown 源码写法').not.toContain('](')
    }
    // `label` 不动（无障碍名 + 万一有人还按文字找）
    expect(link.label).toBe('链接')
  })

  it('⑬b 空选区点链接 → **不弹地址框**、给明确提示、**不改内容**（旧行为是「点了没反应」）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '甲' } })
    await settle()
    expect(editorOf(wrapper).state.selection.empty, '前置：默认就是空选区').toBe(true)

    await btn(wrapper, RICH_LINK_TITLE).trigger('click')
    await settle()

    expect(linkMock.warning).toHaveBeenCalledWith(RICH_LINK_EMPTY_SELECTION_TIP)
    expect(linkMock.prompt, '没有文字可变成链接 → 不该问地址').not.toHaveBeenCalled()
    expect(wrapper.emitted('update:modelValue'), '内容一字未动').toBeUndefined()
  })

  it('⑬c 选中文字点链接 → 正常弹地址框并建成链接（现状回归）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '样例文本' } })
    await settle()
    editorOf(wrapper).commands.selectAll()
    await settle()

    linkMock.prompt.mockResolvedValueOnce({ value: 'https://example.com' })
    await btn(wrapper, RICH_LINK_TITLE).trigger('click')
    await settle()

    expect(linkMock.warning).not.toHaveBeenCalled()
    expect(linkMock.prompt).toHaveBeenCalledTimes(1)
    // 不在链接内 → 预填是空串（不是上一次的残留）
    expect(linkMock.prompt.mock.calls[0][2].inputValue).toBe('')
    expect(lastValue(wrapper)).toContain('[样例文本](https://example.com)')
  })

  it('⑬d 光标停在**已有链接内**点链接 → **放行**（那是「改地址」的唯一路径），并预填当前 href', async () => {
    const wrapper = mount(RichTextEditor, {
      props: { modelValue: '[样例文本](https://a.example/x)' },
    })
    await settle()
    const editor = editorOf(wrapper)
    editor.commands.setTextSelection(3) // 光标落进链接文字里（**空选区**，但在链接内）
    await settle()
    expect(editor.state.selection.empty, '前置：这是「光标」不是「选区」').toBe(true)
    expect(editor.isActive('link'), '前置：确实在链接内').toBe(true)

    linkMock.prompt.mockResolvedValueOnce({ value: 'https://b.example/y' })
    await btn(wrapper, RICH_LINK_TITLE).trigger('click')
    await settle()

    expect(linkMock.warning, '一刀切拦空选区就会把这条路径堵死').not.toHaveBeenCalled()
    expect(linkMock.prompt.mock.calls[0][2].inputValue).toBe('https://a.example/x')
    expect(lastValue(wrapper)).toContain('https://b.example/y')
  })

  it('⑬e 弹窗里**必须**带上「归档 PDF 只留纯文字」那句说明（存储留 URL、归档丢 URL）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '样例文本' } })
    await settle()
    editorOf(wrapper).commands.selectAll()
    await settle()

    linkMock.prompt.mockResolvedValueOnce({ value: 'https://example.com' })
    await btn(wrapper, RICH_LINK_TITLE).trigger('click')
    await settle()

    const [message, title] = linkMock.prompt.mock.calls[0]
    expect(title).toBe('插入链接')
    // `message` 是 **VNode**（字符串里 `\n` 不生效）→ 自己取文本
    const text = vnodeText(message)
    expect(text).toContain(RICH_LINK_PROMPT_MESSAGE)
    expect(text).toContain('归档 PDF')
    expect(text).toContain(RICH_LINK_ARCHIVE_NOTE)
    // 事实对照：存储里 URL **在**（上面 ⑬c 已断言），归档 PDF 里**不在**
    // （后端 `form_pdf_service.py::_split_inline` 只留文字）—— 所以这句说明不是免责声明，是提醒。
  })

  it('⑬f 用户点「取消」→ 不改内容（拒绝路径不受本批影响）', async () => {
    const wrapper = mount(RichTextEditor, { props: { modelValue: '样例文本' } })
    await settle()
    editorOf(wrapper).commands.selectAll()
    await settle()

    linkMock.prompt.mockRejectedValueOnce(new Error('cancel'))
    await btn(wrapper, RICH_LINK_TITLE).trigger('click')
    await settle()

    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })
})
