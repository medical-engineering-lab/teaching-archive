# Phase 84：富文本编辑器全量替换 md-editor-v3 → Vditor

> 落档日期：2026-10-07 | 来源：用户"换个更好的富文本编辑器…所有的都改换成 Vditor"
> 状态：**已实施（2026-10-07，未部署；等用户验 PDF 对比）** | **无数据库迁移**、**后端零改动** | 实施记录见 §10

## 0. 一句话

把**所有** `md-editor-v3` 的用法换成 **Vditor**（编辑态 `wysiwyg` 所见即所得 / 只读态 `preview`），
**抽一个统一入口 `RichTextEditor.vue`** 供 `RichTextField` 与 `ArchiveDetailDrawer` 复用；
**存储仍是 Markdown**、**`form_pdf_service` 白名单解析器一行不动**。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 改变编辑界面（现在"左写右预览"+手写 Markdown 表格） | ✅ 换 **Vditor wysiwyg**（所见即所得 + 表格可视化编辑） |
| 2 | **所有的**都换成 Vditor | ✅ 覆盖全部 `md-editor-v3` 引用点（见 §2） |
| 3 | 不想动存储/后端 | ✅ 产出仍是 **Markdown**；后端与 PDF 渲染**不变** |
| 4 | 防"同源复制" | ✅ **抽 `RichTextEditor.vue`** 统一封装（两处都用它，不各写一套） |

## 2. 替换点清单（全仓 `md-editor-v3` 引用）

| 文件 | 现在 | 改成 |
|---|---|---|
| `components/RichTextField.vue` | `MdEditor`（编辑）+ `MdPreview`（只读）+ `import 'md-editor-v3/lib/style.css'` | 用 **`RichTextEditor`**（编辑态 `wysiwyg` / 只读态 `preview`）+ `import 'vditor/dist/index.css'` |
| `components/ArchiveDetailDrawer.vue` | `import { MdEditor } from 'md-editor-v3'`（编辑信息弹窗内的富文本） | 改用 **`RichTextEditor`**（统一入口） |
| `components/RichTextField.spec.ts` | `vi.mock('md-editor-v3', …)` | mock `vditor`；断言：编辑态渲染编辑器 / 只读态渲染预览 / **工具栏=白名单** |
| `components/ArchiveDetailDrawer.spec.ts` | 同上 mock | 同上 |
| `components/FormRenderer.spec.ts` | 断言 `findComponent({ name:'MdEditor' })` 不存在 | 断言 **Vditor 不渲染**（重复表/矩阵单元格**仍不用**富文本 —— 这条口径必须保住） |
| `package.json` | `md-editor-v3` | 加 **`vditor`**；**先并存灰度一轮**，确认无引用后再删 `md-editor-v3` |

> 实施时先 `grep -rn "md-editor-v3" frontend/src` 拿到**当前完整清单**（不照抄本表，行号/文件会漂）。

## 3. 统一入口 `components/RichTextEditor.vue`（新建）

```ts
props: {
  modelValue: string | null | undefined
  mode?: 'wysiwyg' | 'preview'          // 默认 wysiwyg；只读态传 preview
  height?: string                        // 默认 '360px'
  editorId?: string                      // 同页多实例唯一 id
}
emits: { 'update:modelValue': [value: string] }
```
- 内部：编辑态 `new Vditor(el, { mode: 'wysiwyg', value, height, toolbar: RICH_TOOLBAR, cdn, cache: { enable: false }, input })`
- 只读态：**走静态方法 `Vditor.preview(el, markdown, { mode: 'light', cdn, ... })`**。
  ⚠️ **实施更正**：Vditor 的 `IOptions.mode` **只有** `wysiwyg | ir | sv`（无 `preview`），
  本期自定的 prop `mode: 'wysiwyg' | 'preview'` 内部**映射**到这两种实现；
  「禁用编辑器」会露出工具栏，故只读必须用 `Vditor.preview`（产物无工具栏）。
- 卸载时 `v.destroy()`；`editorId` 保证同页多字段唯一 —— **实施期修了历史潜伏 bug**：
  原兜底计数器写在 `<script setup>` 里（每个实例各跑一遍 → 每次都从 1 开始），
  同页多字段会**撞同一个 id**（线上因 `FormRenderer` 显式传 `editor-id` 才没暴露）；
  现抽到模块级 `@/utils/richTextId`（`nextRichTextEditorId(prefix)`）。
