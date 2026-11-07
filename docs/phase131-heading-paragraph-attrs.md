# Phase 131 · 标题也能挂段落属性（对齐 / 缩进 / 行距）+ 色板 10 → 50 档

- 状态：**已实施 · 门禁全绿 · 已部署**（2026-10-16 19:14，与 Phase 129 / 130 **合并发布**，`ASSET_MATCH`）
- 触发：**2026-10-16 用户报告**「有标题的段落，缩进，行距，用不了」（附线上截图）
- 前置：**Phase 125（编辑器段落级 heading / 工具栏）—— 前端那一半从未做**（见 §3）
- 后端：**零改动**（Phase 125-A2 早已支持 `<hN style="…">`，见 §7）
- 铁律：先文档后代码；改源码走**文本级精确锚点** + `count == 1`；改完换进程复核行尾；**不部署**

---

## 0. 一句话

**标题（H1–H6）现在和正文一样能设对齐 / 缩进 / 行距**，落库形态 `<hN style="…">` ——
与 `<p style="…">` **同构**（同值域、同声明顺序、同样「判空即交回上游」）。
顺带把**颜色由 10 档扩到 50 档**（10 基色 × 5 深浅，同 Word「主题颜色」网格）。

---

## 1. 问题：三个控件在标题里全都不可用（实测，不是推断）

临时探针（真 `Editor`，跑完即删）在 **Phase 131 之前**的实测值：

| 光标位置 | `can(对齐)` | `can(缩进)` | `can(行距)` | 命令效果 |
|---|---|---|---|---|
| 正文 `paragraph` | `true` | `true` | `true` | 产出 `<p style="…">` ✅ |
| 标题 `heading` | **`false`** | **`false`** | **`false`** | **全是 no-op，HTML 一字未变** ❌ |
| 代码块 `codeBlock` | `false` | `false` | `false` | no-op（**正常**，见 §8.4） |

标题节点的属性在修复前是 `{"level":1}` —— **`indent` / `lineHeight` / `textAlign` 三个属性根本不存在**。

### 1.1 用户看到的现象为什么是「缩进 / 行距点了没反应」

| 控件 | 载体 | 旧 `disabled` 判据 | 现象 |
|---|---|---|---|
| 对齐三档 | **按钮** | `canRun(item)` | **置灰**（用户能看出「不能用」） |
| 缩进 / 行距 | **下拉** | 只有 `!editor` | **能点、选了没反应**，且**什么提示都没有** |

⇒ 同一件「当前块挂不了」的事，在界面上**呈现成两种样子** —— 这正是用户报告的原话。

---

## 2. 根因（3 处，**全在前端**）

| # | 落点 | 事实 |
|---|---|---|
| ① | `frontend/src/utils/tiptapRichText.ts` · `buildRichTextExtensions()` | **没有标题载体**：`HtmlParagraph` 只扩展 `paragraph`；`TextAlign.configure({ types: ['paragraph'] })` 只挂 `paragraph`。标题是 StarterKit 默认节点 → 三个属性一个都没有 |
| ② | `frontend/src/utils/tiptapToolbar.ts` · 段落三维的 `run` / `isActive` | **写死** `updateAttributes('paragraph', …)` / `getAttributes('paragraph')` —— 光标在标题里时找不到节点 → 静默 no-op |
| ③ | `frontend/src/components/RichTextEditor.vue` · 两个下拉 | `:disabled="!editor"` —— **不按能力置灰** |

---

## 3. 定性：不是回归，是 **Phase 125 只落地了后端那一半**

- `docs/phase126-admin-add-material-on-archived.md:4` 白纸黑字：
  > 前置：Phase 125（编辑器段落级 heading / 工具栏）—— **未完成，被本单插入 parking**
- 后端那一半**已落地**：`9e2aa5d` Phase 125-A2 —— `_consume_block_heading` 用**同一套块扫描**吃
  `<h1…h6 style="…">`（16 例测试，含跨行）。
- 前端那一半：`git log -S HtmlHeading --all` = **0 个提交**（史上从未存在）。
- 且 `<hN style>` 这个形态在**全仓 docs 里零记录**（`当前口径 §5.5` 只写了 `<p style>`）——
  后端能力一直是「**有代码、无口径**」。
