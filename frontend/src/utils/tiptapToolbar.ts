/**
 * Phase 114 · Tiptap 富文本工具栏的**白名单**（取代退役的 `richToolbar.ts`）。
 *
 * ## 为什么不能「想加就加」
 *
 * 归档 PDF 由后端**自研极简 Markdown 解析器**（`backend/app/services/form_pdf_service.py`）渲染，
 * 它只认一组固定形态：Markdown 块/行内 + 白名单**内联**标签（`<u>`、`<span style>`）
 * + 白名单**块级**标签 `<p style="text-align:…;margin-left:…;line-height:…;text-indent:…">`
 *   （Phase 114-C + 2026-10-16 首行缩进；值域三/四档定死）。
 * 一旦工具栏放进产出**其它** HTML 或**非标准 Markdown** 的项，
 * 屏幕好看、归档 PDF 走样 —— 而且**不报错**（门禁不会红，只有用户点保存时才发生）。
 *
 * 故本文件与后端白名单**两侧同源**（见 `docs/当前口径.md` §5）：本文件列出的每一项，
 * 后端都必须能渲染；反之后端支持的形态，这里都有入口。
 *
 * ## 与旧 `RICH_TOOLBAR` 的两处**有意差异**
 *
 * 1. 旧白名单**禁用** `underline` / `color` / `font-size`（理由：产出 HTML，后端不认）。
 *    2026-10-14 裁决后后端已认 `<u>` / `<span style="color:…;font-size:…">`（`docs/当前口径.md` §5.1），
 *    故这三项**转为允许**，且成为本次切换的主要新增能力。
 * 2. `align`（对齐）在 **Phase 114-C** 转为**允许** —— 后端已认块级 `<p style="text-align:…">`
 *    （`docs/当前口径.md` §5.5），扩展链据此注册 `textAlign`（**只开三档**、禁 `justify`；
 *    正向断言见 `RichTextEditor.spec.ts`）。工具栏的**段落入口**在 Step C 落地，故其 id
 *    （`align-*` / `indent`）此刻**仍在** `RICH_TOOLBAR_FORBIDDEN_IDS` 里 ——
 *    Step C 加项时一并移出；`justify` **永久**禁用（后端不认，落 PDF 会静默退化）。
 *
 * ## 可用性判定用 `editor.can()`
 *
 * 每个按钮的 `disabled` 来自 `editor.can()....run()`（例如：代码块内不能加粗），
 * 按压态来自 `editor.isActive()`。这样工具栏与编辑器 schema **同一真源**，
 * 不再维护一份「Vditor 工具项 key」的映射表。
 *
 * ## Phase 118（编辑器体验批）：**显示层**与**契约层**分离
 *
 * - **图标化**：按钮的**视觉**与**契约**分离 —— `title` 仍是**对外稳定契约**（测试按
 *   `.rt-btn[title="粗体"]` 选按钮），`label` 降级为 `aria-label`（无障碍 + 文字兜底），
 *   视觉走 `glyph`（`B` / `I` / `U` / `S` / `<>`）或 `icon`。
 *   ⚠️ **改视觉不要动 `title`**；改 `title` 等于改契约。
 * - **撤销 / 重做**：`history` 组，`can()` 直接读 `editor.can().undo()` / `.redo()`。
 * - **表格编辑**：`RICH_TOOLBAR_TABLE_ITEMS`（增删行列 / 删表）**不在按钮组里** ——
 *   它是「一次性命令下拉」，只在光标位于表格内时可用。**只做 GFM 表格能表达的操作**：
 *   合并 / 拆分单元格**永久不做**（Markdown 表达不了 → 编辑器里合并了、存下来丢了、
 *   归档 PDF 里没有 = **静默退化**，正是本项目反复在防的那类）。
 * - **值域两种语义**（《当前口径》§5.5）：段落三维**定死**（值域 = `BLOCK_*` 三个常量）；
 *   颜色 / 字号**开放** —— 后端 `_css_color_to_hex` / `_size_to_pt` 认**任意**合法 CSS 颜色
 *   与**任意** `pt` / `px`（≤400pt）。本文件的两个预设数组**只是预设**，**不是值域上限**。
 *
 * ## Phase 127（工具栏右侧重设计）：段落**三维各自独立** + 下拉图标化
 *
 * - **段落不再是一个含 `<optgroup>` 的下拉**：对齐 = **独立按钮组**（自绘 SVG），
 *   缩进 / 行距 = **各自独立下拉**（见 `RICH_TOOLBAR_PARAGRAPH` 的 `kind` 字段）。
 *   ⚠️ **值域一个字面量没动**（仍是 `BLOCK_*` 三个常量），换的只是**载体与分组**。
 * - **控件图标化**：三个下拉的小号灰字标签换成图标 / 字形（在模板里渲染；
 *   `title` 是**定位契约** —— 测试按 `select[title="…"]` 选控件）。
 *   ⚠️ 视觉变了，`title` / `label` 的**文字一个字没改**。
 * - **跨维仲裁已删**：三维**各自取值**，不再挑「最具体项」（旧 `activeParagraphId` 已删）。
 *   `RICH_TOOLBAR_PARAGRAPH_NEUTRAL_IDS`（三个零档）**语义不变**，只是不再当下拉的显示兜底。
 */
import type { Editor } from '@tiptap/core'
import type { Component } from 'vue'

import {
  Brush as IconClearFormat,
  ChatLineSquare as IconQuote,
  Cpu as IconCodeBlock,
  Grid as IconTable,
  Link as IconLink,
  List as IconBulletList,
  Minus as IconDivider,
  RefreshLeft as IconUndo,
  RefreshRight as IconRedo,
  Tickets as IconOrderedList,
} from '@element-plus/icons-vue'

import {
  BLOCK_ALIGNMENTS,
  BLOCK_FIRST_LINE_INDENT_STEP_PT,
  BLOCK_INDENT_TOKENS,
  BLOCK_LINE_HEIGHT_TOKENS,
  FIRST_LINE_INDENT_MAX_LEVEL,
} from './tiptapRichText'

