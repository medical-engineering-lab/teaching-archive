/**
 * Phase 292（2026-12-03 用户反馈「没找到在删除」）：
 *
 * ```text
 * 病象  表格配置里能删「表格行」了，但**条目本身**（T30 那种、或整个 T51 条目）在界面上删不掉，
 *       组标题只有「下载 word 模板 / + 新增表格」。
 * 定案  组标题加「删除条目」——走 `DELETE /archive-categories/{id}`（软删，被引用时后端 409）。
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
const BIZ = source('./api/business.ts')

describe('Phase 292 删除档案条目', () => {
  it('「删除条目」在工具栏，作用于单选框选中的那条（Phase 299 搬迁）', () => {
    expect(VIEW).toContain('@click="selectedGroup && onDeleteGroup(selectedGroup)"')
    expect(VIEW).toContain(':disabled="!selectedGroup || !canDeleteCategory"')
    expect(VIEW).toContain('删除条目')
    expect(VIEW).toContain("authStore.hasPermission('archive_category:delete')")
  })

  it('二次确认说明"条目消失、已有档案不受影响"', () => {
    const head = VIEW.indexOf('async function onDeleteGroup(')
    const body = VIEW.slice(head, head + 900)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('已有档案与材料不受影响')
    expect(body).toContain('deleteCategory(group.catId)')
    expect(body).toContain('await loadLeafCategories(true)')
  })

  it('API 走 DELETE /archive-categories/{id}', () => {
    expect(BIZ).toContain('export async function deleteCategory(')
    expect(BIZ).toContain('`/archive-categories/${categoryId}`')
  })
})
