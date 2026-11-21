/**
 * Phase 152（2026-10-17 用户裁决）：**档案列表统一卡片行**。
 *
 * 四条裁决 / 三个落位在本文件里钉住，可证伪：
 *
 * 1. 四个页面（维护档案配置 / 我维护的档案 / 教师端档案 / 管理端档案中心）共用
 *    `ArchiveCompactRow`，**不再保留**「详情」按钮与 `⋯` 菜单；
 * 2. 操作按对象分类：配置类 → 卡片；档案类 → 详情；批量 → 列表顶部；
 * 3. 交互铁律：点空白区打开详情，点复选框 / 操作按钮不外溢，禁用按钮不打开，键盘可开；
 * 4. 教师端只改展示形态，三页签与既有能力不变。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import ElementPlus from 'element-plus'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 只保留 `<template>` 之后的部分（真正渲染区），并去掉注释（避免「只写在注释里」误判）。 */
function renderArea(text: string): string {
  const stripped = text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
  const i = stripped.indexOf('<template>')
  return i < 0 ? '' : stripped.slice(i)
}

const CONFIG = source('./components/MaintenanceConfigPanel.vue')
const PANEL = source('./components/MyMaintenancePanel.vue')
const TEACHER = source('./components/TeacherArchiveTabs.vue')
const CENTER = source('./views/ArchivesView.vue')

/** 主列表区（卡片列表 → 第一个弹窗/抽屉），不含详情弹窗里的「历史记录」表。 */
function listArea(text: string): string {
  const tpl = renderArea(text)
  const start = Math.max(tpl.indexOf('card-list'), tpl.indexOf('archive-cards'))
  const ends = [
    tpl.indexOf('<AppFormDialog'),
    tpl.indexOf('<ArchiveDetailDrawer'),
    tpl.indexOf('</el-tabs>'),
  ].filter((i) => i > start)
  const end = ends.length ? Math.min(...ends) : tpl.length
  return start < 0 ? tpl : tpl.slice(start, end)
}

const PAGES: { name: string; raw: string }[] = [
  { name: '维护档案配置', raw: CONFIG },
  { name: '我维护的档案', raw: PANEL },
  { name: '教师端档案', raw: TEACHER },
  { name: '管理端档案中心', raw: CENTER },
]

describe('Phase 152 §2：四页共用同一个卡片行', () => {
  it.each(PAGES)('$name 复用 ArchiveCompactRow', ({ raw }) => {
    expect(raw).toContain("import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'")
    expect(renderArea(raw)).toContain('<ArchiveCompactRow')
  })

  it.each(PAGES)('$name 不再有「详情」按钮 / `⋯` 菜单 / 操作列', ({ raw }) => {
    const tpl = renderArea(raw)
    expect(tpl).not.toContain('⋯')
    expect(tpl).not.toContain('<el-dropdown')
    expect(tpl).not.toContain('>详情</el-button>')
    // 「历史记录」详情的表头不算列表列（只看主列表区）
    expect(listArea(raw)).not.toContain('label="操作"')
  })

  it.each(PAGES)('$name 点卡片空白区 → 既有详情 handler', ({ raw }) => {
    expect(renderArea(raw)).toMatch(/@open="[\w.]+\(row\)"/)
  })
})

