# Phase 27 —— 学院管理员端完整改造（实施记录）

> 来源：用户《学院管理员端完整改造方案》（18 章）。
> **本轮只改学院端**，与 Phase 26（教研室端）共享同一套维护链路，不碰审核机制 / 审核授权 / 档案落库 / 档案按卷 / 正式档号 / 既有 `archive_annual_task` 链路。
> **状态：开发中，未部署。**

## 0. 一句话概括

学院端从「逐人管教师」改成「**管项目 → 下发教研室 → 看进度**」：

```text
学院项目(task_batch)
  → 下发教研室(department_task)
    → 教研室配置教师维护项(maintenance_assignment)
      → 教师维护自己的档案(maintenance_item)
        → 现有审核机制(review_grant + submit_archive)
          → 现有档案中心(archive)
```

学院**默认只管理到教研室**，不直接逐个配置教师；
「直发个人」是**例外入口**，需独立权限 `maintenance:college_direct`，必须留痕、必须通知教研室。

## 1. 学院最终菜单（6 项主功能 + 通知）

```text
工作台 / 任务中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置   （+ 通知：无权限码，全员可见）
```

`MainLayout.vue` 的 `menuGroups` 实测裁剪结果（2026-10-02，按种子权限 + `roles` 白名单模拟）：

| 菜单 | 学院是否可见 | 原因 |
|---|:--:|---|
| 工作台 | ✓ | 无权限码 |
| 任务中心 | ✓ | `task:view` |
| 我的档案 | — | `roles` 限 `TEACHER`/`DEPARTMENT_ADMIN`；学院走任务中心「我维护的档案项」 |
| 档案中心 | ✓ | `archive:view` |
| 统计分析 | ✓ | `statistics:view` |
| 人员与组织 | ✓ | `department:view` |
| 表格库与配置 | ✓ | `form:view`（学院只保留 `form:view`，不要 `form_entry:view`） |
| 通知 | ✓ | 无权限码，全员可见 |
| 系统配置 | — | `system:config`（仅超管） |
| 日志审计 | — | 学院已撤 `log:view`（Phase 27） |

删除：学院任务（独立菜单）、维护管理（独立菜单）、表库词条、日志审计、年度任务管理（含年度任务预设 / 一键派发）、任务管理大盘。

> 菜单实现：`frontend/src/layouts/MainLayout.vue` 的 `menuGroups` 里删除 `学院任务` / `维护管理` / `表库词条` 三组。
> 「日志审计」组不写角色白名单、纯靠 `permission: 'log:view'` 裁剪 —— 学院撤 `log:view` 后菜单自动消失（后端强制，不靠前端拦）。

## 2. 工作台（学院版，轻量化）

只保留「学院项目概况」，不做全量教师清单 / 复杂统计：

| 区块 | 内容 | 数据源 |
|---|---|---|
| 顶部 4 卡 | 进行中项目 / 待落实教研室 / 待我审核 / 已完成项目 | `GET /maintenance/batches`（状态计数）+ `GET /maintenance/department-tasks`（pending 数）+ 待审核 |
| 可选 2 卡 | 学院维护完成率 / 教研室进度 | `GET /statistics/maintenance/college` |
| 快捷入口 | 进入任务中心 / 查看统计分析 / 查看档案中心 | 路由跳转 |
| 最近记录 | 最近下发项目 / 最近教研室进度 / 最近待审核记录 / 最近归档记录 | `batches` + `department-tasks` + review 列表 |

不展示：全量教师任务清单、复杂任务统计、年度任务定义、日志入口、表库词条。
（实现：`frontend/src/views/DashboardView.vue` 第三个分支 `isCollege`。）

## 3. 任务中心三板块

```text
任务中心
  ├─ 我维护的档案项   （学院管理员本人也要维护的档案，不是「我的任务项」）
  ├─ 项目下发         （= 原「学院任务」+「发布任务」+「年度任务管理」）
  └─ 待我审核         （沿用现有审核机制与审核授权，入口由 is_reviewer 决定）
```

### 3.1 我维护的档案项

`GET /maintenance/mine`（`maintenance:self:view`），列：表号 / 表名 / 学年学期 / 来源 / 截止 / 状态 / 操作
（在线填报 · 上传附件 · 保存草稿 · 提交 · 查看）。学院管理员与教师复用同一接口与同一提交链。

