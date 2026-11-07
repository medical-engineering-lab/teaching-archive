# Phase 176 · 富文本编辑器与 PDF 渲染完整整改

> 状态：**方案定稿 / 实施中（2026-10-21，未部署）** —— 本文只记录**方案与落点**，
> 逐批实施后在 §9 回填门禁实值；未回填前**不得**把本阶段当已验收。
> 触发：用户实测「PDF 正文直接印出 `<h1>` / `<p>` / `<span style=…>`」「中文与数字被强制分排」
> 「表 1 标题单独占一页」「标题 / 字号两个原生下拉看不出样式差别」「工具栏一行塞太多东西」。
> 口径：本文件 = 本阶段的**唯一真源**；段落排版的存储口径随之更新到
> [`当前口径.md`](当前口径.md) §5.5。

---

## 0. 现状核实（动手前实测，推翻/修正了方案里的 3 处前提）

| # | 方案的说法 | 实测结论 | 处置 |
|---|---|---|---|
| 1 | 根因在 `_fill_placeholder_paragraph()` 收到 `rich=True` 却当纯文本写 | **成立**。`form_pdf_service.py::_fill_placeholder_paragraph` 形参 `rich` **在函数体里一次都没被读**，`text_value` 直接 `split("\n")` 后逐行 `add_run` | 按方案改（§2） |
| 2 | 「覆盖 v2 占位符路径**和**原有坐标路径」 | 坐标路径**本来就是对的**：`_write_cell_text()` / `_append_cell_text()` 都判 `rich` 并走 `_add_markdown()`。**只有占位符路径漏了** | 只改占位符路径，不重写坐标路径 |
| 3 | 缓存前缀 `v3 → v4` | 实际当前前缀是 **`v2`**（Phase 174 升的，`tams:pdfrender:v2:`） | 升到 **`v3`**（不是 v4），理由见 §7 |
| 4 | 新增 `form_template_layout.py` + `verify_pdf_layouts.py` | 两者**都不存在** | 新建 |
| 5 | 「大固定行高超过默认页面可用高度」 | **实测到具体数字**：源 docx 是 **A4**（纵向 8.27×11.69 / 横向 11.69×8.27，页边距 0.98/0.91），纵向可用高度 **9.88in**；源表里有 **25 行**写死 `w:trHeight`（7.38–9.12in），落在 **24 张表**上 —— 恰好等于方案给的高风险表清单（1/13/16/22/23/24/25/26/27/28/29/30/31/33/36/38/42/43/44/46/51/55/77/84）。v2 模板用 `Document()` → 默认 **Letter 8.5×11 + 1in 页边距 = 可用 9in**，9.0–9.12in 的行 + 标题/落款必然溢出 | 复制源 section 页面设置 + 收紧超高行高（§5） |
| 6 | 富文本软换行被 `pre-wrap` 显示成实际换行 | 成立（ProseMirror 默认 `white-space: pre-wrap`）；Tiptap 的 Markdown 解析会把段内软换行留在**文本节点的 `\n`** 里 | 归一软换行（§3） |

> **影响面收窄的好消息**：带 `{{field:key}}` 占位符的 v2 模板只有 **5 张表**（`V2_FORM_NOS = 1/23/24/26/28`），
> 所以 P0 的「HTML 源码泄漏」**只可能**发生在这 5 张表上；其余表的坐标路径一直是对的。

---

## 1. 逐项落点表

