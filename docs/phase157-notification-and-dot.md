# Phase 157 · 通知面板整理 + 页签红点统一

> 状态：**已实施**（2026-10-18）
> 基线：`0ac3e4b`（Phase 156 收口）
> 前置：Phase 156（`docs/phase156-preview-unification.md`）
> 改动面：前端为主（通知 / 页签），后端只新增**一个只读汇总接口** `GET /maintenance/workbench-summary`

---

## 0. 一句话

通知列表从「三处各抄一遍」收敛成 `NotificationList` + `NotificationItem` 一份实现，
补齐两个漏映射的通知类型；页签红点统一成一条规则 ——
**红色 = 待我处理；灰色 = 数量信息；0 = 不显示**。

---

## 1. 通知面板：改之前怪在哪

`NotificationBell.vue` 同时维护了铃铛 popover、教师版 drawer，`NotificationsView.vue` 又是第三套表格，
三套各自复制同一段列表模板，于是：

| 现象 | 根因 |
|---|---|
| 截图里出现 `maintenance_auto_submitted` 原文 | `NOTIFICATION_TYPE_LABELS` 只有 7 个，缺 `maintenance_assigned` / `maintenance_auto_submitted` |
| 未读不明显，只靠标题加粗 | 没有未读圆点，已读/未读的行首没有视觉差 |
| 三处视觉不一致 | 列表模板三份，改一处漏两处 |
| `NotificationsView` 有两个 `placeholder="全部"` | 复制粘贴留下的重复属性 |
| 点通知只标记已读，不跳转 | 没有消费 `ref_type` / `ref_id` |
| 抽屉里列表像被截断 | 复用了 popover 的 `.bell-list { max-height: 380px }`，抽屉很高、列表只占 380px |

---

## 2. 改之后

### 2.1 一份列表实现

```text
NotificationItem.vue   未读圆点 + 类型 tag + 标题 + 时间 + 正文（2 行截断）；点击 emit('read')
        ▲
NotificationList.vue   props: items / loading / emptyText；空态与加载态统一
        ▲
        ├── NotificationBell.vue  popover（最近 5 条，限高 420，内部滚动）
        ├── NotificationBell.vue  教师 drawer（宽 min(420px, 92vw)，跟随抽屉滚动）
        └── NotificationsView.vue 通知中心（筛选 + 分页）
```

三条硬约束（写在组件注释里，也有测试守着）：

1. **`NotificationList` 自己不限高** —— 高度归容器。popover 限 420，抽屉与通知中心跟随外层。
2. **副作用留在父级** —— `NotificationItem` 只 `emit('read')`；标已读、减角标、跳路由各入口自己决定。
3. **不要在 View 里重新拼列表** —— 不许再出现 `<li>` / `.bell-item` 这类模板。

### 2.2 类型标签补齐

`api/notifications.ts` 的联合类型与映射表对齐后端 `NotificationType` 的**九个**值：

| 值 | 标签 |
|---|---|
| `item_due` | 临近截止 |
| `item_overdue` | 已逾期 |
| `item_rejected` | 被退回 |
| `review_pending` | 待审核 |
| `manual_remind` | 催办提醒 |
| `review_chain_missing` | 审核链未配置 |
| `task_assigned` | 任务改派 |
| `maintenance_assigned` | **维护任务分配**（新增） |
| `maintenance_auto_submitted` | **自动提交**（新增） |

外加 `NOTIFICATION_TYPE_KEYS`，供测试断言「枚举成员 ↔ 映射表键」一一齐平。
**未知类型才回落原文** —— 这是防御，不是常态。

> ⚠️ 为什么 `NOTIFICATION_TYPE_LABELS` 仍然是 `Record<string, string>` 而不是
> `Record<NotificationType, string>`：后者会让 `DashboardView` 里用 `string` 索引的一处
> 变成 `TS7053`。值类型放宽、键的完整性交给 `NOTIFICATION_TYPE_KEYS` + 测试守。

### 2.3 三个入口的差异（有意为之）

| 入口 | 条数 | 高度 | 「查看全部」去向 |
|---|---|---|---|
| 铃铛 popover | 最近 5 条 | 420 内部滚动 | 教师 → 抽屉；其他 → `/notifications` |
| 教师 drawer | 同一次请求的列表 | 跟随抽屉滚动 | — |
| 通知中心 | 全部（分页 20/页） | 跟随页面 | — |

