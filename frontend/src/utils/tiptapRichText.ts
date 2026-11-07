/**
 * Phase 114：富文本编辑器的 **Markdown 往返钩子**（Mardown 骨架 + 受控内联 HTML）。
 *
 * ## 为什么需要本文件
 *
 * `@tiptap/markdown` 官方默认**不为**下划线 / 颜色 / 字号产出内联 HTML：
 * - `Underline` 的 `renderMarkdown` 硬编码 `` `++…++` ``（Tiptap 私有语法）→ 存回库里变成 `++下划线++`；
 * - `extension-text-style`（颜色 / 字号的宿主）**根本没有** `renderMarkdown` → **静默丢弃**。
 *
 * 也就是：存量里的 `<u>` / `<span style="color:…">` **能正确进编辑器**，
 * 但 `getMarkdown()` 存回时 `<u>` → `++`、**颜色/字号直接消失**。「打开 → 保存」一次就掉格式，
 * 而且**不报错**（门禁不会红，只有用户点保存时才发生）。
 *
 * ## 口径（2026-10-14 用户裁决 1 / 2）
 *
 * 1. 下划线 → **自写 `renderMarkdown` 产出 `<u>`**，后端认 `<u>`（**不认** `++`）；
 *    存储格式与存量一致，不引入第三种语法。
 * 2. 颜色 / 字号 → `<span style="color:…;font-size:…">`，后端渲染成 DOCX run 属性。
 * 3. 属性顺序固定：`color` 在前、`font-size` 在后（保证往返逐字一致 —— 顺序漂移也是字节差异）。
 * 4. **正文空行**（2026-10-14 用户裁决 **C 档**）→ `≥2` 个连续空行归一到 1 个；
 *    出口 = `normalizeEditorMarkdown()`（见本文件末尾，口径见 `docs/当前口径.md` §5.4）。
 * 5. **段落排版**（2026-10-14 裁决，Phase 114-C）→ **块级** `<p style="text-align:…;margin-left:…;line-height:…">`，
 *    三档定值、顺序固定（见本文件 `HtmlParagraph`，口径见 §5.5）；
 *    **标题同构**（Phase 131）→ `<h2 style="…">`（见 `HtmlHeading`，同一套值域与顺序）。
 * 6. **换行语义**（Phase 176）→ Enter = 段落、Shift+Enter = `hardBreak`、
 *    文本节点里的单个 `\n` = **空格**（`normalizeSoftLineBreaks` + `SoftBreakNormalizer`，见本文件中部）。
 *
 * ## 硬约束：钩子必须**判空**
 *
 * 若 `renderMarkdown` 无条件拼标签，非法/空的 textStyle mark 会产出 `<span style="">` 空壳，
 * 或对空内容产出 `<u></u>`。两者都会污染存储与后端白名单。故：
 * - 内容为空 → 原样返回（不套标签）；
 * - style 片段为空 → 只返回内容（不产出 `style=""`）。
 *
 * 实测证据见 `docs/phase114-tiptap-probe.md`；逐字往返由
 * `src/utils/tiptapRichText.roundtrip.spec.ts` 钉死。
 */
import type { Editor, JSONContent } from '@tiptap/core'
import { Extension } from '@tiptap/core'
import { Markdown } from '@tiptap/markdown'
import { Heading } from '@tiptap/extension-heading'
import { Paragraph } from '@tiptap/extension-paragraph'
import { TableKit } from '@tiptap/extension-table'
import { TextAlign } from '@tiptap/extension-text-align'
import { Color, FontSize, TextStyle } from '@tiptap/extension-text-style'
import { Underline } from '@tiptap/extension-underline'
import { Plugin, PluginKey, type EditorState, type Transaction } from '@tiptap/pm/state'
import type { Mark } from '@tiptap/pm/model'
import StarterKit from '@tiptap/starter-kit'

/**
 * `@tiptap/markdown` 传给 `renderMarkdown` 的**合成 mark 节点**。
 *
 * 上游未导出该类型（`renderMarkdown` 也不在 `MarkConfig` 的类型里），这里按其运行时形状声明，
 * 并通过下面的模块增强把它接进 `MarkConfig`，避免 `extend({ renderMarkdown })` 被 TS 判为未知属性。
 */
export interface MarkdownRenderNode {
  type: string
  attrs?: Record<string, unknown>
}

