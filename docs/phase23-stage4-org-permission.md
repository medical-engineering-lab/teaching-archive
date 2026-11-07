# Phase 23 阶段四 · 组织与权限模型（设计 + 实施）

**版本** v1 ｜ **日期** 2026-09-29 ｜ **依据** `TAMS-整改方案.md` 第 6 章 ｜ **状态** 进行中

> 铁律：新表/权限/端点/路由先改本文件，再改代码；每个增量结束停下汇报。
> 用户指令：**先开发，别着急部署**。阶段四是整套改造的**地基**（任务范围 / 档案范围 / 人员管理 / 责任矩阵都依赖它）。

---

## 0. 阶段四范围与增量拆分（依据第 6 章）

| 增量 | 内容 | 状态 |
|---|---|---|
| 4.1 | **人员删除 + 上级可管理下级 + 提权防护**（决策 7 / 问题 C7；验收 5/6/7） | 本次 |
| 4.2 | 组织：单表树 + 编码规则 + 删除限制；节点挂岗位 | **已完成**（4.2a 编码/删除已核；4.2b 岗位已交付） |
| 4.3 | 权限三层拆分 + 新权限码（`task:publish`/`task:submit`/`form:view`/`form:fill`） | **已完成** |
| 4.4 | 数据范围：默认推导（挂组织节点）+ 例外覆盖（高亮） | **已完成**（表/推导/端点/UI + 全站 enforcement 切换，见 §7.1） |
| 4.5 | 角色权限三栏界面（**后端 `role_service` 已实现，接 UI**） | **已完成** |
| 4.6 | 多角色合并 / 职责分离 / 临时授权（复用 `review_grant.effective_from/to`） | **已完成** |

> **本轮批量推进 4.2b / 4.3 / 4.6 / 4.4**（用户 2026-09-30 一次性授权）。下面第 4~7 节为各自设计，实现顺序按依赖：4.2b → 4.3 → 4.6 → 4.4。

---

## 1. 增量 4.1：人员删除 + 上级管理下级 + 提权防护

### 1.1 现状

- `DELETE /users/{user_id}` 端点已存在（权限 `user:delete`），`user_service.delete_user` 目前仅校验
  数据范围 +「不能删除当前登录账号」。
- `_ensure_user_manage_scope` 已统一收口写操作范围（超管全量 / 学院管理员=本学院（含其下教研室，因成员带
  `college_id`）/ 教研室管理员=本教研室 / 教师=仅自己）——**6.6(2) 已满足**。
- **缺口**：① 不能删超管；② 不能操作权限高于自己的人员；③ 名下有未完成任务项/未归档档案 → 拒绝；
  ④ 不能修改自己的角色与状态（防自我提权）；⑤ 只能授予「权限集合 ⊆ 自己权限集合」的角色。

### 1.2 规则（第 6.6 章）

**删除保护**

| 规则 | 处理 |
|---|---|
| 不能删除自己 | 400 `INVALID_PARAMETER` |
| 不能删除超级管理员 | 403 `PERMISSION_DENIED` |
| 不能删除权限高于自己的人员 | 403 `PERMISSION_DENIED` |
| 名下有未完成任务项 / 未归档档案 | **409 CONFLICT**，提示先交接 |
| 语义 | 软删除；历史档案/任务保留归属 |

**提权防护**

| 规则 | 处理 |
|---|---|
| 不能修改自己的角色与状态 | 403（防自我提权） |
| 只能分配「权限集合 ⊆ 自己权限集合」的角色 | 403（含自定义角色） |
| `SUPER_ADMIN` 只能由超管分配 | 403 |
| 不能删除 / 停用 / 改角色权限高于自己的用户（含超管） | 403 |
| 分配角色 / 重置密码 / 删除写审计 | 沿用既有 |

### 1.3 实现

**仓储（新增计数）**
- `task_repository.count_unfinished_items_for_user(user_id)`：`responsible_user_id=user AND deleted_at IS NULL
  AND status ∈ {pending, overdue, submitted, reviewing, rejected}`。
- `archive_repository.count_unarchived_for_user(user_id)`：`deleted_at IS NULL AND status ∈ {draft, submitted}
  AND (responsible_user_id=user OR uploader_id=user)`。

**服务（`user_service.py`）**
- `_ensure_assignable(session, principal, roles)`：`_check_role_assignment`（角色码规则，**保持不变**）
  ＋ 权限集合子集检查（`role_repository.permissions_for_role` 取码，非超管时须 ⊆ `principal.permissions`）。
