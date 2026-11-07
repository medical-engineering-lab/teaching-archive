# Phase 40：超管端「组织与人员」页签 + 超管菜单扁平化

> 需求来源：`C:\Users\27560\Desktop\整改.docx`
> 「超管界面不用什么本教研室成员，还有超管界面的组织放在人员前」。
> 本轮只改这两点，不扩展功能、不部署。

---

## 一、超管端页签文案与顺序（`frontend/src/views/OrgPermissionView.vue`）

| 角色 | 页签（顺序） | 默认页签 |
|---|---|---|
| SUPER_ADMIN | **组织 / 人员** | **组织** |
| 教研室管理员 / 教师 / 其它 | 本教研室成员 / 组织信息（不变） | 本教研室成员 |

- 新增 `isSuperAdmin`（`authStore.roles.includes('SUPER_ADMIN')`），只在超管时切换文案与顺序；
- 默认页签 `DEFAULT_TAB = isSuperAdmin ? 'org' : 'members'`，**URL 参数兼容保留**：
  `tab=org` / `tab=members` 照旧生效（超管访问 `tab=members` 时显示「人员」，但页签顺序仍是组织在前）；
- 左侧组织树保持不动；搜索命中人员的跳转仍切到 `members`（超管下即「人员」页签）。

## 二、超管菜单扁平化（`frontend/src/layouts/menuMatrix.ts`）

超管菜单从「2 个一级 + 2 个父菜单（各带 children）」改为**六个全部一级、无 children**：

```text
档案中心   → /archives
统计分析   → /statistics
组织与人员 → /org-permission?tab=members
配置中心   → /config-center
系统参数   → /system/configs
日志审计   → /logs
```

- 删除「基础配置」「系统治理」两个父菜单与全部 `superadmin children` 层级；
- 路由与权限码不变；**配置中心内部 Tab 不变**（表格库 / 学年 / 角色权限 / 审核授权仍在其中）；
- 学院 / 教研室 / 教师菜单不受影响（矩阵按角色独立）。

## 三、测试

`frontend/src/layouts/menuMatrix.spec.ts`：

- 超管一级菜单 = 六项（标题与 `index` 双断言）；
- **超管每一项都没有 `children`**，且不含「基础配置」「系统治理」；
- 原有「没有总览」「审核授权/角色权限不再是菜单项」「教师/学院/教研室菜单」断言继续生效。

## 四、不做 / 未影响

左侧组织树不动；其它角色页签文案与默认页签不动；未改任何路由与权限；
未部署；未动后端（本轮零后端改动，因此只跑前端门禁）。
