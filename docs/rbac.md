# TAMS RBAC 与数据权限设计

> 文档状态：Phase 0 评审基线  
> 权限模型：RBAC + 组织数据范围 + 资源所有权/显式授权

## 1. 授权模型

```text
User -> UserRole -> Role -> RolePermission -> Permission
                 -> Role.data_scope
User -> organization scope -> resource scope
User -> archive_view_grant -> resource-level access
```

权限码只回答“能否执行动作”。真正的资源访问还需要数据范围、组织归属、资源状态和档案级授权共同通过。

## 2. 数据范围

| data_scope | 含义 | 查询约束 |
|---|---|---|
| ALL | 全部数据 | 无组织限制 |
| COLLEGE | 所属学院 | `college_id = current_user.college_id` |
| DEPARTMENT | 所属教研室 | `department_id = current_user.department_id` |
| SELF | 本人数据 | `uploader_id = current_user.id` 或 `responsible_user_id = current_user.id` 或存在有效 grant |

多角色用户的有效数据范围取最宽范围，而不是简单相加造成越权；动作权限仍需逐项满足。若用户拥有多个不同学院/教研室角色，首版只允许一个组织归属，因此组织范围由 `sys_user` 自身归属决定。

**层级只降不升（2026-09-30 定案，`resolve_org_data_scope`）**：数据范围 = 角色授权上限 ∩ 组织归属。组织归属**只能把上限往低处压，不能抬高层级**——
- 角色上限 `COLLEGE` 且用户也挂了 `department_id` → 仍是 `COLLEGE`（不会被"降级"成 `DEPARTMENT`）；
- 角色上限 `DEPARTMENT` 但用户只挂学院 → 降为 `COLLEGE`；两者都没有 → `SELF`；
- 角色上限 `SELF`（教师）恒 `SELF`，即使挂了教研室也不会放大成整室。

## 3. 系统角色

### 3.1 `SUPER_ADMIN`

- 拥有全部权限。
- 不受学院、教研室、本人数据范围限制。
- 可永久删除、恢复、配置系统。
- 高风险操作必须写审计日志，并在删除前检查版本和物理文件。

### 3.2 `COLLEGE_ADMIN`

- 管理本学院及下属教研室、人员、栏目责任、档案和统计（Phase 26 起年度任务定义/任务生成不再在学院端）。
- **管理模式：管项目 → 下发教研室 → 看进度**；学院默认只管理到教研室，不逐个配置教师（Phase 27 方案第四章）。
- 「直发个人」是**例外入口**（`maintenance:college_direct`）：可直发本院教师，必须填直发原因，落 `source_reason` 可审计，不生成 `department_task`。
- 只分配其可管理范围内的角色；不能授予 `SUPER_ADMIN`。
- 不能创建、删除或修改其他学院数据；不能修改全局系统配置和系统权限目录。
- Phase 27 起不再持有 `form_entry:view`（表库词条）、`log:view`/`log:export`（日志统一由超管查看）。

### 3.3 `DEPARTMENT_ADMIN`

- 管理本教研室人员、档案、责任和年度任务。
- 不能创建学院；不能跨教研室分配用户或档案。
- 可查看和提交本教研室统计，不允许读取其他教研室日志详情。

### 3.4 `TEACHER`

- 查看本人档案、待维护维护项与本人负责/上传/被授权档案。
- 上传、修改、软删除本人草稿或获授权档案。
- 下载、预览、打印本人可见档案。
- 不能分配组织角色、修改权限、查看全局日志或修改系统配置。
- **Phase 29 第 2 轮**：界面只保留 **工作台 / 档案中心 / 基础信息** 三项（详见 §5.6）；
  教师不参与任务发布、项目下发、日常审核、统计分析与通知。
- **Phase 65**：教师维护档案内容统一走 `maintenance:self:view/edit/submit`；
  撤 `user:view`（**仅放行 `GET /users/{本人}`**，供「基础信息」页回显所属组织）；
  `archive:create/update/delete/version:create` 与 `archive_category:view` **保留**（教师「手动上传」链路在用，
  详见 §5.8）。

## 4. 原子权限清单

首版定义 43 个原子权限（Phase 16.4 审核闭环新增 `task:review`；Phase 23 阶段二新增 `review:grant:view`/`review:grant:manage`；阶段三新增 `archive:review`；阶段四 4.3 新增 `task:publish`/`task:submit`/`form:view`/`form:fill` 并**废弃 `task:generate`**；Phase 24 补 11 个维护类权限码，见 §5.1）。包含需求指定的 26 个权限，并补齐导入导出、任务、版本、授权和恢复等高风险管理动作。

> **当前真实数量以 `backend/app/core/bootstrap_data.py` 的 `PERMISSIONS` 为准：68 个**（Phase 65 复核）。
> 上段与 §5.6 / §5.7 中的 62 / 63 是各轮**当轮**的历史口径，Phase 25/27/31/34/37 之后未回填，
> 不要用它们核对外部数量。

