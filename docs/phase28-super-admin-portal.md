# Phase 28 —— 超管端精简改造（设计稿 · 待拍板）

> ⚠️ 本设计稿（超管端 6 项导航）已被 Phase 29「任务系统重做（收口主线）」取代，见 [phase29-task-system-rework.md](phase29-task-system-rework.md)。

> 状态：**只落设计，代码一行未动**（遵循「先改 `docs/` 再改代码」铁律）。
> 定位：超管端从「系统治理 + 业务操作 + 个人任务 + 统计」混装的工作台，收敛为
> **治理为主、兜底为辅**——先发现异常，再处理兜底，需要时进配置 / 查档案 / 看统计。

---

## 0. 现状实测（2026-10-03）

### 0.1 超管当前可见菜单（`MainLayout.vue` 双裁剪实测）

| 菜单 | 路由 | 权限码 / 角色 |
|---|---|---|
| 工作台 | `/dashboard` | 无（人人可见） |
| 任务中心 | `/task-center` | `task:view` |
| 档案中心 | `/archives` | `archive:view` |
| 统计分析 | `/statistics` | `statistics:view` |
| 人员与组织 | `/org-permission?tab=members` | `department:view` + `MANAGEMENT_ROLES` |
| 表格库与配置 | `/config-center` | `form:view` + `MANAGEMENT_ROLES` |
| 通知 | `/notifications` | 无（人人可见，顶栏亦有铃铛） |
| 系统配置 | `/system/configs` | `system:config` |
| 日志审计 | `/logs` | `log:view` |

合计 **9 项主功能 + 通知**（无独立「基础配置 / 系统治理」子菜单）。

### 0.2 无菜单但超管可达（旧书签 / 直接输 URL / 页内 tab）

| 入口 | 路由 | 说明 |
|---|---|---|
| 表库词条 | `/form-entries` | `form_entry:view`（仅超管） |
| 学院任务 | `/maintenance/batches` | `maintenance:batch:view` |
| 我的档案 | `/maintenance/mine` | `roles ∈ {TEACHER, DEPARTMENT_ADMIN}`（超管隐藏） |
| 角色权限 | `/config-center?tab=roles` | 页内 tab |
| 审核授权 | `/config-center?tab=grants` | 页内 tab |
| 学年学期 | `/config-center?tab=years` | 页内 tab |
| 组织信息 | `/org-permission?tab=org` | 页内 tab |

### 0.3 后端可用能力（本轮可直接复用，无需新建）

| 能力 | 端点 / 函数 | 缺口 |
|---|---|---|
| 系统状态（DB/Redis/存储） | `GET /api/v1/system/health` | 匿名即可读；**无 Worker、无最近备份** |
| 审核链缺口 | `review_grant_service.missing_reviewer_orgs()` | **已在 service、无端点** |
| 全局统计 | `/statistics/overview\|colleges\|departments\|categories\|file-types\|completion\|missing` + `/statistics/maintenance/overview\|teachers` | 「审核效率」「归档统计」**无端点** |
| 待我审核（档案 / 任务项） | `/archives?status=submitted`、`/archive-task-items?status=reviewing` | **「待兜底审核」恒为 0**，见 §4.2 |
| 日志审计 | `/operation-logs`、`/login-logs`、`/logs/export` | 无 |
| 最近备份 | — | 只有运维脚本 `scripts/backup.sh` / `restore.sh`，**无落库记录** |

### 0.4 边界（本轮一律不改，沿用 Phase 23/24/27 铁律）

档案按卷、档案中心大改、正式档号重构、`archive_annual_task` 既有链路、审核链 v2 判定（`auto_approved`）。

---

## 1. 超管最终菜单（6 项 + 通知）

```text
总览
兜底审核
档案中心
统计分析
基础配置
系统治理
通知（顶栏铃铛 + 通知中心）
```

### 1.1 菜单映射（方案第十一章 + 实测落位修正）

| 原菜单 / 入口 | 新位置 | 实现要点 |
|---|---|---|
| 工作台 | **总览** | `DashboardView` 增超管分支 |
| 任务中心 | **兜底审核** | 超管不再有「任务中心」一级菜单 |
| 我的档案维护 | 删除 | 超管本就不可见，路由 `/maintenance/mine` 保留给教师/教研室 |
| 维护管理 / 学院任务 | **兜底审核 / 统计分析** | 超管不再进入下发链路；能力由「兜底审核 ▸ 审核链缺口」+「统计分析 ▸ 任务与维护」承接 |
| 表库词条 | **基础配置 ▸ 表库词条** | `/form-entries` 挂到子菜单 |
| 档案中心 | 档案中心（不变） | 本轮不改 |
| 统计分析 | 统计分析（变 6 tab） | 见 §6 |
| 人员与组织 | **基础配置 ▸ 组织与人员** | `/org-permission?tab=` 重构 |
| 表格库与配置 | **基础配置 ▸ 表库目录** | `/config-center?tab=forms` |
| 系统配置（`/system/configs`） | **系统治理 ▸ 系统参数** | 页内加「学年学期」「档案编号规则」等 tab |
| 日志审计 | **系统治理 ▸ 日志审计** | `/logs` 挂到子菜单 |
| 审核授权（config-center tab） | **系统治理 ▸ 审核授权** | 保持 `/config-center?tab=grants` 或升独立路由 |
| 角色权限（config-center tab） | **系统治理 ▸ 角色权限** | 同 tab 归属 |
| 通知 | 通知（不变，顶栏） | — |

