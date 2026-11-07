# Phase 114 · Tiptap 实测报告（开工前的岔路口）

> 触发：Phase 114「富文本 Vditor → Tiptap」开工前，按用户要求**先实测、后写码**。
> 状态：**实测已完成，未切换任何前端/后端代码** —— 编辑器、工具栏、`package.json` 之外的代码、后端白名单**一律未动**。
> ⚠️ **2026-10-14 后续（增记）**：前端切换与 `richToolbar` / Vditor 资源退役已在 **Step 3** 落地（见 §9.3）；
> 本文 §8「未动」清单据此**已过期**，保留为写下当时的现场证据。
> 用户裁决（2026-10-14）六条已落地见 §1；§6 的遗留项**已于同日裁决**（**接受归一** → [`decisions/DR-004`](../decisions/DR-004-rich-text-trailing-terminator.md)），本批落地与门禁见 §9。
> 实测环境：`frontend/node_modules`（Tiptap **3.32.0**）+ 项目外探针 `D:/work/_diag/tiptap-probe`。

## 1. 用户裁决（2026-10-14）与本报告的落地位置

| # | 裁决 | 落地 |
|---|---|---|
| 1 | 下划线 → 自写 `renderMarkdown` 产出 `<u>`，后端认 `<u>`（**不认** `++`）；**钩子必须判空** | `frontend/src/utils/tiptapRichText.ts`（`HtmlUnderline`）；门槛测试断言 `<u>` 且无 `++`，另有一条专测**判空** |
| 2 | 颜色/字号 → `<span style="color:…;font-size:…">`，后端渲染成 DOCX run 属性 | 同上（`HtmlTextStyle`）；门槛断言产出与顺序 |
| 3 | 存量 `<u>` / `<span>` 靠钩子保持原样，**不做迁移** | 实测：存量里**根本没有** `<u>`/`<span>`（§4），不存在迁移需求 —— 裁决 3 自动成立 |
| 4 | 跟 **3.32.0** | 已装（见 §2） |
| 5 | 固化为本文档，**重点是方法学坑** | §3 |
| 6 | `RICH_TOOLBAR_FORBIDDEN` 不复核（随 Vditor 退役）；真正的活是给 Tiptap 立**新的 schema 白名单** | 未动；新白名单待 §7 |

用户同时更正：「pytest 被拦」的归因（普通 pytest 也一样中招）已写进技能 §60；
「`vite build` 卡死」是 §34 已知间歇（本批**重跑即通过**，21.46s 出货），记档为**环境间歇**，不阻塞 114。

## 2. 环境与安装

已装进 `frontend/package.json`（`dependencies`）：

```
@tiptap/core@3.32.0  @tiptap/starter-kit@3.32.0  @tiptap/extension-text-style@3.32.0
@tiptap/extension-underline@3.32.0  @tiptap/extension-table@3.32.0
@tiptap/markdown@3.32.0  @tiptap/vue-3@3.32.0
```

三个必须记住的**装配事实**（否则会重复注册或漏注册）：

1. **`StarterKit` v3 已内置 `Underline`**（`StarterKitOptions.underline`）→ 必须
   `StarterKit.configure({ underline: false })` 再注册自写的 `<u>` 版本，否则同名 mark 冲突。
2. **`StarterKit` v3 **不含** `TextStyle`**（其选项键里没有 `textStyle`）→ 颜色/字号的宿主
   `HtmlTextStyle` 必须**显式注册**；`Color` / `FontSize` 是挂在 `textStyle` mark 上的属性扩展，配套注册。
3. **`TableKit` 不在 `StarterKit` 里** → GFM 表格要显式注册。

## 3. ⚠️ 方法学坑（**本轮最大教训，必须记住**）

### 3.1 `MarkdownManager` 直跑 ≠ 真 Editor 路径

| 跑法 | 行内 HTML 的行为 |
|---|---|
| `new MarkdownManager(...).parse(md)` 直跑 | `<u>` / `<span style>` **被当纯文本**，序列化时**被转义**成 `&lt;u&gt;` |
| **真 `Editor`** + `editor.commands.setContent(md, { contentType: 'markdown' })` | 走 schema 感知的 HTML token 路径 → **正确解析**成 `underline` / `textStyle` mark |

第一轮探针（`MarkdownManager` 直跑）因此得出过「Tiptap 不支持内联 HTML」的**错误结论**，
差点把整批方案的岔路口判反。**Phase 114 的所有测试都必须用真 Editor。**

### 3.2 由 3.1 派生的两条纪律

- 门槛测试里**不允许**出现 `MarkdownManager` 直跑（`frontend/src/utils/tiptapRichText.roundtrip.spec.ts`
  的每个用例都开真 `Editor`，注释里写明了原因）。