| 批次 | 内容 | 落点 |
|---|---|---|
| 1 | P0 修复占位符富文本渲染 | `backend/app/services/form_pdf_service.py`（`_fill_placeholder_paragraph` + 新增 `_BlockSinkAfter`） |
| 2 | HTML 源码泄漏回归测试 | `backend/tests/test_phase176_rich_pdf.py` |
| 3 | 统一软换行 / 硬换行 / 段落语义 | `frontend/src/utils/tiptapRichText.ts`（`normalizeSoftLineBreaks` + `SoftBreakNormalizer`） |
| 4 | **标题菜单**（自绘弹出菜单，替换原生 `select`） | `frontend/src/utils/tiptapToolbar.ts`（新增 `headingLevelOf`）、`frontend/src/components/RichTextEditor.vue`（§4.4） |
| 5 | **字号菜单**（自绘 `A` 预览面板，替换原生 `select`） | `frontend/src/utils/tiptapToolbar.ts`（新增 `SIZE_PRESETS` 导出 / `sizePtOf`）、`RichTextEditor.vue`（§4.5） |
| 6 | 段落工具栏：删整段缩进、首行改两按钮、对齐/行距改图标下拉 | `tiptapToolbar.ts`、`RichTextEditor.vue`、`RichTextEditor.spec.ts`（§4.1–4.3、§4.6） |
| 7 | 模板 section 与页面布局 | `backend/app/services/form_template_layout.py`（新）、`build_form_template_v2.py`、`build_form_templates.py`、`normalize_form_templates.py` |
| 8 | 高风险表模板重建 + 实际 PDF 验收 | `normalize_form_templates.py --write`（构建机）、`backend/scripts/verify_pdf_layouts.py`（新） |
| 9 | 升级缓存前缀 | `backend/app/services/pdf_render_cache.py` |

> 批次 1–2（后端）与 3–6（前端）互不依赖，可并行；7–8 必须在 1 之后（否则验收脚本量到的是旧版面）；
> 9 **必须最后**（提前升会让半成品版面被当成新版本缓存下来，用户看到的还是坏的、还查不出原因）。


---

## 2. P0：PDF 不再印出 HTML 源码

### 2.1 实现

`_fill_placeholder_paragraph(paragraph, text_value, *, rich)`：

| `rich` | 行为 |
|---|---|
| `False` | **逐字保留**改造前行为（按 `\n` 拆行、`_insert_paragraph_after` 续段）—— 历史纯文本零变化 |
| `True` | **块级渲染**：`{{field:key}}` 所在的段落只保留前缀（如「记录人：」），正文交给 `_add_markdown()`，按**紧接在该段之后**的顺序落块 |

新增 `_BlockSinkAfter(container, anchor_paragraph)`：一个「只在锚点之后追加」的**块容器**
（`add_paragraph()` / `add_table()`），使 `_add_markdown()` 可以为**任何**容器复用（Document / 单元格 /
页眉），且**不必**在渲染后再搬元素 —— 顺序天然正确。

三条硬约束：

1. **保留占位符前后的固定文字** —— 前缀留在原段落；后缀接到**最后一个新块**的末尾（不新起一段，
   否则「等共＿人」这类半句话会被拆成两行）。
2. **不留占位符** —— 原段落被重写成前缀，`{{field:key}}` 字面量必然消失；前缀为空时整段删除
   （否则正文前多一个空行）。
3. **不产生字面量标签** —— 全部走既有的 `_add_markdown()` 白名单（`<h1>` / `<p style>` / `<span style>`
   都是**被解析**的形态，不会被当文本写进 run）。

### 2.2 为什么不用「先清单元格再追加」

`_write_cell_text()` 的做法是 `cell.text = ""` + `_add_markdown(cell, …)`（正文落在格尾）。
占位符路径不能这么做：占位段落可能在格子的**中间**（表 26 的「记 录：」下方就是正文区，
再下面是「记录人：」），清格会把记录人/日期一起清掉。故必须**定位到段落**再插块。

### 2.3 回归测试（`test_phase176_rich_pdf.py`）

用用户截图里的真实内容：

```html
<h1 style="text-align:center">今天发展根本没有这种事，是吗</h1>
<p style="text-indent:24pt"><span style="font-size:22pt">很神奇...111111...</span></p>
```

断言 DOCX（解包后的 `word/document.xml` 原文）：

- **不含** `<h1` / `<p style=` / `<span style=` / `{{field:`；
- 标题文字在、居中（`w:jc="center"`）、字号 16pt（`w:sz="32"`）；
- 正文段有 `w:ind w:firstLine="480"`（24pt × 20 twips）、run 字号 22pt（`w:sz="44"`）；
- 全部 run 的 `w:rFonts` 仍是宋体四件套（Phase 174 的 `_save_docx_with_simsun` 兜底）；
- 前缀用例：`记录人：{{field:recorder}}` + 富文本 → 前缀仍在、正文在其后、后缀接在末块。