/** 工具栏上的一个**命令项**（按钮，或 select 里的一个选项）。 */
export interface RichToolbarItem {
  /** 稳定标识（测试与 select 的 value 用，不要改）。 */
  id: string
  /**
   * 显示文案（中文短词）。
   *
   * Phase 118 起按钮的**可见视觉**不再是它 —— 走 `glyph` / `icon`；
   * 本字段降级为 **`aria-label`**（无障碍名），并继续当 `select` 的 option 可见文案。
   */
  label: string
  /** 悬浮提示。**这是按钮的对外稳定契约**：测试按 `.rt-btn[title="…"]` 选按钮，改它等于改契约。 */
  title: string
  /**
   * 按钮的**视觉字形**（字母 / 符号），如 `B` / `I` / `U` / `S` / `<>`。
   *
   * 与 `icon` **二选一**；两者都缺省时按钮回落到 `label` 文字（旧行为）。
   * 例：Word 的加粗按钮本来就是一个 `B`，找图标反而不如字母清楚。
   */
  glyph?: string
  /**
   * 按钮的**图标组件**（`@element-plus/icons-vue`，**已在依赖里、零新增**）。
   *
   * ⚠️ 本文件用**语义化别名**导入（如 `List as IconBulletList`）—— 一眼看出「图标代表哪个能力」，
   * 免得后来人凭图形猜（例如把 `Tickets` 当「票」删掉，而它其实是「带行条的清单」= 有序列表）。
   */
  icon?: Component
  /**
   * 执行命令。
   * `payload` 仅「需要外部输入的项」使用（目前只有 `link`：由组件弹框取地址）。
   */
  run: (editor: Editor, payload?: string) => void
  /** 是否处于激活态（按钮按压 / select 当前值）。省略视为恒不激活。 */
  isActive?: (editor: Editor) => boolean
  /** 是否可用（`editor.can()`）—— 决定按钮是否 disabled。 */
  can: (editor: Editor) => boolean
}

/** 标题档位（`select` 的一整组，含「正文」）。 */
export const RICH_TOOLBAR_HEADINGS: RichToolbarItem[] = [
  {
    id: 'paragraph',
    label: '正文',
    title: '正文段落',
    run: (e) => e.chain().focus().setParagraph().run(),
    isActive: (e) => e.isActive('paragraph'),
    can: (e) => e.can().chain().focus().setParagraph().run(),
  },
  ...[1, 2, 3, 4, 5, 6].map(
    (level): RichToolbarItem => ({
      id: `h${level}`,
      label: `H${level}`,
      title: `${level} 级标题`,
      run: (e) => e.chain().focus().toggleHeading({ level: level as 1 | 2 | 3 | 4 | 5 | 6 }).run(),
      isActive: (e) => e.isActive('heading', { level }),
      can: (e) => e.can().chain().focus().toggleHeading({ level: level as 1 | 2 | 3 | 4 | 5 | 6 }).run(),
    }),
  ),
]

/**
 * 颜色预设（**50 档** = 10 基色 × 5 深浅，Phase 131 由 10 档扩到 50 档）。
 *
 * 布局照 Word「主题颜色」网格：**列 = 基色、行 = 深浅档**，一屏铺开、不滚动、不折行。
 * 10 个基色就是 Phase 118 那 10 档 —— **id / label / value 逐字未改**（它们是锚点，
 * 见 `RichTextEditor.spec.ts` 的 `color-red`），深浅档由 `colorTint()` **派生**：
 * **不抄 50 个字面量**，否则「改一个基色要改 5 处」。
 *
 * ⚠️ **这是「预设」，不是「值域上限」**：后端 `_css_color_to_hex` 认**任意合法 CSS 颜色**
 * （`#rgb` / `#rrggbb` / `#rrggbbaa` / `rgb(r,g,b)` / 命名色，见《当前口径》§5.5）。
 * 故加档只改前端体验、**不动后端能力** —— 与段落三维「**定死**」是两种语义，别混。
 *
 * hex 一律**小写**（与存量 `#ff0000` 同形，便于字节比对）；
 * ⚠️ 大小写**不影响归档 PDF**（后端出口统一 `.upper()`）—— 别为大小写去改测试。
 *
 * Phase 121：**导出**——色板 UI 要按这里的 `value` 真实渲染色块（单一真源，
 * 不再在组件里另抄一份 hex）。
 */

/** 基色（10 档）。**id / label / value 是锚点：改名改值 = 改存量字节，不许动**。 */
const COLOR_HUES: { id: string; label: string; value: string }[] = [
  { id: 'color-darkred', label: '深红', value: '#c00000' },
  { id: 'color-red', label: '红', value: '#ff0000' },
  { id: 'color-orange', label: '橙', value: '#ed7d31' },
  { id: 'color-yellow', label: '黄', value: '#ffc000' },
  { id: 'color-green', label: '绿', value: '#00b050' },
  { id: 'color-darkgreen', label: '深绿', value: '#008000' },
  { id: 'color-blue', label: '蓝', value: '#0070c0' },
  { id: 'color-darkblue', label: '深蓝', value: '#002060' },
  { id: 'color-purple', label: '紫', value: '#7030a0' },
  { id: 'color-gray', label: '灰', value: '#808080' },
]

/**
 * 深浅档：与**白**混合的比例（`0` = 基色本身）。**数组顺序 = 网格里从上到下的行序**。
 *
 * `0` 必须原样返回基色（不是"混 0%"的等价实现）—— `color-red` 仍是 `#ff0000` 是锚点。
 */
export const COLOR_TINT_RATIOS = [0, 0.2, 0.4, 0.6, 0.8] as const

/** `#rrggbb` 与白混合；`ratio <= 0` 原样返回。输出恒为**小写** `#rrggbb`。 */
function colorTint(hex: string, ratio: number): string {
  if (ratio <= 0) return hex
  const value = Number.parseInt(hex.slice(1), 16)
  const mix = (channel: number): number => Math.round(channel + (255 - channel) * ratio)
  const pair = (channel: number): string => channel.toString(16).padStart(2, '0')
  return `#${pair(mix((value >> 16) & 0xff))}${pair(mix((value >> 8) & 0xff))}${pair(mix(value & 0xff))}`
}

/** 主题色网格：`flatMap` 保证**行 = 深浅档**、行内**列 = 基色**（与面板 10 列 CSS 对齐）。 */
export const RICH_COLOR_PRESETS: { id: string; label: string; value: string }[] =
  COLOR_TINT_RATIOS.flatMap((ratio) =>
    COLOR_HUES.map((hue) => {
      if (ratio <= 0) return hue
      const percent = Math.round(ratio * 100)
      return {
        id: `${hue.id}-t${percent}`,
        label: `${hue.label}（浅 ${percent}%）`,
        value: colorTint(hue.value, ratio),
      }
    }),
  )

export const RICH_TOOLBAR_COLORS: RichToolbarItem[] = [
  {
    id: 'color-default',
    label: '自动',
    title: '清除文字颜色',
    run: (e) => e.chain().focus().unsetColor().run(),
    isActive: (e) => !e.getAttributes('textStyle').color,
    can: (e) => e.can().chain().focus().unsetColor().run(),
  },
  ...RICH_COLOR_PRESETS.map(
    (c): RichToolbarItem => ({
      id: c.id,
      label: c.label,
      title: `文字颜色：${c.label}`,
      run: (e) => e.chain().focus().setColor(c.value).run(),
      isActive: (e) => e.isActive('textStyle', { color: c.value }),
      can: (e) => e.can().chain().focus().setColor(c.value).run(),
    }),
  ),
]

