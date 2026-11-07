# Phase 23 阶段六 · 任务中心与栏目解绑（设计 + 增量计划）

> ⚠️ 本文件里的「栏目解绑」经业务决策**不做**（见 [roadmap-110-117.md](roadmap-110-117.md) §6）；「任务中心」本身已上线，故本文件仅存历史设计价值。

**版本** v1（计划） ｜ **日期** 2026-09-30 ｜ **依据** `TAMS-整改方案.md` 第 8 章 ｜ **状态** 计划中（未实现）

> ⚠️ **这是整套改造的★核心重构（方案估 6–10 周）**，涉及数据模型变更、旧模块去留与数据迁移，
> **不做一次性实现**，按下面增量逐步交付、逐次过门禁。铁律不变：先改 docs 再改代码。

---

## 0. 核心变更（8.1）

**解开「栏目 ↔ 85 张表」的绑定**：栏目（9 大主题 S1–S9）与 85 张表从**单值绑定**改为**多对多**。

- 现状：`archive_form.category_id`（单值）；`archive_annual_task.category_id`。
- 目标：新增 `form_catalog_topic`（表 ↔ 主题 多对多）；任务改用 `topic_id`（主题而非栏目）。

**完整保留（不得重写）**：85 张表与目录、表单渲染引擎（`FormRenderer`/`form_service`/`form_pdf_service`）、
任务项状态机与审核服务（`submit_item`/`review_item`）、「我的任务项」（迁入口）、档案中心。

**废弃**：旧「年度任务」16 列表格页、栏目树里的 T01–T85 节点、`archive_form.category_id` 单值、
`archive_annual_task.category_id`、`task:generate`（阶段四已替换为 `task:publish`）。

---

## 1. 数据模型（8.2）——新增/调整

| 表 | 动作 | 说明 |
|---|---|---|
| `form_catalog_topic` | **新增** | 表 ↔ 主题 多对多（`form_id`, `topic_id`） |
| `archive_category` | **语义调整** | 由「栏目树」转为「9 大主题」；T01–T85 节点移出到表格库 |
| `archive_annual_task` | **改列** | `category_id` → `topic_id` |
| `archive_form` | **改列** | `category_id` 单值 → 由 `form_catalog_topic` 承载（保留列做兼容，逐步弃用） |
| 任务绑表 / 应提交清单（8.12） | **新增（待定）** | 任务绑定的表集合与应提交清单 |
| 指派成员与人员变动处理（8.13） | **新增/调整** | 指派成员、离职调岗时的任务重分配 |

（各表字段以后续增量文档为准；本文件为**计划**，实现前逐表细化。）

---

## 2. 增量拆分（建议顺序）

| 增量 | 内容 | 依赖 | 风险 |
|---|---|---|---|
| **6.1** | 表格库 + `form_catalog_topic`（表↔主题多对多）+ 迁移；栏目管理重构为「9 大主题」 | 无 | 中（数据迁移） |
| **6.2** | 任务模型解绑：`archive_annual_task.category_id → topic_id` + 迁移 | 6.1 | 中高 |
| **6.3** | 任务中心壳 + 我的任务 / 待我审核（复用既有任务项状态机与审核服务，仅换入口） | 6.2 | 低 |
| **6.4** | 学年任务管理（层级管理：上级管下级全部任务） | 6.3 | 中 |
| **6.5** | 发布任务向导（按组织范围发布；`task:publish`） | 6.2/6.4 | 中 |
| **6.6** | 任务执行：自主选表 + 上传附件（8.8 核心交互） | 6.1/6.3 | 高 |
| **6.7** | 任务成果 → 档案（8.9 归集） | 6.6 | 高 |
| **6.8** | 周期语义拆分（8.10）+ 旧模块去留与数据迁移（8.11）+ 验收（8.14） | 全部 | 高 |

---

## 3. 与阶段五的关系

- 阶段五已交付菜单分组与「配置中心」（栏目管理 / 表格库的**展现层**）。
- 阶段五**唯一未完成项**（旧「年度任务」页下线）**由 6.3 解锁**：任务中心就绪后即可下线 `/tasks` 旧页。

## 4. 与阶段七的关系

阶段七（权限页面与产品规范）与 6.x **并行**：权限矩阵、数据字典、同页差异规范不依赖任务中心数据模型，
可独立先行（见 `docs/phase23-stage7-product-spec.md` 规划）。