- `_ensure_not_higher_privilege(session, principal, user)`：目标用户若有超管角色，或角色权限集合超出操作者
  → 403「不能操作权限高于自己的人员」。超管豁免。
- 应用点：`update_user` / `set_status` / `set_roles` / `delete_user` / `reset_password`。
- `set_roles` / `set_status`：`user.id == principal.user_id` → 403（不能改自己的角色/状态）。
- `delete_user`：+ 超管保护 + `_ensure_not_higher_privilege` + 未完成工作计数（>0 → 409）。

**前端**
- `api/admin.ts` 新增 `deleteUser(id)`（`DELETE /users/{id}`）。
- `UsersView.vue` 操作列新增「删除」（红色 + 二次确认，提示影响面 / 由后端返回"先交接"）。

### 1.4 验收（第 6.7 章）

| # | 用例 | 期望 |
|---|---|---|
| 5 | 教研室管理员把下属提成学院管理员 | 被拒（权限集合超集检查） |
| 6 | 删除有未完成任务项的人员 | 被拒（409）并提示先交接 |
| 7 | 删除超管 / 自己 | 被拒 |
| 附 | 学院管理员管理本院及下级人员 | 成功 |
| 附 | 学院管理员管理外院人员 | 403 |

### 1.5 已知偏离 / 后续

- 「不能操作权限高于自己」采用**权限集合子集**判定（同权限的平级可互管）；`_check_role_assignment`
  的角色码规则**仅用于"授予角色"场景**，行为不变（既有单测 `test_check_role_assignment` 保持通过）。
- 离职/调岗**交接向导**、**权限模拟**（6.6(5) 附加能力）留待后续。

---

## 2. 增量 4.5：角色权限三栏界面（已交付）

**背景**：后端 `role_service` 早已实现自定义角色、权限替换、系统角色保护、占用检查与审计，但前端
`RolesView.vue` 只有一个只读「查看权限」弹窗（等于白写）。本增量把 UI 接上（第 6.4 章）。

**实现**
- `api/admin.ts` 新增 `createRole` / `updateRole` / `deleteRole` / `setRolePermissions`。
- `RolesView.vue` 重写为三栏：
  - **左**：角色列表（内置 tag、数据范围、新增/编辑/删除；点选切换）——`role:create/update/delete`；
  - **中**：权限矩阵（按 `module` 分组折叠、勾选 + 脏检查「保存」）——`role:assign_permission`；
    `SUPER_ADMIN` 显示「权限固定不可改」并禁用（对齐后端 403）；
  - **右**：成员（`UserSelect` 搜索添加 / 移除，通过 `getUserRoleIds` + `replaceUserRoles` 增删，
    不覆盖其它角色）+ 数据范围预览。
- 复用既有端点：`GET/POST/PUT/DELETE /roles*`、`GET/PUT /roles/{id}/permissions`、
  `GET /users?role_id=`、`PUT /users/{id}/roles`。**无新增端点/权限/表**。

**验收**（第 6.7 章 #1）：不改代码新建「跨学院只读督导」自定义角色 → 立即生效（列表出现、可勾权限、可加成员）。

**已知偏离**
- 「三栏」为响应式 `el-row`（6/11/7），非严格固定三栏；成员列表暂按前 100 人（角色成员通常有限）。
- 数据范围仅**预览**（6.3 的「自动推导 + 例外覆盖」属增量 4.4）。

---

## 3. 增量 4.2：组织单表树（4.2a 已核，4.2b 待办）

### 3.1 现状核对（关键：第 6.1 章多数目标在 TAMS **已满足**）

| 6.1 目标 | TAMS 现状 | 结论 |
|---|---|---|
| 「学院」「教研室」两张表 → **一棵树** | 早已是**单表** `department(parent_id, type, name, code, ...)` | ✅ 已满足 |
| 删除：有档案/任务/子节点 → **禁止删除，只允许停用** | `organization_service.delete_organization` 已有 `count_references`（children/users/archives/tasks/requirements）**非零即 409**；另提供 `PATCH .../status` 停用 | ✅ 已满足（验收 #8） |
| 编码唯一 | `_ensure_code_unique`（活动数据唯一） | ✅ 已满足 |
| 编码**规则** + 清理脏值 | 仅唯一、**无格式校验** | ❌ 本次补 |
| 节点挂**岗位**（填报人/初审人/复审人） | 无 | ❌ 4.2b 待办 |