> Phase 16.6 提醒/催办**未新增权限码**：站内通知是个人资源（仅需认证，服务层强制本人），手动催办复用 `task:manage`；详见 §6.7。

| 编号 | 权限码 | 说明 |
|---:|---|---|
| 1 | `department:view` | 查看组织树、学院、教研室 |
| 2 | `department:create` | 新增学院或教研室 |
| 3 | `department:update` | 编辑组织、启停、排序、负责人 |
| 4 | `department:delete` | 软删除组织 |
| 5 | `user:view` | 查看人员 |
| 6 | `user:create` | 新增人员 |
| 7 | `user:update` | 编辑人员、启停 |
| 8 | `user:delete` | 软删除人员 |
| 9 | `user:import` | Excel 导入人员 |
| 10 | `user:export` | Excel 导出人员 |
| 11 | `user:assign_role` | 分配角色 |
| 12 | `user:reset_password` | 重置他人密码 |
| 13 | `role:view` | 查看角色 |
| 14 | `role:create` | 新增角色 |
| 15 | `role:update` | 编辑角色 |
| 16 | `role:delete` | 删除角色 |
| 17 | `role:assign_permission` | 配置角色权限 |
| 18 | `archive_category:view` | 查看档案栏目 |
| 19 | `archive_category:create` | 新增栏目 |
| 20 | `archive_category:update` | 编辑栏目、启停、排序 |
| 21 | `archive_category:delete` | 删除栏目 |
| 22 | `archive_category:move` | 移动栏目 |
| 23 | `archive_category:assign_responsible` | 设置栏目负责人 |
| 24 | `archive:view` | 查看档案 |
| 25 | `archive:create` | 新增档案与上传首个版本 |
| 26 | `archive:update` | 编辑档案元数据 |
| 27 | `archive:delete` | 软删除档案 |
| 28 | `archive:restore` | 恢复软删除档案 |
| 29 | `archive:purge` | 永久删除档案与对象 |
| 30 | `archive:download` | 下载档案 |
| 31 | `archive:preview` | 预览档案 |
| 32 | `archive:print` | 记录并执行打印流程 |
| 33 | `archive:version:view` | 查看历史版本 |
| 34 | `archive:version:create` | 上传新版本 |
| 35 | `archive:grant:manage` | 管理档案级授权 |
| 35b | `archive:review` | 审核档案归档提交（通过/退回，退回必填原因；Phase 23 阶段三） |
| 36 | `task:view` | 查看年度任务与缺失明细 |
| 37 | `task:manage` | 改派 / 催办 / 延期 / 撤回任务项（阶段四 4.3 语义收窄） |
| 38 | `task:publish` | 发布任务（阶段四 4.3；**承接原 `task:generate`**） |
| 38c | `task:submit` | 提交本人负责的任务项（阶段四 4.3，从 `task:manage` 独立，授予教师） |
| 38d | `form:view` | 查看表格库（阶段四 4.3） |
| 38e | `form:fill` | 填写/保存/上传表单附件（阶段四 4.3；管理员代填，教师走"负责人本人"） |
| 38b | `task:review` | 审核任务项（受理/通过/退回，退回必填原因） |
| 39 | `statistics:view` | 查看统计 |
| 40 | `statistics:export` | 导出统计 |
| 41 | `log:view` | 查看审计日志 |
| 42 | `log:export` | 导出审计日志 |
| 43 | `system:config` | 查看、修改系统配置 |
| 44 | `review:grant:view` | 查看审核授权与我的审核范围（Phase 23 阶段二） |
| 45 | `review:grant:manage` | 管理审核授权（**仅超级管理员**；Phase 23 阶段二） |
| 46 | `form_entry:view` | 查看表库词条（维护口径业务属性；Phase 24） |
| 47 | `form_entry:manage` | 维护表库词条（**仅超级管理员**；Phase 24） |
| 48 | `maintenance:batch:view` | 查看学院任务（Phase 24） |
| 49 | `maintenance:batch:publish` | 新建 / 下发学院任务（**仅超管与学院管理员**；Phase 24） |
| 50 | `department_task:view` | 查看承接任务（学院 / 教研室视角；Phase 24） |
| 51 | `maintenance:configure` | 接收承接任务 / 维护配置状态（Phase 24） |
| 52 | `maintenance:assign` | 生成教师维护项并通知（Phase 24） |
| 53 | `maintenance:view_department` | 查看本教研室维护配置与进度（Phase 24） |
| 54 | `maintenance:self:view` | 查看**本人**的档案维护项（Phase 24） |
| 55 | `maintenance:self:edit` | 编辑本人的档案维护项（Phase 24） |
| 56 | `maintenance:self:submit` | 提交本人的档案维护项（Phase 24） |

## 5. 默认角色权限矩阵

