# Phase 159：工作台「自然感」+ 导航「跟手感」

> 基线 `7148ab7`（Phase 158）。**纯前端**：不改后端接口、不改数据库、不关懒加载。

---

## 0. 要解决的症状

用户 2026-10-18 反馈（原话归并）：

| 症状 | 真实成因 |
|---|---|
| 指标卡先显示 `0`，接口回来跳到 3/8/1 | `cards` 在数据未到时是 `[]`，`v-loading` 遮罩之下**模板照样渲染了 0** |
| 指标 / 列表 / 通知分批出现，页面高度来回跳 | 每个 `loadXxx()` 各自 `await`、各自赋值，谁先回来谁先渲染 |
| 数据少时大片空白 | 指标卡 `min-height: 132px`、列表卡 `max-height: 260px`，两条记录也占满 |
| 四张「最近 XX」卡职责重复 | 最近提交 / 归档 / 待审 / 下发各占一卡，大半是「暂无记录」 |
| 切走再回来整页重新挂载 + 重新请求 | 无 keep-alive，`onMounted` 每次都跑 |
| 菜单点击「顿一下」 | 全懒加载 + 无预取 + 无进度反馈，`StatisticsView` 单块约 1MB |

---

## 1. 工作台新结构

```text
┌────────────────────────────────────────────────────────────┐
│ ① 指标条：4–5 张（92px），整卡可点                          │
├──────────────────────────────────┬─────────────────────────┤
│ ② 待我处理（flex 2）              │ ③ 未读通知（flex 1）     │
│    最多 5 条，40px/行             │    最多 5 条，40px/行    │
├──────────────────────────────────┴─────────────────────────┤
│ ④ 最近动态（整行一张卡，Tab 切换，最多 5 条）               │
└────────────────────────────────────────────────────────────┘
```

### 1.1 各角色指标

| 端 | 指标 | 副信息 |
|---|---|---|
| 教师 | 待维护 / 即将到期(7天) / 已提交 / 已归档 | 去填报 · 看提交记录 · 看已归档 |
| 教研 | 待我审核 / 我维护的档案 / 已归档 | 去处理 · 去维护 · 看归档 |
| 学院 | 进行中项目 / 待落实教研室 / 待我审核 / 学院维护完成率 | 查看项目档案 · 去统计分析 · 去处理 |

**学院完成率必须带解释**：`5%（1/20）`，只给百分比没人知道分母是什么。

> 教研端**不显示**「待配置项目」：`/maintenance/overview` 是学院口径，
> 教研没有这个数。宁可少一张卡，也不要显示一个与旁边数字互相矛盾的假 0。

### 1.2 各角色「待我处理」

| 端 | 内容 |
|---|---|
| 教师 | `pending / draft / rejected` 的维护项 Top 5（逾期 / 即将到期 / 待填报） |
| 教研 | 待审核（任务项 + 档案）Top 5 |
| 学院 | 待审核 Top 5 + 尚未落实承接的教研室 |

### 1.3 各角色「最近动态」Tab

| 端 | Tab |
|---|---|
| 教师 | 最近提交 / 最近归档 |
| 教研 | 最近提交 / 最近归档 / 最近生成配置 |
| 学院 | 最近下发项目 / 最近归档 |

---

## 2. 加载节奏（消除「先 0 后跳 / 分批冒」）

```ts
const ready = ref(false)        // false → 整页同尺寸骨架，不渲染任何数字
const refreshing = ref(false)   // true → 只轻微降透明，不清空
const refreshError = ref('')    // 失败保留旧数据 + 一行可重试
```

1. **一次拉齐**：`loadAll()` 里 `Promise.allSettled([loadRoleData()])`，
   全部结束才 `ready = true`，整体 120ms 淡入。
2. **失败不空白**：用 `allSettled` 而非 `all` —— 某个接口挂了不该让整页不可用；
   `ready` 仍置真（页面结构照常），顶部一行「刷新失败，点击重试」。
3. **刷新不清空**：有旧数据时只置 `refreshing`，**删除 `v-loading` 整页转圈**。
4. **keep-alive 回来按 TTL**：`onActivated` 里 `Date.now() - lastLoadedAt < 30s` 就完全不请求。

### 骨架尺寸必须等于真实内容

| 元素 | 真实 | 骨架 |
|---|---|---|
| 指标卡 | 92px | 92px |
| 列表行 | 40px | 40px |
| 空态 | 40px | — |

尺寸对不上就会出现「加载完成后高度跳一下」—— 那正是 CLS。

---

## 3. 视觉规则

| 项 | 规则 |
|---|---|
| 卡片 | 1px `#EBEEF5` + 8px 圆角，**无阴影** |
| 间距 | 卡片间 12px |
| 指标数字 | 28px / 600 / `tabular-nums`（等宽数字，跳动时不抖） |
| 标签 | 12px 灰 `#909399` |
| 列表行 | 40px；标题 13px；副信息 12px 灰 |
| 空态 | 一行灰字 + 文字 CTA，**禁止 `el-empty`** |
| 状态色 | 只给 tag 上色，整卡不染色 |
| 动画 | 100–120ms opacity；**没有位移/缩放** |

`tabular-nums` 是个容易漏的细节：默认比例数字里 `1` 比 `8` 窄，
从「1 条」变「8 条」时标签宽度会变、旁边元素跟着挪。

---

## 4. 导航跟手感

### 4.1 路由 loader 唯一真源（`router/loaders.ts`）

```text
改前：router 里写 component: () => import('@/views/X.vue')，
      MainLayout 想预取就得把 import 再写一遍 → 路径一改就漂。
改后：loaders.ts 导出 routeLoaders，路由表与预取共用同一批函数。
```

