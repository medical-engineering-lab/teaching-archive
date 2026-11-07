# Phase 66：档案详情页信息架构拆分

> ⚠️ 本文件（档案详情 IA 拆分）已被 Phase 67 的 v2 方案取代，见 [phase67-archive-detail-ia-v2.md](phase67-archive-detail-ia-v2.md)。

> 一句话：`ArchivesView` 只做**详情页壳**，年度记录做**内容页**，附件做**附件页**，
> 历史做**历史页**，成果做**成果页**，流转做**流转页**；**一个状态只给一个主操作**。
>
> 本阶段是**纯前端信息架构改造 + 一处极小后端字段补声明**（后端已返回，前端未声明）；
> **不新增权限码**、**不改维护档案业务模型**、**不改项目档案审核链**。

---

## 1. 结论

当前问题不是样式问题，而是 `ArchivesView.vue`（2447 行）继续承担了「详情页、年度记录、
附件、历史、授权、流转、成果」等多个页面职责，导致：

- 同一信息重复出现（**附件出现两次**）；
- 同一动作散落多处（列表行 与 详情抽屉 各有一套入口）；
- 详情抽屉变成没有层级的长页面（260 行模板、13 个按钮平铺）。

本次做**信息架构拆分**：详情抽屉拆成 `1 壳 + 6 页签 + 1 操作条`，主操作与次级动作分离。

---

## 2. 现状（实测，非推测）

### 2.1 `ArchivesView.vue` 详情抽屉块序（模板 `1864–2123`）

```text
基本信息(el-descriptions)
年度记录(内嵌 ArchiveEntryContent)   ← 维护档案才有
修改中提示(el-alert)
动作条(13 个按钮平铺)                ← 预览/打印/下载/编辑信息/编辑表格/申请修改/
                                      提交审核/审核/作废/恢复正常/恢复/对比版本
转换失败提示(el-alert)
预览区(PdfViewer / img)
表格清单(el-table)                   ← detail.versions 按 form_instance_id 去重
附件(el-table)                       ← archiveAttachments
授权(el-table)                       ← 仅 archive:grant:manage
流转记录(el-timeline)
```

抽屉后另挂 6 个弹窗：申请修改 / 编辑档案 / 审核 / 版本对比 / 选表 / 附件预览。

### 2.2 两处真实重复（已验证）

**① 附件重复 —— 同一批数据、两个位置（确认同源）**

| 位置 | 数据来源 | 底层 |
|---|---|---|
| 详情抽屉「附件」块 | `GET /archives/{id}/attachments` | `archive_form_attachment`（按实例聚合） |
| 年度内容区「附件」块 | `GET /entries/{id}/attachments` | `archive_form_attachment`（该实例） |

`archive_service.list_archive_attachments()` 的职责描述即为*「汇总该档案的年度记录（维护）
或任务项（项目）下的**全部表单附件**」*——**同一张表**，只是聚合范围不同。

**② 表格清单 与 历史版本 不是重复，是不同维度（不可合并）**

| 名称 | 来源 | 含义 |
|---|---|---|
| 表格清单 | `detail.versions`（`form_instance_id` 去重） | 档案**文件 / PDF 版本** |
| 历史版本 | 年度 `archive_revision` | 年度**内容快照**（回退用） |

因此本阶段的处理是「各自只保留一处」，**不是**把两者合成一个。

### 2.3 后端能力字段的边界（决定了本阶段不改后端）

- `ArchiveDetail`（档案级）：`current_version / versions / task_item / has_online_form`
  ——**没有** `can_*`。
- `can_*` 只在**年度记录**层（`ArchiveEntryDetail` 与 `ensure` 的 `capabilities`，Phase 65 落地）。

结论：**档案级主操作由前端本地解析**（§5.4），后端不动。

### 2.4 附件「来源」列所需字段后端已返回

`list_archive_attachments()` 的返回体**已包含**：

```text
year / term / entry_id / revision_id / deleted
```

但前端 `ArchiveAttachmentRow` **只声明了 `id/instance_id/field_key/field_label/file_name/
file_size/uploaded_by/uploaded_by_name/uploaded_by_role/uploaded_at`**。
→ 本阶段只需**补齐 TS 类型**（零后端改动），附件页签即可用 `year/term` 区分「年度附件 / 档案附件」。

---

## 3. 目标结构

```text
┌ 档案标题（编号 + 名称） + 状态标签 ─────────────────────────────┐
│ [主操作]  [更多 ▾]                                            │
├ 概览 │ 年度内容 │ 附件 │ 历史版本 │ 成果 │ 流转记录 ──────────┤
│                        （项目档案：概览 / 附件 / 成果 / 流转） │
└───────────────────────────────────────────────────────────────┘
```

### 3.1 页签按档案类型分套

