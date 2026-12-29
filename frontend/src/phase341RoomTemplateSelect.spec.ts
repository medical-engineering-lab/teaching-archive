/**
 * Phase 341：「教研室模版」快速分配（2026-12-05 用户口径）。
 *
 * ```text
 * 用户原话：
 *   去掉灰色的解释说明性文字，新增一个教研室模版按钮，功能是分配除去
 *   47，55,56,57,68,20,21,60,61,63 之后的所有表格，实现快速分配
 * ```
 *
 * 两件事，两个 describe：
 * 1. **规则**（`utils/annualTaskRoomTemplate.ts`）—— 表号解析、子号归属、空 code 兜底；
 * 2. **接入**（`CollegeProjectPanel.vue`）—— 按钮位置、「每室都套」、灰色说明文字已删。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

import {
  ROOM_TEMPLATE_EXCLUDED_TABLES,
  filterRoomTemplateCategories,
  inRoomTemplate,
  tableNoOfCategory,
} from '@/utils/annualTaskRoomTemplate'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

const PANEL = source('./components/CollegeProjectPanel.vue')

describe('教研室模版：排除清单', () => {
  it('正好是用户给的那 10 个表号', () => {
    expect([...ROOM_TEMPLATE_EXCLUDED_TABLES]).toEqual([47, 55, 56, 57, 68, 20, 21, 60, 61, 63])
  })

  it('表号主号解析（含子号、大小写、空值）', () => {
    expect(tableNoOfCategory('T47')).toBe(47)
    expect(tableNoOfCategory('T01')).toBe(1)
    expect(tableNoOfCategory('T21-2')).toBe(21)
    expect(tableNoOfCategory('t18-1')).toBe(18)
    expect(tableNoOfCategory(' T85-1 ')).toBe(85)
    expect(tableNoOfCategory('')).toBe(null)
    expect(tableNoOfCategory(null)).toBe(null)
    expect(tableNoOfCategory('自定义')).toBe(null)
  })

  it('排除主号命中，子号跟着走；没有表号的不排除', () => {
    // 命中的 10 个
    for (const code of ['T47', 'T55', 'T56', 'T57', 'T68', 'T20', 'T60', 'T61', 'T63']) {
      expect(inRoomTemplate(code), code).toBe(false)
    }
    // 21 号表的两个子号一起排除
    expect(inRoomTemplate('T21-1')).toBe(false)
    expect(inRoomTemplate('T21-2')).toBe(false)
    // 相邻表号不受牵连（19 / 22 / 46 / 48 / 62 / 64 / 69 都是教研室要做的）
    for (const code of ['T19', 'T22', 'T46', 'T48-1', 'T62', 'T64', 'T69', 'T85-2']) {
      expect(inRoomTemplate(code), code).toBe(true)
    }
    // 无表号兜底为「保留」
    expect(inRoomTemplate(null)).toBe(true)
  })

  it('筛选保持入参顺序、不增不减', () => {
    const categories = [
      { id: 1, code: 'T01', name: '发展史' },
      { id: 2, code: 'T20', name: '实验（实习）课开出情况' },
      { id: 3, code: 'T21-1', name: '实验（实习）项目' },
      { id: 4, code: 'T22', name: '试讲制度' },
    ]
    expect(filterRoomTemplateCategories(categories).map((item) => item.id)).toEqual([1, 4])
  })

  it('合成 87 个栏目（T01–T85 + T21 的两个子号）应排除 12 个、留 75 个', () => {
    const codes: string[] = []
    for (let no = 1; no <= 85; no += 1) codes.push(`T${String(no).padStart(2, '0')}`)
    // 真实库里 21 号表拆成两个末级栏目；其余按 1:1
    codes.push('T21-1', 'T21-2')
    const kept = codes.filter((code) => inRoomTemplate(code))
    // 排除 = 10 个主号（47/55/56/57/68/20/21/60/61/63）+ T21-1 + T21-2
    expect(codes.length - kept.length).toBe(12)
    expect(kept.length).toBe(75)
  })
})

describe('教研室模版：弹窗接入', () => {
  it('按钮在「栏目范围」块里，文案与用户口径一致', () => {
    expect(PANEL).toMatch(/教研室模版\s*<\/el-button>/)
    expect(PANEL).toContain('@click="applyRoomTemplate"')
    expect(PANEL).toContain('class="annual-scope-toolbar"')
  })

  it('点一次，**每个**已选教研室都切成自定义并套上模版栏目', () => {
    const head = PANEL.indexOf('function applyRoomTemplate()')
    const body = PANEL.slice(head, head + 700)
    expect(body).toContain('for (const room of annualSelectedRooms.value)')
    expect(body).toContain('scope.all = false')
    expect(body).toContain('scope.ids = [...ids]')
    expect(body).toContain('refreshAnnualPreview()')
  })

  it('栏目还没拉到也能点（先拉再用同一套逻辑重来一遍）', () => {
    const head = PANEL.indexOf('function applyRoomTemplate()')
    const body = PANEL.slice(head, head + 700)
    expect(body).toContain('loadAnnualCategories().then(')
    expect(body).toContain('applyRoomTemplate()')
  })

  it('灰色的解释说明性文字已删（学年提示 / 下发对象说明 / 新建说明段）', () => {
    expect(PANEL).not.toContain('按学年起始年（2026 = 2026-2027 学年）')
    expect(PANEL).not.toContain('负责人是发布人')
    expect(PANEL).not.toContain('新建的是「草稿」档案')
  })

  it('汇总数字保留（够用又不啰嗦）：alert 只留一行标题', () => {
    expect(PANEL).toContain('本次新建 ${annualPreview.missing}')
    expect(PANEL).not.toContain('不覆盖已分配的负责人与已填内容')
  })
})