| 权限/角色 | SUPER_ADMIN | COLLEGE_ADMIN | DEPARTMENT_ADMIN | TEACHER |
|---|---:|---:|---:|---:|
| department:view | ✓ | ✓ | ✓ | ✓ |
| department:create | ✓ |  |  |  |
| department:update | ✓ | ✓（本学院） |  |  |
| department:delete | ✓ |  |  |  |
| user:view | ✓ | ✓（本学院） | ✓（本教研室） | （Phase 65 起空白；`GET /users/{本人}` 放行，见 §5.8） |
| user:create | ✓ | ✓（本学院） | ✓（本教研室） |  |
| user:update | ✓ | ✓（本学院） | ✓（本教研室） |  |
| user:delete | ✓ | ✓（本学院） |  |  |
| user:import | ✓ | ✓ | ✓ |  |
| user:export | ✓ | ✓ | ✓（本教研室，Phase 186） |  |
| user:assign_role | ✓ | ✓（限非超管） | ✓（仅 TEACHER） |  |
| user:reset_password | ✓ | ✓ | ✓ |  |
| role:view | ✓ | ✓ |  |  |
| role:create/update/delete | ✓ |  |  |  |
| role:assign_permission | ✓ |  |  |  |
| archive_category:view | ✓ | ✓ | ✓ | ✓（手动上传弹窗栏目树，Phase 65 保留；见 §5.8） |
| archive_category:create | ✓ | ✓ |  |  |
| archive_category:update | ✓ | ✓ | ✓ |  |
| archive_category:delete | ✓ | ✓ |  |  |
| archive_category:move | ✓ | ✓ |  |  |
| archive_category:assign_responsible | ✓ | ✓ | ✓ |  |
| archive:view | ✓ | ✓ | ✓ | ✓（本人/授权） |
| archive:create | ✓ | ✓ | ✓ | ✓（本人任务） |
| archive:update | ✓ | ✓ | ✓ | ✓（本人/授权编辑） |
| archive:delete | ✓ | ✓ | ✓ | ✓（仅本人草稿） |
| archive:restore | ✓ | ✓ |  |  |
| archive:purge | ✓ |  |  |  |
| archive:download | ✓ | ✓ | ✓ | ✓ |
| archive:preview | ✓ | ✓ | ✓ | ✓ |
| archive:print | ✓ | ✓ | ✓ | ✓ |
| archive:version:view | ✓ | ✓ | ✓ | ✓ |
| archive:version:create | ✓ | ✓ | ✓ | ✓（有编辑权） |
| archive:grant:manage | ✓ | ✓ | ✓ |  |
| archive:review | ✓ | ✓（需 review_grant） | ✓（需 review_grant） |  |
| task:view | ✓ | ✓ | ✓ | （Phase 24 / 25 起教师为空白，见 §5.1、§5.3） |
| task:manage | ✓ | ✓ | ✓ |  |
| task:publish | ✓ | ✓ | （Phase 24 起教研室不再具备） |  |
| task:submit | ✓ | ✓ | ✓ | （Phase 24 起改为空白，见 §5.1） |
| form:view | ✓ | ✓ | ✓ | ✓ |
| form:fill | ✓ | ✓ | ✓ |  |
| form_entry:view | ✓ | ✓ | ✓ | ✓ |
| form_entry:manage | ✓ |  |  |  |
| maintenance:batch:view | ✓ | ✓ |  |  |
| maintenance:batch:publish | ✓ | ✓ |  |  |
| department_task:view | ✓ | ✓ | ✓ |  |
| maintenance:configure | ✓ | ✓ | ✓ |  |
| maintenance:assign | ✓ | ✓ | ✓ |  |
| maintenance:view_department | ✓ | ✓ | ✓ |  |
| maintenance:self:view | ✓ |  |  | ✓（本人） |
| maintenance:self:edit | ✓ |  |  | ✓（本人） |
| maintenance:self:submit | ✓ |  |  | ✓（本人） |
| task:review | ✓ | ✓ | ✓ |  |
| statistics:view | ✓ | ✓ | ✓ | （Phase 25 起教师为空白，见 §5.3） |
| statistics:export | ✓ | ✓ |  |  |
| log:view | ✓ | ✓（本学院） | ✓（本教研室） |  |
| log:export | ✓ | ✓ |  |  |
| system:config | ✓ |  |  |  |
| review:grant:view | ✓ |  |  |  |
| review:grant:manage | ✓ |  |  |  |

### 5.1 Phase 24 权限收缩（D1，2026-10-03）

- **TEACHER 撤 `task:view` / `task:submit`**（另本轮不经手 `task:publish` / `task:manage` 原本也不在教师种子里）；
  教师彻底退出既有「任务通道」，改由 `maintenance:self:*` 三码走教师档案维护链路。
  前端「任务中心」菜单因 `meta.permission = task:view` 自动隐藏；直接访问 `/task-center` 或
  `GET /archive-tasks/*` 一律 403（后端 `require_permissions` 强制，不靠前端拦）。
