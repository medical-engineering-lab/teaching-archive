# Phase 70：教师端 IA 精简 + 顶栏角色标签 + 归档协作可见性

> 落档日期：2026-10-06
> 上游：Phase 65（教师权限重构）、Phase 66/67（档案详情 IA）、Phase 68（维护档案去锁定）
> 需求来源：`整改建议.docx`（教师端整改建议，含 4 张截图）
> 状态：**已落档 + 已实现 + 已过门禁 + 已部署**

## 0. 一句话定稿

> 教师端菜单**删除「基础信息」页**（组织信息在个人中心、可用表格在填报流程里按需预览），
> 顶栏在用户名旁**加角色标签**（表明当前账号是什么权限的用户 —— 是「显示」不是「入口」），
> 归档可见性补上**项目档案协作人（`archive_member`）**这一身份条款，
> 并把年度记录弹窗里断掉的「管理附件 / 查看历史记录」接回唯一一份档案详情抽屉。

---

## 1. 需求 → 结论 → 实现（差异表）

| # | `整改建议.docx` 原文 | 本方案结论 | 落地位置 |
|---|---|---|---|
| 1 | 教师权限界面改造 | 教师菜单只留 **工作台 / 档案中心** | `frontend/src/layouts/menuMatrix.ts` |
| 2 | 基础信息界面改造 + 去除这个界面及其死代码 | **整页删除**：菜单项、路由 `/basic-info`、`TeacherBasicInfoView.vue` | `menuMatrix.ts`、`router/index.ts`（视图文件已删） |
| 3 | 个人中心 | 保持原样（用户名/姓名/学院/教研室/角色/数据范围 + 改密） | `views/ProfileView.vue`（**未改**） |
| 4 | 左上新加权限的显示 ——「不是入口，就是表明是什么权限的用户」 | 顶栏用户名旁加**角色标签**（超管 / 学院 / 教研 / 教师），多角色逐个显示；**不新增按钮、不新增菜单** | `layouts/MainLayout.vue` + 复用 `components/RoleTag.vue` |
| 5 | 已归档项目：不只能看自己负责的，自己协作的也能看 | 可见性补 `member` 子句：`archive_member.user_id = 本人` | `repositories/archive_repository.py`、`services/archive_service.py` |
| 6 | 我维护的档案也能看 | 既有权口径不变（`maintenance/mine`，`user_id = 本人`）；本轮补齐协作人**归档档案的可见性**后自然覆盖 | 同上 |

### 1.1 「权限显示」的口径修正（重要）

第一版理解成「个人中心里列一张权限清单」，与需求核对后**改回**：

- 需求是**显示当前账号是什么权限的用户**，不是一个能点进去的入口（不是菜单、不是按钮、不是权限清单页）；
- 因此实现为**顶栏用户名旁的角色标签**：

```text
[🔔4]  张老师  [教师]        个人中心   退出
[🔔 ] 李主任  [教研][教师]   个人中心   退出   ← 多角色逐个显示
```

- 无角色账号不渲染标签（路由守卫已把无角色账号挡在 `/403` / `/profile`）。
- 复用既有 `RoleTag.vue` 的配色（超管=红 / 学院=蓝 / 教研=绿 / 教师=橙），不再造第二套映射。
- 一并**回滚**了第一版为「个人中心权限清单」加的后端放行（`GET /users/{id}/effective-permissions`
  恢复为仅 `user:view`）—— 没有消费方就不放宽权限面。

---

## 2. 教师端 IA 变更

```text
改造前：工作台 / 档案中心（我维护中的档案 · 已提交 · 已归档）/ 基础信息
改造后：工作台 / 档案中心（我维护中的档案 · 已提交 · 已归档）
```

- 「基础信息」原本是「所属组织（只读）+ 可用表格（只读）」的合并页。
  - 所属组织信息：个人中心已覆盖（学院 / 教研室 / 角色 / 数据范围）。
  - 可用表格：教师填报时按需预览，**不需要常驻页面**。
- 死代码一并清理：`TeacherBasicInfoView.vue` 该页独占，删除后无残留引用；
  `menuMatrix.spec.ts` 增加断言锁死「教师菜单只剩 工作台 / 档案中心」。

## 3. 顶栏角色标签

- `MainLayout.vue` 新增 `displayRoles`：按 `MENU_ROLE_ORDER`（超管 → 学院 → 教研 → 教师）
  过滤 `authStore.roles`，逐个渲染 `<RoleTag :role="..." />`。
- 位置：顶栏 `.layout-user`（铃铛 → 用户名 → **角色标签** → 个人中心 → 退出）。
- 纯展示：不带点击事件、不查接口、不依赖新的权限码。

## 4. 归档可见性：补「协作人」身份条款

### 4.1 问题

`archive_service.can_view` / `visibility_clauses` 原口径是：

```text
组织范围（学院 / 教研室 / 数据扩充例外）
∪ 本人上传 ∪ 本人负责 ∪ 有效授权 ∪ 关联任务项负责人
```

**没有 `archive_member`**。项目档案的协作人（`CONTRIBUTOR`）既不是上传人也不是档案负责人
（负责人是 `OWNER`），一旦不在组织范围（教师 `data_scope=SELF`），
列表查不到、详情 / 预览 / 下载拿 403 —— 即需求 5 的缺口。

### 4.2 修法（一处真源，两条路径同步）