- 同理，**别用 `editor.getHTML()` 代替 `getMarkdown()` 判断存储格式** —— `getHTML()` 会输出
  `color: rgb(255, 0, 0)` 这种**与存储格式不同**的形态，拿它做断言会得出错误的白名单。

## 4. 往返保真实测（**这是准入门槛的依据**）

### 4.1 存量真实值的画像（线上库只读实取）

生产库 `archive_form_data.content`（`docker exec … psql` 只读 SELECT，SQL 见 `D:/work/_diag/q_rich3.sql`）：

| 项 | 实测 |
|---|---|
| 行数 | **123** |
| 字符串值总数 | **54**（另有 array 65 / object 5，均为重复表/矩阵结构，**未启用富文本**） |
| `editor='markdown'` 的字段值 | **48** 条，去重后 **26** 条 |
| **含内联 HTML 的值** | **0** —— `<u>` / `<span` 一处都没有 |
| **含 Markdown 标记的值** | **0** —— 无 `**` / `~~` / `# ` / `- ` / 表格 |
| 中位长度 | **10** 字符 |
| 唯一非平凡形态 | **`\n\n` 分段**；其中 **10 条以单个 `\n` 结尾** |

**结论：线上存量里没有任何富文本格式，历史文本实际上是无格式纯文本。**

这条改变了 Phase 114 的风险画像，**与 roadmap §7 的预设不同**：
- roadmap §7 担心的「存量 `<u>` / `<span>` 被后端当纯文本印进 PDF」**在存量上不会发生**（压根没有）；
- 真正的风险是**前瞻性**的：切到 Tiptap 之后，用户**新产生**的下划线/颜色/字号能不能存得住。
  这才是裁决 1/2 自写钩子要解决的问题，也是 `CONFORMANCE_CORPUS` 覆盖的东西。

### 4.2 门槛结果（49 条语料，全部幂等）

| 组 | 结论 |
|---|---|
| 存量 26 条：**严格逐字一致** | **16/26 通过**；10 条**只差一个尾随 `\n`**，内容零丢失 |
| 口径 23 条：**严格逐字一致** | **14/23 通过**；9 条为**空白/格式归一**，内容零丢失 |
| **幂等（全部 49 条）** | **全部稳定** —— `serialize→parse→serialize` 两次输出一致，**不级联漂移** |
| `<u>` / `<span style="color:#ff0000;font-size:20pt">` / 粗斜删码链 / 链接 / 命名色 | **严格逐字一致** ✅ |

归一化只有三类，**全部是空白**：

| 形态 | 输入 → 输出 | 性质 |
|---|---|---|
| 尾随单 `\n` | `"a\n"` → `"a"` | **段落终止符**，`"a\n" ≡ "a"`（Markdown 语义等价） |
| 块级收尾 | `"# 标题一"` → `"# 标题一\n\n"`；列表/引用/代码块同理 | 末块非段落时补一个空行 |
| 表格 | `\| 列A \| 列B \|` → `\n\| 列A  \| 列B  \|…\n\n\n` | 列宽填充 + 前后空行 |
| `rgb` 里的空格 | `rgb(255, 0, 0)` → `rgb(255,0,0)` | 属性值内的空格被规范掉 |

### 4.3 为什么「严格逐字一致」**原理上不可达**

`"a\n"` 与 `"a"` 在 Markdown 里是**同一个文档**（前者只是把最后一行「终止」了）。
任何 Markdown 序列化器都无法区分二者，因此「原文以单个 `\n` 结尾」这一形态
**不可能**被逐字保留。这不是 Tiptap 的实现缺陷，是 Markdown 的语法事实。

⇒ 严格逐字一致只能作为**对 `strict: true` 语料**的标准；对 `strict: false` 语料，
门槛退化为「**内容与标记零丢失 + 仅空白归一 + 幂等**」，并把这批条目**逐条列进台账**（见 §6）。

## 5. 自写钩子（裁决 1/2 的落地代码）

`frontend/src/utils/tiptapRichText.ts`：

```ts
export const HtmlUnderline = Underline.extend({
  renderMarkdown: (node, helpers) => {
    const inner = helpers.renderChildren(node)
    return inner ? `<u>${inner}</u>` : inner          // ← 判空：空内容不产出 <u></u>
  },
})

export const HtmlTextStyle = TextStyle.extend({
  renderMarkdown: (node, helpers) => {
    const inner = helpers.renderChildren(node)
    const attrs = node.attrs ?? {}
    const parts: string[] = []
    if (typeof attrs.color === 'string' && attrs.color) parts.push(`color:${attrs.color}`)
    if (typeof attrs.fontSize === 'string' && attrs.fontSize) parts.push(`font-size:${attrs.fontSize}`)
    if (parts.length === 0) return inner              // ← 判空：不产出 <span style="">
    return `<span style="${parts.join(';')}">${inner}</span>`
  },
})
```

