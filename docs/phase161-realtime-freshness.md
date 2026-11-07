# Phase 161：全站预览单例 + 实时刷新统一失效层

> 基线 `8951566`（Phase 160 已部署）。**前端为主 + 1 处后端事件载荷**：
> 不改数据库、不加接口、不改权限判据。
> 依据《WorkBuddy 交办单：预览失效 + 实时更新差》（用户 2026-10-18）。

---

## 0. 两个根因（都已确认，不是猜测）

### 0.1 P0 · 点「预览」没有任何反应

`frontend/src/composables/usePdfPreview.ts` 把 `visible` / `title` / `src` /
`requestSeq` / `downloadFn` / `ownedBlobUrl` **全部定义在函数体内**：

```ts
// 修前
export function usePdfPreview() {
  const visible = ref(false)      // ← 每个调用方一套
  const src = ref('')
  let requestSeq = 0
  …
  return reactive({ visible, src, openPdfPreview, close, … })
}
```

而全站**只有一个** `<PdfPreviewDialog>`，挂在 `MainLayout` 上、绑的是
`MainLayout` 那一份返回值。各页面（`TaskCenterView` / `ArchiveEntryContent` /
`ArchiveHistoryTab` / `FormFillView` / `ArchivesView`）调
`usePdfPreview().openPdfPreview(...)` 改的是**自己**那一份 —— 弹窗永远不知道有人点了。

所以现场表现是「点了没反应，也不报错」：后端正常、转 PDF 也正常，
状态根本不在一个盒子里。

**验收口径**：页面树里点开 → 布局树的弹窗必须显示，且**页面卸载不能关掉它**。

### 0.2 P1 · 「实时更新差」（五个独立原因，逐个修）

| # | 现象 | 原因 |
|---|---|---|
| 1 | 别人改了，这页一直旧 | `task-center` 只订 `task-center` / `notifications`，没订 `archives` / `review-grants`；`ArchivesView` 教师分支**整块没订阅** |
| 2 | 启动那一小段时间的事件丢 | `await load()` **之后**才 `onRealtime(...)` —— 首屏在飞期间的事件没人接 |
| 3 | 切页签 / 从 keep-alive 回来还是旧数据 | 只重算红点，不重拉；`TaskCenterView` 连 `onActivated` 都没有 |
| 4 | 一轮写操作连打三四遍接口 | 事件 + 重连补拉 + 多主题各触发一次 `load()`，没有合并 |
| 5 | 被授权人自己收不到 | 后端 `review-grants` 事件只带 `college_id` / `department_id`，而 `event_visible_to` 对教师（SELF 范围）**只发点名事件** |

第 5 条是「改的那个人反而是唯一不知道的人」：超管给教师配好审核人，
教师自己的填报页仍显示「免审直通」，点提交才发现进了审核。

---

## 1. 修了什么

### 1.1 预览：状态提到模块作用域，全站一份

`usePdfPreview.ts` 重写为**模块级单例**：

```ts
// 修后
const visible = ref(false)      // ← 模块作用域，全站唯一
const title = ref('')
let requestSeq = 0
let ownedBlobUrl = ''

const preview = reactive({ visible, title, src, …, openPdfPreview, close, dispose })

export function usePdfPreview(): PdfPreviewController {
  return preview                  // 谁调都是同一份
}
```

配套三条约束（都有测试钉）：

1. **不在 composable 里挂 `onBeforeUnmount`** —— 单例之后它会绑在「第一个调用它的页面」上，
   那页一卸载就把全站预览清空。改为显式 `dispose()`，**只由 `MainLayout` 调一次**；
2. `__resetPdfPreviewForTest()` 供 vitest 复位（**不 revoke**，否则会污染「建了几个 URL」的断言）；
3. 回收仍只有三处：`close()` / `onDialogClosed()` / `dispose()`。

### 1.2 实时：新增统一查询失效层（`utils/realtimeQueries.ts`）

不再「每页各写一个 `onRealtime` + `load()`」，而把「这份数据依赖哪些主题」登记成 query：

```ts
const listQuery = defineRealtimeQuery<ArchivePagePayload>(uniqueQueryKey('archives:admin-list'), {
  topics: ['archives', 'review-grants'],   // 依赖什么 → 事件来了就标脏
  ttlMs: 30_000,
  load: () => searchArchives(...),          // 只发请求
  apply: (payload) => { rows.value = payload.items },  // 落地（受 seq 保护）
  onError: (err) => notifyError(...),
})
await listQuery.ensureFresh()   // 脏了 / 超 TTL / 从没加载过 → 才发请求
```

**六条语义**（`frontend/src/phase161RealtimeFreshness.spec.ts` 逐条钉）：

