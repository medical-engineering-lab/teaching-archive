/**
 * 档案名称的**展示层**清洗：去掉自动生成的「台账-」前缀。
 *
 * 2026-11-19 用户反馈：档案列表里每条都显示「台账-T85-2 教师处分记录」，
 * 「台账-」是生成侧给历史台账打的统一前缀，对使用者是噪音 —— 列表里只留
 * 「T85-2 教师处分记录」。
 *
 * 约束（都是踩过的坑）：
 * - **只改展示，不改数据**：`archive.name` 存什么还是什么，编辑表单、搜索、
 *   导出、删除确认一律用原始名（改这里不会产生写库副作用）。
 * - **必须幂等且安全**：名称本来就不带前缀（维护项「集体备课」等）时原样返回；
 *   清洗后为空串时回退原值，避免卡片渲染成空白。
 * - 前缀容错：`台账-` 之外也吃全角连接符 `－`/破折号 `—` 与下划线（历史数据
 *   手工录过 `台账—`），但**不吞**「台账」后面没有分隔符的名称。
 */
const LEDGER_PREFIX = /^台账\s*[-－—_]\s*/

export function stripLedgerPrefix(name?: string | null): string {
  if (!name) return ''
  const stripped = name.replace(LEDGER_PREFIX, '').trim()
  return stripped || name
}

/**
 * 是否带「台账-」前缀。用于需要区分"台账类"与"维护类"的场合
 * （目前仅测试与诊断脚本使用，业务判据仍走 `archive_type`）。
 */
export function hasLedgerPrefix(name?: string | null): boolean {
  return !!name && LEDGER_PREFIX.test(name)
}
