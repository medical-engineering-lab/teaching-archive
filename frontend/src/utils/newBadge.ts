/**
 * 页签「新增」红点的状态记录（Phase 158）。
 *
 * ```text
 * 口径（用户裁决）：红点 ≠ 待办数量，而是「自上次查看后出现了新东西」——
 *   亮：该页签出现了**没看过的新档案 / 新进入待配置的项目**
 *   灭：进入该页签；之后再出现新的 → 再亮
 * 因此页签上**只挂小圆点**（`TabDot`），**不再显示任何数字**。
 * ```
 *
 * 存储形态（本轮不建表，`localStorage`，按用户 + 页签隔离）：
 *
 * ```text
 * p158:seen:{userId}:{key} → { maxArchiveId: number, seenIds: number[] }
 * ```
 *
 * - `maxArchiveId`：判「新增档案」—— 该页签当前列表的 `archive_id` 最大值大于它即为有新；
 * - `seenIds`：判「新进入待配置」（学院的项目档案用）——
 *   `当前 pending 集合 - seenIds` 非空即为有新。**不能**只看 `maxArchiveId`：项目可能早就
 *   存在、后来才变成 `pending_config`，也可能看过之后又退回待配置。
 *
 * ⚠️ 三条判定原则：
 * 1. **首次打开不算新增**：没有记录时以当前值写基线、**不亮**（否则老用户一登录全是红点）；
 * 2. **当前页签的数据不算新增**：正在看的页签里多出来的东西，用户已经看见了 —— 直接并入
 *    已看，不亮（见各调用点的 `isActive` 判断）；
 * 3. **失败一律不亮**：`localStorage` 不可用（隐私模式 / 配额满）时按「已看过」处理，
 *    宁可不提示，也不要每次刷新都亮一堆红点。
 *
 * 跨设备不共享；以后若要求跨设备，再加后端 `user_view_state` 表（本轮明确不做）。
 */

/** 页签标识（与 `localStorage` 键一一对应，改字面量等于让所有用户重新看一遍基线）。 */
export type SeenKey =
  /** 教师档案中心「我维护中的档案」 */
  | 'teacher-pending'
  /**
   * 任务中心「项目档案」**主 tab**（Phase 158 修订）：
   * **新项目档案**（`archive_id` 大于上次看过）**或** 新的待配置项目，任一命中即亮。
   *
   * ⚠️ 主 tab 只对**教研**亮新档案：学院端的「项目档案」下没有 ProjectArchiveBoard
   * （走 `CollegeProjectPanel`，它只读 `published_by: 'others'`，见不到自己刚下发的那条），
   * 主 tab 若也按新档案点亮，学院会看到一个**进去也找不到新东西**的红点 —— 学院的新项目
   * 落在它自己的 `college-progress` 上。
   */
  | 'project-main'
  /**
   * 「学院的项目档案」子页签：**只看新的待配置项目**（项目可能早就建了、后来才变成
   * `pending_config`，也可能看过之后又退回待配置 —— 只能按 id 集合判，不能按最大值判）。
   */
  | 'project-college'
  /** 学院「项目进度（本院）」（`CollegeProjectPanel` 没有子页签，只有整页可见性） */
  | 'college-progress'
  /** 「我维护的档案」 */
  | 'my-maintenance'
  /** 「待我审核」 */
  | 'review'
  /** 「维护档案配置」 */
  | 'maintenance-config'

export interface SeenState {
  maxArchiveId: number
  seenIds: number[]
}

const KEY_PREFIX = 'p158:seen'

function emptyState(): SeenState {
  // -1 而不是 0：`archive_id` 可能取到 0（历史数据），用 0 会让这种档案永远算「新增」。
  return { maxArchiveId: -1, seenIds: [] }
}

function storageKey(userId: number | string | null | undefined, key: SeenKey): string {
  // userId 缺失（未登录 / 老版本 store 没填 id）时退到 `anon`：**不跨用户串数据**的底线是
  // 「拿不到身份就不共享」——不同用户都会落到 anon 会互相顶掉，所以此时直接按「无存储」处理，
  // 由 `readSeen` 返回 null（= 首次打开，不亮）。
  if (userId === null || userId === undefined || userId === '') return ''
  return `${KEY_PREFIX}:${String(userId)}:${key}`
}

/** 取 `localStorage`；SSR / 隐私模式下访问本身就可能抛错，故整段兜住。 */
function safeStorage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null
    return window.localStorage
  } catch {
    return null
  }
}

/**
 * 读记录。**返回 `null` 表示「没有记录」**（首次打开）—— 调用方据此写基线、不亮红点。
 * 记录损坏（手改 / 老格式）也按没有记录处理，顺便覆盖成新格式。
 */
export function readSeen(userId: number | string | null | undefined, key: SeenKey): SeenState | null {
  const storage = safeStorage()
  const storageKeyText = storageKey(userId, key)
  if (!storage || !storageKeyText) return null
  try {
    const raw = storage.getItem(storageKeyText)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<SeenState> | null
    if (!parsed || typeof parsed !== 'object') return null
    const maxArchiveId = Number(parsed.maxArchiveId)
    const seenIds = Array.isArray(parsed.seenIds)
      ? parsed.seenIds.map((id) => Number(id)).filter((id) => Number.isFinite(id))
      : []
    return {
      maxArchiveId: Number.isFinite(maxArchiveId) ? maxArchiveId : -1,
      seenIds,
    }
  } catch {
    return null
  }
}

