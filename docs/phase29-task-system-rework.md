# Phase 29：任务系统重做（收口主线，先冻结再清理）

> 状态：**只落设计 + 第 1 轮（菜单矩阵）已实施**，代码其余部分一行未动，未部署。
> 依据：用户 2026-10-03《任务系统重做方案》+ 同日《先收口，再清理，最后补功能》。
> 铁律延续：**先改文档再改代码**；每轮结束停下汇报、等确认再进下一轮；审核链 v2 / 档案落库 / 档案按卷 / 正式档号本轮一律不改。

---

## 一、最重要的结论：领域模型**不用重做**

方案第二章的 5 张业务表，与 Phase 24 已落地的 4 张表（+ 表库词条）**几乎 1:1 已存在**。
本项目**不新建 `project / project_form / project_department / archive_config / archive_item` 五张表**，
而是**沿用现有表、只改命名口径（UI 文案 + 文档）与补齐缺口**。逐字段对账：

| 方案定义 | 现有实现 | 对账 |
|---|---|---|
| `project`（学院项目） | `task_batch`（`backend/app/models/maintenance.py`） | ✅ 字段等价：`batch_no`↔`project_no`、`title`↔`name`、`year/term/college_id/deadline/status/created_by` 全在；状态值 `draft/published/in_progress/partial/completed/cancelled` 完全一致 |
| `project_form`（项目含哪些表） | **不存在** | ⚠️ 缺口，见 §3.1 D3 |
| `project_department`（下发教研室） | `department_task` | ✅ 等价（`batch_id`/`college_id`/`department_id`/`status`/`deadline`/`accepted_by`/`accepted_at`）；状态值少了 `configuring`，见 D3 |
| `archive_config`（教研室配教师） | `maintenance_assignment` | ✅ 完全等价（`department_task_id`/`user_id`/`form_id`/`form_version_id`/`year`/`term`/`copies`/`required`/`deadline`/`source_type`/`status`） |
| `archive_item`（教师维护项） | `maintenance_item` | ✅ 等价（`assignment_id`/`user_id`/`form_id`/`form_version_id`/`year`/`term`/`status`/`deadline`/`archive_id`）；状态值少了 `draft/pending_archive/waived`，见 D3 |
| `archive` | 现有 `archive` | ✅ 不改、不重做按卷、不重做正式档号 |
| `review_grant` | 现有 `review_grant` | ✅ 不改，审核继续走它 |
| 业务链 | `task_batch → department_task → maintenance_assignment → maintenance_item → archive` | ✅ 已是唯一主线 |

**所以"第一阶段：领域模型"在本项目已完成**，真正要做的是：补缺口（项目含表）→ 改口径/命名 → 删旧（年度任务）→ 拆页面 → 收权限。

### 1.1 现有链路的写入边界（已满足方案第十章）

- `maintenance_chain_service.py` 只写 `task_batch / department_task / maintenance_assignment / maintenance_item / archive / archive_form_instance`；
- `archive_annual_task` / `archive_annual_task_item` 在这些代码路径中**只作为只读关联与统计口径**，**不新增活动数据**（Phase 24 D5 已定，见模型文件 docstring）；
- 已有守卫测试 `test_every_clause_kind_has_sql_mapping` 不得删。

---

## 二、第 1 轮已实施（P0）

### 2.1 冻结新增

本轮**不新增任何菜单 / 任务类型 / 入口 / 页面 / 兼容层**。新增一律走本方案的五轮计划，且必须经确认。

### 2.2 菜单改为角色矩阵（MainLayout）

`frontend/src/layouts/MainLayout.vue` 由「零散 `permission` + `roles` + `flat` 条件堆砌」改为**一张显式角色矩阵**。
矩阵是唯一真源，菜单由矩阵生成，不再靠零散条件隐藏：

```text
教师：        工作台 / 我的档案 / 档案中心 / 基础配置（所属组织·表格库）
教研室管理员： 工作台 / 项目中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置
学院管理员：   工作台 / 项目管理 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置
超级管理员：   总览 / 档案中心 / 统计分析 / 基础配置（组织与人员·表库目录·表库词条）/ 系统治理（审核授权·角色权限·系统参数·日志审计）
```