- **DEPARTMENT_ADMIN 撤 `task:publish`**：教研室只能**接收**学院下发的维护任务，
  界面不再出现「发布任务」。
- 教师保留工作台、档案中心、通知与个人中心；「我的档案」是教师唯一维护入口（Phase 24 起的「我的档案维护」，
  Phase 25 删除独立菜单、改名为「我的档案」，见 §5.2）。

### 5.2 Phase 25 教师端权限与界面整改（2026-10-03）

方案第九条「教师最终权限面」：移除 `task:view` / `task:submit` / `task:publish` / `task:manage`
（Phase 24 已完成）、`form_entry:view`（第五章：表库词条只留超管/授权管理员）、
`statistics:view`（第七章：教师端删除统计分析）。保留面：

`maintenance:self:view/edit/submit` + `archive:view` + `form:view` + `department:view` + `user:view`，
`user:view` / `department:view` **只用于查看所属组织**（方案第八章），
因此矩阵里教师这两格标 ✓ 但**管理性同族权限**（`user:create/update/delete/assign_role/…`、
`department:create/update/delete`）一律为空白 —— 教师门进「所属组织」页面却没有任何增删改按钮，
服务端 `/users`、`/departments` 的写接口也按权限直接 403。

对应界面（详见 [docs/phase25-teacher-portal.md](phase25-teacher-portal.md)）：

| 教师导航 | 说明 |
|---|---|
| 工作台 | 只剩 待维护 / 即将到期 / 已提交 / 已归档 四卡 + 最近新增维护项 / 最近提交记录 / 最近归档记录 |
| 我的档案 | 由 Phase 24 的「我的档案维护」改名而来，合并为教师唯一维护入口（列：表号/表名/学年学期/截止/状态/操作）。**Phase 29 第 2 轮已删除此独立菜单**，内容并入档案中心「待维护」页签（见 §5.6） |
| 档案中心 | 不变，后端 SELF 范围已强制只看本人负责档案 |
| 基础配置 | 子菜单「所属组织」（原组织管理 + 人员管理合并）与「表格库」。**Phase 29 第 2 轮已删除**，合并为「基础信息」单页（见 §5.6） |
| 通知 / 个人中心 | 通知为侧栏菜单项（顶栏另有铃铛）。**Phase 29 第 2 轮教师端整体下线**，个人中心仍在顶栏 |

### 5.3 Phase 26 教研室端权限与界面整改（2026-10-03）

方案第十二章：教研室管理员权限面再收缩两码，界面收敛为 6 项导航
（详见 [docs/phase26-department-portal.md](phase26-department-portal.md)）：

| 撤销 | 说明 |
|---|---|
| `form_entry:view` | 表库词条业务属性只留超管，教研室只选表格、不配置词条 |
| `log:view` / `log:export` | 方案第十一章「日志删除」；「日志审计」菜单靠 `log:view` 裁剪，权限一撤菜单自动消失 |

保留要点：`department:view`、只读 `user:view` 与管理性 `user:create/update/import/assign_role/reset_password`、
`archive_category:*`、`archive:*`（含 `archive:review`）、`task:view/manage/submit/review`、
`form:view/fill`、`department_task:view`、`maintenance:configure/assign/view_department`、
`statistics:view`。
`maintenance:batch:view` **保留但不用界面**（学院任务入口只在学院端）：菜单对教研室隐藏，码不回收。
权限码总数仍 **62**；DEPARTMENT_ADMIN 持有 34 → **32**。

界面侧（`rbac.md` §8 之外的前端实现细节）：

| 导航 | 说明 |
|---|---|
| 工作台 | 简化版 3 卡（待配置 / 待审核 / 维护进度）+ 快捷入口 + 最近记录；教师仍走 4 卡分支 |
| 任务中心 | 三板块：我维护的档案项 / 档案配置（承接学院下发 + 教师维护配置 + 生成维护项）/ 待我审核 |
| 档案中心 / 统计分析 / 人员与组织 / 表格库与配置 | 保留 |
| 删除 | 学院任务、维护管理（并入「档案配置」）、表库词条、日志审计、年度任务管理 |

「一键派发」与年度任务预设 UI 一并从任务中心移除；发布入口统一走「发布记录 / 发布任务」（`task:publish`，仅学院/超管）。
审核入口仍由**审核授权**决定（`is_reviewer`）；但 2026-10-19 起被授权人只能是**学院管理员 / 教研室管理员**，普通教师不可被设为审核人。

### 5.4 Phase 27 学院管理员端权限整改（2026-10-02）

方案第十二章：学院权限面再收缩 3 码、**新增 1 个例外码**，导航收敛为方案第十七章的 6 项
（详见 [docs/phase27-college-portal.md](phase27-college-portal.md)）：

| 撤销 | 说明 |
|---|---|
| `form_entry:view` | 表库词条业务属性只留超管；学院端「表库词条」菜单一并删除 |
| `log:view` / `log:export` | 日志统一由超管查看（Phase 26 已撤，本轮随菜单删除一并固化） |

