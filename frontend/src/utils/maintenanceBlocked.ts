/**
 * Phase 165G：「未重复下发」的提示文案 —— 配置页与「我维护的档案」共用一份。
 *
 * 为什么单独抽出来：两处各拼一遍的话，迟早一处带档案号、一处不带，
 * 用户看到的「为什么没建」就成了两套说法。而这条提示**就是**判重的对外表达，
 * 判据只有一份，文案也只能有一份。
 */

import type { CreateAssignmentsBlocked } from '@/api/maintenance'

/** 档案状态 → 中文（与 `utils/archiveStatus.ts` 同口径；`void` 一律称「已撤销」）。 */
const ARCHIVE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  submitted: '审核中',
  reviewing: '审核中',
  rejected: '已退回',
  archived: '已归档',
  void: '已撤销',
}

/** 把一条 `blocked_details` 翻成人话：原因 +（档案号 / 状态 / 截止）。 */
export function describeBlocked(detail: CreateAssignmentsBlocked): string {
  const reason = detail.reason || '该范围下已有未完成的该表档案'
  const facts: string[] = []
  if (detail.archive_no) facts.push(`档案号 ${detail.archive_no}`)
  const status = detail.archive_status
    ? (ARCHIVE_STATUS_LABELS[detail.archive_status] ?? detail.archive_status)
    : ''
  if (status) facts.push(`当前状态：${status}`)
  if (detail.deadline) facts.push(`截止时间：${detail.deadline}`)
  return facts.length ? `${reason}（${facts.join('，')}）` : reason
}

/**
 * 后端只回了 `blocked` 计数、没回逐条明细时的兜底文案（Phase 165H）。
 *
 * 为什么必须有：`blocked > 0` 而 `blocked_details` 为空时，`blockedNotice([])`
 * 返回空串 → 弹窗里是一条**空白**提示，看起来像「点了没反应」，比不提示更糟。
 */
export function blockedCountNotice(count: number, action = '未下发'): string {
  return count > 0 ? `有 ${count} 条${action}，请检查当前档案状态` : ''
}

/**
 * 一批结果里的第一条拦截说明（多条时补一句「共 N 条」）。
 *
 * 只报第一条是**有意**的：一次配置多位教师时，弹一串十行提示没人读得完；
 * 条数照样报出来，用户知道还有别的。
 */
export function blockedNotice(
  details: readonly CreateAssignmentsBlocked[] | undefined | null,
  tail = '未重复下发',
): string {
  if (!details || !details.length) return ''
  const head = describeBlocked(details[0])
  return details.length > 1 ? `${head}。共 ${details.length} 条，${tail}` : head
}
