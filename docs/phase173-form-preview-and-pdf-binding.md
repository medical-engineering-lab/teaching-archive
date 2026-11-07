# Phase 173：表单结构 v2 与 PDF 模板绑定整改

> 基线：`dee395f`（含 `18deadf` fix(maintenance): type config-options response to prevent 500）。
> 本阶段**不改**权威源 `教学档案纵表格式(85).docx`、不改历史 v1 字段与历史 PDF、不清理测试数据、
> 不动 Phase 171/172 配置器状态逻辑。

## 0. 一句话结论

配置中心「预览」当前暴露的是**技术实现**（字段标识、配置说明、必填、JSON 片段），PDF 则是
**原模板 + 合成页**两套内容拼在一起。本阶段把「用户看到的东西」和「系统配置」拆开：
预览只说人话，PDF 只填原模板；填不进去就**整份重画**，绝不叠加。

## 1. 四个真问题

| # | 现象 | 根因 | 归属批次 |
|---|---|---|---|
| 1 | 预览弹窗读不懂：字段标识 / 配置说明 / 必填 / `{"editor":"markdown"}` | 预览直接暴露 `archive_form_field` 的内部列 | 批次 1、2 |
| 2 | 填写提示被当成字段名：「创建、发展、主要大事迹」「制度、措施」 | DOC 类表把源表框内提示语直接配成 `label` | 批次 3 |
| 3 | PDF 标题重复、内容重复、空白 P2 | `build_form_docx_bytes` 在**已加载模板**上追加合成标题 + meta + 字段 + footer | 批次 5 |
| 4 | 表 23/24 在线字段比源表少 7 项 | 字段集按「合并格布局复杂，先给最小集」配置 | 批次 4 |

## 2. 数据设计（不新增字段列）

复用 `archive_form_field.options` JSONB，新增三个约定键：

```json
{
  "editor": "markdown",
  "ui_hint": "从创建、发展、主要大事迹等方面填写",
  "pdf_label_mode": "hidden",
  "pdf_binding": { "table_index": 0, "row": 0, "column": 0, "mode": "replace_cell_content" }
}
```

- `ui_hint`：**只**在填写页/预览页显示，永不进 PDF；
- `pdf_label_mode`：`show`（默认，正式字段标题）/ `hidden`（提示语，PDF 不打印标题）；
- `pdf_binding`：该字段写到模板的哪个单元格。`mode` 取值：
  - `replace_cell_content`：清空单元格后写正文（**提示语就是这样被清掉的**）；
  - `append_cell_content`：保留单元格已有文字，追加正文；
  - `matrix_cell`：`row`/`column` 是矩阵**表体左上角**，按 `options.rows/columns` 顺序铺；
  - `row_table`：`row` 是表体首行，按 `options.columns` 顺序逐行写 `content.rows`。

`archive_form_version` 新增 **`layout_options` JSONB（默认 NULL）**：

```json
{
  "render_mode": "template_fill",
  "fallback": "synthetic_only",
  "meta": { "year_label": {"paragraph": 1, "prefix": "学年："} }
}
```

迁移 `0060_form_layout_options`：`ADD COLUMN layout_options JSONB`，默认 NULL，
历史行零影响（NULL 时按 `render_mode=template_fill` / `fallback=synthetic_only` 处理）。

## 3. 批次 1：通用预览弹窗可读化

文件：`frontend/src/views/ConfigCenterView.vue`

- 弹窗标题 = **表名**（不再是固定「表格预览」）；
- 顶部一行：`表 23 · S4 教学建设 · 固定信息 + 富文本记录`（表号 · 主题 · **普通类型说明**）；
- 「普通类型说明」把 `form_type` 翻成人话（见 §3.1），不再出现 `repeating`/`composite` 字面量；
- 删除：**字段标识**列、**配置说明**列、**必填**列、`optionSummary()` 的 `JSON.stringify` 兜底；
- 「字段构成」→「**需要填写的内容**」，列 = 序号 / 名称 / 填写方式 / 提示；
  - 填写方式 = `文本` / `多行文本` / `日期` / `数字` / `下拉` / `矩阵（3 行 × 4 列）`；
  - 提示 = `options.ui_hint`（没配就留空，不显示 JSON）；
- 「空表 PDF」→「**空白表样式**」；PDF 拿不到时给中性提示（不再是红色 error 大标题），
  并保留下方的在线表单预览 —— 没装 LibreOffice 的机器也能看清这张表长什么样。

### 3.1 普通类型说明

| form_type | 说明文案 |
|---|---|
| `doc` | 整篇文字，一张空白书写框 |
| `repeating` | 表格，可增删多行 |
| `semester_table` | 学期业务表，每学期一份 |
| `rich` | 固定信息 + 大段文字记录 |
| `matrix` | 统计表格，按行列填数 |
| `composite` | 多个区块组合 |