- **线上同样有此 bug**：线上构建为 10-16 09:00（含 Phase 127 的工具栏切分，即用户截图那个）。

---

## 4. 改了什么（4 个文件，零后端）

| 文件 | 改动 |
|---|---|
| `frontend/src/utils/tiptapRichText.ts` | ① `indent` / `lineHeight` 的属性定义抽成 **`blockStyleAttributes()` 工厂**（正文 / 标题**一份**，谁抄第二份就是「改了正文没改标题」）；② 新增 **`HtmlHeading`**（`addAttributes` 先取 `this.parent?.()` 保住 `level`，再挂同一对属性；`renderMarkdown` 有属性 → `<hN style="…">`，**判空交回 `this.parent`** ⇒ `## 标题` 旧形态逐字不变）；③ 扩展链 `heading: false` + 注册 `HtmlHeading`；④ `TextAlign` 的 `types` 由 `['paragraph']` → **`['paragraph', 'heading']`** |
| `frontend/src/utils/tiptapToolbar.ts` | ① 新增 **`currentBlockType(editor)`**（`paragraph` / `heading`）与 **`canApplyBlockStyle(editor)`**；② 10 处写死的 `'paragraph'` → `currentBlockType(e)`（**一处判据**，不许再有第二份）；③ 色板 10 → **50 档**（基色 10 档 id/label/value **逐字未改**，深浅由 `colorTint()` **派生**，不抄 50 个字面量） |
| `frontend/src/components/RichTextEditor.vue` | ① 新增 `blockStyleAvailable` 计算属性，两个下拉 `:disabled` 改用它；② 色板面板 `6 列` → **`10 列`**，`.rt-color-swatch.is-none` 加 `grid-column: 1 / -1`（「自动」**独占一行**，否则会顶偏后面 50 档的列对齐） |
| `frontend/src/components/RichTextEditor.spec.ts` | 新增 **⑳ / ⑳b / ⑳c / ⑳d / ⑳e / ㉑ 六条**（41 → **47**）；`⑤` 的颜色档位数断言 10 → 50（**用例过时**，不是删断言） |

---

## 5. 口径增量（**待并入 `docs/当前口径.md` §5.5**）

> ⚠️ **本批未改 `docs/当前口径.md`** —— 该文件此刻正被**并行会话**（Phase 130）写，改动未提交。
> 用显式路径 `git add` 会把对方在途内容一并卷进本批提交，故**刻意避开**。
> 下面这段是**已生效的事实**，请在下一次收口时**逐字并入 §5.5**（§5.5 现有表格只列了 `<p style>` 三种能力）。

```markdown
**标题同构（2026-10-16，Phase 131）**：上表三种能力**同名同值域**地适用于**标题**，
存储写法由 `<p style="…">` 换成 `<h1…h6 style="…">`（`N` = 标题档位）：

| 能力 | 标题的存储写法 | 值域（与正文**定死**同一份） |
|---|---|---|
| 对齐 | `<h2 style="text-align:center">…</h2>` | `left` / `center` / `right` |
| 缩进 | `<h2 style="margin-left:72pt">…</h2>` | `36pt` / `72pt` / `108pt` |
| 行距 | `<h2 style="line-height:1.5">…</h2>` | `1` / `1.5` / `2` |

- 组合与顺序**与正文完全一致**：**一个**标签，`text-align` → `margin-left` → `line-height`。
- **三个默认值同样归一删除**（`text-align:left` / `margin-left:0pt` / `line-height:1`）。
- **判空 → 旧形态**：三维全零时**不产出** `<hN style>`，退回 `## 标题`（Markdown ATX 语法）——
  存量与语料**逐字不变**。
- **后端早已支持**：`form_pdf_service.py` 的 `_consume_block_heading` 与段落用**同一套块扫描**；
  标题档位字号 H1 = 16pt / H2 = 14pt / H3–H6 = 12pt（Phase 125-A2）。
- **颜色预设由 10 档扩到 50 档**（10 基色 × 5 深浅）：⚠️ 仍是「**预设 ≠ 值域上限**」——
  后端认任意合法 CSS 颜色，**加档不动后端**。
