<script setup lang="ts">
/**
 * Phase 114：富文本编辑器**统一入口**（Tiptap 封装；取代 Phase 84 的 Vditor 版）。
 *
 * 用途：`RichTextField`（表单平铺富文本字段）与 `ArchiveDetailDrawer`（档案「说明」）
 * **共用本组件** —— 全仓只有这里 `useEditor`，扩展链 / 工具栏白名单 / 只读态才不会各自漂移。
 *
 * ## 对外契约**一字未改**（切换的硬要求）
 *
 * - props：`modelValue` / `mode('wysiwyg'|'preview')` / `height` / `editorId` / `placeholder`
 * - emits：`update:modelValue`
 * - expose：`flush()`
 *
 * 故 `RichTextField` / `ArchiveDetailDrawer` / `FormRenderer` 三个消费方**零改动**。
 *
 * ## 值 = **Markdown**（不是 HTML）
 *
 * 面板里的 `v-model` 与落库的 `archive_form_data.content` 都是 **Markdown 源文本**。
 * Tiptap 默认 `onUpdate` 给的是 HTML —— 这里**不采信**；`setContent` 同理显式
 * `contentType: 'markdown'`。形态口径见 `docs/当前口径.md` §5（Markdown 骨架 +
 * 受控内联 HTML 白名单）。
 *
 * **出口一律过 `normalizeEditorMarkdown()`**（`flush` 与 `onUpdate` 都走它）：它按
 * `docs/decisions/DR-005` 的 **C 档**把「≥2 个连续空行」归一为 1 个（《当前口径》§5.4）。
 * **不归一会漏 `&nbsp;`**：Tiptap 的空段落序列化器在「前一个兄弟也是空段落」时会写入
 * `&nbsp;` 实体，而后端白名单**不认**它 → 归档 PDF 会把 `&nbsp;` 当**字面文本**印出来。
 *
 * ## 只读态 = Tiptap **只读实例**（`editable: false`，不渲染工具栏）
 *
 * 旧版走 `Vditor.preview` 静态渲染；现在是同一个 `Editor` 链 + `editable:false`。
 * **好处**：只读与编辑的渲染规则天然一致，不会再出现「编辑所见 ≠ 只读所见」。
 *
 * ## 扩展链的**唯一真源**是 `buildRichTextExtensions()`
 *
 * 组件只在它之上**追加一个纯 UI 扩展** `Placeholder`（占位文案要跟 props 走）。
 * Placeholder 只加 decoration、**不动 schema**，故不参与序列化 —— 门槛测试
 * （`tiptapRichText.roundtrip.spec.ts`）继续只用 `buildRichTextExtensions()`，
 * 与线上链在「值」这一层**等价**。
 *
 * ## Phase 127（工具栏右侧重设计）：段落**三维各自独立** + 控件图标化
 *
 * - **段落拆成三块**（值域一个字面量没动，只是载体变了）：
 *   对齐 = **独立按钮组**（自绘 SVG 三条横线 + `.is-active`，与 B/I/U 同款）；
 *   缩进 = **独立下拉**（4 档）；行距 = **独立下拉**（3 档）。
 *   ⇒ 旧的「一个含 `<optgroup>` 的下拉」连同 `activeParagraphId`（取「最具体项」）**已删**。
 * - **控件图标化**：三个下拉的前导小号灰字标签换成**图标 / 字形**（统一形态
 *   `[图标/字形] [当前值] ▾`）。⚠️ `title` 是**定位契约**（测试按 `select[title="…"]` 选），
 *   视觉变了、`title` 文字**一个字没改**。
 * - **对齐按钮的自绘 SVG 为什么不用现成图标**：图标库里没有语义正确的「对齐」项
 *   （拿 `Sort` / `Menu` 之类顶替，图形与含义对不上、后人更猜不出），故按 Word 的
 *   三条横线**自绘** —— 长度参差 + 起止位置即表达对齐方向。
 */
import type { Editor } from '@tiptap/core'
import { Placeholder } from '@tiptap/extensions'
import { EditorContent, useEditor } from '@tiptap/vue-3'
import { Memo as IconHeading, Sort as IconLineHeight } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { nextRichTextEditorId } from '@/utils/richTextId'
import { buildRichTextExtensions, normalizeEditorMarkdown, normalizeEditorSoftBreaks } from '@/utils/tiptapRichText'
import {
  RICH_COLOR_PRESETS,
  RICH_LINK_ARCHIVE_NOTE,
  RICH_LINK_EMPTY_SELECTION_TIP,
  RICH_LINK_PROMPT_MESSAGE,
  RICH_TOOLBAR_COLORS,
  RICH_TOOLBAR_GROUPS,
  RICH_TOOLBAR_HEADINGS,
  RICH_TOOLBAR_PARAGRAPH_ALIGN,
  RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT,
  RICH_TOOLBAR_SIZES,
  RICH_TOOLBAR_TABLE_ITEMS,
  SIZE_CUSTOM_ID,
  canApplyBlockStyle,
  canStepFirstLineIndent,
  headingMenuLabel,
  headingPreviewStyle,
  sizeMenuLabel,
  sizePreviewPx,
  stepFirstLineIndent,
  type RichToolbarItem,
} from '@/utils/tiptapToolbar'

const props = withDefaults(
  defineProps<{
    modelValue: string | null | undefined
    /** `wysiwyg` = 编辑（所见即所得）；`preview` = 只读渲染（无工具栏）。 */
    mode?: 'wysiwyg' | 'preview'
    /** 编辑区高度（`preview` 模式忽略，按内容自适应）。默认 `480px`（Phase 118 由 360px 加高）。 */
    height?: string
    /** 同页多实例唯一 id。 */
    editorId?: string
    /** 占位文案（仅编辑态）。 */
    placeholder?: string
  }>(),
  { mode: 'wysiwyg', height: '480px', editorId: '', placeholder: '' },
)

const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

/** 同页多实例唯一 id（序号跨实例共享，见 `@/utils/richTextId`）。 */
const fallbackId = nextRichTextEditorId('rich-text-editor')
const resolvedId = computed(() => props.editorId || fallbackId)
const text = computed(() => props.modelValue ?? '')
const isPreview = computed(() => props.mode === 'preview')

/**
 * 工具栏刷新用的版本号。
 *
 * Tiptap 的 `Editor` 实例**不是**深响应式对象，选区/事务变化不会自动触发 Vue 重渲染。
 * 工具栏的 `editor.can()` / `editor.isActive()` 必须**跟着选区走**，故订阅 `onTransaction`
 * 手动 bump 版本号，让下面的取值函数建立依赖。
 */
const revision = ref(0)

/** 立即把编辑器当前值刷回 v-model。保存 / 离页前调用，避免输入回调延迟漏最后一次修改。 */
function flush(): void {
  const ed = editor.value
  if (!ed || isPreview.value) return
  emit('update:modelValue', normalizeEditorMarkdown(ed))
}

