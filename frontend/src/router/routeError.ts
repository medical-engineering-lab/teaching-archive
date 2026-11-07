/**
 * 路由级错误兜底（Phase 160 热修）。
 *
 * ```text
 * 问题：懒加载 chunk 拉取失败（发版后旧 chunk 被删、弱网、代理抖动）时，
 *      `router.onError` 只调了 `endRouteProgress()` 收条 —— 页面上什么都不显示，
 *      用户看到的是「侧栏还在、内容区一片空白」，控制台也没提示。
 * 做法：把错误记到本模块的一个 ref，由 `MainLayout` 在内容区渲染一行提示 + 重试按钮。
 *      纯 UI 状态，不进 store（不需要 devtools / 持久化）。
 * ```
 */

import { ref } from 'vue'

/** 当前待展示的路由错误（空串 = 无错误）。 */
export const routeError = ref('')

/**
 * 记一次路由错误。
 *
 * 同时 `console.error` 保留原始错误 —— 「白屏且无提示」最难排查的正是**没有任何痕迹**，
 * 哪怕 UI 上只是一个笼统文案，控制台也必须留得住原始堆栈。
 */
export function reportRouteError(error: unknown): void {
  console.error('[router] 页面加载失败', error)
  routeError.value = describeRouteError(error)
}

/** 清空（重试 / 成功导航后）。 */
export function clearRouteError(): void {
  routeError.value = ''
}

const CHUNK_RELOAD_KEY = 'tams:router:chunk-reload-at'
const CHUNK_RELOAD_WINDOW_MS = 10_000
let memoryLastReloadAt = 0

/** 是否为浏览器/打包器抛出的懒加载分包失败。 */
export function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false
  const message = error.message || ''
  return (
    /Failed to fetch dynamically imported module/i.test(message) ||
    /Importing a module script failed/i.test(message) ||
    /error loading dynamically imported module/i.test(message) ||
    /ChunkLoadError|Loading chunk .* failed/i.test(message)
  )
}

/** 发版后旧页面引用已删除分包时，最多每 10 秒自动整页刷新一次，防止循环。 */
export function claimChunkLoadReload(
  now: number = Date.now(),
  storage?: Storage,
): boolean {
  let store = storage
  if (store === undefined && typeof window !== 'undefined') {
    try {
      store = window.sessionStorage
    } catch {
      store = undefined
    }
  }
  let last = memoryLastReloadAt
  try {
    const raw = store?.getItem(CHUNK_RELOAD_KEY)
    if (raw) last = Math.max(last, Number(raw) || 0)
  } catch {
    // 隐私模式 / 存储禁用：退回模块内存节流。
  }
  if (last && now - last < CHUNK_RELOAD_WINDOW_MS) return false
  memoryLastReloadAt = now
  try {
    store?.setItem(CHUNK_RELOAD_KEY, String(now))
  } catch {
    // 忽略存储失败，内存节流仍然生效。
  }
  return true
}

/** 测试隔离用：清空自动刷新节流。 */
export function resetChunkLoadReloadBudget(): void {
  memoryLastReloadAt = 0
}

/** 把各种异常形态压成一句人话（后端 message / 动态 import 失败 / 未知）。 */
export function describeRouteError(error: unknown): string {
  if (error instanceof Error) {
    if (isChunkLoadError(error)) {
      return '页面资源加载失败，可能是网络波动或版本已更新'
    }
    return error.message || '页面加载失败'
  }
  if (typeof error === 'string' && error.trim()) return error.trim()
  return '页面加载失败'
}
