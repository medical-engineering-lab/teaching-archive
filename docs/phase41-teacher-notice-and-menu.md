# Phase 41：教师通知闭环 + 删除「手动上传」菜单（本轮已做部分）

> 需求来源：`C:\Users\27560\Desktop\整改建议.docx`（6 句）：
> 「先修改再提交审核」「手动档案这个板块删掉」「教研管理员和学院管理员新加维护档案配置板块…」
> 「教师」「全部已读，还是没读」「教师界面还是给」「这个入口」。
> 本轮按提示词 5 件事推进，**实际完成【二】【三】**，其余见文末「未完成」。

---

## 【二】删除教师左侧「手动上传」菜单（✅）

- `layouts/menuMatrix.ts`：删除教师矩阵里的 `{ title: '手动上传', index: '/archives?manual=1' }`；
- **保留**档案中心右上角的「手动上传」按钮（`TeacherArchiveTabs` emit → `ArchivesView` 根级上传弹窗）；
- `/archives?manual=1` 深链仍可内部复用（路由/弹窗逻辑一行未改），只是不再作为菜单入口；
- 其它角色菜单不受影响。
- 测试：`menuMatrix.spec.ts` 改为「教师左侧没有手动上传菜单项」「菜单索引里不出现 `/archives?manual=1`，但 `/archives` 仍在」。

## 【三】教师通知入口 + 「全部已读」真修复（✅）

### 1. 「全部已读，还是没读」的真因

后端 `POST /notifications/read-all` → `notification_service.mark_all_read` 实现是**正确的**
（真的写了 `is_read=True`）。问题在前端**跨组件状态不同步**：

- 铃铛（`NotificationBell`）自己持有 `unread` / `items`；
- 工作台「我的通知」卡片（`DashboardView`）的未读数是从 `GET /dashboard/workbench` 聚合里
  **computed** 出来的，铃铛改了已读它完全不知道 → 必须刷新页面才归零。

### 2. 修法

1. 新增 `utils/notificationBus.ts`：`window` 自定义事件轻量总线
   （刻意不引入 Pinia —— 通知数据是按需拉取，事件同步比全局状态更简单且无陈旧副本）；
2. `NotificationBell.onReadAll()`：**先调后端接口** → 本地 `items` 全部置已读 → `unread=0` →
   广播事件 → 再 `refresh()` 兜底（角标立即归零，不依赖刷新）；
   `onRead()`（单条）同样广播；
3. `DashboardView`：`onNotificationsChanged(() => void load())` —— 铃铛一改，工作台卡片立刻重拉；
4. 通知中心页（非教师）是**跳转即重新挂载**，天然拿到最新数据，无需额外同步。

### 3. 教师「查看全部」不再 403 / 不再被弹回

- `NotificationBell` 的「查看全部」**对所有角色显示**；
- 点击时：非教师 → 跳 `/notifications`；**教师 → 打开组件内的通知抽屉**
  （`el-drawer`：最近通知列表 + 全部已读），**不跳受保护路由、不新增菜单、不新增页面**；
- 教师端仍然没有通知菜单、没有通知中心页面。

## 未完成（需单独一轮）

| # | 事项 | 说明 |
|---|---|---|
| 一 | 归档档案「先修改再提交审核」 | 现在 `request_amend` 仍是一键进入 `submitted`；要改成「创建可编辑修改副本 → 编辑/传附件 → 再点提交才进 `ARCHIVE_AMEND` 审核」，涉及 `archive_service` 状态机与详情抽屉交互 |
| 四 | 学院/教研室「维护档案配置」（不依赖项目） | 新页签 + 复用 `maintenance_assignment` / `maintenance_item`（**不用 `archive_member`**）+ 组织范围后端强校验 + 幂等 + 通知维护人 |
| 五 | 选表统一「先主题后表格」 | 与 Phase 39 遗留的同一件事（含表格库按主题分组展示），五处 UI 一起改更省 |

三项已确认**复用**既有 `archive:amend` / `ARCHIVE_AMEND` / `review_grant` / 维护链路，不重做审核体系。

## 【四】「维护档案配置」——后端「无任务直配」通道（✅ 本轮已实施）

> 后端已打通，前端面板待下一轮。

### 已改动

