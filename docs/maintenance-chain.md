# Phase 24 · 教师档案维护链路（学院任务 → 教研室 → 维护项）

**版本** v1（设计态） ｜ **日期** 2026-10-03 ｜ **状态** 设计完成，待确认后进入实现
｜ **依据** 用户 2026-10-03 拍板方案 + 本项目铁律「先改 docs 再改代码」

> 一句话：**本轮不碰档案卷，不动审核链，只把「谁维护什么、谁下发什么、教师怎么提交」这层重建起来。**

---

## 0. 本轮范围

### 0.1 做三件事

1. **收缩教师权限** —— 教师退出任务中心，只维护自己的档案维护项。
2. **建立教师档案维护** —— 新增 5 张业务层表（`form_entry` / `task_batch` /
   `department_task` / `maintenance_assignment` / `maintenance_item`），不动既有档案与审核表。
3. **建立学院 → 教研室二级任务结构** —— 学院下发、教研室承接、生成教师维护项。

### 0.2 完全冻结（本轮一行代码都不许碰）

```
archive_group          档案按卷
档案中心按卷展示
正式档号重构
档案编号规则大改
审核授权配置 / 审核链规则 / 审核页面 / 现有档案提交与审核接口
当前档案怎么落库、附件、PDF、版本机制
当前档案列表与详情
```

### 0.3 明确「沿用不变」的既有机制

| 机制 | 沿用方式 |
|---|---|
| 审核授权配置 | `review_grant` 表与配置页面不动 |
| 审核人解析规则 | 不动（`fetchMyReviewers` / `_resolve_reviewers`） |
| 审核状态流转 | `submit_archive` / `review_archive` / 免审直通 / 退回，全部不动 |
| 档案删除审核、档案修改审核 | 不动 |
| 现有档案落库 | 不动；维护项只对档案加一个引用列 `archive.maintenance_item_id` |

### 0.4 与既有任务链路的边界（★本轮最容易做歪的地方）

现有任务链路（Phase 23 阶段六，已上线）是：

```
archive_annual_task（学年/学期/主题/学院/教研室）
  └─ archive_annual_task_item（负责人 = 教师，一项一档）
       └─ task_required_form（绑表清单）
            └─ archive（archive.task_item_id）
```

新维护链路（本轮）是：

```
task_batch（学院） → department_task（教研室）
  → maintenance_assignment（教师 × 表） → maintenance_item（实际维护项）
       └─ archive（archive.maintenance_item_id，引用列）
```

**边界规则**：

- 两套链路**并存不合并**，本轮不做数据迁移、不动 `archive_annual_task` 及既有任务项。
- 既有任务链路只对**学院管理员 / 教研室管理员 / 超级管理员**保留；教师端新链路走维护项。
- 一个档案的「来源」由引用列区分，三选一：`task_item_id`（任务通道）/
  `maintenance_item_id`（维护通道）/ 都为 `NULL`（人工上传的手工通道）。
- 教研室管理员**不再拥有发布学院任务的能力**（`task:publish` 从 DEPARTMENT_ADMIN 移除），
  它的「发布」动作下沉为学院层的 `task_batch:publish`。

---

## 1. 职责重分层

| 角色 | 职责 | 主入口菜单 |
|---|---|---|
| 普通教师 TEACHER | 维护自己的档案维护项（在线填表 / 上传附件）→ 提交审核 | Phase 29 第 2 轮起：**只有 3 项** —— 工作台 · 档案中心 · 基础信息；顶栏仅「个人中心 / 退出」。档案中心教师版三页签（**我维护中的档案**（Phase 32 改名，原「待维护」） / 已提交 / 已归档），第一页签即原独立「我的档案」（路由 `/maintenance/mine` 与页面已删）；基础信息 = 所属组织（只读）+ 可用表格（只读）。Phase 32 起教师**能收到通知但没有通知中心**，通知只在工作台「我的通知」卡片出现。详见 [phase29-task-system-rework.md](phase29-task-system-rework.md) §7 |
| 教研室管理员 DEPARTMENT_ADMIN | **接收学院任务 → 项目配置（多选表格 + 选教师）→ 生成维护项 → 看本教研室进度** | 项目中心（Phase 33：我维护的档案项 / **项目配置** / 待我审核）。「项目下发」是**学院管理员 / 超管**的说法，教研管理员端叫「项目配置」，两者互斥 |
| 学院管理员 COLLEGE_ADMIN | 新建学院任务 → 选表库词条 → 选目标教研室 → 下发给教研室 → 看教研室进度 | 学院任务 |
| 超级管理员 SUPER_ADMIN | 表库词条 · 审核授权 · 系统配置 · 全平台兜底 | 不变（+ 词条维护） |

### 1.1 教研室管理员砍掉的动作

```
发布任务 / 任务发布向导 / 自定义任务 / 改派任务 / 催办任务 / 任务管理 / 任务中心
```

替代动作统一为「维护配置」（Phase 33 起菜单名「**项目配置**」）：

```
搜索表号 / 表名 / 词条编码 → 多选表格 → 选教师（可「全选本室教师」批量）
  → 周期 / 份数 / 必填 / 截止 → 对每张表逐条生成教师维护项
```

