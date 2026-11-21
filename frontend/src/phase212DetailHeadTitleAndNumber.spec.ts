/**
 * Phase 212（用户 2026-11-18 裁决）：**档案详情页只显示「标题 + 编号」**。
 *
 * 用户原话：贴了档案详情抽屉的图，说「这种页面都改为只显示档案标题和编号就可以」。
 *
 * ```text
 * 改前  ① 标题：M-C-JX-…-000000 台账-T81 发表科技论文、译文
 *       ② 标签：[项目档案] [审核中] M-C-JX-…-000000      ← 编号印了两遍
 *       ③ 概览：档案编号/档案类型/栏目/学年/负责人/上传人/档案状态/最近更新/说明 九行表
 *
 * 改后  ① 标题：M-C-JX-…-000000 台账-T81 发表科技论文、译文（不动）
 *       ② 标签：[审核中]                                  ← 只留状态
 *       ③ 概览：档案名称 / 档案编号 两行
 * ```
 *
 * 两次追加确认（AskUserQuestion）：
 * - 砍到「整页只留标题和编号」—— 不是只精简头部，概览表也一起砍；
 * - **状态标签保留** —— 恰恰是砍掉九行表之后唯一还能看出「这档案走到哪一步」的地方，
 *   所以它必须留在抽屉顶部，不能跟着表一起消失。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const DRAWER = source('./components/ArchiveDetailDrawer.vue')
const OVERVIEW = source('./components/ArchiveOverviewTab.vue')

/** 取某个 class 的分区块（`<div class="x">` 到下一个同层闭合），不做完整 HTML 解析。 */
function headBlock(): string {
  const start = DRAWER.indexOf('<div class="detail-head">')
  if (start < 0) throw new Error('detail-head not found')
  const end = DRAWER.indexOf('</div>', DRAWER.indexOf('head-actions', start))
  return DRAWER.slice(start, end)
}

describe('Phase 212 §1 抽屉顶部：只留状态', () => {
  it('类型标签下线（项目档案 / 维护档案不在抽屉里复述）', () => {
    const head = headBlock()
    expect(head).not.toContain('archiveTypeLabel')
    expect(DRAWER).not.toContain('archiveTypeLabel')
  })

  it('重复编号下线（标题已有「编号 + 名称」，不再印第二遍）', () => {
    expect(headBlock()).not.toContain('head-no')
    expect(DRAWER).not.toMatch(/\.head-no\s*\{/)
  })

  it('状态标签保留，且仍读 review_kind（「已归档 · 修改中」不能丢）', () => {
    const head = headBlock()
    expect(head).toContain('archiveStatusTagWithAmend(detail.status, detail.review_kind)')
    expect(head).toContain('archiveStatusTextWithAmend(detail.status, detail.review_kind)')
  })

  it('「未分配」标记保留（院系级公共池的唯一提示）', () => {
    expect(headBlock()).toContain("detail.assign_status === 'unassigned'")
  })

  it('标题仍是「编号 + 名称」，两项都在（Phase 218：名称去掉「台账-」前缀）', () => {
    expect(DRAWER).toContain('${detail.value.archive_no} ${stripLedgerPrefix(detail.value.name)}')
  })
})

describe('Phase 212 §2 概览：两行封顶', () => {
  it('只剩「档案名称 + 档案编号」两个描述项', () => {
    const items = OVERVIEW.match(/<el-descriptions-item/g) ?? []
    expect(items).toHaveLength(2)
    expect(OVERVIEW).toContain('label="档案名称"')
    expect(OVERVIEW).toContain('label="档案编号"')
  })

  it('九个老字段一个都不在模板里（不是靠 v-if 藏）', () => {
    for (const label of [
      'label="档案类型"',
      'label="栏目"',
      'label="学年"',
      'label="负责人"',
      'label="上传人"',
      'label="档案状态"',
      'label="最近更新"',
      'label="截止日期"',
      'label="说明"',
    ]) {
      expect(OVERVIEW).not.toContain(label)
    }
  })

  it('连带清掉了只为老字段服务的 import（RoleTag / 状态工具 / conversion）', () => {
    expect(OVERVIEW).not.toContain('RoleTag')
    expect(OVERVIEW).not.toContain('archiveStatusTagWithAmend')
    expect(OVERVIEW).not.toContain('archiveTypeLabel')
    expect(OVERVIEW).not.toContain('utils/conversion')
  })

  it('「编辑信息」入口与「修改中」提示不受影响', () => {
    expect(OVERVIEW).toContain("emit('edit-info')")
    expect(OVERVIEW).toContain('v-if="inAmendDraft"')
  })
})
