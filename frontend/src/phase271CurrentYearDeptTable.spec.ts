/**
 * Phase 271（2026-12-03 用户裁决，截图是统计分析的「教研室维度」表）：
 *
 * > 将这个表格加到项目管理-当期档案教研室列表上方
 *
 * ```text
 * 为什么：当期档案下面那串折叠组只有「已归档 / 完成率 / 待处理」三个数，
 *        院系负责人看不出哪个教研室「审核中 / 已退回 / 逾期」多。
 * 口径：与统计分析页**同一个接口**（GET /statistics/departments，按 data_scope 收口），
 *      数字与「统计分析 → 教研室维度」逐字一致；这里不下钻（那是统计页的活儿）。
 * ```
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const COMPONENT = source('./components/CurrentYearDeptStatsTable.vue')
const PANEL = source('./components/CurrentYearArchivesPanel.vue')

describe('Phase 271 §1 新组件：与统计分析同一接口、同一套列', () => {
  it('数据来自 fetchStatisticsDepartments（不另算一套）', () => {
    expect(COMPONENT).toContain("import { fetchStatisticsDepartments, type DimensionStatRow } from '@/api/business'")
    expect(COMPONENT).toContain('await fetchStatisticsDepartments(props.year ?? undefined)')
  })

  it('九列与截图一致', () => {
    for (const label of ['名称', '档案数', '应提交', '待提交', '审核中', '已退回', '已归档', '逾期', '完成率']) {
      expect(COMPONENT).toContain(`label="${label}"`)
    }
  })

  it('完成率按百分比着色，且夹在 0–100', () => {
    expect(COMPONENT).toContain('function clampPercent')
    expect(COMPONENT).toContain('function rateColor')
    expect(COMPONENT).toContain(':percentage="clampPercent(row.completion_rate)"')
  })

  it('换学年会重拉', () => {
    expect(COMPONENT).toContain('watch(\n  () => props.year,')
  })
})

describe('Phase 271 §2 挂在「当期档案」的分组列表**上方**', () => {
  it('面板引用了组件，且只给学院 / 超管看（教研室的表就一行本室，没意义）', () => {
    expect(PANEL).toContain("import CurrentYearDeptStatsTable from '@/components/CurrentYearDeptStatsTable.vue'")
    expect(PANEL).toContain('<CurrentYearDeptStatsTable v-if="showDeptStats" :year="startYear" />')
    expect(PANEL).toContain("const showDeptStats = computed(")
    expect(PANEL).toContain("authStore.dataScope === 'COLLEGE'")
  })

  it('位置在统计卡之后、折叠分组之前', () => {
    const tableIndex = PANEL.indexOf('<CurrentYearDeptStatsTable')
    const statsIndex = PANEL.indexOf('class="current-year-stats"')
    const groupIndex = PANEL.indexOf('v-for="group in groups"')
    expect(statsIndex).toBeGreaterThan(-1)
    expect(groupIndex).toBeGreaterThan(-1)
    expect(tableIndex).toBeGreaterThan(statsIndex)
    expect(tableIndex).toBeLessThan(groupIndex)
  })
})
