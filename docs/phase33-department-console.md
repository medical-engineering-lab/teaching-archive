# Phase 33 · 教研管理员端「项目配置 + 组织只读」（已实施，未部署）

> 需求方原文口径：本次**只改教研管理员（DEPARTMENT_ADMIN）端**，不影响学院管理员、超管、教师端。
> 不新增复杂模块，不重新设计整体架构，能复用现有 `maintenance/form_entry` API 就复用，不新建后端模型。

## 1. 边界：项目下发的主体是学院，项目配置的主体是教研室

```text
学院管理员 / 超管   → 项目中心 ▸ 「项目下发」（dispatch）   新建学院任务 → 下发教研室
教研管理员         → 项目中心 ▸ 「项目配置」（config）    配置教师要维护哪些档案表
教师               → 档案中心 ▸ 「我维护中的档案」
```

**互斥判定**（不要用 `!isCollege` 一把切）：

```ts
const isCollege   = !hasPermission('maintenance:self:view') && hasPermission('maintenance:batch:view')
const isDepartment = authStore.roles.includes('DEPARTMENT_ADMIN')
```

## 2. 项目中心（教研管理员端）

| 项 | 口径 |
|---|---|
| 页签 | 只保留 **我维护的档案项 / 项目配置 / 待我审核** |
| 「项目下发」 | 归学院/超管（`v-if="isCollege"`），教研管理员看不到 |
| 「发布记录」+ 发布任务向导 | `v-if="canPublish && !isDepartment"` —— 教研管理员**不出现** |
| 「年度任务管理」 | 代码里本就不存在（Phase 24 已并入维护配置），本轮不引入 |
| 「档案配置」标签 | 改名「**项目配置**」 |

> 项目配置的产物永远是**教师维护项**，不是传统任务项；不重新引入「年度任务」概念。

## 3. 项目配置 = 配「哪些表给哪些教师维护」

复用现有接口，**零新建后端模型**：

```text
listForms()              → 表格本体（表号 / 表名）
listFormEntries()        → 表库词条（编码 / 归属层级 / 维护方式），用于搜索与展示
fetchUsersPage()         → 本教研室教师
createAssignments()      → 逐表生成维护项（后端幂等，单表失败不影响其余）
```

规则（对齐 Phase 30 表库词条整改）：

1. **多选表格** —— 从单选 `selectedFormId` 改为 `selectedFormIds`；
2. **搜索** —— 按 表号 / 表名 / **词条编码** 三种关键词过滤（纯前端过滤当前页数据）；
3. **教师批量** —— 多选之外再给「全选本室教师」；
4. **表格数按实际数据** —— 头部显示 `可用表格 N 张`（`forms.length`），**禁止写死 82**；
5. 保存后教师档案中心第一页签即出现对应维护项（后端已有「词条停用 / 不可维护」强校验）。

失败策略：多表逐条生成，成功的汇总条数、失败的逐条提示（`已生成 X 条，Y 未生成：<原因>`）。

## 4. 组织信息（教研管理员端只读）

| 项 | 落地 |
|---|---|
| 组织架构编辑板块 | 教研管理员**不显示** —— `OrganizationView` 新 prop `readOnlyOrg` 隐藏「新增学院 / 新增教研室」按钮与表格操作列，头部显示「只读浏览（无组织架构编辑权限）」 |
| 层级浏览 | 学院下展开教研室；点学院名称看其下教研室，点教研室名称看该教研室人员（`navigateRow` 既有行为） |
| 组织搜索 | 统一搜索框命中组织（名称 / 编码）→ 组织树收敛到该分支 + 定位，切「组织信息」页签 |
| 人员搜索 | 命中人员（姓名 / 用户名 / 工号）→ 切「本教研室成员」页签，关键词透传给 `UsersView`（后端 `GET /users?keyword=` 过滤，已按数据范围裁剪） |
| 超管 / 学院管理员 | 组织管理功能原样不变（prop 默认 `false`） |

教研管理员**只能看自己职权范围内的学院和教研室**（`fetchDepartmentTree` + `restrictTree` 既有裁剪）。

## 5. 不碰清单

- 不影响学院管理员、超管、教师端现有功能；
- 不新增模块 / 不新增路由 / 不新建后端模型 / 不生成传统任务项；
- 不动通知铃铛与通知中心；
- 不动审核机制、档案落库、正式档号。

## 6. 改动文件

| 文件 | 改动 |
|---|---|
| `frontend/src/views/TaskCenterView.vue` | 加 `isDepartment`；页签「档案配置」→「项目配置」；`canPublish` 分支限非教研管理员 |
| `frontend/src/components/MaintenanceConfigPanel.vue` | 表格单选 → 多选；加搜索（表号/表名/词条编码）；「全选本室教师」「全选搜索结果」；多选逐表生成维护项；头部显示实际表格数 |
| `frontend/src/views/OrgPermissionView.vue` | 统一搜索框 + 组织树收敛过滤 + 教研管理员只读标识；`UsersView` 透传关键词 |
| `frontend/src/views/OrganizationView.vue` | 新 prop `readOnlyOrg`（隐藏组织架构编辑与操作列） |
| `frontend/src/views/UsersView.vue` | 新 prop `searchKeyword`（外部搜索 → 触发重载） |
| `docs/` | 本方案 + `rbac.md` §5.7、`maintenance-chain.md` §1、`README.md` Phase 32/33 计数 |

## 7. 验收对照

| # | 验收项 | 结果 |
|---|---|---|
| 1 | 项目中心显示「项目配置」，不显示「项目下发」 | ✅ `v-if` 互斥 |
| 2 | 不显示「年度任务管理」和旧「发布记录」 | ✅ 教研管理员端 `canPublish && !isDepartment` 为否 |
| 3 | 项目配置能搜索、多选表格，并选择下级教师维护 | ✅ 搜索 + 多选 + 单/批量选教师 |
| 4 | 组织信息不显示组织架构编辑 | ✅ `readOnlyOrg` 隐藏新增/编辑/操作列 |
| 5 | 学院节点可展开教研室 | ✅ 组织树 + 表格层级 |
| 6 | 点击学院名称能看到下级教研室 | ✅ `navigateRow` → org 页签 |
| 7 | 点击教研室名称能看到人员 | ✅ `navigateRow` → members 页签 |
| 8 | 组织名称 / 编码、人员姓名 / 用户名搜索可用 | ✅ 统一搜索框双路径 |
| 9 | vue-tsc / eslint / npm run build 全通过 | ✅ eslint 0 · vue-tsc 0 · vitest 61 passed · build 29.7s |

## 8. 部署提醒

- 本轮**无迁移**（40 表 / head 0030 不变），**零权限改动**（教研管理员早已有 `maintenance:configure` / `maintenance:assign`）；
- 纯前端改动 → `python scripts/make_deploy_package.py` 重打包静态镜像并 `--build`；
- backend 重建后 `docker restart tams-prod-nginx-1`；
- 与 Phase 30 / 31 / 32 一起部署时：先 `alembic upgrade head`（含 0030、0031），再跑 `init_db` 同步权限与配置。
