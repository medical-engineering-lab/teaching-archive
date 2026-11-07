/**
 * 自然排序工具（Phase 48）。
 *
 * 背景：表库编号是 `S{n}`（主题）与 `S{n}-{seq}`（表格），字符串排序会出现
 * `S1, S10, S2`、`S1-1, S1-10, S1-2` 这种错序 —— 必须按**数字段数值**比较。
 */

/** 真·自然排序：字符串按"数字段/非数字段"切块后逐段比较。 */
export function natCompare(a: string, b: string): number {
  const pa = a.toLowerCase().match(/\d+|\D+/g) ?? []
  const pb = b.toLowerCase().match(/\d+|\D+/g) ?? []
  const len = Math.max(pa.length, pb.length)
  for (let i = 0; i < len; i += 1) {
    const ca = pa[i] ?? ''
    const cb = pb[i] ?? ''
    const na = /^\d+$/.test(ca) ? Number(ca) : null
    const nb = /^\d+$/.test(cb) ? Number(cb) : null
    if (na !== null && nb !== null) {
      if (na !== nb) return na - nb
    } else if (ca !== cb) {
      return ca < cb ? -1 : 1
    }
  }
  return 0
}

/** 主题编号 `S{n}` 的数字位；非 `S` 编号（含未归类）返回最大值，排序时落最后。 */
export function themeNoOf(code: string | null | undefined): number {
  const match = /^S(\d+)$/i.exec((code ?? '').trim())
  return match ? Number(match[1]) : Number.MAX_SAFE_INTEGER
}
