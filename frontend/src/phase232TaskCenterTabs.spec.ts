import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

/**
 * Phase 232（2026-11-20 用户裁决）：**教研室主任**的项目中心只剩
 * 「我维护的档案 / 待我审核」两个页签。
 *
 * 用户原话（贴的是教研室主任账号的项目中心截图）：
 *
 * > 教研室主任账号维护档案配置去掉这功能已经实现了，项目档案功能去掉
 *
 * - 「维护档案配置」撤掉的原因：配置维护档案（分配 / 改派 / 催办 / 撤销）已经在
 *   档案中心的行内「分配 / 批量分配」里实现（Phase 226/227），同一个能力两个入口只会
 *   让人分不清该用哪个。
 * - 「项目档案」撤掉的原因：它是**学院 / 超管**的发布与进度工作台（`CollegeProjectPanel`
 *   / `ProjectArchiveBoard`），教研室在 Phase 226 之后不再发布学年任务，点进去恒为
 *   「暂无项目」。
 *
 * 这里钉的是**角色矩阵**与「深链不许落到不存在的页签」这两条，避免以后又长回去。
 */

const SOURCE = readFileSync('src/views/TaskCenterView.vue', 'utf8').replace(/\r\n/g, '\n')

function slice(start: string, len: number): string {
  const idx = SOURCE.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return SOURCE.slice(idx, idx + len)
}

describe('项目中心页签矩阵（Phase 232）', () => {
  it('「项目档案」只给学院 / 超管，教研室主任没有', () => {
    expect(SOURCE).toContain('<el-tab-pane v-if="canProjectView && !isDepartment" name="projects">')
    // availableTabs 必须与模板同源，否则深链能切到没有渲染的页签
    expect(slice('const availableTabs', 400)).toContain(
      "if (canProjectView.value && !isDepartment.value) names.push('projects')",
    )
  })

  it('「维护档案配置」只留给超管（2026-12-03：学院管理员也去掉了）', () => {
    expect(SOURCE).not.toContain('maintenance-config-dept')
    expect(SOURCE).toContain('name="maintenance-config"')
    // 改前是 `isCollege.value`（学院管理员）；用户口径「院系管理员的维护档案配置功能去掉」
    expect(slice('const availableTabs', 500)).toContain(
      "if (isSuper.value && canProjectView.value) names.push('maintenance-config')",
    )
    expect(slice('const availableTabs', 500)).not.toContain(
      "isCollege.value && canProjectView.value) names.push('maintenance-config')",
    )
  })

  it('教研室主任的兜底页签是「当期档案」（Phase 233 起），项目档案不能当兜底', () => {
    const body = slice('function firstAvailableTab', 420)
    // 项目档案只给学院 / 超管
    expect(body).toContain("if (canProjectView.value && !isDepartment.value) return 'projects'")
    // 教研室落到「当期档案」，没有该页签再看「我维护的档案」
    expect(body).toContain("if (canCurrentYear.value) return 'current-year'")
    expect(body).toContain("if (canSelfMaintain.value) return 'my-maintenance'")
  })

  it('旧深链（dispatch / config / projects …）落到真实存在的页签', () => {
    const body = slice('const LEGACY_TABS', 400)
    expect(body).toContain("dispatch: 'projects'")
    expect(body).toContain("config: 'maintenance-config'")
    // 初始化时逐项校验角色，落不到就退回 firstAvailableTab()
    const init = slice('const tab = ref<string>(', 700)
    expect(init).toContain("wanted === 'projects' && canProjectView.value && !isDepartment.value")
    expect(init).toContain('return firstAvailableTab()')
  })
})
