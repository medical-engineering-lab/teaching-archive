/**
 * Phase 339 → **Phase 340：全站统一状态配色**。
 *
 * 用户原话（2026-12-05，截图：档案检查 列表）：
 *
 * > 状态用不同颜色显示
 *
 * 随后追加：「可以，全站统一改成这套配色」。
 *
 * 根因：状态列是裸 `<el-tag>`（element-plus Tag 的 `type` 默认 `primary`），所有状态同一个蓝；
 * 而公共映射 `archiveStatusTag()` 又把 `draft` 与 `submitted` 一起压成 `info`（「未归档」口径）。
 *
 * 现在唯一真源 = `utils/archiveStatus.ts`：
 * ```
 * draft 草稿 → info 灰     submitted 审核中 → warning 橙
 * reviewing → primary 蓝   archived 已归档 → success 绿
 * void 已撤销 → info 灰 + plain + 删除线
 * ```
 * `rejected` **故意不配**（Phase 200 §2A：退回不写档案状态，`phase166` 有反向断言），
 * 只有档案检查页为了兜历史残留值在页面内落 `danger`。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

import {
  archiveStatusTag,
  archiveStatusTagEffect,
  isVoidStatus,
} from '@/utils/archiveStatus'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

/** 从源码里抠 `KEY: 'value',` 形式的映射（页面组件不便 import 进来单测）。 */
function mappingOf(rel: string, variable: string): Record<string, string> {
  const text = source(rel)
  const start = text.indexOf(`const ${variable}: Record<string, string> = {`)
  expect(start).toBeGreaterThan(-1)
  const block = text.slice(start, text.indexOf('}', start))
  const out: Record<string, string> = {}
  for (const match of block.matchAll(/(\w+): '(\w+)'/g)) out[match[1]] = match[2]
  return out
}

const VIEW = source('./views/ArchiveCheckView.vue')
const ARCHIVES = source('./views/ArchivesView.vue')
const CURRENT_YEAR = source('./components/CurrentYearArchivesPanel.vue')
const ROW = source('./components/ArchiveCompactRow.vue')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')

describe('状态配色：唯一真源在 utils/archiveStatus.ts', () => {
  it('五种状态取到互不相同的色（草稿不再和审核中同灰）', () => {
    const tags = mappingOf('./utils/archiveStatus.ts', 'ARCHIVE_STATUS_TAGS')
    expect(tags.draft).toBe('info')
    expect(tags.submitted).toBe('warning')
    expect(tags.reviewing).toBe('primary')
    expect(tags.archived).toBe('success')
    expect(tags.void).toBe('info')

    const main = ['draft', 'submitted', 'reviewing', 'archived'].map((s) => tags[s])
    expect(new Set(main).size).toBe(4)
    // 运行时也要一致（防止映射被改回「未归档 → info」）
    expect(archiveStatusTag('draft')).toBe('info')
    expect(archiveStatusTag('submitted')).toBe('warning')
    expect(archiveStatusTag('archived')).toBe('success')
    // 未知状态回落 info，不能抛错也不能变回蓝
    expect(archiveStatusTag('nope')).toBe('info')
    expect(archiveStatusTag(null)).toBe('info')
  })

  it('已作废：白底描边 + 删除线（与草稿的浅灰实心分开）', () => {
    expect(archiveStatusTagEffect('void')).toBe('plain')
    expect(archiveStatusTagEffect('draft')).toBe('light')
    expect(isVoidStatus('void')).toBe(true)
    expect(isVoidStatus('archived')).toBe(false)
    expect(ROW).toContain(':effect="statusEffect"')
    expect(ROW).toContain("'archive-row__status--void': statusStruck")
    expect(ROW).toContain('text-decoration: line-through')
  })

  it('rejected 不给共享映射配色（Phase 200 §2A 仍成立），只有检查页兜底', () => {
    expect(source('./utils/archiveStatus.ts')).not.toContain("rejected: 'danger'")
    expect(VIEW).toContain("if (status === 'rejected') return 'danger'")
  })
})

describe('四个展示面都接到同一份配色', () => {
  it('档案检查页：按状态取色，不再裸 el-tag', () => {
    expect(VIEW).toContain(':type="statusTagType(row.status)"')
    expect(VIEW).toContain('archiveStatusTag(status) as CheckTagType')
    expect(VIEW).toContain(':effect="archiveStatusTagEffect(row.status)"')
    expect(VIEW).toContain("'check-status-void': isVoidStatus(row.status)")
    // 页面内不再自建颜色表（只留 rejected 兜底）
    expect(VIEW).not.toContain('ARCHIVE_STATUS_TAG_TYPES')
  })

  it('档案中心卡片行 / 当期档案面板 / 详情抽屉同源', () => {
    expect(ARCHIVES).toContain(':status-effect="')
    expect(ARCHIVES).toContain('archiveStatusTagEffect(row.status)')
    expect(CURRENT_YEAR).toContain(':status-effect="archiveStatusTagEffect(row.status)"')
    expect(CURRENT_YEAR).toContain(':status-struck="isVoidStatus(row.status)"')
    expect(DRAWER).toContain(':effect="archiveStatusTagEffect(detail.status)"')
    expect(DRAWER).toContain("'detail-status-void': isVoidStatus(detail.status)")
  })
})
