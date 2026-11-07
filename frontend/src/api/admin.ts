import http from './http'
import type { ApiEnvelope, PageData } from './types'
import type { CategoryNode, FormFrequency } from './business'
import { fileNameFromHeader } from '@/utils/download'

// ------------------------------ 栏目 ---------------------------------- //
export interface CategoryDetail extends CategoryNode {
  required: boolean
  annual_required: boolean
  form_frequency: FormFrequency
  allowed_extensions: string[] | null
}

export interface ResponsibleRow {
  id: number
  user_id: number
  real_name: string | null
  username: string | null
  is_primary: boolean
  start_date: string | null
  end_date: string | null
}

export interface AcademicYear {
  id: number
  label: string
  start_year: number
  end_year: number
  start_date: string
  end_date: string
  term1_start_date: string
  term1_end_date: string
  term1_deadline: string | null
  term2_start_date: string
  term2_end_date: string
  term2_deadline: string | null
  current_term: number
  is_current: boolean
  status: number
}

export interface RoleRow {
  id: number
  code: string
  name: string
  description: string | null
  data_scope: string
  is_system: boolean
  status: number
}

export interface PermissionRow {
  id: number
  code: string
  name: string
  module: string
  action: string
}

export interface UserImportError {
  row: number
  field: string | null
  message: string
}

export interface UserImportPreviewRow {
  row: number
  employee_no: string
  real_name: string
  username: string
  org_path: string
  role_names: string
}

export interface UserImportResult {
  total: number
  valid: number
  created: number
  dry_run: boolean
  errors: UserImportError[]
  /** Phase 181：仅「校验预览」且有效行不多于 200 时返回；确认导入后为空。 */
  preview?: UserImportPreviewRow[]
}