实现要点：
- `MENU_MATRIX: Record<role, MenuEntry[]>`，按 `authStore.roles` 取并集（去重、保持首个命中顺序），再逐条过 `permission`（菜单即权限）；
- 「任务中心」按角色改名：学院端 `项目管理`、教研室端 `项目中心`（同一路由 `/task-center`，角色矩阵决定标题）；
- 超管「基础配置」「系统治理」为多入口子菜单，入口落到现有页（`/org-permission`、`/config-center?tab=forms`、`/form-entries`、`/config-center?tab=grants`、`/config-center?tab=roles`、`/system/configs`、`/logs`），**不新建页面**；
- 通知仍是顶栏铃铛，不进矩阵。

### 2.3 删除纯 redirect 旧路由

按方案 §4「能删除的直接删除」，`router/index.ts` 删除两条无引用的兼容 redirect：

| 删除 | 原指向 | 说明 |
|---|---|---|
| `/tasks` | `/task-center` | 全仓仅路由文件引用，无书签/无菜单入口 |
| `/maintenance/admin` | `/task-center` | 同上（`/maintenance/admin` 页面 Phase 26 已删） |

保留 redirect 的只有带查询串的历史入口（`/organization`、`/users`、`/roles`、`/review-grants`、`/academic-years`），
它们在 **第 2 轮** 一并按「删除旧路由」清理（改为直接指向新路由，删除 redirect 本身）。

---

## 三、缺口与决策点（需拍板后才动）

### D1 ⚠️ 审核链缺失：免审直通 vs 阻止发布/提交

方案第一章写「如果审核链缺失，不再默认把业务塞给超管，而是**阻止项目发布或提交，提示先配置审核人**」。
但 **2026-10-02 已拍板的「审核链 v2」是：没设审核授权 = 免审直通**（`task_service.py` `auto_approved = not reviewers` → 直接 `completed`；
`archive_service.py` `auto_approved = is_super or not reviewers` → 直接 `archived`），本轮代码就是这么写的。
两者正面冲突。选项：

- **A（推荐）保持 v2 免审直通不变**，只在项目发布 / 教研室下发 / 教师提交时**提示**（warning 文案「该组织未配置审核人，本次提交将免审直通」），不阻断；
- **B 回退 v2**：缺人时阻断并强制先配审核人 → 改 2 处 submit + 全套文档/测试，且与你 10-02 的拍板相悖；
- **C 全局兜底**：缺人自动转超管审核（就是 Phase 28 的「兜底审核」）→ 与你本方案「超管不参与业务审核」冲突。

### D2 ⚠️ 超管「兜底审核」菜单：留还是撤

`docs/phase28-super-admin-portal.md` 设计的是 6 菜单含 **兜底审核**；本方案 §六 超管菜单只有 5 项（**无兜底审核**），
且第一章明确「超管不参与业务审核」。**以本方案为准 → 撤「兜底审核」**，Phase 28 文档需同步改写（本轮未动）。
若选 A（D1-A），「审核链缺口」可作为**只读告警**放进总览卡片，不占一级菜单。

### D3 命名 / 状态口径 / 项目含表清单（涉及迁移）

| 项 | 方案 | 现状 | 建议 |
|---|---|---|---|
| 项目含表清单 `project_form` | 学院建项目时选表 | `task_batch` 不带表清单；表在教研室配置教师时（`maintenance_assignment.form_id`）选 | **建议本轮不做**（新增表 + 改发布流程 + 约束教研室选表范围）。若做：迁移 0031 新增 `task_batch_form`，发布时锁表，教研室只能在此范围内配置 |
| `project_department` 状态 | `pending/accepted/configuring/partial/completed/cancelled` | `pending/accepted/in_progress/completed/cancelled` | 建议**沿用现状**（`in_progress` 已含"配置中"语义），只改 UI 文案，不建议扩 CHECK |
| `archive_item` 状态 | `pending/draft/submitted/reviewing/rejected/pending_archive/archived/waived` | `pending/submitted/reviewing/rejected/completed/archived` | 建议**沿用现状**（上轮已按方案 §14 对齐过一轮）；`waived` 属于新业务语义，本轮不做 |
| 表名 `project/project_form/...` | 新表名 | `task_batch/...` | 建议**不改表名**（改名要重写迁移 + 14 处引用 + 测试），只在 UI/文档统一叫「项目 / 教研室项目 / 档案配置 / 档案项」 |

### D4 学院「直发个人」入口：`COLLEGE_DIRECT` 留不留