| 新增 / 授予 | 说明 |
|---|---|
| `maintenance:college_direct` | **新增例外权限**：学院「直发个人」（方案第五章），强校验只发本院教师 + 原因必填 |
| `maintenance:self:view/edit/submit` | 学院管理员本人也要维护自己的档案（方案 3.1），入口是任务中心「我维护的档案项」 |

保留要点：`department:view/update`、`user:*`（本院管理）、`archive_category:*`、`archive:*`（**不含 `archive:archive`——Phase 31 已撤**）、
`task:view/manage/publish/submit/review`、`form:view/fill`、`maintenance:batch:view/publish`、
`department_task:view`、`maintenance:view_department`、`statistics:view/export`。

要点：
- 学院**不再持有** `maintenance:configure` / `maintenance:assign`（那是教研室的教师配置动作），
  因此学院端没有「逐个配教师」的入口，只有「下发教研室」。
- 权限码总数 62 → **63**（只新增 `maintenance:college_direct`）。
  COLLEGE_ADMIN 持有 49 → **47**；DEPARTMENT_ADMIN 32、TEACHER 16 不变。
- 「菜单即权限」：6 项导航（工作台 / 任务中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置）
  由 `MainLayout.vue` 用 `permission` + `roles` 双重裁剪；学院管理员的「我的档案」改为任务中心内板块。
- 审核入口仍由**审核授权**决定（`is_reviewer`）；但 2026-10-19 起被授权人只能是**学院管理员 / 教研室管理员**，普通教师不可被设为审核人。

### 5.6 Phase 29 第 2 轮：教师端收口（2026-10-03）

依据《教师端最终结构》，教师菜单收敛为 **3 项**（权限码总数仍 **63**，教师种子仍 **16**，本轮零权限改动）：

| 菜单 | 入口 | 说明 |
|---|---|---|
| 工作台 | `/dashboard` | 只做个人维护概览：待维护 / 即将到期 / 已提交 / 已归档 四卡 + 最近维护 / 最近提交 / 最近归档 + 快捷入口 `[档案中心]` `[基础信息]` |
| 档案中心 | `/archives` | **教师版三页签**：我维护中的档案（原「我的档案」，Phase 32 改名）/ 已提交 / 已归档；其余角色仍是全量档案中心 |
| 基础信息 | `/basic-info` | 一个页面两区块：所属组织（只读）+ 可用表格（只读） |

**删除**：我的档案（路由 `/maintenance/mine` 与页面一并删除）、通知（菜单 + 顶栏铃铛 + 工作台「我的通知」卡片）、
统计分析（矩阵里本就没有条目，教师种子亦无 `statistics:view`）、基础配置下「所属组织 / 表格库」两个子栏目
（`/organization`、`/users` 两条旧 redirect 一并删除）。

**权限核对**：方案要「移除」的 `statistics:view` / `task:*` / `form_entry:view` 在教师种子里**本来就没有**，
因此 `bootstrap_data.py` 与 `sys_role_permission` 本轮不动；`maintenance:self:view` **保留**（档案中心「待维护」
页签要用），只是不再单列菜单。

**通知下线**：`maintenance_chain_service._notify_maintenance_assigned()` 整体删除（函数 + 两处调用，
`create_many` 的 `notified_users` 字段一并去掉）。教师端改由「工作台待维护卡片 + 档案中心待维护页签（带徽标数量）」
承载新增维护项提示。

### 5.7 Phase 31 档案状态收口（2026-10-03）

**权限码总数 63 → 62**：撤 `archive:archive`（「归档确认」）。
理由：档案状态只有 草稿 / 审核中 / 已退回 / 已归档 / 已作废 五态，
「已归档」是审核通过/提交即达的**结果**，「未归档」只是 `draft+submitted+rejected` 的派生
查询口径，不再需要任何额外权限去把一个「已审完但还没入库」的档案推过最后一步。
COLLEGE_ADMIN / DEPARTMENT_ADMIN / TEACHER 的持有数随该码一并 -1（超管仍 100%）。

| 项 | Phase 31 后 |
|---|---|
| `archive:review` | 保留（审核仍由 `review_grant(ARCHIVE)` 授权决定） |
| `archive:archive` | **撤销**（种子 / 角色矩阵 / 菜单全部移除） |
| `archive.auto_archive_on_task_approve` | **撤销**（任务审核通过恒 `archived`） |
| `POST /archives/{id}/archive` | **下线**（404） |

**部署注意**：`sys_role_permission` 里的 `archive:archive` 存量行要靠 `init_db` 同步清掉，
否则学院端会看到一个点了没反应的「归档确认」残留入口。详见
[docs/archive-status-rework.md](archive-status-rework.md)。

### 5.5 历史遗留（已随 Phase 25 收敛）