/** `renderMarkdown` 的第二个参数：v2 起是**助手对象**（v1 是字符串数组，别照旧写法写）。 */
export interface MarkdownRenderHelpers {
  renderChildren: (node: MarkdownRenderNode) => string
}

/*
 * 这里的 `any` / 未使用的类型参数是**复刻上游**，不是我选的类型：
 * TS2428 要求接口增强的类型参数列表与 `@tiptap/core` 的声明**逐字一致**，
 * 而上游写的是 `MarkConfig<Options = any, Storage = any>`。故整块临时关掉这两条规则。
 */
/* eslint-disable @typescript-eslint/no-explicit-any, @typescript-eslint/no-unused-vars */
declare module '@tiptap/core' {
  interface MarkConfig<Options = any, Storage = any> {
    /** 见 `MarkdownRenderNode` 的说明：上游未声明，这里补齐以便 `.extend({ renderMarkdown })` 通过类型检查。 */
    renderMarkdown?: (node: MarkdownRenderNode, helpers: MarkdownRenderHelpers) => string
  }
}
/* eslint-enable @typescript-eslint/no-explicit-any, @typescript-eslint/no-unused-vars */

/** 下划线 → `<u>`（而不是 Tiptap 默认的 `++…++`）。空内容不套标签。 */
export const HtmlUnderline = Underline.extend({
  renderMarkdown: (node: MarkdownRenderNode, helpers: MarkdownRenderHelpers): string => {
    const inner = helpers.renderChildren(node)
    return inner ? `<u>${inner}</u>` : inner
  },
})

/**
 * 颜色 / 字号 → `<span style="color:…;font-size:…">`。
 *
 * 两个属性都缺失时**只返回内容**（不产出 `<span style="">` 空壳）—— 这一点是硬约束，
 * 因为后端白名单按 `style` 内的 `color:` / `font-size:` 判定，空 style 会被当非法标签丢弃。
 */
export const HtmlTextStyle = TextStyle.extend({
  renderMarkdown: (node: MarkdownRenderNode, helpers: MarkdownRenderHelpers): string => {
    const inner = helpers.renderChildren(node)
    const attrs = node.attrs ?? {}
    const parts: string[] = []
    if (typeof attrs.color === 'string' && attrs.color) parts.push(`color:${attrs.color}`)
    if (typeof attrs.fontSize === 'string' && attrs.fontSize) parts.push(`font-size:${attrs.fontSize}`)
    if (parts.length === 0) return inner
    return `<span style="${parts.join(';')}">${inner}</span>`
  },
})

/* ------------------------------------------------------------------ *
 * Phase 114-C：**块级**内联 HTML —— 段落排版（对齐 / 缩进 / 行距）
 *
 * 口径见 `docs/当前口径.md` §5.5。**值域定死**（不给自由值），三张表与后端
 * `form_pdf_service.py` 的 `_BLOCK_ALIGN` / `_BLOCK_INDENT_PT` / `_BLOCK_LINE_SPACING`
 * **逐字对应** —— 改一边必须改另一边，否则「屏幕对、归档 PDF 不对」。
 *
 * **三个维度各有「零档」**（对齐 `left` / 缩进 `0` / 行距 `'1'`）—— 零档是「该维度没设」
 * 的等价物，一律**不产出**声明；三者同时为零 → **整条 `<p style>` 不产出**。
 * 后端三张表**仍保留** `"left"` / `"1"`（消费侧要能解析存量）：**产出侧严、消费侧宽**。
 * ------------------------------------------------------------------ */

/** 对齐三档（**不含** `justify`：中文排版意义不大，且后端不认）。`left` 是**零档**。 */
export const BLOCK_ALIGNMENTS = ['left', 'center', 'right'] as const

/**
 * 对齐的**默认值（零档）**：`left` 与「没设对齐」语义等价（都靠左），故与 `indent: 0` /
 * `lineHeight: '1'` **同族** —— **不产出** `text-align` 声明（存量里的 `text-align:left`
 * 落库时被**归一删除**，见 `docs/当前口径.md` §5.5「非 canonical 形态」）。
 *
 * 类型绑定 `BLOCK_ALIGNMENTS`：哪天把 `left` 从值域里拿掉，这里会**编译报错**，
 * 而不是静默留一个永不命中的分支。
 */