/**
 * 字号预设 —— **Word 标准中文字号 16 档**（初号 `42pt` → 八号 `5pt`），按字号框**降序**排。
 *
 * ⚠️ 同颜色：**预设 ≠ 值域上限** —— 后端 `_size_to_pt` 认**任意** `pt` / `px`
 * （`px` 按 `1px = 0.75pt` 换算，出口统一 `≤400pt`，见《当前口径》§5.5）。
 *
 * 三个字段各司其职，**不许互相派生**（派生就会漂移）：
 * - `id` = `size-<pt>` —— `sizePtOf()` 从 **id** 派生 pt，不另抄一份数字表；
 * - `name` = 中文号 —— **这是唯一对用户可见的东西**（面板 / 触发器 / `title` / `aria-label`）；
 * - `value` = **纯 token**（`12pt`）—— 给后端认的形态，**不进任何用户可见文案**（Phase 183）。
 *
 * `pt` 允许小数（**10.5pt = 五号**，7.5 / 6.5 / 5.5 同理），后端按 `float` 解析。
 * Phase 182：由 8 档（9→26pt）扩到 **16 档全字号表**，与 Word / WPS 字号框逐档对应。
 * Phase 183：界面**只显示中文号**，`12pt` 这类数值彻底退出显示层（内部仍按 pt 落库）。
 */
const SIZE_PRESETS: { id: string; name: string; value: string }[] = [
  { id: 'size-42', name: '初号', value: '42pt' },
  { id: 'size-36', name: '小初', value: '36pt' },
  { id: 'size-26', name: '一号', value: '26pt' },
  { id: 'size-24', name: '小一', value: '24pt' },
  { id: 'size-22', name: '二号', value: '22pt' },
  { id: 'size-18', name: '小二', value: '18pt' },
  { id: 'size-16', name: '三号', value: '16pt' },
  { id: 'size-15', name: '小三', value: '15pt' },
  { id: 'size-14', name: '四号', value: '14pt' },
  { id: 'size-12', name: '小四', value: '12pt' },
  { id: 'size-10.5', name: '五号', value: '10.5pt' },
  { id: 'size-9', name: '小五', value: '9pt' },
  { id: 'size-7.5', name: '六号', value: '7.5pt' },
  { id: 'size-6.5', name: '小六', value: '6.5pt' },
  { id: 'size-5.5', name: '七号', value: '5.5pt' },
  { id: 'size-5', name: '八号', value: '5pt' },
]

export const RICH_TOOLBAR_SIZES: RichToolbarItem[] = [
  {
    id: 'size-default',
    label: '默认',
    title: '清除字号',
    run: (e) => e.chain().focus().unsetFontSize().run(),
    isActive: (e) => !e.getAttributes('textStyle').fontSize,
    can: (e) => e.can().chain().focus().unsetFontSize().run(),
  },
  ...SIZE_PRESETS.map(
    (s): RichToolbarItem => ({
      id: s.id,
      // Phase 183：**用户可见的一律只有中文号**，`pt` 只活在 `value`（给后端）与 id（给派生）
      label: s.name,
      title: `字号：${s.name}`,
      run: (e) => e.chain().focus().setFontSize(s.value).run(),
      isActive: (e) => e.isActive('textStyle', { fontSize: s.value }),
      can: (e) => e.can().chain().focus().setFontSize(s.value).run(),
    }),
  ),
]

/* ------------------------------------------------------------------ *
 * Phase 114-C：**段落级排版**下拉（对齐 / 缩进 / 行距）
 *
 * ⚠️ 这三组的值域**不在这里定义** —— `BLOCK_ALIGNMENTS` / `BLOCK_INDENT_TOKENS` /
 * `BLOCK_LINE_HEIGHT_TOKENS` 一律从 `./tiptapRichText` **引用**（那是唯一真源，
 * 且与后端 `form_pdf_service.py` 的 `_BLOCK_ALIGN` / `_BLOCK_INDENT_PT` /
 * `_BLOCK_LINE_SPACING` **逐字对应**）。本文件**绝不允许**再抄一份字面量 ——
 * 抄一份就会出现「工具栏能选、归档 PDF 不认」的**静默漂移**。
 * ------------------------------------------------------------------ */

/**
 * 段落三维（对齐 / 缩进 / 行距）的**唯一**落点判据。
 *
 * 这三种能力由**两个**节点承载：正文 `paragraph` 与标题 `heading`（Phase 131 起标题也能挂
 * 段落属性）。落库形态分别是 `<p style="…">` 与 `<hN style="…">` —— 后端 `form_pdf_service.py`
 * 用**同一套块扫描**吃它们（`_consume_block_paragraph` / `_consume_block_heading`）。
 *
 * ⚠️ 命令里**不许**再出现写死的 `'paragraph'`。写死的后果是**静默**的：光标在标题里时
 * `updateAttributes('paragraph', …)` 找不到节点 → 不报错、不改内容、`can()` 还为 `false`，
 * 用户看到的就是「下拉能点、点了没反应」。2026-10-16 用户报告的正是这一条。
 */
export function currentBlockType(editor: Editor): 'paragraph' | 'heading' {
  return editor.state.selection.$from.parent.type.name === 'heading' ? 'heading' : 'paragraph'
}

/** 能挂段落级属性的块节点 —— 与后端两种落库形态 `<p style>` / `<hN style>` 一一对应。 */
const BLOCK_STYLE_NODES = ['paragraph', 'heading'] as const

/**
 * 当前块是否**能挂**段落级属性 —— 缩进 / 行距两个下拉的 `:disabled` 判据。
 *
 * 与 `currentBlockType()` 的分工：那个答「命令打到哪个节点」，这个答「打不动就别装作能打」。
 * `codeBlock`（以及整块选中的表格等）挂不了 → 下拉**置灰**，而不是静默 no-op。
 */
export function canApplyBlockStyle(editor: Editor): boolean {
  const name = editor.state.selection.$from.parent.type.name
  return (BLOCK_STYLE_NODES as readonly string[]).includes(name)
}

/** 对齐档位的中文标签（键集合必须与 `BLOCK_ALIGNMENTS` 一致）。 */
const PARAGRAPH_ALIGN_LABELS: Record<(typeof BLOCK_ALIGNMENTS)[number], string> = {
  left: '左对齐',
  center: '居中',
  right: '右对齐',
}

