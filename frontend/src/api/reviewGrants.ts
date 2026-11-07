import http from './http'
import type { ApiEnvelope } from './types'

/** 审核对象类型：任务项 / 档案 / 两者。 */
export type ReviewTargetType = 'TASK_ITEM' | 'ARCHIVE' | 'BOTH'
export type ReviewScopeLevel = 'COLLEGE_ADMIN' | 'ROOM_TEACHER'

export interface ReviewGrant {
  id: number
  grantee_user_id: number
  grantee_name: string | null
  grantee_role?: string | null
  org_id: number
  org_name: string | null
  org_type: string | null
  parent_org_id: number | null
  target_type: ReviewTargetType
  scope_level: ReviewScopeLevel | null
  also_handles_lower: boolean
  can_reject: boolean
  granted_by: number
  granted_by_name: string | null
  granted_by_role?: string | null
  effective_from: string | null
  effective_to: string | null
  status: number
  remark: string | null
  created_at: string
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

export async function listReviewGrants(params: {
  org_id?: number
  target_type?: string
} = {}): Promise<ReviewGrant[]> {
  const response = await http.get<ApiEnvelope<ReviewGrant[]>>('/review-grants', { params })
  return unwrap(response.data)
}

export async function createReviewGrantsBatch(payload: {
  grantee_user_id: number
  college_id: number
  scope_level: ReviewScopeLevel
  department_ids?: number[]
  can_reject?: boolean
  effective_from?: string | null
  effective_to?: string | null
  remark?: string | null
}): Promise<ReviewGrant[]> {
  const response = await http.post<ApiEnvelope<ReviewGrant[]>>(
    '/review-grants/batch',
    payload,
  )
  return unwrap(response.data)
}

export async function replaceUserReviewRights(
  userId: number,
  payload: {
    college_id: number
    college_admin: boolean
    department_ids: number[]
    can_reject?: boolean
    effective_from?: string | null
    effective_to?: string | null
    remark?: string | null
  },
): Promise<ReviewGrant[]> {
  const response = await http.put<ApiEnvelope<ReviewGrant[]>>(
    `/review-grants/by-user/${userId}`,
    payload,
  )
  return unwrap(response.data)
}

export async function updateReviewGrant(
  id: number,
  payload: {
    org_id?: number
    can_reject?: boolean
    also_handles_lower?: boolean
    effective_from?: string | null
    effective_to?: string | null
    status?: number
    remark?: string | null
  },
): Promise<ReviewGrant> {
  const response = await http.put<ApiEnvelope<ReviewGrant>>(`/review-grants/${id}`, payload)
  return unwrap(response.data)
}

export async function revokeReviewGrant(id: number): Promise<void> {
  await http.delete(`/review-grants/${id}`)
}
