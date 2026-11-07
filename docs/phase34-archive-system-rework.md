# Phase 34 档案体系重构：维护档案 + 项目档案

> 状态：**实施中（未部署）**
> 上位方案：用户 2026-10-03 指令《档案体系重构》
> 承接前序：`phase29-task-system-rework.md`、`phase32-teacher-notice.md`、`phase33-department-console.md`、`archive-status-rework.md`（Phase 31）、`form-entry-rework.md`（Phase 30）

---

## 0. 本轮定性

把旧的「年度任务 / 任务项 / 发布记录 / 改派 / 催办」这套入口**整体淘汰**，换成「维护档案 + 项目档案」两套**共用一张 archive 表**的口径：

| | 维护档案 MAINTENANCE | 项目档案 PROJECT |
|---|---|---|
| 维护人 | 单人 | 一名负责人 + 多名协作人 |
| 审核 | **不审核**，提交即归档 | **只审最终成果** |
| 提交动作 | 维护人提交 | **仅负责人**有最终提交权 |
| 截止后 | 锁定（管理员可延期/补交/重新开放） | 负责人可重新开放协作人 |
| 改版 | 必须生成新版本，不覆盖 | 同左（走 archive_version） |

**核心约束：不做成两套独立系统。** archive 表是唯一落库点，差别只在 `archive_type` 与 `archive_member` 的有无。

---

## 1. 总体目标

```
维护档案：维护配置 → 教师维护 → 提交 → 直接归档

项目档案：项目创建 → 分配协作人 → 协作人维护 → 负责人最终提交 → 审核 → 归档
```

- **维护档案**：截止前可编辑；截止后锁定；管理员可延期、补交、重新开放；归档后如需修改走「更正/新版本」，**不能直接覆盖原档案**。
- **项目档案**：一人负责、多人协作；协作人只能维护自己负责的部分并标记完成；审核退回后回到负责人；**不保留「待归档」中间状态**（沿用 Phase 31 结论：审核通过即归档）。

---

## 2. 角色与菜单边界（唯一真源仍是 `MainLayout.MENU_MATRIX`）

| 角色 | 菜单 |
|---|---|
| 普通教师 | 工作台 / 档案中心 / 基础信息（**不进项目中心、不发布项目、不配置维护项**） |
| 教研室管理员 | 工作台 / **项目中心**（我的项目 · 项目配置 · 维护进度）/ 档案中心 / 统计分析 / 人员与组织 / 表格库与配置（**不发布项目**） |
| 学院管理员 | 工作台 / **项目管理**（项目下发 · 项目进度）/ 档案中心 / 统计分析 / 人员与组织 / 表格库与配置（**不出现"档案配置"、不逐个配教师**） |
| 超级管理员 | 总览 / 档案中心 / 统计分析 / 基础配置 / 系统治理（**不参与项目下发与项目配置**，只保留审核授权、兜底审核、角色权限、表库、系统配置） |

教师档案中心三页签：**我维护中的档案 / 已提交 / 已归档**；档案上用标签区分「维护档案 / 项目档案」。

---

## 3. 数据模型（在现有 archive 上收口）

### 3.1 archive 表改动

```text
archive
  + archive_type        MAINTENANCE / PROJECT   (默认 MAINTENANCE)
  + project_id          -> task_batch.id        (项目档案归属的项目)
  + archived_at         timestamptz             (归档时刻)
  ~ responsible_user_id 语义即「负责人/维护人」，schema 层对外暴露为 owner_user_id（见 D1）
```

档案来源判据（三条并列，互斥）：

| archive_type | 来源判据 |
|---|---|
| MAINTENANCE | `maintenance_item_id IS NOT NULL` |
| PROJECT | `project_id IS NOT NULL` |
| 历史档案 | 两者皆空（旧年度任务链路上不打 archive_type） |

### 3.2 新增 `archive_member`（仅项目档案用）

```text
archive_member
  archive_id      -> archive.id        CASCADE
  user_id         -> sys_user.id       CASCADE
  role            OWNER / CONTRIBUTOR
  status          pending / draft / ready / returned
  assigned_scope  JSONB                (该协作人负责的 form_id 列表 / 词条编码列表)
  唯一 (archive_id, user_id)
  一个 archive 最多一个 OWNER（应用层 + CHECK 约束双保险）
```