const ALIGN_DEFAULT: (typeof BLOCK_ALIGNMENTS)[number] = 'left'

/** 缩进三档：`indent: 1|2|3` → 0.5 / 1 / 1.5 英寸（同 Word「增加缩进」）。`0` = 不缩进。 */
export const BLOCK_INDENT_TOKENS = ['36pt', '72pt', '108pt'] as const

/** 行距三档。**`'1'` 是默认值** —— 与「没设行距」等价，故**不产出** `line-height`。 */
export const BLOCK_LINE_HEIGHT_TOKENS = ['1', '1.5', '2'] as const

/**
 * **首行缩进**（`text-indent`）—— 2026-10-16 新增；**Phase 183 由「两档枚举」改为「连续步进」**。
 *
 * ⚠️ 与 `BLOCK_INDENT_TOKENS`（`margin-left` = **整段**左缩进，折行后的每一行都会被推右）
 * 是**两种不同能力**，别混：这里用 `text-indent`，**只推第一行**，折行不缩。
 *
 * 值域不再是枚举（以前是 `['12pt','24pt']` 两档），而是**单步规则**：
 * `level × 12pt`，`level ∈ [1, 33]` —— 即 12pt–396pt，够 33 个字符的深缩进。
 *
 * - 为什么 `12pt`：中文排版 `1 字符 ≈ 12pt`（小四正文基准），故「1 字符 = 12pt」；
 * - 为什么上限 `396pt`：与后端字号 `≤400pt` 同量级，防误操作 / 恶意数据把版式撑爆；
 *   `33 × 12 = 396` 正好是 12 的整数倍，不会出现「上限不是整档」的尴尬边界。
 *
 * **一律绝对单位 `pt`**（与 §5.5 同口径：不用 `em` —— `em` 依赖字号基准，后端就得「猜基准」）。
 * `0` = 不缩进（**零档**，不产出声明）。
 */
export const BLOCK_FIRST_LINE_INDENT_STEP_PT = 12

/** 首行缩进的**绝对上限**（pt）—— 33 字符 × 12pt。 */
export const MAX_FIRST_LINE_INDENT_PT = 396

/** 首行缩进的**档位上限**（= 396 / 12 = 33）。派生而非另写 `33`，改上限时自动跟随。 */
export const FIRST_LINE_INDENT_MAX_LEVEL = MAX_FIRST_LINE_INDENT_PT / BLOCK_FIRST_LINE_INDENT_STEP_PT

/**
 * 档位 → token（`3` → `'36pt'`）。
 *
 * `0` / 越界 / 非整数一律 `null` = **不产出** `text-indent` 声明（零档不许留字面）。
 */
export function firstLineIndentToken(level: unknown): string | null {
  const value = typeof level === 'number' ? level : Number(level)
  if (!Number.isInteger(value) || value < 1 || value > FIRST_LINE_INDENT_MAX_LEVEL) return null
  return `${value * BLOCK_FIRST_LINE_INDENT_STEP_PT}pt`
}

/**
 * `text-indent` 计算值 → 档位（**认不出一律 `0`**）。
 *
 * 只认 `<数字>pt` 且满足三件事：`> 0`、`≤ 396`、**是 12 的整数倍**。
 * 故 `36pt` → 3、`60pt` → 5，而 `2em` / `40pt`（不是整档）/ `420pt`（超上限）/ `0pt` 一律 `0`。
 *
 * ⚠️ 与后端 `_first_line_indent_pt()` **逐字同规则**（`docs/当前口径.md` §5.5）：
 * 前端认了而后端不认，就会出现「工具栏显示已缩进、归档 PDF 却没缩」的静默漂移。
 */
export function firstLineIndentLevelFromCss(value: string): number {
  const match = /^(\d+(?:\.\d+)?)pt$/.exec((value || '').trim().toLowerCase())
  if (match === null) return 0
  const pt = Number(match[1])
  if (!Number.isFinite(pt) || pt <= 0 || pt > MAX_FIRST_LINE_INDENT_PT) return 0
  const level = pt / BLOCK_FIRST_LINE_INDENT_STEP_PT
  return Number.isInteger(level) ? level : 0
}

