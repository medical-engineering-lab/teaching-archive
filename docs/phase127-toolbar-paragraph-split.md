# Phase 127 · 工具栏右侧重设计（段落拆三块 + 下拉图标化）

> **状态**：✅ 已实施（纯前端）。门禁四项全绿；**部署待用户确认**。
> **前置**：Phase 114-C（段落三维＝一个含 `<optgroup>` 的下拉）、Phase 118（显示层/契约层分离）、
> Phase 120（下拉观感）、Phase 121（颜色换自绘色板）。
> **本批性质**：**纯显示层与分组重构** —— 段落**值域一个字面量没动**（仍是 `BLOCK_*` 三个常量，
> 与后端 `form_pdf_service.py` 的 `_BLOCK_ALIGN` / `_BLOCK_INDENT_PT` / `_BLOCK_LINE_SPACING`
> **逐字对应**），归档 PDF 的产出形态**完全不变**。

---

## 1. 改了什么

### A · 段落拆成三块

| 维度 | Phase 126 之前 | Phase 127 之后 |
|---|---|---|
| 对齐（3 档） | 「段落」下拉里的一个 `<optgroup>` | **独立按钮组**（3 颗 `.rt-btn`，**自绘 SVG** 三条横线） |
| 缩进（4 档） | 同一 `<optgroup>` | **独立下拉** `select[title="段落缩进"]`（不缩进 / 36pt / 72pt / 108pt） |
| 行距（3 档） | 同一 `<optgroup>` | **独立下拉** `select[title="段落行距"]`（单倍 / 1.5 倍 / 2 倍） |

- **对齐按钮的图标自绘**，**不**从图标库找 —— 库里没有语义正确的「对齐」项，硬拿 `Sort` / `Menu`
  之类顶替，图形与含义对不上、后人更猜不出。自绘 SVG = 画布 `16×16`、左右各留 `2`，
  三条横线长度 `12 / 8 / 11`，**起止位置**由对齐方向决定（齐左 / 居中 / 齐右）。
- **激活态**与 B/I/U **同款**：`.is-active` + `aria-pressed`，判据仍是
  `getAttributes('paragraph').textAlign === value`（**一字未改**）。
  ⇒ 「没设对齐」时三颗**都不高亮**（`left` 是**零档**、落库归一删除，见《当前口径》§5.5）——
  与 B/I/U「只高亮**显式**设过的档位」同一口径。
- **`title` 仍是契约**：`段落对齐：左对齐` / `段落对齐：居中` / `段落对齐：右对齐` **一字未改**。

### B · 下拉图标化（统一形态 `[图标/字形] [当前值] ▾`）

| 控件 | 前导视觉 | `title`（**新的定位契约**） |
|---|---|---|
| 标题 | `Memo`（语义别名 `IconHeading`） | `标题` |
| 颜色 | 自绘**色块**（Phase 121 起就在触发器里） | `文字颜色：<当前色>`（**未改**） |
| 字号 | **字形 `A`**（`span.rt-glyph.rt-glyph-size`） | `字号` |
| 缩进 | `DArrowRight`（语义别名 `IconIndent`） | `段落缩进` |
| 行距 | `Sort`（语义别名 `IconLineHeight`） | `段落行距` |

- Phase 120 的**小号灰字标签**（`.rt-select-label`：标题 / 颜色 / 字号 / 段落）**已全部撤下**，
  由前导图标顶替 —— **不是删能力，是换载体**：「这是什么」由**图标 + `aria-label`** 承载。
- ⚠️ **图标化不许改 `title` 文本** —— `title` 是测试（与未来的 a11y 工具）选元素的锚。
- ⚠️ 因此本批把**凡按 `.rt-select-label` 文本定位**的用例全部改写为**按 `title` 定位**
  （属【用例过时】同步，不是删断言）。

### C · 值域重组（结构层）

`frontend/src/utils/tiptapToolbar.ts`：

- 三个维度**各自独立导出**：`RICH_TOOLBAR_PARAGRAPH_ALIGN` / `_INDENT` / `_LINE_HEIGHT`
  （**逐字派生自** `BLOCK_ALIGNMENTS` / `BLOCK_INDENT_TOKENS` / `BLOCK_LINE_HEIGHT_TOKENS`）。
- `RICH_TOOLBAR_PARAGRAPH` 增加 `kind: 'buttons' | 'select'`，标明各维的**载体**；
  `RICH_TOOLBAR_PARAGRAPH_ITEMS` 仍是三组**展平**（供遍历与「与禁用集无交集」类断言）。
- `RICH_TOOLBAR_PARAGRAPH_NEUTRAL_IDS`（三个零档）**内容与语义都不变** ——
  只是**不再**当某个下拉的「显示兜底」（旧 `activeParagraphId` 的跨维仲裁已删）。
- **option 文案**随载体变化收敛（**值仍是 token**）：
  `缩进 36pt` → `36pt`；`单倍行距` → `单倍`、`1.5 倍行距` → `1.5 倍`。
  ⚠️ 这些项的 `title` **一字未改**（`段落缩进 36pt（0.5 英寸，同 Word「增加缩进」）` /
  `段落行距：单倍` …）。

