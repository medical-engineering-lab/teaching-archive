/**
 * Phase 151（2026-10-17 用户裁决）：两个维护面板**只改界面** —— 宽表改学年分组卡片、
 * 状态文案统一、操作收进 `⋯`、说明收进标题旁的 `?`。
 *
 * 明确**不改**：后端接口、权限与数据范围、提交 / 撤销 / 改派 / 催办 / 修改配置的业务行为
 * （处理函数一律原样复用，本文件只钉「入口摆在哪、文案是什么」）。
 *
 * 可证伪：把任一页面改回 `el-table` 宽表、恢复 `el-alert` 灰条、或把状态文案改回
 * `维护中 / 已确认`，本文件都会红。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  maintenanceCardState,
  maintenanceCardStateLabel,
  termWord,
} from '@/utils/maintenanceStatus'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 只保留 `<template>` 之后的部分（= 真正渲染区），去掉注释，避免「只写在注释里」误判。 */
function renderArea(text: string): string {
  const stripped = text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
  const i = stripped.indexOf('<template>')
  return i < 0 ? '' : stripped.slice(i)
}

/** 主列表区（卡片列表 → 分页），不含下方的弹窗（配置页详情里仍有「历史记录」表）。 */
function listArea(text: string): string {
  const tpl = renderArea(text)
  const start = tpl.indexOf('class="card-list"')
  const end = tpl.indexOf('<AppFormDialog')
  return start < 0 ? tpl : tpl.slice(start, end < 0 ? undefined : end)
}

const CONFIG = source('./components/MaintenanceConfigPanel.vue')
const PANEL = source('./components/MyMaintenancePanel.vue')