---

## 3. 换行语义（前端）

### 3.1 规则（唯一口径）

| 输入 | 结果 |
|---|---|
| Enter | **新段落** |
| Shift + Enter | **段内硬换行**（`hardBreak` 节点） |
| 单个软换行（文本节点里的 `\n`） | **空格** —— 不是视觉换行 |
| 空行（两个 `\n`） | **新段落** |

### 3.2 实现

- `tiptapRichText.ts` 新增**纯函数** `normalizeSoftLineBreaks(json)`：递归遍历节点树，
  **跳过 `codeBlock` 子树**（代码块里的换行是内容），把文本节点里的 `\n` 换成空格；
  没有任何 `\n` 时**原样返回同一个对象**（引用相等，调用方可零成本判断）。
- 同一个文件新增 `SoftBreakNormalizer` 扩展（ProseMirror `appendTransaction`）：
  只在**文档真的变了**时扫一遍文本节点，命中就补一个事务改掉。
  这样**加载 / 粘贴 / 输入**三条路径都归一 —— 光在出口归一，屏幕上仍然是「被强制分排」。
- 出口 `normalizeEditorMarkdown()` 也过一遍（`collapseRedundantEmptyParagraphs` 之后、`serialize` 之前），
  保证**落库值**不含文本节点换行（双保险，防插件被摘掉后静默退化）。
- **不动** `white-space: pre-wrap` —— 改它会把硬换行与代码块的显示一起搞坏（方案 §四.5 已写明）。

### 3.3 测试

`frontend/src/phase176RichTextPdf.spec.ts`：`中文\n111` 同段、`中文\n\n111` 两段、Shift+Enter
（`<br>` / `hardBreak`）保留、代码块内换行保留、幂等（归一后再归一不变）。

---

## 4. 工具栏改造

### 4.1 改后的形态（顺序即从左到右）

```
B I U S | 链接 表格 | [标题菜单] | [A 字号] | 减少缩进 增加缩进 | [对齐 ▾] [行距 ▾] | 列表/引用/代码块/分隔线 | 清格式 | 撤销 重做
```

前四段 = 方案 §七 指定的顺序；**最后一段是既有能力的保留位**（见 §8.1 偏差 5）。

> **Phase 182 的两处显示层改动**（命令 / 存储 / PDF **一字未动**）：
> ① 字号面板由 8 档改为 **Word 标准中文字号 16 档**（初号 42pt → 八号 5pt），面板改成
> 「`A` 标尺 / 中文号 / pt」三段；② 两颗缩进按钮改成**纯图标**（左/右箭头 + 三条正文线），
> 用户文案统一为「缩进」。见 [phase182-word-font-sizes-and-indent-icons.md](./phase182-word-font-sizes-and-indent-icons.md)。

| 控件 | 载体 | 值域 / 行为 |
|---|---|---|
| 标题 | **自绘弹出菜单** | 正文 / 标题 1–6（`RICH_TOOLBAR_HEADINGS` 原 7 项，id 一字未改） |
| 字号 | **自绘弹出面板** | 默认 + **Word 16 档中文字号**（初号 42 → 八号 5pt；Phase 176 时为 8 档 9–26pt，Phase 182 扩表） |
| 减少缩进 | 图标按钮 | `2 字符 → 1 字符 → 不缩进`；当前为 0 时**置灰** |
| 增加缩进 | 图标按钮 | `不缩进 → 1 字符 → 2 字符`；当前为 2 字符时**置灰** |
| 对齐 | **图标下拉** | 左对齐 / 居中 / 右对齐（`BLOCK_ALIGNMENTS`） |
| 行距 | **图标下拉** | 单倍 / 1.5 倍 / 2 倍（`BLOCK_LINE_HEIGHT_TOKENS`） |