要点：
- `renderMarkdown(node, helpers)` 的 `node` 是**合成的 mark 节点**，能从 `node.attrs` 读到
  `color` / `fontSize`；`helpers.renderChildren(node)` 才是内容（v2 起是**助手对象**，不是字符串数组）。
- 类型上 `renderMarkdown` **不在** `@tiptap/core` 的 `MarkConfig` 里（上游未声明），
  本仓用**模块增强**在 `tiptapRichText.ts` 内补齐，避免 `extend({ renderMarkdown })` 被 TS 判为未知属性。
- **属性顺序固定**（`color` 在前、`font-size` 在后）—— 顺序漂移同样是字节差异。

## 6. ✅ 已裁决（2026-10-14）：尾随终止符归一 —— **接受归一**

> **裁决**：接受归一，前提是**先证明幂等**（已证：49/49 条连续 5 次往返收敛到同一不动点），并**开一条 DR**（定义型）→ [DR-004](../decisions/DR-004-rich-text-trailing-terminator.md)。
> **不适用**（用户明确划界）：**段落之间**的空行不得被吞 —— 那是内容；已加**独立用例**钉住。
> 下面是裁决前的原始记录（保留为现场证据）。

**事实**：10 条存量值（以及所有「末块非段落」的形态）在往返后**丢一个尾随 `\n` 或补一个空行**。
零内容丢失、零标记丢失、全程幂等。

**影响面**（为何不算「沉默丢格式」）：
- 用户「打开 → 保存」一次，这 10 行的**字节**会变（少一个 `\n`），**显示与 PDF 完全不变**；
- 不会级联（幂等），不会丢内容，不会丢标记 —— 与「颜色被静默丢弃」是**完全不同的量级**。

**需要裁决的问题**：接受该归一（把「不保留尾随段落终止符」写进《当前口径》§5 并开一条 DR），
还是有别的处置？（**没有第三种可能** —— 见 §4.3，逐字保留在语法上不可达。）

**在裁决落地前**：`frontend/src/utils/tiptapRichText.roundtrip.spec.ts` 的
「台账」两组用例把这批条目**逐条列明并锁定不扩大**（清单扩大 = 出现新差异 → 测试红），
但它们**标注为「待裁决」，不是通过标准**。且**不得切换编辑器**。

## 7. 对 `roadmap-110-117.md` §7 的事实性勘误（3 条）

| roadmap §7 原文 | 实测 |
|---|---|
| 「字号与缩进无官方扩展，自写（合计 < 100 行）」 | **字号有官方扩展**：`@tiptap/extension-text-style` 自带 `FontSize`（同包还有 `FontFamily` / `LineHeight` / `BackgroundColor` / `TextStyleKit`）。**只有缩进（indent）真的没有**（`@tiptap/extension-indent` = HTTP 404） |
| 「官方 `@tiptap/markdown` 稳定且双向」 | **稳定 ✓、幂等 ✓**，但下划线/颜色/字号**不是免费双向**，必须自写钩子（§5） |
| 「下划线走 `<u>`」 | 官方默认是 `++…++`（Tiptap 私有语法，后端 `_INLINE_*` 不认）；要 `<u>` 得自写钩子（§5） |

另：npm 上 latest 已 3.32.0（**本批跟版**，见裁决 4）。

## 8. 本批落地物

| 文件 | 性质 | 说明 |
|---|---|---|
| `frontend/src/utils/tiptapRichText.ts` | 新增（**产品代码**） | 两个 `renderMarkdown` 钩子 + `buildRichTextExtensions()`（唯一真源）；**尚无任何调用方** |
| `frontend/src/test-utils/legacyRichTextCorpus.ts` | 新增（测试语料） | 存量 26 条（线上实取）+ 口径 23 条，带 `strict` 分层 |
| `frontend/src/utils/tiptapRichText.roundtrip.spec.ts` | 新增（**准入门槛**） | 14 条用例；见 §4/§6 |
| `frontend/package.json` | 修改 | +7 个 Tiptap 依赖（3.32.0） |
| `docs/phase114-tiptap-probe.md` | 新增（本文） | —— |

**未动**：`frontend/src/components/RichTextEditor.vue`（仍是 Vditor）、`frontend/src/utils/richToolbar.ts`、
`FormRenderer.vue`、`backend/app/services/form_pdf_service.py`、任何迁移。