Phase 33（追加整改）明确口径：项目配置**不是发布普通任务**，产物永远是教师维护项；
表格数按实际数据展示（`可用表格 N 张`），**不写死任何数字**；
选择面复用既有接口（`listForms` + `listFormEntries` + `createAssignments`），**不新建后端模型**。

语义差异：不是「发布任务」，而是「**配置教师需要维护哪些档案**」；产物叫**教师维护项**，不叫任务。
一个表发给多个教师 = 一次配置多个教师 = 生成多条维护项，**不是**多个独立发布任务。

### 1.2 临时任务与表库外事项（用户遗留情况的处理口径）

- 教研室**不得**自行造临时任务；临时事项必须**在表库中有对应词条**。
- 表库里没有的事：由超级管理员/学院管理员先在 **表库词条** 中新增词条，再交由教研室配置给教师。
- 杜绝脱离 85 表体系的自定义任务。

---

## 2. 数据模型（迁移 **0028**，第 36–40 张表）

> 字段口径沿用项目铁律：年度按**学年**（`year` 存起始年），学期是学年的子维度（`0/1/2`）。

### 2.1 `form_entry` —— 表库词条（第 36 张表）

**定位**（✓ D3 拍板：**接受双目录**）：`archive_form` 管**表格本体**
（`form_no` / `name` / `form_type` / `form_frequency` / `version` / `fields` / `template`）；
`form_entry` 管**维护业务属性**（责任层级 / 周期 / 模式 / 份数 / 是否允许在线填表）。

> 为什么不能只在 `archive_form` 加列：85 张表是**固定表目录**，`archive_form` 删除会毁历史数据与版本绑定；
> 而词条是**业务口径**，需要超管按实际业务增删。分开才不会互相绑架。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | bigint PK Identity | | |
| entry_code | varchar(30) | NOT NULL UNIQUE | 稳定业务码，如 `18-1`、`2` |
| form_id | bigint | FK→`archive_form.id` **RESTRICT** NULL | 关联的表格本体；**真实外键**，删表会挡住 |
| parent_entry_id | bigint | 自引用 FK→`form_entry.id` SET NULL | 上级词条（`18-1` 的父为 `18`），供折叠展示 |
| title | varchar(100) | NOT NULL | 表名（冗余相册面名，便于列表展示） |
| owner_level | varchar(20) | NULL, CHECK `('TEACHER','DEPARTMENT','COLLEGE')` | 默认维护主体 |
| maintenance_mode | varchar(20) | NULL, CHECK `('ONLINE','ATTACHMENT','MIXED')` | 在线填表 / 上传附件 / 混合 |
| frequency_override | varchar(20) | NULL, CHECK `('annual','semester','on_change','first','na')` | 周期；NULL = 沿用 `archive_form.form_frequency` |
| allow_online_fill | boolean | default true | 允许在线填表（ONLINE/MIXED 依据） |
| allow_attachment | boolean | default true | 允许上传附件 |
| default_required | boolean | default false | 默认是否必填 |
| default_copies | integer | default 1, CHECK `>= 1` | 默认份数 |
| active | boolean | default true | 是否生效 |
| source_note | text | NULL | 来源说明 |

索引：`uq_form_entry_code(entry_code)`、`ix_form_entry_form(form_id)`、
`ix_form_entry_parent(parent_entry_id)`

> **表号、表名、字段定义一律不在 `form_entry` 重复维护**（D3 硬约束）。
> 同一个表格可以有多个维护词条变体，但默认一对一：配置教师维护项时选 `form_entry`，
> 链路自动取 `form_entry.form_id` 作为 `maintenance_item.form_id`。

### 2.2 `task_batch` —— 学院任务（第 37 张表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | bigint PK | | |
| batch_no | varchar(60) | NOT NULL | 业务编号 |
| title | varchar(200) | NOT NULL | 任务标题 |
| year | smallint | CHECK `2000..2100` | 学年起始年 |
| term | smallint | CHECK `0..2` | 0 全学年 / 1 第一学期 / 2 第二学期 |
| college_id | bigint | FK→`department.id` RESTRICT | 学院 |
| deadline | date | NULL | 学院层截止 |
| status | varchar(20) | CHECK `('draft','published','in_progress','partial','completed','cancelled')` | 默认 `draft`（Phase 27 / 迁移 0030 口径对齐方案第十四章） |
| description | text | NULL | 任务要求 |
| created_by | bigint | FK→`sys_user.id` RESTRICT | 创建人 |

索引：`uq_task_batch_no(batch_no)`、`ix_batch_college_year(college_id, year)`、
`ix_batch_status(status)`

### 2.3 `department_task` —— 教研室任务（第 38 张表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | bigint PK | | |
| batch_id | bigint | FK→`task_batch.id` CASCADE | 来源学院任务 |
| college_id | bigint | FK→`department.id` RESTRICT | 学院（冗余自 batch，便于数据范围过滤） |
| department_id | bigint | FK→`department.id` RESTRICT | 教研室 |
| status | varchar(20) | CHECK `('pending','accepted','in_progress','completed','cancelled')` | 默认 `pending`（Phase 27 / 迁移 0030 口径；`closed` 归入 `completed`） |
| deadline | date | NULL | 承接后截止（可晚于学院） |
| accepted_at | datetime | NULL | 接收时间 |
| accepted_by | bigint | FK→`sys_user.id` SET NULL | 接收人 |

