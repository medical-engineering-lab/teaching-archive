/**
 * 「**能力位必须有渲染点**」—— 2026-10-13 用户裁决新增的**防复活**断言。
 *
 * 事故原型：后端下发的能力位（`can_void_archive` / `can_cancel_assignment` /
 * `void_blocked_reason` / `cancel_blocked_reason`）被前端读到了，但**一个渲染点都没有** ——
 * 「操作」列整列被替换成行点击后，能力在**数据里存在**、在**界面上看不到**，
 * 于是变成**静悄悄的功能丢失**：不留变更记录、不报错、绿灯也不响。
 *
 * 本文件把它变成硬约束（与 `scripts/_check_deps.py` 的合成反例同一条纪律）：
 *
 * 1. 凡前端读取的**列表能力位**，必须能在某个组件的 `<template>` 里追到渲染点；
 * 2. 自服务面板的「能力位 → 传出 → 抽屉渲染 → 回抛处理」四段通路必须齐全。
 *
 * **可证伪**（改回旧行为它必须变红）：去掉 `MaintenanceConfigPanel` 的
 * `v-if="row.cancel_blocked_reason"` 那类渲染点、去掉 `MyMaintenancePanel` 的
 * `:extra-actions`、或去掉抽屉的 `v-for="action in extraActionList"`，本文件都会红。
 *
 * ⚠️ `can_void_archive` 是**例外**：配置页用它是有记录的**有意下线**
 * （`src/archiveListNavigation.spec.ts`「removes the obsolete void action from …」），
 * 故它的渲染点在**自服务面板的档案详情抽屉链路**，不在配置页。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/**
 * 只保留 `<template>` 之后的部分（= 真正的**渲染点**），并去掉 JS 块 / 行注释与 HTML 注释
 * —— 否则「只写在注释里」会被误判成有渲染点。
 */
function renderArea(text: string): string {
  const stripped = text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
  const i = stripped.indexOf('<template>')
  return i < 0 ? '' : stripped.slice(i)
}

const PANEL = source('./components/MyMaintenancePanel.vue')
const CONFIG = source('./components/MaintenanceConfigPanel.vue')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')

describe('能力位必须有渲染点（2026-10-13 用户裁决）', () => {
  it('`can_void_archive` / `void_blocked_reason`：Phase 163 起**整个能力下线**，不再有渲染点', () => {
    // 这条规则原本是「能力位必须有渲染点」。Phase 163（2026-10-19 用户裁决）
    // 把维护档案的「作废」整体取消（撤销 = 整档物理删除），于是这个能力位
    // **没有对应的用户动作**了 —— 它落在另一种合法结局：**不渲染，也不上报**。
    //
    // 所以断言的形状反过来：任何一个页面的渲染区都不许再读它。
    // 若哪天又把「作废」加回来，这里必须同步改回「四段通路齐全」的写法。
    expect(renderArea(CONFIG)).not.toContain('can_void_archive')
    expect(renderArea(PANEL)).not.toContain('can_void_archive')
    expect(renderArea(PANEL)).not.toContain('void_blocked_reason')
    expect(renderArea(PANEL)).not.toContain('row.can_void_archive')
  })

  it('`can_cancel_assignment` / `cancel_blocked_reason`：配置页操作列 + 卡片都有渲染点', () => {
    const tpl = renderArea(CONFIG)
    expect(tpl).toContain('row.can_cancel_assignment === false')
    expect(tpl).toContain('row.cancel_blocked_reason')
    // 自服务面板：撤销在卡片上（Phase 152 的位置没变）
    expect(PANEL).toContain('row.can_cancel_assignment === false')
    expect(PANEL).toContain('row.cancel_blocked_reason')
  })

  it('自服务面板：抽屉不再承载档案级动作，卡片的撤销仍在', () => {
    // Phase 168（2026-10-20 用户裁决）：档案级动作（下载 / 删除 / 恢复 / 永久删除）
    // 迁到**档案卡片**，抽屉的 `extraActions` prop / `extra-action` emit /
    // `extraActionList` 整块下线 —— 不再是「组件支持、只是没人传」。
    const drawerTpl = renderArea(DRAWER)
    expect(drawerTpl).not.toContain('extraActionList')
    expect(drawerTpl).not.toContain('extra-action')
    expect(DRAWER).not.toContain('extraActions?:')
    // 抽屉顶部只剩主操作
    expect(drawerTpl).toContain('<ArchivePrimaryAction')
    // MyMaintenancePanel 本来就不传
    expect(renderArea(PANEL)).not.toContain(':extra-actions="archiveDrawerExtraActions"')
    expect(PANEL).not.toContain("key === 'void'")
    expect(PANEL).not.toContain("key === 'cancel'")
    expect(PANEL).not.toContain("key === 'delete'")
    // 撤销 + 终态删除记录都留在卡片；删除只认后端 can_delete_record
    const panelTpl = renderArea(PANEL)
    expect(panelTpl).toContain('@click.stop="onCancel(row)"')
    expect(panelTpl).toContain('@click.stop="onDeleteRecord(row)"')
    expect(panelTpl).toContain('canDeleteRecord(row)')
  })

  it('`item_id`（材料缺失）：坏配置行不再展示，也不提供用户端修复入口', () => {
    const tpl = renderArea(PANEL)
    expect(PANEL).toContain('if (row.item_id === null) return false')
    expect(tpl).not.toContain('repairMissingItem(row)')
    expect(tpl).not.toContain('>\n                  修复')
  })
})