| # | 语义 | 为什么 |
|---|---|---|
| 1 | **注册即订阅**，且**一个主题全局一条** | 订阅早于首屏请求 → 启动窗口的事件不丢；`topicSubs` 去重 → N 个 query 不产生 N 条连接 |
| 2 | **不在屏只标脏** | 事件到达时只有 `active` 的 query 立刻刷，其余等 `ensureFresh()`；省请求、也不闪别人的空态 |
| 3 | **TTL 30 秒** | 30 秒内切回来直接用缓存（不转圈）；超时按后台刷新（保留旧数据） |
| 4 | **只认最后一次响应** | 每个 query 自带 `seq`；慢的老请求回来一律丢弃 |
| 5 | **失败不覆盖** | `data` 只在成功时替换，`errorText` 透出原文；首屏用 `loading`、后台用 `refreshing` |
| 6 | **一轮写操作合并** | 事件 + 重连补拉 + 多主题 → 250ms 内合并成一轮 flush，同一 query 只发一次 |
| 7 | **首次 ready 不补拉** | 首屏请求已经在飞 / 刚完成时，`__ready__` 只记录不 `invalidateAll`；第二次 ready（重连）才全部标脏、在屏补拉 |

**额外修的一条竞态**（实现过程中被 `DashboardView.spec` 抓出来的）：

> 请求**在飞期间**到达的事件，会被成功回调里的 `dirty = false` 抹掉。

修法：`refresh()` 开始时给「标脏次数」拍快照，成功时若计数器变了 ⇒ 这批结果**可能已过期**，
保留 `dirty` 并再排一轮合并刷新。没有它，「首屏加载中别人归档了档案」就是永久不更新。

### 1.3 迁移范围

| 页面 / 组件 | 改法 |
|---|---|
| `TaskCenterView.vue` | 审核表 → `reviewQuery`（topics 补齐 `archives` + `review-grants`）；三个子面板 → `defineRealtimeAction`；`onTabChange` 同步地址栏 + `refreshTab()`；`watch(route.query.tab)` 接深链；补 `onActivated` |
| `ArchivesView.vue` | 管理端列表 → `listQuery`；详情抽屉 → `detailAction`；`watch(route.query.archive_id)` 接通知深链；`watch(route.query.tab)` 映射到教师三页签；补 `onActivated`；**冷启动时 `onMounted` 也应用一次 `?tab=`**；管理端激活走 `ensureFresh()`（TTL）而不是每次强拉 |
| `TeacherArchiveTabs.vue` | 列表 / 审核人判定 → 两个 query；`defineExpose({ reload, setTab, refreshDot, refreshIfStale })` 供父级驱动；`refreshIfStale` 同时 ensure 列表与审核人 |
| `DashboardView.vue` | 整页收进 `homeQuery`（topics = `archives` / `review-grants` / `task-center` / `notifications`）；**首屏也走 `refresh()`**（否则在飞期间的事件被吞） |
| `FormFillView.vue` | 审核人判定 → `reviewersQuery`（收得到「我被授权了」） |
| `MainLayout.vue` | `onMounted` 调 `bindRealtimeQueries()`（全局只一次）；`onBeforeUnmount` 调 `pdfPreview.dispose()`；`PdfPreviewDialog` 必须接 `@update:visible="pdfPreview.close"`（否则关闭后 `visible` 仍是 true，第二次 open 不会重新显示） |

**未迁移**（老写法仍可用，只是没有统一合并 / TTL）：`NotificationsView`、
`OrgPermissionView`、`ReviewGrantsView`、`StatisticsView`、`NotificationBell`。
它们各自只订 1–2 个主题、页面量级小，本轮不扩大改动面（见 §5）。

### 1.4 后端：`review-grants` 事件点名到被授权人

`backend/app/services/review_grant_service.py`：

```python
async def _emit_review_grants(session, *, org_id, action, user_ids: Iterable[int] | None = None):
    queue_event(..., user_ids=frozenset(user_ids or ()))
```

三处写路径补上被授权人：`create_grant` → `(grantee_user_id,)`、
`update_grant` → `(grant.grantee_user_id,)`、`revoke_grant` → `(grantee_user_id,)`。
`create_grants_batch` 逐条委托 `create_grant`，因此批量授权自动覆盖。

⚠️ `revoke_grant` 里 `grantee_user_id` 必须在 `repo.soft_delete` **之前**取 ——
软删之后实体的 `grantee_user_id` 不再可读（测试用「软删即抹字段」的桩钉住）。

组织范围（`college_id` / `department_id`）**保持不变**：本室 / 本院管理员照样刷新。

---

## 2. 改动清单