方案说「`source_type` 不再有 `COLLEGE_DIRECT` 作为默认流程」（默认应是 `DEPARTMENT_CONFIG`）。
现状：`COLLEGE_DIRECT` 只是**非默认来源**（默认 `DEPARTMENT_CONFIG`），但 Phase 27 给它配了独立权限 `maintenance:college_direct`
与学院端「直发个人」按钮。方案第十一章要删「超管项目入口」，但学院直发个人不属于超管。
建议：**保留**学院端例外入口（方案本身也保留「直发个人」为例外），但**撤超管的 `maintenance:college_direct`**（见 D5）。

### D5 超管权限收口

现状超管持有 `maintenance:batch:publish` / `maintenance:college_direct` / `maintenance:batch:view` / `maintenance:view_department`
四种维护业务权限，与「超管不参与项目发布与教师维护」冲突。建议：

- 撤 `maintenance:batch:publish`（仅 `COLLEGE_ADMIN`）
- 撤 `maintenance:college_direct`（仅 `COLLEGE_ADMIN`）
- 保留 `maintenance:batch:view` / `maintenance:view_department`（超管要看全局统计，只读）
- 权限总数 **63 不变**（权限码仍在，只是收回超管）——避免 `sys_role_permission` 大改与测试断言连锁

### D6 年度任务删除范围（第 3 轮）

现状（实测量化）：

| 对象 | 位置 | 删除判断 |
|---|---|---|
| `annual_task_preset` 4 端点（list/add/update/delete） | `api/v1/endpoints/tasks.py` + `schemas/tasks.py` + `task_service.py` + `models/task.py` | 前端 `api/admin.ts` 有 `annual-task-presets` 封装但**全仓 0 个 view 调用** → 可删 |
| `archive_annual_task` / `archive_annual_task_item` 表 | `models/task.py` | **表保留**（旧数据只读），只保证**新代码不写**（已满足） |
| `task_kind`（任务类型） | `schemas/tasks.py`、`schemas/archives.py`、`task_service.py`、`archive_service.py` | 随第 3 轮评估，属于"任务类型定义"要删 |
| `publishTasks` | 未在全仓检索到（旧代码已无） | 无需处理 |
| `MaintenanceAdminView` 旧入口 | Phase 26 已删 / 旧路由 redirect 本轮已删 | 已完成 |

---

## 四、五轮执行计划（严格按顺序，每轮停下确认）

| 轮次 | 内容 | 状态 |
|---|---|---|
| 第 1 轮 | 冻结 + **菜单矩阵** + 权限收口（D5）+ 删纯 redirect 路由 | **进行中**：菜单矩阵与路由已做；D5 权限收口待 D5 拍板 |
| 第 2 轮 | 路由清理（删剩余 redirect + 孤儿 view：`OrganizationView`/`UsersView`/`RolesView`/`ReviewGrantsView`/`AcademicYearsView` 视情况并入或删）+ Dashboard 拆 4 份 + TaskCenter 拆 4 份（教师/教研室/学院/审核） | 未开始 |
| 第 3 轮 | 后端业务主线收口：删 `annual_task_preset` 4 端点与 `task_kind`；新增项目含表清单（D3 若做）；统一提交入口（第 9 条） | 未开始 |
| 第 4 轮 | 开发库重建 + migration 合并（**破坏性，需你确认后才做**） | 未开始 |
| 第 5 轮 | 全角色烟测（第 12 条）+ 死代码清理（第 10 条）+ 文档同步 | 未开始 |

---

## 五、验收对照（用户方案第十二章 12 条）

| # | 标准 | 现状 |
|---|---|---|
| 1 | 学院只能发布项目到教研室 | ✅ `CollegeDispatchPanel` 只有「项目 → 教研室」，无教师列表入口 |
| 2 | 学院不能直接逐个配置教师 | ✅ 仅「直发个人」例外入口（D4 待定） |
| 3 | 教研室只能配置本教研室教师 | ✅ `UserSelect` 受组织范围约束，后端按教研室过滤 |
| 4 | 教研室没有发布任务入口 | ✅ |
| 5 | 教师没有任务中心 | ✅ 教师种子无 `task:view`，矩阵无任务中心 |
| 6 | 教师只看到自己的档案维护项 | ✅ `maintenance/mine` 服务端强制只看本人 |
| 7 | 超管不参与项目发布、配置、日常审核 | ⚠️ 超管仍有 `maintenance:batch:publish`/`college_direct`（D5 待定） |
| 8 | 年度任务系统彻底删除 | ❌ 第 3 轮做（端点与前端封装已可删，表保留只读） |
| 9 | 审核继续使用现有审核授权 | ✅ |
| 10 | 档案继续使用现有落库机制 | ✅ |
| 11 | 项目→配置→维护项→档案唯一业务链 | ✅ |
| 12 | 旧任务页面和旧任务接口全部下线 | ⚠️ 旧页面在 TaskCenterView 内部（第 2 轮拆分），旧接口第 3 轮 |

