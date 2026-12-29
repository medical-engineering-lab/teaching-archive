import http from './http'
import type { ApiEnvelope, PageData } from './types'
import type { ArchiveRow } from './archives'
import { fileNameFromHeader } from '@/utils/download'

/** 填报周期（方案 C 完整版）：semester 按学期拆两条，on_change/first 不自动生成。 */
export type FormFrequency = 'annual' | 'semester' | 'on_change' | 'first' | 'na'

/** 档案栏目树节点。 */
export interface CategoryNode {
  id: number
  parent_id: number | null
  name: string
  code: string
  level: number
  status: number
  description?: string | null
  form_frequency?: FormFrequency
  /**
   * 2026-11-19：栏目填报类型（栏目固有属性）。
   * `UPLOAD` 只收 word；`FORM` 在线表格 + 佐证材料；`AUTO` 由其他表汇总。
   */
  entry_mode?: EntryMode
  /** 是否另需佐证材料（word 上传）。 */
  needs_evidence?: boolean
  /** 2026-11-19：该条目有没有 word 空白表模板（决定界面给不给「下载模板」）。 */
  has_template?: boolean
  children: CategoryNode[]
}

/** 填报类型（与后端 `archive_category.entry_mode` 同值域）。 */
export type EntryMode = 'UPLOAD' | 'FORM' | 'AUTO'

export interface CategoryRow {
  id: number
  parent_id: number | null
  name: string
  code: string
  level: number
  status: number
  description: string | null
}

export type TermValue = 0 | 1 | 2

export interface TaskRow {
  id: number
  year: number
  // 学期：0=全学年 / 1=第一学期 / 2=第二学期；term_name 由服务端下发
  term: TermValue
  term_name: string
  category_id: number
  category_name: string | null
  /** 阶段六 6.2：绑定的主题 */
  topic_id?: number | null
  topic_name?: string | null
  /** 6.6 绑表下发（6.8② 导入清单用） */
  /** 2026-09-30：ANNUAL / ADHOC */
  kind?: string
  bind_mode?: string
  allow_extra?: boolean
  requirement?: string | null
  college_id: number
  college_name: string | null
  department_id: number
  department_name: string | null
  // 计数口径（Phase 16.4）：completed=审核通过（完成率分子）；reviewing=待审核；
  // rejected=已退回；overdue=逾期未提交；pending=待提交；submitted=reviewing+completed（仅展示）
  required_count: number
  submitted_count: number
  completed_count: number
  reviewing_count: number
  rejected_count: number
  overdue_count: number
  pending_count: number
  completion_rate: number
  deadline: string | null
  status: string
}

export interface TaskItemRow {
  id: number
  task_id: number
  item_no: number
  title: string
  responsible_user_id: number | null
  responsible_name: string | null
  responsible_role?: string | null
  assigned_by?: number | null
  assigned_by_name?: string | null
  assigned_by_role?: string | null
  bind_mode?: string
  status: string
  deadline: string | null
  submitted_at: string | null
  archive_count: number
  remark: string | null
  // 审核闭环（Phase 16.4）
  reviewed_by: number | null
  reviewer_name: string | null
  reviewer_role?: string | null
  /** 2026-10-01：该任务项已填写的表格摘要（替代原「绑表」标签）。 */
  filled_forms?: string[]
  reviewed_at: string | null
  reject_reason: string | null
}

export interface MyTasksResult {
  tasks: TaskRow[]
  items: TaskItemRow[]
  published_items?: TaskItemRow[]
  published_tasks?: TaskRow[]
  /** Phase 23 A3：待我审核（submitted/reviewing，数据范围内且非本人负责）。 */
  review_items?: TaskItemRow[]
  /** 档案审核池：复用 ARCHIVE 审核授权。 */
  review_archives?: ArchiveRow[]
  /** 2026-10-01：当前用户是否为审核人（存在生效审核授权；与职务/权限码无关）。 */
  is_reviewer?: boolean
}

export interface DashboardSummary {
  total_archives: number
  year_archives: number
  // Phase 31：pending_archives 已撤（与 pending_count 重复且是任务项口径）；
  // 「未归档」只作派生筛选口径，不占独立统计位
  required_count: number
  submitted_count: number
  completed_count: number
  reviewing_count: number
  rejected_count: number
  pending_count: number
  overdue_count: number
  completion_rate: number
  year: number | null
  college_count?: number | null
  department_count?: number | null
  user_count?: number | null
  generated_at: string
}

export interface DashboardTodo {
  type: string
  message: string
  ref_type?: string | null
  ref_id?: number | null
}

