# Phase 25 · 教师端权限与界面整改

**版本** v1 ｜ **日期** 2026-10-03 ｜ **状态** 代码已实施（后端种子 + 前端页面 + 文档），**未部署**
｜ **依据** 用户《教师端权限与界面整改方案》（14 章）+ 本项目铁律「先改 docs 再改代码、先开发不部署」

> 一句话：**把教师端从「半个管理员」改回「只会维护自己档案的普通教师」**——
> 权限、菜单、工作台、我的档案一次性收口；审核机制 / 审核授权 / 档案落库 / 档案按卷 / 正式档号 **一律不动**。

---

## 0. 整改目标

| # | 目标 | 落地方式 |
|---|---|---|
| 1 | 普通教师只保留**个人档案维护**能力 | 任务全系权限、统计、表库词条对教师关闭 |
| 2 | 取消任务发布 / 管理 / 审核 / 统计入口 | 菜单自动隐藏（`meta.permission` 与后端权限码同源） |
| 3 | 取消表库词条、多余配置入口 | `form_entry:view` / `statistics:view` 从 TEACHER 移除 |
| 4 | 审核机制、审核授权、档案落库不变 | **一行未动**（`review_grant`、`submit_archive`、`archive` 全链路） |

**完全冻结（本轮不许碰）**

```
review_grant / 审核授权页面 / 审核链解析 / 免审直通逻辑
档案提交与审核接口 / 档案落库 / 版本链 / PDF 归档
档案按卷（archive_group）—— 暂缓
正式档号重构与档案编号规则 —— 暂缓
statistics 统计口径与既有任务完成率（仅对教师关闭入口，引擎不动）
```

---

## 1. 教师最终导航

```text
工作台  / 我的档案  / 档案中心  / 基础配置(所属组织 / 表格库)  / 通知  / 个人中心(顶栏)
```

- 「我的档案」= 教师唯一的维护入口（`/maintenance/mine`），
  **Phase 24 的独立菜单「我的档案维护」已被删除**，功能并入此处（改名合并，不是新建）。
- 任务中心 / 维护管理 / 学院任务 / 表库词条 / 统计分析 / 系统配置 / 日志审计 保留为**管理层入口**，
  教师因**权限缺失自动隐藏**——不写角色白名单分支，保持「菜单即权限」单一口径。
- 直接输入 URL 会被后端 403（后端强制，不靠前端拦）。

> 实现：`frontend/src/layouts/MainLayout.vue` 的 `menuGroups` + `frontend/src/router/index.ts` 的 `meta.permission`。

---

## 2. 工作台整改（方案第三章）

删除：待我审核 / 审核授权 / 组织与权限 / 系统配置 / 统计分析 / 本学年完成率 / 普通任务统计 /
回退功能 / 无关快捷入口（含原 `quickLinks`）。

保留（全部只讲「我」的事）：

| 区域 | 内容 |
|---|---|
| 指标卡 | 待维护 · 即将到期(7天) · 已提交 · 已归档 |
| 列表 | 最近新增维护项 / 最近提交记录 / 最近归档记录 |
| 通知 | 我的通知（侧栏「通知」页 + 顶栏铃铛） |

- 教师走 `GET /maintenance/mine/summary` + `/maintenance/mine`；
  管理员无 `maintenance:self:*` 时**自动回退**到既有 workbench 任务项口径。
- 「已提交」= 已提交 + 审核中 + 已退回（三桶都还在审核链里、尚未落库）。
- 最近归档记录只看本人档案（SELF 数据范围已在后端强制）。

> 实现：`frontend/src/views/DashboardView.vue`（重写）。

---

## 3. 「我的档案」（方案第四章）

由 Phase 24 的「我的档案维护」改名合并而来，教师**只看到配置给自己的维护项**（服务端按 `user_id` 强制）。

| 列 | 说明 |
|---|---|
| 表号 / 表名 | `maintenance_item.entry_code` / `form_name` |
| 学年学期 | `termLabel(year, term)` → `2026-2027 第一学期` |
| 截止时间 | `deadline` |
| 状态 | 待维护 / 草稿 / 已提交 / 审核中 / 已归档（+ 派生标记「即将到期」「逾期」） |
| 操作 | 在线填报 / 上传附件 / 保存草稿 / 提交 / 查看 |

