/**
 * Phase 159：导航「跟手感」+ 工作台骨架的契约用例。
 *
 * ```text
 * 导航      菜单 hover 预取（只一次）、进度条起止、keep-alive 白名单、页面过渡
 * 工作台    首次不出 0、一次就绪、空态一行灰字、指标卡最多 5 张
 * 拆包      Statistics 不再静态引 ECharts、vite 里有 manualChunks
 * ```
 *
 * 说明：`MainLayout` / `DashboardView` 都依赖 SSE / 路由 / 大量 API，整页 mount
 * 的成本远大于收益；这里对**会漂的口径**做源码契约断言，
 * 对**纯函数**（loaders / progress）做真单测。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  isPrefetched,
  loaderFor,
  normalizeLoaderPath,
  prefetchRoute,
  resetPrefetchState,
  routeLoaders,
} from '@/router/loaders'
import {
  beginRouteProgress,
  endRouteProgress,
  PROGRESS_DELAY_MS,
  progressValue,
  progressVisible,
  resetRouteProgress,
} from '@/router/progress'

const SRC = (rel: string) => readFileSync(resolve(process.cwd(), 'src', rel), 'utf-8')
const ROOT = (rel: string) => readFileSync(resolve(process.cwd(), rel), 'utf-8')

/* ------------------------------------------------------------ 路由 loader */

describe('router/loaders：路由与预取共用同一批 loader', () => {
  beforeEach(() => resetPrefetchState())

  it('路径规范化：去 query / hash / 末尾斜杠', () => {
    expect(normalizeLoaderPath('/org-permission?tab=members')).toBe('/org-permission')
    expect(normalizeLoaderPath('/archives#top')).toBe('/archives')
    expect(normalizeLoaderPath('/task-center/')).toBe('/task-center')
    expect(normalizeLoaderPath('')).toBe('')
  })

  it('认识的路径返回 loader，不认识（redirect / 深链）返回 null', () => {
    expect(loaderFor('/dashboard')).toBeTypeOf('function')
    expect(loaderFor('/task-center?tab=review')).toBeTypeOf('function')
    expect(loaderFor('/roles')).toBeNull()
    expect(loaderFor('/forms/instances/12')).toBeNull()
  })

  it('**只预取白名单里的页面**（不预取全部路由）', () => {
    const keys = Object.keys(routeLoaders)
    // 登录页 / 在线填报 / 详情页都不该在预取表里
    expect(keys).not.toContain('/login')
    expect(keys).not.toContain('/forms/instances/:instanceId')
    expect(keys.every((k) => k.startsWith('/'))).toBe(true)
    // 上限守住：菜单最多 6 项，预取表不该无限膨胀
    expect(keys.length).toBeLessThanOrEqual(12)
  })

  it('同一个路径只预取一次（第二次返回同一个 Promise，不重复请求）', () => {
    const first = prefetchRoute('/dashboard')
    const second = prefetchRoute('/dashboard')
    expect(first).toBe(second)
    expect(isPrefetched('/dashboard')).toBe(true)
  })

  it('带 query 的菜单 index 也能命中（不会因为 ?tab= 漏掉）', () => {
    prefetchRoute('/org-permission?tab=members')
    expect(isPrefetched('/org-permission')).toBe(true)
  })

  it('未知路径静默返回 undefined（不抛错，不影响菜单）', () => {
    expect(prefetchRoute('/nope')).toBeUndefined()
    expect(prefetchRoute(null)).toBeUndefined()
  })

  it('预取失败被吞掉（纯优化，不能把页面搞崩）', async () => {
    const original = routeLoaders['/dashboard']
    routeLoaders['/dashboard'] = () => Promise.reject(new Error('chunk 404'))
    await expect(prefetchRoute('/dashboard')).resolves.toBeUndefined()
    routeLoaders['/dashboard'] = original
    resetPrefetchState()
  })
})

/* ------------------------------------------------------------ 进度条 */