索引：`uq_department_task(batch_id, department_id)`（★保证「下发」幂等：一个学院任务对一个教研室只一条）、
`ix_dept_task_department(department_id, status)`

### 2.4 `maintenance_assignment` —— 教师维护配置（第 39 张表）

「谁维护什么表」，可多次配置、可改期，是**配置层**。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | bigint PK | | |
| department_task_id | bigint | FK→`department_task.id` CASCADE **可空**（Phase 27） | 所属教研室任务；学院直发个人不产生教研室任务，故可空 |
| source_type | varchar(20) | NOT NULL default `DEPARTMENT_CONFIG`，CHECK `('DEPARTMENT_CONFIG','COLLEGE_DIRECT','SYSTEM_FALLBACK')`（Phase 27） | 配置来源，供统计下钻与审计 |
| source_reason | text | NULL（Phase 27） | 直发原因（学院直发个人必填） |
| user_id | bigint | FK→`sys_user.id` RESTRICT | 负责教师 |
| form_id | bigint | FK→`archive_form.id` RESTRICT | 维护的表 |
| form_version_id | bigint | FK→`archive_form_version.id` SET NULL | 绑定的模板版本 |
| entry_id | bigint | FK→`form_entry.id` SET NULL | 来源词条（口径追溯） |
| year | smallint | CHECK `2000..2100` | 学年 |
| term | smallint | CHECK `0..2` | 学期 |
| copies | integer | default 1, CHECK `>= 1` | 份数 |
| required | boolean | default false | 是否必填 |
| deadline | date | NULL | 截止 |
| effective_from / effective_to | date | NULL | 生效区间 |
| status | varchar(20) | CHECK `('draft','active','paused','cancelled')` | 默认 `active` |
| created_by | bigint | FK→`sys_user.id` SET NULL | 配置人 |

索引：`uq_maintenance_assignment(department_task_id, user_id, form_id)`（同配置重复插入幂等）、
`ix_maint_assign_user_status(user_id, status, deadline)`、`ix_maint_assign_dept_task(department_task_id)`

### 2.5 `maintenance_item` —— 教师实际维护项（第 40 张表）

「实际要交的那一份」，生成后由教师提交，1:1 对应一份档案。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | bigint PK | | |
| assignment_id | bigint | FK→`maintenance_assignment.id` SET NULL | 来源配置 |
| source_type | varchar(20) | NOT NULL default `DEPARTMENT_CONFIG`，CHECK 同上（Phase 27） | 维护项来源，随配置继承 |
| form_id | bigint | FK→`archive_form.id` RESTRICT | 表 |
| form_version_id | bigint | FK→`archive_form_version.id` SET NULL | 绑定的模板版本 |
| entry_id | bigint | FK→`form_entry.id` SET NULL | 来源词条 |
| user_id | bigint | FK→`sys_user.id` RESTRICT | 维护教师 |
| year | smallint | CHECK `2000..2100` | 学年 |
| term | smallint | CHECK `0..2` | 学期 |
| status | varchar(20) | CHECK `('pending','submitted','reviewing','rejected','completed','archived','overdue')` | 默认 `pending` |
| deadline | date | NULL | 截止 |
| submitted_at | datetime | NULL | 提交时间 |
| reviewed_at | datetime | NULL | 审核时间 |
| reject_reason | text | NULL | 退回原因（退回必填） |
| archive_id | bigint | FK→`archive.id` SET NULL | 落库档案 |
| form_instance_id | bigint | FK→`archive_form_instance.id` SET NULL | 在线填表实例 |

索引：`uq_maintenance_item_assignment(assignment_id)`（★一个配置只产一条维护项，生成幂等）、
`ix_maint_item_user_status(user_id, status, deadline)`、`ix_maint_item_form(form_id)`、
`ix_maint_item_archive(archive_id)`

> **「即将到期」不落库**：是派生状态 —— `status ∈ (pending, submitted, reviewing)` 且
> `deadline - today <= 7 天`。教师工作台把它作为一个筛选项/分组，不是状态机的第 8 个值。

### 2.6 既有表的唯一改动：`archive.maintenance_item_id`

```
archive.maintenance_item_id  bigint NULL  FK→maintenance_item.id  ON DELETE SET NULL
Index: ix_archive_maintenance_item(maintenance_item_id)
```

- 由维护项提交建档时回填；审核通过后档案 `status = archived`。
- 与 `archive.task_item_id`、`archive.maintenance_item_id` 并列构成「档案来源三判据」。

### 2.7 `sys_notification` 一处改动

`ck_notification_type` 白名单扩展一个新类型 **`maintenance_assigned`**（Phase 24 唯一新增通知类型）。