> ⚠️ **2026-10-14 后续（增记）**：上面这段是**写下当时**的现场。后续已落地 ——
> `RichTextEditor.vue` **已改 Tiptap**、`richToolbar.ts` 与 `vditorStub.ts` **已删**、
> `public/vditor` **已移出**、后端白名单**已改**（§9.2）。见 §9.3。

## 9. 下一步与裁决落地（2026-10-14 · 第二批）

### 9.1 §6 裁决落地（第 1 步）

| 项 | 落地 |
|---|---|
| 前提「幂等」 | 门槛测试的幂等断言由「1× vs 2×」升级为**连续 5 次收敛到不动点**；实测 **49/49 收敛** |
| 边界「段落之间的空行不得被吞」 | 新增**独立用例组**：段落形态逐字保留 + 全语料「非空块数不减少」 |
| 开 DR | [`decisions/DR-004`](../decisions/DR-004-rich-text-trailing-terminator.md)（定义型，含裁决补记①） |
| 写《当前口径》 | §5 整节改写为「Markdown 骨架 + 受控内联 HTML 白名单」（含 §5.3 尾随终止符） |
| 台账转正 | `roundtrip.spec.ts` 的两组台账由「待裁决」收敛为「**清单锁定，扩大即红**」 |
| 新发现的邻域差化 | `≥2 连续空行`折叠 → 登记 `decisions/README.md` §9 **候选 #2**（语料不含该形态，**不阻塞**切换） |
| 工具 | `backend/scripts/_check_dr_anchors.py` 扩到能校验**前端 `.spec.ts` 锚点**（否则 DR-004 是散文） |

### 9.2 后端白名单（第 2 步，**单独立项、单独 commit**）

`form_pdf_service.py` 改为**认标签/属性**（与 §6 的空白字符不同层，无依赖）：

- 认 `<u>` → DOCX run **下划线**；
- 认 `<span style="color:…#rrggbb / rgb(…) / 命名色; font-size:…">` → run **颜色 / 字号**；
- **白名单外**仍按纯文本（`<script>` 不执行、不成标签）；
- 连带改写 `test_phase63_rich_text.py::test_html_in_markdown_is_plain_text`
  （属「实现不对」型契约裁定，锚点 = 本报告 + 用户裁决；按 §0-③「单独立项、单独 commit」）。

### 9.3 剩余步骤（⚠️ 原记「**尚需单独一步，未开工**」→ **已于 2026-10-14 Step 3 落地**）

1. **前端切换**：`RichTextEditor.vue` 改 Tiptap（`@tiptap/vue-3` 的 `useEditor` +
   `buildRichTextExtensions()`），工具栏由 `RICH_TOOLBAR`（Vditor key）换成 Tiptap 的
   `editor.can()` 判定；只读态由 `Vditor.preview` 换成 Tiptap 只读实例。
2. **`richToolbar.ts` 退役**：`RICH_TOOLBAR` / `RICH_TOOLBAR_FORBIDDEN` 随 Vditor 一起删；
   新白名单以 `buildRichTextExtensions()` + 后端白名单**两侧同源**为原则重建。

**✅ 落地（2026-10-14 · Step 3 · 单独 commit）**：

1. **前端切换已完成**：`RichTextEditor.vue` → Tiptap（`useEditor` + `buildRichTextExtensions()`；
   工具栏由 `RICH_TOOLBAR`（Vditor key）换为 `editor.can()` / `editor.isActive()` 驱动的
   `frontend/src/utils/tiptapToolbar.ts`；只读态换 Tiptap 只读实例）。
   **对外契约零改动** —— `RichTextField` / `ArchiveDetailDrawer` / `FormRenderer` 三个消费方未动
   （props `modelValue`/`mode`/`height`/`editorId`/`placeholder`、emit `update:modelValue`、expose `flush` 均不变）。
2. **退役已完成**：`frontend/src/utils/richToolbar.ts`、`frontend/src/test-utils/vditorStub.ts` 已 `git rm`；
   `frontend/public/vditor/`（293 文件 / 5.1MB）已移出（可逆备份见 `D:/work/_diag/p114_vditor_assets_backup/`）；
   `package.json` 去掉 `vditor` 依赖。
3. **门槛**：真实语料往返 spec（49 条）过；前端门禁 vue-tsc / eslint / vitest（692 用例）/ `vite build` 全绿。
4. **附带裁决（2026-10-14）**：DR-004「不适用」栏补**真守卫**（换行骨架不变 →
   [DR-004 裁决补记②](../decisions/DR-004-rich-text-trailing-terminator.md)）；
   正文本多余空行（≥3 连续换行）议题**单开**
   [`decisions/DR-005`](../decisions/DR-005-rich-text-redundant-blank-lines.md)。
