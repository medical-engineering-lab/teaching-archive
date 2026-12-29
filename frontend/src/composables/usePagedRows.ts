/**
 * 客户端表格分页的最小封装（2026-12-22 院系管理员「所有表格都分页」需求）。
 *
 * 全站口径沿用 `TablePager` / `useTablePageSize`：默认 20 行、可选 20/50/100、
 * 页码与每页条数在数据变化后自动夹回合法范围。页面只持有本表的页码，互不干扰。
 *
 * 用法：
 * ```ts
 * const { page, pageSize, pageRows } = usePagedRows(reviewArchives)
 * ```
 * ```vue
 * <el-table :data="pageRows">…</el-table>
 * <TablePager v-model:page="page" :total="reviewArchives.length" />
 * ```
 */
import { computed, ref, watch, type Ref } from 'vue'

import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'

export function usePagedRows<T>(rows: Ref<readonly T[]> | (() => readonly T[])) {
  const source: Ref<readonly T[]> =
    typeof rows === 'function' ? (computed(rows) as Ref<readonly T[]>) : rows
  const page = ref(1)
  const { pageSize } = useTablePageSize()

  const pageRows = computed(() => slicePage(source.value, page.value, pageSize.value))

  watch(
    () => [source.value.length, pageSize.value] as const,
    () => {
      page.value = clampPage(page.value, source.value.length, pageSize.value)
    },
  )

  return { page, pageSize, pageRows }
}
