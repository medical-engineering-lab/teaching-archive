import type { ArchiveRow } from '@/api/archives'
import { ARCHIVE_STATUS_LABELS } from '@/utils/archiveStatus'

/**
 * 项目中心 →「当期档案」的筛选口径（Phase 242，2026-12-01 用户需求）。
 *
 * 用户原话：
 *
 * > 在教研室主任账号下项目中心-当期档案中添加以下功能实现查看不同教师档案进展
 *
 * 起初照截图给了四个字段（负责人 / 状态 / 档案类型 / 来源），同日用户裁决
 * **「档案类型」和「来源」去掉** —— 当期档案当前学年全部是 `PROJECT` + `source='manual'`，
 * 这两个筛选零区分度，留着只是噪音。故现在只剩 **负责人 + 状态** 两项。
 *
 * ## 为什么在**前端**筛，而不是把参数丢给 `GET /archives`
 *
 * 这个面板本来就**分页拉全量**（当期 = 当前学年，数百条量级）再在本地分组算完成率，
 * 所以：
 *
 * 1. 筛选不需要增加任何请求 —— 全量已在内存里；
 * 2. 统计卡 / 完成率 / 催办数必须**跟着筛选一起变**，前端筛与它们天然同一份数据；
 * 3. 数据范围仍由后端 `data_scope` 收口（本模块**只做减法**，筛掉范围外的行不可能
 *    造出越权数据），所以不违反 Phase 233「范围不由前端定」那条口径。
 *
 * ⚠️ 唯一要守的边界：**别把 `department_id` / `college_id` 塞进 `searchArchives({...})`**，
 * 那会变成前端定范围（`phase233CurrentYearArchives.spec.ts` 有断言）。要收窄候选人，
 * 走 `UserSelect` 的 `collegeId` / `departmentId`（只影响下拉候选，不影响查询）。
 */

export interface CurrentYearFilters {
  /** 负责人（用户 id）；`null` / `undefined` = 不限（`UserSelect` 清空时给 undefined）。 */
  responsibleUserId: number | null | undefined
  /** 档案状态；`''` = 不限。 */
  status: string
}

export function emptyCurrentYearFilters(): CurrentYearFilters {
  return { responsibleUserId: null, status: '' }
}

/** 有没有生效中的筛选（决定「清空筛选」按钮与空态文案）。 */
export function hasActiveFilter(filters: CurrentYearFilters): boolean {
  return typeof filters.responsibleUserId === 'number' || Boolean(filters.status)
}

/** 单行是否命中筛选：负责人与状态是「且」。 */
export function matchesCurrentYearFilter(row: ArchiveRow, filters: CurrentYearFilters): boolean {
  const userId = filters.responsibleUserId
  if (typeof userId === 'number' && row.responsible_user_id !== userId) return false
  if (filters.status && row.status !== filters.status) return false
  return true
}

export function filterCurrentYearRows(
  rows: readonly ArchiveRow[],
  filters: CurrentYearFilters,
): ArchiveRow[] {
  if (!hasActiveFilter(filters)) return [...rows]
  return rows.filter((row) => matchesCurrentYearFilter(row, filters))
}

/**
 * 状态下拉的选项：**与档案状态枚举同源**（`ARCHIVE_STATUS_LABELS`），不另写文案。
 *
 * Phase 233 的统计卡只列「待填报 / 审核中 / 已归档」三项，但 `void`（已撤销）的档案
 * 仍可能出现在「全部」里 —— 给它留一个选项，用户才不至于「看得到却筛不出」。
 */
export const CURRENT_YEAR_STATUS_OPTIONS = Object.entries(ARCHIVE_STATUS_LABELS).map(
  ([value, label]) => ({ value, label }),
)

/** 分组维度：按教研室（默认，Phase 233 原口径）或按负责人（Phase 242 新增）。 */
export type CurrentYearGroupBy = 'department' | 'responsible'
