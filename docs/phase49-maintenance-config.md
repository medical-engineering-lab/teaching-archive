# Phase 49：维护档案配置闭环（撤销 / 改派 / 催办 / 修改配置 / 仅附件）

> 状态：**实施中**。文档先行（铁律「先 docs 后代码」）。
> 需求来源：`C:\Users\27560\Desktop\整改建议.docx`（8 段）+ 本轮提示词【一】–【九】。
> 范围：**只做维护档案配置闭环**；不动项目档案、不动 review_grant、不部署。

## 0. 需求原文（docx 8 段）

1. `？？？？？？` 页签改为 **维护档案配置**；
2. 最上方显示**配置教师**；
3. 整体显示**目前维护中的档案**，教研/学院管理员能 查看 / 撤销 / 改派 / 催办 / 修改配置；
4. **改派分两种**：重新派发（不保留进度）、保留改派（保留前人进度）；
5. **修改配置**只能改 截止时间、说明；
6. 下方「**新增维护档案**」按钮；
7. 新增表单：主题、表格（**非必选**，没选就没有表格）、学期（第一/第二/全学年）、截止日期、
   份数、必填；截止日期没配默认沿用学年配置的**结束日期**。

## 1. 页签名称

`TaskCenterView.vue` 两处 `<template #label><span>??????</span></template>` →
**维护档案配置**（学院 / 教研室同一名称，`v-if` 已按角色，教师端不出现——现状已满足）。

## 2. 数据模型（迁移 0039，唯一新增迁移）

| 对象 | 变更 | 原因 |
|---|---|---|
| `maintenance_assignment.form_id` | NOT NULL → **可空** | 「表格不是必选，没选就没有表格」= 仅附件维护 |
| `maintenance_item.form_id` | NOT NULL → **可空** | 同上（教师端无在线表，只传附件） |
| `maintenance_assignment` | 新增 `remark VARCHAR(500)` | 「修改配置」要能改**说明** |
| `ck_maintenance_item_status` | 放开加 `'cancelled'` | 撤销：不删记录、状态改 cancelled（配置与维护项都要落） |
| 新增部分唯一索引 `uq_maintenance_assignment_attach (department_task_id, user_id)` WHERE `form_id IS NULL` | | 旧唯一索引对 NULL 不去重；保证同一人同一来源只一条"仅附件"配置（幂等） |

`_ASSIGNMENT_STATUSES` 本就含 `'cancelled'`，无需改。

## 3. 截止日期默认（后端兜底，不只靠前端）

新增 `_deadline_default(session, year, term)`：查 `academic_year.get_by_start_year(year)`，

| 学期 | 取值 |
|---|---|
| 1（第一学期） | `term1_end_date` |
| 2（第二学期） | `term2_end_date` |
| 0（全学年） | `end_date` |

- `deadline` 传了 → 原样使用；
- 留空 → 取上表；**该学年不存在或对应结束日期缺失 → 400「请先配置学年与周期」**。

## 4. 接口

| 方法 | 路径 | 说明 | 权限（`require_all=False` 双路径） |
|---|---|---|---|
| POST | `/maintenance/assignments` | 生成维护项（form_id 可选 = 仅附件；截止默认） | `maintenance:assign` / `maintenance:override` |
| GET | `/maintenance/assignments` | **改为组织范围面板列表**（见 §5） | `maintenance:configure` / `maintenance:override` |
| PUT | `/maintenance/assignments/{id}` | **只允许改 截止时间 + 说明**，写审计；已有提交内容时改截止 → 通知维护教师 | `maintenance:configure` / `maintenance:override` |
| POST | `/maintenance/assignments/{id}/cancel` | 撤销：配置与维护项都 `cancelled`，不删记录；通知教师；审计 | 同上 |
| POST | `/maintenance/assignments/{id}/remind` | 催办：通知未完成教师；`dedup_key=assign:{id}:remind:{yyyy-mm-dd}` **按天去重**；审计 | 同上 |
| POST | `/maintenance/assignments/{id}/reassign` | 改派：`mode=reset`（重新指派，进度重置）/ `mode=keep_progress`（保留改派）；通知新旧教师；审计 | 同上 |
| GET | `/maintenance/assignments/{id}` | 查看：配置 + 维护项 + 主题/表格 + 历史记录（审计流水） | 同上 |

