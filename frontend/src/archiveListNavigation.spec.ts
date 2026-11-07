import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const source = readFileSync('src/views/ArchivesView.vue', 'utf8')

describe('management archive list navigation', () => {
  it('opens details from the card itself, not a details button', () => {
    // Phase 152：统一卡片行 —— 点卡片空白区打开详情
    expect(source).toContain('@open="openDetail(row)"')
    expect(source).not.toContain('@row-click="onArchiveRowClick"')
    expect(source).not.toMatch(/@click(?:\.stop)?="openDetail\(row\)"/)
    // 方案 §2：不再保留「详情」按钮与 `⋯` 菜单
    expect(source).not.toContain('>详情</el-button>')
    expect(source).not.toContain('⋯')
  })

  it('keeps checkbox off navigation; single-record actions live in the card action slot', () => {
    // 复选框由共用卡片行内部 `@click.stop` 兜住，点勾选不会打开详情
    expect(source).toContain('@select="toggleSelect(row, $event)"')
    // Phase 168：单条下载 / 删除 / 恢复 / 永久删除 → **卡片右侧操作区**
    // （`data-action` 由共用行统一回抛，本视图只做分发；不再走详情抽屉的附加动作）
    expect(source).toContain('<template #actions>')
    expect(source).toContain('@action="onRowAction(row, $event)"')
    for (const key of ['download', 'restore', 'delete']) {
      expect(source).toContain(`data-action="${key}"`)
    }
    expect(source).not.toContain('@click.stop="onDownload(row)"')
    expect(source).not.toContain('@click.stop="onDelete(row)"')
    expect(source).not.toContain('data-action="revoke"')
    expect(source).toContain('data-action="purge"')
  })

  it('uses full-width project panes without old view or description columns', () => {
    const board = readFileSync('src/components/ProjectArchiveBoard.vue', 'utf8')
    const lists = board.slice(board.indexOf('<template>'), board.indexOf('<AppFormDialog'))
    // Phase 180：表格行点击 → 卡片 @open（仍是同一个 openView，打开的还是原详情抽屉）
    expect(lists).toContain('@open="openView(row)"')
    expect(lists).not.toContain('@row-click')
    // 老守卫（按列名跳过「操作」列）已无意义：卡片操作区统一 stopPropagation
    expect(board).not.toContain('onProjectRowClick')
    expect(lists).not.toMatch(/>\s*查看\s*</)
    expect(lists).not.toContain('label="说明"')
    expect(board).toMatch(/\.board-columns\s*\{\s*display: block;\s*width: 100%;/)
  })

  it('removes the obsolete void and delete actions from maintenance configuration', () => {
    const config = readFileSync('src/components/MaintenanceConfigPanel.vue', 'utf8')
    expect(config).not.toContain('onVoidArchive')
    expect(config).not.toContain('voidMaintenanceArchive')
    expect(config).toContain('@click.stop="onCancel(row)"')
    expect(config).not.toContain('@click.stop="onDelete(row)"')
  })

  it('keeps enlarged detail dialogs open when clicking the backdrop', () => {
    const detail = readFileSync('src/components/ArchiveDetailDrawer.vue', 'utf8')
    expect(detail).toContain('width="94vw"')
    expect(detail).toContain(':close-on-click-modal="false"')
    expect(detail).toContain(':before-close="onBeforeClose"')
    expect(detail).toContain('min-height: 76vh;')
    const board = readFileSync('src/components/ProjectArchiveBoard.vue', 'utf8')
    expect(board.match(/:close-on-click-modal="false"/g)).toHaveLength(2)
  })

  it('has no operation column in the personal maintenance list', () => {
    const panel = readFileSync('src/components/MyMaintenancePanel.vue', 'utf8')
    const lists = panel.slice(panel.indexOf('<template>'), panel.indexOf('<AppFormDialog'))
    expect(lists).not.toContain('label="操作"')
    // 2026-10-17 卡片化（Phase 151/152）：点卡片 → 详情抽屉；配置类操作直接留在卡片
    expect(lists).toContain('@open="openArchiveDetail(row)"')
    expect(lists).not.toContain('@row-click="openArchiveDetail"')
    expect(lists).toContain('@click.stop="onCancel(row)"')
    expect(lists).not.toContain('⋯')
  })
})