const editor = useEditor({
  content: text.value,
  contentType: 'markdown',
  editable: !isPreview.value,
  extensions: [
    ...buildRichTextExtensions(),
    Placeholder.configure({ placeholder: () => props.placeholder }),
  ],
  editorProps: { attributes: { class: 'tiptap' } },
  /**
   * Phase 176：初始内容里若带段内软换行（`中文\n111`），这里补归一一次。
   *
   * 为什么不能只靠 `SoftBreakNormalizer` 插件：`content` 是**直接构造文档**的、
   * 不产生事务，`appendTransaction` 压根不会被调用 —— 于是「打开一份存量内容」
   * 屏幕上仍然是分两行（用户第一次看到的就是这个）。
   */
  onCreate: ({ editor: ed }) => {
    normalizeEditorSoftBreaks(ed)
  },
  onUpdate: ({ editor: ed }) => emit('update:modelValue', normalizeEditorMarkdown(ed)),
  onTransaction: () => {
    revision.value += 1
  },
  // 点击外部 / 保存按钮时先 flush，堵住「输入后立刻保存」的竞态（与 Vditor 版一致）。
  onBlur: () => flush(),
})

/** 只读 / 编辑态切换（`mode` 若在运行时变化）。 */
watch(isPreview, (next) => editor.value?.setEditable(!next))

/**
 * 外部改值（加载详情 / 切换记录）时同步进编辑器。
 * 用**归一后**的值比对（与 `onUpdate` 发出去的是同一个函数），
 * 避免「自己的输入」被回写打断光标/输入法。
 * `emitUpdate: false` —— 回写本身不该再触发一次 `update:modelValue`（回声）。
 */
watch(text, (next) => {
  const ed = editor.value
  if (!ed || next === normalizeEditorMarkdown(ed)) return
  ed.commands.setContent(next, { contentType: 'markdown', emitUpdate: false })
})

/** 工具项是否激活（读 `revision` 以随选区更新）。 */
function isActive(item: RichToolbarItem): boolean {
  void revision.value
  const ed = editor.value
  return !!ed && !!item.isActive?.(ed)
}

/** 工具项是否可用（`editor.can()`；读 `revision` 以随选区更新）。 */
function canRun(item: RichToolbarItem): boolean {
  void revision.value
  const ed = editor.value
  return !!ed && item.can(ed)
}

/** 执行工具项；`link` 需要先向用户取地址。 */
async function runItem(item: RichToolbarItem): Promise<void> {
  const ed = editor.value
  if (!ed) return
  if (item.id === 'link') {
    // Phase 119：**空选区先判** —— 现在的行为是「点了没反应」（弹窗问了地址，可没有文字可变成链接），
    // 用户只能猜。这里明确说一句就够。
    // ⚠️ **不能一刀切拦空选区**：光标停在**已有链接内**时必须放行 ——
    // 那是「改地址」的**唯一**路径（下面用 `getAttributes('link').href` 预填就是为它服务的）。
    if (ed.state.selection.empty && !ed.isActive('link')) {
      ElMessage.warning(RICH_LINK_EMPTY_SELECTION_TIP)
      return
    }
    try {
      const href = (ed.getAttributes('link').href as string | undefined) ?? ''
      const { value } = await ElMessageBox.prompt(
        // `message` 用 VNode 而不是字符串：`\n` 在弹窗里**不生效**（文本节点），
        // 而「归档 PDF 只留纯文字」这条**必须让用户看见**（2026-10-15 裁决 (a)）。
        h('div', [
          h('div', RICH_LINK_PROMPT_MESSAGE),
          h(
            'div',
            { style: 'margin-top:6px;font-size:12px;color:var(--el-text-color-secondary)' },
            RICH_LINK_ARCHIVE_NOTE,
          ),
        ]),
        '插入链接',
        {
          inputPlaceholder: 'https://',
          inputValue: href,
        },
      )
      item.run(ed, value)
    } catch {
      // 用户取消 —— 不改动内容
    }
    return
  }
  item.run(ed)
}

/** 当前标题档位（标题菜单的当前值）。 */
const activeHeadingId = computed<string>(() => {
  void revision.value
  const ed = editor.value
  if (!ed) return 'paragraph'
  return RICH_TOOLBAR_HEADINGS.find((i) => i.isActive?.(ed))?.id ?? 'paragraph'
})

/** 当前标题项（触发器要显示「正文 / 标题 3」这种人话）。 */
const activeHeading = computed<RichToolbarItem>(
  () => RICH_TOOLBAR_HEADINGS.find((i) => i.id === activeHeadingId.value) ?? RICH_TOOLBAR_HEADINGS[0],
)

/** 当前颜色 / 字号档位（`select` 的 value）。 */
const activeColorId = computed<string>(() => {
  void revision.value
  const ed = editor.value
  if (!ed) return 'color-default'
  return RICH_TOOLBAR_COLORS.find((i) => i.isActive?.(ed))?.id ?? 'color-default'
})

/**
 * 当前字号档位（`size-default` / `size-12` / **`size-custom`**）。
 *
 * Phase 183：**必须区分「默认」与「自定义」**。旧写法找不到匹配项就回落 `size-default`，
 * 于是存量 `13pt`（16 档之外）的触发器会写「默认」—— 明明设了字号却说默认，
 * 比不显示更难查。现在：没有任何 `fontSize` → `size-default`；有但对不上预设 → `size-custom`。
 */
const activeSizeId = computed<string>(() => {
  void revision.value
  const ed = editor.value
  if (!ed) return 'size-default'
  const matched = RICH_TOOLBAR_SIZES.find((i) => i.isActive?.(ed))?.id
  if (matched) return matched
  return ed.getAttributes('textStyle').fontSize ? SIZE_CUSTOM_ID : 'size-default'
})

/** 当前颜色档位（色板触发器要显示「现在是哪个颜色」）。 */
const activeColor = computed<RichToolbarItem | undefined>(() =>
  RICH_TOOLBAR_COLORS.find((i) => i.id === activeColorId.value),
)

/**
 * 色板（popover）开关 —— **Phase 121**。
 *
 * 此前「颜色」是原生 `select`：把色块塞进 `<option>` 里**渲染色块不可靠**（各平台不一样），
 * 高矮 / 箭头也跟本排其它控件对不齐。改成**自绘面板**：一屏铺开的真实色块 + 「自动」。
 * ⚠️ 换的只是**载体**（`RICH_TOOLBAR_COLORS` 那份清单没被搬进组件 —— 组件不抄 hex）；
 * 档位数 Phase 131 由 11 项扩到 **51 项**（自动 + 10 基色 × 5 深浅）。
 */
const colorOpen = ref(false)

/**
 * Phase 176：**同时只允许一个弹层打开**（标题 / 字号 / 对齐 / 行距 / 颜色）。
 *
 * 为什么要「同时只一个」：五个弹层各自绝对定位、都从触发器下方展开，
 * 允许并存就会出现面板互相压盖（点开字号再点对齐，字号面板还压在下面）。
 * 故统一收进一个 `openMenu`，任一触发器的点击都会先关掉其余。
 */
