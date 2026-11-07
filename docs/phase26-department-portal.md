# Phase 26 · 教研室管理员端权限与界面整改

> 状态：**已实施（2026-10-03）· 未部署**（沿用「先开发、不上线」铁律）
> 依据：《整改建议教研.docx》第十四章方案 + 用户补充（保留工作台但按简化版处理）
> 边界：**审核机制 / 审核授权 / 档案落库方式 / 档案按卷 / 正式档号本轮一律不改**

---

## 0. 本轮范围

### 0.1 做三件事

1. **菜单收敛**：教研室管理员最终导航固定为 6 项 ——
   `工作台 / 任务中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置`。
2. **任务中心三板块**：`我维护的档案项` / `档案配置` / `待我审核`
   （原「我的任务项」改名，原「我发布的任务」+ Phase 24 独立「维护管理」合并为「档案配置」）。
3. **工作台轻量化**：保留但只做简化版（3 卡 + 快捷入口 + 最近记录）。

### 0.2 完全冻结（本轮一行都不许碰）

- 审核机制（`review_grant`、审核链 v2 免审直通口径）
- 档案落库方式（迁移 0027 手工通道 + 在线选表建档）
- 档案按卷、正式档号重构
- 既有 `archive_annual_task` 链路（与新维护链路并存，不合并）

### 0.3 已删除的入口（教研室端）

| 入口 | 去向 / 说明 |
|---|---|
| 学院任务 | 独立菜单删除；承接动作下沉到「档案配置 ▸ 待落实学院任务」 |
| 维护管理 | 独立页删除（`MaintenanceAdminView.vue` 已删），合并为 `MaintenanceConfigPanel` 组件挂在「档案配置」 |
| 表库词条 | 删除（业务属性只留超管，见方案第八章）；教研室只选表格、不配置词条 |
| 日志审计 | 删除（`log:view` / `log:export` 从教研室种子撤销 → 菜单按 `permission` 自动隐藏） |
| 年度任务管理 | 从任务中心删除（含「一键派发」与年度任务预设 UI；发布入口统一走「发布记录 / 发布任务」） |
| 任务管理大盘 / 全量任务大盘 | 删除，统计口径由「统计分析」承载 |
| 复杂统计入口 | 删除，只保留「统计分析」页 |

---

## 1. 最终菜单（两套 IA 并存）

`MainLayout.vue` 的 `menuGroups` 同时容纳教师端 5 项与教研室端 6 项两套 IA，
由 `roles` 白名单 + `permission` 双重裁剪，互不干扰：

| 菜单 | 渲染条件 | 教师 | 教研室 | 学院 | 超管 |
|---|---|:--:|:--:|:--:|:--:|
| 工作台 | 恒显示 | ✓ | ✓ | ✓ | ✓ |
| 任务中心 | `task:view` | —（Phase 24 已撤） | ✓ | ✓ | ✓ |
| 我的档案 | `maintenance:self:view` | ✓ | — | — | — |
| 档案中心 | `archive:view` | ✓ | ✓ | ✓ | ✓ |
| 统计分析 | `statistics:view` | —（Phase 25 已撤） | ✓ | ✓ | ✓ |
| 人员与组织 | roles ∈ {超管, 学院, 教研室} | — | ✓ | ✓ | ✓ |
| 表格库与配置 | roles ∈ {超管, 学院, 教研室} | — | ✓ | ✓ | ✓ |
| 基础配置（子菜单） | roles = TEACHER | ✓ | — | — | — |
| 通知 / 系统配置 | 恒显示 | ✓ | ✓ | ✓ | ✓ |
| 维护管理 | roles ∈ {超管, 学院} | — | — | — | ✓ |
| 学院任务 | roles ∈ {超管, 学院} | — | — | — | ✓ |
| 表库词条 | roles = 超管 | — | — | — | ✓ |
| 日志审计 | `log:view` | — | — | — | ✓ |

> 「日志审计」不写白名单，纯靠 `log:view` 裁剪：Phase 26 撤销教研室 `log:view` 后，
> 该菜单对教研室自动消失，无需再改 `menuGroups`。

---

## 2. 工作台（简化版）

| 区域 | 内容 |
|---|---|
| 顶部 3 卡 | 待配置（`metrics.pending_count`）/ 待审核（`metrics.reviewing_count`）/ 维护进度（`completion_rate`） |
| 快捷入口 | 进入任务中心 / 查看统计分析 / 查看档案中心 |
| 最近记录 | 最近生成的维护配置（`listAssignments`）/ 最近提交维护项 / 最近待审核记录 / 最近已归档 / 通知 |

**不出现**：年度任务管理、任务发布、学院任务、全量任务大盘、复杂统计、日志入口、表库词条。

判定口径：`isMine = hasPermission('maintenance:self:view')`
→ 教师走 4 卡版（待维护 / 即将到期 / 已提交 / 已归档），管理台走 3 卡版，同一文件双分支。

---

## 3. 任务中心三板块