## 4. 批次 2：`FormRenderer` 只读预览模式

文件：`frontend/src/components/FormRenderer.vue`

新增 `preview?: boolean`（默认 `false`），与 `editable` **正交**：`editable=false` 是"有数据但不能改"，
`preview=true` 是"空表长什么样"。

| 表型 | 预览行为 |
|---|---|
| `repeating` / `semester_table` | 固定 1 个空行；**无**「新增一行 / 删除 / 共 N 行」 |
| `doc` | 字段名 + `ui_hint` 灰字 + 只读大文本区（`placeholder="（此处填写…）"`→ 改用静态空框） |
| `rich` | 短字段（text/number/date/select）单行排列，`textarea` 独占整行；不渲染加号/删除 |
| `matrix` | 按 `options.rows/columns` 生成空矩阵，全部只读，计算格正常置灰 |
| `composite` | 按字段顺序：矩阵区块、平铺字段混合，**保序**不掉块 |

要点：预览态**不显示必填星号**（用户看的是表长什么样，不是填写校验）。

## 5. 批次 3：提示语字段修正（清单 17 张 + 审计补出的表 55）

原则：`label` 用与表名对应的**正式名称**，原提示语进 `ui_hint`，`pdf_label_mode=hidden`，
`pdf_binding` 指向该表唯一的 1×1 书写框。

| 表号 | key | 原 label（提示语） | 新 label | ui_hint |
|---|---|---|---|---|
| 1 | history | 创建、发展、主要大事迹 | 发展史内容 | 从创建、发展、主要大事迹等方面填写 |
| 13 | plan_effect | 规划、措施、效果 | 教师培养规划与效果 | 填写规划、措施、效果 |
| 16 | plan_effect | 规划、措施、效果 | 课程建设规划与效果 | 填写规划、措施、效果 |
| 22 | c1 | 制度、措施 | 试讲制度内容 | 填写制度、措施及相关要求 |
| 25 | c1 | 制度、措施 | 集体备课制度内容 | 填写制度、措施及相关要求 |
| 27 | c1 | 制度、措施 | 教学法活动制度内容 | 填写制度、措施及相关要求 |
| 29 | c1 | 制度、措施 | 教案书写制度内容 | 填写制度、措施及相关要求 |
| 30 | c1 | 制度、措施 | 实习教案制度内容 | 填写制度、措施及相关要求 |
| 31 | c1 | 制度、措施 | 授课通知制度内容 | 填写制度、措施及相关要求 |
| 33 | c1 | 制度、措施 | 授课质量评价制度内容 | 填写制度、措施及相关要求 |
| 36 | c1 | 制度、措施 | 听课制度内容 | 填写制度、措施及相关要求 |
| 38 | c1 | 制度、措施 | 教学任务书管理制度内容 | 填写制度、措施及相关要求 |
| 44 | c1 | 制度、措施 | 教学秩序检查制度内容 | 填写制度、措施及相关要求 |
| 46 | c1 | 制度、措施、效果 | 毕业生评价制度内容 | 填写制度、措施、效果 |
| 51 | c1 | 制度、措施 | 考教分离制度内容 | 填写制度、措施及相关要求 |
| 55 | c1 | 制度、措施 | 毕业实习制度内容 | 填写制度、措施及相关要求 |
| 77 | plan | 思路、目标、措施 | 图书资料建设计划 | 填写思路、目标、措施 |
| 84 | c1 | 制度、措施 | 教师奖惩制度内容 | 填写制度、措施及相关要求 |

> 表 55 **不在原始清单**里，是全量审计扫出来的同一毛病（1×1 书写框、单字段、
> `label` 就是「制度、措施」）。留一张不改，审计就永远红着，所以一并修正。
>
> 表 38 有两张物理表（书写框 + 任务书附页），绑定只打 `table_index=0`。

## 6. 批次 4：表 23/24/26/28 补字段（v2）

### 6.1 表 23/24（新教师试讲 / 新内容试讲）

源表实测 5 行 × 9 列（合并格）：

| 字段 | 类型 | 中文 | 绑定 |
|---|---|---|---|
| name | text | 姓名 | t0 r0 c1 |
| title | text | 职称 | t0 r0 c3 |
| education | text | 学历 | t0 r0 c5 |
| graduate_school | text | 毕业学校 | t0 r0 c7 |
| graduation_date | text | 毕业日期 | t0 r1 c7 |
| host | text | 主持人 | t0 r2 c1 |
| time | text | 时间 | t0 r2 c3 |
| place | text | 地点 | t0 r2 c6 |
| attendees | text | 参加人员 | t0 r3 c1 |
| attendee_count | number | 参加人数 | t0 r3 c1（写「等共 N 人」） |
| record | textarea | 试讲内容与记录 | t0 r1 c1（replace，清掉「内 容」框） |
| comments | textarea | 讲评 | t0 r4 c1 |