type MenuId = 'title' | 'size' | 'align' | 'lineHeight'
const openMenu = ref<MenuId | null>(null)

function toggleMenu(id: MenuId): void {
  colorOpen.value = false
  openMenu.value = openMenu.value === id ? null : id
}

function toggleColor(): void {
  openMenu.value = null
  colorOpen.value = !colorOpen.value
}

/**
 * 点弹层外关掉。
 *
 * 判据是 `closest('.rt-pop')` —— 所有「触发器 + 面板」的组合都包在 `.rt-pop` 里，
 * 故点触发器自身或面板内部都**不算外面**（交给各自的 toggle / pick 处理），
 * 而点另一个触发器时由 `toggleMenu()` 负责关掉旧的。
 *
 * `mousedown` 早于 `click`：用 `mousedown` 就不会出现「刚点开就被自己的 click 关掉」。
 */
function onDocumentMouseDown(event: MouseEvent): void {
  if (!colorOpen.value && openMenu.value === null) return
  const target = event.target as HTMLElement | null
  if (target?.closest('.rt-pop')) return
  colorOpen.value = false
  openMenu.value = null
}

onMounted(() => document.addEventListener('mousedown', onDocumentMouseDown))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocumentMouseDown))

/** 色块背景色：hex 从**预设单一真源**取（`color-default` 没有值 → 交给 `is-none` 斜线样式）。 */
function swatchStyle(item: RichToolbarItem): Record<string, string> {
  const preset = RICH_COLOR_PRESETS.find((p) => p.id === item.id)
  return preset ? { backgroundColor: preset.value } : {}
}

const activeColorLabel = computed(() => activeColor.value?.label ?? '自动')

function pickColor(item: RichToolbarItem): void {
  const ed = editor.value
  if (!ed) return
  item.run(ed)
  colorOpen.value = false
}

/**
 * Phase 127：段落各维**独立取值**（旧 `activeParagraphId`「取最具体项」已删除）。
 *
 * 为什么必须改：各维有了**自己的控件**，「挑一个最具体的激活项喂给唯一那个下拉」
 * 既没必要、也把另外两维**藏成隐式状态**。
 * 现在每维只在自己那一维的项里找当前档位 —— **零档也参与匹配**。
 */
function activeIdIn(ed: Editor, items: RichToolbarItem[]): string | null {
  return items.find((item) => item.isActive?.(ed))?.id ?? null
}

/**
 * 对齐当前档位（**兜底到 `align-left`**）。
 *
 * 与行距不同：`align-left` 的 `isActive` 在「没设对齐」时为 `false`（它是零档，
 * 只高亮**显式**设过的档位）。但触发器是**图标按钮**，总得画一个方向出来 ——
 * 没设对齐时画「左」是诚实的（默认就是左），弹层里也把勾打在「左对齐」上。
 */
const activeAlignId = computed<string>(() => {
  void revision.value
  const ed = editor.value
  if (!ed) return 'align-left'
  return activeIdIn(ed, RICH_TOOLBAR_PARAGRAPH_ALIGN) ?? 'align-left'
})

/** 行距当前档位（无编辑器 / 认不出 → 零档「单倍」）。 */
const activeLineHeightId = computed<string>(() => {
  void revision.value
  const ed = editor.value
  if (!ed) return 'lineHeight-1'
  return activeIdIn(ed, RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT) ?? 'lineHeight-1'
})

const activeLineHeight = computed<RichToolbarItem>(
  () =>
    RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT.find((i) => i.id === activeLineHeightId.value) ??
    RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT[0],
)

/**
 * 字号触发器的当前文案。
 *
 * ⚠️ 不能再用「在 `RICH_TOOLBAR_SIZES` 里找当前 id」的写法：`size-custom` **不在**那个列表里，
 * 找不到就会回落第一项（「默认」）—— 又回到「13pt 显示默认」的老问题上。
 * 直接把 `activeSizeId` 交给 `sizeMenuLabel()`，由它统一决定「默认 / 中文号 / 自定义」。
 */
const activeSizeLabel = computed<string>(() => {
  void revision.value
  return sizeMenuLabel({ id: activeSizeId.value })
})

/**
 * 缩进 / 对齐 / 行距是否**可用**（`disabled` 判据）—— 三者**共用一个**判据
 * （它们挂的是同一族块级属性、同一个落点节点，判据没有分叉的理由）。
 *
 * 为什么必须置灰：`updateAttributes` 在挂不了块级属性的块（`codeBlock` 等）上是**静默
 * no-op** —— 不报错、不改内容，用户只会觉得「点了没反应」。
 *
 * ⚠️ 判据是**能力**（当前块挂不挂得了），不是「现在是不是正文」：标题也能挂（Phase 131）。
 */
const blockStyleAvailable = computed<boolean>(() => {
  void revision.value
  const ed = editor.value
  return !!ed && canApplyBlockStyle(ed)
})

/**
 * 对齐按钮的**自绘 SVG** 几何（三条横线、长度不同）—— 图标库里没有语义正确的对齐项，
 * 硬找现成图标会让图形与含义对不上，故自绘。
 *
 * 画布 `16×16`、左右各留 `2`（可用宽 `12`）；三条线长度 `12 / 8 / 11`（参差不齐才有辨识度）。
 *
 * Phase 176：几何**原样复用**到对齐弹层里的每一项 —— 触发器画「当前方向」，
 * 弹层画「每个方向」，两边同一张图才认得出是同一个控件。
 */
const ALIGN_SVG_LINES = [
  { y: 4, width: 12 },
  { y: 8, width: 8 },
  { y: 12, width: 11 },
] as const

/** 某条横线的左端 `x` —— 由**对齐方向**（按钮 id）决定：齐左 / 居中 / 齐右。 */
function alignLineX(itemId: string, width: number): number {
  const slack = 12 - width
  if (itemId === 'align-center') return 2 + slack / 2
  if (itemId === 'align-right') return 2 + slack
  return 2
}

/**
 * Phase 182：**缩进**两颗按钮的 SVG 几何（画布 `16×16`）。
 *
 * 三条「正文线」在右侧（`x 6.5 → 14`），左侧留出 `2–4.5` 给**箭头**：
 * 减少 = 箭头朝**左**（把文字往页边拉出去），增加 = 箭头朝**右**（往版心推）——
 * 与 Word「减少 / 增加缩进」两个图标的方向语义一致。
 *
 * ⚠️ 为什么不再用文字「首 + ‹/›」：两颗粒按钮原先各占「一个汉字 + 一个箭头」的宽度，
 * 视觉密度与旁边 14px 的图标按钮不成一族；且「首」现在也不再是用户可见词（统一叫「缩进」）。
 */
const INDENT_SVG_LINES = [
  { y: 4, x1: 6.5, x2: 14 },
  { y: 8, x1: 6.5, x2: 14 },
  { y: 12, x1: 6.5, x2: 14 },
] as const