- 三个动作都跳到既有 `/forms/instances/:id`（`?section=fill|attach|draft`），**不新建填报页**。
- 「查看」= 只读详情对话框（含退回原因、关联档案入口）。
- 状态标签集中放 `src/utils/maintenanceStatus.ts`（含 `SUBMITTABLE_MAINTENANCE_STATUSES`），
  超过 7 天到期即「即将到期」，是派生标记，**不落库**（沿用 Phase 24 §2.5 结论）。

> ⚠ **待确认**：方案第四章要求列表出现「草稿」状态，但数据库 `maintenance_item.status` 的 CHECK
> 约束 `_ITEM_STATUSES` 只有 `pending/submitted/reviewing/rejected/completed/archived`（无 `draft`）。
> 当前实现：前端按概念展示「草稿」（对应 `pending` 且从未提交），**后端不写 `draft`**。
> 若要让草稿成为真状态，需改迁移（新增 `draft` + `maintenance_item.draft_at`），未擅自做。

---

## 4. 表库词条 / 统计分析 / 档案中心

| 章节 | 口径 |
|---|---|
| 表库词条（第五章） | 教师端删除；只留超管 / 授权管理员。教师「我的档案」只看**配置给自己的维护项**，不进词条页 |
| 统计分析（第七章） | 教师端删除 `statistics:view`，`/statistics` 菜单与路由对教师隐藏；统计引擎不动 |
| 档案中心（第六章） | **教师只看本人负责的档案**：`archive_service.visibility_clauses` 对 SELF 已强制（上传者 / 负责人 / 任务项负责人 / 授权），无需额外改动；落库与审核不变 |

---

## 5. 基础配置：所属组织 + 表格库（方案第八章）

| 菜单 | 路由 | 权限 |
|---|---|---|
| 基础配置 ▸ 所属组织 | `/org-permission?tab=members` | `department:view` |
| 基础配置 ▸ 表格库 | `/config-center?tab=forms` | `form:view` |

- 「所属组织」= 原「组织管理 + 人员管理」合并为**单一页面**：左组织树 + 右 Tab
  （本教研室成员 / 组织信息）。
- 教师因无 `department:create/update/delete`、`user:*` 权限，**页面内所有写操作按钮自然消失**，只看到只读列表；
  组织树再按本人所属学院/教研室裁剪（`restrictTree`），默认定位到本人教研室。
- 旧路径 `/organization`、`/users` 重定向到 `?tab=members`；未知 `tab` 值回落「本教研室成员」。

> 实现：`frontend/src/views/OrgPermissionView.vue`（重写，复用既有 `UsersView.vue` / `OrganizationView.vue`）。

---

## 6. 权限调整（方案第九章）★

### 6.1 教师权限面（最终 16 个）

**移除**：`task:view` / `task:submit` / `task:publish` / `task:manage`（Phase 24 D1 已撤）、
`form_entry:view`（本轮）、`statistics:view`（本轮）。

**保留**：

| 权限码 | 用途 |
|---|---|
| `maintenance:self:view/edit/submit` | 我的档案：查看 / 在线填表·上传附件 / 提交 |
| `archive:view` 及其 `create/update/delete/download/preview/print`、`archive:version:view/create` | 档案中心与本人档案 |
| `archive_category:view` | 看栏目（只读） |
| `form:view` | 表格本体只读（在线填表） |
| `department:view` · `user:view` | **只用于查看所属组织**，不提供任何管理权限 |

> `department:view` / `user:view` 保留是这次整改的显式决定：
> 教师需要看到自己属于哪个学院 / 教研室，但不能改组织、不能管人。
> 这是只读保留，**不是**管理权限。

### 6.2 管理端（方案第十章）

| 角色 | 变化 |
|---|---|
| 学院管理员 | **保留**发布学院任务（`maintenance:batch:publish`） |
| 教研室管理员 | **删除**发布任务 / 改派 / 催办，只做维护配置（承接学院任务 → 选教师 → 选词条 → 设周期/份数/必填/截止 → 生成维护项） |
| 超级管理员 | 保留表库词条 / 审核授权 / 系统配置 / 全平台兜底 |

### 6.3 计数变化

| 项 | 变化 |
|---|---|
| 权限码总数 | **62 → 62**（只调 TEACHER 的持有集，**不新增/不删除权限码**） |
| TEACHER 持有数 | 18 → **16** |
| 数据库 / 端点 / 迁移 | **无变化**（本轮纯权限种子 + 前端界面） |

---

## 7. 业务流程（不变）

