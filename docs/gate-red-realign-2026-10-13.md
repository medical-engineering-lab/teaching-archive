# 门禁存量红对齐（2026-10-13 · P0 前置）

> **本文件不是新 Phase**：Phase 108（材料清单平表化）与 Phase 109（分桶修复）改过两个组件后
> **前端门禁没跑**，留下 12 条红；本批把它们清干净，**只让 spec 追上实现**（不改实现让它变绿）。
> 清完才允许动 Phase 110（材料状态单写者）的代码 —— 带着红测做重构，新引入的失败会被这 12 条盖住。
>
> 索引：`README.md` §三。正文级推翻登记散在各文档**正文旁**的 ⚠️ 行（见 §5）。

---

## 1 门禁取数（前端全量 vitest）

| | Test Files | Tests | 通过 | 失败 |
|---|---|---|---|---|
| 改前（`ec22a0d`） | 77 passed / 77 | 669 | 657 | **12** |
| 改后（本批） | **78 passed / 78** | **674** | **674** | **0** |

`vue-tsc --noEmit`：**0 error**；`eslint .`：**0 error**（8 warning，全部为既有的「已定义未使用」绑定，含本批就地标注的 `onView` / `onMyAttachments`）。

---

## 2 12 条逐条定性（「红在哪一步」）

分类尺子：**行在不在 / 按钮(handler)在不在 / 有没有「A → B」的记录**。

| # | spec · 用例 | 红在哪一步 | 类 | 处置 |
|---|---|---|---|---|
| 1 | `phase101` §A 配置页 live=1 | 源码找 `v-if="row.can_void_archive"` / `@click="onVoidArchive(row)"` / `voidMaintenanceArchive` → 0 | **(a)** | spec 改向：断言配置页**不再有**作废 |
| 2 | `phase101` §A 配置页 live>1 | 源码找 `v-else-if="!isTerminalRow(row)"` → 0（现有的是 `v-if`）；`row.void_blocked_reason` → 0 | **(a)** | spec 改向：断言 `v-if` + `cancel_blocked_reason` + `@click.stop` |
| 3 | `phase101` §A 我维护的档案 | 源码找 `v-if="canOperateAssignment(row) && row.can_void_archive"` → 0 | **(c) → 找回** | 作废补进**档案详情抽屉** |
| 4 | `phase105` §三 申请修改 | mount 后**找不到**「申请修改」按钮 | **(a)** | spec 改向：断言按钮**不渲染** |
| 5 | `phase105` §七.6 档案级历史 | 源码找「旧档案级历史（只读，不参与新流程）」→ 0 | **(a)** | spec 改向：断言现有**回退 / 删除** |
| 6 | `phase87` §2.2 操作列 | 源码找 `>材料 / 提交记录</el-button>` 与 `@click="onView(row)">查看</el-button>` → 0 | **(a)** | spec 改向：断言**行点击**入口 |
| 7 | `phase87` §2.2 填报直连 | 源码找 `@click="onMyAttachments(row)"` → 0 | **(a)** | spec 改向：断言按钮**已下线** |
| 8 | `phase98` §13.2-1 修复 | 源码找 `v-if="canOperateAssignment(row) && row.item_id === null"` → 0 | **(c) → 找回** | 「修复」**留在行内**（坏行打不开抽屉） |
| 9 | `TeacherArchiveTabs.spec` ③（已归档行） | `vm.openDetail is not a function` | **(a)** | spec 改向：断言弹窗**退役** + 走抽屉 |
| 10 | `TeacherArchiveTabs.spec` ③（我维护中的档案） | 同上 | **(a)*** | 同上 |
| 11 | `TeacherArchiveTabs.spec` Phase 77 ① | 按钮文案「材料 / 提交记录」→ `false` | **(a)*** | spec 改向：断言降为**列名** + 行点击 |
| 12 | `TeacherArchiveTabs.spec` Phase 77 ② | `typeof vm.openDetail` → `undefined` | **(a)*** | spec 改向：断言 `openDetail` **不存在** |

`*` 第 10–12 条你只点了第 9 条按 (a)；它们与第 9 条是**同一组件、同一次重构**（`openDetail` / 操作列整体退场），
我按同一理由判 (a)。若你判 (c)，说一声我改回三选一。

**结论：0 条 (b)**（没有一条是「行被 Phase 109 分桶筛掉」）；**(c) 只有 2 条**（#3、#8），均已「找回」。

---

## 3 本批实际改动

### 3.1 找回（`(ii)`，(c) 的 2 条）

| 动作 | 去处 | 落点 |
|---|---|---|
| 作废整个档案 | **档案详情抽屉** | `ArchiveDetailDrawer.vue` 新增 `extraActions` prop + `extra-action` emit；`MyMaintenancePanel.vue` 按**行能力位**算好传入、回抛分发 |
| 撤销 | **档案详情抽屉** | 同上（`cancelSelfAssignment`） |
| 删除记录 | **档案详情抽屉** | 同上（`deleteSelfAssignmentRecord`） |
| 修复 | **行内**（状态列） | `MyMaintenancePanel.vue`：坏行 `item_id === null` 打不开抽屉，故只能留在行内 |

- 抽屉只**渲染 + 回抛 key**，不拼权限、不打接口；`extraActions` 不传时**不渲染**
  → 教师端 `ArchivesView` 复用同一组件，**行为不变**。
- **不回退行点击**：两个面板的 `@row-click` 原样保留。
- 三个 handler 改为返回 `boolean`，**成功才关抽屉**（用户在确认框取消 → 留在抽屉）。
- `extraActions` 的类型 `ArchiveExtraAction` 落在 `utils/archiveActions.ts`。

