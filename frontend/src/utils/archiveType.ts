/**
 * Phase 178：档案类型的**唯一判定处**。
 *
 * 教师端「我的档案」与管理端「我维护的档案」都要按「维护档案 / 项目档案」筛选，
 * 两处各写一份 `archive_type === 'PROJECT'` 迟早会漂（一处改了口径另一处忘改）。
 * 这里只放纯函数：判定 / 计数 / 分组，组件只负责 UI，调用方只负责取数据。
 *
 * ```text
 * archive_type === 'PROJECT'  → 项目档案
 * 其他一切（'MAINTENANCE' / null / undefined / 未知值） → 维护档案
 * ```
 *
 * **为什么不用 `=== 'MAINTENANCE'` 严格匹配**：老数据的 `archive_type` 可能为 `null`
 * （Phase 34 之前建的档案）。严格匹配会把这些行从「维护档案」里漏掉，
 * 结果「全部 10 条、个人 7 条、项目 0 条」—— 10 ≠ 7，用户一眼就看出来不对。
 */

/** 筛选值（组件 v-model 的类型）。 */
export type ArchiveTypeValue = 'all' | 'personal' | 'project'

/** 三段筛选上显示的计数（`counts` 可选，不传就不显示括号）。 */
export interface ArchiveTypeCounts {
  all: number
  personal: number
  project: number
}

/** 只要带 `archive_type` 就能判 —— 教师端 `MaintenanceItem` 与管理端行类型都满足。 */
export interface ArchiveTypeCarrier {
  archive_type?: string | null
}

/** 展示文案的唯一来源 —— 卡片标签与筛选按钮用同一份，不会出现「筛选叫维护、卡片叫个人」。 */
export const PERSONAL_ARCHIVE_LABEL = '维护档案'
export const PROJECT_ARCHIVE_LABEL = '项目档案'

export const ARCHIVE_TYPE_OPTIONS: ReadonlyArray<{
  value: ArchiveTypeValue
  label: string
}> = [
  { value: 'all', label: '全部' },
  { value: 'personal', label: PERSONAL_ARCHIVE_LABEL },
  { value: 'project', label: PROJECT_ARCHIVE_LABEL },
]

/** 单行属于哪一类（默认口径：非 `PROJECT` 一律个人）。 */
export function archiveTypeOf(row: ArchiveTypeCarrier): 'personal' | 'project' {
  return row.archive_type === 'PROJECT' ? 'project' : 'personal'
}

/** 行是否命中筛选值（`all` 恒真）。 */
export function matchesArchiveType(value: ArchiveTypeValue, row: ArchiveTypeCarrier): boolean {
  return value === 'all' || archiveTypeOf(row) === value
}

// --------------------------------------------------------------------------- //
// 底层：接受判定器（教师端「我维护中的档案」是聚合视图，`archive_type` 在 `.item` 里）
// --------------------------------------------------------------------------- //
export function filterByType<T>(
  value: ArchiveTypeValue,
  rows: readonly T[],
  isProject: (row: T) => boolean,
): T[] {
  if (value === 'all') return [...rows]
  const wantProject = value === 'project'
  return rows.filter((row) => isProject(row) === wantProject)
}

export function countTypes<T>(rows: readonly T[], isProject: (row: T) => boolean): ArchiveTypeCounts {
  let project = 0
  for (const row of rows) if (isProject(row)) project += 1
  return { all: rows.length, personal: rows.length - project, project }
}

export interface ArchiveTypeGroup<T> {
  key: 'personal' | 'project'
  label: string
  rows: T[]
}

/** 「全部」模式下按类型分组；**空组不返回**（不渲染空标题）。 */
export function groupByType<T>(
  rows: readonly T[],
  isProject: (row: T) => boolean,
): ArchiveTypeGroup<T>[] {
  const personal: T[] = []
  const project: T[] = []
  for (const row of rows) {
    if (isProject(row)) project.push(row)
    else personal.push(row)
  }
  const groups: ArchiveTypeGroup<T>[] = []
  if (personal.length) {
    groups.push({ key: 'personal', label: PERSONAL_ARCHIVE_LABEL, rows: personal })
  }
  if (project.length) {
    groups.push({ key: 'project', label: PROJECT_ARCHIVE_LABEL, rows: project })
  }
  return groups
}

// --------------------------------------------------------------------------- //
// 便捷包装：行本身带 `archive_type` 时直接用（管理端走这条）
// --------------------------------------------------------------------------- //
export function filterByArchiveType<T extends ArchiveTypeCarrier>(
  value: ArchiveTypeValue,
  rows: readonly T[],
): T[] {
  return filterByType(value, rows, (row) => archiveTypeOf(row) === 'project')
}

export function countArchiveTypes<T extends ArchiveTypeCarrier>(
  rows: readonly T[],
): ArchiveTypeCounts {
  return countTypes(rows, (row) => archiveTypeOf(row) === 'project')
}

export function groupByArchiveType<T extends ArchiveTypeCarrier>(
  rows: readonly T[],
): ArchiveTypeGroup<T>[] {
  return groupByType(rows, (row) => archiveTypeOf(row) === 'project')
}