> 参加人员与参加人数同格（源表是「＿＿等共＿＿人」的长格），
> 因此 `attendee_count` 用 `mode=append_cell_content`，由 `pdf_format` 渲染成「等共 N 人」。

### 6.2 表 26 / 28

表 26 补 `recorder`（记录人）、`record_date`（记录日期）；
表 28 补 `recorder`、`record_date`，并给 `content` 加绑定（t0 r2 c0，整块记录区）。

## 7. 批次 5：PDF 渲染改造（关键修复）

### 7.1 现状（bug）

```python
doc = Document(template_path)          # 已加载原模板
if form_type in ROW_TABLE_TYPES:
    filled = fill_template(...)
if not filled:                         # DOC/RICH/MATRIX/COMPOSITE 永远走这里
    _add_title(doc, ...)               # → 在原模板后面拼标题
    _add_meta(doc, ...)
    _add_flat_fields(doc, ...)         # → 再拼一份内容
```

⇒ 原模板（含提示语）+ 合成页，标题出现两次，第二页是空白模板。

### 7.2 新策略

```
有模板 且 绑定全部命中  → 只输出填充后的模板（一份标题、一份 meta、一份正文）
否则                    → 丢弃模板，从空白 Document 重新画合成版
```

- `render_docx_bytes` 是**唯一**的合成实现，`build_form_docx_bytes` 失败路径直接复用它
  （此前是"在模板 doc 上抄一遍合成逻辑"，抄出了第 4 份重复代码）；
- 新增 `fill_template_by_bindings()`：按 `pdf_binding` 定位单元格写入，
  返回 `(ok, missing)`；`missing` 里是"配了 binding 但坐标不存在"的字段 key；
- 模板填充失败记 `template_fill_failed` 日志：`form_no` / `version_id` / `missing`；
- `pdf_label_mode=hidden` 的字段在**合成版**里也不打印标题（只写正文）。

### 7.3 占位符：`{{field:key}}`

坐标绑定管得住「字段 → 哪个格子」，管不住「格子里的哪一段」。表 26 的「记录」大格
就是一个反例：源表这一格内已经排好了

```
记 录：
   （正文书写区，三十多个空段）
                          记录人：
                             年   月   日
```

往格尾追加正文会跑到「记录人」下面去。所以 v2 模板额外插入 `{{field:key}}` 段落占位：

- 填充器**先认占位符、再退坐标**（v1 模板没有占位符，就走坐标，历史档案照样能填）；
- 占位符所在段落的前缀（「记录人：」）与后缀原样保留，正文多行时自动展开成多段；
- 表 26 因此在 v2 模板里把 `{{field:content}}` 钉在「记 录：」下一段、
  `记录人：{{field:recorder}}` / `记录日期：{{field:record_date}}` 钉在右下角；
- `layout_options.footer` 仍然给表 26/28 配着 —— 但填充器会把「已由占位符填过」的 key
  跳过，所以 v2 模板下不会多出一行重复的记录人；退回 v1 模板时它才补文末。

### 7.4 v2 模板

- v1 模板与历史实例**一律不动**；
- v2 = 从源 docx 重新抽取 + 清掉提示语 + 插入 `{{field:key}}` 占位（便于人工核对绑定坐标）；
- 新实例自动用 v2：`_active_version()` 取 `status=1` 中 `version_no` 最大者，
  所以 `version_no=2` 建好即生效，无需改任何创建代码；
- 历史实例绑定的是 `version_id`，继续用 v1。

## 8. 批次 6：测试与审计

### 8.1 前端

| 测试 | 断言 |
|---|---|
| `phase173PreviewDialog` | 标题=表名；无「字段标识/配置说明/必填」；无 `{"editor"`；有「需要填写的内容」 |
| `FormRenderer` 6 表型参数化 | 每种表型渲染不抛错且结构正确；`preview` 下无「新增一行」 |
| 存量 spec 回归 | 全量 vitest 必须过 |

### 8.2 后端

| 测试 | 断言 |
|---|---|
| 表 1 生成件 | 标题一次、正文一次、提示语不出现、无 P2 空白页 |
| 表 23/24 | 字段与源表一致；固定信息进对应格；正文与讲评分区 |
| 参数化（非行式模板表） | **不允许**出现「模板 + 合成页」：填充成功时 docx 只含模板段落 |
| 绑定缺失 | 返回明确 `missing`，渲染走合成版而不是半成品 |
| v1 回归 | 历史实例仍按 v1 渲染 |

### 8.3 审计脚本

`backend/scripts/audit_form_fields.py`：对 81 张目录表检查
① 源表有表格但无字段、② `label` 疑似提示语（含「、」且字段数=1）、
③ 配了 `pdf_binding` 但坐标越界、④ 未配绑定的 DOC/RICH 表。