/**
 * 对齐三档（`setTextAlign` 由官方 `TextAlign` 扩展提供；命令**与节点类型无关**，
 * 但读当前档位要指名节点 → 走 `currentBlockType()`）。
 *
 * ⚠️ 「左对齐」是**零档**：`text-align:left` 与「没设对齐」语义等价、落库时**归一删除**
 * （`alignToken('left') → null`，见 `docs/当前口径.md` §5.5）。
 *
 * Phase 127：载体由「下拉里的一项」改为**独立按钮组里的一颗按钮**；`isActive` 一字未动 ——
 * 故「没设对齐」时三颗按钮**都不高亮**（与 B/I/U 同款：只高亮**显式**设过的档位）。
 */
export const RICH_TOOLBAR_PARAGRAPH_ALIGN: RichToolbarItem[] = BLOCK_ALIGNMENTS.map(
  (value): RichToolbarItem => ({
    id: `align-${value}`,
    label: PARAGRAPH_ALIGN_LABELS[value],
    title: `段落对齐：${PARAGRAPH_ALIGN_LABELS[value]}`,
    run: (e) => e.chain().focus().setTextAlign(value).run(),
    isActive: (e) => e.getAttributes(currentBlockType(e)).textAlign === value,
    can: (e) => e.can().chain().focus().setTextAlign(value).run(),
  }),
)

/**
 * 缩进 token → 英寸（`72pt = 1 英寸`，同 Word）。**仅用于提示文案**，不参与值域。 */
function indentInches(token: string): string {
  return String(Number(token.replace('pt', '')) / 72)
}

/**
 * 缩进：**三档 +「不缩进」** —— ⚠️ **Phase 176 起用户端入口已下线**。
 *
 * 为什么下线：用户实测反馈「两行都缩进、左边空一片」—— 那是 `margin-left`（**整段**左缩进）
 * 的固有行为，而他要的是「只推第一行」（`text-indent`，见 `RICH_TOOLBAR_PARAGRAPH_FIRST_LINE`）。
 * 两个入口并排，用户永远分不清该点哪个；留着「整段缩进」等于留一个**持续制造误解**的入口。
 *
 * ## 为什么**不删**这份定义
 *
 * `margin-left` 是**存量形态**（历史上写进库的 `<p style="margin-left:36pt">`）：
 * 前端 `HtmlParagraph.parseHTML` 要能读回、后端 `_BLOCK_INDENT_PT` 要能渲染进 PDF。
 * 删掉这份定义，读回 / 往返测试就没有**值域真源**可引用了。
 * ⇒ **产出侧无入口，消费侧照旧**（与对齐 `left` 零档同一种「严出宽进」）。
 *
 * 档位号 = `indent` 属性值（`1|2|3` ↔ `BLOCK_INDENT_TOKENS[0|1|2]`），`0` = 不缩进。
 * ⚠️ 落点节点走 `currentBlockType()`（正文**与标题**都能加缩进，Phase 131）。
 */
export const RICH_TOOLBAR_PARAGRAPH_INDENT: RichToolbarItem[] = [
  {
    id: 'indent-0',
    label: '不缩进',
    title: '取消段落缩进',
    run: (e) => e.chain().focus().updateAttributes(currentBlockType(e), { indent: 0 }).run(),
    isActive: (e) => Number(e.getAttributes(currentBlockType(e)).indent ?? 0) === 0,
    can: (e) => e.can().chain().focus().updateAttributes(currentBlockType(e), { indent: 0 }).run(),
  },
  ...BLOCK_INDENT_TOKENS.map(
    (token, index): RichToolbarItem => ({
      id: `indent-${index + 1}`,
      // Phase 127：文案去掉重复的「缩进」二字（值仍是 token）
      label: token,
      title: `段落缩进 ${token}（${indentInches(token)} 英寸，同 Word「增加缩进」）`,
      run: (e) => e.chain().focus().updateAttributes(currentBlockType(e), { indent: index + 1 }).run(),
      isActive: (e) => Number(e.getAttributes(currentBlockType(e)).indent ?? 0) === index + 1,
      can: (e) =>
        e.can().chain().focus().updateAttributes(currentBlockType(e), { indent: index + 1 }).run(),
    }),
  ),
]

/**
 * 行距三档（`'1'` = 单倍 = **不写** `line-height`，与 `lineHeightToken()` 同口径）。
 * ⚠️ 落点节点同样走 `currentBlockType()`。
 */
export const RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT: RichToolbarItem[] = BLOCK_LINE_HEIGHT_TOKENS.map(
  (value): RichToolbarItem => {
    // Phase 127：独立下拉里「行距」已由控件自明 → option 文案去掉重复二字（值仍是 token）；
    // ⚠️ `title` **一字未改**（`段落行距：单倍` / `…：1.5 倍` / `…：2 倍`）—— 它是契约。
    const label = value === '1' ? '单倍' : `${value} 倍`
    return {
      id: `lineHeight-${value}`,
      label,
      title: `段落行距：${label}`,
      run: (e) => e.chain().focus().updateAttributes(currentBlockType(e), { lineHeight: value }).run(),
      isActive: (e) => String(e.getAttributes(currentBlockType(e)).lineHeight ?? '1') === value,
      can: (e) => e.can().chain().focus().updateAttributes(currentBlockType(e), { lineHeight: value }).run(),
    }
  },
)

/**
 * **缩进**（首行 `text-indent`）—— 2026-10-16 新增；Phase 182 统一文案；**Phase 183 取消两档上限**。
 *
 * ⚠️ 与「整段缩进」（`margin-left`，**每一行**都推右）是**两种不同能力**：
 * 这里只推**第一行**，折行仍靠左 —— 用户实测反馈就是这一条（「应该只缩进一行的」）。
 *
 * ⚠️ Phase 183：档位不再只有 `0 / 1 / 2`，而是 **`0…33` 连续步进**（每档 12pt = 1 字符，
 * 上限 33 字符 = 396pt）。故本数组**按上限生成 34 项**，不要改成手写枚举 ——
 * `stepFirstLineIndent()` 是**按 id 查表**执行的，手写漏一档就是「点得到、没反应」。
 *
 * ⚠️ 用户可见文案一律叫「缩进」（不再出现「首行缩进」）；id / 属性名 / token **照旧**是
 * `firstLine*` / `text-indent` —— 改标识会动到存量档案的解析，属于**不该动的层**。
 *
 * 零档「不缩进」（`firstLineIndent: 0`）**自身就是可选项**，故不需要「默认」占位项。
 */