describe('Phase 152 §1：配置类操作留在卡片', () => {
  it('配置页：只保留配置操作与撤销，没有删除', () => {
    const tpl = renderArea(CONFIG)
    for (const label of ['改派', '催办', '修改配置', '撤销']) {
      expect(tpl).toContain(label)
    }
    expect(tpl).toContain('@click.stop="onReassign(row)"')
    expect(tpl).toContain('@click.stop="onRemind(row)"')
    expect(tpl).toContain('@click.stop="onEditConfig(row)"')
    expect(tpl).toContain('@click.stop="onCancel(row)"')
    expect(tpl).not.toContain('@click.stop="onDelete(row)"')
    // 终态判据原样复用（未趁改界面改行为）
    expect(tpl).toContain('v-if="!isTerminalRow(row)"')
    expect(tpl).toContain('@open="onView(row)"')
  })

  it('我维护页：撤销 + 终态删除记录；无材料坏配置不展示、无修复入口', () => {
    const tpl = renderArea(PANEL)
    expect(tpl).toContain('@click.stop="onCancel(row)"')
    expect(tpl).toContain('@click.stop="onDeleteRecord(row)"')
    expect(tpl).toContain('canDeleteRecord(row)')
    expect(tpl).not.toContain('repairMissingItem(row)')
    expect(tpl).not.toMatch(/>\s*修复\s*</)
    // 坏行在 visibleRows 中直接过滤；正常行仍可打开详情
    expect(PANEL).toContain('if (row.item_id === null) return false')
    expect(tpl).toContain('@open="openArchiveDetail(row)"')
  })

  it('我维护页：抽屉里**没有**档案级入口（撤销回卡片，作废已下线）', () => {
    // Phase 152 时抽屉只剩「撤销并作废档案」；Phase 163 起「作废」不存在了
    // （撤销就是整档物理删除），抽屉不再承载任何档案级动作。
    expect(PANEL).not.toContain("key: 'void'")
    expect(renderArea(PANEL)).not.toContain('撤销并作废档案')
    expect(PANEL).not.toContain('archiveDrawerExtraActions')
    expect(PANEL).not.toContain("key: 'cancel'")
    expect(PANEL).not.toContain("key: 'delete'")
  })
})