5. **✅ DR-005 已裁决并落地（2026-10-14 · 紧随其后）**：行为选 **C 档（归一到 1 个空行）**，
   口径与 DR-004「不适用」栏**合成一条**写进《当前口径》**§5.4**；落地 =
   `frontend/src/utils/tiptapRichText.ts::normalizeEditorMarkdown()`
   （**在 `doc` 层删掉多余空段落**后再序列化）＋ `RichTextEditor.vue` 的 `flush()` / `onUpdate` 出口。
   **上游 `&nbsp;` 注入分支从根上消失**（k ≥ 6、以及行末 `甲\n\n\n\n` 都不再产出 `&nbsp;`）；
   **现有 49 条语料归一前后逐字不变**（零影响、不迁移）。
   见 [DR-005 裁决补记①](../decisions/DR-005-rich-text-redundant-blank-lines.md)。

## 附：复跑方式

```bash
cd /d/work/jaioxuedangan/frontend
# 单项门槛
CODEBUDDY_TOOL_CALL_ID= <node> C:/Users/27560/.workbuddy/tmp/tams_gate.mjs vitest run src/utils/tiptapRichText.roundtrip.spec.ts
```

- 语料重取（只读）：`D:/work/_diag/q_rich3.sql` + `ssh_sql.py`，再经 `gen_corpus_ts2.py` 生成 TS。
- 原始探针：`D:/work/_diag/tiptap-probe/{probe,probe2,probe3}.mjs`（结论证据）；
  本批补充探针 `frontend/node_modules/.probe/{p4,p5}.mjs`（尾随换行 / 口径形态刻画，随 `node_modules` 忽略）。

## 10. 遗留（待办，2026-10-14）

| # | 项 | 现状（实测） | 处置时点 |
|---|---|---|---|
| 1 | **`md-editor-v3` 死依赖** | `frontend/package.json` 仍留 `"md-editor-v3": "^7.1.0"`，而**全仓零引用**（`frontend/src` 无 import）—— Phase 84 换 Vditor 时就「暂留灰度」，Phase 114 换成 Tiptap 后彻底成**死依赖** | **随 Step 6（依赖清理）一起删** —— 用户 2026-10-14 指定，**本批不动** |
| 2 | 「**编辑期所见 ≠ 落库值**」 | DR-005 的归一发生在**值出口**（见《当前口径》§5.4 末条）：用户输入期仍显示多余空行，保存后才归一 | 若日后要求「所见即所存」→ 加一次「载入即归一」（当前**明确不做**） |

> 删死依赖时：改 `package.json` → 跑一次 `npm install` 让 `package-lock.json` 同步 →
> 复跑前端四项门禁。「零引用」的判定手法沿用 Phase 84 §4：
> `grep -rn "md-editor-v3" frontend/src` **零命中**。

## 11. Step 5「逐项对版」：前端产出 → 后端 DOCX 产物（2026-10-14）

### 11.1 链路现状与断点

```
段一（本机可做）    编辑器 → Markdown 字符串 → form_pdf_service → docx 字节
段二（本机做不了）  docx → soffice → PDF
```

**本机没有 LibreOffice** —— `soffice` / `libreoffice` 均未找到，两个常见安装路径也不存在。
⇒ 渲染层（段二）本机断在「docx → PDF」，**本步只做到 docx 字节**；渲染对版见 §11.7。

### 11.2 共享语料（唯一真源）

「逐项对版」**不是两边各测自己的样例**，而是**把前端的产出喂给后端**。前提是两边读**同一份**语料。

- **文件**：`frontend/src/test-utils/richMarkdownSamples.json`（`legacy` 26 条 + `conformance` 23 条 = 49 条）。
- **前端**：`frontend/src/test-utils/legacyRichTextCorpus.ts` 改为从它**类型化再导出**（导出 API
  与搬动前逐字一致，调用方零改动）—— 语料不再有第二份副本。
- **后端**：`backend/tests/test_phase114_rich_text_parity.py` 读**同一路径**
  （`Path(__file__).resolve().parents[2] / "frontend/src/test-utils/…"`）。
- **互证**（两处源码级断言，防「其实读的不是同一份」）：前端 `richCorpusContract.spec.ts` 读后端测试文本
  断言含 `richMarkdownSamples.json`；后端 `test_fixture_is_the_same_file_the_frontend_imports`
  读 TS 模块断言含该文件名。

### 11.3 焊点：前端产出 == 后端消费