export const RICH_TOOLBAR_PARAGRAPH_FIRST_LINE: RichToolbarItem[] = Array.from(
  { length: FIRST_LINE_INDENT_MAX_LEVEL + 1 },
  (_, level): RichToolbarItem => ({
    id: `firstLine-${level}`,
    // 中文排版惯例按「字符」说（老师认「空两格」，不认「24pt」）——
    // ⚠️ 真正落库的是 `text-indent:${level×12}pt`，label 只给人看。
    label: level === 0 ? '不缩进' : `${level} 字符`,
    title:
      level === 0
        ? '取消缩进'
        : `缩进 ${level} 字符（${level * BLOCK_FIRST_LINE_INDENT_STEP_PT}pt）`,
    // 命令只许有一处实现：全部走 setFirstLineIndent()
    run: (e) => setFirstLineIndent(e, level),
    isActive: (e) => firstLineIndentLevel(e) === level,
    can: (e) => canApplyBlockStyle(e),
  }),
)

/**
 * 「段落」三组 —— **Phase 176 起各自独立呈现**（不再是一个含 `<optgroup>` 的下拉）：
 *
 * | 组 | `kind` | 模板里的载体 |
 * |---|---|---|
 * | 缩进 | `buttons` | **两颗粒图标按钮**（减少 / 增加）—— 步进 0↔1↔2，边界置灰 |
 * | 对齐 | `dropdown` | **图标按钮 + 弹层**（自绘 SVG 三条横线；弹层每项带自己方向的图） |
 * | 行距 | `dropdown` | **图标按钮 + 弹层**（单倍 / 1.5 倍 / 2 倍） |
 *
 * ⚠️ **缩进从下拉改步进**：调缩进是「多按一下多缩一格」的动作（同 Word 的
 * 「增加/减少缩进」），下拉要先展开再挑档，慢一倍；而档位只有 3 个，正好适合步进。
 *
 * ⚠️ 「整段缩进」（`RICH_TOOLBAR_PARAGRAPH_INDENT`）**不在本表里** —— 用户端入口已下线，
 * 值域与命令仍保留（存量 `margin-left` 的读回与渲染靠它）。见该常量的说明。
 *
 * ⚠️ **值域仍逐字来自 `BLOCK_*` 常量**（唯一真源，与后端 `_BLOCK_*` 逐字对应），
 * 本文件**绝不允许**再抄一份字面量。
 */
export const RICH_TOOLBAR_PARAGRAPH: {
  id: string
  label: string
  /** 呈现方式：`buttons` = 独立按钮组；`dropdown` = 图标按钮 + 弹层。 */
  kind: 'buttons' | 'dropdown'
  items: RichToolbarItem[]
}[] = [
  { id: 'firstLine', label: '缩进', kind: 'buttons', items: RICH_TOOLBAR_PARAGRAPH_FIRST_LINE },
  { id: 'align', label: '对齐', kind: 'dropdown', items: RICH_TOOLBAR_PARAGRAPH_ALIGN },
  { id: 'lineHeight', label: '行距', kind: 'dropdown', items: RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT },
]

/** 「段落」下全部项（展平，供测试遍历与「与禁用集无交集」类断言使用）。 */
export const RICH_TOOLBAR_PARAGRAPH_ITEMS: RichToolbarItem[] = RICH_TOOLBAR_PARAGRAPH.flatMap(
  (group) => group.items,
)

/* ------------------------------------------------------------------ *
 * Phase 176：缩进**步进**（两颗粒按钮的取值 / 判据 / 命令）；Phase 182 统一文案；
 * Phase 183 取消两档上限（0…33 连续）
 * ------------------------------------------------------------------ */

/**
 * 缩进的档位上限（**33**，即 33 字符 = 396pt）。
 *
 * Phase 183 起不再由枚举长度推导 —— 值域是单步规则（`BLOCK_FIRST_LINE_INDENT_STEP_PT` /
 * `MAX_FIRST_LINE_INDENT_PT`），档位上限在 `tiptapRichText` 里派生一次，这里只是引用。
 */
export const FIRST_LINE_INDENT_MAX = FIRST_LINE_INDENT_MAX_LEVEL

/**
 * 当前块的缩进档位（`0…33`；属性名仍是 `firstLineIndent`）。
 *
 * 无属性 / 认不出一律 `0`（与 `firstLineIndentToken()` 的「零档不产出」同口径）。
 * 存量里手写的 `text-indent:40pt`（非 12 的整数倍）在**解析阶段**就被归一成 0，
 * 故这里读到的**一定是合法档位**。
 */
export function firstLineIndentLevel(editor: Editor): number {
  return Number(editor.getAttributes(currentBlockType(editor)).firstLineIndent ?? 0)
}

/**
 * 设置缩进档位（**唯一的命令实现**）—— 夹在 `0…FIRST_LINE_INDENT_MAX`，越界**夹住**不报错。
 *
 * 为什么把命令收成一个函数：Phase 183 起档位有 34 个，若还按「每个档位写一份 run」，
 * 就会出现 34 份 `focus() + currentBlockType()`；收成一处后，`RICH_TOOLBAR_PARAGRAPH_FIRST_LINE`
 * 的每一项与 `stepFirstLineIndent()` 都只是**换个入参**调它。
 */
export function setFirstLineIndent(editor: Editor, level: number): void {
  const next = Math.min(Math.max(Math.trunc(level), 0), FIRST_LINE_INDENT_MAX)
  editor.chain().focus().updateAttributes(currentBlockType(editor), { firstLineIndent: next }).run()
}

/**
 * 「减少 / 增加缩进」这两颗按钮是否**可用**。
 *
 * 两个条件缺一不可：
 * 1. 当前块**挂得了**块级属性（`canApplyBlockStyle`）—— 代码块里点了是静默 no-op；
 * 2. **没到边界** —— 已经是 0 就不能再减、已经是 33 就不能再加（置灰而不是「点了没反应」）。
 */
export function canStepFirstLineIndent(editor: Editor, delta: 1 | -1): boolean {
  if (!canApplyBlockStyle(editor)) return false
  const next = firstLineIndentLevel(editor) + delta
  return next >= 0 && next <= FIRST_LINE_INDENT_MAX
}

/**
 * 步进缩进（`delta = -1` 减少 / `+1` 增加），超出边界**夹住**而不是越界。
 *
 * Phase 183：**不再在 2 档停住** —— `0→1→2→3→…→33` 一路可加，减回来同理。
 */
export function stepFirstLineIndent(editor: Editor, delta: 1 | -1): void {
  const level = firstLineIndentLevel(editor)
  const next = Math.min(Math.max(level + delta, 0), FIRST_LINE_INDENT_MAX)
  if (next === level) return
  setFirstLineIndent(editor, next)
}

/* ------------------------------------------------------------------ *
 * Phase 176：标题菜单 / 字号面板的**观感真源**（两处都不能在组件里抄字面量）
 * ------------------------------------------------------------------ */