---

## 5. 当前状态

| 增量 | 内容 | 状态 |
|---|---|---|
| 6.1 | 表格库 + `form_catalog_topic`（表↔主题多对多）+ 迁移 | **已完成**（§6） |
| 6.2 | 任务模型解绑：`category_id → topic_id` | **已完成·过渡态**（§7：加列/回填/创建写 topic/读取暴露；topic 唯一键与任务项规划重写随 6.5） |
| 6.3 | 任务中心壳 + 我的任务 / 待我审核 | **已完成**（§8：`TasksView` 正名 `TaskCenterView`，`/task-center` 上线，旧 `/tasks` 重定向；菜单更名「任务中心」） |
| 6.4 | 学年任务管理（层级管理） | **已完成**（§9：主题/负责人/逾期筛选 + 撤回；层级读写既有 `_ensure_task_scope` 核对通过） |
| 6.5 | 发布任务向导（按组织范围发布；`task:publish`） | **已完成**（§10：三步向导 + `POST /archive-tasks/publish`；绑表步骤随 6.6） |
| 6.6 | 任务执行：自主选表 + 上传附件（8.8 核心交互） | **后端完成**（§11：绑表模型 `bind_mode/allow_extra/requirement` + `task_required_form`（33 表）+ 发布绑表 + 提交校验 + 清单视图 + 按表开实例；执行工作台 UI 重排随 6.8 前端收口） |
| 6.7 | 任务成果 → 档案（8.9 归集） | **已完成·后端**（§12：approve 自动建档+PDF 主件入版本链；reject 拉回 draft） |
| 6.8 | 周期语义拆分（8.10）+ 旧模块去留与数据迁移（8.11）+ 验收（8.14） | **已完成·盘点收口**（§13：施工顺序对照 + 验收表 + 保留偏离清单） |
| 6.8①②③ | 三项遗留（清单口径 / 清单导入 / 执行工作台） | **已完成**（§14） |

---

## 6. 增量 6.1：表格库 + `form_catalog_topic`（设计）

> 本节原文因编辑事故丢失，2026-09-30 按最终实现与 `database.md` §3.32 重建。

**目标**（8.1/8.2）：解开「栏目 ↔ 85 张表」单值绑定——表格库以**多对多**挂到主题（栏目树顶层节点）。

**新表** `form_catalog_topic`（第 32 张表，迁移 **`0013_form_catalog_topic`**）：

| 字段 | 类型 | 说明 |
|---|---|---|
| id | bigint PK Identity | |
| form_id | bigint FK→archive_form (CASCADE) | 表 |
| topic_id | bigint FK→archive_category (CASCADE) | 主题（顶层栏目） |
| created_at | timestamptz | |

约束：唯一 `uq_form_topic(form_id, topic_id)`；索引 `ix_form_topic_topic(topic_id)`。

**主题定义**：栏目树顶层节点（`level==1`，S1–S9）即主题，**不新建主题表**；T01–T85 子节点保留为
栏目树叶子（与 8.4「栏目管理只维护 9 主题」的偏离记录见 §13）。迁移内**递归 CTE 幂等回填**：
每张表的 `category_id` 映射到顶层祖先主题；`archive_form.category_id` 单值列保留兼容、逐步弃用。

**后端**：
- `form_catalog_repository`：`topics_for_forms`（批量装配防 N+1）/`list_topics`/`replace_topics`/
  `get_form`/`form_exists`/`get_categories_by_ids`/`root_topic_ids`（递归 CTE）；
- `form_service`：`list_form_topics` / `validate_topic_ids`（纯函数：存在/未删/必须顶层/去重保序）/
  `replace_form_topics`（审计 module=form）；
- `list_forms` 每行装配 `FormRead.topics`；
- 端点：`GET/PUT /archive-forms/{form_id}/topics`（`form:view` / `archive_category:update`，**不新增权限码**）。

**前端**：`api/forms.ts`（`FormTopic`/`getFormTopics`/`replaceFormTopics`，`FormDef.topics?`）；
`ConfigCenterView` 表格库加「主题」列 tag + 「编辑主题」弹窗（顶层栏目 checkbox 多选）。

---

## 7. 增量 6.2：任务绑定主题（过渡态设计）

