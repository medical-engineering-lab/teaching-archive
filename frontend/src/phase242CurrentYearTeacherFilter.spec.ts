import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import type { ArchiveRow } from '@/api/archives'
import {
  emptyCurrentYearFilters,
  filterCurrentYearRows,
  hasActiveFilter,
  matchesCurrentYearFilter,
  type CurrentYearFilters,
} from '@/utils/currentYearFilter'

/**
 * Phase 242（2026-12-01 用户需求）：项目中心「当期档案」按教师看进展。
 *
 * 用户原话：
 *
 * > 在教研室主任账号下项目中心-当期档案中添加以下功能实现查看不同教师档案进展
 *
 * 起初照截图做了四个字段（负责人 / 状态 / 档案类型 / 来源），同日用户裁决
 * **「档案类型」和「来源」去掉** —— 当期档案当前学年全部 `PROJECT` + `source='manual'`，
 * 两项目零区分度。所以现在钉的是：
 *
 * 1. 只剩 **负责人 + 状态** 两项，且**互相独立、可叠加**，空值 = 不限；
 * 2. 筛选之后**统计卡 / 分组 / 催办数一起变** —— 只筛明细不改统计就是骗人；
 * 3. 筛选仍是**前端减法**：不许因此把 `department_id` / `college_id` 传给
 *    `searchArchives`（数据范围归后端 `data_scope`，Phase 233 口径）。
 */

const PANEL = readFileSync('src/components/CurrentYearArchivesPanel.vue', 'utf8').replace(
  /\r\n/g,
  '\n',
)
const UTIL = readFileSync('src/utils/currentYearFilter.ts', 'utf8').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

/** 只填筛选用得上的字段，其余按 ArchiveRow 的形状补空，避免每例都写 30 个键。 */
function row(partial: Partial<ArchiveRow>): ArchiveRow {
  return {
    id: 1,
    name: '档案',
    archive_no: 'A-001',
    category_id: 1,
    category_name: null,
    college_id: 1,
    college_name: null,
    department_id: 1,
    department_name: '医学信息学系',
    year: 2027,
    responsible_user_id: null,
    responsible_name: null,
    uploader_id: null,
    uploader_name: null,
    task_item_id: null,
    task_kind: null,
    status: 'draft',
    assign_status: 'assigned',
    current_version_id: null,
    created_at: '2026-09-01T00:00:00Z',
    ...partial,
  } as ArchiveRow
}

function withFilters(patch: Partial<CurrentYearFilters>): CurrentYearFilters {
  return { ...emptyCurrentYearFilters(), ...patch }
}

describe('当期档案筛选：负责人（Phase 242）', () => {
  it('空筛选不剔除任何行（不是「匹配空字符串」）', () => {
    const rows = [row({ id: 1 }), row({ id: 2, status: 'archived' })]
    expect(filterCurrentYearRows(rows, emptyCurrentYearFilters())).toHaveLength(2)
    expect(hasActiveFilter(emptyCurrentYearFilters())).toBe(false)
  })

  it('按负责人：只留该教师负责的档案', () => {
    const rows = [
      row({ id: 1, responsible_user_id: 11, responsible_name: '教师A' }),
      row({ id: 2, responsible_user_id: 12, responsible_name: '张三' }),
      row({ id: 3, responsible_user_id: null }),
    ]
    const hit = filterCurrentYearRows(rows, withFilters({ responsibleUserId: 11 }))
    expect(hit.map((item) => item.id)).toEqual([1])
  })

  it('负责人清空（undefined）视为不限 —— UserSelect 清空时给的是 undefined', () => {
    const rows = [row({ id: 1, responsible_user_id: 11 }), row({ id: 2 })]
    const filters = withFilters({ responsibleUserId: undefined })
    expect(hasActiveFilter(filters)).toBe(false)
    expect(filterCurrentYearRows(rows, filters)).toHaveLength(2)
  })
})

describe('当期档案筛选：状态（Phase 242）', () => {
  it('按状态精确匹配：草稿 / 审核中 / 已归档', () => {
    const rows = [
      row({ id: 1, status: 'draft' }),
      row({ id: 2, status: 'submitted' }),
      row({ id: 3, status: 'archived' }),
    ]
    expect(
      filterCurrentYearRows(rows, withFilters({ status: 'archived' })).map((r) => r.id),
    ).toEqual([3])
    expect(filterCurrentYearRows(rows, withFilters({ status: 'draft' })).map((r) => r.id)).toEqual([
      1,
    ])
  })

  it('负责人 + 状态叠加是「且」关系', () => {
    const rows = [
      row({ id: 1, responsible_user_id: 11, status: 'void' }),
      row({ id: 2, responsible_user_id: 11, status: 'archived' }),
      row({ id: 3, responsible_user_id: 12, status: 'archived' }),
    ]
    const filters = withFilters({ responsibleUserId: 11, status: 'archived' })
    expect(rows.filter((item) => matchesCurrentYearFilter(item, filters)).map((r) => r.id)).toEqual([
      2,
    ])
  })
})