**「整段缩进」（`margin-left`）的用户端入口删除** —— `RICH_TOOLBAR_PARAGRAPH_INDENT` 整组下线
（不再有按钮、下拉、面板项）。

**底层解析与渲染一律保留**：`indentToken()` / `HtmlParagraph` 的 `indent` 属性 / 后端
`_BLOCK_INDENT_PT` 都在，历史内容里的 `margin-left:36pt` 照样能读回、照样进 PDF。
只是**新内容不再产出** `margin-left`（没有入口了）。

### 4.2 标题菜单（方案 §四）

**替换对象**：`<label class="rt-select"><IconHeading/><select title="标题">…</select></label>`。

原生 `select` 的根本问题：`<option>` 里**放不了样式** —— 七档标题在下拉里长得完全一样，
用户只能读「H1 / H2」猜。这正是方案要「弹出菜单显示真实标题样式」的原因。

| 项 | 实现 |
|---|---|
| 触发器 | `button.rt-menu-trigger`，内容 = `IconHeading` + **当前档位文字** + `▾`；`title="标题"`（**契约**，仍是这个名字，只是载体从 `select` 变成 `button`） |
| 面板 | `div.rt-menu-panel[role="menu"]`，7 个 `button[role="menuitemradio"]` |
| 预览 | 每项文本按**自己的标题样式**渲染（字号 / 字重见下），**不是**统一字号 |
| 当前项 | 右侧 `✓`（`--el-color-primary` 蓝）+ `aria-checked="true"` |
| 宽度 | `min-width: 200px`，左对齐触发器 |
| 键盘 | `↓/↑` 在项间移动焦点；`Enter` / `Space` 应用并关闭；`Esc` 关闭并把焦点还给触发器；`Tab` 关闭 |
| 打开时的焦点 | 落在**当前档位**那一项上（没有则第一项） |
| 「显示更多样式」 | **不做**（方案明确要求；做了就是第二个入口，样式还得再定义一套） |

**预览字号（`HEADING_PREVIEW_STYLES`）**：正文 `13px/400`、H1 `22px/700`、H2 `19px/700`、
H3 `16px/700`、H4 `14px/600`、H5 `13px/600`、H6 `12px/600`。
只影响**菜单里的观感**，与落库的 Markdown（`## `）和 PDF 的标题字号**无关** ——
PDF 侧走 `_HEADING_SIZES`（16/14/13pt…），两套不要互相引用。

### 4.3 字号菜单（方案 §五）

**替换对象**：`<label class="rt-select"><span class="rt-glyph-size">A</span><select title="字号">…</select></label>`。

| 项 | 实现 |
|---|---|
| 触发器 | `button.rt-menu-trigger`：`A` 字形 + 当前档位文字 + `▾`；`title="字号"`（契约不变） |
| 面板 | `div.rt-menu-panel`，9 项（默认 + 8 档） |
| 预览 | 每项左侧一个 `A`，**字号按该档等比放大**：`px = clamp(pt × 1.15, 11, 30)` —— 9pt→11px、12pt→14px、26pt→30px；**上限 30px**（方案要求 28–32px） |
| 右侧标注 | 该档的 pt 值（`9pt` / `10.5pt` / …；「默认」项显示「默认」） |
| 当前项 | 高亮 + `✓`（与标题菜单同款） |
| 键盘 | 与标题菜单**同一套**（`↓/↑`、`Enter`、`Esc`） |

**值域一个字面量没动**：仍是 `SIZE_PRESETS` 的 8 档 + `size-default`，token 仍是 `9pt`…`26pt`。
`sizePtOf(id)` 从 **id** 派生 pt（`size-10.5` → `10.5`），**不新抄一份数字表** ——
再加档只改 `SIZE_PRESETS` 一处，面板自动跟上（`sizePtOf` 认不出 pt 时按 12px 兜底）。

