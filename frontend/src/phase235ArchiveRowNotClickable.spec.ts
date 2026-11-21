import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

/**
 * Phase 235（2026-11-20 用户裁决）：**档案中心列表整行不可点开** —— 「取消档案标题的连接」。
 *
 * 承接 Phase 234（详情只读）：既然档案中心只负责分配人员，那就不该有任何「链接感」。
 * 现在列表只保留**显式控件**：左侧复选框（批量分配）、右侧「分配 / 下载 / 删除」按钮。
 *
 * 三条硬口径：
 * 1. `ArchivesView` 的 `ArchiveCompactRow` 一律 `:clickable="false"`
 *    —— 组件会同时去掉 `is-clickable`（cursor / hover）、`role=button`、`tabindex` 与
 *    Enter/Space 响应，不是只关掉 `@click` 那一处；
 * 2. `@open` 挂钩保留但永不触发（`clickable=false` 时组件不 emit），
 *    将来要放开只改 `:clickable` 一处；
 * 3. 教师端卡片（`TeacherArchiveTabs`）与项目中心（`MyMaintenancePanel` /
 *    `ProjectArchiveBoard`）**不受影响** —— 填报入口不许被这条裁决牵连。
 */

const VIEW = readFileSync('src/views/ArchivesView.vue', 'utf8').replace(/\r\n/g, '\n')
const ROW = readFileSync('src/components/ArchiveCompactRow.vue', 'utf8').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

describe('档案中心列表不可点开（Phase 235）', () => {
  it('列表卡片传 clickable=false', () => {
    const cards = slice(VIEW, '<ArchiveCompactRow', 900)
    expect(cards).toContain(':clickable="false"')
    // 别退化成「只摘掉 @open」——那还留着 hover / 手型 / 焦点光标
    expect(ROW).toContain("'is-clickable': clickable")
    expect(ROW).toContain('cursor: pointer')
  })

  it('`clickable=false` 时组件不派发 open、也不可聚焦（不是只判 @click）', () => {
    const onOpen = slice(ROW, 'function onOpen', 160)
    expect(onOpen).toContain('if (!props.clickable) return')
    const onKeydown = slice(ROW, 'function onKeydown', 200)
    expect(onKeydown).toContain('if (!props.clickable) return')
    // role / tabindex 也要一起撤
    expect(ROW).toContain(":role=\"clickable ? 'button' : undefined\"")
    expect(ROW).toContain(":tabindex=\"clickable ? 0 : undefined\"")
  })

  it('显式控件仍在：复选框 + 分配 / 下载 / 删除按钮', () => {
    expect(VIEW).toContain(':selectable="selectableForBatch(row)"')
    expect(VIEW).toContain('data-action="assign"')
    expect(VIEW).toContain('data-action="download"')
    expect(VIEW).toContain('data-action="delete"')
  })

  it('教师端与项目中心的卡片不受影响（仍可点开）', () => {
    for (const f of [
      'src/components/TeacherArchiveTabs.vue',
      'src/components/MyMaintenancePanel.vue',
      'src/components/ProjectArchiveBoard.vue',
    ]) {
      const src = readFileSync(f, 'utf8').replace(/\r\n/g, '\n')
      expect(src, `${f} 不该出现 clickable=false`).not.toContain(':clickable="false"')
      expect(src, `${f} 应保留 @open 入口`).toContain('@open=')
    }
  })
})