describe('当期档案筛选：档案类型 / 来源已下线（同日裁决）', () => {
  it('筛选条件里不再有 archiveType / source', () => {
    expect(UTIL).not.toContain('archiveType')
    // `source` 只剩注释里的历史说明，代码里不许再出现匹配分支
    expect(UTIL).not.toContain('filters.source')
    expect(UTIL).not.toContain('CURRENT_YEAR_TYPE_OPTIONS')
    expect(emptyCurrentYearFilters()).toEqual({ responsibleUserId: null, status: '' })
  })

  it('面板里没有这两个下拉，也没有它们的选项枚举', () => {
    expect(PANEL).not.toContain('<span class="filter-label">档案类型</span>')
    expect(PANEL).not.toContain('<span class="filter-label">来源</span>')
    expect(PANEL).not.toContain('filters.archiveType')
    expect(PANEL).not.toContain('filters.source')
    expect(PANEL).not.toContain('CURRENT_YEAR_TYPE_OPTIONS')
    expect(PANEL).not.toContain('ARCHIVE_SOURCES')
  })
})

describe('当期档案筛选：接入面板（Phase 242）', () => {
  it('筛选后的行是唯一数据源：统计 / 分组 / 催办都读 filteredRows', () => {
    expect(PANEL).toContain('const filteredRows = computed')
    expect(slice(PANEL, 'const filteredRows', 220)).toContain('filterCurrentYearRows(rows.value')
    // 三处消费方必须跟着筛（只筛明细不改统计就是骗人）
    // Phase 270：「未分配（院系公共池）」不再进列表 —— groups 消费的是 listedRows，
    // 而 listedRows 必须先吃 filteredRows（筛选链路不能断）
    expect(slice(PANEL, 'const listedRows = computed', 200)).toContain('filteredRows.value')
    expect(slice(PANEL, 'const groups = computed', 260)).toContain('listedRows.value')
    expect(slice(PANEL, 'const totals = computed', 220)).toContain('filteredRows.value')
    expect(slice(PANEL, 'const remindableRows', 220)).toContain('filteredRows.value')
  })

  it('筛选条只剩负责人 + 状态两个字段', () => {
    expect(PANEL).toContain('<span class="filter-label">负责人</span>')
    expect(PANEL).toContain('<span class="filter-label">状态</span>')
    expect(PANEL).toContain('<UserSelect')
    expect(PANEL).toContain('v-model="filters.responsibleUserId"')
    expect(PANEL).toContain('v-model="filters.status"')
    // 恰好两个 filter-item（第三个是右端的维度切换 + 清空）
    const filterLabels = PANEL.match(/class="filter-label"/g) ?? []
    expect(filterLabels).toHaveLength(2)
  })

  it('负责人候选人按账号范围收窄，但查询范围仍归后端（不给 searchArchives 传组织参数）', () => {
    const query = slice(PANEL, 'await searchArchives({', 200)
    expect(query).toContain('year')
    expect(query).not.toContain('department_id')
    expect(query).not.toContain('college_id')
    // 收窄的是下拉候选
    expect(PANEL).toContain(':department-id="userScopeDepartmentId"')
    expect(PANEL).toContain(':college-id="userScopeCollegeId"')
  })

  it('筛空与「本来就没档案」是两种空态', () => {
    expect(PANEL).toContain('当前学年还没有档案')
    expect(PANEL).toContain('没有符合筛选条件的档案')
    expect(PANEL).toContain('@click="resetFilters"')
  })

  it('分组维度可切：按教研室 / 按负责人，key 带维度前缀防撞桶', () => {
    expect(PANEL).toContain('v-model="groupBy"')
    expect(PANEL).toContain('value="department"')
    expect(PANEL).toContain('value="responsible"')
    expect(slice(PANEL, 'function groupKeyOf', 700)).toContain('resp:')
    expect(PANEL).toContain('`dept:')
  })

  it('筛选生效时显式回显「已筛 X / Y 条」，并给一键清空', () => {
    expect(PANEL).toContain('filteredRows.length }} / {{ rows.length')
    expect(PANEL).toContain('清空筛选')
    expect(PANEL).toContain('@click="resetFilters"')
  })
})