### 3.2 项目下发（学院主页面）

| 能力 | 端点 | 权限 |
|---|---|---|
| 新建学院项目 | `POST /maintenance/batches` | `maintenance:batch:publish` |
| 下发教研室 | `POST /maintenance/batches/{id}/publish` | 同上 |
| 项目列表 / 编辑 / 进度 | `GET|PATCH /maintenance/batches`，`GET .../progress` | `maintenance:batch:view` |
| 教研室承接列表 | `GET /maintenance/department-tasks` | `department_task:view` |
| 教研室进度看板 | `GET /maintenance/department-tasks/{id}/progress` | `maintenance:view_department` |

列表列：`项目名称 | 学年学期 | 目标教研室 | 应落实 | 已落实 | 状态 | 操作`。
**学院只能看到「已接收 / 配置中 / 已生成维护项 / 已完成 / 待接收」级别的教研室汇总；不默认进入教师列表、不逐个改教师维护项。**

学院项目示例（文档口径）：
`2026-2027 第一学期教学档案项目 / 2026-2027 / 第一学期 / 软件教研室+通信教研室 / 表格 18-1、18-2、37 / 截止 2027-01-31`

### 3.3 直发个人（例外入口，方案第五章）

入口：`项目下发 → 直发个人`。适用：学院直属人员 / 跨教研室专项 / 临时专项 / 教研室管理员缺失 / 特殊人员 / 超管或学院兜底。

必填约束（后端强校验）：
- 选择教师（`user_id`）
- 选择表格（`form_id`）
- **填写直发原因**（`reason`，落 `description`，可审计）
- 设置截止时间（`deadline`）
- 通知所属教研室（给该教师所在教研室的 DEPARTMENT_ADMIN 发通知）
- 记录来源 `source_type = 'COLLEGE_DIRECT'`

端点：`POST /maintenance/college-direct`，权限 `maintenance:college_direct`。
**直发不生成 `department_task`**（`maintenance_assignment.department_task_id` 允许为 NULL，见 §4）。

### 3.4 待我审核

沿用现有 `review_grant` 判定，学院只审自己权限范围内的内容，不改审核链、不改审核授权。

## 4. 数据模型（方案第十三章 → 本轮实现）

沿用 Phase 24 已建的 5 表，本轮补 2 处口径：

| 表 | 本轮改动 |
|---|---|
| `task_batch` | 状态口径对齐方案 §14：`draft/published/in_progress/partial/completed/cancelled`（旧值 `pending`→`published`、`closed`→`completed`） |
| `department_task` | 状态口径对齐方案 §14：`pending/accepted/in_progress/completed/cancelled` |
| `maintenance_assignment` | **新增 `source_type`**（`DEPARTMENT_CONFIG`/`COLLEGE_DIRECT`/`SYSTEM_FALLBACK`）+ **`source_reason`**（直发原因，落库可审计）；`department_task_id` **允许 NULL**（学院直发不挂教研室任务） |
| `maintenance_item` | **新增 `source_type`**（同上，直发链路可下钻统计） |
| `form_entry` | 不变（Phase 24 建） |

`maintenance_item` 状态沿用 Phase 24 CHECK（`pending/submitted/reviewing/rejected/completed/archived`）；
方案 §14 里的 `draft/pending_archive/approved/waived` **本轮不引入**（属状态机重构，需单独拍板，见 §8 遗留）。

迁移：`backend/migrations/versions/0030_college_portal.py`。

## 5. 统计承接（方案第七章）

任务中心不再承担统计大盘，统一进 `统计分析`：

| 指标 | 端点 | 权限（后端强制） |
|---|---|---|
| 学院项目进度 / 各教研室接收情况 / 各教研室维护配置数量 / 教师维护完成率 / 待审核 / 已归档 | `GET /statistics/maintenance/overview` | `maintenance:batch:view` 或 `maintenance:view_department` |
| 教师明细下钻（学院 → 教研室 → 教师） | `GET /statistics/maintenance/teachers?year=&college_id=&department_id=&keyword=&page=&page_size=` | 同上，按组织数据范围裁剪 |

