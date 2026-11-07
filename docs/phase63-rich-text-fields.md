# Phase 63：在线填报表单的结构化富文本（Markdown）字段

> 触发：用户 2026-10-05 提出的方案「**结论：不要逐张页面单独改**」——线上所有「在线填报」
> 页面最终都走同一个组件链，所以只需在**一处**给**平铺字段**接入富文本。
> 状态：**代码已改、门禁已过、未部署**（真机验收见 §5，需部署后执行）。

## 1. 结论先行

**不要逐张页面单独改。**

所有「在线填报」页面最终都走同一组件链：

```
views/FormFillView.vue  →  components/FormRenderer.vue  →  （按 field_type 分支渲染）
```

`FormFillView` 只负责取数、草稿、提交；真正把「字段配置 → 控件」映射出来的是
`FormRenderer.vue` 一处。所以：

- **改一处**（`FormRenderer` 里加一个 `v-else-if` 分支）→ 全部表单生效；
- 但**范围必须收紧**：只有**平铺字段**（`doc` / `rich` / `composite` 里的非矩阵、非附件字段）
  才启用富文本；**重复表行内单元格、学期表单元格、矩阵单元格一律不动**——
  单元格里塞富文本编辑器既没必要、也容易把 `{rows: [...]}` / `{cells: {...}}` 的结构
  写坏（保存的是结构而非字符串）。

### 1.1 启用范围

**第一批（13 张，本来就是长文本，必须启用）**

| 表号 | 表名 | 字段 key | 显示名 |
|---|---|---|---|
| 1 | S1-1 发展史 | `history` | 发展史 |
| 13 | S2-10 教师培养情况 | `plan_effect` | 培养计划与效果 |
| 16 | S3-2 课程建设规划 | `plan_effect` | 规划与效果 |
| 23 | S4-2 新教师试讲记录 | `record` | 试讲记录 |
| 24 | S4-3 新内容试讲记录 | `record` | 试讲记录 |
| 26 | S4-5 集体备课记录 | `content` | 备课记录 |
| 28 | S4-7 教学法活动记录 | `content` | 活动记录 |
| 39 | S4-17 教学任务书 | `task_book` | 任务书 |
| 40 | S4-18 同行专家评价制度 | `content_text` | 制度内容 |
| 42 | S4-20 教学检查记录 | `record` | 检查记录 |
| 43 | S4-21 教学检查总结 | `summary` | 总结 |
| 77 | S7-9 图书资料 | `plan` | 资料情况 |
| 78 | S8-1 教学改革规划 | `content_text` | 改革规划 |

**第二批（13 张，当前是单行 `text`，但内容属「制度/措施/规划/总结」）**

这些表**不改字段类型**（仍是 `text`），只加 `editor` 配置让渲染器走富文本；
字段 key 均为批量抽取的单列 `c1`。

| 表号 | 表名 | 字段 key |
|---|---|---|
| 22 | S4-1 试讲制度 | `c1` |
| 25 | S4-4 集体备课制度 | `c1` |
| 27 | S4-6 教学法制度 | `c1` |
| 29 | S4-8 教案书写制度及教案 | `c1` |
| 30 | S4-9 实习教案制度与实习教案 | `c1` |
| 31 | S4-10 教师授课通知制度 | `c1` |
| 33 | S4-12 教师授课质量评价制度 | `c1` |
| 36 | S4-14 听课制度 | `c1` |
| 38 | S4-16 教学任务书管理制度与任务书 | `c1` |
| 44 | S4-22 教学秩序检查制度 | `c1` |
| 46 | S4-24 毕业生评价制度 | `c1` |
| 51 | S4-25 考教分离制度 | `c1` |
| 84 | S9-1 教师奖惩制度 | `c1` |

合计 **26 张表 / 26 个字段**。

### 1.2 明确**不**启用富文本的地方