/** 缩进箭头折线（`points`）—— 朝左 / 朝右只差一个端点。 */
const INDENT_ARROW_POINTS = {
  decrease: '4.5 5.5 2 8 4.5 10.5',
  increase: '2 5.5 4.5 8 2 10.5',
} as const

/* ------------------------------------------------------------------ *
 * Phase 176 / 182：缩进 = **两颗粒图标按钮**（步进 0 ↔ 1 ↔ 2，边界置灰）
 *
 * 为什么不是下拉：调缩进是「多按一下多缩一格」的动作（同 Word 的「增加/减少缩进」），
 * 下拉要先展开再挑档 —— 慢一倍。档位只有 3 个，正好适合步进。
 * ------------------------------------------------------------------ */

/** 当前缩进档位（`firstLineIndent` 的 0 / 1 / 2）—— 只用于**判边界**，按钮不显示数字。 */
const canDecreaseFirstLine = computed<boolean>(() => {
  void revision.value
  const ed = editor.value
  return !!ed && canStepFirstLineIndent(ed, -1)
})

const canIncreaseFirstLine = computed<boolean>(() => {
  void revision.value
  const ed = editor.value
  return !!ed && canStepFirstLineIndent(ed, 1)
})

function changeFirstLine(delta: 1 | -1): void {
  const ed = editor.value
  if (ed) stepFirstLineIndent(ed, delta)
}

/** 按组 id 取工具项（组缺失时给空数组 —— 渲染成空段比整条工具栏炸掉好）。 */
function itemsOf(groupId: string): RichToolbarItem[] {
  return RICH_TOOLBAR_GROUPS.find((group) => group.id === groupId)?.items ?? []
}

/**
 * 工具栏的**段序**（从左到右）—— Phase 176 按方案 §七 的顺序重排。
 *
 * 为什么不能直接 `v-for RICH_TOOLBAR_GROUPS`：方案要求的顺序把「链接 / 表格」
 * 提到「标题 / 字号」之前，而 `RICH_TOOLBAR_GROUPS` 里 `blocks`（列表 / 引用 / 代码块…）
 * 排在 `inserts` 前面。故这里显式给段序，`items` 仍**从 `RICH_TOOLBAR_GROUPS` 取** ——
 * 段序是本文件的事，工具项清单仍是 `tiptapToolbar.ts` 的事（单一真源）。
 *
 * ⚠️ 段序末尾的 `blocks` / `reset` / `history` 是**既有能力的保留位**（方案 §七 的清单里没列，
 * 但删掉 = 功能倒退，尤其撤销/重做）。见 `docs/phase176-rich-text-and-pdf.md` §8.1 偏差 5。
 */
const TOOLBAR_SEGMENTS: {
  key: string
  kind: MenuId | 'buttons' | 'firstLine'
  items: RichToolbarItem[]
}[] = [
  { key: 'marks', kind: 'buttons', items: itemsOf('marks') },
  { key: 'inserts', kind: 'buttons', items: itemsOf('inserts') },
  { key: 'title', kind: 'title', items: [] },
  { key: 'size', kind: 'size', items: [] },
  { key: 'firstLine', kind: 'firstLine', items: [] },
  { key: 'align', kind: 'align', items: [] },
  { key: 'lineHeight', kind: 'lineHeight', items: [] },
  { key: 'blocks', kind: 'buttons', items: itemsOf('blocks') },
  { key: 'reset', kind: 'buttons', items: itemsOf('reset') },
  { key: 'history', kind: 'buttons', items: itemsOf('history') },
]

/* ------------------------------------------------------------------ *
 * Phase 176：弹层交互（选择 / 键盘）
 * ------------------------------------------------------------------ */

/** 从弹层里挑一项 → 执行并收起（标题 / 字号两个菜单共用）。 */
function pickMenuItem(item: RichToolbarItem): void {
  const ed = editor.value
  if (!ed) return
  item.run(ed)
  openMenu.value = null
}

/**
 * 打开后把焦点放到**当前档位**那一项上（没有则第一项）。
 *
 * 为什么要把焦点搬进面板：键盘用户按 `↓` 打开菜单后，必须能立刻用 `↑/↓ + Enter` 选；
 * 焦点停在触发器上，方向键只会滚动页面。
 */
async function focusMenuItem(panelSelector: string): Promise<void> {
  await nextTick()
  const panel = document.querySelector<HTMLElement>(`#${resolvedId.value} ${panelSelector}`)
  const items = panel ? Array.from(panel.querySelectorAll<HTMLElement>('.rt-menu-item')) : []
  const target = items.find((item) => item.classList.contains('is-active')) ?? items[0]
  target?.focus()
  // 字号面板 17 行：当前档位可能在滚动区外（例如选中「八号」），打开就得看得见
  if (target) revealMenuItem(target)
}

/** `↓` / `Enter` / `Space` 在**触发器**上 → 打开菜单并把焦点搬进去。 */
async function openMenuWithKeyboard(id: MenuId, panelSelector: string): Promise<void> {
  if (openMenu.value !== id) toggleMenu(id)
  if (openMenu.value === id) await focusMenuItem(panelSelector)
}

/**
 * 弹层里的方向键 / Esc。
 *
 * `Enter` / `Space` **不拦** —— 面板项是原生 `<button>`，浏览器自己会点它；
 * 拦下来反而要自己实现「触发 click」，多一处可能与原生不一致的路径。
 */
function onMenuKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    openMenu.value = null
    // 焦点还给触发器：否则关掉面板后焦点丢到 body，Tab 会从页首重新数起
    const trigger = (event.currentTarget as HTMLElement)
      .closest('.rt-pop')
      ?.querySelector<HTMLElement>('.rt-menu-trigger')
    trigger?.focus()
    return
  }
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  event.preventDefault()
  const panel = event.currentTarget as HTMLElement
  const items = Array.from(panel.querySelectorAll<HTMLElement>('.rt-menu-item'))
  if (items.length === 0) return
  const current = items.indexOf(document.activeElement as HTMLElement)
  const delta = event.key === 'ArrowDown' ? 1 : -1
  const next = current < 0 ? 0 : (current + delta + items.length) % items.length
  items[next].focus()
  revealMenuItem(items[next])
}

/**
 * Phase 182：把菜单项滚进可见区。
 *
 * 字号面板有 **17 行**、`max-height: 360px`，键盘 ↑↓ 走到下半段时焦点会落在视口外
 * （焦点在那儿、但看不见，用户以为键盘失灵）。`scrollIntoView` 只在**有实现**时调 ——
 * jsdom 没实现它，直接调会在测试里抛 `not a function`。
 */
function revealMenuItem(item: HTMLElement): void {
  if (typeof item.scrollIntoView === 'function') item.scrollIntoView({ block: 'nearest' })
}

/**
 * 「表格」下拉是否**渲染且可用** —— **仅当光标在表格内**（Phase 118 ④，Phase 120 改为「渐进显露」）。
 *
 * 判据：`isActive('table')`。表格是**节点**，选区落在任一单元格里即为「在表格内」，
 * 与按钮同一套写法（读 `revision` 以随选区更新），不另立真源。
 *
 * ⚠️ Phase 120 起它同时驱动模板的 `v-if`：**不在表格里就整块不渲染**（连分隔线一起）。
 * 旧写法是常驻 + `disabled`，实测反馈是「永远灰着一条」最显乱；而插了表格它才出现，
 * 用户自然知道它是干什么的 —— 比常驻禁用更好懂，**且不丢任何能力**。
 */
