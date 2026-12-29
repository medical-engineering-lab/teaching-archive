/**
 * Phase 347（2026-12-22 用户口径）：「院系管理员账号下所有以表格形式呈现内容的都增加分页功能」。
 *
 * 这里用源码契约锁住新增分页的覆盖范围：浏览器里数据不足一页时 TablePager 会按设计隐藏，
 * 肉眼看不出来；源码断言可以保证这些表确实接了统一分页组件，而不是只在少数页面生效。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

/** 学院管理员可见、且本轮补过分页的文件。 */
const FILES = [
  './views/TaskCenterView.vue',
  './views/ArchiveCheckStatsView.vue',
  './views/StatisticsView.vue',
  './views/ConfigCenterView.vue',
  './components/CollegeProjectPanel.vue',
  './components/CurrentYearDeptStatsTable.vue',
  './components/ArchiveOverviewTab.vue',
  './components/ArchiveHistoryTab.vue',
  './views/OrganizationView.vue',
  './views/AcademicYearsView.vue',
  './views/RolesView.vue',
  './views/ReviewGrantsView.vue',
]

describe('院系管理员表格分页覆盖', () => {
  it('每张表都接入全站统一的 TablePager（不是裸 el-pagination）', () => {
    for (const rel of FILES) {
      const text = source(rel)
      expect(text, rel).toContain("import TablePager from '@/components/TablePager.vue'")
      expect(text, rel).toContain('<TablePager')
      expect(text, rel).not.toContain('<el-pagination')
    }
  })

  it('表格数据绑定的是分页后的行，而不是原始全量数组', () => {
    for (const rel of FILES) {
      const text = source(rel)
      const binds = [...text.matchAll(/:data="([^"]+)"/g)].map((m) => m[1])
      expect(binds.length, rel).toBeGreaterThan(0)
      expect(
        binds.some((name) => /PageRows|pageRows|nestedArchiveRows|pagedRevisions/.test(name)),
        `${rel} 仍需绑定分页后的行：${binds.join(', ')}`,
      ).toBe(true)
    }
  })
})