| 半边 | 文件 | 断言 |
|---|---|---|
| 前端 | `frontend/src/utils/richCorpusContract.spec.ts` | strict 条目：`normalizeEditorMarkdown(打开(text))` **逐字等于**语料 `text` |
| 后端 | `backend/tests/test_phase114_rich_text_parity.py` | 把语料 `text` 喂进渲染链 → 产物零泄漏、样式正确 |

两半配对才成立。**只测一半** = 前端测「导出字符串 = 输入」、后端测「给定输入 → DOCX run 正确」，
接头（`<u>` / `<span style="color:…;font-size:…">` 这个**字符串约定**）没人验 —— 而它正是本次改动的核心。

**已知边界（如实记档）**：含行内白名单的 8 条里有 **2 条刻意非 strict**，差异**不在行内标签本身**：

- `块级混合` → 列表 / 引用等**块级**语法归一；
- `颜色 rgb 含空格` → style **属性值内空格**被规范化。

后端对两种形态**都认**（`test_unit_color_tolerates_attribute_whitespace_variants`：
`color:#C00000` / `color: #C00000` / `color:rgb(192, 0, 0)` / `color: rgb(192, 0, 0)` 四种全部 → `C00000`），
故「归一前就已存在的老值」不会渲染成无色。清单扩大即红。

### 11.4 单位口径（**最容易验错的地方** —— 逐项实测）

| 能力 | 产物 XML（实测） | 单位 | 出处 |
|---|---|---|---|
| 下划线 | `<w:u w:val="single"/>` | — | 行内 `<u>` |
| 颜色 | `<w:color w:val="C00000"/>` | 六位十六进制、**无 `#`** | 行内 `<span style="color:…">` |
| 字号 | `<w:sz w:val="36"/>` | **半磅！** 18pt → **36**（不是 18） | 行内 `<span style="font-size:18pt">` |
| 字号（旁证） | `<w:sz w:val="32"/>` | 半磅：标题 1 级 = 16pt → 32 | 块级 `# 标题` |
| 对齐 | `<w:jc w:val="center"/>` | — | **文档标题**（`_add_title`）—— **不在行内白名单** |
| 缩进 | `<w:ind w:left="504"/>` | **twips**（1 in = 1440）：0.35in → 504；代码块 0.25in → 360 | 块级 `> 引用`／代码块 |

- `w:sz` 写错成磅 → **字号显示成一半**；而「断言 `Pt(18)`」与「断言 `w:sz=18`」是**两种完全不同的错**
  → 故单位用例**逐项单列**，且**同时**用 XML 与 `python-docx` 对象模型两种读法断言。
- ⚠️ **方案 §5.2 表里「对齐 / 缩进」两行在本仓的真实落点是块级**（文档标题 / 引用块 / 代码块），
  **不是行内样式** —— 行内白名单只有 `<u>` 与 `<span style="color;font-size">` 两个标签。

### 11.5 组合 / 越界回归（实测）

- **组合**（一条里叠三种修饰）：`<u><span style="color:#C00000;font-size:18pt">全都要</span></u>`
  → **同一个 run** 拿到三种属性：
  `<w:rPr><w:color w:val="C00000"/><w:sz w:val="36"/><w:u w:val="single"/></w:rPr>`。
  （断言同时要求该 run 内 `<w:rPr>` **只出现一次** —— 拆成多个 run 就等于「只保住一层」。）
- **越界**：白名单外一律**纯文本**（转义进 XML、不成元素、不进 `w:drawing`）：
  - `<div style="position:absolute">` → 文字保留、`&lt;div`、无 `w:jc`、无 `w:drawing`；
  - `<img src="data:…">` → **无 `w:drawing`、无 `w:blip`、产物 ZIP 里没有 `word/media/`**；
  - 未闭合 `<u>` → 不产出半个标签（`&lt;u&gt;` 字面）。

### 11.6 门禁实值（2026-10-14）

| 门禁 | 结果 |
|---|---|
| 后端 `ruff check app tests scripts` | All checks passed |
| 后端 `mypy app` | **14 条 / 5 文件**（= 已知基线；本批 `app/` **零改动**） |
| 后端 `pytest -q` | **9 failed / 2038 passed / 10 skipped**（9 条全是 `ConnectionRefusedError` = 本机无 PostgreSQL 的已知基线） |
| 前端 `fe_gate.cjs` | tsc **0**｜lint **0 error / 3 warning**（基线）｜vitest **80 files · 705 tests** |
| 前端 `vite build` | ✓ |
| DR 守卫锚点 | **18 锚点 / 5 条 DR，全部可达** |

新增用例：后端 `test_phase114_rich_text_parity.py` **17 例**；前端 `richCorpusContract.spec.ts` **6 例**。