**命名偏离（记录在案）**：第 6.1 章建议 `type[SCHOOL|COLLEGE|DEPARTMENT]`；TAMS 沿用
`COLLEGE(学院)/ROOM(教研室)` 两级，不引入 SCHOOL 层级（现网学校即顶层），避免大范围改名风险。

### 3.2 本次交付（4.2a）：组织编码规则

- `organization_service.validate_org_code(code)`（纯函数）：**字母开头、2–50 位、仅限字母/数字/下划线/连字符**
  （`^[A-Za-z][A-Za-z0-9_-]{1,49}$`），归一化 `strip()`；非法 → **400**。
  用于 `create_college/create_room/update_college/update_room`（替代原直接入库）。
- 目的：阻断「A / G / 1111111 / 0000000」这类脏值（第 6.1 章）；既有合法编码（`CS`/`C1`/`CS-SE`/`FL`/`R1`）不受影响。
- 前端 `OrganizationView.vue`：编码输入加 `maxlength` + 占位提示，并在提交前做同样的正则校验。
- 测试：`tests/test_phase23_stage4.py` 参数化 15 例（合法/非法/归一化）。

---

## 4. 增量 4.2b：组织节点挂岗位（设计）

**目标**（6.1「节点属性：挂岗位」）：组织节点可声明 **填报人 / 初审人 / 复审人**，支持**多人**与**代理**。
声明性元数据，便于排障与界面提示；**审核人实际来源仍是 `review_grant`**（第 4 章），二者解耦。

**第 30 张表** `department_position`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| department_id | bigint FK→department (CASCADE) | 挂载节点 |
| position | varchar(16) | `FILLER`(填报人) / `REVIEWER1`(初审人) / `REVIEWER2`(复审人) |
| user_id | bigint FK→sys_user (CASCADE) | 任职人 |
| is_agent | boolean | 是否代理（休假代办） |
| remark | varchar(255) | 可空 |
| created_at/updated_at/deleted_at | timestamptz | 软删除 |

约束：`ck_department_position`（position 三值）；部分唯一索引 `uq_department_position_active(department_id, position, user_id) WHERE deleted_at IS NULL`。

**端点**：`GET /departments/{id}/positions`（`department:view`）、`PUT /departments/{id}/positions`（`department:update`，整体替换、逐条校验用户存在且在岗、写审计）。
**UI**：`OrganizationView` 行操作加「岗位」，弹窗按三类岗位 `UserSelect` 增删。
**迁移**：`0011_department_position`。

---

## 5. 增量 4.3：权限三层拆分与新权限码（设计）

**三层**（6.2，概念已在位）：功能点(角色) / 数据范围(4.4) / 审核授权(`review_grant`)。本增量落**新权限码**：

| 权限码 | 说明 | 变化 |
|---|---|---|
| `task:publish` | 发布任务 | **新增**，承接 `task:generate` |
| `task:generate` | 生成年度任务 | **废弃**（从 PERMISSIONS 移除，checker 改 `task:publish`） |
| `task:submit` | 提交任务项 | **新增**（从 `task:manage` 独立，授予教师） |
| `form:view` | 查看表格库 | **新增**（替换表单目录的裸 `task:view`） |
| `form:fill` | 填写/保存表格 | **新增**（替换填报链路的 `task:manage`，落实"填报=本人/有 form:fill"） |

**角色映射**：`task:publish`→SUPER/COLLEGE；`task:submit`→SUPER/COLLEGE/DEPARTMENT/TEACHER；`form:view`→全员；
`form:fill`→SUPER/COLLEGE/DEPARTMENT/TEACHER（填报仍受"负责人本人"约束）。
**影响面**：`tasks.py`(generate/submit checker)、`form_service`/`form_attachment_service`、`notifications`(催办仍 `task:manage`)、
`test_rbac`/`test_form_*`/`test_bootstrap_data`/`seed_demo` 同步。总权限 47 → **51**。

---

## 6. 增量 4.6：多角色合并 / 职责分离 / 临时授权（设计）

| 项 | 现状 | 本增量 |
|---|---|---|
| 多角色合并 | `Principal.permissions` 已是**并集** | 补「**有效权限预览**」端点 + UI |
| 职责分离 | `review_grant` 已剔除自审/本人负责项 | 核验；提交人≠终审人已有保障 |
| 临时授权 | `review_grant.effective_from/to` 已在位 | 核验；**不建代理表** |

**端点**：`GET /users/{id}/effective-permissions`（`user:view`）→ 角色并集权限码 + 各角色 data_scope + 授权范围，供人员详情/RolesView「有效权限预览」。
无新增表/权限。

---