> **Phase 29 第 2 轮已下线**：`_notify_maintenance_assigned()` 与两处调用全部删除，
> `maintenance_assigned` 通知不再产生（教师端无通知体系）。该 CHECK 值保留在库里（历史数据可读），
> 但链路侧不再写入。教师端改由「工作台待维护卡片 + 档案中心待维护页签徽标」提示新增维护项。

### 2.8 迁移与种子影响

| 项 | 变化 |
|---|---|
| 迁移 | 新增 `0028_maintenance_chain`（5 张新表 + archive 加列 + notification CHECK 扩展） |
| `bootstrap_data.PERMISSIONS` | 51 → **62**（新增 11 个，见 §4）；Phase 27 再 +1 = **63**（`maintenance:college_direct`） |
| `bootstrap_data.ROLE_PERMISSIONS` | TEACHER 撤 `task:view`/`task:submit`；DEPARTMENT_ADMIN 撤 `task:publish`；Phase 27 学院端撤 `form_entry:view`/`log:view`/`log:export` 49 → 47 |
| 迁移链后续 | 0028 → `0028_form_instance_cascade` → `0029_merge_form_and_maintenance` → **`0030_college_portal`**（Phase 27：两处 `source_type` + `source_reason`、`department_task_id` 放宽可空、两处状态口径迁移） |
| 测试断言 | `tests/test_bootstrap_data.py` 的 `len(PERMISSIONS) == 51` 需同步改为 62/63 |
| 部署注意 | 角色权限绑定在 `sys_role_permission` 数据里，**种子更新后必须跑 init_db（或 `scripts/sync_roles.py`）**，否则线上教师仍能看到任务中心 |

---

## 3. 流程与状态机

### 3.1 三级流程

```
学院管理员          教研室管理员          普通教师
创建学院任务   →
选表库词条
选目标教研室
下 发  ──────────→  待落实学院任务
                    （点「接收」→ accepted）
                    选教师
                    选词条（默认带出  周期/必填/份数）
                    设 周期 · 份数 · 必填 · 截止
                    生成维护项 ─────→  工作台出现「我的档案维护」
                    看进度                在线填表 / 上传附件
                    保存草稿 → 提交审核 ───→ 走现有审核机制
                                          审核通过 → 现有落库（archive.status=archived）
```

### 3.2 `maintenance_item` 状态机（对齐现有任务项语义）

```
pending ──提交──▶ submitted ──自动进──▶ reviewing ──审核通过──▶ completed ──归档──▶ archived
   ▲                  │                                            │
   └──退回(reason)────┴── 重提 ──▶ submitted（无审核人时直通 archived）◀┘
   
submitted / reviewing 超过 deadline 时逾期派生标记（overdue 为派生展示，不改写 status）
```

- **没设审核授权 = 免审直通**：`review_grant` 链为空时提交即 `completed` 并走成果归档
  —— 完全沿用审核链 v2 的既有结论，本轮**不新增兜底逻辑**。
- 退回：`reject_reason` 必填，`status → rejected`，教师可重提。
- 维护项**不设独立的审核状态**：审核以档案为单位（`archive` 走 `submit_archive` / `review_archive`）。

> **Phase 31（2026-10-03）档案状态口径同步**：档案侧已收口为
> `draft / submitted / rejected / archived / void` 五态（`rejected` = 审核退回返回维护人），
> 「未归档」只是 `draft+submitted+rejected` 的派生查询口径，**不是状态**；
> 「归档确认」动作、`archive:archive` 权限、`archive.auto_archive_on_task_approve` 配置均已撤销，
> 审核通过 / 免审直通都**直接落到 archived**。
> 维护项侧分桶随之对齐：教师端档案中心「待维护」页签含 `rejected`
> （退回 = 还要改 = 待维护），「已提交」页签只放 `submitted / reviewing`。
> 详见 [docs/archive-status-rework.md](archive-status-rework.md)。

### 3.3 提交链路（★实现要点）

维护项提交**复用迁移 0027 已落地的手工通道**，不新建审核：

```
POST /maintenance/items/{id}/submit
  1. 校验：维护项属于本人 / 可编辑 / deadline 未超（超期可提交但标 overdue）
  2. 无档案则建档：POST /archives（带 form_id + term）→ 得到 archive_id + form_instance_id
     · 在线填表型（maintenance_mode=ONLINE/MIXED）：开在线实例，回填 maintenance_item.form_instance_id
     · 附件型（ATTACHMENT）：走文件上传，回填 archive 首个版本
  3. archive.maintenance_item_id = 维护项 id（回填）
  4. 调既有 submit_archive(archive_id) → 现有审核链 / 免审直通
  5. maintenance_item.status = submitted →（免审时）completed + archived
  6. 写审计，不额外发通知（本轮只通知「新增维护项」）
```

---

## 4. 权限

### 4.1 新增权限码（11 个，51 → 62）