| 路径 | 改动 |
|---|---|
| **列表 / 统计 SQL** | `CLAUSE_KINDS` 新增 `member`；`visibility_condition` 翻译为 `exists(archive_member where archive_id=archive.id and user_id=?)` |
| **单条判定（纯函数）** | `visibility_clauses` own 条款加 `VisibilityClause("member", user_id)`；`ArchiveAccessContext` 加 `member_user_ids`；`can_view` 加 `本人 ∈ member_user_ids` |
| **上下文装配** | `_contexts_for` 一次性查这批档案的 `archive_member.user_id`，装配进上下文（避免 N+1） |

- 语义：**负责人 / 协作人都算成员**（`archive_member` 里 `OWNER` + `CONTRIBUTOR` 都建行）。
- 影响面：`statistics_service` 复用 `visibility_clauses`，统计口径自动与列表一致。
- 只读扩展：放宽 `can_view`（能看）与 `can_download`（能下 —— 否则「已归档」页签
  「下载」按钮对协作人恒 403，自相矛盾），**不放宽 `can_edit`**（编辑仍按负责人 / 授权 / 管理范围）。

### 4.3 与「我维护的档案」的关系

「我维护中的档案 / 已提交 / 已归档」由 `GET /maintenance/mine`（`user_id = 本人`）驱动，
本身就是本人维护项（含项目协作人）。本轮补齐 §4 的归档档案可见性后，
协作人点「预览 / 详情 / 下载」不再 403。

## 5. 年度记录弹窗：接回「管理附件 / 查看历史记录」

- **Bug**：`ArchiveEntryContent` 会 `emit('go-attachments')` / `emit('go-history')`，
  但列表页弹窗外壳 `ArchiveEntryPanel` 只监听了 `edit-content` —— 两个按钮点了没反应。
- **修法**（不复制第二套 UI）：
  1. `ArchiveEntryPanel` 把 `go-attachments` / `go-history` 转成 `open-attachments` / `open-history` 上抛；
  2. `TeacherArchiveTabs` 关弹窗并上抛 `open-archive-tab(archiveId, tab)`；
  3. `ArchivesView` 复用**唯一一份** `ArchiveDetailDrawer`，落到对应页签；
  4. `ArchiveDetailDrawer` 新增可选 `initialTab`（不属于该档案类型时退化为默认页签）。
- 顺带删除 `TeacherArchiveTabs` 里 Phase 65 之后就成了**死代码**的 `canManageEntries`（含失效的 `:can-manage` 绑定）。

## 6. 验收清单

- [ ] 教师左侧菜单：**工作台 / 档案中心**，无「基础信息」；直敲 `/basic-info` → 前端 404 页
- [ ] 顶栏用户名旁出现**角色标签**（教师账号显示「教师」；超管账号显示「超管」）
- [ ] 项目档案协作人：档案中心「已归档」行「预览 / 详情 / 下载」不再 403；非协作人仍 403
- [ ] 列表「年度记录」弹窗 →「管理附件」跳到详情「附件」页签；「查看历史记录」跳到「历史记录」页签
- [ ] 维护档案「我维护中的档案」默认落到「年度内容」页签（Phase 65 `ensure` 口径不变）

## 6.1 线上验收（2026-10-06，`http://112.124.62.53/`）

| 检查 | 结果 |
|---|---|
| 前端产物 | `index-C5nf8Ohi.js`，主包 **无** `basic-info` 字符串 |
| 教师菜单源码 | `TEACHER` 只剩 `工作台 / 档案中心` |
| 协作项目档案 211（本人非负责人 / 非上传人）`GET /archives/211` | **200** |
| 协作项目档案 211 `GET /archives/211/download` | **200**（本人负责的 202 同为 200） |
| 教师 `GET /archives` 列表 | **200**，7 条（4 条项目档案） |
| 非协作档案 | 仍 403（`can_view` 未放空） |
| `alembic current` | `0053_project_field_config (head)`（本轮无迁移） |
| `init_db` | `permissions_created=0`（无新权限码） |

## 7. 未做 / 风险提示

1. **未改权限码目录**：本轮只加可见性子句 + 前端标签，`sys_permission` 目录仍 68 项，`init_db` 无需新增权限。
2. **协作可见性依赖 `archive_member` 有行**：项目档案建档时须为 `OWNER` + `CONTRIBUTOR` 都写成员行（Phase 34 起即如此）。
   存量档案若只有负责人、没有成员行，需按 Phase 34 回填口径补齐（本次未新增脚本）。
3. **角色标签位置**：按需求落在**顶栏用户名旁**；若后续想挪到左侧 logo 区，是一处模板改动。

## 8. 门禁实测（2026-10-06）

| 门禁 | 结果 |
|---|---|
| 前端 `vue-tsc --noEmit` | ✅ |
| 前端 `eslint .` | ✅ |
| 前端 `vitest run` | ✅ 49 文件 / 324 用例（含 menuMatrix + MainLayout 角色标签断言） |
| 前端 `vite build` | ✅ |
| 后端 `ruff check app tests` | ✅ |
| 后端 `mypy`（改动文件） | 13 条基线、**零新增** |
| 后端 `pytest tests/test_phase70_*` | ✅ 5 passed |
| 后端 `pytest -q` 全量 | 847 passed / **9 failed** / 10 skipped —— 9 条全部是 `WinError 1225` 连不上 PostgreSQL 的同款环境红，名单与基线逐条一致 |
