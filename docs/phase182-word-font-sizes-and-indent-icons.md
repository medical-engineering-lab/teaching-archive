# Phase 182 富文本工具栏：Word 标准中文字号 16 档 + 缩进按钮图标化

> 状态：**已实施（本轮未部署）**（2026-10-22）
> 范围：**只动工具栏显示层** —— ① 字号菜单由 8 档改为 Word 标准中文字号 **16 档**（初号 42pt → 八号 5pt），面板改成「`A` 标尺 / 中文号 / pt」三段；② 两颗缩进按钮由「文字 + ‹›」改为**纯 inline SVG**，用户文案由「首行缩进」统一为「缩进」。
> 明确不做：**不改后端、不改 PDF 渲染、不改存储格式、不改内部标识**（`text-indent` / `firstLineIndent` / `firstLine-N` / `BLOCK_FIRST_LINE_INDENT_TOKENS` 全部照旧）。

---

## 0. 为什么改（两个真实痛点）

| 现状 | 问题 |
|---|---|
| 字号只有 8 档（9 / 10.5 / 12 / 14 / 16 / 18 / 22 / 26pt），且面板右列只写 `12pt` | 老师改字号是按 Word 的**中文号**想事的（「改成小四」「标题用二号」），面对一串 pt 值要现场换算；而 Word / WPS 的字号框有 **16 档**，缺的「初号 / 小初 / 小一 / 小三 / 六号 / 小六 / 七号 / 八号」正好是公文与大标题最常用的几档 |
| 缩进是「首 + ‹/›」两颗文字按钮 | ①「首行缩进」四个字把**只推第一行**的语义讲得太细，与旁边「对齐」「行距」两个图标控件的密度不统一；② 两颗按钮各占「一个汉字 + 一个箭头」的宽度，工具栏这一段明显比别处挤 |

---

## 1. 字号：8 档 → Word 标准 16 档

### 1.1 字号表（唯一真源 `SIZE_PRESETS`）

按 Word / WPS 字号框的**降序**排（初号在最上、八号在最下）：

| # | 中文号 | token | `A` 标尺 |
|---|---|---|---|
| 1 | 初号 | `42pt` | 27px |
| 2 | 小初 | `36pt` | 24px |
| 3 | 一号 | `26pt` | 21px |
| 4 | 小一 | `24pt` | 20px |
| 5 | 二号 | `22pt` | 20px |
| 6 | 小二 | `18pt` | 18px |
| 7 | 三号 | `16pt` | 17px |
| 8 | 小三 | `15pt` | 17px |
| 9 | 四号 | `14pt` | 17px |
| 10 | 小四 | `12pt` | 16px |
| 11 | 五号 | `10.5pt` | 15px |
| 12 | 小五 | `9pt` | 14px |
| 13 | 六号 | `7.5pt` | 13px |
| 14 | 小六 | `6.5pt` | 12px |
| 15 | 七号 | `5.5pt` | 11px |
| 16 | 八号 | `5pt` | 11px |

外加面板第一行「默认」（清除字号，不写 pt）。

**三个字段各司其职，不许互相派生**：

- `id = size-<pt>` —— `sizePtOf()` 从 **id** 派生 pt（`size-10.5` → `10.5`），不另抄一份数字表；
- `name` —— 中文号，面板左列与触发器显示它；
- `value` —— 纯 token（`12pt`），**这才是给后端的形态**。

### 1.2 `A` 的像素：等比 → **分段线性锚点**

旧写法 `Math.round(pt × 1.15)` 夹在 11–30px。8 档（9–26pt，2.9 倍）勉强可用，16 档变成 **5–42pt（8.4 倍）** 后立刻破：

- 等比会把八号压到 `6px`（看不清）、把初号顶到 `48px`（一行都放不下）。

改为**分段线性插值**，锚点即方案给的观感要求：

```text
5pt → 11px    12pt → 16px    26pt → 21px    36pt → 24px    42pt → 27px
```

两端夹住，中间线性。低档拉得开（能分辨小五 / 六号 / 七号），高档只做**趋势**提示（初号与小初差 3px 就够）。

### 1.3 面板与触发器