## 7. 增量 4.4：数据范围自动推导 + 例外覆盖（设计）

**目标**（6.3）：让 **95% 的人零配置** —— 数据范围由**组织节点自动推导**，仅例外手工增补并高亮。

**第 31 张表** `user_scope`（**例外**集合，非全量）

| 字段 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| user_id | bigint FK→sys_user (CASCADE) | |
| org_id | bigint FK→department (CASCADE) | 例外组织节点 |
| include_descendants | boolean | 是否含下级（默认 true） |
| access | varchar(10) | `READ` / `WRITE` |
| remark | varchar(255) | 可空（如"跨学院只读督导"） |
| created_at/updated_at/deleted_at | timestamptz | |

约束：`ck_user_scope_access`（READ/WRITE）；部分唯一索引 `uq_user_scope_active(user_id, org_id, access) WHERE deleted_at IS NULL`。

**推导规则**（`resolve_data_scope`）：无例外 → 由用户 `department_id`（教研室）或 `college_id`（学院）**推导**为
`DEPARTMENT`/`COLLEGE` 范围；`SUPER_ADMIN` 恒 `ALL`。有例外 → 在推导基础上**并集**例外节点，并标记 `is_exception`。
**端点**：`GET/PUT /users/{id}/scopes`（`user:update`；仅超管或学院管理员，写审计）。
**UI**：人员详情新增「数据范围」块 —— 展示**推导值**（灰）与**例外项**（高亮 + 备注），可增删例外。
**迁移**：`0012_user_scope`。

**分阶段（重要）**：本增量交付 **表 + 推导函数 + 例外管理端点/UI + 预览**（`resolve_data_scope` 作为单一事实源，
供预览与后续 enforcement 使用）。**现有 `Principal.data_scope` 强制链路暂不改动**（属深层改造，单独增量），
避免在一步内改动全站权限判定。

### 7.1 收尾：全站强制链路切换（已完成）

1. **推导切换**（`core/auth.py`）：
   - 新增纯函数 `resolve_org_data_scope(is_super, college_id, department_id)`：超管→`ALL`；
     有教研室→`DEPARTMENT`；仅学院→`COLLEGE`；都无→`SELF`（**角色 `data_scope` 不再参与**）；
   - `Principal` 新增 `scope_exception_org_ids: tuple[int, ...]` 与 `allows_org(org_id, parent_id)`
     （例外节点本身 + `include_descendants=true` 时的直接子节点命中）；
   - `build_principal` 从 `user.scopes`（`UserScope` 关系，软删过滤）装配例外集合。
2. **例外强制**：
   - **组织管理**（`organization_service`）：`college_read_filter` / `room_read_filter`（新契约
     `scope_org_ids`：命中「节点本身或其直接子节点」）/ `_ensure_read_scope` / `_ensure_manage_scope`
     全部接 `allows_org`；
   - **人员管理**（`user_service`）：读取过滤与 `_ensure_user_manage_scope` 支持目标人员属于例外节点；
   - **仓储**（`organization_repository._org_query`）：新增 `scope_org_ids` 参数
     （`id.in_(ids) OR parent_id.in_(ids)`）；（`task_repository`）：`_task_query` / `list_reviewable_items`
     新增 `scope_org_ids`（`college_id.in_ OR department_id.in_`）。
3. **档案可见性**（`archive_service.visibility_clauses`）：每个例外节点生成一条
   `VisibilityClause("exception_org", org_id)` 子句（`CLAUSE_KINDS` 已注册），SQL 映射为
   `archive.college_id == v OR archive.department_id == v` —— **纯函数与 SQL 同源**，
   守卫 `test_every_clause_kind_has_sql_mapping` 通过；`_in_org_range`/`can_view` 同步接例外；
   **统计**的档案计数复用同一子句构造器（`statistics_service._clauses`），自动随例外生效。
4. **任务面**（`task_service`）：`task_scope_filter` 输出 `scope_org_ids`；
   `_ensure_task_scope` / `_validate_assignee` 支持例外节点；列表显式筛选例外学院/教研室不再误拦。

**统计残余收口（同日补齐）**：`statistics_repository._item_scope` 与 7 个统计函数
（`item_stats_total` / `item_stats_by_dimension` / `missing_items` / `due_soon_count` /
`recent_item_activity` / `pending_task_summaries` / `trend_series`）及 `organization_counts`
均新增 `scope_org_ids`（例外节点按 OR 并入任务项统计与人员/教研室计数；
`college_count` 保持结构语义 1）。4.4 至此**无残余**。