> **Phase 182**：字号表换成 Word 16 档中文字号（`SIZE_PRESETS` 增加 `name` 字段），
> 面板改成「`A` 标尺 / 中文号（`sizeNameLabel`）/ pt（`sizeValueLabel`）」三段；
> `A` 的像素由等比（`pt × 1.15`，夹 11–30px）改为**分段锚点**（5→11 / 12→16 / 26→21 /
> 36→24 / 42→27px）—— 16 档跨度 8.4 倍，等比会把八号压到 5px、把初号顶到 48px。

### 4.4 段落四控件（方案 §六）

- **缩进两按钮**（Phase 182 起为纯图标）：不再是一个 3 档下拉，而是**步进**——`stepFirstLineIndent(editor, ±1)`。
  档位读 `firstLineIndentLevel(editor)`（0/1/2），按钮 `disabled` 判据是
  `canApplyBlockStyle() && 档位未到边界`。**为什么是步进而不是下拉**：缩进是「多按一下多缩一格」
  的调格式动作，Word 的「增加/减少缩进」就是两颗按钮；下拉要先展开、再找档位，慢一倍。
- **对齐 / 行距改图标下拉**：`RICH_TOOLBAR_PARAGRAPH_ALIGN` / `..._LINE_HEIGHT` 的
  **id / 文案 / 命令 / title 一字未改**，只是载体从三颗常驻按钮 + 一个 `select`
  收成「图标按钮 + 弹层」。省出来的横向空间正好放标题 / 字号两个菜单。
- 对齐的面板项**带着自己方向的 SVG**（`ALIGN_SVG_LINES` / `alignLineX` 原样复用）——
  纯文字「左对齐 / 居中 / 右对齐」在中文里反而不如三条横线快。

### 4.5 保留的东西（防止顺手改坏）

- `BLOCK_ALIGNMENTS` / `BLOCK_INDENT_TOKENS` / `BLOCK_LINE_HEIGHT_TOKENS` /
  `BLOCK_FIRST_LINE_INDENT_TOKENS` **四个值域常量一个字面量都没动**（后端三张表逐字对应）。
- `currentBlockType()` / `canApplyBlockStyle()` 仍是唯一落点判据（标题也能挂段落属性）。
- `RICH_TOOLBAR_FORBIDDEN_IDS` 不动（`justify` 永久禁）。
- **所有 `title` 文字不改** —— 它们是测试的定位契约，换载体不等于换契约。

### 4.6 测试改写（`RichTextEditor.spec.ts`）

「段落四维」那几块要跟着换选择器：

| 原断言 | 改成 |
|---|---|
| `select[title="标题"]` 有 7 个 option | `button[title="标题"]` + 面板 7 项、当前项带 `✓` |
| `select[title="字号"]` | `button[title="字号"]` + 面板项（Phase 182 起 17 项 = 默认 + 16 档）、预览 `A` 随档位递减 |
| `select[title="首行缩进"]` | `button[title="减少缩进"]` / `button[title="增加缩进"]`（Phase 182 改图标），边界置灰 |
| `select[title="段落对齐"]` | `button[title="段落对齐"]` + 面板 3 项 |
| `select[title="段落行距"]` | `button[title="段落行距"]` + 面板 3 项 |
| `select[title="段落缩进"]` **存在** | **不存在**（反向断言：整段缩进入口已下线） |

**保留的反向断言**（Phase 114-C / 127 的老防线，一条都不删）：无 `<optgroup>`、
无 `activeParagraphId`、`textAlign` 只许三档、无「显示更多样式」。

### 4.7 Phase 183 修订（字号只显示中文号 / 缩进取消两档上限）

两处对上文的**增量修订**（细节见 `phase183-editor-font-label-and-continuous-indent.md`）：

1. **字号**：面板项、触发器、`title` / `aria-label` 一律**只写中文号**（`小四`），
   不再出现 `pt`；不在 16 档里的存量值（如 `13pt`）显示「自定义」（哨兵 `SIZE_CUSTOM_ID`），
   不再回落成「默认」。面板去掉了右列 `.rt-size-value`，宽度 `186px → 144px`。