const canEditTable = computed<boolean>(() => {
  void revision.value
  const ed = editor.value
  return !!ed && ed.isActive('table')
})

/**
 * 「表格」下拉的处理 —— **一次性命令**，不是「档位」。
 *
 * 与「档位型」控件的两点刻意差异：
 * 1. 跑完把 `select` 的 DOM 值**复位**为 `''`：这些命令没有「当前档位」可言，
 *    不复位会让下拉停在上次点的那条命令上（看着像状态，其实只是历史）；
 * 2. 不需要「激活态」计算：`:value` 恒为 `''`，显示恒是占位项。
 */
function onTableCommand(event: Event): void {
  const el = event.target as HTMLSelectElement
  const item = RICH_TOOLBAR_TABLE_ITEMS.find((i) => i.id === el.value)
  const ed = editor.value
  if (item && ed) item.run(ed)
  el.value = ''
}

defineExpose({ flush })
</script>

<template>
  <div
    :id="resolvedId"
    class="rich-text-editor"
    :class="isPreview ? 'is-preview' : 'is-wysiwyg'"
  >
    <div v-if="!isPreview" class="rich-text-toolbar" role="toolbar" aria-label="富文本工具栏">
      <!-- Phase 176：**段序**由 `TOOLBAR_SEGMENTS` 给（方案 §七 的顺序），
           每个 `segment` 自带一条前置分隔线；`items` 仍是 `RICH_TOOLBAR_GROUPS` 的同一批对象
           —— 段序与清单各管一头，谁也没抄第二份。 -->
      <template v-for="(segment, si) in TOOLBAR_SEGMENTS" :key="segment.key">
        <span v-if="si > 0" class="rt-sep" />
        <button
          v-for="item in segment.items"
          :key="item.id"
          type="button"
          class="rt-btn"
          :class="{ 'is-active': isActive(item) }"
          :disabled="!canRun(item)"
          :title="item.title"
          :aria-label="item.label"
          :aria-pressed="isActive(item)"
          @click="runItem(item)"
        >
          <!-- 显示层三选一：字形（B / I / U / S / `<>`）> 图标 > 文字兜底。
               `title` 才是契约（测试按它选按钮）；`aria-label` 兜无障碍与「按文字找」。 -->
          <span v-if="item.glyph" class="rt-glyph" :class="`rt-glyph-${item.id}`">
            {{ item.glyph }}
          </span>
          <component :is="item.icon" v-else-if="item.icon" class="rt-icon" />
          <span v-else>{{ item.label }}</span>
        </button>
      </template>

      <!-- ================== Phase 176-④ 标题菜单（取代原生 `select`） ==================
           原生 `select` 的根本问题：`<option>` 里**放不了样式** —— 七档标题在下拉里长得
           一模一样，用户只能读「H1 / H2」猜。这里每项按**自己的标题样式**渲染预览。
           `title="标题"` 仍是**定位契约**（测试按 `button[title="标题"]` 选）。 -->
      <span class="rt-menu rt-pop">
        <button
          type="button"
          class="rt-menu-trigger"
          :disabled="!editor"
          title="标题"
          aria-label="标题"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'title'"
          @click="toggleMenu('title')"
          @keydown.down.prevent="openMenuWithKeyboard('title', '.rt-heading-panel')"
        >
          <IconHeading class="rt-icon" />
          <span class="rt-menu-value">{{ headingMenuLabel(activeHeading) }}</span>
          <span class="rt-caret" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'title'"
          class="rt-menu-panel rt-heading-panel"
          role="menu"
          aria-label="标题"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in RICH_TOOLBAR_HEADINGS"
            :key="item.id"
            type="button"
            class="rt-menu-item rt-heading-item"
            :class="{ 'is-active': item.id === activeHeadingId }"
            role="menuitemradio"
            :aria-checked="item.id === activeHeadingId"
            :title="item.title"
            :style="headingPreviewStyle(item.id)"
            @click="pickMenuItem(item)"
          >
            <span class="rt-heading-preview">{{ headingMenuLabel(item) }}</span>
            <span v-if="item.id === activeHeadingId" class="rt-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </span>

      <!-- ================== 字号菜单（Word 标准中文字号 **16 档**） ==================
           每项三段：`A` 预览（`sizePreviewPx`，分段缩放到 11–27px）/ **中文号** / 勾选。
           **Phase 183：不显示任何 `pt`** —— 老师只认「小四 / 初号」，`12pt` 是给后端看的，
           摆在面板里只会让人多换算一次；16 档之外的手写字号（存量 `13pt`）显示「自定义」。
           16 行必然超出一屏：面板给 `max-height` 自己滚，键盘 ↑↓ 打开的项会滚到可见处。 -->
      <span class="rt-menu rt-pop">
        <button
          type="button"
          class="rt-menu-trigger"
          :disabled="!editor"
          title="字号"
          aria-label="字号"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'size'"
          @click="toggleMenu('size')"
          @keydown.down.prevent="openMenuWithKeyboard('size', '.rt-size-panel')"
        >
          <span class="rt-glyph rt-glyph-size" aria-hidden="true">A</span>
          <span class="rt-menu-value">{{ activeSizeLabel }}</span>
          <span class="rt-caret" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'size'"
          class="rt-menu-panel rt-size-panel"
          role="menu"
          aria-label="字号"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in RICH_TOOLBAR_SIZES"
            :key="item.id"
            type="button"
            class="rt-menu-item rt-size-item"
            :class="{ 'is-active': item.id === activeSizeId }"
            role="menuitemradio"
            :aria-checked="item.id === activeSizeId"
            :aria-label="sizeMenuLabel(item)"
            :title="item.title"
            @click="pickMenuItem(item)"
          >
            <span class="rt-size-preview" :style="{ fontSize: sizePreviewPx(item.id) }">A</span>
            <span class="rt-size-name">{{ sizeMenuLabel(item) }}</span>
            <span v-if="item.id === activeSizeId" class="rt-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </span>

      <!-- Phase 121 / 131：颜色 = **自绘色板**（自动 + 50 档主题色）。
           Phase 176 把它挪到「字号」之后 —— 两者都是**文字样式**，挨着才顺手；
           方案 §七 的清单没提颜色，但它**是既有能力**，不能因为没被列举就删掉。 -->
      <span class="rt-menu rt-pop rt-color">
        <button
          type="button"
          class="rt-color-trigger"
          :disabled="!editor"
          :title="`文字颜色：${activeColorLabel}`"
          :aria-label="`文字颜色：${activeColorLabel}`"
          aria-haspopup="true"
          :aria-expanded="colorOpen"
          @click="toggleColor()"
        >
          <span
            class="rt-color-dot"
            :class="{ 'is-none': activeColorId === 'color-default' }"
            :style="swatchStyle(activeColor ?? RICH_TOOLBAR_COLORS[0])"
          />
          <span class="rt-caret" aria-hidden="true" />
        </button>
        <div v-if="colorOpen" class="rt-color-panel" role="group" aria-label="文字颜色">
          <button
            v-for="item in RICH_TOOLBAR_COLORS"
            :key="item.id"
            type="button"
            class="rt-color-swatch"
            :class="{
              'is-active': item.id === activeColorId,
              'is-none': item.id === 'color-default',
            }"
            :style="swatchStyle(item)"
            :title="item.title"
            :aria-label="item.label"
            :aria-pressed="item.id === activeColorId"
            @click="pickColor(item)"
          />
        </div>
      </span>

      <!-- ============== Phase 182 缩进 = **两颗粒图标按钮**（步进 0↔1↔2） ==============
           为什么不是下拉：调缩进是「多按一下多缩一格」的动作（同 Word 的增加/减少缩进），
           下拉要先展开再挑档，慢一倍。`title` / `aria-label` 是**定位契约**（减少 / 增加）。
           底层一字未改：仍是 `text-indent`、仍是 0→1→2 字符、内部变量仍叫 `firstLine*`；
           这一笔只把**用户可见文案与字形**统一成「缩进」。 -->
      <span class="rt-firstline" role="group" aria-label="缩进">
        <button
          type="button"
          class="rt-btn"
          title="减少缩进"
          aria-label="减少缩进"
          :disabled="!canDecreaseFirstLine"
          @click="changeFirstLine(-1)"
        >
          <svg class="rt-icon rt-icon-indent" viewBox="0 0 16 16" aria-hidden="true">
            <line
              v-for="line in INDENT_SVG_LINES"
              :key="`out-${line.y}`"
              :x1="line.x1"
              :y1="line.y"
              :x2="line.x2"
              :y2="line.y"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
            />
            <polyline
              :points="INDENT_ARROW_POINTS.decrease"
              fill="none"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </button>
        <button
          type="button"
          class="rt-btn"
          title="增加缩进"
          aria-label="增加缩进"
          :disabled="!canIncreaseFirstLine"
          @click="changeFirstLine(1)"
        >
          <svg class="rt-icon rt-icon-indent" viewBox="0 0 16 16" aria-hidden="true">
            <line
              v-for="line in INDENT_SVG_LINES"
              :key="`in-${line.y}`"
              :x1="line.x1"
              :y1="line.y"
              :x2="line.x2"
              :y2="line.y"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
            />
            <polyline
              :points="INDENT_ARROW_POINTS.increase"
              fill="none"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </button>
      </span>

      <!-- ================== 对齐 = 图标按钮 + 弹层（Phase 176-⑥） ==================
           三颗常驻按钮收成「当前方向 + ▾」：省下的横向空间正好给标题 / 字号两个菜单。
           弹层每项**带自己方向的 SVG**（`ALIGN_SVG_LINES` 原样复用）—— 中文长标签
           「左对齐 / 居中 / 右对齐」反而不如三条横线快。 -->
      <span class="rt-menu rt-pop">
        <button
          type="button"
          class="rt-menu-trigger"
          :disabled="!blockStyleAvailable"
          title="段落对齐"
          aria-label="段落对齐"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'align'"
          @click="toggleMenu('align')"
          @keydown.down.prevent="openMenuWithKeyboard('align', '.rt-align-panel')"
        >
          <svg class="rt-icon rt-icon-align" viewBox="0 0 16 16" aria-hidden="true">
            <line
              v-for="line in ALIGN_SVG_LINES"
              :key="line.y"
              :x1="alignLineX(activeAlignId, line.width)"
              :y1="line.y"
              :x2="alignLineX(activeAlignId, line.width) + line.width"
              :y2="line.y"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
            />
          </svg>
          <span class="rt-caret" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'align'"
          class="rt-menu-panel rt-align-panel"
          role="menu"
          aria-label="段落对齐"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in RICH_TOOLBAR_PARAGRAPH_ALIGN"
            :key="item.id"
            type="button"
            class="rt-menu-item"
            :class="{ 'is-active': item.id === activeAlignId }"
            role="menuitemradio"
            :aria-checked="item.id === activeAlignId"
            :title="item.title"
            :aria-label="item.label"
            @click="pickMenuItem(item)"
          >
            <svg class="rt-icon rt-icon-align" viewBox="0 0 16 16" aria-hidden="true">
              <line
                v-for="line in ALIGN_SVG_LINES"
                :key="line.y"
                :x1="alignLineX(item.id, line.width)"
                :y1="line.y"
                :x2="alignLineX(item.id, line.width) + line.width"
                :y2="line.y"
                stroke="currentColor"
                stroke-width="1.4"
                stroke-linecap="round"
              />
            </svg>
            <span class="rt-menu-item-label">{{ item.label }}</span>
            <span v-if="item.id === activeAlignId" class="rt-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </span>

      <!-- ================== 行距 = 图标按钮 + 弹层（Phase 176-⑥） ================== -->
      <span class="rt-menu rt-pop">
        <button
          type="button"
          class="rt-menu-trigger"
          :disabled="!blockStyleAvailable"
          title="段落行距"
          aria-label="段落行距"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'lineHeight'"
          @click="toggleMenu('lineHeight')"
          @keydown.down.prevent="openMenuWithKeyboard('lineHeight', '.rt-lineheight-panel')"
        >
          <IconLineHeight class="rt-icon" />
          <span class="rt-menu-value">{{ activeLineHeight.label }}</span>
          <span class="rt-caret" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'lineHeight'"
          class="rt-menu-panel rt-lineheight-panel"
          role="menu"
          aria-label="段落行距"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in RICH_TOOLBAR_PARAGRAPH_LINE_HEIGHT"
            :key="item.id"
            type="button"
            class="rt-menu-item"
            :class="{ 'is-active': item.id === activeLineHeightId }"
            role="menuitemradio"
            :aria-checked="item.id === activeLineHeightId"
            :title="item.title"
            :aria-label="item.label"
            @click="pickMenuItem(item)"
          >
            <span class="rt-menu-item-label">{{ item.label }}</span>
            <span v-if="item.id === activeLineHeightId" class="rt-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </span>

      <!-- Phase 118 ④：表格**编辑**（增删行列 / 删表）—— 与上面的「插入表格」按钮分工。
           ⚠️ Phase 120：改为「**渐进显露**」—— 不在表格里时**整块不渲染**（连分隔线一起，
           否则留一条孤线）；插了表格它才出现，用户自然知道它是干什么的，比常驻禁用更好懂
           且**不丢能力**（`canEditTable` 判据一字未动，只是从 `:disabled` 挪到了 `v-if`）。
           命令项见 `RICH_TOOLBAR_TABLE_ITEMS`：只列 GFM 表格表达得了的操作 ——
           合并 / 拆分单元格**永久不做**（Markdown 表达不了）。
           可见标签「表格」已去掉：占位项「表格操作」本身就自明，两个词并排是重复。 -->
      <template v-if="canEditTable">
        <span class="rt-sep" />
        <label class="rt-select">
          <select :value="''" @change="onTableCommand">
            <option value="" disabled>表格操作</option>
            <option v-for="item in RICH_TOOLBAR_TABLE_ITEMS" :key="item.id" :value="item.id">
              {{ item.label }}
            </option>
          </select>
        </label>
      </template>
    </div>

    <EditorContent
      v-if="editor"
      :editor="editor"
      class="rich-text-body tams-simsun"
      :style="isPreview ? undefined : { height: props.height }"
    />
  </div>