export interface SystemConfigRow {
  config_key: string
  value: string | number | boolean | string[] | Record<string, unknown> | null
  default_value: unknown
  value_type: string
  config_group: string
  description: string | null
  is_public: boolean
  overridden: boolean
  updated_at: string | null
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

// ---------------------------- 栏目管理 -------------------------------- //
export async function createCategory(payload: {
  parent_id?: number | null
  name: string
  code: string
  description?: string | null
  required?: boolean
  annual_required?: boolean
  form_frequency?: FormFrequency
  allowed_extensions?: string[] | null
}): Promise<CategoryDetail> {
  const response = await http.post<ApiEnvelope<CategoryDetail>>('/archive-categories', payload)
  return unwrap(response.data)
}

export async function moveCategory(categoryId: number, parentId: number | null): Promise<CategoryDetail> {
  const response = await http.patch<ApiEnvelope<CategoryDetail>>(
    `/archive-categories/${categoryId}/move`,
    { parent_id: parentId },
  )
  return unwrap(response.data)
}

export async function setCategoryStatus(categoryId: number, status: number): Promise<CategoryDetail> {
  const response = await http.patch<ApiEnvelope<CategoryDetail>>(
    `/archive-categories/${categoryId}/status`,
    { status },
  )
  return unwrap(response.data)
}

export async function replaceResponsibles(
  categoryId: number,
  items: { user_id: number; is_primary: boolean }[],
): Promise<ResponsibleRow[]> {
  // 后端 `ResponsibleUpdate` 的字段名是 `responsibles`（不是 items），
  // 传错字段名会被当成空数组从而清空负责人。
  const response = await http.put<ApiEnvelope<ResponsibleRow[]>>(
    `/archive-categories/${categoryId}/responsibles`,
    { responsibles: items },
  )
  return unwrap(response.data)
}

// ---------------------------- 组织管理 -------------------------------- //
export async function createCollege(payload: {
  name: string
  code: string
  leader_id?: number | null
  description?: string | null
}): Promise<unknown> {
  const response = await http.post<ApiEnvelope<unknown>>('/colleges', payload)
  return unwrap(response.data)
}

export async function updateCollege(
  collegeId: number,
  payload: Partial<{ name: string; code: string; leader_id: number | null; description: string | null }>,
): Promise<unknown> {
  const response = await http.put<ApiEnvelope<unknown>>(`/colleges/${collegeId}`, payload)
  return unwrap(response.data)
}

export async function deleteCollege(collegeId: number): Promise<void> {
  await http.delete(`/colleges/${collegeId}`)
}

export async function setCollegeStatus(collegeId: number, status: number): Promise<unknown> {
  const response = await http.patch<ApiEnvelope<unknown>>(`/colleges/${collegeId}/status`, {
    status,
  })
  return unwrap(response.data)
}

export async function createRoom(payload: {
  college_id: number
  name: string
  code: string
  leader_id?: number | null
  description?: string | null
}): Promise<unknown> {
  const response = await http.post<ApiEnvelope<unknown>>('/rooms', payload)
  return unwrap(response.data)
}

export async function updateRoom(
  roomId: number,
  payload: Partial<{
    college_id: number
    name: string
    code: string
    leader_id: number | null
    description: string | null
  }>,
): Promise<unknown> {
  const response = await http.put<ApiEnvelope<unknown>>(`/rooms/${roomId}`, payload)
  return unwrap(response.data)
}

export async function deleteRoom(roomId: number): Promise<void> {
  await http.delete(`/rooms/${roomId}`)
}

export async function setRoomStatus(roomId: number, status: number): Promise<unknown> {
  const response = await http.patch<ApiEnvelope<unknown>>(`/rooms/${roomId}/status`, { status })
  return unwrap(response.data)
}

// ---------------------------- 人员与角色 ------------------------------ //
export async function createUser(payload: {
  username: string
  // 后端 UserCreate 必填：username / employee_no / real_name / password（长度按系统配置）
  employee_no: string
  real_name: string
  password?: string | null
  college_id?: number | null
  department_id?: number | null
  role_ids?: number[]
}): Promise<unknown> {
  const response = await http.post<ApiEnvelope<unknown>>('/users', payload)
  return unwrap(response.data)
}

export async function updateUser(
  userId: number,
  payload: Partial<{
    real_name: string
    employee_no: string | null
    college_id: number | null
    department_id: number | null
  }>,
): Promise<unknown> {
  const response = await http.put<ApiEnvelope<unknown>>(`/users/${userId}`, payload)
  return unwrap(response.data)
}

export async function setUserStatus(userId: number, status: number): Promise<unknown> {
  const response = await http.patch<ApiEnvelope<unknown>>(`/users/${userId}/status`, { status })
  return unwrap(response.data)
}

export async function replaceUserRoles(userId: number, roleIds: number[]): Promise<unknown> {
  const response = await http.put<ApiEnvelope<unknown>>(`/users/${userId}/roles`, {
    role_ids: roleIds,
  })
  return unwrap(response.data)
}

export async function resetUserPassword(userId: number, newPassword: string): Promise<unknown> {
  const response = await http.post<ApiEnvelope<unknown>>(`/users/${userId}/password/reset`, {
    new_password: newPassword,
  })
  return unwrap(response.data)
}

/** 软删除人员（Phase 23 阶段四 4.1）：名下有未完成工作会被后端拒绝（409）。 */
export async function deleteUser(userId: number): Promise<void> {
  await http.delete(`/users/${userId}`)
}

/** 人员导出的查询参数：与列表查询**同一套**（Phase 186）。 */
export interface UserExportQuery {
  keyword?: string
  college_id?: number
  department_id?: number
  status?: number
  role_id?: number
}

/**
 * 导出人员清单（Phase 186）。
 *
 * 返回 `{ blob, fileName }`：文件名由后端按数据范围 + 日期给
 * （`人员清单_软件教研室_20261023.xlsx`），取不到才回退 `人员清单.xlsx`。
 * 之前只返回 Blob、文件名写死 `users.xlsx`，第二次下载就变成 `users (1).xlsx`。
 */
export async function exportUsers(
  params: UserExportQuery = {},
): Promise<{ blob: Blob; fileName: string }> {
  const response = await http.get('/users/export', { params, responseType: 'blob' })
  const blob = response.data as Blob
  const fileName = fileNameFromHeader(
    (response.headers?.['content-disposition'] as string | undefined) ?? undefined,
    '人员清单.xlsx',
  )
  return { blob, fileName }
}

/** 导入预览/确认：`dry_run=true` 仅校验并返回行级错误。 */
export async function importUsers(
  file: File,
  defaultPassword: string,
  dryRun: boolean,
): Promise<UserImportResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('default_password', defaultPassword)
  const response = await http.post<ApiEnvelope<UserImportResult>>('/users/import', form, {
    params: { dry_run: dryRun },
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return unwrap(response.data)
}

export async function downloadImportTemplate(): Promise<Blob> {
  const response = await http.get('/users/import/template', { responseType: 'blob' })
  return response.data as Blob
}

/** 批量改派任务项负责人（append=只填未提交项，replace=整体替换）。 */
export async function assignTaskItems(payload: {
  year: number
  college_id?: number | null
  department_ids?: number[]
  category_ids?: number[]
  assignments: { item_ids: number[]; responsible_user_id: number }[]
  mode?: 'append' | 'replace'
}): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    '/archive-task-items/assign',
    payload,
  )
  return unwrap(response.data)
}