维护档案**不建** archive_member，负责人直接用 archive 的负责人字段。

### 3.3 `archive_version` 复用（不新建同名表）

现有 `ArchiveVersion`（`archive_id + version_no + file_id`）已经是文件级版本链。**不另起一套**，只补一个字段：

```text
archive_version
  + source_ref  JSONB   (版本快照引用：form_instance_id / member 完成快照 / 说明)
```

「已归档档案必须生成新版本、不能直接覆盖」这条规则落在 `version_no` 自增 + 新增一条 version，而不是 UPDATE 原行。

### 3.4 新增 `review_record`

```text
review_record
  archive_id    -> archive.id     CASCADE
  reviewer_id   -> sys_user.id    RESTRICT
  action        approve / reject / reopen
  from_status   varchar
  to_status     varchar
  reason        text
  created_at
```

> 与 `sys_operation_log` 的关系：operation_log 是**全量操作审计**（谁动了什么），review_record 是**结构化审核业务流水**（审谁的、结论、理由、状态迁移）。二者并存，不做合并（见 D3）。

### 3.5 维护项状态补 `ready`

`maintenance_item.status` 现有 `pending/submitted/reviewing/rejected/completed/archived`，本轮新增：

- `ready` —— 项目档案里的**协作人标记完成**（自己那份填完、等负责人最终提交）
- 维护档案（单人链路）不使用 `ready`，提交直接从 pending → archived

### 3.6 迁移

新迁移 `0032_archive_system_rework.py`，包含：

1. `archive` 加 `archive_type`、`project_id`、`archived_at`；存量行按来源判据 BACKFILL（有 `maintenance_item_id` → MAINTENANCE，否则 MAINTENANCE 兜底）
2. `archive_member` 建表
3. `archive_version` 加 `source_ref`
4. `review_record` 建表
5. `maintenance_item.status` CHECK 放开，加 `ready`
6. 迁移 head 0031 → **0032**

> **旧表不动**：`archive_annual_task` / `archive_annual_task_item` 本轮只隐藏入口，不删表、不删数据（见第 8 章）。

#### 3.6.1 修正记录（2026-10-03 审查发现）

- **BUG**：迁移初版两处 JSONB 写成 `sa.JSONB()`。SQLAlchemy 顶层并不导出 `JSONB`
  （只有 `sqlalchemy.dialects.postgresql.JSONB`），`alembic upgrade head --sql` 在
  `0032` 第 139 行直接 `AttributeError` 退出——**该迁移此前从未跑通过**（未部署故未暴露）。
- **口径**：`archive_member.assigned_scope`、`archive_version.source_ref` 一律用
  `from sqlalchemy.dialects.postgresql import JSONB`，与模型层
  `app/models/archive.py`（`ArchiveMember.assigned_scope` / `ArchiveVersion.source_ref`）
  保持同一个类型对象，避免 `alembic autogenerate` 之后再做无谓的 alter。

---

## 4. 后端规则

### 4.1 维护档案

1. 提交**不走审核**，`submit_item` 成功后 archive 直接为 `archived`。
2. 截止时间以**服务端时间**为准，时区 `Asia/Shanghai`（部署环境按 `Asia/Shanghai` 配置）。
3. 截止后禁止教师修改与提交（service 层强校验，不靠前端禁用）。
4. 管理员可执行**延期 / 补交 / 重新开放**三个动作，每个动作**必须写日志 + 发通知给教师**。
5. 没有截止时间的维护项**不自动锁定**。
6. 已归档档案修改**必须生成新版本**（`version_no + 1`，新增 archive_version 行），不能直接覆盖。

### 4.2 项目档案

