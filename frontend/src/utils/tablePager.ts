/**
 * 表格分页的公共口径（Phase 264）。
 *
 * 用户原话（2026-12-02，附两张截图：表 77 填报页 304 行 / 材料清单里的内容表）：
 *
 * > 所有有表格的地方实现分页每页默认显示 20 行
 *
 * ```text
 * 为什么要统一：带数据行的 el-table 一多就"一条长龙"——
 * 表 77 导了 304 本书，填报页要一次铺 1500+ 个输入框（实测首屏 5–7 秒），
 * 材料清单里的内容表同样是一屏滚不到头。
 * ```
 *
 * 这里只放**纯函数与常量**，页面各自持有 `page` 状态（不搞全局单例）：
 * - `DEFAULT_TABLE_PAGE_SIZE = 20` —— 用户指定的默认值；
 * - `slicePage()` 切当前页；
 * - `clampPage()` 夹住越界页码（筛选/删除/换数据后页码可能超出）；
 * - `pageCount()` 总页数（至少 1）。
 */
import { ref } from 'vue'

export const DEFAULT_TABLE_PAGE_SIZE = 20

/** 可选每页条数（分页条右侧的「N 条/页」下拉）。 */
export const TABLE_PAGE_SIZE_OPTIONS = [20, 50, 100] as const

/**
 * 每页条数（**全站共享一份**，记在 sessionStorage —— Phase 349 起不再跨会话记住）。
 *
 * 为什么不放各页面自己的 ref：用户在表 77 选了「50 条/页」，切到材料清单 / 历史记录
 * 应该还是 50 —— 否则每换一个表都要再点一次。
 *
 * Phase 349（2026-12-23 用户口径：「现在超过 20 条也没有显示分页？」）：
 * 旧实现写 localStorage，用户本地把每页条数记成了 100，导致 61 条档案被当成
 * 「不满一页」、分页条消失。改为 **sessionStorage**：同一标签页内切表 / 刷新仍保持
 * 所选条数，重开浏览器 / 重新进入系统回到默认 **20 条/页**（全站口径）。
 */
const STORAGE_KEY = 'tams:table-page-size'
/** 旧版本跨会话存的 localStorage 键：boot 时清掉，避免继续干扰默认值。 */
const LEGACY_STORAGE_KEY = 'tams:table-page-size'

function readStoredSize(): number {
  try {
    // 清掉旧版跨会话存的值（否则用户浏览器里的 100 会一直生效）
    localStorage.removeItem(LEGACY_STORAGE_KEY)
    const raw = Number(sessionStorage.getItem(STORAGE_KEY))
    if (TABLE_PAGE_SIZE_OPTIONS.includes(raw as (typeof TABLE_PAGE_SIZE_OPTIONS)[number])) return raw
  } catch {
    /* 隐私模式 / 无 storage：退回默认 */
  }
  return DEFAULT_TABLE_PAGE_SIZE
}

const pageSize = ref<number>(readStoredSize())

/** 页面用：`const { pageSize } = useTablePageSize()`，切片时传它。 */
export function useTablePageSize() {
  return {
    pageSize,
    options: TABLE_PAGE_SIZE_OPTIONS,
    setPageSize(value: number) {
      if (!TABLE_PAGE_SIZE_OPTIONS.includes(value as (typeof TABLE_PAGE_SIZE_OPTIONS)[number])) return
      pageSize.value = value
      try {
        sessionStorage.setItem(STORAGE_KEY, String(value))
      } catch {
        /* 存不了就算了，本次会话仍然生效 */
      }
    },
    /** 仅测试用：恢复默认并清掉持久化。 */
    resetPageSize() {
      pageSize.value = DEFAULT_TABLE_PAGE_SIZE
      try {
        sessionStorage.removeItem(STORAGE_KEY)
        localStorage.removeItem(LEGACY_STORAGE_KEY)
      } catch {
        /* ignore */
      }
    },
  }
}

/** 当前页的数据切片（页码越界时返回空数组，由调用方先 `clampPage`）。 */
export function slicePage<T>(
  rows: readonly T[],
  page: number,
  pageSize: number = DEFAULT_TABLE_PAGE_SIZE,
): T[] {
  const size = pageSize > 0 ? pageSize : DEFAULT_TABLE_PAGE_SIZE
  const start = (Math.max(1, page) - 1) * size
  return rows.slice(start, start + size)
}

/** 总页数（0 行也算 1 页，避免页码出现 0）。 */
export function pageCount(total: number, pageSize: number = DEFAULT_TABLE_PAGE_SIZE): number {
  const size = pageSize > 0 ? pageSize : DEFAULT_TABLE_PAGE_SIZE
  return Math.max(1, Math.ceil(total / size))
}

/** 把页码夹进 `[1, pageCount]`（数据变少后停在空页的兜底）。 */
export function clampPage(
  page: number,
  total: number,
  pageSize: number = DEFAULT_TABLE_PAGE_SIZE,
): number {
  const max = pageCount(total, pageSize)
  if (page < 1) return 1
  return page > max ? max : page
}
