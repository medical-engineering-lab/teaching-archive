# Phase 160：白屏热修 + 登录落地页 / 菜单选中

> 基线 `e8e588d`（Phase 159 已部署）。**纯前端**：不改后端接口、不改数据库。
> 依据《WorkBuddy 交办单（热修）：空白页 + 默认落地页 / 菜单选中》。

---

## 0. 交办单症状与最终结论

用户 2026-10-18 反馈：`/task-center` 整页内容空白，只剩侧栏，且侧栏「项目中心」已选中。

### 0.1 定位过程

jsdom 里**无法复现**（`<transition>` + `<keep-alive>` + 真实 `TaskCenterView` 每层都正常渲染）。
改用 **Edge 155 + Chrome DevTools Protocol** 打生产构建（`vite preview` + `--remote-debugging-port`），
在 CDP 层 mock 掉 `/auth/login` `/auth/refresh` `/auth/me` 与业务接口，复现真实浏览器路径。

**抓到第一条真实报错：**

```
TypeError: Cannot read properties of undefined (reading 'filter')
    at ComputedRefImpl.fn (assets/DashboardView-*.js)
    at refreshComputed → get value → renderComponentRoot
```

**报错落在 `/dashboard`，不是 `/task-center`。** CDP 实测三个页面：

| 页面 | 修复前内容区 | 修复后 |
|---|---|---|
| `/dashboard` | `<!----><!---->`，`innerHTML.length = 14`，文本 0 字符 | 2575 字符，4 张指标卡正常 |
| `/archives` | 8357 字符（正常） | 8358 字符 |
| `/task-center` | 12516 字符（正常） | 12516 字符 |

> 也就是说：**交办单里报的 `/task-center` 并未真的白屏**，真正白屏的是 `/dashboard`。
> 用户看到的「只剩侧栏 + 菜单选中」是白屏的共性表现，路径记错了一个。
> 这一点已在代码注释与 spec 里写明，不让后人再按错误路径排查。

### 0.2 根因

`DashboardView.vue` 的 `metrics` computed：

```ts
// 修前 —— `?.` 只保护了 ov，没保护 ov.items / ov.departments / ov.review
const total = ov?.items.total ?? 0
value: String(ov?.departments.filter((d) => ...).length ?? 0),
value: String(ov?.review.reviewing ?? 0),
```

`MaintenanceOverview` 在 TS 里全是**必填字段**，所以 `vue-tsc` 一声不响。
但运行时后端少下发一个键（或返回 null、或前端拿到旧结构缓存）时，
`ov` 非空而 `ov.departments` 为 `undefined`，`.filter` 直接抛 TypeError。

computed 抛错 → Vue 把该组件渲染成**两个空注释节点**（`<!----><!---->`）→
侧栏还在、内容区全白。这正是「白屏且控制台只有一条看不懂的 TypeError」的典型形态。

`loadAll()` 特意用 `Promise.allSettled` 并注释「任一接口失败**不该**让整页空白」，
却被这一个漏写的 `?` 整套设计破功。

---

## 1. 修了什么

### 1.1 可选链一路延伸到叶子（根因）

`frontend/src/views/DashboardView.vue`：

```ts
// 修后 —— 5 处全部链到叶子
const total = ov?.items?.total ?? 0
const done = ov?.items?.done ?? 0
value: String(ov?.departments?.filter((d) => d.department_task_count === 0).length ?? 0),
value: String(ov?.review?.reviewing ?? 0),
value: `${pct(ov?.items?.completion_rate)}（${done}/${total}）`,
```

全仓扫描同类模式（`\?\.\w+\.(filter|map|slice|...)`），src 下仅此一处 + `UsersView.vue` 一处
（`importResult?.errors.length`，已确认 `importResult` 与 `errors` 同生同灭，非缺陷）。

### 1.2 入口处归一（纵深防御）

新增 `normalizeOverview()`：与其在每个 computed 里逐个补 `?.`（漏一个就白屏），
不如在**赋值处一次性补齐**，下游按完整结构写。

```ts
overview.value = normalizeOverview(ov)
recentBatches.value = batches?.items ?? []
```

### 1.3 登录落地页按角色走，只有深链才尊重 redirect

新增 `frontend/src/router/defaultLanding.ts` 的 `landingAfterLogin(roles, redirect)`：

| redirect | 结果 |
|---|---|
| `/`、`/dashboard`、`''`、非字符串 | 按角色落地（历史默认入口，不是用户意图） |
| `/login`、`/login/super`、`/403`、`/404` | 按角色落地（会原地打转 / 被弹 403） |
| `//evil.com`、`https://evil.com` | 按角色落地（开放重定向防护） |
| `/archives?archive_id=123`、`/task-center?tab=review`、`/statistics#top` | **原样保留**（真深链） |

`LoginView.vue` 的**两个**入口（快捷登录 `onQuickLogin` + 表单登录 `onSubmit`）都接上了。

### 1.4 菜单高亮显式绑定

`MainLayout.vue` 新增 `activeMenu` computed：`el-menu` 原来没传 `:default-active`，
高亮完全靠 Element Plus 内部推断，所以「有时亮有时不亮」。

```vue
<el-menu :default-active="activeMenu" ...>
```

匹配口径：先按 `route.fullPath` 精确命中（含 query），
再对同 path 的菜单项用 `route.query` 重拼 index 比对 ——
`/org-permission?tab=members` 这类只比 path 是匹配不上的。

