/**
 * 档案列表「实时刷新后停在空页」的处理（Phase 61 追加修 #7）。
 *
 * 场景：用户停在第 N 页（N>1），一条实时事件把这一页的数据清空（档案被删除 / 撤回 /
 * 换了筛选范围）→ 若直接重拉，用户会看到一张空表还以为系统坏了。
 *
 * 约定：**只回退一页，绝不递归/循环** —— 返回 `null` 表示不需要回退。
 * 回退后若仍为空（例如数据被清了大半）就停住，交给用户手动操作。
 */
export function nextPageAfterRefresh(rowCount: number, page: number): number | null {
  if (rowCount > 0 || page <= 1) return null
  return page - 1
}
