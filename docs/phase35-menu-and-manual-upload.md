# Phase 35：超管菜单收口 + 项目菜单扁平化 + 教师手动上传（2026-10-04）

本轮在第 34 轮（档案体系重构）之后做**菜单 IA 与教师手动上传链路**的收口。
原则不变：**只做代码和测试，不部署、不删表、不改 review_grant 审核机制、不把维护档案与项目档案拆成两套**。

---

## 1. 菜单唯一真源

`frontend/src/layouts/MainLayout.vue` 的 `MENU_MATRIX` 仍是菜单唯一真源（Phase 29 定案），
本轮只改矩阵数据，不改渲染逻辑。

### 1.1 超级管理员（收口后）

```text
档案中心
统计分析
基础配置
  ├─ 组织与人员   /org-permission?tab=members   department:view
  └─ 配置中心     /config-center               form:view
系统治理
  ├─ 系统参数     /system/configs              system:config
  └─ 日志审计     /logs                        log:view
```

变化：

| 变化项 | 处理 |
| --- | --- |
| 总览 `/dashboard` | **删除**（超管不再默认进入总览） |
| 基础配置 ▸ 表库目录 `/config-center?tab=forms` | **删除**（表格库保留在配置中心 Tab 内，超管仍可看到） |
| 基础配置 ▸ 表库词条 `/form-entries` | **删除**菜单项 + **删除**路由 + **删除** `FormEntriesView.vue` |
| 基础配置 ▸ 配置中心 | **新增**，指向 `/config-center` |
| 系统治理 ▸ 审核授权 / 角色权限 | **删除**菜单项，功能迁入配置中心 Tab（沿用 `review:grant:view` / `role:view` 的 `canGrants` / `canRoles` 可见性） |
| 系统治理 ▸ 系统参数 / 日志审计 | 保留 |

> 后端 `form_entry` 表、API、权限种子**一律不删**（约束：本轮只移除前台入口）。
> 菜单项删除后，这些能力只能在「配置中心 ▸ 表格库」及后端 API 侧存在，留待死代码阶段清理。

### 1.2 超管默认落地页

- 登录后（`/` → `/dashboard`）若账号**只有 SUPER_ADMIN 一个角色**，由路由守卫改写为 `/archives`。
- 直接敲 `/dashboard` 同样改写为 `/archives`。
- 账号**同时持有其他角色**（如 超管 + 教研室管理员）时**不误伤**，仍进 `/dashboard`。
- 实现点：`frontend/src/router/index.ts` 的 `beforeEach`，与既有 `to.meta.permission` 403 判定并列，
  位置放在权限判定之前。

### 1.3 学院 / 教研室：项目菜单扁平化

```text
学院管理员：   工作台 / 项目管理 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置
                 └─项目管理  /task-center  maintenance:project:view   （无 children）
教研室管理员： 工作台 / 项目中心 / 档案中心 / 统计分析 / 人员与组织 / 表格库与配置
                 └─项目中心  /task-center  maintenance:project:view   （无 children）
```

- 标题按角色区分（同一路由 `/task-center`，矩阵里两条 title 不同的叶子），
  `index` 与 `permission` 不变。
- **TaskCenterView 内部业务能力零改动**：学院仍见「项目下发 / 项目进度」，
  教研室仍见「我的项目 / 项目配置 / 维护进度」。

---

## 2. 教师手动上传

### 2.1 入口

- 菜单新增：**手动上传** → `/archives?manual=1`，权限码 `archive:create`（教师已持有）。
- 教师档案中心（`TeacherArchiveTabs`）顶部增加一个**主按钮「手动上传」**，
  通过 `emit('open-upload')` 通知父组件，`ArchivesView` 打开同一套上传弹窗
  （**不复制第二套上传逻辑**，不新增上传接口调用）。

### 2.2 上传弹窗提到根级

`ArchivesView.vue` 的「上传档案」`el-dialog` 从 `v-else`（全量档案中心）分支里**提到模板根级**，
教师与非教师共用：

```
<TeacherArchiveTabs v-if="isTeacher" @open-upload="openUpload" />
<template v-else>… 全量档案中心 …</template>
<el-dialog v-model="uploadVisible" title="上传档案">…</el-dialog>   ← 根级，两边都能开
```

配套：

- 监听 `route.query.manual`：`/archives?manual=1` 进入时 `openUpload()`，随后
  `router.replace({ path: '/archives' })` 清掉 query，避免刷新重复弹窗。
- 教师预填且不越权：`college_id = profile.collegeId`、`department_id = profile.departmentId`、
  `responsible_user_id = profile.id`，并用**只读展示替代下拉**（教师不能选择超出自己数据范围的组织与人员，
  后端 `can_edit` / 组织范围本来就强制，这里是前端兜底）。
- 教师可见提示：「手工上传将按审核授权提交审核；未配置审核人时不能提交。」
  > **2026-10-17 已被 DR-010 修订取代**：未配置审核人 = **直接归档（免审）**，不再拒绝提交。
- 提交失败直接显示后端 `err.message`，不再回落到笼统「上传失败」。

### 2.3 后端手工上传审核拦截（`archive_service.submit_archive`）

判定「手工上传」的方式（与既有口径一致）：

```python
archive.task_item_id is None and archive.maintenance_item_id is None
```

规则（**复用现有 review_grant / resolve_reviewers，不新建审核机制**）：

1. 只有 `archive.manual_require_review` 为 `true` 时才启用拦截（默认 `true`，走 `SYSTEM_CONFIGS` 种子，**不新增迁移**）。
2. 手工上传档案 + `reviewers` 为空 + 非超管 ⇒ **拒绝提交**，抛明确业务错误
   「未配置审核人，手工上传档案不能提交，请联系管理员配置审核授权」，**不允许免审直通归档**。
3. 超管（`principal.is_super`）在「数据迁移 / 纠错」场景下保留显式兜底：可提交并直接归档，
   但**必须写审计日志**（在 `SUBMIT` 审计 detail 里带 `manual_no_reviewer=true`）。
4. 任务档案 / 维护档案（有 `task_item_id` 或 `maintenance_item_id`）**不受影响**，仍走「无审核人即免审直通」。

配置种子：

```python
ConfigSeed(
    "archive.manual_require_review",
    True,
    ConfigValueType.BOOL,
    ConfigGroup.ARCHIVE,
    True,
    "手工上传（无任务项 / 无维护项）必须配置审核人；关闭后无审核人可免审直通归档",
),
```

`bootstrap_data` 里有一处 `assert len(SYSTEM_CONFIGS) == 22` 的断言，随种子新增同步改成 23。

---

## 3. 超管角色权限页契约（延续第 34 轮，本轮复核）

第 34 轮已修复，**本轮复核不重复造轮子**：

- 后端 `GET /roles/{role_id}/permissions` 返回 `ApiResponse[list[str]]`（`[item.code for item in items]`）。
- 前端 `listRolePermissions` 统一收敛成 `string[]`（`normalizePermissionCodes` 兜底 `PermissionRead[]` 与脏数据）。
- `RolesView` 的 `granted` / `draft` 只存 code；保存前「原本有权限、本次提交为空」走二次确认。
- `SUPER_ADMIN` 权限矩阵固定不可修改不变。
- 前端补测：`rolePermissions.spec.ts` + `RolesView.spec.ts`。