/** `indent` 属性值 → 缩进 token（`0` / 越界 / 非整数一律 `null` = 不产出）。 */
function indentToken(value: unknown): string | null {
  const level = typeof value === 'number' ? value : Number(value)
  if (!Number.isInteger(level) || level < 1 || level > BLOCK_INDENT_TOKENS.length) {
    return null
  }
  return BLOCK_INDENT_TOKENS[level - 1]
}

/** `lineHeight` 属性值 → 行距 token（默认 `'1'` 与越界一律 `null` = 不产出）。 */
function lineHeightToken(value: unknown): string | null {
  return value === '1.5' || value === '2' ? value : null
}

/** `textAlign` 属性值 → 对齐 token（**零档 `left`** 与白名单外一律 `null` = 不产出）。 */
function alignToken(value: unknown): string | null {
  if (value === ALIGN_DEFAULT) return null
  return typeof value === 'string' && (BLOCK_ALIGNMENTS as readonly string[]).includes(value)
    ? value
    : null
}

/**
 * 段落属性 → CSS 声明列表（**顺序固定**：`text-align` → `margin-left` → `line-height`）。
 *
 * 顺序漂移也是**字节差异**（往返会红），故写死在这里、只此一处。
 * 返回空数组 = **该段落没有任何块级属性** = 调用方必须**不产出** `<p style>`。
 */
export function blockStyleDeclarations(attrs: Record<string, unknown> | undefined): string[] {
  const declarations: string[] = []
  const align = alignToken(attrs?.textAlign)
  if (align) declarations.push(`text-align:${align}`)
  const indent = indentToken(attrs?.indent)
  if (indent) declarations.push(`margin-left:${indent}`)
  const lineHeight = lineHeightToken(attrs?.lineHeight)
  if (lineHeight) declarations.push(`line-height:${lineHeight}`)
  // ⚠️ `text-indent` **追加在末尾**（不是插在中间）：既有形态（只有前三者）因此**逐字不变**，
  // 而新组合的顺序也就此定死（顺序漂移=字节差异，往返会红）。
  const firstLine = firstLineIndentToken(attrs?.firstLineIndent)
  if (firstLine) declarations.push(`text-indent:${firstLine}`)
  return declarations
}

/** `margin-left` 计算值 → `indent` 属性（认不出一律 `0`）。 */
function indentFromCss(value: string): number {
  const token = (value || '').trim().toLowerCase()
  const index = (BLOCK_INDENT_TOKENS as readonly string[]).indexOf(token)
  return index < 0 ? 0 : index + 1
}

/** `line-height` 计算值 → `lineHeight` 属性（认不出一律默认 `'1'`）。 */
function lineHeightFromCss(value: string): string {
  const token = (value || '').trim()
  return token === '1.5' || token === '2' ? token : '1'
}

/**
 * 块级属性（`indent` / `lineHeight`）的定义，以及两个**载体**节点：
 * 正文段落 `HtmlParagraph` → `<p style="…">`；标题 `HtmlHeading` → `<hN style="…">`。
 *
 * ## 为什么必须自写（官方没有这一段）
 *
 * `TextAlign` 只给了 `renderHTML`（浏览器展示用），**没有** `renderMarkdown` ——
 * 它认的 `textAlign` 属性**不会**进 Markdown；`indent` / `lineHeight` 更是本仓自定义。
 * 官方 `Paragraph.renderMarkdown` 只返回段内文本，块级属性会被**静默丢弃**。
 *
 * ## 两条硬要求（照抄 Step 114 的口径，不是可选项）
 *
 * 1. **判空** —— 默认值（`indent: 0` / `lineHeight: '1'`）时**不产出** `<p style>`；
 *    否则**每个普通段落都被包成空壳**，往返立刻不逐字一致。
 *    判空分支**交回上游实现**（`this.parent`）而不是自己拼 —— 上游含「连续空段落产
 *    `&nbsp;`」的既有机制（DR-005 的成因快照就钉在它上面），自己拼会把它弄丢。
 * 2. **多属性合并成一个 `<p style>`** —— 三个属性同时存在时产出**一个**标签，不是三层嵌套。
 */
/**
 * `indent` / `lineHeight` 的属性定义 —— **工厂**（返回新对象，不是共享字面量）。
 *
 * 为什么只写一份：正文与标题**挂的是同一对属性**（口径 §5.5 的两种落库形态
 * `<p style="…">` / `<hN style="…">`），解析与序列化只许有一处。谁在 `HtmlHeading`
 * 里抄第二份，就会长出「正文能读回、标题读不回」这类**只在标题上犯**的漂移。
 */