> **实现约束**：`MainLayout.vue` 的 `MenuGroup.children` 目前只有一套（教师用「基础配置」）。
> 方案：`menuGroups` 支持同一 `title` 定义两套入口——一套 `flat: true`（非超管走），一套
> `flat: false` 带 `roles: ['SUPER_ADMIN']` 子菜单（超管走），沿用现有 `permission + roles`
> 双裁剪，**不改 `leafVisible/menus` 逻辑**，避免教师/教研室/学院端回归。

---

## 2. 总览（超管版）

`GET /dashboard/workbench` + 新增治理端点，不展示业务角色日常指标。

### 2.1 卡片（固定 4 张）

| 卡片 | 口径 | 数据源 |
|---|---|---|
| 待兜底审核 | 因审核链缺失而免审直通的条目数（近 30 天）+ 当前待超管处理的异常 | §4 口径（D1 定） |
| 审核链缺口 | 未配置审核授权的组织数（学院 + 教研室） | `missing_reviewer_orgs()`（需端点） |
| 系统告警 | health 非 ready + 待处理异常条数 | `GET /system/health` |
| 今日归档 | 今日 `archived` 档案数 | `GET /statistics/archives/archived` |

### 2.2 待处理事项 / 最近变更 / 系统状态

- **待处理事项**：审核链未配置（跳「兜底审核 ▸ 审核链缺口」）、待超管兜底、系统配置异常、数据异常提醒（今日常见：待转换卡死、`edit_pdf_dirty` 悬挂）。
- **最近变更**：最近配置修改（`PUT /system/configs/*`）、最近审核授权变更（`review_grant` 审计）、最近角色权限变更（`PUT /roles/{id}/permissions`）——均从 `operation_log` 聚合（OperationType 过滤）。
- **系统状态**：数据库 / Redis / Worker / 存储 / 最近备份（最近备份待 D4 定，未定时置「—」）。

---

## 3. 兜底审核

```text
兜底审核
  ├─ 待我审核
  ├─ 审核链缺口
  └─ 已处理
```

- **待我审核**：审核对象 / 来源（任务项·档案·维护项）/ 学院-教研室 / 提交人 / 提交时间 / 操作。**列固定六列，不做任务管理大盘**。
- **审核链缺口**：学院未配置审核人、教研室未配置审核人、审核授权已失效（软删/过期）、授权对象已停用；每条可直达「系统治理 ▸ 审核授权」。
- **已处理**：近 30 天超管兜底动作记录（`operation_log` OperationType.REVIEW）。

### 3.1 ⚠ 关键冲突（D1，必须拍板才能实施）

**当前代码里「待兜底审核 / 待我审核」恒为 0。**

审核链 v2（2026-10-02 已拍板并实施）：

- `task_service.py:1187` `auto_approved = not reviewers` → 免审直通 `completed`，**不调 `notify_submitted`**；
- `archive_service.py:1700` `auto_approved = is_super or not reviewers` → 免审直通 `archived`，**不调 `notify_archive_submitted`**。

也就是说「审核链没配置人」的结果是**免审直通**，而不是「转到超管兜底」。方案第三章
「审核链未配置的兜底审核 / 无审核人的免审归档兜底」与这一拍板**正面冲突**。

三个可行口径：

| 选项 | 做法 | 代价 |
|---|---|---|
| **A. 只读告警（推荐）** | 「待兜底审核」= 近 30 天 `auto_approved` 条目数（来自审计 `detail.auto_approved`）+ 缺口组织数；「待我审核」= 现有 `/archives?status=submitted` / 任务项 reviewing 的**全局视图**（超管可审，但不产生新状态），不做「免审→兜底」的重新派单 | 零 submit 逻辑改动，**不回退 Phase 23 v2 拍板** |
| B. 恢复显式兜底 | submit 时审核链为空 → 不自动 completed，进「待超管兜底」池并通知超管 | **回退审核链 v2**，改 2 处 submit + 状态语义 + 全套文档/测试，风险最高 |
| C. 异常补审入口 | 新增「特殊异常审核」：仅处理已跳过审核的条目（人工强制通过/退回），不参与常规免审直通 | 中：需新端点 + 状态复用说明，语义最贴近方案原意但页面会长期空置 |