/** 写记录。`seenIds` 会去重并排序（便于人工排查 / 测试断言）。 */
export function writeSeen(
  userId: number | string | null | undefined,
  key: SeenKey,
  state: SeenState,
): void {
  const storage = safeStorage()
  const storageKeyText = storageKey(userId, key)
  if (!storage || !storageKeyText) return
  try {
    // ⚠️ 不能用 `Number(...) || -1`：`maxArchiveId = 0` 是**合法值**（archive_id 可能取 0），
    // 会被 `||` 吞成 -1 → 「看过 id=0 的档案」永远算新增、红点灭了又亮。
    const maxArchiveId = Number(state.maxArchiveId)
    storage.setItem(
      storageKeyText,
      JSON.stringify({
        maxArchiveId: Number.isFinite(maxArchiveId) ? maxArchiveId : -1,
        seenIds: [...new Set(state.seenIds.map((id) => Number(id)))]
          .filter((id) => Number.isFinite(id))
          .sort((a, b) => a - b),
      }),
    )
  } catch {
    /* 配额满 / 被禁用：红点失效但不影响业务功能 */
  }
}

/** 当前列表的 `archive_id` 最大值（过滤 `null` —— 孤儿维护项还没生成档案）。 */
export function maxArchiveIdOf(ids: readonly (number | null | undefined)[]): number {
  let max = -1
  for (const id of ids) {
    if (typeof id !== 'number' || !Number.isFinite(id)) continue
    if (id > max) max = id
  }
  return max
}

/** 「有新增档案」：当前最大值 > 已看最大值。没有记录 = 首次打开 = 不亮。 */
export function hasNewArchive(
  userId: number | string | null | undefined,
  key: SeenKey,
  currentMax: number,
): boolean {
  const seen = readSeen(userId, key)
  if (!seen) return false
  return currentMax > seen.maxArchiveId
}

/** 「有新进入待配置」：当前集合里存在未记录过的 id。没有记录 = 首次打开 = 不亮。 */
export function hasNewIds(
  userId: number | string | null | undefined,
  key: SeenKey,
  currentIds: readonly number[],
): boolean {
  const seen = readSeen(userId, key)
  if (!seen) return false
  const seenSet = new Set(seen.seenIds)
  return currentIds.some((id) => !seenSet.has(id))
}

/**
 * 标记「已看过」：把当前值并入记录。
 *
 * @param currentIds 当前页签的数据 id（`archive_id` 或待配置 `archive_id` 集合）。
 *                   `maxArchiveId` 取它和已有记录中的较大者 —— **只进不退**：
 *                   列表某一刻变短（筛选 / 分页 / 数据回收）不该让更早看过的大 id 被抹掉，
 *                   否则下次它会重新算「新增」。
 */
export function markSeen(
  userId: number | string | null | undefined,
  key: SeenKey,
  currentIds: readonly (number | null | undefined)[],
  opts: { mergeIds?: boolean } = {},
): void {
  const seen = readSeen(userId, key) ?? emptyState()
  const numeric = currentIds.filter(
    (id): id is number => typeof id === 'number' && Number.isFinite(id),
  )
  const next: SeenState = {
    maxArchiveId: Math.max(seen.maxArchiveId, maxArchiveIdOf(numeric)),
    // mergeIds=false：只更新 maxArchiveId，`seenIds` 原样保留（「我发布的项目档案」不用集合）
    seenIds: opts.mergeIds ? [...seen.seenIds, ...numeric] : seen.seenIds,
  }
  writeSeen(userId, key, next)
}

/**
 * 「实时刷新时，非当前页签出现新东西」的**兜底**判定 —— 只更新基线，不点灯。
 *
 * 用于「首次加载 / 当前页签」路径：把看到的并入已看。与 `markSeen` 的区别只是语义命名，
 * 单独导出是为了让调用点读起来明确（「这是在看，不是新东西」）。
 */
export function absorbSeen(
  userId: number | string | null | undefined,
  key: SeenKey,
  currentIds: readonly (number | null | undefined)[],
  opts: { mergeIds?: boolean } = {},
): void {
  markSeen(userId, key, currentIds, opts)
}

/**
 * 清空某用户的全部记录（仅测试与「切换账号后想重来」时使用；业务代码不要调）。
 */
export function resetSeenForUser(userId: number | string | null | undefined): void {
  const storage = safeStorage()
  if (!storage || userId === null || userId === undefined || userId === '') return
  const prefix = `${KEY_PREFIX}:${String(userId)}:`
  const keys: string[] = []
  try {
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i)
      if (key && key.startsWith(prefix)) keys.push(key)
    }
    for (const key of keys) storage.removeItem(key)
  } catch {
    /* 同上：失败不影响业务 */
  }
}