`frontend/src/components/RichTextEditor.vue`：

- 旧 `activeParagraphId`（**取「最具体项」**）**已删** → 改为**各维独立取值**
  （`activeIndentId` / `activeLineHeightId`，各自在自己那一维的项里找当前档位）。
  **零档也参与匹配**（`indent-0` / `lineHeight-1` 的 `isActive` 在「没设」时为真）
  ⇒ 下拉**恒有值**，故**不再需要**「默认」占位项。

---

## 2. 为什么推翻 Phase 114 的「主栏一项不加」

Phase 114 定「段落入口只加**一个**下拉、主栏**不再加项**」。本批**有意推翻**，依据（用户 2026-10-16 裁决）：

1. **三个维度混排在一个下拉里已被实测证明难用** —— 要读 `<optgroup>` 标签才知道哪档属于哪一维；
2. **下拉只能显示一个值** ⇒ 唯一可选的是「最具体项」，另两维于是处于**隐式**状态，
   「我现在到底选中了什么」说不清（这正是本批核心断言 ⓑ 要治的病）；
3. **对齐是最常用的一维**，值得一组**常驻按钮**（Word 就是这么做的）；
4. 代价可控：只**换载体与分组**，**值域与后端对应关系一个字面量没动**，归档 PDF 产出不变。

---

## 3. 新增 / 改写的断言（`frontend/src/components/RichTextEditor.spec.ts`）

| # | 断言 | 说明 |
|---|---|---|
| ⓐ | 对齐三档 = **独立按钮组**：三颗按钮齐备、图标是**自绘 SVG 三条横线**、激活态跟着光标走 | 含「点居中 → 只有居中高亮」 |
| ⓐb | 光标落在**存量居中段落**里 → 「居中」直接高亮（不靠刚点过） | 防「靠点击才亮」的假通过 |
| ⓑ | **三维各自显示当前值**（**本批核心**）：`<p style="text-align:center;margin-left:72pt;line-height:1.5">` → 按钮组高亮「居中」+ 缩进下拉 `72pt` + 行距下拉 `1.5 倍` | 旧结构**做不到**这条 |
| ⓒ | 缩进 / 行距下拉**各只有 4 / 3 项**，且**一个 `<optgroup>` 都没有** | 逐项对 `BLOCK_*` 常量 |
| ⓔ | **源码反向断言**：`stripComments` 后组件源码里**不许再有 `<optgroup>` / `activeParagraphId` / `rt-select-label`**；三条正向锚点（三个常量名）**必须在场** | DOM 断言抓不到「改回混排下拉」，故直接审源码（同 `phase98MaterialIntegrity.spec.ts` 套路） |

**被取代的旧用例**（前提已变，**不是删断言**）：

- 「组件里「段落」是**一个**下拉，档位数 == 常量推导值，默认态落在中性项」→ 由 ⓐ/ⓑ/ⓒ 取代；
- 「选「左对齐」（零档）后，下拉**回到中性项**」→ 由 ⓐ（按钮组语义）取代。

**不回归项**：`tiptapRichText.roundtrip.spec.ts`（往返 / 幂等 / DR-005 归一）**原样保留、全绿** ——
本批不碰值域与序列化，故它同时是「产出形态没变」的证据。

---

## 4. 文件清单

| 文件 | 改动 |
|---|---|
| `frontend/src/utils/tiptapToolbar.ts` | 三组独立导出 + `kind` + 文案收敛（**值域未动**）+ 头部/注释同步 |
| `frontend/src/components/RichTextEditor.vue` | 对齐按钮组（自绘 SVG）+ 缩进/行距下拉 + 控件图标化 + 各维独立取值 + CSS |
| `frontend/src/components/RichTextEditor.spec.ts` | 断言 ⓐ/ⓐb/ⓑ/ⓒ/ⓔ 新增；三条旧用例按【用例过时】同步；头部文档 |
| `docs/phase127-toolbar-paragraph-split.md` | 本文件（落点） |

**后端零改动**（本批纯前端）—— `git status --short -- backend` 为空。

---

## 5. 门禁实值（2026-10-16）

- **前端四项**：tsc **0** ｜ lint **0** ｜ vitest **82 files · 767 passed**
  （基线 764 → **+3** ＝ 新增 5 条 − 取代 2 条）｜ `vite build` ✓ **12.89s**。
- **后端**：零改动 → **豁免**（附 `git status` 证明），未跑 pytest。
- 行尾：三个改动文件 **CRLF = 0 / BOM = false**。
- **反向对照实验**（证明新断言非空转）：施加 3 处变异
  （缩进下拉写死 `indent-0` / 缩进 option 文案回退 `缩进 36pt` / 缩进选项重新包 `<optgroup>`）
  → **恰好 ⓑ / ⓒ / ⓔ 三条转红**（38 passed / 3 failed），还原后 **64 passed**、md5 与备份一致。

---

## 6. 部署

**待用户确认后代跑**；验收只认 **`ASSET_MATCH`**（服务中前端产物与磁盘 `dist` 一致）。
本批纯前端、无迁移、无 `app/` 改动，故部署后**无需** alembic / init_db。