三者共用同一个类型标签映射与同一种行渲染，**只是容器与取数量不同**。

### 2.4 点通知跳转：只做 `archive`

| `ref_type` | 行为 |
|---|---|
| `archive` | `router.push('/archives?archive_id={ref_id}')`（`ArchivesView` 已有该参数支持，直开详情抽屉） |
| 其它（`maintenance_item` / `archive_task_item` …） | **只标已读，不跳** |

不硬猜 —— 猜错会把用户带到不相干的页面，比不跳更糟。

### 2.5 通知中心的筛选口径

- **已读**筛选走后端（`is_read` 是接口参数）；
- **类型**筛选走前端，但**先按 `total` 拉全再筛再分页**（`fetchAllPages`）。

原先是「只筛当前页」—— 第 2 页才不会告诉你第 1 页里有几条同类型。
个人通知量可控，拉全即可；筛选后提示改成「已拉取全部通知后筛选」，
不再有 `placeholder` 重复的问题。

---

## 3. 页签红点统一

### 3.1 一条规则

> **红色 = 待我处理；灰色 = 数量信息；0 = 不显示。**

判定要**只认「还需要我动手」的那一段**：已提交（在审 / 已归档）是等别人，不算待办。

### 3.2 教师端 `TeacherArchiveTabs.vue`

| 页签 | 改前 | 改后 |
|---|---|---|
| 我维护中的档案 | 红色 badge（`:hidden`） | **红色**，`v-if="pendingRows.length > 0"` |
| 已提交 | 灰色 badge | **不显示** |
| 已归档 | 灰色 badge | **不显示** |

统一用 `v-if`，不再依赖 Element Plus 的 `:hidden` 隐藏行为。

### 3.3 学院 / 教研 `TaskCenterView.vue`

| 端 | 页签 | 红点 |
|---|---|---|
| 学院 / 教研 | 待我审核 | ✅ `pending_review`，红色 |
| 教研 | 项目档案 | ✅ 只算 `pending_config`，红色 |
| **学院** | 项目档案 | ❌ **不加**（学院是下发 / 跟踪，不是逐项配置） |
| 学院 / 教研 | 维护档案配置 | ❌ 不加（「配下去」不是「等我处理」） |
| 学院 / 教研 | 我维护的档案 | ✅ 只算 `my_pending`，红色 |

### 3.4 计数从哪来：一个接口，不是 N 次全量列表

```http
GET /maintenance/workbench-summary
→ {"pending_review": 3, "pending_config": 2, "my_pending": 1}
```

三项**各自独立**（不同页签），**不要**合并成一个「总数」。

**权限不新增**：`maintenance:self:view` 或 `maintenance:project:view` 任一即可调
（页签本来就按这两个权限显隐；能看见页签的人才需要这个数）。无相应授权时该项为 0。

三项分别复用**既有**口径，不另写一套范围：

| 字段 | 复用 |
|---|---|
| `pending_review` | `archive_service.list_reviewable_archives`（以**审核授权**为准，不是权限码）；已归档不计 |
| `pending_config` | `maintenance_chain_service.count_pending_config_projects` → 内部走 `list_projects`（学院本院 / 教研室本室承接或本人立项 / 超管全量） |
| `my_pending` | `count_my_pending_items` → 同 `list_assignments` 的本人通道 `visible_condition`，并入 Phase 92 的成员合成行 |

前端：`onMounted` 拉一次；收到 `task-center` / `notifications` 实时事件或重连补拉时，
**与列表刷新同一个防抖回调**里再拉一次（一次事件 = 一个汇总请求）。

> 为什么不用「各面板 `load()` 后 `emit('count-change')`」：三个页签各拉一次全量列表既浪费，
> 口径还容易和列表本身漂（已归档要排除、合成行要并入、分组要去重）。

---

## 4. 「待我处理」的判定：前后端必须同源

后端 `_PENDING_ITEM_STATUSES = ("pending", "draft", "rejected")`，
前端 `maintenanceCardState` 把这三态归成 `pending` / `draft` 两种卡片态，
`isPendingMaintenanceStatus` 取 `{pending, draft}` —— **两边等价**。

