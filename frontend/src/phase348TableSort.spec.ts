/**
 * Phase 348（2026-12-23 用户口径）：「为现有的表格选择表格插件，实现排序，搜索筛选等功能，
 * 审核功能表格也是相同要求」。
 *
 * 项目沿用 Element Plus `el-table` 的 `sortable="custom"` + `useTableSort` composable：
 * - 服务端分页（档案检查 / 人员 / 日志 / 统计教师）→ `useServerTableSort`，走后端白名单；
 * - 前端全量（审批待办 / 审核授权 / 材料清单 / 统计维度等）→ `useClientTableSort`，全量排序后切片。
 * 这里用源码契约锁住覆盖面，避免「只改了少数页面」或回归成前端只排当前页。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

/** 服务端分页 + 排序的页面（必须走后端白名单，不能前端只排当前页）。 */
const SERVER_SORT_FILES = [
  './views/ArchiveCheckView.vue',
  './views/UsersView.vue',
  './views/LogsView.vue',
  './views/StatisticsView.vue',
]

/** 前端全量排序 + 分页切片的页面（含审核相关表格）。 */
const CLIENT_SORT_FILES = [
  './views/TaskCenterView.vue', // 待我审核
  './views/ReviewGrantsView.vue', // 审核授权
  './views/ArchiveCheckStatsView.vue', // 评级统计
  './views/AcademicYearsView.vue',
  './views/RolesView.vue',
  './views/OrganizationView.vue',
  './views/SystemConfigsView.vue',
  './views/ConfigCenterView.vue',
  './components/ArchiveEntryContent.vue',
  './components/ArchiveOverviewTab.vue',
  './components/ArchiveHistoryTab.vue',
  './components/CollegeProjectPanel.vue',
  './components/CurrentYearDeptStatsTable.vue',
]

describe('Phase 348 表格列排序覆盖契约', () => {
  it.each(SERVER_SORT_FILES)('%s 接入服务端列排序', (rel) => {
    const src = source(rel)
    expect(src).toContain('useServerTableSort')
    expect(src).toContain('@sort-change')
    expect(src).toContain('sortable="custom"')
    expect(src).toContain('sort_by:')
  })

  it.each(CLIENT_SORT_FILES)('%s 接入全量列排序', (rel) => {
    const src = source(rel)
    expect(src).toContain('@sort-change')
    expect(src).toContain('sortable="custom"')
    expect(
      src.includes('useClientTableSort') || src.includes('orderFromElement'),
    ).toBe(true)
  })

  it('审核检查页与审批待办都具备搜索筛选入口', () => {
    expect(source('./views/ArchiveCheckView.vue')).toContain('placeholder="档案名称或编号"')
    expect(source('./views/TaskCenterView.vue')).toContain('placeholder="搜索档案名称 / 编号 / 提交人"')
    expect(source('./views/ReviewGrantsView.vue')).toContain('placeholder="搜索审核人"')
  })
})