- **`cache: { enable: false }`**：不要让 Vditor 走 localStorage 草稿，避免与表单自身的"未保存保护"打架
- **`cdn` 必须指向自托管目录**（见 §9 风险 4）：Vditor 运行时按 `${cdn}/dist/js/...` 去拉
  `lute` / `hljs` / `i18n` / `icons`，**默认是 `unpkg.com`**。

## 4. 硬约束：工具栏白名单（唯一一条不能破的）

`RICH_TOOLBAR`（`frontend/src/utils/richToolbar.ts`）**只开**：
```
bold · italic · strike · headings · list · ordered-list · quote · link · table · code · inline-code · line
```
**绝不开**：`underline · font · font-size · color · align · indent`（另含 `outdent` / `br` / `check` /
`emoji` / `upload` / `insert-image` / `insert-video`，理由同类）
> 这些产出 HTML / 非标准 Markdown，后端 `form_pdf_service` 的自研白名单解析器会把它们当**纯文本**写进 DOCX
> → 屏幕好看、**归档 PDF 走样**。（现在 `md-editor-v3` 不开 underline 也是同一原因，换 Vditor 后继续保持。）

> ⚠️ **实施期两处更正（相对本节初稿）**：
> 1. 初稿写的 `headling` 是**笔误** —— Vditor 的真实工具项叫 **`headings`**（实测 `dist/index.js` 的
>    `Constants.EDIT_TOOLBARS`；`headling` 零命中）。按真实 key 写，否则该按钮被 Vditor **静默忽略**。
> 2. 初稿正文只列 11 项，但 §5/§8 验收明确要求「**行内代码**」；Vditor 的 `code` 是**代码块**，
>    行内代码是 **`inline-code`** —— 后端 `_INLINE_CODE = re.compile(r"`([^`]+)`")` **原生支持**，
>    产物是标准 Markdown（反引号）、**无 PDF 风险**，故一并开启（白名单共 12 项）。
>
> 另外实测：**Vditor 4.0.0 根本没有 `underline` 这个工具项**（`EDIT_TOOLBARS` 里也没有），
> 初稿担心的 `underline` 在 Vditor 上不存在；`font` / `font-size` / `color` / `align` 亦非其内置项。
> 白名单仍是**必须的**——它挡住的是后人「顺手加一个」（含 Vditor 的 `indent` / `outdent` / `check` /
> `br` / `upload` 等真实存在、且会让 PDF 走样的项），并由单测钉死。

## 5. 验证（唯一必须做的功能验收）

1. 造一条含 **表格 + 有序/无序列表 + 引用 + 粗体/斜体/删除线 + 链接 + 行内代码** 的内容
2. **保存 → 生成归档 PDF → 逐项对比**：表格成表、列表成列表、引用成引用、链接只留文字（与现有解析器口径一致）
3. 只读态（审核查看 / 详情预览）渲染与编辑态一致
4. 回归：`FormRenderer` 里**重复表 / 矩阵单元格不用富文本**

## 6. 明确不改的（边界）

| 项 | 说明 |
|---|---|
| 存储 | 仍 **Markdown 字符串**（Vditor `getValue()` 出 Markdown） |
| 后端 | `form_pdf_service` 的白名单解析器**一行不动** |
| 数据库 | **无迁移**；老纯文本数据照旧按普通段落显示 |
| 其它 | 表格类结构化字段（`matrix` / `repeating` / `table`）**不并入富文本** |

## 7. 测试与门禁

**测试**
- `RichTextEditor.spec.ts`（新）：编辑态/只读态渲染、`update:modelValue` 事件、**工具栏等于白名单常量**、卸载时 destroy
- 三个既有 spec 的 mock 从 `md-editor-v3` 换到 `vditor`
- 后端：**无需新增**（PDF 渲染器未改）；但 §5 的 PDF 对比必须人工跑一次

**门禁（本机 `npm run` 被沙箱拦 `wsl.exe`）→ 用仓库根 `fe_gate.cjs`（内含 `cwd=frontend`）**

```bash
cd /d/work/jaioxuedangan && node fe_gate.cjs tsc      # exit=0
cd /d/work/jaioxuedangan && node fe_gate.cjs lint     # exit=0
cd /d/work/jaioxuedangan && node fe_gate.cjs vitest   # 56 files / 396 passed
```

**实测结果（2026-10-07）**：`tsc` 0 错 / `lint` 0 错 / `vitest` **56 文件 · 396 例**全过
（386 → 396：新增 `RichTextEditor.spec.ts` 9 例、`RichTextField.spec.ts` +1 例）。
**后端零改动**（`form_pdf_service` 一行未动）→ 不跑 ruff/mypy/pytest。
**未跑 `vite build`**：产物 hash 与 dist 清理属部署环节（见 memory：沙箱批量删除守卫会挂死），
留到「用户验完 PDF、确认部署」时与镜像重建一起做。

> ⚠️ 新增 `public/vditor/**`（自托管运行时资源）后，`eslint .` 会把第三方压缩 JS 也扫进来
> → 已在 `eslint.config.js` 的 `ignores` 补 **`public/**`**（静态资源非本项目源码）。

## 8. 端到端验收

1. 打开维护档案填报页：富文本区 = **所见即所得单栏**（不再左写右预览），**表格可视化编辑**（加行/列）
2. 输入含表格/列表/引用的内容 → 保存 → 生成 PDF → **表格成表、列表成列表**（不出现 `| Column |` 之类的裸语法）
3. 只读态（教师查看已归档 / 审核查看）渲染正常，且**无工具栏**
4. 同一页面多个富文本字段**互不串内容**（`editorId` 唯一）
5. 回归：重复表 / 矩阵单元格仍用原控件（`FormRenderer`）
6. `grep -rn "md-editor-v3" frontend/src` **零命中**（灰度一轮后再删依赖）

## 9. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | Vditor 的 Markdown 产出与现有白名单**可能有细微差异**（如表格对齐行、列表缩进）→ §5 的 PDF 对比是**必做项**，不能只看界面 |
| 风险 2 | Vditor 体积略大于 md-editor-v3 → 走懒加载分块（现状已是路由/组件级懒加载），注意别引入全局 import |
| 风险 3 | 两处（`RichTextField` / `ArchiveDetailDrawer`）必须都走 `RichTextEditor`，**不要各 new 一个 Vditor**（否则工具栏/只读态又会漂移） |
| **风险 4（初稿漏项，实施期已处理）** | **Vditor 运行时资源默认走 `unpkg.com` CDN**：`lute` / `hljs` / `i18n` / `icons` 按 `${cdn}/dist/js/...` 动态 `<script>` 加载。**内网/离线部署会静默失效**（编辑器起不来）→ 已**自托管**：`node_modules/vditor/dist` 的运行时子集（`css/` `images/` `js/{lute,i18n,icons,highlight.js}`，**5.13 MB**）拷到 `frontend/public/vditor/dist`，组件内 `cdn = BASE_URL + 'vditor'`。（Vditor 会依 `cdn` **自动推导**内容主题路径，无需手传 `theme`。） |
| **风险 5（实施期发现并修复）** | `editorId` 兜底计数器原在 `<script setup>` 内 → **每个实例都从 1 开始**，同页多字段撞 id（§8 验收 #4 会失败）。已抽模块级 `utils/richTextId.ts`。 |
| **风险 6（部署提示）** | 本机 `~/.npmrc` 配了 `proxy=127.0.0.1:7897`，该代理**未运行** → `npm install` 直接 `ECONNREFUSED`。装包需 `--userconfig` 指向一份**不含代理**的 npmrc（或先起代理）。 |
| 不做 | 不引入字体/字号/颜色（那是换 HTML 编辑器 + 改 PDF 渲染 + 装服务器字体三件事，另立项） |

## 10. 实施记录（2026-10-07，本会话）

> 口径：**仅实施、不部署**；**无迁移、后端零改动**；门禁全绿后停下，等用户做 §5 的 PDF 对比再部署。

### 10.1 依赖

- `npm install vditor --save` → **`vditor@^4.0.0`** 入 `dependencies`；`md-editor-v3@^7.1.0` **保留不删**（灰度一轮）。
- 装包踩坑：本机 `~/.npmrc` 里 `proxy` / `https-proxy` 指向 `127.0.0.1:7897`，该代理**未运行** →
  `npm install` 直接 `ECONNREFUSED`；沙箱内所有出网亦被拦。解法：`--userconfig` 指向一份**不含代理**的
  临时 npmrc + `--registry=https://registry.npmmirror.com`，**非沙箱**执行（直连 443 实测可通）。

### 10.2 源码（`frontend/`）

| 文件 | 改动 |
|---|---|
| `src/utils/richToolbar.ts` | **新建**：`RICH_TOOLBAR`（12 项白名单）+ `RICH_TOOLBAR_FORBIDDEN`（禁用集，供单测断言无交集） |
| `src/utils/richTextId.ts` | **新建**：模块级序号 `nextRichTextEditorId(prefix)`（修 `editorId` 撞号潜伏 bug） |
| `src/components/RichTextEditor.vue` | **新建**：统一入口（wysiwyg = `new Vditor`；preview = `Vditor.preview`；`cache:{enable:false}`；`cdn` 自托管；卸载 `destroy()`） |
| `src/components/RichTextField.vue` | 改用 `RichTextEditor`（编辑 `wysiwyg` / 只读 `preview`）；删 `md-editor-v3` import 与本地 `TOOLBARS` |
| `src/components/ArchiveDetailDrawer.vue` | import 与模板（编辑信息弹窗「说明」）改用 `RichTextEditor` —— **与上面共用同一实现** |
| `eslint.config.js` | `ignores` 增 **`public/**`**（自托管第三方资源不参与 lint） |
| `public/vditor/dist/**` | **新增自托管资源**（5.13 MB）：`index.css` + `css/` + `images/` + `js/{lute,i18n,icons,highlight.js}`（其余 mermaid/katex/mathjax 等未用到的**不拷**） |

### 10.3 测试（`frontend/`）

| 文件 | 改动 |
|---|---|
| `src/test-utils/vditorStub.ts` | **新建**：`vditor` 替身（记录实例 options / preview 调用 / 销毁标志），各 spec 共用 |
| `src/components/RichTextEditor.spec.ts` | **新建**：9 例（编辑/只读渲染、工具栏=白名单且与禁用集无交集、`cache.enable=false`、cdn 非 unpkg、空值归一、输入回传、外部改值同步、卸载 destroy） |
| `src/components/RichTextField.spec.ts` | 重写：mock 换 `vditor`；编辑态 `.vditor-stub` / 只读 `.vditor-preview-stub`；高度默认 360px；`editorId` 透传 + 兜底**同页唯一** |
| `src/components/FormRenderer.spec.ts` | mock 换 `vditor`；断言由 `MdEditor/MdPreview` 改为 `RichTextField` + `.vditor-stub` / `.vditor-preview-stub`（重复表 / 矩阵**仍不**启用富文本） |
| `src/components/ArchiveDetailDrawer.spec.ts` | mock 换 `vditor` |

### 10.4 实施期与方案的偏差（3 处）

1. **工具栏**：`headling` → **`headings`**（笔误）；并**新增 `inline-code`**（§5/§8 验收要求行内代码，
   后端 `_INLINE_CODE` 原生支持）。白名单共 12 项。
2. **只读实现**：Vditor **无** `mode:'preview'` → 改用静态 **`Vditor.preview(el, md, …)`**。
3. **自托管 CDN**（初稿漏项）：Vditor 运行时默认从 `unpkg.com` 拉 `lute/hljs/…`，内网会失效 →
   拷运行时子集到 `public/vditor/dist`，组件传 `cdn = BASE_URL + 'vditor'`。

另修 1 个**历史潜伏 bug**：`editorId` 兜底计数器写在 `<script setup>` 内 → 每实例从 1 开始、同页撞 id。

### 10.5 门禁结论

- 前端：`fe_gate.cjs tsc` **exit=0** / `lint` **exit=0** / `vitest` **56 files · 396 passed**。
- 后端：**零改动**（`form_pdf_service` 白名单解析器一行未动）→ 未跑 ruff/mypy/pytest。
- `grep -rn "md-editor-v3" frontend/src` → **零命中**（`package.json` 暂留依赖，灰度一轮后再删）。
- **未部署**；`vite build` 未跑（留到部署环节，避免沙箱 dist 批量删除守卫）。