---

## 六、边界（本轮一律不改）

- 档案按卷、档案中心大改、正式档号重构 → 不动；
- 审核链 v2 判定（免审直通）→ 不动（除非 D1 改拍板）；
- `archive_annual_task` / `archive_annual_task_item` 表结构 → 不动（旧数据只读）；
- `review_grant`、档案落库、档案版本 → 不动；
- 部署 → 不动（未部署）。

---

## 七、第 2 轮：教师端收口（教师最终 3 项菜单）

> 依据：《教师端最终结构》。第 1 轮只做了菜单矩阵骨架与旧 redirect 清理，本轮把矩阵里
> 教师那一列真正收敛到 **工作台 / 档案中心 / 基础信息**，并把「我的档案 / 通知 / 统计分析 /
> 所属组织子栏目 / 表格库子栏目」全部删掉。

### 7.1 教师最终菜单（唯一真源：`MainLayout.MENU_MATRIX.TEACHER`）

```text
工作台   /dashboard
档案中心 /archives          （教师版：三页签，见 7.3）
基础信息 /basic-info        （合并页：所属组织 + 可用表格，见 7.4）
```

- 删除：我的档案（独立菜单）、基础配置（含「所属组织 / 表格库」两个子栏目）、通知（菜单 + 顶栏铃铛）。
- 顶栏右上角保留：`个人中心` `退出`（`MainLayout` header 的 `.layout-user`），不动。
- 教师一律拿不到：任务中心 / 项目中心 / 统计分析 / 人员与组织 / 表格库与配置 / 表库词条 /
  日志审计 / 系统配置（矩阵里没有这些条目，且种子权限也没有）。

### 7.2 工作台（教师版只讲个人维护）

| 区块 | 内容 | 实现 |
|---|---|---|
| 顶部卡片 | 待维护 / 即将到期(7天) / 已提交 / 已归档 | 已有 `baseCards` 的 `isMine` 分支（`getMyMaintenanceSummary`） |
| 最近记录 | 最近维护 / 最近提交 / 最近归档 | `listMyMaintenanceItems` + `recentSubmissions` + `recentArchives` |
| 快捷入口 | `[档案中心]` `[基础信息]` | 本轮新增，替掉原「进入任务中心 / 查看统计分析 / 查看档案中心」 |

- 不再出现：本学期待办、逾期、完成率、待审核、已退回、通知、统计分析、快捷入口里的任务中心。
- 明确删除「我的通知」卡片（教师），通知体系整体下线（见 7.5）。
- 工作台不再承担任务中心功能（`isCollege` 分支与 `isMine` 教师分支之外的内容对教师全部不渲染）。

### 7.3 档案中心（教师版三页签，替代独立「我的档案」）

| 页签 | 内容 | 数据源 |
|---|---|---|
| 待维护 | 表号 / 表名 / 学年学期 / 截止时间 / 状态 / 操作（在线填报 · 上传附件 · 保存草稿 · 提交 · 查看） | `listMyMaintenanceItems({status:'pending\|draft'})` |
| 已提交 | 表号 / 表名 / 状态（已提交 / 审核中 / 待归档）+ 审核状态列 | `listMyMaintenanceItems` 过滤 `submitted/reviewing/rejected` |
| 已归档 | 档案名称 / 来源表 / 归档时间 / 版本 + 预览 / 下载 | 维护项 `status='archivered'` 且 `archive_id` 非空 → 跳档案中心 |

- 实现：新建子组件 `components/TeacherArchiveTabs.vue`（教师三页签），由 `ArchivesView.vue` 在
  `isTeacher` 时渲染；其余角色（超管 / 学院 / 教研室）完全走原档案中心，行为零变化。
  **不新增路由、不新增兼容层**——`/archives` 仍是同一个入口，教师进去就是教师版。
- 删除：`/maintenance/mine` 路由与 `views/MaintenanceMineView.vue`（内容整块并入「待维护」页签）。
- 教师不做档案按卷、不做正式档号、不改审核链与档案落库方式（边界不变）。

