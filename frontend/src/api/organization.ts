import http from './http'
import type { ApiEnvelope, PageData } from './types'

/** 组织节点（学院/教研室共用 department 表）。 */
export interface OrgNode {
  /** Phase 307：COLLEGE 院系 / TEACHING 教研室 / FUNCTIONAL 职能部门 */
  kind?: string | null
  id: number
  parent_id: number | null
  name: string
  code: string
  type: 'COLLEGE' | 'ROOM'
  status: number
  leader_id?: number | null
  leader_name?: string | null
  phone?: string | null
  description?: string | null
  sort_order?: number
}

export interface OrgTree extends OrgNode {
  children?: OrgTree[]
}

export interface UserRow {
  id: number
  username: string
  employee_no: string | null
  real_name: string
  college_id: number | null
  department_id: number | null
  /** 2026-10-01：组织名回显（避免下拉显示成 id）。 */
  college_name?: string | null
  department_name?: string | null
  roles?: { id: number; code: string; name: string }[]
  status: number
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

export async function listColleges(keyword?: string): Promise<OrgNode[]> {
  // 下拉候选：失败可容忍（视图自行兜底），不弹全局错误提示
  const response = await http.get<ApiEnvelope<PageData<OrgNode>>>('/colleges', {
    params: { keyword, page: 1, page_size: 100 },
    silent: true,
  })
  return unwrap(response.data).items
}

/**
 * 教研室列表。
 *
 * Phase 307：第三个参数 `kind` 用来区分**教研室**（`TEACHING`）与**职能部门**（`FUNCTIONAL`）。
 * 「教研室档案」相关的地方（筛选、分配、项目下发、维护档案）一律传 `TEACHING`，
 * 职能部门只在「下发对象 / 人员与组织」里出现。
 */
export async function listRooms(
  collegeId?: number,
  keyword?: string,
  kind?: 'TEACHING' | 'FUNCTIONAL',
): Promise<OrgNode[]> {
  // 后端 page_size 上限为 100（超出返回 422）；下拉候选失败可容忍，不弹全局提示
  const response = await http.get<ApiEnvelope<PageData<OrgNode>>>('/rooms', {
    params: { college_id: collegeId, keyword, kind, page: 1, page_size: 100 },
    silent: true,
  })
  return unwrap(response.data).items
}

export async function fetchDepartmentTree(): Promise<OrgTree[]> {
  const response = await http.get<ApiEnvelope<OrgTree[]>>('/departments/tree')
  return unwrap(response.data)
}


/** 人员分页查询（返回 total，供前端下拉分页/远程搜索使用）。 */
export async function fetchUsersPage(params: {
  keyword?: string
  college_id?: number
  department_id?: number
  role_code?: string
  status?: number
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
} = {}): Promise<PageData<UserRow>> {
  // 下拉候选/远程搜索：失败可容忍，不弹全局错误提示
  const response = await http.get<ApiEnvelope<PageData<UserRow>>>('/users', { params, silent: true })
  return unwrap(response.data)
}

/** 按 id 取单个人员（用于下拉回显已选值）。 */
export async function getUser(id: number): Promise<UserRow> {
  const response = await http.get<ApiEnvelope<Record<string, unknown>>>(`/users/${id}`, {
    silent: true,
  })
  const d = unwrap(response.data) as Record<string, unknown>
  return {
    id: d.id as number,
    username: (d.username as string) ?? '',
    employee_no: (d.employee_no as string | null) ?? null,
    real_name: (d.real_name as string) ?? (d.username as string) ?? '',
    college_id: (d.college_id as number | null) ?? null,
    department_id: (d.department_id as number | null) ?? null,
    status: (d.status as number) ?? 1,
  }
}

/** 取用户当前角色 id 集合（用于"分配角色"对话框回显，避免空提交清空角色）。 */
export async function getUserRoleIds(id: number): Promise<number[]> {
  const response = await http.get<ApiEnvelope<Record<string, unknown>>>(`/users/${id}`, {
    silent: true,
  })
  const d = unwrap(response.data) as Record<string, unknown>
  const roles = (d.roles as { id: number }[] | undefined) ?? []
  return roles.map((r) => r.id)
}

// ------------------------------ 组织岗位（Phase 23 阶段四 4.2b）------------- //
export type OrgPositionCode = 'FILLER' | 'REVIEWER1' | 'REVIEWER2'

export interface OrgPositionItem {
  position: OrgPositionCode
  user_id: number
  is_agent?: boolean
  remark?: string | null
}

export interface OrgPositionRead {
  position: OrgPositionCode
  user_id: number
  user_name: string | null
  is_agent: boolean
  remark: string | null
}

/** 组织节点岗位（填报人/初审人/复审人；声明性元数据）。 */
export async function getOrgPositions(orgId: number): Promise<OrgPositionRead[]> {
  const response = await http.get<ApiEnvelope<OrgPositionRead[]>>(
    `/departments/${orgId}/positions`,
    { silent: true },
  )
  return unwrap(response.data)
}

/** 整体替换组织节点岗位。 */
export async function replaceOrgPositions(
  orgId: number,
  items: OrgPositionItem[],
): Promise<OrgPositionRead[]> {
  const response = await http.put<ApiEnvelope<OrgPositionRead[]>>(
    `/departments/${orgId}/positions`,
    { items },
  )
  return unwrap(response.data)
}

// ------------------------------ 有效权限预览（Phase 23 阶段四 4.6）------------- //
export interface EffectiveScopeRead {
  role_code: string
  role_name: string
  data_scope: string
}

export interface EffectiveGrantRead {
  org_id: number
  org_name?: string | null
  target_type: string
  scope_level?: string | null
  can_reject?: boolean
  effective_from: string | null
  effective_to: string | null
}

export interface EffectivePermissionDetail {
  code: string
  name: string
  module: string
}

export interface EffectivePermissionsRead {
  user_id: number
  is_super: boolean
  /** 2026-10-01：人员与组织信息 + 默认数据范围，供权限预览分组展示。 */
  username?: string | null
  real_name?: string | null
  college_name?: string | null
  department_name?: string | null
  roles: { id: number; code: string; name: string }[]
  permissions: string[]
  permission_details?: EffectivePermissionDetail[]
  scopes: EffectiveScopeRead[]
  derived_scope?: string | null
  derived_org_name?: string | null
  review_grants: EffectiveGrantRead[]
}

/** 多角色合并后的有效权限预览。 */
export async function getEffectivePermissions(
  userId: number,
): Promise<EffectivePermissionsRead> {
  const response = await http.get<ApiEnvelope<EffectivePermissionsRead>>(
    `/users/${userId}/effective-permissions`,
  )
  return unwrap(response.data)
}

// ------------------------------ 数据范围（Phase 23 阶段四 4.4）------------- //
export interface UserScopeItem {
  org_id: number
  include_descendants?: boolean
  access?: 'READ' | 'WRITE'
  remark?: string | null
}

export interface UserScopeRead {
  org_id: number
  org_name: string | null
  include_descendants: boolean
  access: string
  remark: string | null
}

export interface ResolvedDataScopeRead {
  user_id: number
  derived_scope: string
  derived_org_id: number | null
  derived_org_name: string | null
  is_super: boolean
  has_exception: boolean
  scopes: UserScopeRead[]
}

/** 数据范围（推导 + 例外）。 */
export async function getUserScopes(userId: number): Promise<ResolvedDataScopeRead> {
  const response = await http.get<ApiEnvelope<ResolvedDataScopeRead>>(`/users/${userId}/scopes`)
  return unwrap(response.data)
}

/** 整体替换数据范围例外。 */
export async function replaceUserScopes(
  userId: number,
  items: UserScopeItem[],
): Promise<ResolvedDataScopeRead> {
  const response = await http.put<ApiEnvelope<ResolvedDataScopeRead>>(
    `/users/${userId}/scopes`,
    { items },
  )
  return unwrap(response.data)
}
