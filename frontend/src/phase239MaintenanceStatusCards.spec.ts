/**
 * Phase 239（2026-11-20 用户裁决）：「我维护的档案」→「维护档案」，并换成可点击的状态卡。
 *
 * 用户原话（贴的是项目中心那一页，顶部有 `全部(51) 维护档案(0) 项目档案(51)` +
 * 「配置我的维护档案」按钮）：
 *
 * > 教研室主任和普通教师的 我维护的档案改为维护档案，去掉配置我的维护档案，
 * > 维护档案，项目档案等选项；提供应报，已归档，审核中，待填报等点击标题，
 * > 在下面看到对应的档案
 *
 * 教师端的处置（AskUserQuestion 用户选）：**保留原有四个状态页签，只去掉类型筛选**。
 * （Phase 244 用户再次裁决：四个页签合成一个「我的档案」+ 四张状态卡 —— 见下方同名用例。）
 *
 * 可证伪：把页签文案改回「我维护的档案」、把「配置我的维护档案」按钮加回来、
 * 把 `ArchiveTypeFilter` 放回两个面板，本文件都会红。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

const VIEW = source('./views/TaskCenterView.vue')
const PANEL = source('./components/MyMaintenancePanel.vue')
const TEACHER = source('./components/TeacherArchiveTabs.vue')

describe('Phase 239 · 页签与面板改名', () => {
  it('项目中心的页签叫「维护档案」', () => {
    const at = VIEW.indexOf('name="my-maintenance"')
    expect(at, 'TaskCenterView 里找不到 my-maintenance 页签').toBeGreaterThan(-1)
    const block = VIEW.slice(at, at + 420)
    expect(block).toContain('维护档案')
    expect(block).not.toContain('我维护的档案')
  })

  it('面板标题也叫「维护档案」', () => {
    expect(PANEL).toContain('<span>维护档案</span>')
    expect(PANEL).not.toContain('<span>我维护的档案</span>')
  })

  it('深链 name 不变（`?tab=my-maintenance` 照旧可用）', () => {
    expect(VIEW).toContain('name="my-maintenance"')
    expect(VIEW).toContain('"if (canSelfMaintain.value) return \'my-maintenance\'"'.slice(1, -1))
  })
})

describe('Phase 239 · 去掉「配置我的维护档案」与类型选项', () => {
  it('面板不再有自配置入口（按钮 / 弹窗 / 选表器）', () => {
    expect(PANEL).not.toContain('openCreate')
    expect(PANEL).not.toContain('createSelfAssignments')
    expect(PANEL).not.toContain('MaintenanceFormPicker')
    expect(PANEL).not.toContain('AppFormDialog')
    // 只在文件头「用户原话」里出现这五个字，渲染区不许有
    const template = PANEL.slice(PANEL.indexOf('<template>'))
    expect(template).not.toContain('配置我的维护档案')
  })

  it('两个面板都不再有「全部 / 维护档案 / 项目档案」类型筛选', () => {
    for (const [name, src] of [
      ['MyMaintenancePanel', PANEL],
      ['TeacherArchiveTabs', TEACHER],
    ] as const) {
      // 只查代码引用：沿革注释里会提到这个组件名（说明它为何被撤）
      expect(src, `${name} 仍 import ArchiveTypeFilter`).not.toContain(
        "import ArchiveTypeFilter from",
      )
      expect(src, `${name} 模板里仍有筛选组件`).not.toContain('<ArchiveTypeFilter')
      expect(src, `${name} 仍有 typeCounts`).not.toContain('typeCounts')
      expect(src, `${name} 仍有 typeFilter`).not.toContain('typeFilter')
    }
  })

  it('教师端改成四张状态卡（Phase 244 用户裁决：四个页签合成一个「我的档案」）', () => {
    for (const tab of ['assigned', 'pending', 'submitted', 'archived']) {
      expect(TEACHER).not.toContain(`<el-tab-pane name="${tab}">`)
    }
    // 状态卡替代表达同一件事，「保留页签」的诉求由四张卡满足
    for (const label of ['应报', '待填报', '审核中', '已归档']) {
      expect(TEACHER).toContain(`label: '${label}'`)
    }
    // 列表内的组织方式改成按学年分组（类型分组标题随四页签一起下线）
    expect(TEACHER).not.toContain('type-group-title')
    expect(TEACHER).toContain('year-group__title')
  })
})

describe('Phase 239 · 四张可点击的状态卡', () => {
  it('卡片的四桶与文案齐了', () => {
    expect(PANEL).toContain("label: '应报'")
    expect(PANEL).toContain("label: '待填报'")
    expect(PANEL).toContain("label: '审核中'")
    expect(PANEL).toContain("label: '已归档'")
  })

  it('点卡片切筛选并回到第一页（纯前端，不发请求）', () => {
    expect(PANEL).toContain('function selectStat(')
    expect(PANEL).toContain('statFilter.value = key')
    expect(PANEL).toContain('page.value = 1')
    // 换桶后可见学年组会变 → 必须重置展开态，否则点了卡看不到东西
    expect(PANEL).toContain('expandedYears.value = []')
  })

  it('卡片渲染成 button + 选中态，可直接用键盘/鼠标点', () => {
    const template = PANEL.slice(PANEL.indexOf('<template>'))
    expect(template).toContain('class="stat-bar"')
    expect(template).toContain('v-for="card in statCards"')
    expect(template).toContain('@click="selectStat(card.key)"')
    expect(template).toContain(":class=\"[`is-${card.tone}`, { 'is-active': statFilter === card.key }]\"")
  })

  it('「应报」= 待填报 + 审核中 + 已归档（与「当期档案」同一口径）', () => {
    expect(PANEL).toContain('count: todo + reviewing + archived')
  })
})