1. 只允许一个负责人（`archive_member.role='OWNER'` 唯一）。
2. 负责人拥有**最终提交权**；协作人只能编辑自己 `assigned_scope` 内的内容、上传附件、标记 `ready`；**协作人不能提交审核**。
3. 负责人最终提交前校验：
   - 必填的协作人部分全部 `ready`；
   - 非必填未完成 → 负责人**二次确认**才允许提交（后端返回 `has_pending_optional` 让前端弹确认）；
   - **没有有效审核人时禁止提交**（沿用 Phase 31 审核链 v2：无 grant = 免审直通；但项目档案要求"有审核人"，否则 400 并提示先配审核授权，**不允许默认转超管**）。
4. 提交后负责人与协作人**全部锁定**，不能再编辑。
5. 审核通过 → 直接 `archived`，不再进「待归档」。
6. 审核退回 → 档案回 `rejected`，**状态回到负责人**，负责人可重新分配、重新开放协作人的维护权限（member 状态 `ready → returned`）。

### 4.3 并发限制

不做实时协同编辑。**同一张表同一时间只允许一个维护人编辑**——靠 `maintenance_item.assignment_id` 唯一索引天然保证（一个配置只产一条维护项，见 Phase 27 设计）。需要调整维护人由负责人重新分配。

### 4.4 权限

负责人提交权来自 `archive_member.role = OWNER`，**不绑定固定角色**——教师、教研室管理员、学院管理员只要被指定为负责人都能当负责人；管理员不能代替负责人提交；负责人转移必须写日志并通知相关人员。

本轮新增权限码（放在 `bootstrap_data.py`）：

| 权限码 | 授予 | 用途 |
|---|---|---|
| `maintenance:project:view` | 教研室、学院 | 项目档案列表 |
| `maintenance:project:config` | 教研室 | 项目配置（选表选人） |
| `maintenance:project:dispatch` | 学院 | 项目下发 |
| `maintenance:override` | 学院、教研室 | 延期 / 补交 / 重新开放 |

> 教师侧不改权限码，仍用 `maintenance:self:*`。

---

## 5. 前端项目中心重做

重写 `TaskCenterView.vue`（当前 1704 行），**删除**：旧任务列表、旧发布记录、旧任务项、旧改派、旧催办、撤销旧任务、旧任务统计。

### 学院管理员

- **项目下发**：新建项目（项目名称 / 学年 / 学期 / 截止时间 / 项目说明 / 选择下发教研室 / 发布）
- **项目进度**：各教研室是否接收、已配置多少教师、已完成多少档案、完成率；可下钻看明细，**不逐人发布任务**

### 教研室管理员

- **我的项目**：学院下发给本教研室的项目（名称 / 截止时间 / 状态 / 进度）
- **项目配置**：选项目 → 从表格库加载可用表格（按表号/表名/词条编码搜索）→ 多选表格 + 多选教师（支持全选本教研室）→ 设置必填/份数/截止时间 → 保存生成教师维护项
- **维护进度**：按教师 / 按表格两种视角，展示未维护 / 已维护 / 已提交 / 已归档，支持导出

**落地（本轮）**：`TaskCenterView.vue` 已重写为 1704 行 → 约 400 行；学院=项目下发+项目进度，教研室=我的项目+项目配置+维护进度，两者**共用「待我审核」页签**（只审项目档案，`status != archived`），旧改派 / 催办 / 发布记录 / 旧任务项全部从页面消失。菜单权限统一收口到 `maintenance:project:view`，教研员的维护进度入口为 `/task-center?tab=maintenance`。

---

## 6. 档案中心改造

教师版 `ArchivesView` 保留三页签（我维护中的档案 / 已提交 / 已归档），列表加**类型标签**：维护档案 / 项目档案。

- 维护档案操作：在线填报、上传附件、保存草稿、提交并归档、截止后只读
- 项目档案操作：协作人→维护自己的部分 / 上传附件 / 标记完成；负责人→查看全部维护状态 / 最终提交审核；负责人提交后全部只读；审核退回后负责人可重新开放

**落地（本轮）**：