describe('Phase 152 §3-B/C：教师端只改形态，能力不变', () => {
  it('四个页签保留', () => {
    const tpl = renderArea(TEACHER)
    // 2026-11-18：新增「档案填报」（name=assigned）并排到第一；「我维护中的档案」改名「维护档案」
    for (const name of ['assigned', 'pending', 'submitted', 'archived']) {
      expect(tpl).toContain(`name="${name}"`)
    }
    expect(tpl).toContain('档案填报')
    expect(tpl).toContain('维护档案')
    expect(tpl).toContain('已提交')
    expect(tpl).toContain('已归档')
  })

  it('教师端没有配置类操作；未归档可撤销，已归档可下载', () => {
    const tpl = renderArea(TEACHER)
    for (const label of ['改派', '催办', '修改配置', '删除记录']) {
      expect(tpl).not.toContain(label)
    }
    expect(tpl.match(/#actions/g)?.length ?? 0).toBe(2)
    expect(tpl).toContain('data-action="download"')
    expect(tpl).toContain('data-action="revoke"')
  })

  it('点卡片进详情：三个页签各自落到既有 emit 入口', () => {
    const tpl = renderArea(TEACHER)
    expect(tpl).toContain('@open="onPendingRowClick(row)"')
    expect(tpl).toContain('@open="onSubmittedRowClick(row)"')
    expect(tpl).toContain('@open="onArchivedRowClick(row)"')
  })

  it('已归档页签的「下载」回到卡片（Phase 168 改向）', () => {
    const tpl = renderArea(TEACHER)
    expect(tpl).toContain('data-action="download"')
    expect(tpl).toContain('下载')
    // 文案铁律：只能是「下载」，不许写「下载整档」
    expect(tpl).not.toContain('下载整档')
    expect(TEACHER).toContain('downloadArchiveBundleToFile(')
  })
})

describe('Phase 152 §3-D：管理端「卡片 + 批量」', () => {
  it('保留复选框、全选与批量下载/删除操作栏', () => {
    const tpl = renderArea(CENTER)
    expect(tpl).toContain(':selectable="selectableForBatch(row)"')
    expect(tpl).toContain('@select="toggleSelect(row, $event)"')
    expect(tpl).toContain(':model-value="allSelected"')
    expect(CENTER).toContain('onBatchDownload')
    expect(CENTER).toContain('onBatchDelete')
    expect(CENTER).toContain('onBatchPurge')
  })

  it('单条保留下载 / 恢复 / 删除 / 永久删除，详情抽屉不再承载', () => {
    const tpl = renderArea(CENTER)
    expect(tpl).not.toContain(':extra-actions="detailExtraActions"')
    expect(tpl).toContain('onRowAction(row,')
    for (const action of ['download', 'restore', 'delete', 'purge']) {
      expect(tpl).toContain('data-action="' + action + '"')
      expect(CENTER).toContain("key === '" + action + "'")
    }
    expect(tpl).not.toContain('data-action="revoke"')
  })
})
describe('Phase 152 §2：交互铁律（组件行为，不靠源码审查）', () => {
  /** 操作区插槽：一个可用按钮（带 data-action）+ 一个禁用按钮。 */
  const ActionSlot = defineComponent({
    render: () =>
      h('span', [
        h('button', { class: 'row-action', 'data-action': 'reassign', type: 'button' }, '改派'),
        h('button', { class: 'row-disabled', type: 'button', disabled: true }, '撤销'),
      ]),
  })

  function mountRow(props: Record<string, unknown> = {}) {
    return mount(ArchiveCompactRow, {
      global: { plugins: [ElementPlus] },
      props: {
        typeLabel: '维护档案',
        name: 'S1-1 发展史',
        statusText: '草稿',
        metaItems: ['负责人：王小明', '截止：2027-08-31', '全学年'],
        ...props,
      },
      slots: { actions: ActionSlot },
    })
  }

  it('渲染类型标签 / 名称 / 状态 / 第二行 meta', () => {
    const text = mountRow().text()
    expect(text).toContain('维护档案')
    expect(text).toContain('S1-1 发展史')
    expect(text).toContain('草稿')
    expect(text).toContain('负责人：王小明')
    expect(text).toContain('截止：2027-08-31')
  })

  it('点卡片空白区 → 打开详情', async () => {
    const wrapper = mountRow()
    await wrapper.find('.archive-row').trigger('click')
    expect(wrapper.emitted('open')).toHaveLength(1)
  })

  it('点操作按钮 → 不打开详情（且回抛 data-action）', async () => {
    const wrapper = mountRow()
    await wrapper.find('.archive-row').trigger('click')
    await wrapper.find('.row-action').trigger('click')
    expect(wrapper.emitted('open')).toHaveLength(1) // 没有增加
    expect(wrapper.emitted('action')?.[0]).toEqual(['reassign'])
  })

  it('点禁用按钮 → 不打开详情', async () => {
    const wrapper = mountRow()
    await wrapper.find('.row-disabled').trigger('click')
    expect(wrapper.emitted('open')).toBeFalsy()
  })

  it('键盘 Enter / Space 打开详情', async () => {
    const wrapper = mountRow()
    await wrapper.find('.archive-row').trigger('keydown', { key: 'Enter' })
    await wrapper.find('.archive-row').trigger('keydown', { key: ' ' })
    expect(wrapper.emitted('open')).toHaveLength(2)
    // 可点击卡片可聚焦
    expect(wrapper.find('.archive-row').attributes('tabindex')).toBe('0')
    expect(wrapper.find('.archive-row').attributes('role')).toBe('button')
  })

  it('clickable=false（坏行 / 只读行）：点不开、也不可聚焦', async () => {
    const wrapper = mountRow({ clickable: false })
    await wrapper.find('.archive-row').trigger('click')
    await wrapper.find('.archive-row').trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('open')).toBeFalsy()
    expect(wrapper.find('.archive-row').attributes('tabindex')).toBeUndefined()
    expect(wrapper.find('.archive-row').classes()).not.toContain('is-clickable')
  })

  it('复选框：切换回抛 select，且不打开详情', async () => {
    const wrapper = mountRow({ selectable: true })
    const checkbox = wrapper.find('input[type="checkbox"]')
    expect(checkbox.exists()).toBe(true)
    await checkbox.setValue(true)
    expect(wrapper.emitted('select')?.[0]).toEqual([true])
    expect(wrapper.emitted('open')).toBeFalsy()
  })
})