| 档案类型 | 页签 |
|---|---|
| `MAINTENANCE` 维护档案（6） | 概览 / **年度内容**（默认） / 附件 / 历史版本 / 成果 / 流转记录 |
| `PROJECT` 项目档案 & 历史 `None`（4） | **概览**（默认） / 附件 / 成果 / 流转记录 |

维护档案无项目审核与「申请修改」入口；项目档案的审核链**完全保留**。

### 3.2 各页签内容

**概览**：编号 / 档案类型 / 栏目 / 学年 / 负责人 / 上传人 / 状态 / 最近更新时间 /
最新成果（当前版本 + 最新 PDF 有无）/ 说明；`archive:grant:manage` 才显示「授权」块；
维护档案的「修改中提示」只对项目档案显示（维护档案不审核）。

**年度内容**（仅维护档案）：年度切换器 `[2026][2027][2028]`（点标签只切换、不跳页）
+ 摘要（状态 / 当前版本 / 当前 PDF / 附件数 / 截止）+ `[保存][确认]`
+ `管理附件 →`（跳附件页签）/ `查看历史版本 →`（跳历史页签）。
「新增年度」只对 `can_add_entry=true` 显示。

**附件**（统一唯一入口）：

| 文件 | 来源 | 大小 | 上传人 | 上传时间 | 操作 |
|---|---|---|---|---|---|

「来源」列 = `year/term` 有值 → `2027 学年全年 · <字段名>`，无值 → `档案附件 · <字段名>`。
操作：预览 / 下载（全部）；**上传 / 删除仅在 `can_manage_attachments` 且当前年度记录已就绪时**
出现（作用于当前年度的 form 实例）。

**历史版本**（仅维护档案）：年度内容版本 `v3/v2/v1`（类型 / 操作人 / 时间 / 备注）+
预览 / 当时 PDF / 恢复；`[A ▾] ↔ [B ▾] 对比`。

**成果**：表格清单（`detail.versions`，一张表一行）+「当前版本 / 最新 PDF」+ 内嵌 PDF 预览
（含全屏）+ 转换失败重试 + 版本对比弹窗（只对文件版本，`versions.length > 1`）。

**流转记录**：时间线，操作类型中文（创建 / 编辑 / 删除 / 恢复 / 提交 / 审核 / 下载 / 预览 /
打印 / 上传），时间统一 `YYYY-MM-DD HH:mm`。

---

## 4. 组件拆分

### 4.1 组件职责表

| 组件 | 职责 |
|---|---|
| `views/ArchivesView.vue` | **只做列表页**：筛选 / 分页 / 上传弹窗 / 批量动作 / 导出 + 挂载详情抽屉 |
| `components/ArchiveDetailDrawer.vue` | 详情页**壳**：`el-drawer`、加载档案基础信息、页签状态、组合操作条与各页签、6 个详情弹窗 |
| `components/ArchiveActionBar.vue` | 按 `primaryAction / moreActions` 渲染 `[主操作] [更多 ▾]`；危险动作二次确认 |
| `components/ArchiveOverviewTab.vue` | 概览（含授权块） |
| `components/ArchiveContentTab.vue` | 年度内容页签：包装 `ArchiveEntryContent` |
| `components/ArchiveAttachmentsTab.vue` | 附件页签（聚合 + 当前年度上传/删除） |
| `components/ArchiveHistoryTab.vue` | 历史版本页签（年度内容版本 + 对比） |
| `components/ArchiveOutcomeTab.vue` | 成果页签（表格清单 + PDF 预览 + 版本对比） |
| `components/ArchiveTimelineTab.vue` | 流转记录页签 |
| `components/ArchiveEntryContent.vue` | **只负责年度内容**（年度切换 + 摘要 + 保存/确认 + 跳转入口），不再负责整页详情 |
| `utils/archiveActions.ts` | 纯函数：`resolveArchiveTabKeys` / `resolveArchiveActions` |

**不复制逻辑**：附件只有一个组件（`ArchiveAttachmentsTab`）、版本只有两个维度各一处
（`ArchiveHistoryTab` = 内容版本、`ArchiveOutcomeTab` = 文件版本）。

### 4.2 数据加载与懒加载

| 时机 | 加载 |
|---|---|
| 打开详情 | `getArchive`（概览必需）；其余页签数据**不拉** |
| 切到「年度内容」 | `ArchiveEntryContent` 自取（幂等 `ensure` + list） |
| 切到「附件」 | `listArchiveAttachments` |
| 切到「历史版本」 | 年度 revisions + 字段标签 |
| 切到「成果」 | 无额外请求（`detail.versions / current_version` 随概览一起来） |
| 切到「流转记录」 | `getArchiveTimeline` |
| 授权块可见（`archive:grant:manage`）且切到概览 | `listGrants` |