1. 教师三页签每张表新增「类型」列（项目档案=primary / 维护档案=success），详情弹窗顶部也带类型。
2. 操作按类型分流：维护档案主按钮「提交」（`POST /maintenance/items/{id}/submit`）；项目档案主按钮「**标记完成**」（`POST /maintenance/projects/{id}/members/{member_id}/ready`）。最终提交权只给负责人。
3. 前端据此补读字段：`MaintenanceItem.archive_type` / `MaintenanceItem.member_id`（后者由 `/maintenance/mine` 从 `archive_member` 反查本人成员主键带出，维护档案为 null）。
4. 非教师全量档案中心列表新增「类型」列 + 高级搜索「档案类型」下拉；后端 `GET /archives` 新增 `archive_type=MAINTENANCE|PROJECT` 查询参数（`build_search_filters` + `archive_repository._apply_filters` 落到 `Archive.archive_type`），搜索与导出都支持。

**明确不做**：每个协作人独立审核、每个表独立进审核、字段级权限、多套档案中心、多套审核系统。

---

## 7. 审核统一

- 维护档案：不审核
- 项目档案：只审核最终归档结果
- 审核入口统一放到档案中心 / 现有审核入口
- 项目档案没有审核人 → 阻止提交 + 明确提示先配审核授权 + 不允许自动归档 + 不允许默认转超管（除非超管被显式配为兜底审核人）

`review_grant` 与审核机制本轮**不整体重做**（沿用 Phase 23 阶段二）。

---

## 8. 旧系统清理（两阶段）

### 第一阶段（本轮）：隐藏入口

隐藏/删除：年度任务管理、我发布的任务、任务管理、旧发布记录、改派、催办、撤销旧任务、旧任务项、旧任务统计、旧任务中心页面内容。

手段：`MainLayout` 矩阵不再出现旧条目、`TaskCenterView` 重写、路由 `meta.permission` 收口。**数据库表不动。**

### 第二阶段（新流程稳定后）：删死代码

旧任务路由、旧任务组件、旧任务 API、旧任务前端状态、旧任务统计逻辑、不再被菜单/页面引用的旧类型与工具函数（如 `utils/taskStatus.ts`）。

#### 8.1 第二阶段范围随审查收敛（2026-10-03 追加，先于代码落盘）

第一轮实施只做到「第一阶段：隐藏入口」（矩阵不再出现旧条目、`TaskCenterView` 重写、路由 `meta.permission` 收口），
但遗留了一批**真·零引用**的旧任务前端包装：菜单已经不挂、页面已经不调，却仍躺在 `api/*.ts` 里，
后续任何人（或任何一次"顺手补功能"）都可能误把它们接回旧流程。故本轮**把第二阶段的"前端删除"提前做完**，
**后端端点与权限码不动**（理由见下）。

**本轮删除（前端，全仓零引用，含 spec 文件均已扫描）**：

| 文件 | 删除内容 |
|---|---|
| `frontend/src/views/MaintenanceBatchesView.vue` | 旧「学院任务」整页（被 `ProjectDispatchPanel` / `TaskCenterView` 取代） |
| `frontend/src/router/index.ts` | 路由 `maintenance/batches` → `MaintenanceBatchesView.vue`（name `maintenance-batches`） |
| `frontend/src/api/maintenance.ts` | `createTaskBatch` / `publishTaskBatch` / `updateTaskBatch` / `getBatchProgress`、`listDepartmentTasks` / `acceptDepartmentTask` / `getDepartmentTaskProgress`、`createCollegeDirect` + `CollegeDirectPayload`、`createAssignments` / `updateAssignment`、`listFormEntryOptions` |
| `frontend/src/api/admin.ts` | 旧年度任务 / 任务项 / 任务项分类 / 负责人 / 发布记录 相关的 16 个包装（见交付清单） |
| `frontend/src/api/business.ts` | 旧任务列表 / 分类 / 必填表单 / 重算 / 看板统计等 10 个包装（`fetchDashboardSummary` 保留，仍被 spec 使用） |
| `frontend/src/api/forms.ts` | `getFormTopics` / `listTaskItemAttachments` / `listTaskItemInstances` / `openInstanceForForm` / `openTaskItemForm` |

保留说明：`listTaskBatches` / `TaskBatch` / `MaintenanceAssignment` 仍被 `DashboardView.vue` 使用，不删；
`listAssignments` / `listAssignments` 同类仍被页面引用，不删；`api/health.ts` 与旧任务无关，不删。