2. **首行缩进**：`BLOCK_FIRST_LINE_INDENT_TOKENS`（`['12pt','24pt']` 两档枚举）**已删除**，
   改为单步规则 —— `BLOCK_FIRST_LINE_INDENT_STEP_PT = 12`、`MAX_FIRST_LINE_INDENT_PT = 396`、
   `FIRST_LINE_INDENT_MAX_LEVEL = 33`（派生）；工具栏 `firstLine-0 … firstLine-33` 共 **34 项**，
   按 `level × 12pt` 产出 `text-indent`。后端 `form_pdf_service._BLOCK_FIRST_LINE_PT` 同步改为
   `_first_line_indent_pt()` 单步解析（`> 0`、`≤ 396`、12 的整数倍），**3 档以后不再静默丢进 PDF**。

> 注意：`BLOCK_ALIGNMENTS` / `BLOCK_INDENT_TOKENS` / `BLOCK_LINE_HEIGHT_TOKENS` 三个常量
> **仍然一个字面量都没动**；只有首行缩进从枚举改成了规则。


---

## 5. PDF 页面布局

### 5.1 `form_template_layout.py`（新，纯函数）

| 函数 | 作用 |
|---|---|
| `table_section_indexes(doc)` | body 顺序扫描：遇到 `w:p/w:pPr/w:sectPr` 就进入下一节 → 每个 body 级表格所属的 section 下标 |
| `apply_section_setup(target, source, section_index)` | 把源 section 的 **page_width / page_height / orientation / 四个页边距 / header·footer 距离 / gutter** 复制到目标文档（目标只有一个 section）。**先设 orientation 再设宽高** —— `orientation` setter 会交换宽高，顺序反了横版会被换回竖版尺寸 |
| `available_height(section)` | `page_height - top_margin - bottom_margin` |
| `_fixed_row_heights(table)` | 读表格里所有写死行高，返回 `(w:trHeight 元素, 英寸)`；clamp 与审计共用，避免两份读法漂移 |
| `clamp_table_row_heights(table, *, section, reserve)` | 写死行高超过「可用高度 − 预留」的行 → 压到安全值并把 `w:hRule` 改成 **`atLeast`**（内容多时自然长高、自然分页） |
| `oversized_fixed_rows(table, *, section, reserve)` | clamp 之后仍超高的行高清单（审计用，**应为空**） |
| `prepare_template_layout(out, src, positions)` | 上面几件一起做，返回 `LayoutReport`（section 下标、收紧了几行、安全行高、是否跨节） |

**预留高度 `reserve`** = 1.2in（标题一行 + 落款一行 + 余量）。A4 纵向 9.88in → 安全行高 **8.68in**：
9.0–9.12in 的行被压到 8.68in，标题 / 内容 / 落款一定能同页；内容超长时该行按 `atLeast` 长高，
**从该行之后自然分页**（不会出现「标题孤页」）。

> **⚠️ 本节口径已被 `phase177-table-layout.md` 取代**（2026-10-22）。
> 177 实测发现两件事，改了这里的两个前提：
> 1. `reserve` 应为 **0.75in**（不是 1.2in）—— 源表行高 9.0–9.12in 正好是 `9.883 − 0.75`，
>    本源文件就按「标题占 0.75in」设计；取 1.2in 会把 44/77 张表误判成超预算，白白压行高。
>    改后这 25 行里**只有表 38 / 77 真的被压**，其余保持源值。
> 2. 「单行 > 安全高度」判据抓不到**多张物理表格叠加**（表 38 合计 17.93in、表 77 合计 11.24in，
>    每行都不超标却必然翻页）。177 改成 `TABLE_LAYOUTS` 逐表清单 + 总预算。
>
> `clamp_table_row_heights` 保留为**无清单表的兜底**，`prepare_template_layout` 增加 `form_no` 参数。

实测源 docx（`教学档案纵表格式(85).docx`）：**17 个 section**，A4 纵向（8.269×11.694，可用 **9.883in**）
与 A4 横向（11.694×8.269，可用 **6.299in**）交替；**82 张 body 级表格**；写死行高 >3in 的 **25 行**，
**全部落在纵向节**（7.38–9.12in）。横向节没有超高行 → 收紧只影响这 25 行，不会把版式压扁。