---

## 4. 档案中心 / 统计分析 / 基础配置 / 系统治理

### 4.1 档案中心（本轮不动）

超管保留查看全部档案、搜索、预览、下载、恢复、永久删除、查看版本、查看审核记录；
**不引入**档案按卷、档案中心大改、正式档号重构。

### 4.2 统计分析（6 tab）

| tab | 现有端点 | 是否新增 |
|---|---|---|
| 学校总览 | `/statistics/overview` | 否 |
| 学院对比 | `/statistics/colleges` | 否 |
| 教研室分析 | `/statistics/departments` | 否 |
| 任务与维护 | `/statistics/maintenance/overview` + `/teachers` | 否 |
| 审核效率 | — | **+1 端点** |
| 归档统计 | — | **+1 端点**（今日归档 / 按月归档量 / 转换成功率） |

超管看全局与异常，不再出现逐教师操作明细（教师明细下钻保留在「任务与维护」内）。

### 4.3 基础配置

```text
基础配置
  ├─ 组织与人员   /org-permission（超管：左侧全局组织树 + 右侧成员/岗位/详情；现有「本教研室成员」「组织信息」两 tab 扩为全局模式）
  ├─ 表库目录     /config-center?tab=forms（85 表目录、字段、版本、预览、主题）
  └─ 表库词条     /form-entries（责任层级/维护方式/周期覆盖/父子表/默认必填/默认份数/是否允许下发；仍仅超管）
```

学年学期（`/config-center?tab=years`）按方案第七章归入**系统治理 ▸ 系统参数**（D6）。

### 4.4 系统治理

```text
系统治理
  ├─ 审核授权   /config-center?tab=grants（学院审核人 / 教研室审核人 / 审核范围 / 有效期）
  ├─ 角色权限   /config-center?tab=roles（角色 / 权限 / 数据范围）
  ├─ 系统参数   /system/configs（档案编号规则 / 上传限制 / 转换参数 / 通知策略 / 学年学期）
  └─ 日志审计   /logs（操作日志 / 登录日志 / 审核日志 / 配置变更日志 / 数据清理日志，仅超管）
```

---

## 5. 权限边界（本轮不动权限码）

| 项 | 结论 |
|---|---|
| 权限码总数 | 维持 **63**，本轮不新增、不撤销（避免 `init_db` 大改与既有测试断言连锁） |
| 超管持有 | 63（全量）不变 |
| 菜单裁剪 | 只动 `MainLayout` 的导航结构 + 路由 `meta.title`，**不改 `sys_role_permission` 数据** |
| 按钮级 | 被合并页（任务中心、ConfigCenter 的 forms tab 等）里超管用不到的写按钮，按 `hasPermission` 隐藏，不由权限码控制 |
| 初始化 | 部署时**仍需跑 `init_db`**（Phase 25–27 累积的权限/菜单同步，否则线上仍见旧菜单） |

---

## 6. 后端改动清单（估算 +5 端点，201 → 206）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/review-grants/missing` | `review:grant:view` | 复用 `missing_reviewer_orgs()`，返回未配置组织清单（跳「审核链缺口」） |
| GET | `/system/status` | `system:config` | DB/Redis/Storage（复用 health 探测）+ Worker（celery inspect ping）+ last_backup（配置项/D4） |
| GET | `/statistics/review-efficiency` | `statistics:view` | 平均审时、退回率、各层级审核量 |
| GET | `/statistics/archives/archived` | `statistics:view` | 今日/按月归档量、转换成功率 |
| （D1=C） | 兜底审核列表 + 强制通过/退回 | — | 仅在 D1 选 C 时追加 1–2 个端点 |
| （D3/D4） | Worker、最近备份 | — | 仅在 D4 定案后追加 |

**不改**：`task_service.submit_item`、`archive_service.submit_archive` 的 `auto_approved` 判定（D1=B 时除外）。

---

## 7. 前端改动清单