**实时刷新**：`refreshOpenDetail()` 只重拉 `getArchive`，并**按当前激活页签**重拉该页签数据；
维护档案额外递增 `entryRefreshToken`（历史行为保留）。

### 4.3 `ensure` 时机（**保持 Phase 65 口径，不变**）

维护档案**默认页签 = 年度内容**，因此「打开维护档案详情」仍然立即挂载
`ArchiveEntryContent` → 立即调幂等 `POST /archives/{id}/entries/ensure`。
用户方案 §6 里「不要在概览页自动调用 ensure」与其目标（不重复加载）通过
**默认页签**解决：维护档案根本不停在概览页，项目档案没有 `ensure`。

⚠️ 反面：若把维护档案默认页签改成「概览」，就会破坏 Phase 65 的「打开详情即补建年度记录」，
    故**不允许**这样改。

### 4.4 落地时踩到的两个坑（实测，已修）

**① `v-for` 内的模板 ref 是数组 —— 操作条「预览 / 对比版本」会直接抛错**

`el-tab-pane` 用 `v-for="key in tabs"` 渲染，`<ArchiveOutcomeTab ref="outcomeRef">` 写在这个
`v-for` 内部。Vue 编译期会给该 vnode 打 `ref_for`，运行期把模板 ref **收集成数组**
（而不是单个实例）。于是 `outcomeRef.value?.preview()` 变成「在数组上取方法」：

```text
TypeError: outcomeRef.value?.preview is not a function
```

`ArchiveDetailDrawer.vue` 里统一用 `outcomeInstance()` 归一（数组取 `[0]`），`preview` /
`compare` 两个入口都走它。**注意**：`compare` 在改造前就存在，属于**存量隐患**，
只是此前没有用例触发过。

对应的测试要点：mock 一个「用 `defineExpose` 暴露方法」的子组件时，**必须**用
`setup` + `expose()`（普通对象桩取不到方法），并在用例里断言方法**真的被调用**，
否则这个坑会以「Unhandled Rejection」的形式静默存在（用例本身仍显示 passed）。

**② `ArchiveEntryPanel.vue` 不能删 —— 教师端还在用**

`ArchiveEntryContent.vue` 有两个复用方：
- 管理端档案详情抽屉的「年度内容」页签（经 `ArchiveContentTab`）；
- 教师端 `TeacherArchiveTabs.vue` 里的「年度记录」弹窗外壳 `ArchiveEntryPanel.vue`。

`TeacherArchiveTabs` 的同类收敛**不在本轮**（见 §7 补充边界），所以 `ArchiveEntryPanel.vue`
继续保留。⚠️ 风险点：`env.d.ts` 有 `declare module '*.vue'` 通配，**`vue-tsc` 不会报
「找不到 .vue 文件」**，漏删只会在运行期（含 vitest 收集阶段）才炸；删组件前必须
`grep` 全仓调用方，不能只搜 `ArchivesView.vue`。

---

## 5. 动作口径

### 5.1 主操作 —— 维护档案（读当前年度记录状态）

| 年度记录状态 | 主操作 | 行为 |
|---|---|---|
| `draft` 填报中 | **继续填写** | 停在/切到「年度内容」页签 |
| `finalized` 已确认 | 查看 | 切到「年度内容」页签 |
| `locked` 已锁定 | 查看 | 同上 |
| `cancelled` 已取消 | 查看 | 同上 |
| 无年度记录 | 查看 | 切到「年度内容」页签（该页签会自行补建/提示） |

### 5.2 主操作 —— 项目档案（沿用现有权限码，行为零变化）

| 档案状态 | 主操作 |
|---|---|
| `draft` 且 `canSubmitArchive` | 提交审核 |
| `draft` 不可提交 | 查看成果 |
| `submitted` | 查看审核进度（→ 流转记录） |
| `archived` / `void` | 查看成果 |

### 5.3 次级与危险动作（统一进「更多」）

**共同**：查看详情（切页签）/ 查看历史版本 / 管理附件 / 下载最新 PDF / 打印 / 预览 /
对比版本（`versions.length > 1`）。

**维护档案附加**：作废档案（`canManage` = `archive:delete`，危险，二次确认）/ 恢复（`deleted_at`）。

**项目档案附加**（与改造前逐条一致，仅位置从平铺改成菜单）：
编辑信息（`archive:update` 且（未归档 或 超管））/ 编辑表格（`canOpenFormEdit`）/
申请修改（`canRequestAmend && !canOpenFormEdit`）/ 提交审核（`canSubmitAmend`）/
审核（`canReviewArchive`）/ 作废（`canManage`）/ 恢复正常（`canManage && status==='void'`）/
恢复（`deleted_at`）。

**危险动作一律**：只在「更多」里、且**二次确认**（复用现有 `ElMessageBox` 口径）。

