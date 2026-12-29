/**
 * Phase 352：`buildMyArchiveRows` 合并口径 —— 同一档案多条材料只出一行（2026-12-23 用户截图）。
 *
 * 用户截图（教师端「我的档案」2025-2026 学年）：同一份 `T29 教案书写制度及教案` 显示成 **2 条**，
 * 一条「截止：按学年周期」、一条「2026-08-31 逾期」。根因：T29 档案下现在有两条材料
 * （正文「T29 教案书写制度及教案」+ 佐证行「佐证材料」），旧的合并按 archive_id 只留最后一条，
 * 另一条被当成「没有档案的材料」又独立成行。
 */
import { describe, expect, it } from 'vitest'

import type { ArchiveRow } from '@/api/archives'
import type { MaintenanceItem } from '@/api/maintenance'
import { buildMyArchiveRows, countArchiveBuckets } from '@/utils/myArchives'

function archive(partial: Partial<ArchiveRow> & { id: number }): ArchiveRow {
  return {
    archive_no: 'M-1',
    name: 'T29 教案书写制度及教案',
    archive_type: 'PROJECT',
    status: 'draft',
    year: 2025,
    responsible_user_id: 194,
    responsible_name: '陈函岐',
    ...partial,
  } as ArchiveRow
}

function item(partial: Partial<MaintenanceItem> & { id: number }): MaintenanceItem {
  return {
    assignment_id: null,
    form_id: null,
    form_version_id: null,
    entry_id: null,
    user_id: 194,
    year: 2025,
    term: 0,
    status: 'draft',
    deadline: null,
    submitted_at: null,
    reviewed_at: null,
    reject_reason: null,
    archive_id: 403,
    form_instance_id: null,
    due_soon: false,
    overdue: false,
    form_no: null,
    form_name: null,
    entry_code: null,
    title: 'T29 教案书写制度及教案',
    ...partial,
  } as MaintenanceItem
}

describe('buildMyArchiveRows —— 同一档案多条材料只出一行', () => {
  it('T29 档案有正文 + 佐证材料两条 → 只出一行（不再重复成 2 条）', () => {
    const rows = buildMyArchiveRows(
      [archive({ id: 403 })],
      [
        item({ id: 685, archive_id: 403, title: 'T29 教案书写制度及教案' }),
        item({ id: 849, archive_id: 403, title: '佐证材料', deadline: '2026-08-31' }),
      ],
    )
    expect(rows).toHaveLength(1)
    expect(rows[0].archiveId).toBe(403)
    expect(rows[0].name).toBe('T29 教案书写制度及教案')
  })

  it('逾期 / 截止按正文材料判断（佐证材料行的 deadline 不决定逾期）', () => {
    const rows = buildMyArchiveRows(
      [archive({ id: 403 })],
      [
        item({ id: 685, archive_id: 403, title: 'T29 教案书写制度及教案', deadline: null }),
        item({
          id: 849,
          archive_id: 403,
          title: '佐证材料',
          deadline: '2026-08-31',
          overdue: true,
        }),
      ],
    )
    expect(rows).toHaveLength(1)
    // 正文材料没截止 → 显示「按学年周期」，且不标逾期
    expect(rows[0].meta.join(' ')).not.toContain('2026-08-31')
    expect(rows[0].overdue).toBe(false)
  })

  it('档案多材料 + 没有档案的材料（维护档案）→ 各出一行，不多不少', () => {
    const rows = buildMyArchiveRows(
      [archive({ id: 403 })],
      [
        item({ id: 685, archive_id: 403, title: 'T29 教案书写制度及教案' }),
        item({ id: 849, archive_id: 403, title: '佐证材料', deadline: '2026-08-31' }),
        item({ id: 900, archive_id: null, title: '孤儿材料', archive_type: 'MAINTENANCE' }),
      ],
    )
    expect(rows).toHaveLength(2)
    expect(rows.map((r) => r.archiveId)).toEqual([403, null])
    const buckets = countArchiveBuckets(rows)
    expect(buckets.all).toBe(2)
  })
})