| 层 | 文件 | 性质 |
|---|---|---|
| 前端 | `src/composables/usePdfPreview.ts` | 重写为模块单例 |
| 前端 | `src/utils/realtimeQueries.ts` | **新增**（查询失效层） |
| 前端 | `src/layouts/MainLayout.vue` | 挂 `bindRealtimeQueries()` / `dispose()` |
| 前端 | `src/views/TaskCenterView.vue` | 迁移 + 深链 + 页签按需刷新 |
| 前端 | `src/views/ArchivesView.vue` | 迁移 + 深链（`archive_id` / `tab`） |
| 前端 | `src/components/TeacherArchiveTabs.vue` | 迁移 + `defineExpose` |
| 前端 | `src/views/DashboardView.vue` | 迁移 + 首屏走查询层 |
| 前端 | `src/views/FormFillView.vue` | 迁移（审核人判定） |
| 前端 | `src/phase161PreviewSingleton.spec.ts` | **新增**（10 例） |
| 前端 | `src/phase161RealtimeFreshness.spec.ts` | **新增**（25 例） |
| 后端 | `app/services/review_grant_service.py` | 事件带 `user_ids` |
| 后端 | `tests/test_phase161_review_grant_naming.py` | **新增**（5 例） |
| 文档 | `docs/phase161-realtime-freshness.md` / `docs/decisions/DR-014-*.md` | 本文件 + 裁决 |

**被改动的旧 spec（4 个，只改夹具 / 锚点，不删断言）**：

| spec | 改了什么 | 为什么 |
|---|---|---|
| `phase155MaterialPreview.spec.ts` | `beforeEach` 加 `__resetPdfPreviewForTest()` | 单例状态跨用例泄漏（上一件的 `ownedBlobUrl` 在下一件开头被回收） |
| `phase158NewDot.spec.ts` | 源码守卫正则改匹配 `onTabChange → refreshTab → refreshDots` | 旧空壳 `function onTabChange(): void { refreshDots() }` 已删，口径未变 |
| `phase157NotificationAndDot.spec.ts` | 锚点从 `onRealtimeRefresh` / `offTaskCenter = onRealtime(...)` 改为「`apply` 里调 `refreshDots()`」 | 订阅方式变了，口径（数据落地后重算红点）不变 |
| `DashboardView.spec.ts` / `TeacherArchiveTabs.spec.ts` | `beforeEach` 加 `resetRealtimeQueries()` | 订阅表是模块单例，不清空则第二次挂载不再订阅 |

---

## 3. 怎么验证（门禁实值）

| 门禁 | 结果 |
|---|---|
| `pytest`（全量） | 2413 passed / 9 failed；9 条均为本机无 PostgreSQL 的 `ConnectionRefused` 既有基线；定向 `test_phase161_review_grant_naming.py` 5 passed |
| `ruff check` | 通过 |
| `mypy app` | **15 errors**，全部落在本批未改文件（既有）；`review_grant_service.py` 0 错 |
| `vue-tsc --noEmit` | **exit 0** |
| `eslint .` | **exit 0**（3 条 warning 在 `ArchiveOverviewTab.vue`，本批之前就有） |
| `vitest run` | **100 files / 1104 tests 全绿**（含收尾补丁 3 例） |
| `vite build` | **exit 0**，24.98s（chunk 体积警告是既有的） |

### 3.1 验收场景（手工 + 自动化对应）

| 场景 | 期望 | 自动化 |
|---|---|---|
| 任务中心 / 档案中心 / 填报页点「预览」 | 弹窗打开、标题=文件名、加载完显示 | `phase161PreviewSingleton.spec.ts` |
| 预览开着时切页 / 页面卸载 | 预览**不关** | 同上（`页面组件 unmount() 之后…`） |
| 连点两份材料（第一份慢） | 只显示第二份，迟到的不覆盖、不泄漏 blob | 同上（`迟到的第一份既不覆盖 src`） |
| 预览关闭后再打开 | 第二次仍能显示（不再因为单例 `visible` 停在 true 而失效） | 同上（`关闭后能再次打开`） |
| 别人归档了档案，任务中心开着不动 | 列表/红点在 250ms 内自己变 | `phase161RealtimeFreshness.spec.ts` §2 |
| 超管授权某教师为审核人 | 该教师**当场**收到（其余教师收不到） | `test_phase161_review_grant_naming.py` |
| 首次连接 ready | 不补拉（首屏请求已在飞 / 刚完成） | §2（`首次 ready 不重复拉；第二次（重连）才补拉`） |
| 断线重连 | 全部标脏，在屏的补拉一次 | 同上（第二次 ready） |
| 切走 5 秒再回来 | 直接用缓存，**不转圈** | §3（`刚加载过 → ensureFresh 不发请求`） |
| 从工作台点「待我审核」两次 | 页签切换（同路由只变 query） | §5（`watch(route.query.tab)` 守卫） |
| 冷启动打开 `/archives?tab=archived` | 教师直接落在「已归档」；管理端直接按 archived 筛选 | §5（`applyInitialRouteTab` 守卫） |
| 通知点进已打开的档案中心 | 详情抽屉打开（`?archive_id=`） | §5（`watch(route.query.archive_id)` 守卫） |

