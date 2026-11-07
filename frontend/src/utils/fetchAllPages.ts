/**
 * Phase 153 C2：把分页接口**按 `total` 拉全**，消除「只拉 50 / 100 条」的静默截断。
 *
 * 背景：配置页 / 我维护的档案 / 教师维护项原先各写一句
 * `listXxx({ page: 1, page_size: 50|100 })`，然后在前端分页 —— 第 51 / 101 条以后的
 * 记录**根本不会出现**，且没有任何提示（用户以为「就这么多」）。
 *
 * 口径：
 * - 先取第 1 页，用返回的 `total` 推算总页数，再逐页补齐；
 * - 某页返回空数组 → 立即停止（防后端 total 与实际不符时死循环）；
 * - `maxPages` 兜底（默认 200 页 = 2 万条），异常 total 也不会把浏览器拖死；
 * - **不**改调用方的筛选 / 分页器：拉全之后仍由前端按原逻辑分页。
 */

export interface PagedLike<T> {
  items: T[]
  total: number
}

export interface FetchAllOptions {
  /** 单页条数。后端 `/users` 等接口上限 100（超出 422），故默认 100。 */
  pageSize?: number
  /** 兜底页数上限（默认 200 页）。 */
  maxPages?: number
}

/**
 * @param fetchPage `(page, pageSize) => Promise<{ items, total }>`
 * @returns 全部页的 items 拼接（顺序与逐页拉取一致）
 */
export async function fetchAllPages<T>(
  fetchPage: (page: number, pageSize: number) => Promise<PagedLike<T>>,
  options: FetchAllOptions = {},
): Promise<T[]> {
  const pageSize = Math.max(1, Math.floor(options.pageSize ?? 100))
  const maxPages = Math.max(1, Math.floor(options.maxPages ?? 200))

  const first = await fetchPage(1, pageSize)
  const items = [...(first.items ?? [])]
  const total = Number.isFinite(first.total) ? Math.max(0, Math.trunc(first.total)) : items.length
  if (items.length === 0 || items.length >= total) return items

  const pages = Math.min(Math.ceil(total / pageSize), maxPages)
  for (let page = 2; page <= pages; page += 1) {
    const next = await fetchPage(page, pageSize)
    const batch = next.items ?? []
    if (batch.length === 0) break
    items.push(...batch)
  }
  return items
}