| 位置 | 理由 |
|---|---|
| 重复表行内单元格（table 的 `columns` 单元格） | 存的是 `{rows:[...]}` 结构，单元格应是短文本/数值 |
| 学期表（`semester_table`）单元格 | 同上 |
| 矩阵（`matrix`）单元格 | 同上，且可能带 `auto_compute` |
| 姓名 / 日期 / 编号 / 数字 / 下拉 / 单选 / 多选 / 附件 | 结构性短字段 |
| 审核退回原因输入框 | 不是表单字段，且应保持纯文本（便于日志与通知） |
| 项目/组织/角色的短元数据 | 短字段 |
| 档案说明 | 已在 `ArchivesView.vue` 里是富文本，不动 |

## 2. 技术方案

### 2.1 复用 `md-editor-v3`，不换 Word 式所见即所得

前端已装 `md-editor-v3@7.1.0`（档案说明在用）。本 Phase 直接复用：

- 编辑态 → `<MdEditor>`（受限工具栏，**关掉图片上传**）；
- 只读态 → `<MdPreview>`（**不是**把 `MdEditor` 设 `disabled`——那样工具栏还在、只是灰掉，
  既占地方又容易被误认为可编辑）。

能力范围 = **结构化富文本**：标题、粗体/斜体/删除线、有序/无序列表、引用、链接、
表格、代码块。**不做** Word 式排版（字号/颜色/分栏/首行缩进）——第一阶段不做，
真要做是另一条路（富文本 HTML 存库 + 白名单清洗 + PDF 端映射）。

### 2.2 数据结构：不加 `field_type=rich`，只用 `options.editor`

**关键决策**：不新增 `field_type`，只在字段的 `options` JSONB 里加一个键：

```json
{ "editor": "markdown" }
```

理由：

1. 避免动数据库的 `field_type` 取值约束（`CHECK` / 枚举）；
2. 避免和既有 `FormType.RICH`（表类型 rich）撞名——两个 `rich` 语义不同，
   混在一起后来人一定看错；
3. 内容**仍是字符串**（Markdown 源文本）→ 老的纯文本数据天然兼容、**无需数据回填**；
4. 纯配置，**逐表启用、随时可回退**（回退就是删掉这个键，数据不动）。

前端判定唯一口径：

```ts
const RICH_EDITOR = 'markdown'
const isRichField = (f: FormFieldDef) => (f.options ?? {}).editor === RICH_EDITOR
```

### 2.3 为什么 PDF 端不用 `markdown` + `beautifulsoup4`

原方案建议后端加 `markdown` + `beautifulsoup4` 两个依赖，把 Markdown 先转 HTML、
再解析 HTML 成 DOCX。**实际实施改为自写极简 Markdown 解析器，直出 python-docx**：

| 项 | `markdown` + BS4 两步 | 自写解析直出 DOCX（采用） |
|---|---|---|
| 依赖 | +2 个第三方包 | **0** 新增 |
| 安全 | Markdown 允许内嵌原始 HTML → 必须白名单清洗，漏一个标签就是 XSS/DOCX 注入 | **没有 HTML 中间态**，`<script>` 天然当纯文本渲染 |
| 可控性 | 转换器行为随版本变 | 行为完全自持，测试可钉死 |
| 代价 | — | 支持的语法集固定（本 Phase 够用） |