function blockStyleAttributes() {
  return {
    // 注意：`textAlign` **不在**这里声明 —— 它由官方 `TextAlign` 作为**全局属性**挂到
    // `paragraph` / `heading` 上（`types: [...]`）。这里重复声明会打架。
    indent: {
      default: 0,
      parseHTML: (element: HTMLElement) => indentFromCss(element.style.marginLeft),
      renderHTML: (attributes: Record<string, unknown>) => {
        const token = indentToken(attributes.indent)
        return token ? { style: `margin-left: ${token}` } : {}
      },
    },
    lineHeight: {
      default: '1',
      parseHTML: (element: HTMLElement) => lineHeightFromCss(element.style.lineHeight),
      renderHTML: (attributes: Record<string, unknown>) => {
        const token = lineHeightToken(attributes.lineHeight)
        return token ? { style: `line-height: ${token}` } : {}
      },
    },
    // 首行缩进（`text-indent`）—— 与 `indent`（`margin-left`，整段）**并存**、互不干扰。
    firstLineIndent: {
      default: 0,
      parseHTML: (element: HTMLElement) => firstLineIndentLevelFromCss(element.style.textIndent),
      renderHTML: (attributes: Record<string, unknown>) => {
        const token = firstLineIndentToken(attributes.firstLineIndent)
        return token ? { style: `text-indent: ${token}` } : {}
      },
    },
  }
}

export const HtmlParagraph = Paragraph.extend({
  addAttributes() {
    return blockStyleAttributes()
  },

  renderMarkdown(node, helpers, context) {
    const declarations = blockStyleDeclarations(node.attrs)
    if (declarations.length === 0) {
      // 判空：默认段落交回**上游实现**（含连续空段落的 `&nbsp;` 机制）
      return this.parent?.(node, helpers, context) ?? helpers.renderChildren(node)
    }
    // 段内**照常**走行内钩子（`<u>` / `<span style>` / Markdown 行内都在 `renderChildren` 里）
    return `<p style="${declarations.join(';')}">${helpers.renderChildren(node)}</p>`
  },
})

/**
 * 标题节点：与 `HtmlParagraph` **同构** —— 挂同一对属性，有属性时产出 `<hN style="…">`。
 *
 * ## 为什么标题也要（Phase 131）
 *
 * 老师写档案时「标题居中 + 缩进 + 1.5 倍行距」是**一条**排版意图，不该因为它是标题就做不到。
 * 后端**早已支持**：Phase 125-A2 的 `_consume_block_heading` 用**同一套块扫描**吃
 * `<h1…h6 style="…">`（16 例测试）；只是前端一直**产不出来** —— 于是光标在标题里时
 * 对齐按钮置灰、缩进 / 行距下拉「点了没反应」（`updateAttributes('paragraph')` 找不到节点，
 * 既不报错也不改内容）。2026-10-16 用户报告的就是这一条。
 *
 * ## 与 `HtmlParagraph` 的两处**必要**差异
 *
 * 1. `level` 是 `Heading` 自带的属性 → `addAttributes` 必须**先**取 `this.parent?.()`，
 *    否则标题档位整个丢掉（只剩 H1）；
 * 2. 标签名要带档位 → `<h${level}>`；而**判空分支同样交回上游** ⇒ 无块级属性的标题仍是
 *    `## 标题`（旧形态逐字不变，存量与语料都不受影响）。
 */
export const HtmlHeading = Heading.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      ...blockStyleAttributes(),
    }
  },

  renderMarkdown(node, helpers, context) {
    const declarations = blockStyleDeclarations(node.attrs)
    if (declarations.length === 0) {
      // 判空：无块级属性 → **一律**交回上游的 `## 标题`（不产出 `<h2>` 空壳）
      return this.parent?.(node, helpers, context) ?? helpers.renderChildren(node)
    }
    const level = Number(node.attrs?.level ?? 1)
    // 与 `<p style>` 同构：**一个**标签、声明顺序固定（后端 `_consume_block_heading` 同口径）
    return `<h${level} style="${declarations.join(';')}">${helpers.renderChildren(node)}</h${level}>`
  },
})

