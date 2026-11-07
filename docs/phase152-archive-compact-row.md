# Phase 152：档案列表统一卡片行（只改界面）

> ⚠️ **已被 Phase 168 部分推翻**，见 [phase168-archive-card-actions.md](phase168-archive-card-actions.md)：
> §1 表格里「下载 / 删除档案 / 恢复 / 永久删除 → 详情抽屉」这一格**回到卡片操作区**；
> 「配置类走卡片、批量走顶部」以及卡片组件本身的视觉 / 交互铁律仍然有效。

> 交办依据：2026-10-17 用户《WorkBuddy 完整交办方案：档案列表统一卡片行》。
> **只改前端界面** —— 接口 / 权限 / 状态机 / 审核 / 批量操作逻辑一律不动；
> 现有按钮对应的 handler、API 调用、二次确认**原样复用**，只调整入口摆放。

## 0. 一句话口径

- **配置类事情在卡片上直接做。**
- **档案类事情点卡片进详情做。**
- **批量事情在列表顶部做。**
- 四个页面视觉统一，操作边界清楚；**不再保留「详情」按钮，也不再保留 `⋯` 菜单**。

## 1. 操作分类（判据）

| 类型 | 操作 | 落点 |
|---|---|---|
| 配置类 | 改派、催办、修改配置、撤销、删除记录、修复缺失材料 | **卡片操作区** |
| 档案类 | 查看/编辑内容、提交、附件、历史记录、下载、删除档案、恢复、永久删除、作废整档 | **详情抽屉** |
| 列表级批量 | 批量下载、批量删除、一键永久删除、全选 | **列表顶部** |

判据：操作对象是「这条配置/派发」→ 卡片；是「这份档案/材料本身」→ 详情；
作用于多条选中记录 → 顶部批量栏。

## 2. 共用组件 `components/ArchiveCompactRow.vue`

```text
[复选框?] [类型标签] 名称                              [状态]
          负责人 · 截止 · 学年/学期
                                          [卡片操作区]
```

Props：`typeLabel` / `typeTag` / `name` / `statusText` / `statusTag` / `metaItems` /
`selectable` / `selected` / `showLeading` / `clickable`。

Slots：`leading`（复选框）、`actions`（配置类操作）、`detailExtra`（逾期 / 档案状态 / 已删除）、
`meta`（需要嵌组件的信息项，如 `RoleTag`）。

Emits：`open`（点空白区）、`select`（复选框）、`action`（带 `data-action` 的操作按钮）。

交互铁律（实现层，非约定）：

| 行为 | 实现 |
|---|---|
| 点卡片空白区 → 打开详情 | 根节点 `@click` → `emit('open')` |
| 点复选框 / 操作按钮 → **不**打开详情 | 左侧区 `@click.stop`；操作区 `@click.stop`（禁用按钮本身不派发 click） |
| 键盘 Enter / Space 打开 | 根节点 `tabindex="0"` + `@keydown`（`clickable` 才给） |
| 坏行 / 只读行不可开 | `clickable=false` → 无 `role` / `tabindex`，点击不派发 |

视觉：高 68px（`min-height`）、圆角 8px、内边距 `12px 16px`、卡片间距 10px、学年组间距 20px、
hover 浅灰 + 手型、选中行主色淡底。第二行各项之间由 CSS 补 `·`。

## 3. 四个页面的落点

| 页面 | 文件 | 卡片操作 | 点卡片 |
|---|---|---|---|
| 维护档案配置 | `components/MaintenanceConfigPanel.vue` | 改派 / 催办 / 修改配置 / 撤销（终态行 → 删除） | `onView(row)` → 维护档案详情弹窗 |
| 我维护的档案 | `components/MyMaintenancePanel.vue` | 撤销 / 删除记录；坏行 → 修复（且不可点开） | `openArchiveDetail(row)` → 档案详情抽屉（材料清单） |
| 教师端档案 | `components/TeacherArchiveTabs.vue` | **无**（教师没有配置类操作） | `onPendingRowClick` / `onSubmittedRowClick` / `onArchivedRowClick` |
| 管理端档案中心 | `views/ArchivesView.vue` | 复选框 + 顶部批量栏；单条操作在详情 | `openDetail(row)` → 档案详情抽屉 |

### 3.1 维护档案配置

顶部选择区（教研室下拉 + 人员单选）**保持原状**，只把下方列表换成卡片。
终态行（`isTerminalRow`）把「撤销」换成「删除」，能力位与 `title` 文案不变。

### 3.2 我维护的档案