### 3.2 spec 追上实现（`(a)` 的 10 条）

`phase87`（2）/ `phase98`（1，仅 `.stop`）/ `phase101`（2）/ `phase105`（2）/ `TeacherArchiveTabs.spec`（4）——
全部改成断言**新事实**，并在用例名/注释里写明「⚠️ 2026-10-13 推翻 + 记录源」。

### 3.3 新增防复活断言

`frontend/src/capabilityRenderPoints.spec.ts`（4 例）——**能力位必须有渲染点**：

1. 凡前端读取的**列表能力位**（`can_void_archive` / `can_cancel_assignment` /
   `void_blocked_reason` / `cancel_blocked_reason` / `item_id`），必须能在某个组件的 `<template>` 里追到渲染点；
2. 自服务面板的「能力位 → 传出 → 抽屉渲染 → 回抛处理」四段通路必须齐全。

**可证伪**：去掉配置页的 `cancel_blocked_reason` 渲染点、去掉面板的 `:extra-actions`、
去掉抽屉的 `v-for="action in extraActionList"` —— 本文件都会红（与 `scripts/_check_deps.py` 的合成反例同一条纪律）。

### 3.4 删孤儿 CSS

`MyMaintenancePanel.vue` 的 `.table-detail-link` / `.table-detail-link:hover` / `.table-detail-link-muted`
三条规则**零引用**，已整段删除（原地留一行说明）—— 留着它就是下次误判成「入口还在」的源头。

---

## 4 ⚠️ 记录更正（重要）

我先前把 **#1 / #2 / #6 报成「无记录（c）」是错的**。记录在
`frontend/src/archiveListNavigation.spec.ts`（英文用例名，**在基线 `673bb58` 内**）：

- 第 4 例「**removes the obsolete void action from maintenance configuration**」
  → `MaintenanceConfigPanel.vue` 不得含 `onVoidArchive` / `voidMaintenanceArchive`；
- 第 6 例「**has no operation column in the personal maintenance list**」
  → 自服务列表不得有 `label="操作"` 列，且必须有 `@row-click="openArchiveDetail"`。

**物证（时间线）**：部署包 `D:/work/tams-deploy.tar.gz`（**10-09 / 10-10** 快照）里
配置页**还有**作废（`onVoidArchive` ×2）、`archiveListNavigation.spec.ts` **还不存在**；
基线里两者都翻转了 → 该重构（操作列 → 行点击 + 配置页作废下线）发生在 **10-10 → 10-13** 之间，
并由该 spec 记录下来。

**因此我做了两件与「塞回配置页」相反的事**，理由是按你的规则「有记录 → (a)」：

1. **没有**把作废恢复进 `MaintenanceConfigPanel` 的操作列 —— 那既是为变绿而改实现，
   又会弄红一条**既有绿灯** spec。改为把 `phase101` §A 前两条改成 (a)，并回退我对配置页的临时改动
   （配置页最终只剩一行头注释标注）。
2. 作废的「找回」落在**自服务端的档案详情抽屉**（那里确实没有任何记录）—— 与你的
   「补进详情抽屉，不回退行点击」一致。

---

## 5 正文级推翻登记（就地标注）

按「推翻必须同步进索引，否则又漂」的规则，在**被推翻的正文旁边**加了 ⚠️ 行：

| 文档 | 位置 |
|---|---|
| `phase87-maintenance-list-parity.md` | §2.2 抬头 + 「撤销保留在操作列」那条 |
| `phase101-void-archive-and-amend-guard.md` | §A「配置页操作列」那条 |
| `phase105-archive-planB-and-status-collapse.md` | §1 表第 3 行 + §「旧档案级历史（只读）」 |
| `phase73-maintenance-material-list.md` | §验收 第 4 项 |
| `phase77-deadline-and-entry-actions.md` | §保留清单 的 `openDetail` 那条 |
| `phase106-material-as-aggregation-root.md` | §表「旧档案级 `archive_revision` 保留只读」行 |
| `phase108-flat-material-list.md` | §表「断言该组件含注释『旧档案级历史（只读…）』」行 |
| `rbac.md` / `frontend.md` | 各自的 Phase 87「操作列归位」段 |

`ArchiveDetailDrawer.vue` 头注释里那条「**没有**作废档案…（按决策 2 只从详情移除，列表本轮不补）」
也加了推翻指针（Phase 67 决策 2 → 2026-10-13 用户裁决）。

---

## 6 未决（等你定）

1. **「已被超越」到底几份**：实测带 L3 推翻型指针的是 15 份（你算 13 + phase75 = 14）；
   另有 `phase71×2` / `phase91b` / `statistics` 的 ⚠️ 是「命名说明 / 实施顺序」非推翻型；
   且 `phase106` 列在 §四 却**没有**顶部指针。`README.md` 先按 **16 份**放着。
2. **配置页的作废**：现按既有记录保持下线。若你要它在配置页出现，需**同时**改
   `archiveListNavigation.spec.ts` 第 4 例（那条是既有绿灯 spec，我不擅自动它）。
3. **死代码**：`MyMaintenancePanel` 的 `onView` + 维护档案详情弹窗、`onMyAttachments` + 「我的附件」弹窗
   现在**都没有入口**（前者的行点击已改走档案详情抽屉；后者按你的 (a) 落）。
   后者被 `phase98` §106（源码审查「我的附件（项目档案，只读）」）钉住，故本批**只标注不删块**。
   要不要整块退役 —— 会连带改 `phase98` §106。
4. `TeacherArchiveTabs.vue` 的 `primaryActionText` / `showSubmitButton` / `onSubmit` 同样是既有未使用绑定
   （eslint warning，非本批引入）。