/* ------------------------------------------------------------------ *
 * Phase 176：换行语义（Enter / Shift+Enter / 软换行）
 *
 * ## 唯一口径
 *
 * | 输入 | 结果 |
 * |---|---|
 * | Enter | **新段落**（ProseMirror 默认行为，不动） |
 * | Shift + Enter | **段内硬换行**（`hardBreak` 节点，不动） |
 * | 文本节点里的单个 `\n`（软换行） | **空格** —— 不是视觉换行 |
 * | 空行（两个 `\n`） | **新段落** —— 由 Markdown 解析器在**进入文档之前**就切开了 |
 *
 * ## 为什么必须处理「文本节点里的 `\n`」
 *
 * ProseMirror 的编辑区是 `white-space: pre-wrap` —— 文本节点里的 `\n` 会被**真实渲染成换行**。
 * 于是在 Word / 网页里复制一段「中文\n111」（软换行，语义上是一句话）粘进来，
 * 屏幕上就成了两行，中文与数字被**强制分排**，落进 PDF 更是两行。
 * 而在 Markdown 里，「同一段内换行」本来就该是一个空格（两个空格 + 换行才是硬换行）。
 *
 * ## 为什么空行不用这里处理
 *
 * 空行在 Markdown 里是**段落边界**，`setContent(md, { contentType: 'markdown' })`
 * 阶段就已经切成两个 `paragraph` 了 —— 那时文本节点里根本没有 `\n`。
 * 故本函数只负责「段内」，**不**做「把一段劈成两段」（那是解析器的事，
 * 在这里再做一遍只会与它打架）。
 * ------------------------------------------------------------------ */

/** 段内软换行 → 空格（**连续多个也只压成一个**，并吃掉两侧的制表/空格）。 */
const SOFT_BREAK = /[ \t]*\n+[ \t]*/g

/**
 * **纯函数**：递归把文本节点里的软换行换成空格，**跳过 `codeBlock` 子树**。
 *
 * 没有任何 `\n` 时**原样返回同一个对象**（引用相等）—— 调用方据此可以零成本判断
 * 「要不要换内容」，也让「归一 → 再归一」天然幂等。
 */
export function normalizeSoftLineBreaks(json: JSONContent): JSONContent {
  if (json.type === 'codeBlock') return json
  if (json.type === 'text') {
    const text = json.text ?? ''
    if (!text.includes('\n')) return json
    return { ...json, text: text.replace(SOFT_BREAK, ' ') }
  }
  const content = json.content
  if (!Array.isArray(content) || content.length === 0) return json
  let changed = false
  const mapped = content.map((child) => {
    const normalized = normalizeSoftLineBreaks(child)
    if (normalized !== child) changed = true
    return normalized
  })
  return changed ? { ...json, content: mapped } : json
}

interface SoftBreakTarget {
  pos: number
  size: number
  text: string
  marks: readonly Mark[]
}

/**
 * 扫一个 state，返回「把段内软换行换成空格」的事务；**没有目标时返回 `null`**。
 *
 * 位置收敛：先收集全部目标，再**从后往前**替换（替换会改变长度，正序会让后面的 offset 失效）。
 */
function softBreakTransaction(state: EditorState): Transaction | null {
  const targets: SoftBreakTarget[] = []
  state.doc.descendants((node, pos) => {
    // 代码块里的换行是**内容**，必须原样保留
    if (node.type.name === 'codeBlock') return false
    if (!node.isText) return undefined
    const text = node.text ?? ''
    if (!text.includes('\n')) return undefined
    targets.push({
      pos,
      size: node.nodeSize,
      text: text.replace(SOFT_BREAK, ' '),
      marks: node.marks,
    })
    return undefined
  })
  if (targets.length === 0) return null
  const tr = state.tr
  for (const target of [...targets].sort((a, b) => b.pos - a.pos)) {
    tr.replaceWith(
      target.pos,
      target.pos + target.size,
      state.schema.text(target.text, target.marks),
    )
  }
  return tr
}