// ---------------------------- 任务项管理 ------------------------------ //
export interface TaskItemRecord {
  id: number
  task_id: number
  item_no: number
  title: string
  responsible_user_id: number | null
  responsible_name?: string | null
  responsible_role?: string | null
  assigned_by?: number | null
  assigned_by_name?: string | null
  assigned_by_role?: string | null
  bind_mode?: string
  deadline: string | null
  status: string
  submitted_at?: string | null
  waived?: boolean
  archive_count?: number
  remark?: string | null
  // 审核闭环（Phase 16.4）
  reviewed_by?: number | null
  reviewer_name?: string | null
  reviewer_role?: string | null
  /** 2026-10-01：该任务项已填写的表格摘要（替代原「绑表」标签）。 */
  filled_forms?: string[]
  reviewed_at?: string | null
  reject_reason?: string | null
}

export async function recalculateTask(taskId: number): Promise<Record<string, unknown>> {
  const response = await http.post<ApiEnvelope<Record<string, unknown>>>(
    `/archive-tasks/${taskId}/recalculate`,
  )
  return unwrap(response.data)
}


/**
 * 提交任务项进入审核（提交 ≠ 完成）。
 * 仅负责人本人或 `task:manage`，需已有有效档案，仅 `pending/overdue/rejected` 可提交。
 */
export async function submitTaskItem(itemId: number): Promise<TaskItemRecord> {
  const response = await http.post<ApiEnvelope<TaskItemRecord>>(
    `/archive-task-items/${itemId}/submit`,
  )
  return unwrap(response.data)
}

/**
 * 审核任务项：`start` 受理 / `approve` 通过 / `reject` 退回。
 * `reject` 必须提供退回原因；SELF 数据范围不可审核，且不得审核本人负责的任务项。
 */
export async function reviewTaskItem(
  itemId: number,
  action: 'start' | 'approve' | 'reject',
  rejectReason?: string | null,
): Promise<TaskItemRecord> {
  const response = await http.post<ApiEnvelope<TaskItemRecord>>(
    `/archive-task-items/${itemId}/review`,
    { action, reject_reason: rejectReason ?? null },
  )
  return unwrap(response.data)
}

/** 阶段六 6.4：撤回任务项（管理动作；submitted/reviewing → pending）。 */
export async function listRoles(): Promise<RoleRow[]> {
  const response = await http.get<ApiEnvelope<unknown>>('/roles')
  const data = unwrap(response.data)
  if (Array.isArray(data)) return data as RoleRow[]
  return ((data as PageData<RoleRow>).items ?? []) as RoleRow[]
}

export async function listPermissions(): Promise<PermissionRow[]> {
  const response = await http.get<ApiEnvelope<PermissionRow[]>>('/permissions')
  return unwrap(response.data)
}

/**
 * 后端 `GET /roles/{role_id}/permissions` 的统一契约：权限码字符串数组。
 * 兼容历史返回（PermissionRead 对象数组），一律收敛成 code，
 * 避免调用方把对象当字符串比较 → 勾选态丢失 → 保存时 permission_ids 为空 → 清空角色权限。
 */
export function normalizePermissionCodes(data: unknown): string[] {
  if (!Array.isArray(data)) return []
  return data
    .map((item) =>
      typeof item === 'string' || item === null || item === undefined
        ? item
        : (item as { code?: unknown }).code,
    )
    .filter((code): code is string => typeof code === 'string' && code.length > 0)
}