### 5.2 两个构建器共用

- `build_form_template_v2.py::build_template_v2_docx()`：贴完表格 → `prepare_template_layout(out, src, positions)`
  → 再 `normalize_document_fonts` → 保存；
- `build_form_templates.py::build_template_docx()`（v1）：同样处理 —— **v1 模板才是大多数表的生效模板**
  （Phase 174 之后生效版本指向 `form-templates/{表号}/simsun/template.docx`，非 v2 表由 v1 构建器产出），
  只改 v2 等于只修了 5 张表。
- `normalize_form_templates.py`：新增 `audit_template_layout()`，在既有的字体审计之外
  **再断言**「页尺寸/边距 = 源 section」「没有超高固定行高」；不合格直接判失败、一个对象都不写。
  **不重复实现布局逻辑**，只调用 `oversized_fixed_rows` / `table_section_indexes`（单一真源）。

### 5.3 被有意排除的

- 不改源 docx（只读）；
- 不迁移历史 PDF、不改旧模板对象；
- 不动 `w:cantSplit`（跨页行内断行是 Word 的既有行为，与本次问题无关）。

---

## 6. 验收脚本 `verify_pdf_layouts.py`

```
python scripts/verify_pdf_layouts.py                 # docx 层（离线，必跑）
python scripts/verify_pdf_layouts.py --pdf           # 额外跑 PDF 层（需 soffice）
python scripts/verify_pdf_layouts.py --pdf --form 1  # 只验一张表
python scripts/verify_pdf_layouts.py --pdf --all     # PDF 层覆盖 77 张表（约 7 分钟）
```

**docx 层（不需要 LibreOffice）** —— 逐张 77 张表：

1. 页尺寸 / 边距 = 源 docx 该表所属 section；没有超高固定行高（直接调 `audit_template_layout`）；
2. 模板里没有 `w:pageBreakBefore`（标题段被强制分页同样是「标题孤页」）；
3. 模板确实有表格（抽取失败兜底）。

**PDF 层（需 `soffice`）** —— 走**真实填充路径**（`fill_template_by_bindings` + `_save_docx_with_simsun`
+ `render_docx_to_pdf_bytes`），正文换成带标记的 `版面校验正文`，然后断言
**首页同时出现「表N」标题与正文标记**：

- `fill.ok == False` 直接判失败 —— 线上这时会**丢弃模板改画合成版**，PDF 再漂亮也证明不了模板；
- 首页缺标记 = 标题与正文被分页（正是用户报的现象）；缺标题 = 标题段丢了。

PDF 层默认只覆盖 5 张 v2 表（有 `{{field:key}}` 占位符、填充路径唯一确定），`--all` 才跑全部 77 张
（每张一次 soffice，约 5s）。**本机无 `soffice` → 打印 `SKIP` 并把 docx 层跑完（不静默通过）**，
构建机上必须真跑。任一失败 → 退出码 1。

---

## 7. 缓存

`tams:pdfrender:v2:` → **`tams:pdfrender:v3:`**。
方案里写的是 `v3 → v4`，实测当前是 `v2`（Phase 174 升过一档），故顺延一档为 `v3`。
不变式不变：key 覆盖 content / meta / manifest / version，版本段只用来**整体作废旧版面 PDF**。

---

## 8. 实施记录（门禁实值 / 偏差 / 待办）

### 8.1 与方案的偏差