- **面板**：每项四段 —— `A` 标尺 / **中文号**（定宽 44px，都是两字，竖向对齐）/ pt 副标注（灰、等宽数字、右对齐）/ 勾选。
  17 行必然超一屏 → `max-height: 360px` + `overflow-y: auto`，键盘 ↑↓ 走到下半段时 `scrollIntoView({ block: 'nearest' })` 把焦点项滚进视口（jsdom 没实现该方法，故先判存在再调）。
- **触发器**：显示 `小四 12pt`（中文号打头 + pt 作准数）；`title` / 定位契约仍是 `"字号"`，`max-width` 64 → 78px（最长「小五 10.5pt」不能被截断）。
- **无障碍**：每项 `aria-label` 也走合并标签；`title` 变成 `字号：小四（12pt）`（中文号在前）。

纯函数新增：`sizeNameOf` / `sizeNameLabel`（左列）/ `sizeValueLabel`（右列）；`sizeMenuLabel` 改成**合并标签**，形参收窄为 `Pick<RichToolbarItem, 'id'>`（它只读 id，测试不必为假档位伪造 `run` / `can`）。

### 1.4 16 档之外的存量字号

后端认**任意** `pt` / `px`，存量内容里手写过 `13pt` 之类。这类档位：

- `sizeNameLabel` → `自定义`（13pt 在 Word 里**没有**对应中文号，不硬编）；
- `sizeValueLabel` / `sizeMenuLabel` → 纯 `13pt`。

---

## 2. 缩进：文字按钮 → 纯图标 + 文案统一

### 2.1 图标几何（`INDENT_SVG_LINES` / `INDENT_ARROW_POINTS`）

画布 `16×16`，与对齐图标的 `ALIGN_SVG_LINES` 同一族：

```text
三条正文线：x 6.5 → 14，y = 4 / 8 / 12
减少缩进：polyline 4.5,5.5 → 2,8 → 4.5,10.5   （箭头朝左：把文字往页边拉出去）
增加缩进：polyline 2,5.5 → 4.5,8 → 2,10.5     （箭头朝右：往版心推）
```

两颗粒按钮 `title` / `aria-label` = 「减少缩进」/「增加缩进」，外层 `<span class="rt-firstline" role="group" aria-label="缩进">`。
删掉 `rt-glyph-firstline`（「首」）与 `rt-step`（`‹`/`›`）两段样式。

### 2.2 文案口径

| 位置 | 改前 | 改后 |
|---|---|---|
| 两颗按钮 `title` / `aria-label` | 减少 / 增加**首行缩进** | 减少 / 增加**缩进** |
| 组名（`RICH_TOOLBAR_PARAGRAPH` 的 `label`） | 首行 | 缩进 |
| 工具项 `title`（下拉时代遗留） | 取消首行缩进 / 首行缩进 N 字符 | **取消缩进** / **缩进 N 字符（token）** |
| 系统使用说明（老师看的） | 首行缩进增加 / 减少 | 缩进增加 / 减少 |

**内部标识一个都没改**：`firstLineIndent` 属性、`firstLine-0/1/2` 的 id、`BLOCK_FIRST_LINE_INDENT_TOKENS`、`FIRST_LINE_INDENT_MAX`、`stepFirstLineIndent()`、`firstLineIndentLevel()`；产出仍是 `text-indent: 12pt / 24pt`。改标识会动到**存量档案的解析**，属于不该动的层。

> 仓库里仍会出现「首行缩进」字样的地方，是**协议层注释**（`tiptapRichText.ts` 的 `text-indent` 说明、语料条目的 `name`）与**反向断言**（`expect(text).not.toContain('首行缩进')`）—— 它们描述的是底层能力，不是用户文案。

---

## 3. 落地清单