### 3.2 复核后的收尾补丁

| 项 | 修法 |
|---|---|
| 预览关闭后无法再打开 | `MainLayout` 接 `@update:visible="pdfPreview.close"`；`onDialogClosed()` 兜底 `visible=false`；新增「关闭后能再次打开」用例 |
| 冷启动 `?tab=` 不生效 | `ArchivesView.onMounted` 调 `applyInitialRouteTab()`：教师走 `setTab`，管理端映射 `advanced.status`；新增源码守卫 |
| 管理端 keep-alive 回来绕过 TTL | `refreshOnActivate()` 改走 `listQuery.ensureFresh()` / `detailAction.ensureFresh()` |
| 首次 ready 重复补拉 | `realtimeQueries` 记录 `hasSeenReady`：首次 ready 只 `invalidateAll({ skipRecent: true })`，第二次（重连）才完整补拉 |
| 教师审核人文案漏刷新 | `TeacherArchiveTabs.refreshIfStale()` 同时 ensure `itemsQuery` 与 `reviewersQuery` |
| 过度失效 | 收窄 `TaskCenterView` 三个 action 的主题；`ArchivesView.listQuery` 不再依赖 `review-grants`（只给 `detailAction`） |
| 点「修改 / 查看」后表单页被详情抽屉盖住 | 跳填报页前不再走 `canClose()` 的草稿放弃确认（`allowFormNavigation`）；导航成功（`router.push` 无 NavigationFailure）后 `emit('update:visible', false)` 关抽屉；被守卫取消则保持抽屉 |
| 保存并返回后详情抽屉没重新打开 | `ArchivesView` 的深链 watcher 依赖 **`route.path`** 而不是只看 `archive_id`：从填报页回 `/archives` 时 `archive_id` 不变、只有 path 变，必须重新 `openDetailById` |
| 教师被设为审核人 | 审核授权只列学院/教研室管理员；`_validate_grant_org` 拒绝 TEACHER；`UserSelect` 选定教研室后按 `DEPARTMENT_ADMIN` 过滤。存量教师授权不自动迁移，需在审核配置里删除 |
| 已归档文件「重新上传」绕过审核 | 移除文件材料行的 `⋯ → 重新上传文件`；只有空材料保留「上传文件」。`replaceMaterialFile` 仍只服务首份上传，不再是已有文件的日常入口 |
| 项目中心编辑 / 删除材料后跳到档案中心 | `openArchiveEntryForm` 增加 `return_path`；`ArchiveDetailDrawer` 由宿主传返回页；`MyMaintenancePanel` 传 `/task-center?tab=my-maintenance`，并用 `detail_tab` 与 `archive_id` 重新打开详情 |
| 「作废整个档案」文案易误解 | 统一为「撤销并作废档案」：撤销配置的同时作废档案；不再只写「作废」或只写「撤销」 |
| 归档后修改在审的项目档不进「已提交」 | `TeacherArchiveTabs` 的项目分支同时看 `archive_status === 'submitted'`；`pendingRows` 同步排除在审档案。后端 Phase 110 对 `ARCHIVE_AMEND` 不把材料 `draft` 同步为 `submitted`，前端必须按档案状态判 |

---

## 4. 不变式

1. **全站只有一个 `<PdfPreviewDialog>`**（`MainLayout`），页面里出现第二个即回归；
2. `usePdfPreview()` 不许在函数体内新建状态，也不许挂 `onBeforeUnmount`；
3. 一个实时主题**全局只有一条订阅**（`subscribedRealtimeTopics()` 可查）；
4. **事件不能让页面「自己记得订阅」** —— 新增页面一律 `defineRealtimeQuery` 声明 `topics`；
5. `review-grants` 事件必须点名 `grantee`（见 DR-014），组织范围照旧。

## 5. 已知边界 / 本轮没做

1. **`NotificationsView`、`OrgPermissionView`、`ReviewGrantsView`、`StatisticsView`、
   `NotificationBell` 仍是旧写法**（各自 `onRealtime` + 防抖）。它们没有「切页签后变旧」的问题，
   但**享受不到合并与 TTL**：一轮写操作仍可能多打一两次。后续要收，按同一套 `defineRealtimeQuery` 改即可。
2. **预览仍是「一次一份」**：连开两份时前一份被作废（不是多开标签页）。这是既有交互，未改。
3. **没有改动后端事件可见性规则**（`event_visible_to`）：本轮只补载荷，不放开 SELF 范围 ——
   组织广播仍然不发教师，避免「一人一推」的扇出风险。
4. **未部署**：本轮只到本地门禁，服务器上线另开一次（用户明确「做完别着急部署」）。