| # | 方案 | 实际 | 理由 |
|---|---|---|---|
| 1 | 缓存 `v3 → v4` | `v2 → v3` | 实测当前前缀是 v2，顺延一档即可；跳号没有额外收益 |
| 2 | 「覆盖 v2 占位符路径**和**坐标路径」 | 只改占位符路径 | 坐标路径已正确（`_write_cell_text` 早就判 `rich`），重写等于覆盖已通过的契约 |
| 3 | 「新增 `form_template_layout.py`，`build_form_template_v2` 与 `normalize_form_templates` 共用」 | 两个**构建器**共用，`normalize_form_templates` 用它做**审计** | `normalize_form_templates` 只是调用构建器；让它再实现一份布局逻辑就是第二真源 |
| 4 | 工具栏顺序 `[减少首行] [增加首行] [对齐▾] [行距▾]` | 一致；对齐从三颗常驻按钮收成「图标按钮 + 弹层」，**自绘 SVG 几何原样复用**到弹层里的每一项 | 换载体不换图形：`ALIGN_SVG_LINES` / `alignLineX` 是「三条参差横线」这一个视觉的唯一定义，复制一份到面板里就是两处几何 |
| 5 | 方案 §七「完整工具栏」= `B I U S \| 链接 表格 \| 标题 \| A字号 \| 首行± \| 对齐▾ \| 行距▾` | 前一段**逐项照做**；**在其后追加**既有能力：列表 / 引用 / 代码块 / 分隔线 / 清格式 / 撤销 / 重做 | 那七项是**既有能力**，照抄清单等于删掉它们 = 功能倒退（尤其撤销/重做）。方案给的应是「本次讨论到的控件」的顺序，不是功能取舍。**若确认要砍，单列一条需求再删** |
| 6 | 方案说标题菜单「不显示更多样式」 | 一致（未做） | 同一能力两个入口 = 两套样式定义，必然漂移 |

### 8.2 门禁实值

**后端**（`backend/`，托管 venv，2026-10-21）

| 项 | 结果 |
|---|---|
| `pytest -q` | **2708 passed**, 10 skipped, **9 failed** —— 9 个全是 `ConnectionRefusedError: [WinError 1225]`（本机无 PostgreSQL，`tests/conftest.py` 故意把 `DATABASE_URL` 指到 `127.0.0.1:1`）。**用 `git worktree` 在 HEAD 基线（`b97630d`）上跑同一批用例，同样 9 个失败** → 环境基线，与本次改动无关 |
| `ruff check app scripts tests` | **All checks passed** |
| `mypy app`（`scripts` 在 `pyproject.toml` 里被 exclude，故不在门禁内） | **15 errors / 6 files** —— 全部为既有基线（`task_service`、`archive_service`、`archive_entry_service`、`form_service`、`form_pdf_service:1660/1664`、`review_grants`），均落在**本次未改动的行**；新增的 `form_template_layout.py` 零错误 |
| `python scripts/normalize_form_templates.py`（dry-run） | **77 张表，字体/版面不合格 0 份** |
| `python scripts/verify_pdf_layouts.py`（docx 层） | **77 张表，失败 0 张**；`--pdf` 因本机无 `soffice` 打印 **SKIP** |

**前端**（`frontend/`，2026-10-21）

| 项 | 结果 |
|---|---|
| `vue-tsc --noEmit` | **exit 0**（修了 `phase176RichTextPdf.spec.ts` 一处 `leaf.text` 联合类型收窄：`JSONContent.content` 是 node\|text 联合，`type === 'text'` 不参与收窄，改为显式取 `{type?, text?}` 形状） |
| `eslint .` | **0 error**，3 warning（`ArchiveOverviewTab.vue` 三个未使用变量，既有基线、本次未改动） |
| `vitest run` | **114 files / 1320 tests 全部通过** |
| `vite build`（`vue-tsc && vite build`） | **成功**，2487 modules，47.28s（`index-*.js` 1.78MB 的分包告警是既有状态） |

### 8.3 待办（构建机 / 部署时）

- `python scripts/normalize_form_templates.py --write --register`（重建 77 张宋体模板，需 DB / 存储）；
- `python scripts/verify_pdf_layouts.py --pdf --all`（需 LibreOffice；本机 `soffice` 不存在，PDF 层为 SKIP）；
- 部署后抽查表 1 / 23 / 42 的实际 PDF：标题、内容、落款同一页，字体 `SimSun`。
- **9 个 `ConnectionRefusedError` 的用例是在无 PG 的本机上必然失败的既有用例**（`pagination_params` 会真读
  `system_config`，而这些用例没覆盖该依赖）。有 PG 的 CI 里它们是绿的；本机跑出来的这 9 条不算回归。