**为什么是过渡态**：任务唯一键 `uq_task_scope(year, term, category_id, college, department)` 与生成逻辑
（按 requirement.category 逐条规划任务项）深度耦合 category。若现在直接切 topic 唯一键，同一主题下多个
栏目要求的任务会合并、任务项规划数（`planned_missing`）失真——那是 6.5「发布向导」重写生成逻辑时
才应发生的事。本增量交付**数据基础与绑定面**，行为零变化：

1. **迁移** `0014_task_topic`：`archive_annual_task` 加 `topic_id`（nullable，FK→archive_category RESTRICT）
   + 递归 CTE 从 `category_id` 幂等回填顶层祖先 + 索引 `ix_task_topic(topic_id)`。
   **旧唯一键保留**（新旧键在过渡期同时成立——旧键更细，新键暂不唯一）；topic 唯一键与重复任务合并随 6.8。
2. **创建面**：`task_service` 三处 `create_task`（自动生成 ×2、人工触发）写入 `topic_id`
   = category 的顶层祖先（`form_catalog_repository.root_topic_ids`，递归 CTE 一次查询）。
3. **读取面**：`TaskRead` 增加 `topic_id` / `topic_name`（批量取名，避免 N+1）。
4. **不变项**：`get_task_by_scope` 幂等查找仍按 category；统计「栏目」维度仍按 `task.category_id`
   （档案的栏目维度本就有意义）；`category_repository.count_references` 的任务引用计数不变。

**6.5/6.8 待办**：topic 唯一键（合并同主题重复任务）、生成逻辑按主题规划任务项、`category_id` 列弃用。

---

## 8. 增量 6.3：任务中心（已交付）

现状核对：原「年度任务」页（`TasksView`）**早已是角色自适应的一体页**——「我的任务项」（教师）、
「任务管理」（管理员，含生成/改派/催办/重算）、「待我审核」（`task:review`）三块齐备，与目标 IA 的
任务中心一致。故 6.3 以**正名 + 迁移入口**交付，不复制重写：

- `TasksView.vue` → **`TaskCenterView.vue`**（`/task-center`，权限 `task:view`）；
- 旧 `/tasks` **重定向**至 `/task-center`（阶段五遗留的「旧页下线」就此完成）；
- 菜单「任务中心」组叶更名「任务中心」，Dashboard / 填报页跳转同步改 `/task-center`；
- 管理卡片标题改为「任务管理（按学年/学期/主题检索）」。

---

## 9. 增量 6.4：学年任务管理·层级管理（设计 + 交付）

**现状核对（8.6 对照）**：层级读写的地基已满足——列表经 `task_scope_filter`（COLLEGE=本院全部教研室、
DEPARTMENT=本室）、写操作经 `_ensure_task_scope`，上级能管下级、碰不到平级（验收关键约束已成立）。
改派（批量分配）、催办（`POST /notifications/remind` 幂等）、延期（`PATCH /archive-tasks/{id}` deadline）、
导出（`GET /archive-tasks/export`）端点齐备。**缺口**：主题/负责人/逾期筛选与「撤回」。

**本次交付**：
1. **列表筛选**（`_task_query` + `GET /archive-tasks`）：`topic_id`（主题）、`responsible_user_id`
   （任务项负责人 EXISTS）、`overdue=true`（任务状态 `overdue`）。
2. **撤回**（管理动作，`task:manage`，语义与 `task:manage` 描述一致）：
   `POST /archive-tasks/items/{item_id}/withdraw` —— `_ensure_task_scope` + 仅
   `submitted/reviewing` 可撤回 → `pending`（不清 `submitted_at`，保留首提历史）；写审计 + `recalculate_task`。
   与「审核退回」的区别：退回是审核动作（`task:review`、须填原因、进 `rejected`）；撤回是管理动作
   （`task:manage`、无原因、回 `pending`）。
3. **前端**（TaskCenterView 管理卡片）：筛选加「主题 / 负责人 / 仅看逾期」；列加「主题」；
   明细任务项行加「撤回」按钮（`submitted/reviewing` 且 `task:manage`）；任务行加「延期」（日期选择 → PATCH）。
4. **16 列瘦身（8.6 展示要求）**：列为展示优化，不涉权限与数据，随 6.5 前端改版一并处理（记录为待办）。

---

## 10. 增量 6.5：发布任务向导（设计 + 交付）