</template>

<style scoped>
.rich-text-editor {
  width: 100%;
}

.rich-text-editor.is-preview {
  min-height: 60px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  padding: 8px 12px;
  background-color: var(--el-fill-color-blank);
}

/* 编辑态：工具栏 + 可滚动编辑区（高度由 height prop 给） */
.rich-text-editor.is-wysiwyg {
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  overflow: hidden;
}

.rich-text-toolbar {
  /* Phase 121：**自绘下拉箭头**的单一来源（原生 select 与色板触发器共用同一张图，
     否则「去掉原生箭头」后会变成一个新箭头 + 一个旧箭头并存的更乱状态）。
     `%23` = `#`（data URI 里 `#` 必须转义，否则被当成 fragment）。 */
  --rt-caret: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.5 4.5 6 8l3.5-3.5' fill='none' stroke='%23909399' stroke-width='1.4' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 6px 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background-color: var(--el-fill-color-light);
}

/* 按钮一律**等宽等高**（26px）—— 图标 / 字母/文字三种显示都占同一格，扫读才整齐 */
.rt-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  height: 26px;
  border: 1px solid transparent;
  border-radius: 3px;
  background: transparent;
  color: var(--el-text-color-regular);
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  padding: 0 4px;
}

/* 字形族（B / I / U / S / `<>`）：略大一号，字符本身才看得清 */
.rt-glyph {
  font-size: 13px;
}