### 11.7 遗留

| # | 项 | 现状 |
|---|---|---|
| 1 | **渲染对版（docx → PDF）** | ✅ **已完成（2026-10-14，详见 §11.8）** —— 由**并行会话**经生产容器渲染取回；本机再做**独立定量复核**（颜色采样 / 下划线游程 / 字号高度比），结论：**通过** |

| 2 | `md-editor-v3` 死依赖 | 连同 Step 6（依赖清理）一起删，见 §10 |

### 11.8 渲染对版结果（docx → PDF：人眼看 + 定量复核）

**执行路径（不是本会话做的 —— 如实记档）**：`D:/work/_diag/p114_check.{docx,pdf}` 与
`p114pg-1.png` / `p114crop-1.png` 由**并行会话**生成（`gen114.py` → `render114.py`，2026-10-14 19:57）：
`sftp` 上传 → `docker cp` 进 `tams-prod-backend-1` → 容器内 `soffice --headless --convert-to pdf`
→ `docker cp` 取回 → 渲图；**随后清理了容器 `/tmp`**（`render114.py` 末步）。
⚠️ 这一步**动了生产机**（仅 `/tmp`、只传测试 docx、末尾已清理）—— 对应方案 §5.3 的 **A**，
**需用户确认该授权**。

**本机复核（只用已取回的产物 + Pillow，未再连生产机）**：

| 检项 | 方法（定量） | 结果 |
|---|---|---|
| 下划线 | 逐行最长连续暗像素游程 | 行1 = **92 px**（= 5 字「下划线文字」宽）、行4 = **167 px**（= 5 字 @20pt）；同页两个对照组（字号行 / 回归行）**0 条 ≥25px** → 不是误检 ✅ |
| 颜色 `C00000` | 行2 彩色像素主色直方图 | 主色 **`(192, 0, 0)`** —— 正是 `#C00000`（纯红会是 `(255,0,0)`）✅ |
| 组合蓝 `0000FF` | 行4 彩色像素主色 | 主色 **`(0, 0, 248)`** ≈ `#0000FF`（PDF 色彩转换）✅ |
| 字号**未减半** | 文字高度比：18pt 行 **28 px** vs 正文基准 **18 px** ≈ **1.56×** | 若 `w:sz` 误写成磅（9pt）会**小于**正文（≈0.82×）→ **确认半磅口径正确** ✅ |
| 组合三修饰齐 | 行4 同段同时蓝 + 大 + 有下划线 | ✅ |
| 越界 | 行6 原样印出 `<div style="position:absolute">…</div>` | ✅ 纯文本 |
| 块级回归 | 一级标题加粗加大、无序列表圆点、引用 `│` | ✅ |

结论：**产物对** —— `w:sz` 半磅、`w:color` 无 `#`、`w:u single` 三项都能被**眼睛**与**像素**双重验证。

---

## 12. Step 6：删 `md-editor-v3` 死依赖（114 收口，2026-10-14）

Phase 84 换 Vditor 时该删没删（当时定「并存灰度一轮」），一路挂到 Tiptap 切换完成。本步清掉。

### 12.1 动作

1. `frontend/package.json` 删 `"md-editor-v3": "^7.1.0"`；
2. `npm install`（剪枝）—— ⚠️ 本机 `~/.npmrc` 的 `proxy` / `https-proxy` 指向 `127.0.0.1:7897`
   （**该死代理未运行** → `ECONNREFUSED`）。解法与 Phase 84 §10.1 同：`--userconfig` 指向一份
   **不含代理**的临时 npmrc + `--registry=https://registry.npmmirror.com`，且**必须非沙箱**执行
   （沙箱内 npm install 被 `SIGTERM` 静默杀，无输出）。
   实测输出 `changed 48 packages in 2s`。

### 12.2 结果（实测）

| 检项 | 结果 |
|---|---|
| `frontend/src`（及全仓非 `node_modules` 源码）检索 | **零命中**（`md-editor-v3` / `MdEditor` / `@vavt`） |
| `frontend/node_modules/md-editor-v3` | **已删**（`@vavt/` 只剩一个空 scope 目录，无包） |
| `frontend/package-lock.json` | 该包条目**已剪除**（`md-editor-v3` 出现次数 **0**；`@vavt` 亦 0） |
| `vite build` 产物 | `dist/assets` 内**无** `md-editor` / `vavt` 相关 chunk |
| `docs/` 内的历史提及 | **刻意保留** —— `phase63-rich-text-fields.md` / `phase84-vditor-swap.md` /
  `frontend.md`（Phase 84 栏）是**历史记录**，描述「当时用了什么」，不该改写。 |