| 文件 | 改动 |
|---|---|
| `backend/app/schemas/maintenance.py` | `MaintenanceAssignmentCreate.department_task_id` 改**可选**；新增 `target_department_id`（学院端指定目标教研室） |
| `backend/app/repositories/maintenance_repository.py` | `assignment_exists()` 的 `department_task_id` 改 `int \| None`；为空时按 `department_task_id IS NULL` + 人 + 表判重（**幂等**，与既有「学院直发」链路口径一致） |
| `backend/app/services/maintenance_chain_service.py` | `create_assignments()` 分支：传任务走**原链路**；不传则走「**无任务直配**」——目标教研室取 `target_department_id`／本人 `department_id`，校验必须是 `ROOM`，并**后端强制只能向下配置**（学院→本院教研室、教研室→本室，禁同级/上级）；`maintenance_item` 的 `college_id/department_id` 改用解析出的目标组织 |

- **向后兼容**：带 `department_task_id` 的老调用行为完全不变；
- 未新增/删除任何表、未改审核机制；通知沿用既有「新增维护项」逻辑。

### 前端已实施（同轮）

| 文件 | 改动 |
|---|---|
| `frontend/src/api/maintenance.ts` | 重新启用 `createMaintenanceAssignments()`（`POST /maintenance/assignments`，`department_task_id` 可不传） |
| `frontend/src/components/MaintenanceConfigPanel.vue` | **新增**：学院/教研室共用面板 —— 目标教研室（学院选本院 / 教研室固定本室）→ 教师（`UserSelect` 逐个添加）→ **先选主题** → **表格多选**（`S1-1 表名`，未选主题禁用）→ 学年/学期/份数/必填/截止 → 保存（逐表提交，后端幂等） |
| `frontend/src/views/TaskCenterView.vue` | 学院与教研室各挂一个页签（`v-if` 按角色，**教师端不出现**） |

面板内已写明：教师端只在档案中心看到维护项、不出现配置入口；组织范围由后端再次校验。

---

## 附：「维护档案配置」实施前审查（2026-10-04，背景留档）

结论：**不能只做前端页签**——现有维护链路强依赖「学院任务」，与本需求「不依赖项目」冲突。

### 阻塞点

| 位置 | 现状 | 冲突 |
|---|---|---|
| `schemas/maintenance.py` `MaintenanceAssignmentCreate` | `department_task_id` **必填**、`form_id` **单值** | 需求要「不依赖项目」+「多选表格」 |
| `services/maintenance_chain_service.create_assignments` | 先 `dept_task_get(department_task_id)` → 不存在即 404；`task.status == 'pending'` 拒绝；再校验 `principal.department_id == task.department_id` | 没有学院任务就配不了 |
| 幂等键 | `uq_maintenance_assignment(department_task_id, user_id, form_id)` | 无任务时该键无值可用，需要新的幂等口径 |
| 学院侧 | `_COLLEGE_ADMIN_PERMISSIONS` **无** `maintenance:configure`（只有 `maintenance:override` / `college_direct`） | 学院要配「本院教研室/教师」须补权限或复用 override |

### 需要的后端改动（建议单独一轮）

1. `MaintenanceAssignmentCreate`：`department_task_id` 改**可选**；新增 `target_department_id`（学院配教研室时用）；
   `form_ids: list[int]` 支持多选（或前端对每张表各发一次请求，保持后端单表语义）。
2. `create_assignments`：无 `department_task_id` 时走**「无任务直配」通道** ——
   目标教研室取 `target_department_id`（学院）/ `principal.department_id`（教研室），
   并**后端强制**「只能向下配置」（学院→本院教研室，教研室→本室教师，禁同级/上级）。
3. 幂等：无任务时用 `uq_maintenance_item_assignment(assignment_id)` 已有口径 + `assignment_exists` 增加
   「按 (year, term, user_id, form_id, source_type) 判重」分支，保证重复保存不重复生成。
4. 通知：复用 `create_assignments` 里已有的「新增维护项」通知（无需新增机制）。
5. 前端：新建 `MaintenanceConfigPanel.vue`（学院/教研室共用，选下级对象 → **主题 → 表格（多选）**
   → 学年/学期/必填/份数/截止 → 保存），直接复用 `FormTopicPicker.vue`；
   挂到 `TaskCenterView` 的学院与教研室页签（学院 `dispatch` 后、教研室 `config` 后）；
   教师端不出现入口（页签按角色 `v-if`）。

> 关键约束（需求已列）：`maintenance_assignment` / `maintenance_item` 复用，**不使用 `archive_member`**；
> 权限**后端校验**，不只前端隐藏。

## 门禁（本轮）

纯前端改动，无后端变更：vue-tsc **0** / eslint **0** / vitest **18 files · 98 tests 全绿** / build **15.16s**。