| 权限码 | 名称 | 说明 |
|---|---|---|
| `form_entry:view` | 查看表库词条 | 查看 85 表目录的维护口径 |
| `form_entry:manage` | 维护表库词条 | 超管新增/编辑词条（owner_level / maintenance_mode / frequency_override / allow_online_fill / allow_attachment / default_required / default_copies） |
| `maintenance:batch:view` | 查看学院任务 | 学院/教研室查看 |
| `maintenance:batch:publish` | 发布学院任务 | 学院新建并下发教研室 |
| `department_task:view` | 查看承接任务 | 教研室看本室承接 + 学院看全部 |
| `maintenance:configure` | 教师维护配置 | 选教师 / 选词条 / 设周期份数必填截止 / 接收学院任务 |
| `maintenance:assign` | 生成维护项 | 按配置批量生成 `maintenance_item`（Phase 29 第 2 轮起**不再发新增通知**）；撤回重建 |
| `maintenance:view_department` | 查看本教研室维护进度 | 教研室进度汇总 |
| `maintenance:self:view` | 查看我的档案维护 | 教师端列表 |
| `maintenance:self:edit` | 维护我的档案 | 在线填表 / 上传附件 / 保存草稿 |
| `maintenance:self:submit` | 提交我的档案维护 | 走现有审核 |

> Phase 27 追加 1 个（`maintenance:college_direct`）：学院**直发个人**的例外入口（方案第五章），
> 与「教研室配置 → 生成维护项」并行但不合并；授予超管与学院管理员，只填原因即可绕过一层教研室。

### 4.2 角色矩阵变化（✓ = 授予）

| 权限码 | 超管 | 学院管理员 | 教研室管理员 | 教师 |
|---|:--:|:--:|:--:|:--:|
| `form_entry:view` | ✓ | ✓ | **—（Phase 26 移除）** | ✓ |
| `form_entry:manage` | ✓ | | | |
| `maintenance:batch:view` | ✓ | ✓ | ✓（保留但界面不用，见 §6.3） | |
| `maintenance:batch:publish` | ✓ | ✓ | **—（移除）** | |
| `department_task:view` | ✓ | ✓ | ✓ | |
| `maintenance:configure` | ✓ | | ✓ | |
| `maintenance:assign` | ✓ | | ✓ | |
| `maintenance:view_department` | ✓ | ✓ | ✓ | |
| `maintenance:self:view/edit/submit` | | | | ✓ |
| `task:publish` | ✓ | ✓ | **—（移除）** | **—（移除）** |
| `task:view` | ✓ | ✓ | ✓ | **—（移除）** |
| `task:manage` | ✓ | ✓ | ✓ | |
| `task:submit` | ✓ | ✓ | ✓ | **—（移除，D1 拍板）** |
| `task:review` | ✓ | ✓ | ✓ | |
| `form:view` / `form:fill` | ✓ | ✓ | ✓ | ✓（现有） |
| `log:view` / `log:export` | ✓ | **—（Phase 27 移除）** | **—（Phase 26 移除）** | |
| `maintenance:college_direct` | ✓ | ✓ | | |

> **D1 已拍板**：教师 `task:view` / `task:submit` / `task:publish` / `task:manage` **全部移除**，
> 教师彻底退出任务通道；教师保留 `maintenance:self:view/edit/submit` 三个入口。
> 旧教师任务数据作为 legacy 保留，不再有教师端新入口，遗留未完成任务由管理员处理。
>
> **Phase 26 追加**：教研室撤销 `form_entry:view`（表库词条业务属性只留超管，教研室只选表格不配置词条）
> 与 `log:view` / `log:export`（「日志审计」菜单随菜单权限裁剪自动隐藏）。
>
> **Phase 27 追加**：学院管理员撤销 `form_entry:view`（表库词条随菜单并入「表格库与配置」，仅超管可看）、
> `log:view` / `log:export`（学院端不再有日志审计入口），持有数 49 → **47**；
> 新增 `maintenance:college_direct` 使学院能走「直发个人」例外链路。
> `maintenance:batch:view` 与 `task:publish` 的差别要分清：前者码保留（学院下发链路的兼容判断依赖它），
> 但**界面不开放给教研室**；后者才是真正的发布能力，已在 Phase 24 从教研室收回。
> 详见 [phase26-department-portal.md](phase26-department-portal.md)。

---

## 5. 新增接口（暂估 14 个，以 `api.md` §3 归一后为准）

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/form-entries?keyword=&topic_id=&parent_code=&page=` | `form_entry:view` |
| POST | `/form-entries` | `form_entry:manage` |
| PUT | `/form-entries/{id}` | `form_entry:manage` |
| POST | `/maintenance/batches` | `maintenance:batch:publish` |
| GET | `/maintenance/batches?college_id=&year=&status=` | `maintenance:batch:view` |
| POST | `/maintenance/batches/{id}/publish` | `maintenance:batch:publish` |
| GET | `/maintenance/batches/{id}/progress` | `maintenance:batch:view` / `maintenance:view_department` |
| GET | `/maintenance/department-tasks?department_id=&batch_id=` | `department_task:view` |
| POST | `/maintenance/department-tasks/{id}/accept` | `maintenance:configure` |
| GET | `/maintenance/department-tasks/{id}/progress` | `maintenance:view_department` |
| POST | `/maintenance/assignments` | `maintenance:assign`（生成维护项 + 通知） |
| PUT | `/maintenance/assignments/{id}` | `maintenance:configure` |
| POST | `/maintenance/assignments/{id}/regenerate` | `maintenance:assign` |
| GET | `/maintenance/assignments?department_task_id=` | `maintenance:view_department` |
| GET | `/maintenance/mine?status=&due_soon=&page=` | `maintenance:self:view` |
| GET | `/maintenance/items/{id}` | `maintenance:self:view` / `maintenance:view_department` |
| POST | `/maintenance/items/{id}/submit` | `maintenance:self:submit` |

Phase 27 学院端新增 3 个（迁移 0030 前后口径一致，无需改表即可上线）：

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/maintenance/college-direct` | `maintenance:college_direct` | 学院直发个人（例外入口，须填 `reason`），落 `source_type=COLLEGE_DIRECT` + `source_reason`，并通知所属教研室 |
| GET | `/statistics/maintenance/overview` | `maintenance:batch:view` / `maintenance:view_department` | 学院维护大盘：项目进度 / 教研室接收 / 配置数 / 完成率 |
| GET | `/statistics/maintenance/teachers?department_id=&keyword=&page=` | `maintenance:view_department` | 维护明细下钻：学院 → 教研室 → 教师 |