### 7.4 基础信息（一个页面两区块，取代三个独立子栏目）

| 区块 | 内容 | 交互 |
|---|---|---|
| 所属组织 | 所属学院 / 所属教研室 / 本教研室成员 / 本人信息 | **只读**（`user:view` + `department:view`） |
| 可用表格 | 表号 / 表名 / 类型 / 主题 / 预览 | **只读**（`form:view`），无新增 / 修改 / 删除 |

- 实现：新建 `views/TeacherBasicInfoView.vue`；路由 `/basic-info`（`meta.title='基础信息'`）。
- 删除的入口：基础配置 ▸ 所属组织（`/org-permission?tab=organization`）、基础配置 ▸ 表格库
  （`/config-center?tab=forms`）。`/org-permission?tab=members` 等非教师入口不动（超管 / 学院仍用）。

### 7.5 通知体系在教师端下线

- 后端：`maintenance_chain_service._notify_maintenance_assigned()` **删除**（函数定义 + 两处调用：
  `create_many` 内 `item` 生成后、学院直发个人后）。该函数只发「新增维护项」给 `item.user_id`
  —— 即教师本人，故整体下线；返回结构里的 `notified_users` 一并去掉，`notified` 累加删除。
- 前端：`MainLayout` 顶栏 `NotificationBell` 对教师不渲染；工作台「我的通知」卡片删除；
  「通知中心」路由 `/notifications` **保留**（超管 / 学院 / 教研室仍用），但教师无菜单、无铃铛。
- 替代方案（按方案第四章）：教师进档案中心「待维护」页签直接看数量；工作台「待维护」卡片显示数量；
  新增维护项在「待维护」页签标红（本标记沿用行的 `overdue / due_soon` 标签位，不新增字段）。

### 7.6 权限核对（**零改动**）

实测教师种子 16 个权限码，本方案要「移除」的几项**本来就未授予**，因此 `bootstrap_data.py`
与 `sys_role_permission` 本轮不动（权限总数仍 63、教师仍 16）：

| 方案要求移除 | 实测 |
|---|---|
| `statistics:view` | 教师种子**无**（无统计分析入口） |
| 通知菜单权限 | 通知无权限码（顶栏组件），改前端渲染 |
| 独立我的档案维护菜单权限 | `maintenance:self:view` **保留**（档案中心「待维护」页签要用；只是不再单列菜单） |
| 表库词条权限 | `form_entry:view` 教师种子**无** |
| 任务相关权限 | `task:*` 教师种子 Phase 25 起**已全撤** |

保留并用于本轮：`archive:view`、`maintenance:self:view/edit/submit`、`form:view`、`department:view`、`user:view`。

### 7.7 删除清单（本轮实际动手的）

```text
路由      /maintenance/mine（「我的档案」）
路由      /organization、/users（旧 redirect，教师入口遗留）
页面      views/MaintenanceMineView.vue → 内容并入 TeacherArchiveTabs.vue
菜单      我的档案、基础配置（含所属组织 / 表格库两个子栏目）
组件      通知：MainLayout 顶栏铃铛（教师）+ 工作台「我的通知」卡片
后端      _notify_maintenance_assigned() + 2 处调用
```

### 7.8 第 2 轮验收对照（方案「九、验收标准」10 条）

| # | 标准 | 结果 |
|---|---|---|
| 1 | 教师菜单只剩工作台、档案中心、基础信息 | ✅ 矩阵 `TEACHER` 三项 |
| 2 | 没有「我的档案」独立菜单 | ✅ 路由与页面已删 |
| 3 | 没有通知入口 | ✅ 无菜单、无铃铛、无通知卡片 |
| 4 | 没有统计分析入口 | ✅ 矩阵无、种子无 |
| 5 | 没有基础组织 / 表格库 / 所属组织三个独立子栏目 | ✅ 合并为「基础信息」一页 |
| 6 | 基础信息页合并显示所属组织和可用表格 | ✅ 两区块 |
| 7 | 教师档案维护统一在档案中心完成 | ✅ 三页签 |
| 8 | 工作台只显示个人维护概览 | ✅ 四卡 + 三列表 + 两快捷入口 |
| 9 | 审核机制 / 审核授权 / 档案落库方式不变 | ✅ 零改动 |
| 10 | 教师无法进入任务、发布、审核、统计、日志等管理页 | ✅ 矩阵无条目 + 路由 `meta.permission` 拦截 |
