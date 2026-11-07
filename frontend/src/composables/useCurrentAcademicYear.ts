/**
 * 「当前学年」的唯一来源（Phase 175）。
 *
 * 为什么抽出来：两个维护面板都要在顶部只读显示「当前学年：2026-2027」，并拿它的
 * `start_year` 去问状态快照 / 提交。**学年不是自然年**，判据只有一条：
 *
 * ```ts
 * listAcademicYears() → 找 is_current && status === 1
 * ```
 *
 * 两处各写一遍的话，一处改了判据（比如漏掉 `status`）另一处不知道 —— 两个页面就会
 * 显示不同的学年、把档案建到不同的年份里。所以判据、兜底、单飞请求都收在这里。
 *
 * 三条口径（与 Phase 172 定下的一致，Phase 175 只是挪了位置）：
 * 1. **只读**：不提供历史学年下拉，配置器只配当前学年；
 * 2. **取不到就回退自然年**：一个只读展示不能把弹窗卡死（后端仍会按 `year` 校验）；
 * 3. **单飞**：`onMounted` 与「打开配置器」可能同时要它，不重复请求。
 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { listAcademicYears, type AcademicYear } from '@/api/admin'

export interface CurrentAcademicYear {
  /** 后端下发的全部学年（只用来定位当前学年，不渲染成下拉）。 */
  years: Ref<AcademicYear[]>
  /** 是否已经拉过一次（失败也算 —— 失败后回退自然年，不再反复重试）。 */
  loaded: Ref<boolean>
  /** 当前学年实体；取不到为 `null`。 */
  current: ComputedRef<AcademicYear | null>
  /** 只读展示文案：`2026-2027`。 */
  text: ComputedRef<string>
  /** 提交 / 快照用的起始年（`2026`）；取不到回退自然年。 */
  startYear: ComputedRef<number>
  /** 拉取学年（幂等：已有在途请求就复用）。 */
  load: () => Promise<void>
  /** 仅测试用：清空单飞标记。 */
  reset: () => void
}

export function useCurrentAcademicYear(): CurrentAcademicYear {
  const years = ref<AcademicYear[]>([])
  const loaded = ref(false)
  let inFlight: Promise<void> | null = null

  const current = computed<AcademicYear | null>(() => {
    const list = years.value
    return (
      list.find((item) => item.is_current && item.status === 1) ??
      list.find((item) => item.is_current) ??
      null
    )
  })

  const text = computed(() => {
    const hit = current.value
    if (hit) return hit.label || `${hit.start_year}-${hit.end_year}`
    const fallback = new Date().getFullYear()
    return `${fallback}-${fallback + 1}`
  })

  const startYear = computed(() => current.value?.start_year ?? new Date().getFullYear())

  function load(): Promise<void> {
    if (inFlight) return inFlight
    inFlight = (async () => {
      try {
        years.value = await listAcademicYears()
      } catch {
        // 取不到就退回自然年：配置器不能因为一个只读展示而打不开
        years.value = []
      } finally {
        loaded.value = true
      }
    })()
    return inFlight
  }

  function reset(): void {
    inFlight = null
    loaded.value = false
  }

  return { years, loaded, current, text, startYear, load, reset }
}