既有档案接口（`POST /archives`、`POST /archives/{id}/submit`、`POST /archives/{id}/review` 等）**一律不改**。

分页与前端铁律沿用：`page_size ≤ 100`；人员下拉走 `UserSelect.vue`； Blob 下载；
路由 `meta.permission` 对应后端权限码。

---

## 6. 前端 IA

| 角色 | 菜单 | 页面 |
|---|---|---|
| 教师 | Phase 25 起：工作台 · **我的档案**（原「我的档案维护」改名合并）· 档案中心 · 基础配置（所属组织/表格库）· 通知 | `/maintenance/mine` |
| 教研室管理员 | Phase 29 起：工作台 · **项目中心** · 档案中心 · 统计分析 · 人员与组织 · 表格库与配置（原「维护管理」并入「档案配置」） | `/task-center`，`?tab=config` |
| 学院管理员 | Phase 29 起（固定 6 项）：工作台 · **项目管理** · 档案中心 · 统计分析 · 人员与组织 · 表格库与配置 | `/task-center`，`?tab=dispatch` |
| 超管 | Phase 29 起：总览 · 档案中心 · 统计分析 · 基础配置（组织与人员 · 表库目录 · 表库词条）· 系统治理（审核授权 · 角色权限 · 系统参数 · 日志审计） | 现有页 |

- 教师侧**不再出现「任务中心」**：`/task-center` 的 `meta.permission = maintenance:batch:view`，
  教师失去该权限后菜单自动隐藏；直接输入 URL 会被后端 403（后端强制，不靠前端拦）。
- 教师填表**复用既有 `/forms/instances/:id`（FormFillView）**：维护项提交建档后拿到
  `form_instance_id`，前端跳转过去填；提交按钮文案沿用上一轮的动态文案
  （无审核人 → 「提交」，有审核人 → 「提交审核」，超管 → 「保存并归档」）。

### 6.1 Phase 26：任务中心三板块

```text
任务中心（/task-center，?tab=mine|config|review）
  ├─ 我维护的档案项   —— 原「我的任务项」改名，列：表号/表名/学年学期/截止/状态/操作
  ├─ 档案配置         —— <MaintenanceConfigPanel>（原 Phase 24 独立「维护管理」）
  │                       ├ 待落实学院任务（department_task 承接 / 接收 / 进度）
  │                       ├ 教师维护配置（教师 | 应维护表 | 必填 | 份数 | 截止 | 状态，行内编辑）
  │                       └ 生成结果（el-descriptions + el-progress）
  │                     + 学院/超管专属：发布记录（改派/催办/撤销/删除）+ 发布任务（task:publish）
  └─ 待我审核         —— 档案审核（archive:review）+ 任务项审核（task:review），入口由审核授权决定
```

- `/maintenance/admin` 改为 `redirect: { name: 'task-center' }`；`MaintenanceAdminView.vue` 已删除。
- 「年度任务管理」tab 连同「一键派发」与年度任务预设 UI 一并移除（用户 2026-10-03 拍板），
  发布入口统一由「发布记录 / 发布任务」承载。
- 配置保存即生成 `maintenance_item`（幂等）并发「新增维护项」通知；
  **该面板不产生任何审核动作**。

### 6.2 工作台（简化版）

管理台 3 卡（待配置 / 待审核 / 维护进度）+ 快捷入口（任务中心 / 统计分析 / 档案中心）
+ 最近记录（最近生成维护配置 / 最近提交维护项 / 最近待审核 / 最近已归档 / 通知）。
**不出现**年度任务管理、任务发布、学院任务、全量任务大盘、复杂统计、日志入口、表库词条。
教师仍走 4 卡（待维护 / 即将到期 / 已提交 / 已归档）分支，同一文件双分支渲染。

### 6.3 `maintenance:batch:view` 保留但界面不用

菜单「学院任务」只对 `roles ∈ {超管, 学院管理员}` 渲染，教研室拿得到这个权限码、看不到这个菜单；
学院下发链路（`task_batch` → `department_task`）的接口与权限判断不受影响。
Phase 27 起该菜单删除，内容移入任务中心「项目下发」tab（§6.5）。