/* 四个字母**各自带自己的样式** —— 一眼对应 B/I/U/S，不必读提示 */
.rt-glyph-bold {
  font-weight: 700;
}

.rt-glyph-italic {
  font-style: italic;
}

.rt-glyph-underline {
  text-decoration: underline;
}

.rt-glyph-strike {
  text-decoration: line-through;
}

/* 图标族（@element-plus/icons-vue）：svg 自带 viewBox、**不带宽高属性** → 尺寸由这里定 */
.rt-icon {
  width: 14px;
  height: 14px;
}

.rt-btn:hover:not(:disabled) {
  background-color: var(--el-fill-color);
}

.rt-btn.is-active {
  background-color: var(--el-color-primary-light-8);
  border-color: var(--el-color-primary-light-5);
  color: var(--el-color-primary);
}

.rt-btn:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.rt-sep {
  width: 1px;
  align-self: stretch;
  margin: 0 2px;
  background-color: var(--el-border-color-lighter);
}

/* 下拉组：小号灰字标签 + select。
   ⚠️ 标签**不删** —— 删掉后「段落」显示「默认」时**没人猜得出**它是段落格式，
   「颜色」显示「自动 / 红」也容易被误认；**压低视觉重量 + 保留可读**比删掉稳。 */
.rt-select {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 127：前导视觉（图标 / 字形 `A`）取代了 Phase 120 的小号灰字标签。
   颜色沿用 `.rt-select` 的次级色；`.rt-icon` 的 14px 对其余图标已够 ——
   唯**对齐按钮的自绘 SVG** 给大一档（三条横线在 16×16 画布里，长短才看得清）。 */
.rt-icon-align {
  width: 15px;
  height: 15px;
}

/* 字号的前导字形 `A`：与 B/I/U/S 同族（`.rt-glyph` 13px），这里只把它压回控件文字的观感 */
.rt-glyph-size {
  font-size: 12px;
  font-weight: 600;
}

/* Phase 120：下拉**统一尺寸** —— 高度与 `.rt-btn` 对齐（26px，消除「高矮不一」），
   宽度给同一 `min-width`。此前「默认（无段落格式）」10 个字把那个下拉撑得特别宽；
   缩文案 + min-width 后自然收敛（内容确实更宽时仍按内容撑）。
   Phase 127：段落拆成三个控件（对齐按钮组 + 缩进 / 行距两个下拉）。
   2026-10-16：再加**缩进**控件 → 现共 **5 个 `select`**
   （标题 / 字号 / 缩进 / 首行 / 行距；颜色是自绘色板，不是 `select`）。 */
.rt-select select {
  height: 26px;
  min-width: 92px;
  padding: 0 22px 0 6px;
  border: 1px solid var(--el-border-color);
  border-radius: 3px;
  background-color: var(--el-fill-color-blank);
  color: var(--el-text-color-regular);
  font-size: 12px;
  cursor: pointer;
  /* Phase 121：去掉浏览器**原生下拉箭头**（各平台长得都不一样，也与自绘的并存成「两个箭头」），
     换成自绘的**同款**箭头（与色板触发器共用 `--rt-caret`）。 */
  appearance: none;
  -webkit-appearance: none;
  background-image: var(--rt-caret);
  background-repeat: no-repeat;
  background-position: right 6px center;
  background-size: 10px 10px;
}

/* ---- Phase 176：菜单触发器 + 弹层（标题 / 字号 / 对齐 / 行距）----
   统一形态 `[前导图标或字形] [当前值] ▾`，面板从触发器下方展开。
   ⚠️ `.rt-pop` 是**点外部关闭**的判据（见脚本里的 `onDocumentMouseDown`）——
   凡是「触发器 + 面板」的组合都必须带上它，否则点面板内部会被当成「点外面」。 */
.rt-menu {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.rt-menu-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  min-width: 76px;
  padding: 0 6px;
  border: 1px solid var(--el-border-color);
  border-radius: 3px;
  background-color: var(--el-fill-color-blank);
  color: var(--el-text-color-regular);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
}

.rt-menu-trigger:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.rt-menu-trigger:hover:not(:disabled) {
  border-color: var(--el-color-primary-light-5);
}

/* 当前值：`正文` / `标题 3` / `12pt` / `1.5 倍` —— 定宽截断，避免七档标题把工具栏推宽 */
.rt-menu-value {
  /* Phase 183：字号触发器只显示中文号（最长「自定义」三个字 ≈ 39px）——
     78px 是 Phase 182 为「小五 10.5pt」留的，现在收回到 64px，别白占横向空间 */
  max-width: 64px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rt-menu-panel {
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  z-index: 20;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 168px;
  padding: 4px;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  background-color: var(--el-bg-color-overlay);
  box-shadow: var(--el-box-shadow-light);
}

.rt-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 4px 8px;
  border: none;
  border-radius: 3px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
}

.rt-menu-item:hover,
.rt-menu-item:focus-visible {
  background-color: var(--el-fill-color-light);
  outline: none;
}

.rt-menu-item.is-active {
  color: var(--el-color-primary);
  background-color: var(--el-color-primary-light-9);
}

.rt-menu-item-label {
  flex: 1;
}

/* 当前项的对勾：蓝色 + 固定槽位（不参与撑宽，切换时其它项不会左右跳） */
.rt-check {
  flex: none;
  width: 14px;
  color: var(--el-color-primary);
  font-size: 13px;
  font-weight: 700;
  text-align: center;
}

/* 标题菜单：每项按**自己的标题样式**渲染（字号 / 字重来自 `HEADING_PREVIEW_STYLES`），
   故这里**不设** font-size —— 设了就会被内联样式之外的东西干扰，七档又长成一样。 */
.rt-heading-panel {
  min-width: 200px;
  gap: 0;
}

.rt-heading-item {
  padding: 2px 8px;
}

.rt-heading-preview {
  flex: 1;
  /* 行高跟着字号走，七档的高度差才看得出来 */
  line-height: 1.5;
}

/* 字号菜单：左 `A` 标尺 / 右中文号（Phase 183：**不再显示 pt**，故面板收窄到 ~144px） */
.rt-size-panel {
  /* 34(A) + 44(中文号) + 14(勾) + 2×8(gap) + 8(padding) + 2(border) ≈ 118，取 144 留呼吸位 */
  min-width: 144px;
  gap: 0;
  /* 17 行 × ~26px ≈ 442px —— 一屏放不下，面板自己滚，别把工具栏顶出文档流 */
  max-height: 360px;
  overflow-y: auto;
}

.rt-size-item {
  align-items: center;
}

.rt-size-preview {
  flex: none;
  width: 34px;
  /* `A` 用行盒高承载缩放 —— 只改 font-size 会把行高一起撑开、面板忽高忽矮 */
  line-height: 1;
  text-align: left;
}

/* 中文号：「小四」「自定义」两三个字 —— `flex: 1` 吃掉中间空位，勾选固定贴右 */
.rt-size-name {
  flex: 1;
  font-size: 13px;
  color: var(--el-text-color-primary);
}

/* 缩进两颗按钮：紧挨着（gap 由工具栏统一给 4px，这里不再加） */
.rt-firstline {
  display: inline-flex;
  align-items: center;
}

/* ---- Phase 121：自绘色板（替代「颜色」的原生 select） ---- */

.rt-color {
  position: relative;
  display: inline-flex;
}

/* 触发器：高度与其它控件对齐（26px）；**宽度收窄** —— Phase 176 起它只显示一个色块 + 箭头，
   再占 92px 就是白占地方（原先那么宽是为了和下拉的「当前值」文字对齐）。 */
.rt-color-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  min-width: 40px;
  padding: 0 6px;
  border: 1px solid var(--el-border-color);
  border-radius: 3px;
  background-color: var(--el-fill-color-blank);
  cursor: pointer;
}