支持语法（与前端工具栏一一对应）：`#~######` 标题、段落、`**粗**`/`*斜*`/`~~删~~`
（含嵌套，如 `**a *b* c**`）、`-`/`*`/`+` 无序列表、`1.` 有序列表、`>` 引用、
`---` 分隔线、围栏代码块 ```、`| a | b |` 表格、行内 `` `code` ``、`[文本](url)`（丢 URL 只留文本）。

## 3. 具体实施

### 3.1 `frontend/src/components/RichTextField.vue`（新增）

可复用的富文本字段包装组件：`editable` 决定渲染 `MdEditor` 还是 `MdPreview`。

```ts
const TOOLBARS: ToolbarNames[] = [
  'bold','italic','strikeThrough','-','title','-',
  'unorderedList','orderedList','quote','-','link','table','code',
]
```

要点：
- `modelValue` ↔ `update:modelValue`，`null` 归一为 `''`（后端可能给 `null`）；
- `noUploadImg`（关图片上传）——**否则 base64 会塞进表单 JSON**，撑爆 `archive_form_data`
  且 PDF 端渲染不了；
- 默认高 `360px`、宽 `100%`；`previewTheme="github"`；
- `editorId` 可由调用方指定（`rich-${field.key}`），保证同一页多字段 id 不撞。

### 3.2 `frontend/src/components/FormRenderer.vue`（修改）

只加一个分支，且**插在 `date` 之后、`textarea` 之前**：

```ts
const richFieldKeys = computed(
  () => new Set(flatFields.value.filter(isRichField).map((f) => f.key)),
)
```

```html
<RichTextField
  v-else-if="richFieldKeys.has(field.key)"
  :editor-id="`rich-${field.key}`"
  :model-value="(fieldValue(field) as string | null) ?? ''"
  :editable="editable"
  @update:model-value="(v: string) => setFieldValue(field, v)"
/>
```

**用 `flatFields` 而不是 `fields`** 是范围铁律的技术落点：`flatFields` 已排除重复表/矩阵
行内字段，所以单元格结构上不可能走到富文本分支（`FormRenderer.spec.ts` 有专门用例钉死）。

### 3.3 `backend/scripts/seed_forms.py`（修改）

- 新增 `RICH_OPTIONS` / `_rich()` / `RICH_FIELDS_BATCH_1` / `RICH_FIELDS_BATCH_2`
  / `RICH_FIELD_KEYS` / `with_rich_editor(form_no, fields)`；
- 在 `SEED_FORM_FIELDS.update({**FORM_FIELDS_GENERATED, **CURATED_FORM_FIELDS})` 之后，
  **按列表对象身份（`id()`）缓存**地套用 patch：

```python
_patched_by_identity: dict[int, list[dict[str, Any]]] = {}
for _form_no, _fields in list(SEED_FORM_FIELDS.items()):
    _cache_key = id(_fields)
    if _cache_key not in _patched_by_identity:
        _patched_by_identity[_cache_key] = with_rich_editor(_form_no, _fields)
    SEED_FORM_FIELDS[_form_no] = _patched_by_identity[_cache_key]
```

> **为什么必须按身份缓存**：表 23/24（试讲记录）等**共用同一个列表对象**，
> 旧测试 `test_curated_fields_survive_batch_merge` 断言 `SEED_FORM_FIELDS["23"] is SEED_FORM_FIELDS["24"]`。
> 天真的 `{t: with_rich_editor(t, f) for t, f in ...}` 每张表都会 `[...]` 造出新列表，
> **打断别名关系**，旧测试立刻红。按身份缓存 → 同一对象只 patch 一次、保持别名。

- `seed_forms()` 里对**已存在**的字段行做幂等 patch：
  `row.options = {**(row.options or {}), "editor": wanted}` → 重复跑种子也安全。

### 3.4 `backend/migrations/versions/0050_rich_text_fields.py`（新增数据迁移）

- `revision="0050_rich_text_fields"`，`down_revision="0049_project_form_reconcile"`；
- `RICH_FIELD_TARGETS: dict[str, tuple[str, ...]]`（26 张表 → key 元组，与 seed 同真源）；
- **必须按「表号 + 字段 key」更新**，不能只按 key：`content` / `record` / `c1` /
  `plan_effect` 等 key 在多张表重复，只按 key 会**误伤别的表**；
- `upgrade()` → jsonb 合并写 `editor='markdown'`；`downgrade()` → `options - 'editor'`；
- 幂等：`upgrade` 带 `COALESCE(options->>'editor','') IS DISTINCT FROM :editor` 守卫；
  `downgrade` 带 `options ? 'editor'` 守卫；找不到的行直接跳过。

```sql
-- upgrade（逐 (form_no, key)）
UPDATE archive_form_field AS f
   SET options = COALESCE(f.options, '{}'::jsonb) || jsonb_build_object('editor', :editor)
  FROM archive_form_version AS v
  JOIN archive_form AS af ON af.id = v.form_id
 WHERE f.version_id = v.id
   AND af.form_no = :form_no
   AND f.key = :key
   AND COALESCE(f.options ->> 'editor', '') IS DISTINCT FROM :editor;