/**
 * **加载 / 粘贴 / 输入**三条路径都归一的 ProseMirror 插件。
 *
 * 只归一出口（`normalizeEditorMarkdown`）是不够的 —— 那样屏幕上仍然是「中文 / 111 分两行」，
 * 用户会以为编辑器坏了。
 *
 * ⚠️ **初始内容**由 `RichTextEditor` 的 `onCreate` 调 `normalizeEditorSoftBreaks()` 补一次：
 * `useEditor({ content })` 是**直接构造文档**的、不产生事务，`appendTransaction` 不会被触发。
 * 扩展自己的 `onCreate` **不可靠**（实测在裸 `new Editor()` 上跑不出效果，原因在 Tiptap
 * 建视图与派发 onCreate 的先后），故不用它 —— 宁可让调用方显式调一次。
 */
export const SoftBreakNormalizer = Extension.create({
  name: 'softBreakNormalizer',

  addProseMirrorPlugins() {
    return [
      new Plugin({
        key: new PluginKey('softBreakNormalizer'),
        appendTransaction: (transactions, _oldState, newState): Transaction | null =>
          transactions.some((transaction) => transaction.docChanged)
            ? softBreakTransaction(newState)
            : null,
      }),
    ]
  },
})

/**
 * 把**当前文档**里已有的软换行就地归一（返回「是否改过」）。
 *
 * 用途只有一个：编辑器初始化之后补一次 —— 此时文档是构造出来的、没走过事务，
 * 插件没机会看到它。**不要在业务代码里随手调**（编辑中的归一由插件负责）。
 */
export function normalizeEditorSoftBreaks(editor: Editor): boolean {
  const tr = softBreakTransaction(editor.state)
  if (!tr) return false
  editor.view.dispatch(tr)
  return true
}

/**
 * 富文本编辑器扩展集（**唯一真源**，编辑器与往返门禁共用）。
 *
 * 要点：
 * - `underline: false` —— `StarterKit` v3 **已内置** `Underline`，关掉它再注册自写的 `HtmlUnderline`
 *   （否则同名 mark 重复注册报错）；
 * - `paragraph: false` —— 同理，关掉内置段落改用自写的 `HtmlParagraph`（挂 `indent` / `lineHeight`）；
 * - `heading: false` —— 同理，关掉内置标题改用自写的 `HtmlHeading`（**标题也能挂段落属性**）；
 * - `TextStyle` **不在** StarterKit 里，必须显式注册 `HtmlTextStyle`；`Color` / `FontSize`
 *   是挂在 `textStyle` mark 上的属性扩展，与之配套注册；
 * - `TextAlign`（官方）挂在 `paragraph` **与 `heading`** 上（两个载体都要，少一个就是
 *   「命令打到标题上、属性却不在」的静默 no-op），提供 `textAlign` 属性；**只开三档**
 *   （`left` / `center` / `right`，**不含** `justify`）—— 与后端白名单一致；
 * - `TableKit` 提供 GFM 表格（`StarterKit` 不含表格）；
 * - `Markdown` 提供 `editor.getMarkdown()` 与 `setContent(md, { contentType: 'markdown' })`。
 */
export function buildRichTextExtensions() {
  return [
    StarterKit.configure({
      // 关内置下划线，改用自写 `<u>` 版本（见 HtmlUnderline）
      underline: false,
      // 关内置段落，改用自写 `<p style="…">` 版本（见 HtmlParagraph）
      paragraph: false,
      // 关内置标题，改用自写 `<hN style="…">` 版本（见 HtmlHeading）
      heading: false,
      link: { openOnClick: false },
    }),
    HtmlUnderline,
    HtmlTextStyle,
    Color,
    FontSize,
    HtmlParagraph,
    HtmlHeading,
    TextAlign.configure({
      // Phase 131：**两个**载体都要 —— 与前两行注册的节点一一对应
      types: ['paragraph', 'heading'],
      alignments: [...BLOCK_ALIGNMENTS],
    }),
    TableKit,
    Markdown,
    // Phase 176：段内软换行归一（屏幕所见即落库值，不只是出口补一刀）
    SoftBreakNormalizer,
  ]
}

/* ------------------------------------------------------------------ *
 * DR-005（2026-10-14 用户裁决 **C 档**）：正文「≥2 个连续空行」→「1 个空行」
 * ------------------------------------------------------------------ */

/**
 * 「空段落」判据：`paragraph` 且没有**任何非空文本**。
 *
 * 与上游 `@tiptap/extension-paragraph` 的 `EMPTY_PARAGRAPH_MARKDOWN`（`&nbsp;`）判据同源：
 * 它只对「`content.length === 0` 的 paragraph」打 `&nbsp;`。
 */
