/**
 * 整档截止时间口径（Phase 91b 1）。
 *
 * 列表里的一行 = **一条逻辑档案**（Phase 64：一条 archive 挂多份材料），
 * 所以该行的截止时间必须取「**整档**」口径 —— 与详情页
 * `ArchiveDetail.deadline = max_item_deadline()`（backend `archive_service`）同源。
 * 否则会出现「详情概览显示 2027-08-31、列表却显示未设截止」。
 *
 * 取所有**非空** deadline 的最大值；全空返回 null（由调用方显示「未设截止」）。
 * deadline 为 `YYYY-MM-DD` 字符串，直接字典序比较即可。
 */
export type DeadlineLike = { deadline?: string | null } | null | undefined

export function archiveDeadline(items: DeadlineLike[] | null | undefined): string | null {
  let latest: string | null = null
  for (const item of items ?? []) {
    const value = item?.deadline
    if (!value) continue
    if (latest === null || value > latest) latest = value
  }
  return latest
}
