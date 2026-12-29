/**
 * 档案编号的自然排序（Phase 335）。
 *
 * 起因：2026-12-05 用户反馈「维护档案」里档案是 **T05 → T01 倒着排**的，
 * 要求「档案编号升序」。
 *
 * 为什么不能直接用 `localeCompare`：编号是 `T01 … T85-2`，纯字典序会把
 * `T10` 排到 `T2` 前面 —— 这是项目里踩过的老坑（`ArchiveCheckView` 因此改用
 * `sort_by='name'`，但那只在编号零填充时才碰巧正确）。
 *
 * 做法：取字符串里**第一段连续数字**当主键数值比较：
 * - `T05 历届学科带头人` → 5
 * - `2 学院、教研室历届负责人`（维护档案用 `display_no`，不带 T）→ 2
 * - `T85-2 教师处分记录` → 85（次级再按整串字典序，`T85-1` 自然排在 `T85-2` 前）
 * - 完全不含数字的名字（如「上传文件」「集体备课」）排在有编号的后面。
 */

/** 取字符串里第一段连续数字；没有则返回 null。 */
export function leadingNumber(text: string): number | null {
  const matched = text.match(/\d+/)
  if (!matched) return null
  const value = Number(matched[0])
  return Number.isFinite(value) ? value : null
}

/**
 * 按档案编号升序比较两个显示名。
 *
 * 规则：有数字的在前、按数值升序；都没有数字时回退中文/字典序。
 * 返回 -1 / 0 / 1，可直接交给 `Array.prototype.sort`。
 */
export function compareArchiveLabel(a: string, b: string): number {
  const na = leadingNumber(a)
  const nb = leadingNumber(b)
  if (na !== null && nb !== null) {
    if (na !== nb) return na - nb
    return a.localeCompare(b, 'zh-Hans-CN')
  }
  // 只有一方有编号：有编号的排前面
  if (na !== null) return -1
  if (nb !== null) return 1
  return a.localeCompare(b, 'zh-Hans-CN')
}