### 6.5 Phase 27：学院端「管项目 → 下发教研室 → 看进度」

```text
工作台（学院版 5 卡）
  ├ 进行中项目      —— task_batch.status ∈ (in_progress, partial)
  ├ 待落实教研室    —— department_task_count = 0 的学院任务数
  ├ 待我审核        —— review.reviewing 计数
  ├ 已完成项目      —— status = completed
  └ 学院维护完成率  —— completed / required（派生，不落库）
  + 最近下发项目表（项目 / 学年学期 / 承接教研室 / 学院总截止 / 状态）
  + 最近教研室进度表（承接状态 / 维护项 / 已完成 / 待维护 / 完成率）

任务中心（/task-center，?tab=mine|dispatch|review）
  ├─ 我维护的档案项   —— 仅学院可见时换成学院口径列表（原教师列表）
  ├─ 项目下发         —— <CollegeDispatchPanel>（Phase 27 新增组件）
  │                     ├ 学院项目列表（新建 / 按学年、状态筛选 / 发布 / 编辑）
  │                     ├ 下发教研室（POST .../publish → 生成 department_task，幂等）
  │                     ├ 教研室进度（.../progress by_department + 完成率条）
  │                     └ 直发个人（POST /maintenance/college-direct，reason 必填 + 二次确认）
  └─ 待我审核         —— 同前

统计分析（承接维护大盘）
  ├ 指标卡 5 个（维护项总数 / 待维护 / 待审核 / 已完成 / 已归档）
  ├ 各教研室完成率柱图（ECharts）
  ├ 来源分布表（DEPARTMENT_CONFIG / COLLEGE_DIRECT / SYSTEM_FALLBACK）
  ├ 各教研室承接进度表（点击行下钻）
  └ 教师明细表（学院 → 教研室 → 教师，关键字 + 分页）
```

- **学院默认只管理到教研室**，不再逐个教师配置；「直发个人」是方案第五章保留的**例外入口**，
  走 `maintenance:college_direct` 权限码（仅超管 / 学院管理员），且必须填写直发原因。
- 学院管理员的菜单**不再单列「我的档案」**（Phase 29 起由 `MainLayout.vue` 的**角色矩阵**决定：`roles` 白名单写法整体废弃），
  学院看自己的维护项走任务中心「我维护的档案项」板块。
- 前端判断学院身份的口径统一为：`!isMine && authStore.hasPermission('maintenance:batch:view')`。

### 6.6 Phase 29：菜单改角色矩阵（一条主线，先收口）

- `MainLayout.vue` 的 `menuGroups`（`permission` + `roles` + `flat` 零散裁剪）**整体废弃**，改由
  `MENU_MATRIX: Record<role, MenuItem[]>` 生成：一个角色一套菜单，多角色取并集去重，再逐条过 `permission`。
- 五表命名口径在代码层沿用旧表名（`task_batch` = 项目、`department_task` = 教研室项目、
  `maintenance_assignment` = 档案配置、`maintenance_item` = 档案项），**UI/文档统一叫新名字**，不新建表、不改名。
- 明细与决策点见 [phase29-task-system-rework.md](phase29-task-system-rework.md)。

### 6.4 教师工作台列表

| 表号 | 表名 | 学年学期 | 截止 | 状态 | 操作 |
|---|---|---|---|---|---|
| 18-1 | 教师任课情况 | 2026-2027 第一学期 | 2027-01-31 | 待维护 | 在线填报 |
| 37 | 听课登记与记录 | 2026-2027 第一学期 | 2027-01-31 | 已退回 | 查看原因 |

- 状态分组：待维护 / 即将到期（派生）/ 已提交 / 已退回 / 已归档。
- 「我的档案维护」不显示任何他人的维护项（服务端按 `user_id` 强制）。

---

## 7. 通知策略（本轮只发一类）

**只通知：新增维护项。**

```
【新增维护项】
你新增了「18-1 教师任课情况」，请于 2027-01-31 前维护。
```

- 落点：`sys_notification`，`type = maintenance_assigned`，`level = WARNING`，
  `ref_type = maintenance_item`、`ref_id = item.id`，
  `dedup_key = maintenance_assigned:{item_id}`（沿用现有幂等唯一索引，重复生成不刷屏）。
- **不通知**：已提交 / 审核中 / 已通过 / 已归档 / 普通状态变化 —— 这些只在工作台列表体现。
- 后续如需「到期提醒 / 逾期 / 退回」，再单独加开关与通知类型（本轮不做）。

---

## 8. 表库补全口径

当前线上：81 条实际表词条，表号覆盖到 85，无重复表号 / 表名 / 空主题 / 无版本表单 / 无无字段表单。

本轮**只补** `form_entry` 上的业务属性：

```
owner_level · maintenance_mode · frequency_override · allow_online_fill ·
allow_attachment · default_required · default_copies · parent_entry_id
```

（`title` / `entry_code` 随 `archive_form` 已有 81 条基线一行建好，不额外造数据）

**不强行补** 34、47、48、49、50、52、53、54、58、59 —— 文档没有的，不造空词条
（留空即 `NULL` / 沿用 `form_frequency` 默认值，不报错、不阻断）。