export interface DashboardTodos {
  items: DashboardTodo[]
  generated_at: string
}

// --------------------------- 工作台（Phase 16.7） ------------------------ //
export interface WorkbenchTaskItem {
  item_id: number
  /** 仅遗留任务项链路有值；「我的待办」改读维护项后为 null */
  task_id: number | null
  title: string
  status: string
  year: number
  deadline: string | null
  category_name: string | null
  responsible_user_id: number | null
  submitted_at: string | null
  reviewed_at: string | null
  reject_reason: string | null
}

export interface WorkbenchArchiveRow {
  archive_id: number
  name: string
  archive_no: string
  status: string
  year: number
  category_name: string | null
  created_at: string | null
}

export interface WorkbenchNotificationRow {
  id: number
  type: string
  level: 'INFO' | 'WARNING' | 'DANGER'
  title: string
  message: string
  is_read: boolean
  created_at: string
}

/** 首页工作台聚合：一次请求取全首页数据（`GET /dashboard/workbench`）。 */
export interface Workbench {
  metrics: DashboardSummary
  /** 即将到期：deadline ∈ [今天, 今天+7] 且未提交；与 overdue 不重叠 */
  due_soon_count: number
  my_items: WorkbenchTaskItem[]
  recent_submissions: WorkbenchTaskItem[]
  recent_rejections: WorkbenchTaskItem[]
  recent_uploads: WorkbenchArchiveRow[]
  notifications: WorkbenchNotificationRow[]
  generated_at: string
}

export interface ActivityRow {
  id: number
  username: string
  module: string
  operation_type: string
  target_name: string | null
  result: string
  created_at: string
}

export interface RecentActivity {
  rows: ActivityRow[]
  scope: 'all' | 'self'
  generated_at: string
}

export interface StatisticsOverview {
  year: number | null
  total_archives: number
  year_archives: number
  required_count: number
  submitted_count: number
  completed_count: number
  reviewing_count: number
  rejected_count: number
  pending_count: number
  overdue_count: number
  completion_rate: number
  conversion_success_rate: number | null
  generated_at: string
}

export interface DimensionStatRow {
  key_id: number | null
  name: string | null
  archive_count: number
  required_count: number
  submitted_count: number
  completed_count: number
  reviewing_count: number
  rejected_count: number
  pending_count: number
  overdue_count: number
  completion_rate: number
}

export interface DimensionStats {
  rows: DimensionStatRow[]
  generated_at: string
}

export interface TrendPoint {
  year: number
  label: string | null
  archive_count: number
  required_count: number
  submitted_count: number
  completed_count: number
  pending_count: number
  completion_rate: number
}

export interface TrendSeries {
  points: TrendPoint[]
  generated_at: string
}

export interface MissingRow {
  item_id: number
  title: string
  responsible_name: string | null
  responsible_role?: string | null
  college_name: string | null
  department_name: string | null
  category_name: string | null
  year: number
  deadline: string | null
  overdue_days: number
  status: string
}

