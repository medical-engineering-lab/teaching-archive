/**
 * Phase 238（2026-11-20 用户反馈）：上传类条目进了「我维护的档案」，标题必须显示档案名。
 *
 * 背景：`entry_mode=UPLOAD` 栏目发布的档案下**无表材料**（`form_id=None`）。服务端合成行
 * 的 `theme_name` / `form_name` / `display_no` 全为 `null`，唯一能显示名字的字段是
 * `project_name`（= `archive.name`，如「T42 教学检查记录」）。
 *
 * 风险点：`cardName()` 里原本有一条「`!row.form_id` → 返回『上传文件』」的兜底。
 * 如果它被提到 `isProjectRow()` 之前，上传类项目档案全都会退化成一堆「上传文件」，
 * 用户依旧分不清哪条是 T42。本文件把这个**判断顺序**钉死。
 *
 * 可证伪：把 `cardName()` 里两行 if 调换顺序，或改成先判 `form_id`，本文件即红。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

const PANEL = source('./components/MyMaintenancePanel.vue')

/** 取 `cardName` 函数体。 */
function cardNameBody(): string {
  const start = PANEL.indexOf('function cardName(')
  expect(start, 'MyMaintenancePanel 里找不到 cardName()').toBeGreaterThan(-1)
  const end = PANEL.indexOf('\n}', start)
  return PANEL.slice(start, end)
}

describe('Phase 238 · 我维护的档案：上传类条目的标题来源', () => {
  it('项目档案先判 isProjectRow，再考虑 form_id', () => {
    const body = cardNameBody()
    const projectAt = body.indexOf('isProjectRow(row)')
    const noFormAt = body.indexOf('!row.form_id')
    expect(projectAt).toBeGreaterThan(-1)
    expect(noFormAt).toBeGreaterThan(-1)
    expect(projectAt, 'isProjectRow 必须排在 !row.form_id 之前，否则上传类会显示「上传文件」').toBeLessThan(
      noFormAt,
    )
  })

  it('项目档案标题取 project_name（服务端合成行唯一有值的名字字段）', () => {
    expect(cardNameBody()).toContain('row.project_name')
  })

  it('无表兜底只留给非项目的维护档案', () => {
    // 兜底文案仍在（维护档案确实可能无表），但语义必须是「非项目行的兜底」
    expect(PANEL).toContain("if (!row.form_id) return '上传文件'")
  })

  it('卡片标题渲染走 cardName，不是直接拼 form_name', () => {
    expect(PANEL).toMatch(/cardName\(row\)/)
  })
})