```

### 3.5 `backend/app/services/form_pdf_service.py`（修改）

`_add_flat_fields` 里：标签加粗后

```python
if is_markdown_field(field):
    _add_markdown(doc, raw or "—")
else:
    ...  # 原逻辑：按换行拆段落
```

新增（均在 `__all__` 暴露 `is_markdown_field`）：

| 函数 | 职责 |
|---|---|
| `is_markdown_field(field)` | `field.options.get("editor") == "markdown"` |
| `_set_paragraph_font(p, name)` | 统一字体（代码块等用等宽） |
| `_split_inline(text)` | **单趟、非递归**的行内切分：取「最早出现的标记」切一段，其余递归进同一函数处理，从而天然支持嵌套（`**a *b* c**` → b 同时带粗+斜），且不产生指数回溯 |
| `_add_inline_runs(p, text)` | 按 `_split_inline` 结果写 run（粗/斜/删/行内码/链接） |
| `_split_table_row(line)` | 按 `|` 切表格行（跳过首尾空段） |
| `_add_markdown_table(doc, rows)` | 表头 + `Table Grid` + 数据行 |
| `_add_code_block(doc, lines)` | 等宽字体段落 |
| `_add_markdown(doc, text)` | 块级主循环：围栏代码 → 表格 → 标题 → 分隔线 → 引用 → 有序列表 → 无序列表 → 普通段落 |

> **踩坑记录**：主循环里「有序/无序列表」两分支**必须写成两个独立的 `if ... is not None:`
> 并各自 `continue`**。写成 `if ordered is not None or unordered is not None:` +
> 三元表达式时，mypy 无法收窄 `unordered` 的 `Optional` → 多出 1 条 `union-attr`
> （基线 19 → 20）。拆成两个分支后回到 **19**（基线不变）。

### 3.6 `frontend/src/views/ConfigCenterView.vue`（修改）

`optionSummary(field)` 的非矩阵分支里追加：

```ts
if (options.editor === 'markdown') parts.push('编辑器：结构化富文本')
else if (options.editor) parts.push(`编辑器：${options.editor}`)
```

并把 `editor` 从「其余键 JSON 追加」里排除（否则会重复显示）。
矩阵分支不动。

## 4. 测试

### 4.1 后端 `tests/test_phase63_rich_text.py`（新增 10 条，均不依赖 PostgreSQL）

| 用例 | 断言 |
|---|---|
| `test_split_inline_plain` | 纯文本 → 单段、无标记 |
| `test_split_inline_marks` | 粗/斜/删/行内码各自成段且标记去除 |
| `test_split_inline_nested_bold_italic` | `**a *b* c**` → `b` 同时含 bold+italic |
| `test_split_inline_link_keeps_text_drops_url` | `[文本](url)` → `文本`，URL 不出现 |
| `test_render_blocks_into_docx` | 标题/列表/引用/代码/表格各就位；DOCX 文本里**没有**残留 `#` / `**` / ```` ``` ```` |
| `test_render_plain_field_keeps_legacy_behaviour` | 未启用 editor 的字段仍按旧逻辑（原文保留） |
| `test_is_markdown_field` | 判定口径 |
| `test_render_docx_bytes_end_to_end` | 端到端产出非空 docx |
| `test_html_rendered_as_plain_text` | `<script>alert(1)</script>` 当纯文本，不进样式/不报错 |
| `test_rich_targets_cover_two_batches_and_exclude_cells` | 26 张表被覆盖；rich **绝不**落到重复表的 `c2...` 字段 |