Phase 24 收尾时留下一条不一致：`bootstrap_data.py` 的 TEACHER 种子持有 `user:view`，
而 §5 矩阵中 TEACHER 的 `user:view` 为空，连带三条测试为红。
Phase 25 方案第九条明确「教师保留 `user:view`、仅用于查看所属组织」，
因此**以矩阵为准补 ✓**（已上方修改），并同步修正
`test_bootstrap_data::test_teacher_has_no_admin_permissions` 与 `test_rbac` 的断言，
三条红测试现已转绿；种子权限面改由新增的 `test_teacher_final_permission_surface` 锁定。

### 5.8 Phase 65 教师端权限改造（2026-10-06）

上游《教师端权限改造方案》+ 本机依赖倒推，详见
[phase65-teacher-permission-rework.md](phase65-teacher-permission-rework.md)。

**只做授予面调整，不新增也不废弃权限码**（原子权限目录仍 68 个）：

| 角色 | Phase 65 前 | Phase 65 后 |
|---|---:|---:|
| `SUPER_ADMIN` | 68 | 68 |
| `COLLEGE_ADMIN` | 51 | 51 |
| `DEPARTMENT_ADMIN` | 39 | 39 |
| `TEACHER` | 17 | **16** |

**TEACHER 撤 `user:view`**（`GET /users` 分页随之 403，「基础信息」页的「本教研室成员」区块按权限显隐而消失）；
**放行 `GET /users/{user_id}` 的本人查询**，保住「基础信息」页的所属学院 / 教研室名称回显。

> 早期 `_TEACHER_PERMISSIONS` 里曾有 17 项：`department:view` / `user:view` / `archive_category:view` /
> `archive:view` / `archive:create` / `archive:update` / `archive:delete` / `archive:download` / `archive:preview` /
> `archive:print` / `archive:version:view` / `archive:version:create` / `form:view` /
> `maintenance:self:view|edit|submit` / `notification:view`。

**保留的 `archive:*` 写权限（与原案不同，属派生存量例外）**：`archive:create` / `archive:update` /
`archive:delete` / `archive:version:create` 供教师「手动上传」链路使用（Phase 35/44 的产品能力，入口在档案中心右上角）；
`archive_category:view` 供该弹窗加载栏目树（`GET /archive-categories/tree`）——不保留则选不了栏目。

**能力字段化**：年度记录接口改为返回 `can_edit` / `can_finalize` / `can_cancel` / `can_reopen` /
`can_restore` / `can_manage_attachments`，前端不再用 `isSuper || hasPermission(...)` 拼按钮。
教师端因此**看不到**「新增年度」「重新开放」——`can_*` 天然为 `false`。

**部署注意**：`_TEACHER_PERMISSIONS` 是唯一真源，**改完必须跑 `python scripts/init_db.py`**，
否则线上 `sys_role_permission` 残留 `user:view`，教师仍能读人员列表。

学年管理不新增原子权限：学年列表对已登录用户只读开放，创建/编辑/设为当前/删除复用 `system:config`。任务项负责人分配复用 `task:manage`。Phase 16.4 审核闭环新增 `task:review`（授予超管/学院管理员/教研室管理员，**教师不授予**，且 SELF 数据范围一律不可审核、不得审核本人负责的任务项）。Phase 23 阶段二新增 `review:grant:view`/`review:grant:manage`（**仅超管**，审核授权独立于数据范围）；阶段三新增 `archive:review`（授予超管/学院管理员/教研室管理员，教师不授予；须叠加 `review_grant(ARCHIVE)` 授权才可审）。阶段四 4.3 新增 `task:publish`（替 `task:generate`）/`task:submit`/`form:view`/`form:fill`。Phase 24 补 11 个维护类权限码（§5.1 同时收缩教师与教研室的任务权限）；
Phase 25 只做**授予面**调整（§5.2：教师撤 `form_entry:view` / `statistics:view`，保留 `user:view`），
Phase 26 同样只做**授予面**调整（§5.3：教研室撤 `form_entry:view` / `log:view`，`maintenance:batch:view` 保留不用界面），
Phase 27 是**唯一一次**在 Phase 24 之后新增权限码（`maintenance:college_direct`，62 → **63**），
其余各轮（Phase 25/26）同样只做授予面调整，均不新增也不废弃权限码。
权限总数以 `backend/app/core/bootstrap_data.py` 的 `PERMISSIONS` 为唯一真源。

## 6. 资源级数据规则

### 6.1 组织

- `ALL`：任意学院/教研室。
- `COLLEGE`：只能访问 `college_id` 为自己学院的节点和后代。
- `DEPARTMENT`：只能访问自己的教研室。
- `SELF`：组织页面只展示与本人关联的教研室摘要，不可管理组织。
- 创建教研室时其 `parent_id` 必须在范围内；创建学院仅超级管理员允许。

### 6.2 用户

- 学院管理员只能查看/修改本学院用户，且目标用户的 `college_id` 必须匹配。
- 教研室管理员只能查看/修改本教研室用户。
- 教师无人员管理权限；任务/上传页面需要的责任人选项由专用业务接口返回，不放宽 `user:view`。
- 任何角色都不能删除或停用自己；超级管理员也不能删除最后一个启用状态的超级管理员。

