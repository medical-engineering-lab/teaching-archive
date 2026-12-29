/**
 * Phase 293（2026-12-03 用户截图：删条目时红条提示「栏目仍被引用」）：
 *
 * > 这种怎么办
 *
 * ```text
 * 病象  条目下已经有档案/任务 → 「删除条目」被后端 409 拒绝，用户没别的办法把它从目录里去掉。
 * 定案  加「停用条目 / 启用条目」（status 0/1）：
 *       · 停用不删档案，只是不再出现在表格配置与学年任务（后端 `_leaf_categories` 只取 status=1）；
 *       · 删除失败时弹窗引导「改为停用」；
 *       · 停用的条目默认不列，勾「含已停用」可找回并启用回来。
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

const VIEW = source('./views/ConfigCenterView.vue')
const SERVICE = source('../../backend/app/services/annual_task_service.py')

describe('Phase 293 条目停用 / 启用', () => {
  it('停用/启用搬到工具栏，作用于选中的条目', () => {
    expect(VIEW).toContain("{{ selectedGroup?.status === 0 ? '启用条目' : '停用条目' }}")
    expect(VIEW).toContain('@click="selectedGroup && onToggleGroupStatus(selectedGroup)"')
    expect(VIEW).toContain('await setCategoryStatus(group.catId, nextStatus)')
  })

  it('删除被引用时引导「改为停用」', () => {
    const head = VIEW.indexOf('async function onDeleteGroup(')
    const body = VIEW.slice(head, head + 2000)
    expect(body).toContain("message.includes('引用')")
    expect(body).toContain("'改为停用'")
    expect(body).toContain('await setCategoryStatus(group.catId, 0)')
  })

  it('停用的条目默认不列，勾「含已停用」可找回', () => {
    expect(VIEW).toContain('if (!showInactive.value && Number(cat.status ?? 1) === 0) continue')
    expect(VIEW).toContain('<el-tag v-if="group.status === 0"')
    expect(VIEW).toContain('已停用')
  })

  it('后端学年任务只铺 status=1 的末级栏目（停用即不下发）', () => {
    expect(SERVICE).toContain('ArchiveCategory.status == 1')
  })
})