export interface MissingReport {
  rows: MissingRow[]
  total: number
  generated_at: string
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

// ----------------------------- 栏目 ---------------------------------- //
/**
 * 编辑栏目（Phase 291）：目前表格配置只用它做一件事 ——
 * 给「文件上传」类条目挂上在线表格后，把填报类型改成 `FORM`（否则那张表不会被渲染）。
 */
/**
 * 删除栏目（Phase 292）：软删；被档案 / 任务 / 子栏目引用的会被后端拒（409 + references）。
 * 表格配置里用它清掉「不再需要的档案条目」（比如 T30、T51 这种）。
 */
export async function deleteCategory(categoryId: number): Promise<void> {
  await http.delete<ApiEnvelope<null>>(`/archive-categories/${categoryId}`)
}

export async function updateCategory(
  categoryId: number,
  payload: { name?: string; entry_mode?: EntryMode } & Record<string, unknown>,
): Promise<void> {
  await http.put<ApiEnvelope<unknown>>(`/archive-categories/${categoryId}`, payload)
}

export async function fetchCategoryTree(): Promise<CategoryNode[]> {
  const response = await http.get<ApiEnvelope<CategoryNode[]>>('/archive-categories/tree')
  return unwrap(response.data)
}

/**
 * 下载某个档案条目的**空白表** word 模板（2026-11-19）。
 *
 * 模板由后端从权威 85 表 docx 抽取，版式原样；「文件上传」类的老师拿它填好再上传。
 * 走 blob + `saveBlob` 而不是 `<a href>`：接口要 Bearer 令牌，直链带不上。
 */
export async function downloadCategoryTemplate(
  code: string,
  fallbackName = '',
): Promise<{ blob: Blob; fileName: string }> {
  const response = await http.get(`/archive-categories/${encodeURIComponent(code)}/template`, {
    responseType: 'blob',
  })
  const disposition = (response.headers as Record<string, string>)['content-disposition']
  return {
    blob: response.data as Blob,
    fileName: fileNameFromHeader(disposition, fallbackName || `${code}.docx`),
  }
}

export async function listTasks(params: {
  year?: number
  /** 学期筛选：0 全学年 / 1 第一学期 / 2 第二学期；不传为全部 */
  term?: TermValue
  college_id?: number
  department_id?: number
  category_id?: number
  /** 阶段六 6.4：主题 / 负责人 / 仅看逾期 */
  topic_id?: number
  responsible_user_id?: number
  overdue?: boolean
  /** 2026-10-01：只看需要处理（待审核/已退回/逾期）。 */
  needs_attention?: boolean
  status?: string
  page?: number
  page_size?: number
} = {}): Promise<PageData<TaskRow>> {
  const response = await http.get<ApiEnvelope<PageData<TaskRow>>>('/archive-tasks', { params })
  return unwrap(response.data)
}

export interface RequiredFormRow {
  form_id: number
  form_no: string
  form_name: string
  copies: number
  sort: number
  done: boolean
}

export interface ChecklistPresetForm {
  form_id: number
  copies: number
  form_no: string
  form_name: string
}

export interface ChecklistPreset {
  fingerprint: string
  forms: ChecklistPresetForm[]
  usage_count: number
  last_used_at: string | null
  topic_id: number | null
}

/** 8.12 增补：清单预设（历史绑表清单按指纹聚合；后端先过滤再分页）。 */
/** 8.16 / 审核链 v2：解析「我提交时的审核人」——无审核人即免审直通。 */
export interface MyReviewers {
  has_reviewer: boolean
  reviewer_count: number
  exempt: boolean
  target_type: string
}

export async function fetchMyReviewers(
  targetType = 'TASK_ITEM',
): Promise<MyReviewers> {
  const response = await http.get<ApiEnvelope<MyReviewers>>('/review-grants/my-reviewers', {
    params: { target_type: targetType },
  })
  return unwrap(response.data)
}

export async function fetchMyTasks(year?: number): Promise<MyTasksResult> {
  const response = await http.get<ApiEnvelope<MyTasksResult>>('/archive-tasks/my', {
    params: { year },
  })
  return unwrap(response.data)
}


// --------------------------- Dashboard ------------------------------- //
export async function fetchDashboardSummary(): Promise<DashboardSummary> {
  const response = await http.get<ApiEnvelope<DashboardSummary>>('/dashboard/summary')
  return unwrap(response.data)
}

export async function fetchWorkbench(): Promise<Workbench> {
  const response = await http.get<ApiEnvelope<Workbench>>('/dashboard/workbench')
  return unwrap(response.data)
}

// --------------------------- 统计 ------------------------------------ //
export async function fetchStatisticsOverview(year?: number): Promise<StatisticsOverview> {
  const response = await http.get<ApiEnvelope<StatisticsOverview>>('/statistics/overview', {
    params: { year },
  })
  return unwrap(response.data)
}

export async function fetchStatisticsColleges(year?: number): Promise<DimensionStats> {
  const response = await http.get<ApiEnvelope<DimensionStats>>('/statistics/colleges', {
    params: { year },
  })
  return unwrap(response.data)
}

export async function fetchStatisticsDepartments(
  year?: number,
  collegeId?: number | null,
): Promise<DimensionStats> {
  const response = await http.get<ApiEnvelope<DimensionStats>>('/statistics/departments', {
    params: { year, college_id: collegeId ?? undefined },
  })
  return unwrap(response.data)
}

export async function fetchStatisticsCategories(year?: number): Promise<DimensionStats> {
  const response = await http.get<ApiEnvelope<DimensionStats>>('/statistics/categories', {
    params: { year },
  })
  return unwrap(response.data)
}

export async function fetchStatisticsTrends(): Promise<TrendSeries> {
  const response = await http.get<ApiEnvelope<TrendSeries>>('/statistics/trends')
  return unwrap(response.data)
}

export async function fetchStatisticsMissing(params: {
  year?: number
  college_id?: number
  department_id?: number
  category_id?: number
  limit?: number
} = {}): Promise<MissingReport> {
  const response = await http.get<ApiEnvelope<MissingReport>>('/statistics/missing', {
    params,
  })
  return unwrap(response.data)
}