```text
任务中心
  ├─ 我维护的档案项   —— 表号 / 表名 / 学年学期 / 截止 / 状态 / 操作
  │                      （原「我的任务项」，教师也复用同一页）
  ├─ 档案配置         —— <MaintenanceConfigPanel>
  │                       ├ tab 待落实学院任务（department_task 承接）
  │                       ├ tab 教师维护配置（教师 | 应维护表 | 必填 | 份数 | 截止 | 状态，行内编辑）
  │                       └ tab 生成结果（el-descriptions + el-progress）
  │                      + 学院/超管：发布记录 + 发布任务（task:publish）
  └─ 待我审核         —— 档案审核（archive:review）+ 任务项审核（task:review），
                          入口仍由「审核授权」决定（is_reviewer），与职务无关
```

- `canConfigureArchive = department_task:view && maintenance:configure` → 渲染配置面板；
  不满足则显示「当前角色没有档案配置权限」空态（教研室专属）。
- `canPublish = task:publish` → 额外渲染发布记录卡片（改派 / 催办 / 撤销 / 删除记录 / 发布任务）。
- 档案配置保存即生成 `maintenance_item`（幂等）并发「新增维护项」通知；
  **本组件不产生任何审核动作**。
- `/maintenance/admin` 路由改为 `redirect: { name: 'task-center' }`，不再有独立维护管理页。

---

## 4. 权限调整（方案第十二章 · 已落到种子）

### 4.1 撤销（DEPARTMENT_ADMIN）

| 权限码 | 说明 |
|---|---|
| `form_entry:view` | 表库词条业务属性只留超管（方案第八章） |
| `log:view` / `log:export` | 方案第十一章「日志删除」，菜单随之隐藏 |

### 4.2 保留（要点）

`department:view`、`user:view/create/update/import/assign_role/reset_password`、
`archive_category:view/update/assign_responsible`、`archive:*`（view/create/update/delete/download/preview/print/version:view/version:create/review）、
`task:view/manage/submit/review`、`form:view/fill`、`department_task:view`、
`maintenance:configure/assign/view_department`、`statistics:view`。

`maintenance:batch:view` **保留但不用于界面**：学院任务入口只在学院管理员端，
菜单对教研室隐藏；该码不回收，避免影响学院下发链路的兼容判断。

### 4.3 计数

| 项目 | 变化 |
|---|---|
| 原子权限码总数 | **62 → 62**（只调授予面，不新增/不删除权限码） |
| DEPARTMENT_ADMIN 持有 | 34 → **32**（撤 `form_entry:view`、`log:view`） |
| TEACHER 持有 | 16（不变） |

守卫测试：`test_bootstrap_data::test_department_admin_permission_surface`
断言 12 个保留权限 ⊆ DEPARTMENT_ADMIN，且
`{log:view, log:export, form_entry:view, form_entry:manage, task:publish}` 与之 **disjoint**。

---

## 5. 文件清单

| 文件 | 动作 |
|---|---|
| `backend/app/core/bootstrap_data.py` | `_DEPARTMENT_ADMIN_PERMISSIONS` 撤 `form_entry:view` / `log:view` |
| `backend/tests/test_bootstrap_data.py` | 新增 `test_department_admin_permission_surface` |
| `frontend/src/layouts/MainLayout.vue` | 菜单重构（两套 IA 并存，`roles` 白名单 + `permission` 双裁剪） |
| `frontend/src/router/index.ts` | `/maintenance/admin` → redirect 任务中心 |
| `frontend/src/views/TaskCenterView.vue` | 重写为三板块（原 2947 行） |
| `frontend/src/components/MaintenanceConfigPanel.vue` | 新增：档案配置面板 |
| `frontend/src/views/DashboardView.vue` | 重写：教师 4 卡 / 管理台 3 卡双版本 |
| `frontend/src/views/MaintenanceAdminView.vue` | 删除（合并进任务中心） |

---

## 6. 验收门禁

| 项 | 结果 |
|---|---|
| `vue-tsc --noEmit` | 通过（0 error） |
| `eslint .` | 0 error / 0 warning |
| `vitest run` | 61 passed / 61 |
| `vite build`（JS API） | 成功（TaskCenterView 单独 chunk 48.7 kB） |
| `pytest test_bootstrap_data / test_rbac / test_logs` | 30 passed / 5 failed（1 条 Phase 24 历史红 + 4 条 `test_logs` 连不上 DB/Redis，均为历史欠债，非本轮引入） |

---

## 7. 部署注意

- `sys_role_permission` 在数据库里，**必须跑 `init_db`（或 `scripts/sync_roles.py`）同步**，
  否则线上教研室管理员仍能看到多出来的「日志审计 / 学院任务 / 维护管理」菜单项。
- 前端为静态镜像，改前端后须本地 build 再重打包；backend 重建后须 `docker restart tams-prod-nginx-1`。
- 本轮**未部署**，按用户指令停在「开发完成」。
