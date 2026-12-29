/**
 * 「当前学年」的唯一推导口径（Phase 246）。
 *
 * ```text
 * 病象
 *   档案中心列表默认只看当前学年（`academic_year.is_current`，读不到按 9 月开学兜底），
 *   而工作台指标卡曾经数的是「全部学年」+ 另一套对象（材料），于是同一时刻两处数字对不上。
 * ```
 *
 * 判据先落在这里，档案中心与工作台各处都调它 —— 一处改了兜底规则，另一处不会不知道。
 *
 * 三条口径：
 * 1. `is_current` 优先（后端学年表说了算，别用自然年猜）；
 * 2. 读不到 / 没有标记 → **9 月开学**兜底：9–12 月算当年，1–8 月算上一年；
 * 3. 失败不抛（指标卡不能因为一个学年查不到就整块空白）。
 */
import { listAcademicYears, type AcademicYear } from '@/api/admin'

/** 9 月开学兜底：9–12 月算当年，1–8 月算上一年。 */
export function fallbackAcademicYear(now: Date = new Date()): number {
  return now.getMonth() + 1 >= 9 ? now.getFullYear() : now.getFullYear() - 1
}

/** 从学年表里挑当前学年的起始年；挑不到返回 `null`（调用方决定兜底）。 */
export function pickCurrentStartYear(years: readonly AcademicYear[]): number | null {
  const marked =
    years.find((item) => item.is_current && item.status === 1) ?? years.find((item) => item.is_current)
  return marked ? marked.start_year : null
}

/**
 * 拉一次学年表 → 当前学年起始年（失败回退 9 月兜底）。
 *
 * 单飞：`onMounted` 与「点开某个弹窗」可能同时要它，不重复请求。
 */
let inFlight: Promise<number> | null = null

export function resolveCurrentAcademicYear(): Promise<number> {
  if (inFlight) return inFlight
  inFlight = (async () => {
    try {
      const years = await listAcademicYears()
      const hit = pickCurrentStartYear(years)
      return hit ?? fallbackAcademicYear()
    } catch {
      return fallbackAcademicYear()
    }
  })()
  return inFlight
}

/** 仅测试用：清空单飞标记。 */
export function resetCurrentAcademicYearCache(): void {
  inFlight = null
}