- 撤销 / 删除记录提到卡片（配置类）；**「作废整个档案」仍留在详情抽屉**（档案类）——
  Phase 118 曾把三者一起补进抽屉，本轮把前两者**统一回卡片**，抽屉只留作废。
- `item_id === null` 的坏行：卡片操作区给「修复」，且 `clickable=false`（没有档案可开）。
- 「填报 / 查看」不再是按钮：点卡片进详情 = 原「材料清单」页签（Phase 87 §2.3 口径不变）。

### 3.3 教师端档案

三个页签（我维护中 / 已提交 / 已归档）与分桶判据**一字不动**；宽表七列搬到
「卡片标题 + 第二行 meta」：

| 原列 | 卡片位置 |
|---|---|
| 项目名 / 表名 | 标题（维护档案 = `编号 + 表名`；项目档案 = 项目名；无表 = 「上传文件」） |
| 类型 | 类型标签 |
| 负责人 / 我的角色 / 立项人 | 第二行 meta |
| 材料 N 份 · 最近提交 / 学年学期 | 第二行 meta |
| 截止时间 | 第二行 meta（空 →「未设截止」） |
| 状态（材料 + 档案级 + 逾期） | 状态标签 + `detailExtra` |
| 已归档的「操作 · 下载」 | **下线**：下载 / 查看内容 / 材料 / 历史记录统一进详情 |

状态映射**未改**（教师端仍用 `MAINTENANCE_STATUS_LABELS` 的「已确认」等旧口径；
「待维护 / 草稿 / 已提交」只服务两个维护面板）。

### 3.4 管理端档案中心

- 复选框保留（卡片左侧），新增「全选」+「已选 N 条 · 共 M 条」；批量下载 / 一键删除 /
  一键永久删除**逻辑不变**（`selection` 改为按卡片勾选维护，翻页/刷新即清空，与原宽表一致）。
- 单条下载 / 删除（申请删除）/ 恢复 / 永久删除 → 详情抽屉的「档案级操作」
  （`extraActions` 通道，Phase 118 既有能力），handler 与二次确认原样复用。
- 卡片第二行：`编号 · 栏目 · 负责人 · 学年 · 来源`；「已删除」标记留在 `detailExtra`。
- 原「转换」列随宽表下线（详情「概览」仍展示转换状态）。

## 4. 状态文案

维护类卡片（`utils/maintenanceStatus.ts::maintenanceCardState*`）：
`pending → 待维护` / `draft → 草稿` / `finalized → 已提交` / 配置撤销 → `已撤销`；
`archived` 不出现（Phase 150 已归档不进两个维护列表）。

档案类卡片沿用 `utils/archiveStatus.ts`（草稿 / 审核中 / 已退回 / 已归档 / 已作废），
**不**在档案中心使用「已确认」这类维护材料内部状态。

## 5. 测试

- 新增 `src/phase152ArchiveCompactRow.spec.ts`（28 例）：
  四页共用同一组件、无「详情」按钮 / `⋯` / 操作列、各自 `@open` 落点、
  配置类操作摆位、教师端零配置操作、管理端批量保留；
  以及**组件行为**：点空白开详情、点按钮不开、禁用按钮不开、Enter/Space 开、
  `clickable=false` 不开、复选框回抛 `select` 且不开详情。
- 反向钉：`archiveListNavigation.spec.ts`、`phase87MaintenanceListParity.spec.ts`、
  `phase88UploadEntry.spec.ts`、`phase100MemberScopeAndBundle.spec.ts`、
  `phase101VoidArchiveAndAmendGuard.spec.ts`、`phase102DeleteAmendWorkflow.spec.ts`、
  `phase151MaintenanceCardLayout.spec.ts`、`components/*Panel.spec.ts`、
  `components/TeacherArchiveTabs.spec.ts`；
  另两处随「撤销 / 删除记录回卡片」同步改口径：
  `capabilityRenderPoints.spec.ts`（抽屉回抛只留 `void`，卡片上钉 `onCancel` / `onDeleteRecord`）、
  `phase148LastMaterialCancelVoids.spec.ts`（只剩一份材料时卡片不并列「撤销」——
  `!row.can_void_archive && canCancelRecord(row)`，该场景由抽屉「作废整个档案」承载）。

门禁：`tsc 0` / `lint 0 error` / `vitest` 全绿 / `vite build` 通过；**后端零改动**。

## 6. 明确不做

不改后端、不改 API、不改权限与数据范围、不改教师端状态逻辑、不改批量操作逻辑、
不新增业务入口、不保留「详情」按钮与 `⋯` 菜单。
