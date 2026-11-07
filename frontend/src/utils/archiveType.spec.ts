/**
 * Phase 178：档案类型判定的**纯函数**契约（`utils/archiveType.ts`）。
 *
 * 这一层是全站唯一判定处 —— 教师端「我的档案」与管理端「我维护的档案」都从这里取，
 * 所以口径必须钉死：
 *
 * ```text
 * archive_type === 'PROJECT'  → 项目档案
 * 其他一切（MAINTENANCE / null / undefined / 未知值） → 维护档案
 * ```
 *
 * 特别是 `null`：Phase 34 之前建的档案 `archive_type` 为空，严格比 `'MAINTENANCE'`
 * 会把它们从「维护档案」里漏掉，`全部 = 个人 + 项目` 当场对不上。
 */
import { describe, expect, it } from 'vitest'

import {
  ARCHIVE_TYPE_OPTIONS,
  archiveTypeOf,
  countArchiveTypes,
  countTypes,
  filterByArchiveType,
  filterByType,
  groupByArchiveType,
  groupByType,
  matchesArchiveType,
  PERSONAL_ARCHIVE_LABEL,
  PROJECT_ARCHIVE_LABEL,
} from '@/utils/archiveType'

/** 造一行只带类型的档案（其余字段与本文件无关）。 */
const row = (archive_type: string | null | undefined, name = '') => ({ archive_type, name })

describe('Phase 178：archiveTypeOf 判定口径', () => {
  it("PROJECT → 'project'", () => {
    expect(archiveTypeOf(row('PROJECT'))).toBe('project')
  })

  it("MAINTENANCE → 'personal'", () => {
    expect(archiveTypeOf(row('MAINTENANCE'))).toBe('personal')
  })

  it("null / undefined → 'personal'（Phase 34 之前的老数据不能漏）", () => {
    expect(archiveTypeOf(row(null))).toBe('personal')
    expect(archiveTypeOf(row(undefined))).toBe('personal')
    expect(archiveTypeOf({})).toBe('personal')
  })

  it("未知值 / 大小写不符 → 'personal'（只认严格大写的 PROJECT）", () => {
    expect(archiveTypeOf(row('ARCHIVE'))).toBe('personal')
    expect(archiveTypeOf(row('project'))).toBe('personal')
    expect(archiveTypeOf(row(''))).toBe('personal')
  })
})

describe('Phase 178：matchesArchiveType', () => {
  it("'all' 对任何行恒真（含空类型）", () => {
    expect(matchesArchiveType('all', row('PROJECT'))).toBe(true)
    expect(matchesArchiveType('all', row('MAINTENANCE'))).toBe(true)
    expect(matchesArchiveType('all', row(null))).toBe(true)
  })

  it('personal / project 各取所需', () => {
    expect(matchesArchiveType('personal', row('MAINTENANCE'))).toBe(true)
    expect(matchesArchiveType('personal', row('PROJECT'))).toBe(false)
    expect(matchesArchiveType('project', row('PROJECT'))).toBe(true)
    expect(matchesArchiveType('project', row(null))).toBe(false)
  })
})

describe('Phase 178：计数与过滤', () => {
  const rows = [
    row('PROJECT', '项目一'),
    row('MAINTENANCE', '个人一'),
    row(null, '老数据'),
    row('MAINTENANCE', '个人二'),
  ]

  it('全部 = 个人 + 项目（老数据计入个人，缺口为 0）', () => {
    const counts = countArchiveTypes(rows)
    expect(counts).toEqual({ all: 4, personal: 3, project: 1 })
    expect(counts.all).toBe(counts.personal + counts.project)
  })

  it('空列表三项都是 0（不返回 undefined / NaN）', () => {
    expect(countArchiveTypes([])).toEqual({ all: 0, personal: 0, project: 0 })
  })

  it('filterByArchiveType：三种取值都返回不重不漏的行', () => {
    expect(filterByArchiveType('all', rows).map((r) => r.name)).toEqual([
      '项目一',
      '个人一',
      '老数据',
      '个人二',
    ])
    expect(filterByArchiveType('personal', rows).map((r) => r.name)).toEqual([
      '个人一',
      '老数据',
      '个人二',
    ])
    expect(filterByArchiveType('project', rows).map((r) => r.name)).toEqual(['项目一'])
    // 三段互斥且合起来正好是全体
    const personal = filterByArchiveType('personal', rows)
    const project = filterByArchiveType('project', rows)
    expect(personal.length + project.length).toBe(rows.length)
  })

  it("filterByArchiveType('all') 返回新数组（不改入参、不与入参同一引用）", () => {
    const out = filterByArchiveType('all', rows)
    expect(out).not.toBe(rows)
    expect(out).toEqual(rows)
  })
})

describe('Phase 178：分组（「全部」模式的小标题）', () => {
  it('个人组在前、项目组在后，空组不返回', () => {
    const groups = groupByArchiveType([
      row('PROJECT', '项目一'),
      row(null, '老数据'),
      row('PROJECT', '项目二'),
    ])
    expect(groups.map((g) => g.key)).toEqual(['personal', 'project'])
    expect(groups[0].label).toBe(PERSONAL_ARCHIVE_LABEL)
    expect(groups[1].label).toBe(PROJECT_ARCHIVE_LABEL)
    expect(groups[0].rows.map((r) => r.name)).toEqual(['老数据'])
    expect(groups[1].rows.map((r) => r.name)).toEqual(['项目一', '项目二'])
  })

  it('只有一种类型时只返回一组（另一组不返回空壳）', () => {
    expect(groupByArchiveType([row('MAINTENANCE')]).map((g) => g.key)).toEqual(['personal'])
    expect(groupByArchiveType([row('PROJECT')]).map((g) => g.key)).toEqual(['project'])
    expect(groupByArchiveType([])).toEqual([])
  })
})

describe('Phase 178：泛型底层（教师端聚合行用自定义判定器）', () => {
  /** 教师端「我维护中」的行：类型挂在 `.item` 上，不是行本身。 */
  const aggregated = [
    { key: 'a1', item: { archive_type: 'MAINTENANCE' } },
    { key: 'p1', item: { archive_type: 'PROJECT' } },
    { key: 'a2', item: { archive_type: null } },
  ]
  const isProject = (r: (typeof aggregated)[number]) => archiveTypeOf(r.item) === 'project'

  it('filterByType / countTypes / groupByType 接受自定义判定器', () => {
    expect(filterByType('project', aggregated, isProject).map((r) => r.key)).toEqual(['p1'])
    expect(filterByType('personal', aggregated, isProject).map((r) => r.key)).toEqual([
      'a1',
      'a2',
    ])
    expect(countTypes(aggregated, isProject)).toEqual({ all: 3, personal: 2, project: 1 })
    expect(groupByType(aggregated, isProject).map((g) => g.rows.length)).toEqual([2, 1])
  })
})

describe('Phase 178：筛选按钮文案', () => {
  it('三段顺序固定为 全部 / 维护档案 / 项目档案', () => {
    expect(ARCHIVE_TYPE_OPTIONS.map((o) => o.value)).toEqual(['all', 'personal', 'project'])
    expect(ARCHIVE_TYPE_OPTIONS.map((o) => o.label)).toEqual([
      '全部',
      '维护档案',
      '项目档案',
    ])
  })
})