## 9. 提交拆分

| # | 内容 |
|---|---|
| 1 | 迁移 `0060` + 模型/schema `layout_options` |
| 2 | PDF 安全回退 + 绑定填充 + 日志 |
| 3 | 表 1 v2 样板与测试 |
| 4 | 表 23/24/26/28 字段与绑定 |
| 5 | 其余 DOC 提示语字段（13/16/22/25/27/29/30/31/33/36/38/44/46/51/77/84） |
| 6 | 前端预览弹窗 + `FormRenderer` 预览模式 + 测试 |
| 7 | 审计脚本、文档 |

## 10. 明确不做

1. 不改权威源 `教学档案纵表格式(85).docx`；
2. 不改历史 v1 字段、不覆盖历史 PDF；
3. 不改后端 `config-options` / `maintenance_dedupe`（Phase 171/172 范围）；
4. 不清理测试数据与历史重复数据；
5. 矩阵/综合表（11/19/77/79-1/79-2）只做 77 的提示语字段，**矩阵单元格绑定留到下一阶段**；
6. 不部署 —— 表 1 与表 23 的真实 LibreOffice 生成验收部署前另做。

## 11. 验收路径

1. 配置中心 → 表格库 → 任一行「预览」：标题是表名，顶部一行说人话，无字段标识/配置说明/必填；
2. 表 23 预览：能看到 12 个字段（含毕业日期/主持人/时间/地点/参加人员/参加人数/讲评）；
3. 表 1 预览：字段名「发展史内容」，提示「从创建、发展、主要大事迹等方面填写」以灰字出现；
4. 矩阵表 11 预览：空矩阵按行列生成，无输入框可编辑；
5. 表 1 生成 PDF：只有一页，标题一次，提示语不出现；
6. 表 23 生成 PDF：无「原模板 + 合成页」叠加，无空白第二页。

## 12. 落地顺序（部署时照此执行）

```bash
# 1) 结构 + 数据迁移（先结构、后数据，两条独立可回滚）
alembic upgrade head          # 0060 加 layout_options，0061 改文案 + 建 v2

# 2) 生成并注册 v2 模板（可选但推荐：占位符能把记录人钉进原表内行）
python scripts/build_form_template_v2.py                 # dry-run 看计划
python scripts/build_form_template_v2.py --write --register

# 3) 审计（0 ERROR 才继续）
python scripts/audit_form_fields.py --db

# 4) 部署前真实生成验收（本机/测试环境，需 LibreOffice）
#    表 1 与表 23 各生成一次，人工核对页数与标题
```

**顺序不能反**：0061 建 v2 时把 `template_path` 复制成 v1 的路径，所以即使
第 2 步没跑，新档案也能正常出 PDF（只是没有占位符的精确落位）；
若先跑模板脚本而后跑迁移，v2 版本行不存在，`--register` 会空转。

## 13. 实际结果（2026-10-21）

- 审计：**0 ERROR / 6 WARN**。6 条 WARN 全是「非行式表但没配绑定」——
  表 11、19（矩阵）与 42、43、79-1、79-2（本阶段明确不做矩阵/综合表绑定），
  这正是第 5 批的待办清单，不是退化。
- 表 1 / 23 / 24 / 26 / 28 的真实源表 v2 模板均能填充，标题各一次、无占位符残留、
  落款各一行。
- 表 26 的正文落在「记 录：」下一段，记录人/日期落在右下角内嵌行，未重复。

### 13.1 门禁实值

| 门禁 | 结果 |
| --- | --- |
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error / 3 warning（`ArchiveOverviewTab.vue` 预存在） |
| `vitest run` | **110 文件 / 1268 例全过**（+2 文件 / +14 例） |
| `vite build` | ✓ built in 14.43s |
| `ruff check app scripts tests migrations` | All checks passed |
| `mypy app` | 15 errors / 6 files —— 与基线一致，全部落在本轮未改动的文件 |
| `pytest -q`（全量） | **2659 passed / 9 failed / 10 skipped**；9 个失败均为 `ConnectionRefusedError`（沙箱内无 PostgreSQL），无断言失败 |

新用例：`test_phase173_pdf_binding.py` 15 例、`test_phase173_v2_template.py` 10 例、
`test_phase173_migration.py` 7 例、`test_phase173_field_config.py` 31 例、
`phase173FormRendererPreview.spec.ts` 8 例、`phase173PreviewDialog.spec.ts` 6 例。

两个旧用例断言的是**本轮要修掉的错误行为**，已按新语义修正并在用例里写明原因：
`test_phase63_rich_text.py`（富文本表 26 → 27，含表 55）、
`test_form_pdf.py::test_render_table77_composite_multi_block`
（`plan` 的提示语「思路、目标、措施」不再作为 PDF 标题出现，正文照旧）。