- **仍然是动态 import**（懒加载没关），预取只是「提前调用同一个函数」；
- `prefetchRoute()` 内部 Set 去重 + 进行中 Promise 复用 → 鼠标划过 3 个菜单只发 3 个请求；
- 失败一律吞掉（纯优化，不能把页面搞崩）；
- 路径规范化去 query/hash/末尾斜杠（菜单 index 有 `/org-permission?tab=members`）。

**只预取白名单**（10 个页面），不预取 `/login`、`/forms/instances/:id`、兜底路由。

### 4.2 顶部进度条

```
beforeEach 末尾（已确定放行，return true 之前）  → beginRouteProgress()
afterEach / onError                              → endRouteProgress()
```

- **只在「真正放行」时起条**：`beforeEach` 里前面几个分支全是重定向（未登录跳登录、
  无角色跳 403、超管落地页改写、越权跳 403），那几轮并不渲染新页面 ——
  若在那里起条，就是「闪一下又不走」，比不做还闹心。故 `begin` 放在最后一个
  `return true` 之前，前面所有 `return { ... }` 分支直接跳过。
- **延迟 80ms 才露面**：预取过的页面 100ms 内就切完，早显示只是「闪一下」；
- 爬升到 **90% 停住**，剩下 10% 等真正结束（不假装提前完成）；
- 结束后 100% → 200ms 后淡出 → 归零；
- **同路由只变 query 不起条**：`begin` 外面包了
  `if (to.name !== from.name || to.path !== from.path)`，
  `beforeEach` 也因此需要 `(to, from)` 两个参数；
- `position: fixed` 2px，`pointer-events: none`，不占位不遮挡。

> ⚠️ 收尾时踩过：`beginRouteProgress` 一度**只 import、没有任何 hook 调用它**，
> 条永远不出现，而源码契约断言「文件里含 `beginRouteProgress`」照样通过。
> 现断言改为「恰好一处 `beginRouteProgress()` 调用，且落在 `beforeEach` 与 `afterEach` 之间」。

### 4.3 keep-alive + 过渡

```vue
<router-view v-slot="{ Component, route }">
  <transition name="page-fade" mode="out-in">
    <keep-alive :include="KEEP_ALIVE_VIEWS">
      <component :is="Component" :key="route.name" />
    </keep-alive>
  </transition>
</router-view>
```

| 缓存 | 不缓存 |
|---|---|
| `DashboardView` / `ArchivesView` / `TaskCenterView` | `FormFillView`（草稿必须每次干净重建） |
| | `LoginView`（不在本壳内） |
| | `NotificationsView`（未读语义，重新拉才对） |

⚠️ **`include` 匹配的是组件 name**。`<script setup>` 默认按文件名推断，
但推断规则随构建配置变 —— 三个视图都**显式**写了
`defineOptions({ name: 'XxxView' })`，并由 spec 守着。漏写不会报错，只会静默变慢。

`:key` 用 `route.name`（不是 `route.fullPath`）：同页只变 query 时**不重建组件**，
否则每点一次筛选整页闪一遍。

### 4.4 菜单视觉

| 状态 | 表现 |
|---|---|
| hover | 背景 `#F5F7FA`，120ms 过渡 |
| active | 左侧 3px 品牌色竖条 + `#ECF5FF` 浅背景（**不整块重蓝**） |
| `:active` 按下 | `#EBEEF5`，给指尖即时反馈 |

---

## 5. Statistics 拆包

| | 改前 | 改后 |
|---|---|---|
| `StatisticsView` chunk | 1,047.43 kB（gzip 348.09） | **11.94 kB（gzip 4.61）** |
| `vendor-echarts` | —（并进上面那块） | 1,034.91 kB（gzip 343.41），**不进首屏** |
| `EChart` | 静态 import | 0.69 kB，`defineAsyncComponent` |

- `StatisticsView` 里 `const EChart = defineAsyncComponent(() => import('@/components/EChart.vue'))`
- 只保留 `import type { EChartsOption }`（**纯类型**，编译后消失）
- `vite.config` 的 `manualChunks` 把 `echarts` + `zrender` 单独成块

⚠️ 千万别改成运行时 `import EChartsOption` / 静态引 `EChart` —— 会把 1MB 又拽回这个 chunk。

---

## 6. 测试

| 文件 | 覆盖 |
|---|---|
| `phase159NavFeels.spec.ts`（新增） | loader 规范化/去重/白名单/失败降级；进度条 80ms 延迟、90% 上限、快导航无痕；MainLayout 预取三事件、keep-alive 白名单、过渡无位移；router 挂点；工作台 allSettled / 无 v-loading / 完成率带分母；ECharts 非静态引 |
| `phase143DashboardLayout.spec.ts`（按新口径重写） | 保留「入口去重 / 通知只留未读 / 最多 5 条 / 空态一行灰字」；版式断言改 92px、flex 2/3+1/3、单张 Tab 卡 |
| `DashboardView.spec.ts`（**未改**） | 挂载即加载 / task-center 重跑 / 通道就绪补拉 —— 与版式无关，原样保留 |

---

## 7. 门禁与实测

```text
vue-tsc --noEmit    exit=0
eslint src          exit=0       0 error
vitest run          97 files / 1036 passed
vite build          ✓ built in 20.80s
```

---

## 8. 明确不做

1. 不改后端接口 / 数据库（工作台数据全部沿用既有 API）；
2. 不关闭路由懒加载（预取 ≠ 打包进主包）；
3. 不 keep-alive 在线填报页（草稿状态必须干净重建）；
4. 不加超过 200ms 的页面动画（全部 100–120ms）；
5. 不预取全部路由（白名单 10 个，空闲预取只取当前角色前 2 个菜单）；
6. 不恢复重复入口（Phase 143 的去重结论继续有效）；
7. 不用重定向 / 管道跑 build。