---

## 9. 开发顺序

| 阶段 | 内容 | 出口 |
|---|---|---|
| **第 1 阶段** | 建 5 张表（`form_entry`/`task_batch`/`department_task`/`maintenance_assignment`/`maintenance_item`）+ `archive.maintenance_item_id` + 迁移 0028 + 权限与角色种子 + 11 个权限码 | 迁移 `alembic upgrade head` 通过；`test_bootstrap_data` 断言同步 |
| **第 2 阶段** | 学院任务创建 / 下发、教研室承接、教师维护配置与维护项生成（含通知） | 学院→教研室→教师三级串通 |
| **第 3 阶段** | 教师端：工作台聚合 + 我的档案维护列表 + 在线填表/附件 + 保存草稿 | 教师只看到自己的 |
| **第 4 阶段** | 接现有审核接口（维护项提交 → 建档 → `submit_archive`） | 提交即走现有审核，无审核人直通 |
| **第 5 阶段** | 权限收缩（教师撤 `task:*`、教研室撤 `task:publish`） + 菜单/路由调整 + 验收 | 全门禁过 |

D1–D5 已于 2026-10-03 拍板，**五个阶段一次性实施完**（不再逐阶段停下待确认），门禁与验收清单见 §10。

---

## 10. 验收清单（第 5 阶段）

| # | 用例 | 期望 |
|---|---|---|
| 1 | 教师登录 | 菜单只有 工作台 / 我的档案 / 档案中心 / 基础配置 / 通知；**无任务中心、无统计分析、无表库词条**（Phase 25 收敛，见 [phase25-teacher-portal.md](phase25-teacher-portal.md) §1） |
| 2 | 教师直接访问 `/task-center` | 前端菜单不显，后端 403 |
| 3 | 教师访问 `/maintenance/mine` | 只见 `user_id = 本人` 的维护项 |
| 4 | 教研室管理员界面 | **无「发布任务」入口**；有 待落实学院任务 / 教师维护配置 / 教师维护进度 |
| 5 | 学院新建任务 → 下发教研室 | `department_task` 生成，幂等（重复下发不产生第二条） |
| 6 | 教研室配置 3 名教师 × 2 张表 | 生成 6 条 `maintenance_item`，3 名教师各收到 1 条通知 |
| 7 | 教师填表 → 提交 | 走现有审核；无审核授权 → 直通 `completed` + 档案 `archived` |
| 8 | 档案记录 | `archive.maintenance_item_id` 非空，来源判据正确 |
| 9 | 退回 | `reject_reason` 必填，维护项 `rejected`，教师可重提 |
| 10 | 通知 | 只有「新增维护项」一类；无提交/审核类通知 |

---

## 11. 暂缓（本轮明确不做）

```
档案按卷（archive_group / 卷-件模型）
档案中心按卷展示
正式档号重构 / 档案编号规则大改
维护项 → 完成率/统计联动（第 1 阶段不进入统计口径）
维护项审批加水审页 / 维护项改删审核
```

维护项与档案的 1:1 引用就位后，将来做按卷只需在 `maintenance_item.archive_id` 上聚合，**不必推倒重来**。

---

## 12. 决策点（✓ 用户 2026-10-03 全部拍板，已据以实施）

| # | 决定 | 最终口径 |
|---|---|---|
| **D1** | **撤** | TEACHER 移除 `task:submit` / `task:view` / `task:publish` / `task:manage`，只保留 `maintenance:self:view/edit/submit`。教师看不到任务中心、调不了任务提交接口，旧教师任务数据作 legacy 不再走新入口；遗留未完成任务由管理员处理，不恢复教师任务板块 |
| **D2** | **走手工通道** | `maintenance_item → archive → archive_form_instance.archive_id`；`archive.task_item_id = NULL`，**不写** `archive_annual_task_item`。不影响任务应提交数 / 完成率 / 任务审核统计 |
| **D3** | **接受双目录** | `archive_form` 管表格本体，`form_entry` 管维护词条与业务属性（`form_id` 真实 FK、`parent_entry_id` 自引用、`frequency_override`），表号/表名/字段定义不重复维护 |
| **D4** | **不计完成率与统计** | 维护项只做自身状态闭环 + 工作台/通知/配置进度；不接现有完成率、任务统计、考核统计、报表。维护项是长期档案责任，与年度/学期执行任务口径不同，混算会失真 |
| **D5** | **先并存，单向迁移，最终合流** | 新业务只写 `task_batch`；`archive_annual_task` 保留旧数据与只读兼容、不再新增活动数据、不做双写；下一轮旧数据清理后整体退役入口。开发环境可直接重置数据，不写兼容迁移脚本 |

**本轮必完成**：教师任务权限撤除 · 教师工作台保留 · 我的档案维护上线 · 教研室维护配置上线 · 学院到教研室二级任务上线 · 维护项走手工档案通道 · 审核机制不变 · 表库词条补齐业务属性
**本轮明确不做**：档案按卷重构 · 档案中心改版 · 正式档号重做 · 完成率接维护项 · 教师任务中心恢复 · 维护项双写旧任务表