/**
 * 标题菜单里**每一项的预览样式**（只影响菜单观感）。
 *
 * ⚠️ 与归档 PDF 的标题字号**无关**：PDF 侧是后端 `_heading_size_pt()` 的 16 / 14 / 12pt 三档
 * （`h4`–`h6` 塌陷到 12pt，是**已登记的保留项**，见 `docs/phase176-rich-text-and-pdf.md` §4.2）。
 * 菜单按六档给六种字号，是因为「让用户看见六档长得不一样」才是这个菜单存在的理由；
 * 若菜单也塌成三档，用户选了 H4 却发现跟 H3 一样高 —— 那才是真正的误导。
 */
export const HEADING_PREVIEW_STYLES: Record<string, { fontSize: string; fontWeight: string }> = {
  paragraph: { fontSize: '13px', fontWeight: '400' },
  h1: { fontSize: '22px', fontWeight: '700' },
  h2: { fontSize: '19px', fontWeight: '700' },
  h3: { fontSize: '16px', fontWeight: '700' },
  h4: { fontSize: '14px', fontWeight: '600' },
  h5: { fontSize: '13px', fontWeight: '600' },
  h6: { fontSize: '12px', fontWeight: '600' },
}

/** 标题菜单里显示的文字（`正文` / `标题 1`…`标题 6`）—— 不显示 `H1` 这种程序员写法。 */
export function headingMenuLabel(item: RichToolbarItem): string {
  return item.id === 'paragraph' ? '正文' : `标题 ${item.id.slice(1)}`
}

/** 标题项的预览样式（认不出档位时按正文兜底）。 */
export function headingPreviewStyle(itemId: string): Record<string, string> {
  const style = HEADING_PREVIEW_STYLES[itemId] ?? HEADING_PREVIEW_STYLES.paragraph
  return { fontSize: style.fontSize, fontWeight: style.fontWeight }
}

/**
 * 字号项的 **pt 值**（`size-10.5` → `10.5`；`size-default` → `null`）。
 *
 * 从 **id 派生**而不是另抄一份数字表 —— `SIZE_PRESETS` 已有值，抄第二份就会出现
 * 「加了一档、面板的 `A` 还是旧大小」这种只在菜单里犯的漂移。
 */
export function sizePtOf(itemId: string): number | null {
  const match = /^size-(\d+(?:\.\d+)?)$/.exec(itemId)
  return match ? Number(match[1]) : null
}

/**
 * 字号项的**中文号名**（`size-12` → `小四`）。
 *
 * `size-default`、以及任何**不在 16 档里**的 `size-<pt>`（存量里手写 `13pt` 之类的）
 * 一律 `null` —— 认不出就**别硬编一个号**（13pt 在 Word 里没有对应中文号）。
 */
export function sizeNameOf(itemId: string): string | null {
  const pt = sizePtOf(itemId)
  if (pt === null) return null
  return SIZE_PRESETS.find((preset) => Number.parseFloat(preset.value) === pt)?.name ?? null
}

/**
 * 字号面板里 `A` 的**像素高度**锚点（`pt → px`）。
 *
 * 为什么不是简单等比（旧写法 `pt * 1.15`）：16 档横跨 **5pt → 42pt（8.4 倍）**，
 * 等比缩放会把八号压到 5px（看不清）、把初号顶到 48px（一行都放不下）。
 * 故按「小字号密、大字号疏」**分段线性**：低档拉开可辨差异，高档只做**趋势**提示。
 *
 * 锚点即方案的观感要求：`5→11`、`12→16`、`26→21`、`36→24`、`42→27`。
 * 面板里 `A` 是**视觉标尺**不是真实字号，故上限 27px 而非 42px。
 */
const SIZE_PREVIEW_ANCHORS: readonly { pt: number; px: number }[] = [
  { pt: 5, px: 11 },
  { pt: 12, px: 16 },
  { pt: 26, px: 21 },
  { pt: 36, px: 24 },
  { pt: 42, px: 27 },
]

/** 字号面板里 `A` 的像素高度：在锚点间**分段线性插值**，两端**夹住**（`11–27px`）。 */
export function sizePreviewPx(itemId: string): string {
  const pt = sizePtOf(itemId)
  if (pt === null) return '12px'
  const first = SIZE_PREVIEW_ANCHORS[0]
  const last = SIZE_PREVIEW_ANCHORS[SIZE_PREVIEW_ANCHORS.length - 1]
  if (pt <= first.pt) return `${first.px}px`
  if (pt >= last.pt) return `${last.px}px`
  for (let index = 1; index < SIZE_PREVIEW_ANCHORS.length; index += 1) {
    const high = SIZE_PREVIEW_ANCHORS[index]
    const low = SIZE_PREVIEW_ANCHORS[index - 1]
    if (pt <= high.pt) {
      const ratio = (pt - low.pt) / (high.pt - low.pt)
      return `${Math.round(low.px + ratio * (high.px - low.px))}px`
    }
  }
  return `${last.px}px`
}

/**
 * 「**自定义**字号」的哨兵 id —— 只用于**触发器显示**，**不在** `RICH_TOOLBAR_SIZES` 里。
 *
 * 为什么需要它：存量内容里可能有 `13pt` / `12.5pt` 这类不在 16 档里的字号（后端认任意 pt）。
 * Phase 182 之前这类档位找不到匹配项就回落 `size-default`，触发器于是写着「默认」——
 * **明明是 13pt，却告诉用户「默认」**，比不显示更难查。Phase 183 起单独给一个哨兵，
 * 触发器显示「自定义」，且**不暴露数值**。
 */
export const SIZE_CUSTOM_ID = 'size-custom'

/**
 * 字号项的**显示文案**（触发器当前值 + 面板每项 + `title` / `aria-label` 的取值口径）。
 *
 * Phase 183：**只给中文号，绝不拼 `${pt}pt`**。
 * - `size-default` → `默认`（清除字号）
 * - 16 档内 → `小四` / `初号` …
 * - 16 档外（含 `size-custom` 与任意 `size-<非整档 pt>`）→ `自定义`
 *
 * 形参只取 `id`（`Pick<RichToolbarItem, 'id'>`）—— 它**只读 id**，别让测试为一个假档位
 * 去伪造 `run` / `can` 两个命令。
 */
export function sizeMenuLabel(item: Pick<RichToolbarItem, 'id'>): string {
  if (item.id === 'size-default') return '默认'
  if (item.id === SIZE_CUSTOM_ID) return '自定义'
  return sizeNameOf(item.id) ?? '自定义'
}