| 文件 | 改动 |
|---|---|
| `layouts/MainLayout.vue` | `menuGroups` 支持「同 title 两套入口」（flat 给非超管、submenu 给超管），教师/教研室/学院零回归 |
| `views/DashboardView.vue` | 增 `isSuper`（治理版 4 卡 + 待处理 + 最近变更 + 系统状态），现有教师/教研室/学院三分支不动 |
| 新 `views/ReviewFallbackView.vue`（或 TaskCenterView role 分支，D2） | 三 tab：待我审核 / 审核链缺口 / 已处理 |
| `views/StatisticsView.vue` | 改造为方案第五章 6 tab，现有维护大盘并入「任务与维护」 |
| `views/OrgPermissionView.vue` | 超管全局模式（全局组织树 + 成员/岗位），非超管保持原样 |
| `views/ConfigCenterView.vue` | 学年学期 tab 去掉（迁系统参数）；表库目录保留 |
| `router/index.ts` | 子菜单路由与旧路径重定向（`/task-center` 仍可由学院/教师访问；超管入口改 `/review-fallback`） |
| `api/*.ts`、`utils/*` | 新增 4 个端点的类型与请求函数、状态/来源标签 |

---

## 8. 决策点（待拍板，拍板前不动代码）

| # | 问题 | 建议 |
|---|---|---|
| **D1** | 「待兜底审核 / 待我审核」恒为 0，与审核链 v2 冲突，选 A 只读告警 / B 恢复兜底派单 / C 异常补审入口 | **A**（守住 Phase 23 拍板），若要"真兜底"再考虑 C |
| **D2** | 兜底审核是独立路由 `/review-fallback`（新页面）还是复用 `/task-center` 的 role 分支？方案第十一章把「任务中心」整个改成「兜底审核」 | 独立页面，避免与学院端同名「任务中心」冲突 |
| **D3** | 超管「任务中心」入口移除后，超管的 `task:publish` 等按钮（任务发布/分配）是否一并隐藏 | 本轮只裁菜单+隐藏按钮，权限码保留（§5） |
| **D4** | 系统状态里的 **Worker** 与 **最近备份** 无数据源：Worker 走 celery inspect（可行）；最近备份只有 `scripts/backup.sh`，无落库 | Worker 做；**最近备份先置「—」**，或给运维脚本加写 `sys_config.backup.last_at` |
| **D5** | 「统计分析」的审核效率 / 归档统计 2 个新端点是否本轮一起做 | 做（否则两个 tab 无数据），否则本轮只做 4 个 tab |
| **D6** | 学年学期落「系统治理 ▸ 系统参数」还是留在「表库目录」 | 按方案第七章 → 系统参数 |
| **D7** | 基础配置 ▸ 组织与人员 是否需要「全局组织树 + 成员/岗位」的超管专属模式 | 做（现有页只有本教研室/本组织视角） |
| **D8** | 总览「今日归档」「最近变更」的数据源口径（今日归档=档案 `archived_at` 当日；最近变更=`operation_log` 三类 OperationType 近 10 条）是否认可 | 认可即可 |

---

## 9. 实施步骤（拍板后按顺序）

1. **文档 + 拍板 D1–D8**（本轮已完成设计，等确认）。
2. **后端**：+4~5 端点 → ruff / mypy / pytest 回归（守卫既有 37 条历史红不算新增）。
3. **前端 IA**：`MainLayout` 多套导航 + 路由重定向（先保证四角色零回归）。
4. **前端页面**：总览（超管版）、兜底审核、统计分析 6 tab、基础配置/系统治理子菜单、组织与人员全局模式。
5. **门禁 + 文档同步**：eslint / vue-tsc / vitest / vite build + pytest/ruff/mypy；`README.md`、`rbac.md`、`frontend.md` 同步；工作记忆。
6. **部署（用户发话才动）**：`alembic upgrade head`（本轮预计无新增迁移）→ **init_db 同步菜单/权限数据** → 前端本地 build 重打包静态镜像 → backend 重建 → `docker restart tams-prod-nginx-1`。

---

## 10. 验收标准（方案第十二章对照）

1. 超管一级菜单恰为 **6 项 + 通知**（总览/兜底审核/档案中心/统计分析/基础配置/系统治理），无「工作台」「任务中心」「人员与组织」「表格库与配置」「系统配置」「日志审计」独立项。
2. 总览 4 卡（待兜底审核 / 审核链缺口 / 系统告警 / 今日归档）+ 待处理事项 + 最近变更 + 系统状态，且**不出现**本学期待办、即将到期、已逾期、已退回、完成率、最近提交/退回/上传。
3. 兜底审核三 tab 可跳转，审核链缺口每条直达「系统治理 ▸ 审核授权」。
4. 统计分析 6 tab 全有数据（或明确置空原因）；教师明细下钻只在「任务与维护」内。
5. 基础配置 3 子项、系统治理 4 子项均可点达；表库词条仅超管可编辑。
6. 权限码仍 **63**，超管持有 63，`sys_role_permission` 除 init_db 外无手工改动。
7. 教师 / 教研室 / 学院三端菜单与 Phase 25–27 收尾状态**完全一致**（零回归）。
8. 门禁全绿：eslint 0 · vue-tsc 0 · vitest 全过 · build 成功；ruff 全绿 · mypy 改动文件 0。
