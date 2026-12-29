/**
 * Phase 342（2026-12-05 用户口径，截图：项目中心页签）：
 *
 * > 项目档案改为项目发布
 *
 * ```text
 * 只改**页签文案**，一处也不许连带改：
 * - `name="projects"` 是深链与 `availableTabs` / `firstAvailableTab()` / `LEGACY_TABS` 的共用键
 *   （`phase232TaskCenterTabs.spec.ts` 全套钉着），改了整页会空白 / 深链失效；
 * - 能力位 `canProjectView && !isDepartment` 不变 —— 这个页签本来就只给学院 / 超管。
 * ```
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

const VIEW = source('./views/TaskCenterView.vue')

/** 页签 label 片段（`<span class="tab-label">` 那段，**已剥掉 HTML 注释**）。 */
function labelBlock(paneName: string): string {
  const pane = VIEW.indexOf(`name="${paneName}"`)
  expect(pane, `找不到页签 ${paneName}`).toBeGreaterThan(-1)
  const start = VIEW.indexOf('<span class="tab-label">', pane)
  const end = VIEW.indexOf('</span>', start)
  return VIEW.slice(start, end).replace(/<!--[\s\S]*?-->/g, '')
}

describe('Phase 342：页签「项目发布」', () => {
  it('学院 / 超管的那个页签叫「项目发布」', () => {
    expect(labelBlock('projects')).toContain('项目发布')
    expect(labelBlock('projects')).not.toContain('项目档案')
  })

  it('页签 name 与深链键不动（改文案不能打挂路由）', () => {
    expect(VIEW).toContain('<el-tab-pane v-if="canProjectView && !isDepartment" name="projects">')
    expect(VIEW).toContain("names.push('projects')")
    expect(VIEW).toContain("dispatch: 'projects'")
  })

  it('其他页签的文案没被顺手改掉', () => {
    // 只按「项目档案」这个词做反向断言会误伤注释与档案类型文案，故按页签块逐个核对
    expect(labelBlock('current-year')).toContain('当期档案')
    expect(labelBlock('my-maintenance')).toContain('维护档案')
    expect(labelBlock('review')).toContain('待我审核')
  })
})
