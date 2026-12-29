/**
 * 路由组件 loader 映射（Phase 159「导航跟手感」）。
 *
 * ```text
 * 问题：router/index.ts 里每处都写 `component: () => import('@/views/X.vue')`，
 *      菜单（MainLayout）根本拿不到这个函数 —— 想在 hover 时预取就得把 import 再写一遍，
 *      写两遍必然漂（改了路径只改一处）。
 * 做法：把「路径 → loader」集中到本文件，路由表与菜单预取**共用同一批函数**。
 *      同一个 loader 被调用多次也只会请求一次（ESM 模块缓存），这里再加一个 Set 去重，
 *      纯粹是为了让意图显式、并且能直接单测。
 * ```
 *
 * ⚠️ 仍然是**动态 import**（懒加载没关，见 `docs/phase159-dashboard-and-nav.md` §4）：
 * 预取只是「提前调用这个函数」，不是把页面打进主包。
 */

/** 路由 `meta.title` → 预取用的键；与 `menuMatrix` 里的 `index` 去掉 query 后一致。 */
export type RouteLoaderKey =
  | '/dashboard'
  | '/archives'
  | '/archive-check'
  | '/archive-check/stats'
  | '/backup'
  | '/task-center'
  | '/statistics'
  | '/org-permission'
  | '/config-center'
  | '/system/configs'
  | '/logs'
  | '/notifications'
  | '/profile'

/**
 * 允许预取的页面（**只这几个**）。
 *
 * 「不预取全部路由」是硬约束：登录页 / 400 系 / 在线填报 / 详情页预取毫无意义，
 * 只会白白多下载几个 chunk。
 */
export const routeLoaders: Record<RouteLoaderKey, () => Promise<unknown>> = {
  '/dashboard': () => import('@/views/DashboardView.vue'),
  '/archives': () => import('@/views/ArchivesView.vue'),
  '/archive-check': () => import('@/views/ArchiveCheckView.vue'),
  '/archive-check/stats': () => import('@/views/ArchiveCheckStatsView.vue'),
  '/backup': () => import('@/views/BackupView.vue'),
  '/task-center': () => import('@/views/TaskCenterView.vue'),
  '/statistics': () => import('@/views/StatisticsView.vue'),
  '/org-permission': () => import('@/views/OrgPermissionView.vue'),
  '/config-center': () => import('@/views/ConfigCenterView.vue'),
  '/system/configs': () => import('@/views/SystemConfigsView.vue'),
  '/logs': () => import('@/views/LogsView.vue'),
  '/notifications': () => import('@/views/NotificationsView.vue'),
  '/profile': () => import('@/views/ProfileView.vue'),
}

/** 已发起过的预取（loader 自身的模块缓存已经兜底，这层是为了「只调用一次」可断言）。 */
const prefetched = new Set<string>()
/** 进行中的请求（失败后允许重试，所以只在成功/失败结束时移除）。 */
const inflight = new Map<string, Promise<unknown>>()

/**
 * 把任意「菜单 index / 路由 path」规范成 loader 键：
 * 去掉 query 与 hash、去掉末尾斜杠（`/org-permission?tab=members` → `/org-permission`）。
 */
export function normalizeLoaderPath(raw: string | null | undefined): string {
  if (!raw) return ''
  const path = String(raw).split('#')[0].split('?')[0]
  if (path.length > 1 && path.endsWith('/')) return path.slice(0, -1)
  return path
}

export function loaderFor(raw: string | null | undefined): (() => Promise<unknown>) | null {
  const path = normalizeLoaderPath(raw)
  return (routeLoaders as Record<string, () => Promise<unknown>>)[path] ?? null
}

/**
 * 预取一个路由的 chunk。
 *
 * - 不认识的路径 → 直接返回 `undefined`（静默，不抛错：菜单里还有 `/roles` 这类 redirect）；
 * - 已经预取过 → 直接返回已完成的 Promise，**不会重复请求**；
 * - `preload` 失败一律吞掉 —— 预取是纯优化，失败后真正跳转时 router 会重新加载并正常报错。
 */
export function prefetchRoute(raw: string | null | undefined): Promise<unknown> | undefined {
  const path = normalizeLoaderPath(raw)
  const loader = loaderFor(path)
  if (!loader) return undefined
  const existing = inflight.get(path)
  if (existing) return existing
  prefetched.add(path)
  const promise = loader().catch(() => undefined)
  inflight.set(path, promise)
  return promise
}

/** 该路径是否已经预取过（测试用；业务代码不需要）。 */
export function isPrefetched(raw: string | null | undefined): boolean {
  return prefetched.has(normalizeLoaderPath(raw))
}

/**
 * 空闲预取：登录后猜 2–3 个最可能去的页面（工作台 / 档案中心 / 任务中心）。
 *
 * 用 `requestIdleCallback`（Safari 等不支持时退到 `setTimeout`），
 * **不等它、也不阻塞首屏**：空闲窗口到来时再下载，避免和首屏请求抢带宽。
 */
export function prefetchLikelyPages(paths: readonly string[]): void {
  const run = (): void => {
    for (const path of paths) prefetchRoute(path)
  }
  const idle = (
    window as Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number
    }
  ).requestIdleCallback
  if (typeof idle === 'function') {
    idle(run, { timeout: 3000 })
    return
  }
  setTimeout(run, 1200)
}

/** 测试用：清空去重记录（业务代码不要调）。 */
export function resetPrefetchState(): void {
  prefetched.clear()
  inflight.clear()
}