describe('router/progress：延迟露面、不假装 100%', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    resetRouteProgress()
  })
  afterEach(() => {
    resetRouteProgress()
    vi.useRealTimers()
  })

  it('开始导航后 80ms 内**不显示**（快导航不闪）', () => {
    beginRouteProgress()
    expect(progressVisible.value).toBe(false)
    vi.advanceTimersByTime(PROGRESS_DELAY_MS - 1)
    expect(progressVisible.value).toBe(false)
    vi.advanceTimersByTime(2)
    expect(progressVisible.value).toBe(true)
  })

  it('爬升到 90% 就停（剩下的等真正结束）', () => {
    beginRouteProgress()
    vi.advanceTimersByTime(5000)
    expect(progressValue.value).toBeGreaterThan(0.5)
    expect(progressValue.value).toBeLessThanOrEqual(0.9)
  })

  it('结束时先到 100% 再淡出，200ms 后归零', () => {
    beginRouteProgress()
    vi.advanceTimersByTime(200)
    expect(progressVisible.value).toBe(true)
    endRouteProgress()
    expect(progressValue.value).toBe(1)
    expect(progressVisible.value).toBe(true)
    vi.advanceTimersByTime(200)
    expect(progressVisible.value).toBe(false)
    expect(progressValue.value).toBe(0)
  })

  it('快导航（不到 80ms 就结束）不留任何痕迹', () => {
    beginRouteProgress()
    vi.advanceTimersByTime(20)
    endRouteProgress()
    expect(progressVisible.value).toBe(false)
    expect(progressValue.value).toBe(0)
    // 即使继续推进时间，也不会突然冒出来
    vi.advanceTimersByTime(500)
    expect(progressVisible.value).toBe(false)
  })
})

/* ------------------------------------------------------------ 布局契约 */

describe('MainLayout：预取 / 进度条 / keep-alive / 过渡', () => {
  const LAYOUT = SRC('layouts/MainLayout.vue')

  it('菜单 hover / focus / touch 都触发预取', () => {
    expect(LAYOUT).toContain('@mouseenter="onMenuIntent(')
    expect(LAYOUT).toContain('@focus="onMenuIntent(')
    expect(LAYOUT).toContain('@touchstart.passive="onMenuIntent(')
  })

  it('空闲预取只取前两个菜单，不预取全部', () => {
    expect(LAYOUT).toContain('prefetchLikelyPages(menus.value.slice(0, 2)')
  })

  it('挂了进度条组件', () => {
    expect(LAYOUT).toContain('<RouteProgress />')
  })

  it('keep-alive 只缓存三个列表页，且 include 用的是组件 name', () => {
    // Phase 160 热修：`v-if="Component"` 移到了 keep-alive 上（见下一条的说明），
    // 所以这里不能再匹配裸的 `<keep-alive :include=...>`，要认新写法。
    expect(LAYOUT).toContain('<keep-alive v-if="Component" :include="KEEP_ALIVE_VIEWS">')
    expect(LAYOUT).toContain("'DashboardView'")
    expect(LAYOUT).toContain("'ArchivesView'")
    expect(LAYOUT).toContain("'TaskCenterView'")
    // 三个视图必须真的导出这个 name（否则 include 静默失效）
    for (const file of ['DashboardView', 'ArchivesView', 'TaskCenterView']) {
      expect(SRC(`views/${file}.vue`), `${file} 缺少 defineOptions({ name })`).toContain(
        `defineOptions({ name: '${file}' })`,
      )
    }
  })

  /**
   * Phase 160 热修（交办单 P0 §1.2 的焊点）：`<transition>` 必须拿到**唯一的元素子节点**。
   *
   * ⚠️ 曾经的写法是 `v-if` 在 `transition` **外面**：
   * ```vue
   * <router-view v-slot="{ Component }">
   *   <template v-if="Component"><transition ...>...</transition></template>
   *   <el-skeleton v-else ... />
   * </router-view>
   * ```
   * 编译出来是「注释占位 + Fragment」，`mode="out-in"` 拿不到进入/离开的 vnode，
   * keep-alive 内部塌缩成空 `div` —— 侧栏还在、内容区空白。
   * 正确写法：`v-if` / `v-else` 一律放 `transition` **里面**。
   */
  it('transition 的直接子节点只有 keep-alive / skeleton（v-if 不在外层）', () => {
    const start = LAYOUT.indexOf('<transition name="page-fade"')
    expect(start).toBeGreaterThan(-1)
    const block = LAYOUT.slice(start, LAYOUT.indexOf('</transition>', start))
    // v-if 必须挂在 keep-alive 上，而不是外层 template
    expect(block).toContain('<keep-alive v-if="Component"')
    expect(block).toContain('<el-skeleton v-else')
    // transition 与 router-view 之间不能夹 v-if（那会让 transition 收到两个子节点）。
    // ⚠️ 必须先剥掉 HTML 注释再比 —— 注释里为了说明「曾经的错误写法」会提到 v-if，
    //    不剥就等于拿说明文字当代码，自己误判自己。
    const rvStart = LAYOUT.indexOf('<router-view v-slot')
    const between = LAYOUT.slice(rvStart, start).replace(/<!--[\s\S]*?-->/g, '')
    expect(between).not.toContain('v-if')
  })

  it('**不缓存**在线填报 / 通知页', () => {
    expect(LAYOUT).not.toContain("'FormFillView'")
    expect(LAYOUT).not.toContain("'NotificationsView'")
    expect(LAYOUT).not.toContain("'LoginView'")
  })

  it('过渡只有淡入，100–120ms，不做位移', () => {
    expect(LAYOUT).toContain('name="page-fade"')
    expect(LAYOUT).toMatch(/\.page-fade-enter-active[\s\S]{0,120}transition:\s*opacity 1[0-2]0ms/)
    expect(LAYOUT).not.toMatch(/page-fade[\s\S]{0,200}translate[XY]/)
  })

  it('菜单 active 是左侧 3px 竖条 + 浅背景（不是整块重蓝）', () => {
    expect(LAYOUT).toMatch(/\.el-menu-item\.is-active\)::before[\s\S]{0,200}width:\s*3px/)
  })
})