### 5.4 谁计算动作：前端纯函数（本阶段决定）

新增 `frontend/src/utils/archiveActions.ts`：

```ts
resolveArchiveTabKeys(archiveType: string | null | undefined): ArchiveTabKey[]
resolveArchiveActions(input: {
  detail: ArchiveDetail
  entry: ArchiveEntrySummary | null   // 当前年度记录（由 ArchiveEntryContent 上抛）
  caps: { isSuper; canManage; canSubmitArchive; canSubmitAmend; canRequestAmend;
          canOpenFormEdit; canReviewArchive; hasGrantManage }
}): { primary: ArchiveAction | null; more: ArchiveAction[] }
```

- **为什么不在后端**：维护档案主操作取决于**当前年度记录**状态，而档案详情接口拿不到它；
  挂在档案级会语义失真（见 §2.3）。纯函数可单测、零后端风险。
- **前端不散落判断**：`ArchivesView` / 抽屉 / 页签里**不再**出现
  `isSuper || hasPermission(...)` 拼按钮；只调此函数。唯一例外是**页签可见性**与
  项目档案的既有权限码（后端未提供档案级 `can_*`），且集中在 `archiveActions.ts` 一处。

---

## 6. 附件去重口径（§2.2 的落地）

- **只保留一个「附件」页签**，数据 = `GET /archives/{id}/attachments`（已含全部年度实例附件）。
- 年度内容页签**不再**渲染附件表，只显示「附件数」与「管理附件 →」。
- 「来源」列用 `year/term/entry_id` 区分：有年度上下文 → 年度附件；无 → 档案附件。
- PDF：概览只显示「最新 PDF」；历史版本页显示每个内容版本的「当时 PDF」；
  成果页显示文件版本的 PDF 与预览。**不再平铺多个同名 PDF 行**。

---

## 7. 与用户方案的差异表（三处，均有理由）

| # | 方案原文 | 本阶段做法 | 理由 |
|---|---|---|---|
| 1 | §7「表格清单与历史版本合并去重」 | **不合并**：内容版本归「历史版本」页签、文件版本归「成果」页签 | 两者是不同维度（内容快照 vs 文件/PDF 版本），合并会丢信息 |
| 2 | §5「后端返回 `primary_action / secondary_actions`」 | **前端纯函数本地算** | 后端无档案级 `can_*`；维护档案主操作取决于年度记录，档案级算不准（§2.3） |
| 3 | §2.1 把「作废年度 / 重新开放」放进顶部「更多」 | **保留在「年度内容」页签** | 它们是**年度记录级**动作（`can_cancel/can_reopen`），与「作废档案」不是一回事；移到顶部会让同一动作两处入口——正是本次要消灭的问题 |

### 补充边界（本轮不做）

- **教师端列表 `TeacherArchiveTabs`**（含其详情弹窗）的同类收敛**不在本轮**：它有自己的
  详情弹窗，需要同样拆一遍；本轮以 `ArchivesView` 的详情抽屉为改造入口。
- **E2E**：`package.json` 有 `test:e2e` 脚本，但 `devDependencies` 无 `@playwright/test`、
  `frontend/e2e/` 目录不存在 → 本轮只能补 vitest 组件测试；真 E2E 需部署环境装浏览器。
  注：`eslint.config.js` 中 `e2e/**` 的 ignore 暂时保留（脚手架将来会回来）。

---

## 8. 测试清单

**后端**：无行为改动，仅确认零回归（`pytest -q` 基线不变）。

**前端（vitest）**：

| 用例 | 断言 |
|---|---|
| `archiveActions.spec.ts` | 维护/项目页签集合；维护各状态主操作；项目各状态主操作；更多菜单随能力增减 |
| `ArchiveActionBar.spec.ts` | 只渲染 1 个主操作；危险项在「更多」内；点击 emit 正确 code |
| `ArchiveDetailDrawer.spec.ts` | 维护档案默认页签 = 年度内容；项目档案默认 = 概览；切页签才发请求（懒加载） |
| `ArchiveAttachmentsTab.spec.ts` | 来源列按 `year/term` 区分；无 `can_manage_attachments` 时无上传/删除 |
| `ArchiveEntryContent.spec.ts`（改） | 不再渲染附件表 / 历史版本表；上抛 `entry-change` 含状态与 `can_*` |
| `ArchiveOutcomeTab.spec.ts` | 表格清单只列文件版本；`versions>1` 才有对比入口 |

---

## 9. 验收（无 PG 也能验的部分）

- `vue-tsc --noEmit` / `eslint .` 零输出；`vitest run` 全绿；`vite build` 成功（先清 `dist`）。
- 手动核对：维护档案打开详情 → 直接落在「年度内容」，年度记录自动出现；点年度标签只切换；
  附件只在「附件」页签出现一次；项目档案详情行为与改造前一致。