```
超管 / 学院管理员 维护表库词条
学院管理员 ──新建学院任务──▶ 下发教研室
教研室管理员 ──维护配置──▶ 生成 maintenance_item（只通知「新增维护项」）
教师：「我的档案」在线填报 / 上传附件 → 保存草稿 → 提交
   └─ 复用手工通道建档（迁移 0027）→ 复用 submit_archive → 现有审核链 / 免审直通 → 档案落库
```

审核机制、审核授权、档案落库**与 Phase 23 / 24 完全一致**，本轮只在**入口层**做减法。

---

## 8. 需清理的代码（第十一步「清理死代码」）

- 无孤立视图文件：`views/*.vue` 全部被 router 或 `ConfigCenterView`/`OrgPermissionView` 引用，未删任何页面。
- 删除的是**入口与菜单引用**：`MainLayout.vue` 中独立的「我的档案维护」分组、
  原拍平的「人员与组织」「表格库与配置」两项；`router` 中相关 `meta.title` 改写。
- 状态映射抽到 `src/utils/maintenanceStatus.ts`（与既有 `taskStatus.ts` 并列），避免两套状态文案。
- 死代码复检结果：`ruff`（后端）干净；`vue-tsc` / `eslint` / `vitest` 全过。

---

## 9. 验收标准

| # | 用例 | 期望 |
|---|---|---|
| 1 | 教师登录 | 侧栏只有 工作台 / 我的档案 / 档案中心 / 基础配置 / 通知；**无任务中心、无统计分析、无表库词条** |
| 2 | 教师访问 `/task-center`、`/statistics`、`/form-entries` | 菜单不显示；直连被后端 403 |
| 3 | 教师「我的档案」 | 只见本人维护项；操作为 在线填报 / 上传附件 / 保存草稿 / 提交 / 查看 |
| 4 | 教师「工作台」 | 4 个指标（待维护/即将到期/已提交/已归档）+ 3 个最近列表；无完成率、无统计、无审核入口 |
| 5 | 教师「基础配置 → 所属组织」 | 组织树只到本人学院/教研室；只读，无新增/编辑/删除/角色分配按钮 |
| 6 | 教师「档案中心」 | 只看本人负责档案；提交/审核/落库流程不变 |
| 7 | 教研室管理员 | 无发布任务 / 改派 / 催办入口；只做维护配置 |
| 8 | 学院管理员 | 仍能发布学院任务 |
| 9 | 全角色回归 | 超管 / 学院 / 教研室 / 教师 四套菜单与权限矩阵与 `rbac.md` §5.2 一致 |
| 10 | 门禁 | `vue-tsc` 0 错 · `eslint` 0 错 · `vitest` 61 passed · `ruff` passed |

---

## 10. 实施顺序与落地状态（方案第十四条）

| 步 | 内容 | 状态 |
|---|---|---|
| 1 | 调权限（TEACHER 移除 `form_entry:view` / `statistics:view`） | ✅ `bootstrap_data.py` + `tests/test_rbac.py` + `tests/test_bootstrap_data.py` |
| 2 | 精简工作台 | ✅ `DashboardView.vue` 重写 |
| 3 | 合并任务中心为「我的档案」 | ✅ 路由改名 |
| 4 | 删除独立「我的档案维护」菜单 | ✅ `MainLayout.vue` |
| 5 | 删除教师表库词条和统计入口 | ✅ 权限隐藏（页面保留给管理层） |
| 6 | 合并基础配置（所属组织 / 表格库） | ✅ `OrgPermissionView.vue` 重写 |
| 7 | 所属组织合并（组织 + 人员） | ✅ 单页双 Tab |
| 8 | 教研室移除发布任务 / 改派 / 催办 | ✅ Phase 24 已撤 `task:publish`；`MaintenanceAdminView` 无发布入口 |
| 9 | 清理死代码 | ✅ 无孤立文件 |
| 10 | 文档同步 | ✅ `rbac.md` §5.2、`README.md`、本文件 |
| 11 | 全角色权限回归测试 | ⏳ 用例 1–10 见 §9；自动化门禁已过，联调未做（未部署） |

---

## 11. 部署注意

1. 角色权限绑在 `sys_role_permission` 数据里，**种子更新后必须跑 init_db（或 `scripts/sync_roles.py`）**，
   否则线上教师仍能看到任务中心 / 统计分析。
2. 前端为静态镜像：本地 `vite build` 后重打包镜像，且 `docker compose --build` 必带。
3. backend 重建后 `docker restart tams-prod-nginx-1`（上游 IP 缓存）。
4. 迁移无需执行（本轮无表结构变更，迁移 head 仍为 **0028**）。