describe('router/index：进度条挂点', () => {
  const ROUTER = SRC('router/index.ts')

  it('所有主壳页面都走 routeLoaders（不再各写一遍动态 import）', () => {
    for (const key of [
      'dashboard',
      'archives',
      'task-center',
      'statistics',
      'org-permission',
      'config-center',
    ]) {
      expect(ROUTER, `/${key} 未走 loaders`).toContain(`routeLoaders['/${key}']`)
    }
    // 在线填报仍然自带动态 import（它不进预取白名单）
    expect(ROUTER).toContain("component: () => import('@/views/FormFillView.vue')")
  })

  it('beginRouteProgress 真的被 beforeEach 调用（不只是 import）', () => {
    // ⚠️ Phase 159 收尾踩过：`import` 了但没在任何 hook 里调用，条永远不出现，
    // 而「toContain('beginRouteProgress')」照样通过 —— 断言必须落到「调用点」。
    expect(ROUTER).toMatch(/beginRouteProgress\(\)/)
    const beginCallSites = ROUTER.split('\n')
      .map((line, idx) => ({ line: line.trim(), idx }))
      .filter((it) => it.line.startsWith('beginRouteProgress()'))
    expect(beginCallSites).toHaveLength(1)
    // 调用点在 beforeEach 之后、afterEach 之前
    const beginAt = beginCallSites[0].idx
    const lines = ROUTER.split('\n')
    const beforeAt = lines.findIndex((line) => line.includes('router.beforeEach'))
    const afterAt = lines.findIndex((line) => line.includes('router.afterEach'))
    expect(beforeAt).toBeGreaterThan(-1)
    expect(afterAt).toBeGreaterThan(-1)
    expect(beginAt).toBeGreaterThan(beforeAt)
    expect(beginAt).toBeLessThan(afterAt)
  })

  it('同路由只变 query 不起条（筛选/翻页不闪进度条）', () => {
    expect(ROUTER).toContain('router.beforeEach((to, from) =>')
    expect(ROUTER).toContain('to.name !== from.name')
  })

  it('afterEach / onError 都会收条', () => {
    expect(ROUTER).toContain('endRouteProgress')
    expect(ROUTER).toContain('router.afterEach')
    expect(ROUTER).toContain('router.onError')
  })
})