function isEmptyParagraph(node: JSONContent): boolean {
  if (node.type !== 'paragraph') return false
  const content = node.content
  if (!content || content.length === 0) return true
  return content.every((child) => child.type === 'text' && !child.text)
}

/**
 * 把文档里**多余的顶层空段落**删掉（DR-005 C 档在 `doc` 层的等价形式）。
 *
 * ## 口径 → 文档层的翻译
 *
 * 口径（`docs/当前口径.md` §5.4）是**值**的语言：
 * **恰好 1 个空行 = 段落分隔 = 不可动；≥2 个连续空行 = 语法冗余 = 归一到 1 个。**
 * 在 Markdown 里，「1 个空行」（`甲\n\n乙`）就是**段落分隔本身** —— 它是 0 个空段落；
 * 而多出来的空行**只能**由**空段落**产生。故：
 *
 * | 位置 | 保留策略 | 对应值 |
 * |---|---|---|
 * | 正文块与块之间 | **不留空段落**（全删） | 块间恒为「恰好 1 个空行」 |
 * | **行首** | 至多 1 个 | `\n\n甲`（恰好 1 个空行）→ **不动** |
 * | **行末** | 至多 1 个 | `甲\n\n`（恰好 1 个空行）→ **不动**（DR-004 已裁保留） |
 *
 * ## 为什么必须在 `doc` 层做，而不是对 Markdown 字符串做后处理
 *
 * 上游 `Paragraph.renderMarkdown` 的规则是：**空段落仅当「前一个兄弟节点也是空段落」时**
 * 才产出 `&nbsp;`（否则产出空串）。所以 `&nbsp;` 是**空段落成串**的产物。
 * 对序列化**结果**做正则后处理**删不掉它**（那时它已经是一段**正文文本**，
 * 折叠换行只会把 `甲…&nbsp;…乙` 变成「`&nbsp;` 独占一段」—— 照样落 PDF 成字面文本）。
 * **先删空段落、再序列化**，那个分支就**根本不触发** —— 这才是「从根上消失」。
 *
 * ## 纯函数
 *
 * 不依赖 `editor`；**没有任何多余空段落时原样返回同一个对象**（引用相等），
 * 上层据此可以零成本判断「要不要换内容」。
 */
export function collapseRedundantEmptyParagraphs(json: JSONContent): JSONContent {
  const content = json.content
  if (!Array.isArray(content) || content.length === 0) return json

  const last = content.length - 1
  const kept = content.filter((node, index) => {
    if (!isEmptyParagraph(node)) return true
    // 空段落：只允许「行首那一个」与「行末那一个」
    return index === 0 || index === last
  })

  const hasContent = kept.some((node) => !isEmptyParagraph(node))
  if (!hasContent) {
    // 整篇都是空段落（如 `"\n\n\n\n"`）→ 归成 1 个空段落，序列化即 `""`（不产出 `&nbsp;`）
    const single: JSONContent = { type: 'paragraph' }
    if (content.length === 1 && content[0].type === 'paragraph' && !content[0].content) return json
    return { ...json, content: [single] }
  }
  if (kept.length === content.length) return json
  return { ...json, content: kept }
}

/**
 * **落库出口**：把当前文档按 DR-005 归一、并清掉段内软换行后序列化成 Markdown。
 *
 * `RichTextEditor` 的 `flush()` / `onUpdate` 都必须走它（直接用 `getMarkdown()`
 * 会漏 `&nbsp;` 与文本节点里的 `\n`）。文档本来就干净时，返回值与 `getMarkdown()` **逐字相同**。
 *
 * Phase 176：`normalizeSoftLineBreaks` 是**双保险** —— 编辑区里已有 `SoftBreakNormalizer`
 * 插件在改，这里再过一遍，防「有人把插件摘了」之后静默退化成「中文/111 分两行落库」。
 */
export function normalizeEditorMarkdown(editor: Editor): string {
  const manager = editor.markdown
  // 扩展链里注册了 `Markdown`，故正常情况下 manager 必然在；退化路径只为类型完备。
  if (!manager) return editor.getMarkdown()
  const json = normalizeSoftLineBreaks(collapseRedundantEmptyParagraphs(editor.getJSON()))
  return manager.serialize(json)
}