/**
 * **零档** id：该维度「没设」的等价物（**不产出**该维度的声明）。
 *
 * 三个维度**各有零档**：对齐 `left`（`text-align:left` 归一删除）/ 缩进 `0` / 行距 `'1'`。
 *
 * ⚠️ Phase 127：**语义不变，用途改变**。三维现在**各自独立取值**（对齐 = 按钮组高亮 /
 * 缩进 / 行距 = 各自下拉的当前值），故**不再**有「挑一个最具体的激活项」这种跨维仲裁
 * （旧 `activeParagraphId` 已删）。本常量因此退为**三个零档 id 的记录**，
 * 供「零档仍在、且不产出声明」这类断言使用 —— 它**不再是**某个下拉的显示兜底。
 */
export const RICH_TOOLBAR_PARAGRAPH_NEUTRAL_IDS: string[] = [
  'align-left',
  'indent-0',
  'firstLine-0',
  'lineHeight-1',
]

/* ------------------------------------------------------------------ *
 * 链接项文案（Phase 119）—— **一处真源**：工具项 `title` / 弹窗正文 / 空选区提示
 * ------------------------------------------------------------------ */

/**
 * 链接按钮的 `title`（**契约**：测试按它选按钮，改这里就够）。
 *
 * Phase 119 修正：旧值是 `插入链接（[文本](url)）` —— 那在教 **Markdown 源码写法**，
 * 而真实交互是 **Word 式**：弹窗**只问地址**，链接文字**由选区决定**。
 * 用户照着 `[文本](url)` 想「文本填哪、url 填哪」，弹窗却只有一个输入框 → **两套心智模型打架**；
 * 何况这是**所见即所得**编辑器，教一个用户**看不见**的语法本身就没有意义。
 */
export const RICH_LINK_TITLE = '插入链接（先选中文字，再填地址）'

/** 弹窗里那句「问什么」。 */
export const RICH_LINK_PROMPT_MESSAGE = '请输入链接地址'

/** 空选区（且不在已有链接内）时的提示 —— 代替现在的「点了没反应」。 */
export const RICH_LINK_EMPTY_SELECTION_TIP = '请先选中要变成链接的文字'

/**
 * 归档件的命运说明 —— **必须让用户看见**（2026-10-15 用户裁决 **(a) UI 上说明**）。
 *
 * 事实（后端已实现，勿改）：存储是 `[文本](url)`，但归档 PDF 只保留文本、**丢弃 URL**
 * （`form_pdf_service.py::_split_inline` 的 `_INLINE_LINK.sub(r"\1", text_value)`）。
 * ⇒ 端到端：编辑器 ✅ → 存储 ✅ → **归档 PDF ❌ 只剩文字**。
 *
 * 为什么不禁用链接（方案 c 已否决）：链接在**在线查看**时仍然有用；
 * 为什么不去补 DOCX 超链接渲染（方案 b 已否决）：要自建 `w:hyperlink` 关系表 + `r:id`，
 * 且有「外链注入」顾虑。故取 (a)：**保留能力 + 当面说清**。
 */
export const RICH_LINK_ARCHIVE_NOTE = '链接用于在线查看；归档 PDF 里会显示为纯文字（不带可点击链接）'

/**
 * 按钮分组（组间渲染分隔线）。顺序 = 工具栏从左到右的显示顺序。
 * 每组 = 一类「Markdown 行内标记」或「Markdown 块语法」。
 *
 * **显示层**：`glyph`（字母 / 符号）优先于 `icon`；两者都没有才回落 `label` 文字。
 * **契约层**恒是 `title` —— 见文件头「显示层与契约层分离」。
 */
export const RICH_TOOLBAR_GROUPS: { id: string; items: RichToolbarItem[] }[] = [
  {
    id: 'marks',
    items: [
      {
        id: 'bold',
        label: '粗体',
        title: '粗体（**x**）',
        // Word 的加粗按钮本来就是一个 `B` —— 找图标不如字母清楚
        glyph: 'B',
        run: (e) => e.chain().focus().toggleBold().run(),
        isActive: (e) => e.isActive('bold'),
        can: (e) => e.can().chain().focus().toggleBold().run(),
      },
      {
        id: 'italic',
        label: '斜体',
        title: '斜体（*x*）',
        glyph: 'I',
        run: (e) => e.chain().focus().toggleItalic().run(),
        isActive: (e) => e.isActive('italic'),
        can: (e) => e.can().chain().focus().toggleItalic().run(),
      },
      {
        id: 'underline',
        label: '下划线',
        title: '下划线（<u>x</u>）',
        glyph: 'U',
        run: (e) => e.chain().focus().toggleUnderline().run(),
        isActive: (e) => e.isActive('underline'),
        can: (e) => e.can().chain().focus().toggleUnderline().run(),
      },
      {
        id: 'strike',
        label: '删除线',
        title: '删除线（~~x~~）',
        glyph: 'S',
        run: (e) => e.chain().focus().toggleStrike().run(),
        isActive: (e) => e.isActive('strike'),
        can: (e) => e.can().chain().focus().toggleStrike().run(),
      },
      {
        id: 'code',
        label: '行内代码',
        title: '行内代码（`x`）',
        // 图标库**没有**「行内代码」语义项；`<>` 是各家编辑器的通行字形（Vditor 同款），
        // 且与上面四个字母同族（紧凑、无需解释）。**不要**为它找一个语义不符的图标。
        glyph: '<>',
        run: (e) => e.chain().focus().toggleCode().run(),
        isActive: (e) => e.isActive('code'),
        can: (e) => e.can().chain().focus().toggleCode().run(),
      },
    ],
  },
  {
    id: 'blocks',
    items: [
      {
        id: 'bulletList',
        label: '无序列表',
        title: '无序列表',
        icon: IconBulletList,
        run: (e) => e.chain().focus().toggleBulletList().run(),
        isActive: (e) => e.isActive('bulletList'),
        can: (e) => e.can().chain().focus().toggleBulletList().run(),
      },
      {
        id: 'orderedList',
        label: '有序列表',
        title: '有序列表',
        icon: IconOrderedList,
        run: (e) => e.chain().focus().toggleOrderedList().run(),
        isActive: (e) => e.isActive('orderedList'),
        can: (e) => e.can().chain().focus().toggleOrderedList().run(),
      },
      {
        id: 'blockquote',
        label: '引用',
        title: '引用块',
        icon: IconQuote,
        run: (e) => e.chain().focus().toggleBlockquote().run(),
        isActive: (e) => e.isActive('blockquote'),
        can: (e) => e.can().chain().focus().toggleBlockquote().run(),
      },
      {
        id: 'codeBlock',
        label: '代码块',
        title: '代码块',
        icon: IconCodeBlock,
        run: (e) => e.chain().focus().toggleCodeBlock().run(),
        isActive: (e) => e.isActive('codeBlock'),
        can: (e) => e.can().chain().focus().toggleCodeBlock().run(),
      },
      {
        id: 'horizontalRule',
        label: '分隔线',
        title: '分隔线（---）',
        icon: IconDivider,
        run: (e) => e.chain().focus().setHorizontalRule().run(),
        can: (e) => e.can().chain().focus().setHorizontalRule().run(),
      },
    ],
  },
  {
    id: 'inserts',
    items: [
      {
        id: 'link',
        label: '链接',
        // ⚠️ Phase 119：**title 改过**（旧值 `插入链接（[文本](url)）` 教的是 Markdown 源码语法，
        // 与「弹窗只问地址、文字由选区决定」的真实交互不符）→ 文案取自单一真源常量。
        title: RICH_LINK_TITLE,
        icon: IconLink,
        run: (e, href) => {
          if (!href) return
          e.chain().focus().extendMarkRange('link').setLink({ href }).run()
        },
        isActive: (e) => e.isActive('link'),
        can: (e) => e.can().chain().focus().setLink({ href: 'https://example.com' }).run(),
      },
      {
        id: 'table',
        // ⚠️ `title` **一字未改**（测试按它选按钮）；本批只改可见视觉与无障碍名。
        label: '插入表格',
        title: '插入表格（3×3，含表头）',
        icon: IconTable,
        run: (e) => e.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
        isActive: (e) => e.isActive('table'),
        can: (e) => e.can().chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
      },
    ],
  },
  {
    id: 'reset',
    items: [
      {
        id: 'clearMarks',
        label: '清格式',
        title: '清除所选文字的格式',
        icon: IconClearFormat,
        run: (e) => e.chain().focus().unsetAllMarks().run(),
        can: (e) => e.can().chain().focus().unsetAllMarks().run(),
      },
    ],
  },
  {
    id: 'history',
    items: [
      {
        id: 'undo',
        label: '撤销',
        title: '撤销（Ctrl+Z）',
        icon: IconUndo,
        // 快捷键由 StarterKit 的 History 扩展自带；这里给的是**按钮**入口
        run: (e) => e.chain().focus().undo().run(),
        can: (e) => e.can().undo(),
      },
      {
        id: 'redo',
        label: '重做',
        title: '重做（Ctrl+Y）',
        icon: IconRedo,
        run: (e) => e.chain().focus().redo().run(),
        can: (e) => e.can().redo(),
      },
    ],
  },
]