### 4.2 前端

- `RichTextField.spec.ts`（新增 3 条）：mock `md-editor-v3`；
  `editable=true` → `MdEditor`、`false` → `MdPreview`；工具栏含 `bold`/`title`/`orderedList`/`table`
  且**不含** `image`；`noUploadImg === true`；`style.height === '360px'`；
  v-model 回传；`null → ''`。
- `FormRenderer.spec.ts`（+5 条，共 10）：富文本平铺字段渲染 `MdEditor`；
  非 markdown 平铺字段仍 `textarea`；**重复表行内单元格不渲染 `MdEditor`**；
  **矩阵单元格不渲染 `MdEditor`**；只读态渲染 `MdPreview`。

## 5. 门禁（2026-10-06）

| 项 | 结果 |
|---|---|
| 后端 ruff | 全绿 |
| 后端 mypy | **19**（与基线一致，新增 0） |
| 后端 pytest | **648 passed** + 9 条本机无 PG 环境红 + 10 skipped |
| `alembic heads` | 单头：`0050_rich_text_fields (head)` |
| 前端 vue-tsc | 0 |
| 前端 eslint | 0 |
| 前端 vitest | **38 files · 206 tests** |
| 前端 build | 成功 16.35s |

## 6. 真机验收（**待部署后执行**；本机无 PostgreSQL / 无 `DEPLOY_PWD`，未执行）

> 部署：`make_deploy_package.py` → 上传解包 → `up -d --build backend worker beat frontend`
> → **★ `docker compose restart nginx`** → `alembic upgrade head` → `home/health 200`。

1. **工具栏与预览**：打开任一启用表（如 S1-1 发展史），字段应是**富文本工具栏**
   （粗体/标题/列表/引用/链接/表格/代码），**无图片按钮**；下方有预览区。
2. **持久化**：写入含「标题 + 列表 + 粗体 + 表格」的内容 → 保存 → 刷新 → 内容与格式都在。
3. **只读态**：审核页/只读页应显示**已排版内容**（标题是标题、列表是列表），
   而不是 `#` `**` 原始标记。
4. **纯文本兼容**：未启用富文本的表（如带重复表的表、任意其他表）填法与显示**完全不变**。
5. **单元格未被替换**：带重复表/矩阵的表，行内单元格仍是**输入框**，不是富文本编辑器。
6. **PDF**：归档后生成 PDF，版式正常——标题呈标题样式、列表有项目符号、表格有边框、
   代码块等宽；无残留 Markdown 标记。
7. **草稿与快捷键**：未保存提示、Ctrl+S、草稿保存仍工作。
8. **迁移**：`alembic upgrade head` 后，
   `SELECT af.form_no, f.key FROM archive_form_field f JOIN archive_form_version v ON v.id=f.version_id JOIN archive_form af ON af.id=v.form_id WHERE f.options->>'editor'='markdown' ORDER BY af.form_no;`
   应返回 **26** 行（表号与 §1.1 清单一致）；`downgrade` 后该查询返回空且 `options` 里不再有 `editor`。

## 7. 风险与边界

| 项 | 说明 |
|---|---|
| 老数据 | 内容仍是字符串，老的纯文本**原样显示**（`MdPreview` 对无标记文本就是段落），无需回填 |
| 回退 | 删 `options.editor` 即回退到普通 `textarea`，**数据不动**（`downgrade()` 就干这个） |
| 富文本能力上限 | 仅结构化语法；Word 式排版不在本 Phase（另开一条路） |
| 单元格 | 结构性排除（靠 `flatFields` 过滤，非"约定"，有测试钉死） |
| 未改的东西 | 未新增 `field_type`、未动表结构/字段类型约束、未改接口路由、未动审核退回原因与项目说明 |
| 线上测试档案 155 | 表 1 / S1-1，**未填写、未提交**。后续如需删除**需用户明确确认**，本 Phase 不处理 |
