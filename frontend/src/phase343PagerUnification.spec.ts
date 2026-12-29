/**
 * Phase 343（2026-12-06 用户口径，截图：`共 95 条 | 50条/页 | ‹ 1 2 ›`）：
 *
 * > 将所有的分页都统一成这种样式
 *
 * ```text
 * 改前：全站两套分页
 *   ✅ TablePager（共 N 条 / N 条每页 / 页码）—— 填报页、材料清单、历史记录、档案检查…
 *   ❌ 裸 <el-pagination>（只有「上一页 页码 下一页」）—— 档案中心、人员、日志、通知、统计、
 *      维护配置、维护档案、教师端「我的档案」，且各自写死 PAGE_SIZE=10 / 20
 * 改后：只有 TablePager 一种。每页条数走 `useTablePageSize()`（默认 20，20/50/100 全站共享 + 记住）。
 * ```
 *
 * 服务端分页的页面（档案中心 / 人员 / 日志 / 统计）必须同时监听 `update:page` 与
 * `update:page-size`：页码没越界时翻条数不会产生 `update:page`，只听它就会"换了条数但没重查"。
 */
import { readdirSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

/** 递归收集 `src/` 下所有 .vue 源文件（跳过测试与 node_modules）。 */
function allVue(): Array<{ name: string; text: string }> {
  const root = decodeURIComponent(new URL('.', import.meta.url).pathname).replace(/^\/+/, '')
  const out: Array<{ name: string; text: string }> = []
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = `${dir}/${entry.name}`
      if (entry.isDirectory()) {
        walk(full)
        continue
      }
      if (!entry.name.endsWith('.vue')) continue
      out.push({ name: full, text: readFileSync(full, 'utf-8').replace(/\r\n/g, '\n') })
    }
  }
  walk(root)
  return out
}

const PAGES: Record<string, string> = {
  '档案中心': './views/ArchivesView.vue',
  '人员管理': './views/UsersView.vue',
  '日志': './views/LogsView.vue',
  '通知中心': './views/NotificationsView.vue',
  '统计分析': './views/StatisticsView.vue',
  '维护配置': './components/MaintenanceConfigPanel.vue',
  '维护档案': './components/MyMaintenancePanel.vue',
  '教师端我的档案': './components/TeacherArchiveTabs.vue',
}

describe('全站分页只有一套：TablePager', () => {
  it('除了 TablePager 自己，没有任何 .vue 还在用裸 el-pagination', () => {
    const offenders = allVue()
      .filter((file) => !file.name.endsWith('TablePager.vue'))
      .filter((file) => file.text.includes('el-pagination'))
      .map((file) => file.name)
    expect(offenders).toEqual([])
  })

  it('原先八个各写一套的页面都换成了 TablePager', () => {
    for (const [label, rel] of Object.entries(PAGES)) {
      const text = source(rel)
      expect(text, label).toContain("import TablePager from '@/components/TablePager.vue'")
      expect(text, label).toContain('<TablePager')
      expect(text, label).not.toContain('const PAGE_SIZE')
    }
  })

  it('服务端分页的页面同时监听翻页与换条数（否则换条数不重查）', () => {
    for (const rel of [
      './views/ArchivesView.vue',
      './views/UsersView.vue',
      './views/LogsView.vue',
      './views/StatisticsView.vue',
    ]) {
      const text = source(rel)
      expect(text, rel).toContain('@update:page=')
      expect(text, rel).toContain('@update:page-size=')
    }
  })

  it('每页条数一律来自 `useTablePageSize`，不再写死 10 / 20', () => {
    for (const rel of Object.values(PAGES)) {
      const text = source(rel)
      expect(text, rel).toContain('useTablePageSize')
      // 写死的条数只允许出现在「默认值」这类非分页语境里，这里直接禁掉分页常量
      expect(text, rel).not.toMatch(/const PAGE_SIZE = \d+/)
    }
  })
})

describe('TablePager 的对外契约（服务端分页靠它）', () => {
  it('非受控模式换条数会抛 `update:pageSize`，页码越界时同时抛 `update:page`', () => {
    const text = source('./components/TablePager.vue')
    const body = text.slice(text.indexOf('function onSizeChange('), text.indexOf('</script>'))
    expect(body).toContain("emit('update:pageSize', size)")
    expect(body).toContain("emit('update:page', next)")
  })

  it('视觉：共 N 条 / N 条每页 / 页码，Phase 349 起有数据就渲染（不再按不满一页隐藏）', () => {
    const text = source('./components/TablePager.vue')
    expect(text).toContain("'total, sizes, prev, pager, next'")
    expect(text).toContain('v-if="visible"')
    expect(text).toContain('props.total > 0')
  })
})
