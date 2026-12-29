/**
 * 表格列排序（Phase 348）。
 *
 * 用户口径：「为现有的表格选择表格插件，实现排序，搜索筛选等功能，审核功能表格也是相同要求」。
 * 项目已用 Element Plus 的 `el-table`，它自带 `sortable="custom"` 列头排序；
 * 这里只补两种数据源的衔接，不引第三方表格库：
 *
 * - **服务端分页**（档案中心 / 档案检查 / 人员 / 日志 / 统计）：
 *   用 `useServerTableSort`，点列头 → `sort_by` / `sort_order` 写入响应式状态 →
 *   调用方 `watch` 后重查。只排当前页会失真，所以绝不能前端排。
 * - **前端全量**（审批待办 / 组织 / 角色 / 配置等 `slicePage` 分页的表）：
 *   用 `useClientTableSort`，对**全量行**排序后再交给分页切片，
 *   避免「只排当前 20 行」的经典坑。
 *
 * Element Plus 的 `sort-change` 回调：`{ prop, order }`，`order` 为
 * `'ascending' | 'descending' | null`（第三次点击取消排序）。
 */
import { computed, ref, type Ref } from 'vue'

export type SortOrder = 'asc' | 'desc'

export interface SortChangeEvent {
  prop: string
  order: 'ascending' | 'descending' | null
}

export function orderFromElement(order: SortChangeEvent['order']): SortOrder | null {
  if (order === 'ascending') return 'asc'
  if (order === 'descending') return 'desc'
  return null
}

/** 服务端分页：持有 sort_by / sort_order，调用方监听变化后重查后端。 */
export function useServerTableSort(
  defaultBy = 'created_at',
  defaultOrder: SortOrder = 'desc',
) {
  const sortBy = ref<string>(defaultBy)
  const sortOrder = ref<SortOrder>(defaultOrder)

  function onSortChange({ prop, order }: SortChangeEvent): void {
    const normalized = orderFromElement(order)
    sortBy.value = normalized ? prop : defaultBy
    sortOrder.value = normalized ?? defaultOrder
  }

  function resetSort(): void {
    sortBy.value = defaultBy
    sortOrder.value = defaultOrder
  }

  return { sortBy, sortOrder, onSortChange, resetSort }
}

/**
 * 前端全量排序：对全量 `rows` 做稳定排序（不改动原数组）。
 *
 * `sortKeyOf` 可把列 `prop` 映射到行字段或自定义取值函数；
 * 数字按数值比，其余按 `localeCompare('zh-Hans-CN')`，空值恒排末尾。
 */
export function useClientTableSort<T extends object>(
  rows: Ref<T[]>,
  options: {
    defaultBy?: string
    defaultOrder?: SortOrder
    sortKeyOf?: (prop: string) => ((row: T) => unknown) | undefined
  } = {},
) {
  const sortBy = ref<string | null>(options.defaultBy ?? null)
  const sortOrder = ref<SortOrder | null>(options.defaultOrder ?? null)

  function onSortChange({ prop, order }: SortChangeEvent): void {
    sortBy.value = orderFromElement(order) ? prop : null
    sortOrder.value = orderFromElement(order)
  }

  function resetSort(): void {
    sortBy.value = options.defaultBy ?? null
    sortOrder.value = options.defaultOrder ?? null
  }

  const sortedRows = computed<T[]>(() => {
    if (!sortBy.value || !sortOrder.value) return rows.value
    const key = sortBy.value
    const get =
      options.sortKeyOf?.(key) ?? ((row: T) => (row as Record<string, unknown>)[key])
    const dir = sortOrder.value === 'asc' ? 1 : -1
    return [...rows.value].sort((a, b) => {
      const av = get(a)
      const bv = get(b)
      const aEmpty = av === null || av === undefined || av === ''
      const bEmpty = bv === null || bv === undefined || bv === ''
      if (aEmpty && bEmpty) return 0
      if (aEmpty) return 1
      if (bEmpty) return -1
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir
      const as = String(av)
      const bs = String(bv)
      const cmp = as.localeCompare(bs, 'zh-Hans-CN', { numeric: true })
      return cmp * dir
    })
  })

  return { sortBy, sortOrder, onSortChange, resetSort, sortedRows }
}

/** 通用的客户端关键字筛选（大小写不敏感，跨多个字段）。 */
export function filterRowsByKeyword<T extends object>(
  rows: T[],
  keyword: string,
  fields: (keyof T)[],
): T[] {
  const kw = keyword.trim().toLowerCase()
  if (!kw) return rows
  return rows.filter((row) =>
    fields.some((field) => String((row as Record<string, unknown>)[field as string] ?? '').toLowerCase().includes(kw)),
  )
}
