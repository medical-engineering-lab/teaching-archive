# Phase 32 · 教师端「有通知、无通知中心」（已实施，未部署）

> 需求方原文口径：教师角色**可以获得通知，但不保留独立通知板块**，通知只在教师工作台显示。
> 删除教师工作台的「快捷入口」，教师档案中心第一个页签「待维护」改名为「我维护中的档案」。

## 1. 结论

一句话：**教师能收到通知，但通知没有菜单、没有页面、没有铃铛，只有工作台卡片。**

```text
表单通知仍在写 sys_notification（后端一律没动）
        ↓
工作台聚合 GET /dashboard/workbench 的 notifications（所有角色同一份）
        ↓
教师只看 DashboardView 的「我的通知」卡片
        ↓
不筛选 / 不分页 / 无「通知中心」入口 / 通知行无跳转目标故不点击跳转
```

## 2. 教师通知权限

| 项 | 口径 |
|---|---|
| 权限码 | 新增 `notification:view`（「查看我的通知」），**只写进 `_TEACHER_PERMISSIONS`** |
| 通知接口 | **不改**（`GET /notifications` 本就不挂权限依赖） |
| 通知数据 | **不改**（`sys_notification` 一行不动） |
| 通知权限机制 | **不改**（不新增校验、不新增端点） |
| 通知菜单 | **不新增**（`MENU_MATRIX.TEACHER` 仍是 3 项） |
| 通知页面 | **不新增**（`/notifications` 保留给其他角色） |
| 顶栏铃铛 | **不显示**（`MainLayout` 沿用 `v-if="!isTeacher"`） |
| 直访 `/notifications` | 路由守卫拦截 → 重定向 `/dashboard` |

> 该权限码目前只是**角色能力面声明**（配合前端渲染判定），后端通知接口不校验它；
> 它的作用是让「教师持有通知查看能力」这件事在权限矩阵里可见、可被测试锁定。

## 3. 教师工作台

改动点（仅教师端，学院 / 教研室 / 超管零影响）：

1. 删掉 Phase 29 第 2 轮加的 `teacherQuickLinks` 与教师版「快捷入口」卡片。
2. 原位置改为教师版「我的通知」卡片，复用非教师端同一套 `notice-list` 样式与工作台聚合数据：
   - 只列**最近通知**（复用 `data.notifications`）；
   - 头部带**未读数**；
   - 每条显示 标签 + 内容 + 时间，未读高亮；
   - 无「通知中心」按钮、无筛选、无分页。
3. 通知行没有跳转目标字段（`WorkbenchNotificationRow` 无 `link`/`url`），
   因此**不提供点击跳转**——有目标才跳，没有就不强行跳。

非教师端（管理台快捷入口 + 我的通知卡片）逻辑完全不变。

## 4. 教师档案中心

`TeacherArchiveTabs.vue` 第一页签：

| 项 | Phase 32 前 | Phase 32 后 |
|---|---|---|
| 可见名称 | 待维护 | **我维护中的档案** |
| 内部 `name` | `pending` | `pending`（**不动**） |
| 接口 | `listMyMaintenanceItems` | 不变 |
| 筛选/分桶逻辑 | `pending/draft/rejected` → 第一桶 | 不变 |
| 提交/归档/审核逻辑 | — | **一律不改** |
| 空状态文案 | 暂无待维护的档案 | **暂无维护中的档案** |

## 5. 路由守卫

```ts
// beforeEach
if (to.path === '/notifications' && auth.roles.includes('TEACHER')) {
  return { path: '/dashboard' }
}
```

放在「权限码 403」判定之前；其他角色穿透，通知中心原样可用。

## 6. 不碰清单

- 不新增菜单 / 不新增路由 / 不新增通知中心 / 不新增复杂配置；
- 不动其他角色的通知铃铛与通知页面；
- 不删除旧代码之外无关内容；
- 不动审核机制、档案落库、正式档号、`archive_annual_task` 既有链路。

## 7. 验收对照

| # | 验收项 | 结果 |
|---|---|---|
| 1 | 教师侧边栏没有「通知」独立板块 | ✅ `MENU_MATRIX.TEACHER` 仅 3 项 |
| 2 | 工作台没有「快捷入口」 | ✅ 教师分支已删，非教师分支保留 |
| 3 | 工作台能看到「我的通知」 | ✅ 原快捷入口位置 Show 未读数 + 最近通知 |
| 4 | 档案中心第一个页签 = 「我维护中的档案」 | ✅ 空状态同步改 |
| 5 | 学院管理员 / 教研室管理员 / 超管通知铃铛与通知中心保持原样 | ✅ 仅教师分支变更 |
| 6 | vue-tsc / eslint / npm run build 全通过 | ✅ eslint 0 · vue-tsc 0 · vitest 61 passed · build 29.7s |

## 8. 部署提醒

- 本轮**无迁移**（40 表 / head 0030 不变），但新增了权限码 → **必须跑 `init_db`**
  把 `notification:view` 写入 `sys_role_permission`，否则教师刷新后仍拿不到该码。
- 前端为静态镜像：`python scripts/make_deploy_package.py` 重打包并 `--build`；
- backend 重建后 `docker restart tams-prod-nginx-1`。
- Phase 30 / 31 的迁移（0030、0031）也尚未上线，一起部署时按 `alembic upgrade head` 一次升到 head。