- 旧 `MaintenanceAssignmentUpdate` 保留但**不再被端点使用**（防越权改教师/主题/表格）；
- 权限用 `require_permissions(..., require_all=False)` 双路径：**教研室**持 `maintenance:configure`、
  **学院**持 `maintenance:override`（都不新增权限码，权限数保持 68）。

## 5. 组织范围（后端强制，不靠前端）

`_config_scope(principal)`：超管 → 全量；学院（`college_id`）→ 本院；教研室（`department_id`）→ 本室。
列表 / 查看 / 撤销 / 改派 / 催办 / 修改配置**统一走它**判定目标是否在范围内；
列表按 `maintenance_item.college_id / department_id` 过滤（无任务直配的配置不挂任务，
旧按 `department_task` 过滤会让管理员看不到自己配的）。

## 6. 改派两模式（不用一个布尔含糊处理）

```json
{ "mode": "reset", "user_id": 123, "reason": "原负责人调岗" }
{ "mode": "keep_progress", "user_id": 123, "reason": "工作交接" }
```

| | `reset` 重新指派 | `keep_progress` 保留改派 |
|---|---|---|
| 原配置 | `cancelled`（记录保留） | `user_id` 改为新教师 |
| 原维护项 | `cancelled`（进度不带走） | `user_id` 改为新教师，**状态/内容原样保留** |
| 新维护项 | 新建一条 `pending`（同表/学期/份数/必填/截止） | 不新建（原项继续） |
| 审计 | 都写 `reassign`（detail 带 mode / from_user / to_user / reason） | 同左 |
| 通知 | 原教师 + 新教师 | 原教师 + 新教师 |

改派目标教师必须在**同一组织范围**内（学院→本院教师、教研室→本室教师），后端校验。

## 7. 面板重做（`MaintenanceConfigPanel.vue`）

```text
[配置教师] 学院：先选本院教研室 → 再选教师（搜索 + 多选/全选）；教研室：本室教师
[目前维护中的档案] 教师 | 主题 | 表格（无表显示「仅附件」）| 学年/学期 | 截止时间 | 状态 | 操作
                  操作：查看 / 撤销 / 改派 / 催办 / 修改配置
[新增维护档案] 按钮 → 发起配置表单（主题必选、表格可选、学期、截止可空、份数、必填、说明）
```

- 查看：配置 + 维护项状态 + 退回原因 + 提交时间 + **历史记录**（审计流水）+ 关联档案入口（内容/附件在档案详情）；
- 改派：弹窗先选模式（重新指派 / 保留改派）→ 再选新教师 + 原因；
- 修改配置：只能改 截止时间、说明。

## 8. 测试（离线可跑）

`backend/tests/test_phase49_maintenance_config.py`：
- 截止默认映射（term 1/2/0 → 三字段）；
- schema：`form_id` 可空、`MaintenanceConfigUpdate` 只含 deadline/remark、`AssignmentReassign` mode 校验；
- 模型：`form_id` 可空、`remark` 列、item CHECK 含 `cancelled`、部分唯一索引存在；
- 端点注册（cancel/remind/reassign/detail）。
- 需真实库验证：撤销/改派/催办端到端、组织范围、通知去重。

## 9. 实施结果（2026-10-05）

### 已完成