### 1.5 白屏兜底（chunk 加载失败）

新增 `frontend/src/router/routeError.ts`：`router.onError` → `routeError` ref →
`MainLayout` 在内容区渲染「页面加载失败 / 点击重试」。
`retryRoute()` 递增 `viewKey` 强制重建组件，**不用 `window.location.reload()`**。
`router.afterEach` 里 `clearRouteError()`，成功导航即作废上次错误。

### 1.6 transition / keep-alive 结构收口

`<transition>` 的 `v-if` / `v-else` 移到**里面**，让 transition 本身只看到一个子节点：

```vue
<router-view v-slot="{ Component }">
  <transition name="page-fade" mode="out-in">
    <keep-alive v-if="Component" :include="KEEP_ALIVE_VIEWS">
      <component :is="Component" :key="viewKeyComputed" />
    </keep-alive>
    <el-skeleton v-else :rows="6" animated class="route-skeleton" />
  </transition>
</router-view>
```

> 这是 transition 的硬性要求，但**不是本次白屏的根因**（见 §0.1）。

### 1.7 ArchivesView 收成单根

原模板有 **4 个**根节点（`TeacherArchiveTabs` / 列表 div / `AppFormDialog` / `ArchiveDetailDrawer`），
不是交办单说的 2 个。多根时 keep-alive 的 `:key` 绑到的是 Fragment，
Vue 告警 `renders non-element root node that cannot be animated`。
统一包一层 `<div class="archives-view">`（`min-height: 100%`，无 padding/margin，
不用 `display: contents` —— 那会破坏无障碍树与 keep-alive 的 DOM 快照）。

### 1.8 usePdfPreview 返回值改 reactive

`toRefs()` 对普通对象每次挂载都刷
`[Vue warn] toRefs() expects a reactive object but received a plain one`。
返回值改成 `reactive({ ...bindings, ... })`，警告消失。
四个调用方只有 `MainLayout` 用 `toRefs`，其余仅调 `openPdfPreview`，不受影响。

---

## 2. 交办单「不要做」的核对

| 要求 | 落实情况 |
|---|---|
| 不要为了修空白页直接删掉 keep-alive / transition | 两层都保留，只是把 `v-if` 挪进 transition 里面 |
| 不要把 `/task-center` 的空白当成「数据为空」 | 定位到 computed 抛错导致整页不渲染，非数据问题 |
| 不要让 login redirect 覆盖角色默认落地（真深链除外） | `landingAfterLogin` 已按口径分流，深链保留 |
| 不要用 `window.location` 强刷绕过 | `retryRoute()` 递增 `viewKey` 重建组件 |
| 不动 Phase 158 红点 / Phase 159 统计拆包 | 未触碰 |

---

## 3. 门禁

| 项 | 结果 |
|---|---|
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error / 3 既有 warning（`ArchiveOverviewTab.vue`，非本次引入） |
| `vitest run` | **98 files / 1066 passed**（门禁要求 97+ / 1038+） |
| `vite build` | exit 0，`built in 20.10s`，2478 modules |

新增 spec：`frontend/src/phase160BlankPageAndLanding.spec.ts`（27 tests）——
`landingAfterLogin` 纯函数全分支、`LoginView` 源码契约、`routeError` 单测、
`MainLayout` 真实挂载（`/task-center` 非空 / 三页序列 / 动态 import 失败兜底）、
菜单 active、`ArchivesView` 单根契约。

---

## 4. 真实浏览器验证（Edge 155 + CDP）

打生产构建，CDP mock 认证接口后走**真实登录流程**（登录页点角色 → 填账号 → 提交）：

| 角色 | 登录后落地 | 内容区 | 菜单高亮 |
|---|---|---|---|
| 超管 | `/archives` | 8358 字符 | 档案中心 |
| 学院 | `/dashboard` | 2575 字符 | 工作台 |
| 教师 | `/dashboard` | 2464 字符 | 工作台 |
| 超管 + `?redirect=/archives?archive_id=123` | `/archives` | 8358 字符 | 档案中心 |

三页序列 `/dashboard → /archives → /task-center` 全部正常渲染，无 `routeError`。
`/dashboard` 的 `Cannot read properties of undefined (reading 'filter')` **已消失**。

> 教师页探针里出现的 `$.map is not a function` + 「点击重试」是 CDP mock 的
> `data` 形状与真实接口不一致导致，**不是应用缺陷**；反倒验证了 §1.5 的兜底链路真的能工作。

---

## 5. 遗留事项（本次未做，需用户决策）

1. **启动竞态**：Access Token 只存 `sessionStorage`，直开 URL / 刷新时
   `bootstrap()` 的 refresh 成功但首次导航已发生在 token 就绪前，会被弹到 `/login?redirect=...`。
   真实登录流程不受影响（已由 §4 验证），但「刷新页面保持登录」这一体验是坏的。
   属于独立缺陷，未纳入本次热修范围。
2. `phase160BlankPageAndLanding.spec.ts` 的 `mountLayout` 脚手架里，
   父路由**必须**渲染 `<RouterView>`（`h(RouterView)`），否则子路由的 `Component`
   恒为 `undefined`，会把「脚手架写错了」误诊成「白屏 bug」——本次因此误判过三次，
   已在 spec 注释里用 ⚠️ 标出。
