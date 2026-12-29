/**
 * 档案检查打分接口（Phase 346，2026-12-09 用户口径）。
 *
 * > 增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
 * > 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D
 *
 * 四档**只有这四个**，中文名在这里与后端 `CHECK_LEVEL_LABELS` 同源；
 * 前端所有地方（表格标签、打分弹窗、统计卡片、导出）都从 `CHECK_LEVELS` 取，
 * 不要各写一份 `'A' | 'B'`。
 */
import http from './http'
import type { ApiEnvelope } from './types'

/** 评价等级：A 完整规范 / B 较完整 / C 不完整 / D 无。 */
export type CheckLevel = 'A' | 'B' | 'C' | 'D'

export interface CheckLevelMeta {
  level: CheckLevel
  label: string
  /** el-tag 的 type —— 与档案状态配色区分开：这里是「质量」不是「流程」。 */
  tag: 'success' | 'primary' | 'warning' | 'danger'
  /** 统计卡片的强调色 */
  color: string
}

export const CHECK_LEVELS: CheckLevelMeta[] = [
  { level: 'A', label: '完整规范', tag: 'success', color: '#67c23a' },
  { level: 'B', label: '较完整', tag: 'primary', color: '#409eff' },
  { level: 'C', label: '不完整', tag: 'warning', color: '#e6a23c' },
  { level: 'D', label: '无', tag: 'danger', color: '#f56c6c' },
]

/** 等级 → 元信息；未知等级兜底成灰色「未评」。 */
export function checkLevelMeta(level?: string | null): CheckLevelMeta | null {
  if (!level) return null
  return CHECK_LEVELS.find((item) => item.level === level) ?? null
}

export interface ArchiveCheckScore {
  id: number
  archive_id: number
  level: CheckLevel
  level_label: string
  comment: string | null
  inspector_id: number
  inspector_name: string | null
  archive_year: number
  college_id: number
  department_id: number
  /** college = 院系档案 / department = 教研室档案 */
  scope_kind: 'college' | 'department'
  checked_at: string
}

/**
 * Phase 347（2026-12-09 用户口径「去掉填入分数的功能」）：请求体只剩等级 + 意见。
 * 0-100 的分值连后端列一起删了（迁移 `0070`），别再往前端加回来。
 */
export interface ArchiveCheckScoreUpsert {
  level: CheckLevel
  comment?: string | null
}

/** 一个维度的四档分布。 */
export interface CheckLevelCount {
  total: number
  checked: number
  unchecked: number
  A: number
  B: number
  C: number
  D: number
  a_rate: number
}

export interface DepartmentCheckRow extends CheckLevelCount {
  department_id: number
  department_name: string
  scope_kind: 'college' | 'department'
}

export interface ArchiveCheckStatistics {
  year: number | null
  overall: CheckLevelCount
  by_scope: CheckLevelCount[]
  by_department: DepartmentCheckRow[]
}

/**
 * 拆信封。`ApiEnvelope.data` 在类型上是 `T | null`（失败/空结果时后端给 null），
 * 但走到这里的 `code` 已经是 0，业务层要的是「拿得到的数据」——
 * 因此用 `as T` 收口，并在调用点对可能为空的接口（如单档案结论）自己声明 `| null`。
 */
function unwrap<T>(payload: ApiEnvelope<T>): T {
  if (payload.code !== 0) {
    throw new Error(payload.message || '请求失败')
  }
  return payload.data as T
}

/** 某学年全部结论（一次拉回来建 Map，列表里直接渲染等级）。 */
export async function listCheckScores(year?: number | null): Promise<ArchiveCheckScore[]> {
  const response = await http.get<ApiEnvelope<ArchiveCheckScore[]>>('/archive-check/scores', {
    params: year ? { year } : {},
  })
  return unwrap(response.data) ?? []
}

export async function getCheckScore(archiveId: number): Promise<ArchiveCheckScore | null> {
  const response = await http.get<ApiEnvelope<ArchiveCheckScore | null>>(
    `/archives/${archiveId}/check-score`,
  )
  return unwrap(response.data)
}

/** 打分 / 重评（覆盖式：一份档案始终只有一条结论）。 */
export async function saveCheckScore(
  archiveId: number,
  payload: ArchiveCheckScoreUpsert,
): Promise<ArchiveCheckScore> {
  const response = await http.put<ApiEnvelope<ArchiveCheckScore>>(
    `/archives/${archiveId}/check-score`,
    payload,
  )
  return unwrap(response.data)
}

/** 撤销结论 → 档案回到「未评」。 */
export async function deleteCheckScore(archiveId: number): Promise<void> {
  const response = await http.delete<ApiEnvelope<{ archive_id: number; deleted: boolean }>>(
    `/archives/${archiveId}/check-score`,
  )
  unwrap(response.data)
}

export async function fetchCheckStatistics(params: {
  year?: number | null
  scope_kind?: 'college' | 'department' | ''
}): Promise<ArchiveCheckStatistics> {
  const query: Record<string, unknown> = {}
  if (params.year) query.year = params.year
  if (params.scope_kind) query.scope_kind = params.scope_kind
  const response = await http.get<ApiEnvelope<ArchiveCheckStatistics>>(
    '/archive-check/scores/statistics',
    { params: query },
  )
  return unwrap(response.data)
}