| 层 | 文件 | 改动 |
|---|---|---|
| 迁移 | **新增** `0039_maintenance_config.py` | form_id 可空（配置+维护项）、`remark` 列、item CHECK 加 `cancelled`、部分唯一索引 `uq_maintenance_assignment_attach` |
| 模型 | `models/maintenance.py` | 同步（form_id 可空 ×2、remark、索引、`_ITEM_STATUSES` 加 cancelled） |
| 仓储 | `repositories/maintenance_repository.py` | `assignment_exists` 支持 `form_id=None`（`IS NULL` 判重） |
| Schema | `schemas/maintenance.py` | `Create.form_id` 可选 + `remark`；新增 `MaintenanceConfigUpdate`（只允许 deadline/remark）、`AssignmentReassign`（mode 两态）、`MaintenanceAssignmentRow`、`AssignmentHistoryRow`；`MaintenanceAssignmentRead.form_id`/`MaintenanceItemRead.form_id` 可空 |
| 服务 | `services/maintenance_chain_service.py` | `_config_scope`/`_assert_in_scope`（组织范围）、`_deadline_default`（学年周期兜底）、`_config_audit`/`_assignment_history`（审计流水）、`create_assignments`（仅附件 + 截止默认）、`update_assignment`（受限 + 通知 + 审计）、`cancel/remind/reassign_assignment`、`get_assignment_detail`、`list_assignments` 重写（按 `maintenance_item.college_id/department_id` 过滤） |
| 端点 | `api/v1/endpoints/maintenance.py` | `GET/PUT /assignments/{id}`、`POST .../cancel`、`.../remind`、`.../reassign`；权限双路径 `_config_panel`（configure/override）与 `_config_panel_write`（assign/override），学院/教研室都能用 |
| 前端 | `views/TaskCenterView.vue` | 两处页签 `??????` → **维护档案配置** |
| 前端 | `api/maintenance.ts` | 行/详情/历史类型 + `getAssignmentDetail` / `cancelAssignment` / `remindAssignment` / `reassignAssignment` / `updateAssignmentConfig`；`createMaintenanceAssignments.form_id` 可选；`listAssignments` 返回行类型 |
| 前端 | **重做** `components/MaintenanceConfigPanel.vue` | 配置教师（学院先选教研室）/ 目前维护中的档案（仅附件标签 + 五个操作）/ 新增维护档案表单 / 改派两模式弹窗 / 修改配置弹窗 / 查看弹窗（含历史记录） |
| 前端 | `utils/maintenanceStatus.ts` | 状态文案加 `cancelled: 已撤销` |

### 门禁（2026-10-05）

| 门禁 | 结果 |
|---|---|
| 后端 ruff | `All checks passed` |
| 后端 pytest | **9 failed（本机无 PG 环境类）/ 498 passed / 10 skipped**（新增 Phase 49 测试 13 条） |
| 后端 mypy | **19 条（历史欠债，新增 0）** |
| 迁移链 | `alembic heads` → 单 head **0039_maintenance_config** |
| 前端 vue-tsc / eslint | **0 / 0** |
| 前端 vitest | **19 files / 104 tests 全绿** |
| 前端 build | **15.34s** |

### 剩余风险 / 未做

- **仅附件维护的教师端上传入口**：仅附件维护项没有在线表格，`submit_item` 已明确拒绝
  （提示"请直接上传附件"）；教师端需要一个"上传附件 → 完成维护"的入口（建议下一轮做：
  在教师档案中心给仅附件维护项加"上传附件"动作，复用既有附件上传）。
- 撤销/改派/催办的**端到端**（真实库）与通知按天去重的实际效果需部署环境验证。
- `keep_progress` 改派只迁移 `maintenance_item.user_id`（在线表实例随维护项走）；
  已产生的档案/附件历史不改写。
- 列表历史记录直接读审计流水（`sys_operation_log`），只保留最近 50 条。

## 10. 风险（实施前评估，保留备查）

- 维护项新增 `cancelled` 状态：教师端页签不显示它（撤销即"不再需要维护"），统计桶不含它；
- 保留改派只迁移 `maintenance_item.user_id`（在线表实例归属随之可编辑），
  已上传到档案的附件/版本随档案走，不改写历史；
- 截止默认强依赖学年配置：未配学年时保存被拒（按需求 §三.9）。

## 11. 2026-10-05 增补：「目前维护中的档案」新加项目类型 / 项目名

- 需求：同一主题 / 表格在多条项目下重名，列表分不清是哪条项目 → 表头新增两列。
- 列位：`教师 | 项目类型 | 项目名 | 主题 | 表格 | 学年/学期 | 截止 | 状态 | 操作`。
- 口径（与「我维护的档案」一致）：`archive_type === 'PROJECT'` → 类型标签「项目档案」并显示
  `project_name`（档案名）；否则「维护档案」且项目名显示 `—`。
- 数据源：后端 `GET /maintenance/assignments` 早已返回 `archive_type` / `project_name`，
  本轮**只改前端展示**，不动接口与数据。
- 门禁：vue-tsc 0 / eslint 0 / vitest 158 passed（新增 1 条「表头含两列」契约用例）/ build OK。