| 文件 | 改动 |
|---|---|
| `frontend/src/utils/tiptapToolbar.ts` | `SIZE_PRESETS` 16 档（含 `name`）；`RICH_TOOLBAR_SIZES` 的 `label` / `title` 改为「中文号（pt）」；新增 `sizeNameOf` / `sizeNameLabel` / `sizeValueLabel` / `SIZE_PREVIEW_ANCHORS`；`sizePreviewPx` 改分段插值；`sizeMenuLabel` 合并标签 + 收窄形参；`RICH_TOOLBAR_PARAGRAPH_FIRST_LINE` 文案去「首行」；组名 `首行` → `缩进` |
| `frontend/src/components/RichTextEditor.vue` | 字号面板改四段式（`rt-size-name` / `rt-size-value`），面板宽度与滚动；触发器 `max-width` 78px；缩进按钮改 inline SVG（`rt-icon-indent`）；新增 `INDENT_SVG_LINES` / `INDENT_ARROW_POINTS` / `revealMenuItem()`；删 `.rt-glyph-firstline` / `.rt-step` |
| `frontend/src/components/RichTextEditor.spec.ts` | 字号 8 → 16 档、面板双列断言、极值端 token（42 / 5 / 7.5pt）；缩进按钮定位文字全部改「缩进」；**新增**一例：纯图标 + 左右箭头相反 + `role="group"` / `aria-label="缩进"` |
| `frontend/src/phase176RichTextPdf.spec.ts` | 触发器显示中文号 + pt；面板 17 项、双列逐档对应、`A` 单调不增且夹在 11–27px；`title` 锚点改 `字号：四号（14pt）`；观感真源断言补「16 档之外 → 自定义」 |
| `docs/phase176-rich-text-and-pdf.md` | §4.1 形态图与表格、§4.3 观感真源、§4.4 缩进段、§4.6 测试改写表：补 Phase 182 说明 |
| `docs/当前口径.md` | 「颜色 / 字号」体验档位数（10 / 8 → 50 / 16）、§5 入口形态加 Phase 182 的图标与文案口径 |
| `docs/TAMS-系统使用说明.md` | 「首行缩进增加 / 减少」→「缩进增加 / 减少」 |

### 3.1 与原始方案的偏差

| # | 方案描述 | 实际做法 | 原因 |
|---|---|---|---|
| 1 | 面板「A 预览 / 中文号 / pt / 勾选」 | 一致 | — |
| 2 | `sizePreviewPx` 目标 5→11、12→16、26→21、36→24、42→27 | 一致（分段线性插值） | — |
| 3 | 菜单宽 180–200px、最大高 340–380px | `min-width: 186px`、`max-height: 360px` | 实测四段宽度合计约 166px，取 186 留呼吸位 |
| 4 | 触发器显示「中文字号 + pt」 | 一致（`小四 12pt`），`max-width` 64 → 78px | 原 64px 会把「小五 10.5pt」截断 |
| 5 | 只改显示层 | 一致 | 后端 / PDF / 存储零改动 |
| 6 | 拆两笔提交 | 两笔 `feat(editor)` + 一笔 `docs:` | 沿用 Phase 181 的「代码与文档分开」惯例（`0b20e6d` / `b5085a8`） |

---

## 4. 门禁实值（2026-10-22）

| 门禁 | 结果 |
|---|---|
| `vue-tsc --build --force` | **0 error** |
| `eslint`（4 个改动文件） | **0 problem** |
| `vitest run`（全量 119 文件） | **1405 passed / 3 failed** |
| `vitest run`（本轮两个 spec） | **73 passed**（RichTextEditor 52 + phase176 21） |
| `vite build` | **✓ 28.89s**，`RichTextEditor` chunk 534.93 kB（改前 534.9 kB 量级，无膨胀） |

三条红的性质（**均非本轮引入**）：

1. `phase153ListPagingAndStatus.spec.ts` —— 断言 `MaintenanceConfigPanel.vue` 源码里含 `statusFilter`，该字段在 `095857e`（Phase 172 四态收敛）已删除。**既有基线红**，单独复跑仍红。
2. `phase151MaintenanceCardLayout.spec.ts` —— 同类源码断言，本轮全量跑时**通过**、历史上有红，属抖动。
3. `ProjectConfigPanel.spec.ts` 一例 `Test timed out in 5000ms` —— 并行负载下的超时抖动：**单独复跑 654ms 通过**，且本轮未触碰该组件。

---

## 5. 提交

```text
feat(editor): 字号菜单改为 Word 标准中文字号
feat(editor): 缩进按钮改为图标并统一用户文案
docs: Phase 182 方案与实施记录（字号 16 档 / 缩进图标化）
```

**本轮未部署**。