| 门禁 | tsc **0** ｜ lint **0 error / 3 warning**（基线）｜ vitest **80 files · 705 tests** ｜ `vite build` ✓ |

> 口径说明：「全仓检索只剩 `package-lock.json` 的历史条目」按**源码与依赖清单**理解 ——
> 实际 `npm install` 把 lockfile 条目也一并剪掉了（比预期更干净）。`docs/` 的历史引用不是
> 「引用点」，是档案。

---

## 13. Phase 114-C Step B：前端扩链 + 自写 `HtmlParagraph`（2026-10-14）

> 目标形态见 `docs/当前口径.md` **§5.5**。Step A 已落**后端**块级白名单（commit `5fa5ec8`）；
> 本步落**前端产出侧** —— 保证「屏幕所见 == 归档 PDF 所见」。

### 13.1 装了哪两个包

| 包 | 版本 | 作用 |
|---|---|---|
| `@tiptap/extension-text-align` | `^3.32.0` | 对齐（官方；`types:['paragraph']`、`alignments` **只三档**） |
| `@tiptap/extension-paragraph` | `^3.32.0` | 替换 `StarterKit` 内置段落，挂自写 `indent` / `lineHeight` |

（`npm install` 同 §12.1 的代理口径：临时无代理 npmrc + 直连 npmmirror + **非沙箱**。）

### 13.2 为什么必须自写段落扩展

`TextAlign` 只给 `renderHTML`（浏览器展示用），**没有** `renderMarkdown`；
`indent` / `lineHeight` 更是本仓自定义。官方 `Paragraph.renderMarkdown` **只返回段内文本** ——
块级属性会被**静默丢弃**（屏幕对、存回即丢）。故：

```
HtmlParagraph = Paragraph.extend({ addAttributes() { indent, lineHeight }, renderMarkdown() {...} })
```

**判空是硬约束**（与 §5.5 同）：`blockStyleDeclarations()` 返回空数组（默认 `indent 0` /
`lineHeight '1'` / 无对齐）时**不产出** `<p style>`，且**交回上游** `this.parent?.(node, helpers, context)` ——
**不是自己拼**，因为上游那一段含「连续空段落产 `&nbsp;`」的既有机制（DR-005 成因快照钉在它上面），
自己拼会把它弄丢。

### 13.3 ⚠️ 本步改了一条**旧守卫**（决策记录，非顺手改）

`RichTextEditor.spec.ts` 原有一条断言：**扩展链里不得出现 `textAlign`**（连同 `image` / `taskList` /
`taskItem`），立意在 114 迁移期**防 PDF 走样**。114-C 裁决**有意开放**块级对齐 → 该断言的**前提已被取代**。

改法是**加强、不是删除**：

- `textAlign` 从「禁用项」改为**正向约束** —— 断言它**在链里**，且 `options.alignments` **恰等于**
  `['left','center','right']`（`justify` 若溜进来会被这条**直接抓住**，而不是靠人看）；
- `image` / `taskList` / `taskItem` **仍禁**（真风险未变）。

`frontend/src/utils/tiptapToolbar.ts` 的对应说明同步改写（旧文案「align 仍然禁用」已不成立）。
工具栏的**段落入口**（`align-*` / `indent`）留到 **Step C**：届时把相关 id 从
`RICH_TOOLBAR_FORBIDDEN_IDS` 移出，`justify` **永久保留**。

### 13.4 临时探针实测（用完即删，19 例）

在正式门槛 `tiptapRichText.roundtrip.spec.ts` 之外另开**一次性** spec，打印 `out` / `norm` / `json`
肉眼核对块级往返，结论：

| 场景 | 实测 |
|---|---|
| 对齐三档 / 缩进三档 / 行距 `1.5`·`2` | 产出 `<p style="…">`，逐字往返一致 |
| 三者组合 | **一个**标签，声明顺序 `text-align` → `margin-left` → `line-height` |
| `line-height:1`（默认） | **不产**标签（判空生效，退化为「单倍」纯文本） |
| 越界值（`justify` / `40pt` / `3`） | 属性全丢、**退纯文本**、无字面泄漏 |
| `<p style="text-align:center">**粗**<u>下</u></p>` | 段内行内照常（`**粗**` 被转义为字面 —— 与 Step 5 已知行为一致，**非缺陷**） |

> 探针**已删除**；正式断言在 **Step D** 扩进共享语料门槛（往返 + 幂等）。

### 13.5 门禁实值（2026-10-14）

tsc **0** ｜ lint **0 error / 3 warning**（基线）｜ vitest **80 files · 705 tests**
（含本步改后的守卫）｜ `vite build` ✓ `2451 modules` in 25.8s。