```

---

## 6. 门禁实值（提交前新鲜实跑）

| 项 | 实值 |
|---|---|
| `vue-tsc --noEmit` | **0** |
| `eslint .` | **0 error / 3 warning**（= 基线，全在 `ArchiveOverviewTab.vue`，非本批文件） |
| `vitest run` | **83 files · 786 passed**（基线 780 → **+6**） |
| `vite build` | ✓ **2453 modules · 7.58s**（**前台裸跑**，入口 `index-BQPHHHhO.js`） |
| 行尾 / BOM | 4 个改动文件 **CRLF = 0 / 无 BOM**（另起进程复核） |
| 后端 pytest | **未跑** —— 本批 `app/` **零代码改动**（按豁免规则跳过），`git show --stat` 可自证 |

### 6.1 临时探针（跑完即删，不留在树里）

1. `can()` 矩阵（段落 / 标题 / 代码块 × 10 个档位）→ 定位根因；
2. 标题往返（`<hN style>` 读回 / `## ` 旧形态 / H1–H6 档位不丢）；
3. 色板（50 档、id 与 value 全唯一、hex 全小写、`color-red` 锚点）。
⇒ 结论已固化进 §4 的正式用例，探针**未保留**。

---

## 7. 与后端的关系：**零改动**（这是本批最省的地方）

| 后端能力 | 位置 | 状态 |
|---|---|---|
| `<hN style="…">` 块级扫描（含跨行） | `form_pdf_service.py` `_consume_block_heading` | **Phase 125-A2 已就绪**（16 例测试） |
| 三种能力的值域白名单 | `_BLOCK_ALIGN` / `_BLOCK_INDENT_PT` / `_BLOCK_LINE_SPACING` | 已就绪，**本批一字未动** |
| 标题档位字号 | `_heading_size_pt(level)` | 已就绪 |
| 颜色 | `_css_color_to_hex` 认**任意合法 CSS 颜色** | 加档**不动后端**（口径 §5.5「预设 ≠ 值域上限」） |

⇒ **前端产不出来的东西，后端早就吃得下** —— 本批只补前端。

---

## 8. 登记项（**本批不做** / 已知副作用，如实记）

1. **`TrailingNode` 的既有副作用**（**本批未引入、未处理**）：StarterKit v3 自带 `TrailingNode`，
   **以标题结尾**的文档会在**首个事务之后**被补一个空段落 → 存回时多一个空行。
   实测：`## 甲` 打开后**不编辑**→ `getMarkdown()` 原样；**做任意一次编辑**→ 尾部多一个空段落。
   ⇒ 故本批用例一律用「标题 + 正文」的真实形态。**要不要处理它另立一支**。
2. **混合选区落点**：命令落点取**光标所在块**（`$from`）。跨「标题 + 正文」的整段选择上应用缩进，
   只作用于光标所在那一类块。**不做**「多类型同时打」（加了会多一次事务、撤销要按两下）。
3. **h4 / h5 / h6 与 h3 同渲染（12pt）** —— Phase 125-A2 的登记项，2026-10-16 已裁决**保留**，
   本批不动。
4. **行为变更（有意）**：缩进 / 行距两个下拉现在会在**挂不了块级属性的块**（`codeBlock` 等）
   里**置灰**。旧行为是「能点、点了没反应」。
5. **不做**：字体选择器、图片 / 分栏、表格合并拆分（GFM 表达不了）—— 与本批无关，维持原裁决。
6. **`docs/当前口径.md` §5.5 未改**（并行会话占用），口径增量见 §5。

---

## 9. 部署与回滚

- **已部署**（2026-10-16 19:14，与 Phase 129 / 130 **合并发布**）：入口 **四处 sha256 全等** =
  `65ff608e2af0a466`（本地 dist / 服务器磁盘 / 容器内 / `curl` 服务的）；`home=200 / health=200`；
  `alembic 0057 → 0058`（该迁移来自 Phase 130）。产物级证据与功能抽查见
  `docs/.workbuddy/memory/2026-10-16.md` 的「部署验收 · Phase 129 + 130 + 131 合并发布」一节。
- **回滚点**：`tams-{backend,frontend,worker}:before-20261016b` ×3 +
  DB dump `/root/tams-pre-upgrade-20261016_190854.dump`（819K）+ `.env` 备份。