describe('Phase 151 §三：统一状态文案（待维护 / 草稿 / 已提交 / 已撤销）', () => {
  it('三态归一：没有材料 = 待维护；有内容未提交 = 草稿；其余存量 = 已提交', () => {
    expect(maintenanceCardState(null)).toBe('pending')
    expect(maintenanceCardState('pending')).toBe('pending')
    expect(maintenanceCardState('draft')).toBe('draft')
    expect(maintenanceCardState('finalized')).toBe('finalized')
    // 存量状态一律归「已提交」，不再出现「已确认 / 维护中」
    for (const legacy of ['submitted', 'reviewing', 'completed', 'archived', 'locked']) {
      expect(maintenanceCardState(legacy), legacy).toBe('finalized')
    }
    expect(maintenanceCardState('draft', 'cancelled')).toBe('cancelled')
  })

  it('标签：不再有 active / 已确认 / 维护中', () => {
    expect(maintenanceCardStateLabel('pending')).toBe('待维护')
    expect(maintenanceCardStateLabel('draft')).toBe('草稿')
    expect(maintenanceCardStateLabel('finalized')).toBe('已提交')
    expect(maintenanceCardStateLabel('draft', 'cancelled')).toBe('已撤销')
    expect(termWord(0)).toBe('全学年')
    expect(termWord(1)).toBe('第一学期')
    expect(termWord(2)).toBe('第二学期')
  })

  it('两个维护面板的渲染区不再出现旧说法', () => {
    for (const raw of [CONFIG, PANEL]) {
      const tpl = renderArea(raw)
      expect(tpl).not.toContain('维护中')
      expect(tpl).not.toContain('已确认')
      // 精确到「值」：`is-active` 是 Phase 239 新增的选中态 class，不算旧状态文案
      expect(tpl).not.toMatch(/['"]active['"]/)
    }
  })
})

describe('Phase 151 §一/§二：宽表 → 学年分组卡片', () => {
  it('两个面板都有卡片、学年分组、分页；主列表不再用 el-table', () => {
    for (const raw of [CONFIG, PANEL]) {
      const list = listArea(raw)
      // Phase 152：卡片行统一走共用组件 `ArchiveCompactRow`（两面板视觉一致）
      expect(list).toContain('<ArchiveCompactRow')
      expect(list).toContain('year-group')
      expect(list).not.toContain('<el-table')
      expect(list).not.toContain('label="操作"')
      expect(list).not.toContain('@row-click')
      // Phase 343：分页器统一成 `TablePager`（全站一份，见 phase343PagerUnification.spec.ts）
      expect(renderArea(raw)).toContain('<TablePager')
    }
  })

  it('说明从整条灰底提示收进标题旁的 `?`', () => {
    for (const raw of [CONFIG, PANEL]) {
      const tpl = renderArea(raw)
      expect(tpl).not.toContain('<el-alert')
      expect(tpl).toContain('<QuestionFilled />')
      expect(tpl).toContain('class="help-icon"')
      expect(tpl).toContain('panel-title')
    }
  })

  it('配置页：配置类操作直接摆在卡片上（Phase 152 起不再用 `⋯` 收纳），处理函数不变', () => {
    const tpl = renderArea(CONFIG)
    // Phase 152：改派 / 催办 / 修改配置 / 撤销(删除) 全部直接可见，`⋯` 菜单已下线
    expect(tpl).not.toContain('el-dropdown')
    expect(tpl).not.toContain('⋯')
    for (const label of ['改派', '催办', '修改配置', '撤销']) {
      expect(tpl).toContain(label)
    }
    // 处理函数原样复用（不得趁改界面改行为）
    expect(tpl).toContain('@click.stop="onCancel(row)"')
    expect(tpl).not.toContain('@click.stop="onDelete(row)"')
    expect(tpl).toContain('@click.stop="onReassign(row)"')
    expect(tpl).toContain('@click.stop="onRemind(row)"')
    expect(tpl).toContain('@click.stop="onEditConfig(row)"')
  })

  it('配置页：状态筛选已下线，列表改由后端与卡片状态展示', () => {
    expect(CONFIG).not.toContain('statusFilter')
  })

  it('维护档案页：学年下拉 + 状态统计卡，都只过滤已加载列表', () => {
    const tpl = renderArea(PANEL)
    expect(tpl).toContain('placeholder="全部学年"')
    // Phase 239（2026-11-20 用户裁决）：类型三段筛选（全部 / 维护档案 / 项目档案）
    // 与状态下拉**都撤掉**，换成四张可点击的状态卡（应报 / 待填报 / 审核中 / 已归档）。
    expect(tpl).not.toContain('ArchiveTypeFilter')
    expect(tpl).not.toContain('TYPE_FILTERS')
    expect(tpl).not.toContain('STATE_FILTERS')
    expect(tpl).toContain('stat-bar')
    expect(tpl).toContain('v-for="card in statCards"')
    expect(tpl).toContain('@click="selectStat(card.key)"')
    // 「配置我的维护档案」入口同批下线（档案由院系发布学年任务铺开）
    expect(tpl).not.toContain('配置我的维护档案')
    // 前端过滤：请求里不再带 status / term；
    // Phase 153 C2：改为按 total 拉全（`fetchAllPages`），不再固定 page_size=100
    expect(PANEL).toContain('fetchAllPages')
    expect(PANEL).not.toContain('status: statusFilter.value')
    expect(PANEL).not.toContain('term: termFilter.value')
    // Phase 239 推翻 Phase 150 在本页的口径：归档行**必须下发**，否则「已归档」卡恒为 0
    expect(PANEL).toContain('include_archived: true')
  })

  it('我维护页：默认展开当前学年；卡片给撤销 / 终态删除记录，点卡片进详情', () => {
    expect(PANEL).toContain('function currentAcademicYear')
    expect(PANEL).toContain('expandedYears')
    expect(PANEL).toContain('function toggleYear')
    const tpl = renderArea(PANEL)
    // Phase 152：档案类操作（填报 / 查看 / 材料 / 历史）统一进详情 → 点卡片打开
    expect(tpl).toContain('@open="openArchiveDetail(row)"')
    // 配置类操作留在卡片；`⋯` 菜单已下线
    expect(tpl).toContain('@click.stop="onCancel(row)"')
    expect(tpl).toContain('@click.stop="onDeleteRecord(row)"')
    expect(tpl).toContain('canDeleteRecord(row)')
    expect(tpl).not.toContain('el-dropdown')
  })
})