**本轮不删（留给部署后再做）**：

1. **后端端点 / 权限码**：删权限码必须同步 `core/bootstrap_data.py` 种子并**重新 `init_db` 同步 `sys_role_permission`**，
   而本分支尚未部署、本机无 PostgreSQL 无法本地验证 `init_db`，带着"删了种子但没跑 init_db"进部署窗口风险过高。
2. **旧表**：`archive_annual_task` / `archive_annual_task_item` 等按 D5 明确"只隐藏不删表不删数据"。

---

## 9. 关键文件

**前端**：`views/TaskCenterView.vue`、`components/ProjectDispatchPanel.vue`（学院·项目下发）、`components/ProjectProgressPanel.vue`（学院/教研室·项目进度）、`components/MyProjectsPanel.vue`（教研室·我的项目）、`components/ProjectConfigPanel.vue`（教研室·项目配置）、`views/ArchivesView.vue`、`components/TeacherArchiveTabs.vue`、`views/DashboardView.vue`、`layouts/MainLayout.vue`、`router/index.ts`、`api/maintenance.ts`、`api/archives.ts`

> 已删除：`components/CollegeDispatchPanel.vue`、`components/MaintenanceConfigPanel.vue`（旧发布/配置面板，被上列四个新面板取代）。

**后端**：`models/archive.py`、`models/maintenance.py`、`models/enums.py`、`services/archive_service.py`、`services/maintenance_chain_service.py`、`repositories/archive_repository.py`、`api/v1/endpoints/archives.py`、`api/v1/endpoints/maintenance.py`、`core/bootstrap_data.py`

**迁移**：`migrations/versions/0032_archive_system_rework.py`（archive_type / project_id / archived_at 三列 + 两个 CHECK + archive_member + review_record + maintenance_item.late_allowed / status 含 ready）。**未部署**，需 `alembic upgrade head`。

---

## 10. 验收标准

**维护档案**：教师只看得到自己的维护项 / 截止前可维护提交 / 提交后直接归档无审核态 / 截止后无法编辑 / 管理员可延期补交重新开放 / 更正归档档案生成新版本。

**项目档案**：一个项目只有一个负责人 / 协作人只能编辑自己的部分 / 协作人没有最终提交按钮 / 负责人有最终提交按钮 / 必填未完成不能提交 / 无审核人不能提交 / 提交后全部锁定 / 审核通过直接归档 / 退回回到负责人 / 只审最终成果。

**页面与权限**：学院只看项目下发+项目进度 / 教研室只看我的项目+项目配置+维护进度 / 教师看不到项目发布与项目配置 / 超管不参与业务下发配置 / 旧的年度任务、任务项、发布记录、改派、催办不再出现在菜单与页面。

**质量**：不允许旧任务概念在新项目页面回归；不允许两套独立系统；不做实时协同；不做过度设计；门禁（vue-tsc / eslint / build + pytest / ruff）全绿。

---

## 11. 本轮决策记录（需确认）

| # | 问题 | 本轮做法 |
|---|---|---|
| D1 | `archive.owner_user_id` 与现有 `responsible_user_id` | **不新增列**。现有 `responsible_user_id` 语义即负责人，pydantic Schema 对外输出 `owner_user_id`，service 层按 owner 口径用 |
| D2 | 用户建议的 `archive_version(archive_id, version_no, created_by, created_at, snapshot/source_ref)` | **复用现有 `ArchiveVersion` 表**（已有 archive_id/version_no/file_id），只加 `source_ref JSONB`，避免同名字段两处语义打架 |
| D3 | `review_record` | **新增表**，与 `sys_operation_log` 并存（log 管全量审计，review_record 管审核业务流水） |
| D4 | 项目档案的协作人维护项 | **复用** `maintenance_assignment` / `maintenance_item`，不新造维护项表——这是"不做成两套系统"的关键落点 |
| D5 | 旧年度任务表 | 只隐藏入口，**不删表不删数据** |
| D6 | 维护档案提交后 item 状态 | `maintenance_item.status` → `archived`；项目档案协作人提交自己的部分 → `ready` |