默认看学院与教研室汇总，教师明细按数据范围下钻，**不再让任务中心承载统计大盘**。
前端 `StatisticsView.vue`：维护大盘 5 卡（维护项总数 / 待维护 / 待审核 / 已完成 / 已完成+已归档）+ 各教研室完成率柱图
+ 来源分布表（`itemSourceLabel`）+ 各教研室承接进度表（点击行下钻到教师明细）+ 教师明细表（关键字 + 分页）。

## 6. 权限（方案第十二章）

### 学院移除
`form_entry:view`（表库词条只留超管）、`log:view`、`log:export`（日志统一超管）。

### 学院新增（例外）
`maintenance:college_direct` —— 只用于「直发个人」。

### 学院保留（不变）
`department:view/update`、`user:view/create/update/delete/import/export/assign_role/reset_password`、
`archive:*`（view/create/update/delete/restore/purge/download/preview/print/review/archive/version:*）、
`maintenance:batch:view`、`maintenance:batch:publish`、`department_task:view`、
`maintenance:view_department`、`statistics:view/export`。

> 说明：方案 §12 未逐条列 `archive_category:*` / `role:view` / `task:*` / `form:view|fill`，
> 本轮**保守保留**（档案中心栏目管理、角色查看、审核动作都依赖它们），待用户后续明确是否回收。

权限码总数：**62 → 63**（新增 1 个例外码）。表结构 +1 列 ×2 表；迁移 0028 → 0030。

## 7. 边界（方案第六/十六章）

| 角色 | 负责 |
|---|---|
| 学院 | 创建学院项目 · 选表格 · 选目标教研室 · 设学院总截止 · **下发教研室** · 看教研室进度 · **直发个人（例外）** |
| 教研室 | 接收学院项目 · 选本教研室教师 · 配置教师维护表格（必填/份数/周期/教师级截止/免维护）· 生成教师维护项 |
| 教师 | 查看自己的维护项 · 在线填表 · 上传附件 · 保存草稿 · 提交审核 · 看归档结果 |

合并关系：`学院任务 → 项目下发`、`维护管理 → 项目下发中的教研室处理`、`我的任务项 → 我维护的档案项`、`我发布的任务 → 项目下发`、`任务管理统计 → 统计分析`。

## 8. 验收对照（方案第十八章）

1. 学院不再默认逐个配置教师 ✅（`department_task` 为管理单元，直发需例外权限）
2. 学院可以创建项目并选择教研室 ✅
3. 学院可以查看教研室进度 ✅
4. 学院保留「直发个人」例外入口 ✅
5. 学院任务中心只保留三个板块 ✅
6. 年度任务管理从学院端删除 ✅
7. 表库词条从学院端删除 ✅（同时撤 `form_entry:view`）
8. 日志审计从学院端删除 ✅（同时撤 `log:view/log:export`）
9. 任务管理统计进入统计分析 ✅
10. 人员与组织 / 表格库与配置 / 档案中心保留 ✅
11. 审核机制 / 审核授权 / 档案落库方式不变 ✅（一行未动）
12. 教研室只接收项目、配置教师，不发布学院任务 ✅（沿用 Phase 26）
13. 教师只维护自己的档案 ✅（沿用 Phase 25/26）
14. 学院直发个人必须记录来源、通知教研室、可审计 ✅（`source_type` + reason + 通知）

## 9. 遗留（待拍板 / 未做）

1. **维护项状态口径差异**：方案 §14 的 `draft/pending_archive/approved/waived` 未引入（现有 CHECK 为 `pending/submitted/reviewing/rejected/completed/archived`）。状态机重构需单独拍板。
2. **`SYSTEM_FALLBACK` 来源尚无写入方**（本次只写 `DEPARTMENT_CONFIG` / `COLLEGE_DIRECT`）。
3. **部署顺序**（上线时）：
   1. `alembic upgrade head`（0028 → 0030，含旧状态值数据迁移）
   2. `init_db` 同步 `sys_role_permission`（**否则线上学院仍见已删的日志审计 / 学院任务菜单，且拿不到 `maintenance:college_direct`**）
   3. 前端本地 build 后重打包静态镜像 → backend 重建 → `docker restart tams-prod-nginx-1`