**后端** `POST /archive-tasks/publish`（`task:publish`，复用 4.3 新码）：
- 入参：`year / term / topic_ids[] / member_ids[] / deadline? / name?`（`PublishRequest`）；
- 语义：**每个「主题 × 组织」1 个任务**（幂等键 = 学年+学期+topic_id+学院+教研室，
  `get_task_by_topic_scope`），任务项**按去重成员**生成（一人一项，`PER_RESPONSIBLE` 口径）；
  任务已存在则只补缺失成员；任务名缺省 `主题-成员-序号`；截止缺省学年末；
- 校验：学年存在且启用；主题须未删/未停用/**顶层**（level==1）；成员须存在/在岗/在操作者数据范围
  （复用 `_validate_assignee`），越权/无教研室成员跳过并计数（`skipped_members`）；
- `category_id` 写入主题 id（顶层栏目节点，满足 NOT NULL FK）；**审计**一次 CREATE 汇总。

**前端**（TaskCenterView「发布任务」按钮 → 三步向导）：
1. 基本信息（学年/学期/截止/名称）；2. 主题多选（顶层栏目 checkbox）；
3. 指派成员：学院→教研室级联选择后加载在岗成员多选（可切换组织累加，服务端去重）。

**与 8.5 全貌的差距（记录）**：绑表/应提交清单（8.12）与「允许清单外交」属 **6.6**（需新表承载）；
「从模板导入/另存为模板」随 6.6。topic 唯一索引仍随 6.8（与旧 generate 并存期不设唯一约束）。

---

## 11. 增量 6.6：任务绑表 + 应提交清单（后端交付）

**数据模型（8.12，第 33 张表）**：
- `archive_annual_task` 新列：`bind_mode`（`NONE` 不绑表 / `SPECIFIED` 绑表，默认 NONE）、
  `allow_extra`（允许清单外加交，默认 true）、`requirement`（任务要求，发布人填写）；
- 新表 `task_required_form`：`task_id` FK CASCADE、`form_id` FK RESTRICT、`sort`、`copies`（同表份数）、
  `created_by`；唯一 `uq_task_required_form(task_id, form_id)`。迁移 **`0015`**。

**发布向导（第 4 步「绑表」）**：下发方式（不绑表/绑表）→ 绑表模式从**已选主题**的表格勾选 +
每表份数；允许清单外加交开关；任务要求文本。随 `POST /archive-tasks/publish` 一并提交，
服务端校验绑表模式须至少一张表且全部有效/启用。

**提交校验（8.8 规则 0）**：`submit_item` 在 `bind_mode=SPECIFIED` 时校验清单**每一项**在该任务项上
已有非空内容实例（`_form_instance_done`：instance + form_data.content 非空/行非空），缺项点名
「表号 表名」（400）。

**清单端点**：
- `GET /archive-task-items/{item_id}/required-forms` —— 执行人视角（含每项 `done`）；
- `PUT /archive-tasks/{task_id}/required-forms` —— 管理替换（8.12 调整规则：**已有实例的项不可删**，
  需先撤回对应提交；可新增/改份数；写审计）。

**自主选表**：`POST /archive-forms/task-items/{task_item_id}/instance-for-form` —— 打开/创建任务项上
指定表的实例（负责人本人或 `form:fill`、任务项可编辑；前端「清单 → 去填写/继续填写」直接跳填报页）。

**待办（随 6.8）**：执行工作台 UI 大图重排（8.8 版式）、完成率口径切「清单已完成份数 ÷ 应提交份数」
（需同步统计服务）、任务模板（建议项）、附件成果混提交校验（规则 1/2）。

---

## 12. 增量 6.7：任务成果 → 档案（8.9 流水线，后端交付）

**落点**：`review_item` 的 approve / reject 分支（复用任务审核，**不给任务档案做第二遍审核**）。

**approve（流水线 ④）**：
1. 既有 Phase 21 逻辑生成归档 PDF（尽力而为）；
2. `_archive_on_approve`（尽力而为，失败不阻断审核）：
   - 按任务项查既有档案（`archive.task_item_id`）：有 → `draft → archived`（**退回重提复用同一档案**）；
   - 无 → 创建 archive（**元数据自任务继承**：year/term、主题=topic、学院/教研室、负责人/上传人=任务项
     负责人、`task_item_id` 链路；状态直接 `archived`）；
   - **自动编号** `{主题代码}-{学年}-{组织代码}-{流水号}`（纯函数 `archive_no_candidate`，
     冲突自动 +1，与 8.9 一致；未手工改，不涉正则）；
   - PDF 主件登记为**版本 1**：`archive_file`（file_kind=pdf，storage_backend 取自驱动，
     sha256=pdf.file_hash；md5 未参与 PDF 管线，存空串——已注释说明）+ `archive_version`
     + `current_version_id`；
   - `recalculate_task`（archive 计数变化）；
   - 结果（archive_id/no/version）并入审核审计 detail。

**reject（流水线 ⑤）**：`_demote_archive_on_reject` —— 已归档（archived）成果拉回 `draft`（尽力而为）。

**口径说明**：旧业务口径「审核通过不自动归档」针对**手工通道**（档案中心上传走第 5 章档案审核闭环，
依旧不自动归档）；本节是**任务通道**按方案 8.9 自动归档，两通道并存、档案「来源」列区分。

**范围说明**：`task_submission` 独立表未建——成果↔档案的 1:1 由 `archive.task_item_id` 直接承载
（少一层间接）；附件型成果转档案（需复制文件入档案库）留待后续（8.9 全貌的附件分支）。

---

## 13. 增量 6.8：周期拆分 / 旧模块去留 / 验收（盘点收口）

### 13.1 施工顺序对照（8.11）

| 步骤 | 状态 |
|---|---|
| 8-1 topic + form_catalog + form_catalog_topic 回填 | ✅ 6.1（**偏离**：主题复用栏目树顶层，未单建 topic 表） |
| 8-2 任务 topic_id 双写过渡 | ✅ 6.2（迁移 0014 回填 + 创建写 topic） |
| 8-3 task_submission 回填 | ⚠️ **偏离**：未建独立表，由 `archive.task_item_id` 承载成果↔档案链路 |
| 8-4 任务中心 | ✅ 6.3 |
| 8-5 发布向导（含审核链前置校验） | ✅ 6.5 + 本轮补 `_review_chain_precheck` |
| 8-6 任务执行页 | ✅ 6.6（清单 + 按表开实例 + 填报跳转；工作台大图重排留后续 UI 优化） |
| 8-7 成果自动归档 | ✅ 6.7 |
| 8-8 档案中心「来源」列 | ✅ 本轮（`task_item_id` 有无 → 任务 / 手工上传） |
| 8-9 下线旧页与旧字段 | 页面 ✅ 6.3；**旧字段保留过渡**（`category_id` 单值、T01–T85 子节点、task:generate 已替换） |

### 13.2 周期语义拆分（8.10）——保留偏离

`na`（未注明）的处理：方案建议「禁止保存」；**用户已拍板 `na` 按 annual**（业务口径 #，
见项目记忆），故**保留现状**：`na` 沿用 annual 粒度生成，不阻止保存。`on_change/first` 事件型
走人工触发（既有），周期型走发布/生成——语义拆分已成立。

### 13.3 验收对照（8.14 摘要）

| # | 用例 | 状态 |
|---|---|---|
| 绑表 1 | 勾 3 张表 → 应提交 3 项 | ✅ publish + 清单 |
| 绑表 2 | 只交 2 项就提交 → 被拒点名 | ✅ `submit_item` 缺项校验 |
| 绑表 3 | 交齐 + 额外加交 | ✅ `allow_extra`（额外项展示随工作台 UI） |
| 绑表 4 | 不绑表 → 自主选表可提交 | ✅ bind_mode=NONE |
| 绑表 5 | 删已提交清单项 → 被拒 | ✅ `replace_required_forms` 409 点名 |
| 绑表 6 | 清单调整写审计 | ✅ |
| 绑表 7 | 模板导入 | ✅ §14②（从历史绑表任务一键带出清单） |
| 层级 #5 | 不改代码建跨学院只读角色并生效 | ✅ 4.5 三栏 UI + 4.4 数据范围例外 |
| 组织 #8 | 删除有档案/任务的组织 → 禁删只停用 | ✅（现状早已满足，4.2 核对） |
| 8.9 | 审核通过自动入库 / 退回解锁 | ✅ 6.7 |

### 13.4 完成率口径

绑表清单口径（已完成份数 ÷ 应提交份数）**已切换**（见 §14①）：`recalculate_task` 在
`bind_mode=SPECIFIED` 且清单非空时改用清单口径（单元从任务项变成份数，桶互斥合计仍=required）；
不绑表任务沿用任务项口径。任务模板与工作台重排见 §14②③。

---

## 14. 三项遗留落地（2026-09-30，阶段六终版收口）

### ① 完成率切「清单口径」（8.12 统计联动）
- **纯函数** `compute_counts_by_checklist(ChecklistItemState)`：单元 = 份数（Σcopies × 有效任务项数）；
  done 计 completed，未完成跟随任务项状态桶（submitted/reviewing→reviewing、rejected→rejected、
  overdue→overdue、其余→pending），桶互斥合计=required（守卫测试 ×2）。
- **`recalculate_task` 分支**：`bind_mode=SPECIFIED` 且清单非空 → 清单口径（逐项逐表查
  `_form_instance_done` 计 done）；否则沿用任务项口径——**不绑表任务行为零变化**。
- 统计服务读 `recalculate_task` 持久值，口径自动一致（无第二实现）。

### ② 任务模板 → 「从历史绑表任务导入」（验收 #7）
- 新端点 `GET /archive-tasks/{task_id}/required-forms`（task:view + 数据范围）；
- 发布向导第 4 步加「从历史任务导入」：列出历史绑表任务（`bind_mode=SPECIFIED`），选中一键带出
  清单（表号/份数），可继续调整份数——不建模板表，语义等价且零迁移。
- `TaskRead` 暴露 `bind_mode / allow_extra / requirement`。

### ③ 执行工作台（8.8 版式落进任务项明细）
- 「清单」弹窗升级为**执行工作台**：顶部显示**任务要求**（requirement）+ 清单（done 状态 +
  去填写/继续填写）+ 底部**「提交审核」**按钮（负责人本人或 `task:submit`；后端复用 `submit_item`
  的绑表缺项校验，规则 0 强制依旧）；额外提交提示随附。
- 附件型成果混提交（8.8 规则 1/2 的附件分支）仍留待后续——依赖附件成果入档案库的转换。

---

## 15. 8.12 实施增补落地（2026-09-30，代码审查回写）

> 设计原文见 `TAMS-整改方案.md` §8.12「实施增补」；本节为代码落点。

### ① copies>1 严格校验（考核正确性）
- **迁移 `0016_form_instance_seq`**：`archive_form_instance` 加 `seq`（默认 1），
  唯一约束升级 `uq_form_instance(task_item_id, form_id, seq)` + `ck_form_instance_seq`；
  downgrade 先收敛多份再回滚；
- **`_form_instance_done_count`**：数**非空内容实例**份数（替代旧「至少 1 份」判定）；
- **done 判定 = count >= copies**，三处生效：
  - `submit_item` 缺项点名带进度「表号 表名（x/copies）」；
  - `list_required_forms` 下发 `done_count`（前端显示 x/copies、已交齐/待补齐）；
  - `recalculate_task` 清单口径分子 = Σ min(done_count, copies)——**完成率不再虚高**；
- `open_instance_for_form` 支持多份：`seq` 缺省 = 继续填第一个空实例，否则新建下一份；
  旧 `open_instance`（栏目路径）固定 `seq=1`。

### ② 清单预设（候选粒度从「任务」改为「清单」）
- **`GET /archive-tasks/required-form-presets?topic_id=&keyword=&page=`**（`task:publish`）：
  历史绑表任务清单按指纹（form_id+copies 序列）**聚合去重**，输出 forms/usage_count/
  last_used_at/topic_id；**先过滤再分页**（主题 / 表号·表名关键词），排序 =
  **使用次数 DESC → 最近使用 DESC**；
- **默认主路径**：进入绑表步骤自动**全选所选主题的表格库**（copies=1，归档范围即规则），
  预设导入退化为辅助；导入下拉显示「N 张表 · 用过 x 次 · 表号…」；
- 「另存为模板」与历史聚合统一为同一选择器来源（模板固化后续实现）。

### ③ 迁移-模型漂移防线
- 部署验收门禁增加 **`alembic check`**（连真库比对 metadata 与迁移）；本地最低要求 =
  `alembic upgrade 0012:head --sql` 干跑迁移链（本轮已执行通过，含 0013/0014/0015/0016）。

### 15.x 已知限制
- 预设聚合为内存计算（任务数 × 清单项，万级内可行）；任务量再上一个量级时应改为
  SQL 聚合或物化指纹表。

