# Phase 23 阶段五 · 信息架构重构与模块合并（设计 + 实施）

**版本** v1 ｜ **日期** 2026-09-30 ｜ **依据** `TAMS-整改方案.md` 第 7 章 ｜ **状态** 已交付（部分依赖阶段六）

> 铁律：新表/权限/端点/路由先改本文件再改代码。用户指令：**先开发，别着急部署**。

---

## 0. 范围与依赖

第 7 章要求：菜单重组 + 「组织与权限」合并 + 「配置中心」+ 通知收敛顶栏 + 废弃「年度任务」页。

**关键依赖**：「年度任务」页的能力要拆入 **任务中心（阶段六）**，因此**下线该页必须等阶段六就绪**。
本阶段先交付不依赖阶段六的部分，并记录偏离。

| 项 | 本阶段 | 说明 |
|---|---|---|
| 菜单按新结构分组 | ✅ 已交付 | 分组恒定、可见性由权限码决定 |
| 「组织与权限」合并（四子页 + 左侧组织树） | ✅ 已交付 | `/org-permission` |
| 「配置中心」（栏目管理 / 表格库 / 学年与周期） | ✅ 已交付 | `/config-center` |
| 通知收敛顶栏铃铛（去掉独立菜单） | ✅ 已交付 | 顶栏 `NotificationBell` 已在位，仅摘菜单 |
| 旧「年度任务」页下线 | ⏸ **已于阶段六 6.3 完成（/task-center 上线，/tasks 重定向）** | 任务中心接手后方可下线，避免功能真空 |

---

## 1. 菜单结构（7.1）

采用 2.1 目标结构，**分组恒定**；`el-sub-menu` 分组，可见性由 `meta.permission` / 权限码决定。

```
工作台
任务中心    ├ 学年任务管理（阶段六前暂指向既有 /tasks）
档案中心    ├ 档案检索
统计分析
组织与权限  ├ 组织管理 / 人员管理 / 角色权限 / 审核授权
配置中心    ├ 栏目管理 / 表格库 / 学年与周期
系统管理    ├ 系统配置 / 日志审计
```

- 菜单定义在 `layouts/MainLayout.vue::menuGroups`（`flat` 单入口分组直接渲染菜单项）。
- 「通知中心」菜单项**移除**，仅保留顶栏 `NotificationBell` 下拉（`/notifications` 路由保留供铃铛跳转）。

## 2. 「组织与权限」（7.2）

`views/OrgPermissionView.vue`：左侧**共用组织树**（`GET /departments/tree`）+ 右侧 `el-tabs` 四子页。

- 组织树选中学院/教研室 → 作为筛选传入**人员管理**（`UsersView` 新增可选 props `collegeId`/`departmentId`，并 `watch` 重载）；
- 四个子页直接复用既有组件（`OrganizationView` / `UsersView` / `RolesView` / `ReviewGrantsView`），**组件不重写**；
- 页签可见性由权限码决定（`department:view` / `user:view` / `role:view` / `review:grant:view`），URL 保留 `?tab=` 便于直达。

**已知偏离**：组织树目前**只驱动人员管理**筛选；「组织管理」子页自带树、角色权限/审核授权暂不受树筛选（渐进增强，不阻塞验收 2）。

## 3. 「配置中心」（7.3）

`views/ConfigCenterView.vue`：`el-tabs` 三子页。

- **栏目管理**：复用 `CategoriesView`（9 大主题增删改/排序/启停）；
- **表格库**：`GET /archive-forms`（85 张纵表目录，独立于栏目、多对多归属主题的**展现层**；解绑本体属阶段六）——`form:view` 可见；
- **学年与周期**：复用 `AcademicYearsView`——仅超管/学院管理员可见。

> D3（「档案栏目」格格不入）由此化解：栏目是 85 张表的**配置面**，归入配置中心。

## 4. 路由（`router/index.ts`）

新增 `/org-permission`、`/config-center`；旧路径**重定向**以保持兼容：
`/organization → /org-permission?tab=organization`、`/users → ?tab=users`、`/roles → ?tab=roles`、
`/review-grants → ?tab=grants`、`/categories → /config-center?tab=categories`、`/academic-years → ?tab=years`。

## 5. 验收（7.5）

| # | 用例 | 状态 |
|---|---|---|
| 1 | 菜单按新结构上线，各角色可见项正确 | ✅（分组 + 权限过滤） |
| 2 | 「组织与权限」四个子页可切换 | ✅ |
| 3 | 配置中心可维护 9 个主题与 85 张表 | ✅（栏目管理 + 表格库） |
| 4 | 通知只剩顶栏铃铛入口 | ✅ |
| 5 | 旧「年度任务」页下线且无残留入口 | ⏸ 已于阶段六 6.3 完成（/task-center 上线，/tasks 重定向）（任务中心接手） |

## 6. 门禁

前端 `vue-tsc` / `eslint` / `vitest`(58) / `vite build` 全绿；后端未改动。
