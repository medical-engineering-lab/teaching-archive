/**
 * 顶部路由进度条的状态（Phase 159「导航跟手感」）。
 *
 * ```text
 * 目标：点菜单后 100ms 内就有可见反馈 —— 不用等 chunk 下载完。
 * 做法：普通 ref 而不是 store —— 只有 `RouteProgress.vue` 一个消费者，
 *      而且必须在 router 模块里被 `import`（不能反过来依赖组件）。
 * ```
 *
 * 三条规则：
 * 1. **延迟 80ms 才显示**：预取过的页面 100ms 内就切完，早显示只会「闪一下」更像卡顿；
 * 2. **不假装 100%**：进度条按时间爬升到 90%，剩下 10% 等真正结束；
 * 3. **结束后淡出再清零**：`visible` 先 false、200ms 后 `value` 归 0，
 *    否则下一次导航会从 0 → 100 跳一下。
 */
import { ref } from 'vue'

/** 延迟多久才让进度条露面（ms）。低于这个时长的导航用户根本看不到条。 */
export const PROGRESS_DELAY_MS = 80
/** 爬升到多少就停住等结束（0.9 = 90%）。 */
const CEILING = 0.9
/** 爬升节奏（ms / 次）。 */
const TICK_MS = 160

export const progressValue = ref(0)
export const progressVisible = ref(false)

let showTimer: ReturnType<typeof setTimeout> | null = null
let tickTimer: ReturnType<typeof setInterval> | null = null
let fadeTimer: ReturnType<typeof setTimeout> | null = null

function clearTimers(): void {
  if (showTimer) clearTimeout(showTimer)
  if (tickTimer) clearInterval(tickTimer)
  if (fadeTimer) clearTimeout(fadeTimer)
  showTimer = null
  tickTimer = null
  fadeTimer = null
}

/** 开始一次导航。已在跑就只重置计时，不叠加（连续点两个菜单不会出现两条）。 */
export function beginRouteProgress(): void {
  clearTimers()
  progressVisible.value = false
  progressValue.value = 0.08
  showTimer = setTimeout(() => {
    progressVisible.value = true
  }, PROGRESS_DELAY_MS)
  tickTimer = setInterval(() => {
    // 越接近上限爬得越慢，避免「卡在 89% 一动不动」的假象
    const remain = CEILING - progressValue.value
    if (remain <= 0.01) return
    progressValue.value += remain * 0.22
  }, TICK_MS)
}

/** 结束（`afterEach` / `onError` 都会调）。重复调用是安全的。 */
export function endRouteProgress(): void {
  const wasVisible = progressVisible.value
  clearTimers()
  if (!wasVisible) {
    // 快导航：用户没看见条，直接清零，不留任何痕迹
    progressValue.value = 0
    return
  }
  progressValue.value = 1
  fadeTimer = setTimeout(() => {
    progressVisible.value = false
    progressValue.value = 0
    fadeTimer = null
  }, 200)
}

/** 测试用：把内部状态与计时器清干净。 */
export function resetRouteProgress(): void {
  clearTimers()
  progressVisible.value = false
  progressValue.value = 0
}