/**
 * 「表格」下拉的**编辑命令**（Phase 118 ④）—— 与上面的按钮组**分开导出**。
 *
 * 为什么不放进 `RICH_TOOLBAR_GROUPS`：它们没有「当前档位」语义，由组件渲染成
 * `select`（跑完复位），而不是按钮；混进按钮组会让 `RICH_TOOLBAR_ITEMS` 的
 * 「按钮全集」语义失真。
 *
 * ## ⚠️ 只列「GFM 表格表达得了」的操作
 *
 * 存储是 **GFM 表格**（`| a | b |` + `| --- |`）。**增删行列表达得了，合并 / 拆分表达不了** ——
 * 后者会变成「编辑器里合并了、存下来丢了、归档 PDF 里没合并」的**静默退化**，
 * 故**永久不做**（反向断言钉在 `RichTextEditor.spec.ts`）。
 */
export const RICH_TOOLBAR_TABLE_ITEMS: RichToolbarItem[] = [
  {
    id: 'table-add-row-before',
    label: '上方插入行',
    title: '在当前行上方插入一行',
    run: (e) => e.chain().focus().addRowBefore().run(),
    can: (e) => e.can().chain().focus().addRowBefore().run(),
  },
  {
    id: 'table-add-row-after',
    label: '下方插入行',
    title: '在当前行下方插入一行',
    run: (e) => e.chain().focus().addRowAfter().run(),
    can: (e) => e.can().chain().focus().addRowAfter().run(),
  },
  {
    id: 'table-delete-row',
    label: '删除行',
    title: '删除当前行',
    run: (e) => e.chain().focus().deleteRow().run(),
    can: (e) => e.can().chain().focus().deleteRow().run(),
  },
  {
    id: 'table-add-col-before',
    label: '左侧插入列',
    title: '在当前列左侧插入一列',
    run: (e) => e.chain().focus().addColumnBefore().run(),
    can: (e) => e.can().chain().focus().addColumnBefore().run(),
  },
  {
    id: 'table-add-col-after',
    label: '右侧插入列',
    title: '在当前列右侧插入一列',
    run: (e) => e.chain().focus().addColumnAfter().run(),
    can: (e) => e.can().chain().focus().addColumnAfter().run(),
  },
  {
    id: 'table-delete-col',
    label: '删除列',
    title: '删除当前列',
    run: (e) => e.chain().focus().deleteColumn().run(),
    can: (e) => e.can().chain().focus().deleteColumn().run(),
  },
  {
    id: 'table-delete',
    label: '删除表格',
    title: '删除整个表格',
    run: (e) => e.chain().focus().deleteTable().run(),
    can: (e) => e.can().chain().focus().deleteTable().run(),
  },
]

/** 全部按钮项（展开，供测试遍历）。 */
export const RICH_TOOLBAR_ITEMS: RichToolbarItem[] = RICH_TOOLBAR_GROUPS.flatMap((g) => g.items)

/**
 * **绝不允许**出现在工具栏里的能力（白名单的补集断言源）。
 *
 * 与旧 `RICH_TOOLBAR_FORBIDDEN` 同一条纪律：单测断言 `RICH_TOOLBAR_ITEMS` 与
 * `RICH_TOOLBAR_PARAGRAPH_ITEMS` 的 id **都**与之**无交集**，防止后人「顺手加一个」。理由：
 * - 后端渲染不出 / 会走样：图片 / 视频 / emoji（DOCX 字体缺字形）；
 * - 产出非标准 Markdown：任务列表（`- [ ]` 会被当普通列表文本）、软换行（`hardBreak`）；
 * - **`justify`（两端对齐）永久禁** —— 后端 `_BLOCK_ALIGN` 只有 `left/center/right` 三档、
 *   不认 `justify`；放进来会「屏幕看着对齐、归档 PDF 没对齐」，而且**不报错**。
 *
 * Phase 114-C 已把**对齐 / 缩进**转为**允许**（后端块级白名单已认，见 `docs/当前口径.md` §5.5），
 * 故 `align-*` / `indent` / `outdent` **不再**列于本表 —— 它们的真正防线在
 * `RichTextEditor.spec.ts`：扩展链里 `textAlign` 的 `alignments` **只许三档**。
 */
export const RICH_TOOLBAR_FORBIDDEN_IDS: string[] = [
  'justify',
  'hardBreak',
  'taskList',
  'taskItem',
  'image',
  'insertImage',
  'video',
  'insertVideo',
  'emoji',
]