.rt-color-trigger:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

/* 当前颜色的色块 —— 与面板里的色块同一尺寸，切换看得见落点 */
.rt-color-dot {
  width: 16px;
  height: 16px;
  border: 1px solid var(--el-border-color);
  border-radius: 2px;
}

/* 「自动」（= 清除颜色）没有 hex → 用一道红斜线表示「无颜色」，与 Word 一致 */
.rt-color-dot.is-none,
.rt-color-swatch.is-none {
  background-image: linear-gradient(
    to top right,
    transparent calc(50% - 1px),
    var(--el-color-danger) calc(50% - 1px),
    var(--el-color-danger) calc(50% + 1px),
    transparent calc(50% + 1px)
  );
}

/* 自绘箭头：与原生下拉**同一张图**、同一位置 */
.rt-caret {
  width: 10px;
  height: 10px;
  margin-left: auto;
  background-image: var(--rt-caret);
  background-repeat: no-repeat;
  background-position: center;
  background-size: 10px 10px;
}

/* 面板：自动 + 主题色 10 列 × 5 行（`RICH_COLOR_PRESETS` 共 50 档）—— 一屏铺开、
   不滚动、不折行；**行 = 深浅、列 = 基色**，同 Word「主题颜色」的读法。 */
.rt-color-panel {
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  z-index: 20;
  display: grid;
  grid-template-columns: repeat(10, 18px);
  gap: 4px;
  padding: 6px;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  background-color: var(--el-bg-color-overlay);
  box-shadow: var(--el-box-shadow-light);
}

.rt-color-swatch {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--el-border-color);
  border-radius: 2px;
  cursor: pointer;
}

/* 当前档位：描边高亮（`outline` 不占布局，色块尺寸不会被顶动） */
.rt-color-swatch.is-active {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}

/* 「自动」**独占一行**（`grid-column` 全跨）—— 否则它会顶偏后面 50 档的列对齐：
   一行里第一个色块跟下一行的基色错开一格，网格就读不出来了。 */
.rt-color-swatch.is-none {
  grid-column: 1 / -1;
}

/* 编辑区：ProseMirror 由 Tiptap 创建，拿不到 scoped 属性 —— 必须用 :deep */
.rich-text-body {
  overflow-y: auto;
}

/* Phase 121：编辑区四周留白 —— 上下给足（此前 8px，首行文字紧贴工具栏、末行紧贴边框 / 滚动条），
   左右保持克制（正文行长不宜过宽）。 */
.rich-text-editor.is-wysiwyg :deep(.tiptap) {
  min-height: 100%;
  padding: 24px 20px;
  outline: none;
}

.rich-text-editor.is-preview :deep(.tiptap) {
  outline: none;
}

/* 自动折行：汉字 / 数字连续输入都按编辑区宽度换行，不额外插空格或换行。 */
.rich-text-editor :deep(.tiptap) {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-all;
}

/* 占位文案（Placeholder 扩展打的是 is-editor-empty + data-placeholder） */
.rich-text-editor :deep(.tiptap p.is-editor-empty:first-child::before) {
  content: attr(data-placeholder);
  color: var(--el-text-color-placeholder);
  float: left;
  height: 0;
  pointer-events: none;
}

/* 只读态给个素净的底：表格 / 引用 / 代码块不依赖编辑器皮肤 */
.rich-text-editor :deep(.tiptap table) {
  border-collapse: collapse;
}

.rich-text-editor :deep(.tiptap th),
.rich-text-editor :deep(.tiptap td) {
  border: 1px solid var(--el-border-color);
  padding: 4px 8px;
}

.rich-text-editor :deep(.tiptap blockquote) {
  margin: 0 0 0 8px;
  padding-left: 8px;
  border-left: 3px solid var(--el-border-color);
  color: var(--el-text-color-secondary);
}

.rich-text-editor :deep(.tiptap pre) {
  background-color: var(--el-fill-color-light);
  border-radius: 4px;
  padding: 8px 12px;
  overflow-x: auto;
}

.rich-text-editor :deep(.tiptap code) {
  background-color: var(--el-fill-color-light);
  border-radius: 3px;
  padding: 1px 4px;
}
</style>