/* ------------------------------------------------------------ 工作台骨架 */

describe('DashboardView：一次性就绪、空态一行字', () => {
  const VIEW = SRC('views/DashboardView.vue')

  it('用 allSettled 汇总后统一 ready（不分批冒）', () => {
    expect(VIEW).toContain('Promise.allSettled')
    expect(VIEW).toContain('ready.value = true')
  })

  it('刷新时保留旧数据，只置 refreshing（不整页转圈、不白屏）', () => {
    expect(VIEW).toContain('refreshing.value = true')
    expect(VIEW).not.toContain('v-loading=')
    // keep-alive 回来后按 TTL 决定是否刷新
    expect(VIEW).toContain('onActivated')
    expect(VIEW).toContain('STALE_MS')
  })

  it('刷新失败保留旧数据 + 可重试', () => {
    expect(VIEW).toContain('refreshError')
    expect(VIEW).toContain('@click="retry"')
  })

  it('指标条最多 5 张（学院 4 / 教师 4 / 教研 3）', () => {
    const metricCardUses = VIEW.match(/<MetricCard/g) ?? []
    expect(metricCardUses).toHaveLength(1) // v-for 一张模板
    expect(VIEW).toContain('v-for="metric in metrics"')
  })

  it('学院完成率带解释（已完成/总数）', () => {
    // Phase 160 热修：`ov?.items.completion_rate` → `ov?.items?.completion_rate`。
    // 早先那版只保护了 `ov`：后端少下发 `items`（或返回 null）时照样抛
    // `Cannot read properties of undefined (reading 'completion_rate')`，
    // computed 崩掉 → Vue 把整页渲染成 `<!----><!---->`，**就是白屏**。
    // 所以这里同时断言「可选链一路延伸到叶子」。
    expect(VIEW).toContain('pct(ov?.items?.completion_rate)')
    expect(VIEW).not.toContain('pct(ov?.items.completion_rate)')
    // 模板串（注释里也写了同样的表达式，用 `` `${pct(` 定位真实代码行）
    expect(VIEW).toMatch(/value:\s*`\$\{pct\(ov\?\.items\?\.completion_rate\)\}（\$\{done\}\/\$\{total\}）`/)
    // items / departments / review 三处都要链到叶子（Phase 160 五处隐患的焊点）
    expect(VIEW).toContain('ov?.items?.total ?? 0')
    expect(VIEW).toContain('ov?.items?.done ?? 0')
    expect(VIEW).toContain('ov?.departments?.filter(')
    expect(VIEW).toContain('ov?.review?.reviewing ?? 0')
    // 入口处还要归一一次：TS 里的必填字段运行时可能整个缺
    expect(VIEW).toContain('function normalizeOverview(')
  })
})

/* ------------------------------------------------------------ 拆包 */

describe('Statistics：ECharts 不进首屏', () => {
  const STATS = SRC('views/StatisticsView.vue')
  const VITE = ROOT('vite.config.ts')

  it('EChart 是 defineAsyncComponent，不是静态 import', () => {
    expect(STATS).toContain("const EChart = defineAsyncComponent(() => import('@/components/EChart.vue'))")
    // 只认**行首**的静态 import（文件头注释里有反例说明）
    const staticImport = STATS.split('\n').filter(
      (line) => /^import\s+EChart\s+from/.test(line.trim()),
    )
    expect(staticImport).toEqual([])
  })

  it('只留 `import type { EChartsOption }`（编译后消失）', () => {
    expect(STATS).toContain("import type { EChartsOption } from 'echarts'")
    expect(STATS).not.toMatch(/^import\s+\*\s+as\s+echarts/m)
  })

  it('vite 把 echarts / zrender 单独拆成 vendor', () => {
    expect(VITE).toContain('manualChunks')
    expect(VITE).toContain("node_modules/echarts")
    expect(VITE).toContain("node_modules/zrender")
    expect(VITE).toContain("return 'vendor-echarts'")
  })
})