### 6.3 栏目与负责人

- 栏目树查询按栏目是否被范围内的任务/档案/责任引用进行裁剪；全局栏目本身可读，但只在有权限的组织上下文中配置。
- 设置负责人时，目标用户必须存在于操作者数据范围内。
- 教师只能查看栏目，不能修改负责人。

### 6.4 学年与年度任务

- 学年列表对已登录用户只读可见；创建、编辑、设为当前、删除需要 `system:config`。
- 管理员按范围查看任务；任务按学年组织，`year` 为学年起始年。
- 教师只能查看 `responsible_user_id = current_user.id` 的任务和任务项；一位教师可同时负责多个任务项。
- 任务项负责人由管理员分配或改派，目标用户必须在操作者数据范围内且状态启用；教师不能认领、改派或删除任务项。
- 任务生成只能由 `SUPER_ADMIN` 或具备 `task:generate` 的学院管理员发起；目标学年不存在时必须先创建学年。
- `required_count/submitted_count/pending_count/completion_rate` 仅由服务端计算。
- 一个任务项可关联多份档案；完成率按任务项计数，不因同项多档案而超过 100%。

### 6.5 档案

档案可见条件为以下任一条件：

1. 操作者数据范围为 `ALL`。
2. 档案 `college_id` 在 `COLLEGE` 范围内。
3. 档案 `department_id` 在 `DEPARTMENT` 范围内。
4. `uploader_id = current_user.id`。
5. `responsible_user_id = current_user.id`。
6. 存在未过期、未删除的 `archive_view_grant`，且动作被 `access_level` 允许。
7. 档案关联的未删除任务项的 `responsible_user_id = current_user.id`（同一任务项下他人代传的档案，负责人可查看）。

档案修改条件还必须满足：

- 因条件 7 可见的档案，只允许下载/预览/打印；编辑、改负责人和删除仍需 `uploader_id = current_user.id` 或 `EDIT` 授权。

- 拥有对应动作权限。
- 非超级管理员不能修改 `void` 或已永久删除状态档案。
- 教师只能修改自己上传/负责或 `EDIT` 授权档案。
- 修改组织、栏目、年度、负责人时，新值必须在操作者数据范围和业务规则内。

档案下载/预览/打印条件：

- 先通过档案可见性判断。
- 再检查 `archive:download/preview/print` 权限。
- 预览票据必须绑定 `file_id + archive_id + user_id + scope + exp`，不能仅凭文件 ID 请求内容。
- 被撤销授权后，旧票据最多在短有效期内失效；高风险部署可维护票据黑名单。

**归档后修改的提交流程（Phase 83 口径，2026-10-07）**：归档档案的改动须先进「修改中」
（`review_kind='ARCHIVE_AMEND_DRAFT'`，首次保存即置），改完由**本次修改申请人本人**在**填报页**
提交（**唯一入口**，能力位 `can_submit_amend`）：

- **有审核配置** → 送学院审核，通过才生效（`status='submitted'`、`review_kind='ARCHIVE_AMEND'`）；
- **无审核配置** → **免审直通**：直接落新版本 + 归档 PDF 并回到 `archived`。

**口径更正**：维护档案**首次提交免审**（Phase 64/68 不变）；**归档后的修改走审核**
（有审核人送审 / 无审核人免审直改生效）—— 这是对「维护档案一律免审」**绝对表述的收窄**，
与 Phase 73/78 的「归档后走 amend 两段式」一脉相承。**详情页不再提供「提交修改」入口**；
**非申请人提交一律 403**（`can_submit_amend` 单一真源：提案人本人 ≠ 其他管理员、含超管）。

### 6.6 日志与统计

- 统计查询入口追加与档案/任务相同的数据范围条件。
- 日志查询按被操作资源的组织范围过滤；历史日志使用保存的组织快照，避免用户换部门后改变历史可见性。
- 教师只可见自己的统计摘要，不展示其他人员明细。

### 6.7 站内通知（Phase 16.6）

- `sys_notification` 是**个人资源**：读/标记已读一律由服务层强制 `user_id = 当前用户`，**不设权限码**（与 `/auth/me` 同类，仅需认证）；访问他人通知返回 **404**（不泄露存在性）。
- 所有角色（含 `TEACHER`）都能收到并读取自己的通知，「通知中心」菜单对所有登录用户可见。
- **生成**通知不受权限码约束（由定时任务或业务事件触发）；但**手动催办** `POST /notifications/remind` 属管理动作，复用 `task:manage`，并要求目标任务项落在操作者的数据范围内。
- 通知**只读**：仅允许 `is_read`/`read_at` 两个字段变化，正文不可修改、不可由客户端创建（防止伪造通知）。

## 7. API 权限依赖

后端按固定顺序执行：