export async function listRolePermissions(roleId: number): Promise<string[]> {
  const response = await http.get<ApiEnvelope<unknown>>(`/roles/${roleId}/permissions`)
  return normalizePermissionCodes(unwrap(response.data))
}

// ------------------------------ 角色写入（Phase 23 阶段四 4.5）------------- //
export interface RoleCreatePayload {
  name: string
  code: string
  data_scope: string
  description?: string | null
  permission_ids?: number[]
}

export interface RoleUpdatePayload {
  name?: string
  data_scope?: string
  description?: string | null
}

export async function createRole(payload: RoleCreatePayload): Promise<RoleRow> {
  const response = await http.post<ApiEnvelope<RoleRow>>('/roles', payload)
  return unwrap(response.data)
}

export async function updateRole(roleId: number, payload: RoleUpdatePayload): Promise<RoleRow> {
  const response = await http.put<ApiEnvelope<RoleRow>>(`/roles/${roleId}`, payload)
  return unwrap(response.data)
}

export async function deleteRole(roleId: number): Promise<void> {
  await http.delete(`/roles/${roleId}`)
}

/** 替换角色权限集合（按权限 id）。 */
export async function setRolePermissions(roleId: number, permissionIds: number[]): Promise<unknown> {
  const response = await http.put<ApiEnvelope<unknown>>(`/roles/${roleId}/permissions`, {
    permission_ids: permissionIds,
  })
  return unwrap(response.data)
}

// ------------------------------ 学年 ---------------------------------- //
export async function listAcademicYears(): Promise<AcademicYear[]> {
  const response = await http.get<ApiEnvelope<AcademicYear[]>>('/academic-years')
  return unwrap(response.data)
}

export interface AcademicYearPayload {
  start_year?: number
  start_date?: string | null
  end_date?: string | null
  label?: string | null
  term1_start_date?: string | null
  term1_end_date?: string | null
  term1_deadline?: string | null
  term2_start_date?: string | null
  term2_end_date?: string | null
  term2_deadline?: string | null
  current_term?: number
}

export async function createAcademicYear(payload: AcademicYearPayload & { start_year: number }): Promise<AcademicYear> {
  const response = await http.post<ApiEnvelope<AcademicYear>>('/academic-years', payload)
  return unwrap(response.data)
}

export async function updateAcademicYear(
  year: number,
  payload: AcademicYearPayload,
): Promise<AcademicYear> {
  const response = await http.put<ApiEnvelope<AcademicYear>>(`/academic-years/${year}`, payload)
  return unwrap(response.data)
}

export async function setCurrentYear(year: number): Promise<AcademicYear> {
  const response = await http.patch<ApiEnvelope<AcademicYear>>(
    `/academic-years/${year}/current`,
  )
  return unwrap(response.data)
}

export async function deleteAcademicYear(year: number): Promise<void> {
  await http.delete(`/academic-years/${year}`)
}

// --------------------------- 系统配置 --------------------------------- //
export interface PasswordPolicy {
  password_min_length: number
}

/** 密码长度策略：所有登录用户可读，用于人员管理和个人中心提示。 */
export async function getPasswordPolicy(): Promise<PasswordPolicy> {
  const response = await http.get<ApiEnvelope<PasswordPolicy>>('/system/password-policy')
  return unwrap(response.data)
}

export async function listSystemConfigs(): Promise<SystemConfigRow[]> {
  const response = await http.get<ApiEnvelope<SystemConfigRow[]>>('/system/configs')
  return unwrap(response.data)
}

export async function updateSystemConfig(key: string, value: unknown): Promise<SystemConfigRow> {
  const response = await http.put<ApiEnvelope<SystemConfigRow>>(`/system/configs/${key}`, { value })
  return unwrap(response.data)
}

/** 8.16 体验项 6：恢复默认配置（删除覆盖行）。 */
export async function resetSystemConfig(key: string): Promise<SystemConfigRow> {
  const response = await http.delete<ApiEnvelope<SystemConfigRow>>(`/system/configs/${key}`)
  return unwrap(response.data)
}
