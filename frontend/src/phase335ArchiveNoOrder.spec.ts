/**
 * Phase 335：「维护档案」列表按**档案编号升序**。
 *
 * 用户反馈（2026-12-05，截图）：列表里是 `T05 → T01` 倒序，要求「档案编号升序」。
 *
 * 排序键不是纯字典序 —— 编号 `T01 … T85-2` 按字典序会把 `T10` 排到 `T2` 前面。
 * 因此 `utils/archiveOrder.ts` 取**第一段连续数字**做数值比较，本文件锁住这条口径。
 *
 * 另一条同样重要的约束：排序必须发生在**分页之前**（`visibleRows`），
 * 否则只排好当前页、跨页依旧乱序。下面用源码契约守住这个位置。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { compareArchiveLabel, leadingNumber } from '@/utils/archiveOrder'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

describe('archiveOrder：编号自然排序', () => {
  it('取第一段连续数字', () => {
    expect(leadingNumber('T05 历届学科带头人')).toBe(5)
    expect(leadingNumber('2 学院、教研室历届负责人')).toBe(2)
    expect(leadingNumber('T85-2 教师处分记录')).toBe(85)
    expect(leadingNumber('上传文件')).toBe(null)
    expect(leadingNumber('集体备课')).toBe(null)
  })

  it('T01 → T05 升序（修复截图里的倒序）', () => {
    const names = [
      'T05 历届学科带头人',
      'T04 历届学术带头人',
      'T03 教学管理人员',
      'T02 院系、教研室历届负责人',
      'T01 发展史',
    ]
    expect([...names].sort(compareArchiveLabel)).toEqual([
      'T01 发展史',
      'T02 院系、教研室历届负责人',
      'T03 教学管理人员',
      'T04 历届学术带头人',
      'T05 历届学科带头人',
    ])
  })

  it('按数值而非字典序：T2 排在 T10 前', () => {
    expect(compareArchiveLabel('T2 甲', 'T10 乙')).toBeLessThan(0)
    expect(['T10 乙', 'T2 甲'].sort(compareArchiveLabel)).toEqual(['T2 甲', 'T10 乙'])
  })

  it('同号子表按整串次序：T85-1 在 T85-2 前', () => {
    expect(compareArchiveLabel('T85-1 甲', 'T85-2 乙')).toBeLessThan(0)
  })

  it('不带编号的行排在带编号之后', () => {
    const sorted = ['上传文件', 'T03 教学管理人员', '集体备课'].sort(compareArchiveLabel)
    // 有编号的必须第一个；两个无编号之间的先后交给 localeCompare（拼音序），不做断言
    expect(sorted[0]).toBe('T03 教学管理人员')
    expect(sorted.slice(1).sort()).toEqual(['上传文件', '集体备课'].sort())
  })
})

describe('MyMaintenancePanel：排序位置契约', () => {
  const panel = source('./components/MyMaintenancePanel.vue')

  it('引入 compareArchiveLabel 并在 visibleRows 里排序', () => {
    expect(panel).toContain("from '@/utils/archiveOrder'")
    expect(panel).toContain('compareArchiveLabel(cardName(a), cardName(b))')
  })

  it('排序在分页之前（visibleRows 排序，pageRows 从它切片）', () => {
    const visibleIdx = panel.indexOf('const visibleRows = computed')
    const pageIdx = panel.indexOf('const pageRows = computed')
    expect(visibleIdx).toBeGreaterThan(-1)
    expect(pageIdx).toBeGreaterThan(-1)
    // 定义顺序：visibleRows 先于 pageRows
    expect(visibleIdx).toBeLessThan(pageIdx)
    // 分页确实取自 visibleRows（Phase 343 起切片走公共 `slicePage`，数据源不变）
    expect(panel).toContain('slicePage(visibleRows.value, page.value, pageSize.value)')
    // 排序落在 visibleRows 体内，而不是 pageRows/other 处
    const visibleBlock = panel.slice(visibleIdx, pageIdx)
    expect(visibleBlock).toContain('.sort(')
  })

  it('学年仍按倒序分年（新的在前），只在同一年内按编号升序', () => {
    expect(panel).toContain('if (a.year !== b.year) return b.year - a.year')
  })
})