1. 解析并验证 Access Token。
2. 检查用户状态、令牌作用域和会话撤销状态。
3. 检查权限码。
4. 解析路径/请求体中的目标资源。
5. 应用数据范围和组织类型校验。
6. 应用资源所有权、grant 和状态规则。
7. 执行事务。
8. 写审计日志。

禁止的降级方式：

- 仅在前端隐藏菜单。
- 仅检查路由参数中的 `college_id`，不检查数据库中真实资源归属。
- 先查询全部数据再在 Service 内存裁剪。
- 因用户拥有 `archive:view` 就允许下载任意档案。
- 将 `SUPER_ADMIN` 判断散落在路由中，必须由统一权限上下文处理。

## 8. 前端控制

- 登录后 `/auth/me` 返回角色、权限码和数据范围摘要。
- 路由 `meta.permission` 控制页面进入。
- Phase 27：学院管理员端导航固定 **6 项主功能 + 通知**（工作台 / 任务中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置；
  「通知」无权限码，全员可见），由 `MainLayout.vue` 的 `menuGroups`（`permission` 与 `roles` 双重裁剪）产出；
  学院侧实测隐藏「我的档案 / 系统配置 / 日志审计」，本人维护入口在任务中心「我维护的档案项」板块。
- **Phase 29（一条主线）**：`MainLayout.vue` 的 `menuGroups` 废弃，改为 **角色矩阵 `MENU_MATRIX` 是唯一真源**
  （一个角色一套菜单，多角色取并集去重，再逐条过 `permission`）。实测可见性：

  | 角色 | 菜单（顶栏通知全员可见） |
  |---|---|
  | 教师 | 工作台 / 我的档案 / 档案中心 / 基础配置（所属组织 · 表格库） |
  | 教研室管理员 | 工作台 / **项目中心** / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置 |
  | 学院管理员 | 工作台 / **项目管理** / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置 |
  | 超级管理员 | 总览 / 档案中心 / 统计分析 / 基础配置（组织与人员 · 表库目录 · 表库词条）/ 系统治理（审核授权 · 角色权限 · 系统参数 · 日志审计） |

  `/task-center` 同一路由按角色改名（矩阵决定文案），路由守门由 `task:view` 统一改为 `maintenance:batch:view`；
  超管矩阵中**没有**项目管理 / 项目中心 / 我的档案（超管只做治理，第 3 轮再收其 `maintenance:batch:publish` 等权限）。
- 学院端新组件 `CollegeDispatchPanel.vue`（任务中心「项目下发」tab）内的按钮再按权限细裁剪：
  `maintenance:batch:publish`（新建 / 下发教研室）、`maintenance:college_direct`（直发个人，例外入口）。
- `v-permission` 指令或权限函数控制按钮、操作列和批量操作显示。
- 数据范围不完整下发到前端；前端只根据后端返回的可选组织/用户列表渲染。
- 预览、下载、打印按钮既有权限码，也必须在接口失败时展示统一 403 提示。
- 权限切换后重新获取 `/auth/me`，清理旧菜单和缓存。
- **Phase 87 列表对齐（无权限码变化）**：教师 / 学院 / 教研三端「我维护的档案」列表统一 ——
  去掉「要求」列、新增「立项人」列（后端 `initiator_*`，前端 `RoleTag` 渲染主角色）；
  学院 / 教研操作列收成「材料 / 提交记录 · 查看 · 撤销」，「填报」直连与「修改配置」下线
  （后者只在「维护档案配置」页签）。孤儿维护项（`archive_id` 为空）点「材料 / 提交记录」时调
  `POST /maintenance/items/{item_id}/ensure-archive` 补建 —— 该端点权限码与填报一致
  （`maintenance:self:edit`），资源级终判由服务层 `_load_mine` 承担（**只能补建本人的维护项**）。
  ⚠️ 2026-10-13 用户裁决推翻本段：「学院 / 教研操作列收成『材料 / 提交记录 · 查看 · 撤销』」**已不成立**
  —— 该操作列**整列下线**（改为**点行进详情抽屉**）；「撤销 / 作废整个档案 / 删除记录」补进抽屉。
  本轮**不新增也不废弃**权限码，`scripts/init_db.py` 无需重跑。

## 9. 审计要求

以下动作必须记录操作者、目标、结果、IP、User-Agent、request_id 和变更摘要：

- 登录、退出、刷新令牌失败、密码修改、重置密码。
- 角色、权限、用户角色、栏目负责人变更。
- 年度要求、任务生成、任务项调整、完成率重算。
- 档案新增、编辑、软删除、恢复、永久删除。
- 上传新版本、转换重试、下载、预览票据签发、打印。
- 系统配置变更。
- 越权访问被拒绝的 403 事件（按用户和路径聚合，避免日志风暴）。
- Phase 27：`maintenance_item` 的 `source_type` 变更与学院「直发个人」动作
  （写 `source_reason`，并通知教师本人与所属教研室管理员）。