```text
pending    → 待维护（还没开始）      → 待办
draft      → 草稿（填了一半）        → 待办
rejected   → 被退回（要改）          → 归入 draft，待办
submitted  → 已提交（等别人）        → 非待办
cancelled  → 已撤销                  → 非待办
None       → 配置了但还没材料        → 待维护，待办
```

`backend/tests/test_phase157_workbench_summary.py::test_pending_item_statuses_match_frontend`
会在前端口径变化时提醒同步 —— 一方加了状态、另一方忘了改，页签红点就会和列表数量对不上。

---

## 5. 测试

### 5.1 前端

- `src/phase157NotificationAndDot.spec.ts`（新增）
  - `NotificationItem`：未读圆点 / 已读无圆点 / 点击 emit / 时间格式 / **九个类型全部中文** / 未知类型才回落 / 正文空不渲染
  - `NotificationList`：按条数渲染 / 空态 / 文案可覆盖 / 透传 read / **样式块不限高**
  - 三处共用：都 import `NotificationList`；不再出现 `<li>` / `.bell-item` / 自己的标签映射
  - 红点：教师端只剩**一个** badge 且用 `v-if`；任务中心**三处** badge，配置页签明确不加
  - 跳转：只认 `ref_type === 'archive'`，不出现猜出来的 `maintenance_item` / `archive_task_item`
  - `fetchWorkbenchSummary`：命中 `/maintenance/workbench-summary`、缺项归零
- `src/api/notifications.spec.ts`：新增「九枚举齐平」「每类都有中文且不含下划线」「重点两类文案固定」

### 5.2 后端

`backend/tests/test_phase157_workbench_summary.py`（16 条）

- 路由已注册、挂在 `/maintenance` 下、路径是**静态**的（不会被 `{param}` 抢先匹配）
- 权限只用 `_self_or_project_view`（`self:view` ∪ `project:view`，`require_all=False`），无新码
- 三项键名固定、**互不推导**（不出现「三项相加得总数」）
- `pending_review` 复用 `list_reviewable_archives` 且排除 `archived`
- `pending_config` 复用 `list_projects`
- `my_pending` 并入成员合成行、排除已撤销配置与已归档档案
- **前后端判定集合一致性**（读前端 `maintenanceStatus.ts` 源码断言）
- `_is_pending_item_status` 参数化 8 例（含 `None` → True）

---

## 6. 门禁（2026-10-18 实测）

```text
vue-tsc --noEmit                      exit=0
eslint . --ext .ts,.vue               0 error / 3 warning（既有：ArchiveOverviewTab.vue）
vitest run                            95 files / 979 tests 全通过
vite build                            ✓ 裸跑
ruff check（改动文件）                 0
mypy（改动文件）                       12 errors / 5 files（**均为既有基线，零新增**）
pytest tests/test_phase157_*.py       16 passed
```

---

## 7. 手动验收

1. 教师：铃铛有未读 → 红点；点「全部已读」→ 红点消失
2. 通知面板 / 抽屉 / 通知中心里**不再出现** `maintenance_auto_submitted` 这类原文
3. 三处的行样式一致（未读圆点、类型 tag、两行截断）
4. 教师页签只剩「我维护中的档案」一个红色计数；0 与「已归档」都不显示
5. 学院：只有「待我审核」一个红点（项目档案**没有**红点）
6. 教研：「待我审核」+「项目档案（待配置）」两个红点；待配置为 0 时不显示
7. 所有 0 计数都不显示红点
8. 点一条 `ref_type=archive` 的通知 → 直接打开对应档案的详情抽屉
9. 点其它类型的通知 → 只变已读，不跳页

---

## 8. 不要做（本轮明确排除）

- 不要给「已归档 / 已提交 / 维护档案配置」加红色
- 不要恢复 0 红点
- 不要把铃铛的通知未读数与页签的待办计数**混成一个数**（两套数据、两套口径）
- 不要为每个页签各发一次全量列表请求（红点只走 `workbench-summary`）
- 不要硬猜 `maintenance_item` / `archive_task_item` 的路由
- 不要在 Phase 156 未提交的预览改动上直接叠（本轮基线是 `0ac3e4b`，工作树干净）
