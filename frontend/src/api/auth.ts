import http from './http'
import type { ApiEnvelope } from './types'

/** 与后端 docs/api.md §4.1 / app/schemas/auth.py 严格对齐。 */

export type DataScope = 'ALL' | 'COLLEGE' | 'DEPARTMENT' | 'SELF'

export interface UserSummary {
  id: number
  username: string
  realName: string
}

export interface LoginResult {
  access_token: string
  token_type: string
  expires_in: number
  user: UserSummary
  roles: string[]
  permissions: string[]
  data_scope: DataScope
}

export interface RefreshResult {
  access_token: string
  token_type: string
  expires_in: number
}

export interface MeResult {
  /** Phase 94：所属组织名（顶栏展示用；超管为空）。 */
  college_name?: string | null
  department_name?: string | null
  id: number
  username: string
  real_name: string
  college_id: number | null
  department_id: number | null
  roles: string[]
  permissions: string[]
  data_scope: DataScope
  is_super: boolean
}

export interface LoginPayload {
  username: string
  password: string
}

export interface ChangePasswordPayload {
  old_password: string
  new_password: string
}

/** 用户名密码登录；Refresh 令牌由后端通过 HttpOnly Cookie 下发，不出现在响应体。 */
export async function login(payload: LoginPayload): Promise<LoginResult> {
  // Phase 61 追加修（#2）：登录的失败提示**由登录页独家负责**（每次都必须反馈）。
  // 这里带 `silent` 让全局拦截器不弹，避免「拦截器 + 登录页」双弹或被 1.2s 去重吞掉。
  const response = await http.post<ApiEnvelope<LoginResult>>('/auth/login', payload, {
    silent: true,
  })
  return response.data.data as LoginResult
}

/** 用 Refresh Cookie 轮换新的 Access Token；Cookie 由浏览器自动携带（withCredentials）。 */
export async function refreshToken(): Promise<RefreshResult> {
  const response = await http.post<ApiEnvelope<RefreshResult>>('/auth/refresh')
  return response.data.data as RefreshResult
}

/** 退出：撤销 Refresh 令牌并清除认证 Cookie。 */
export async function logout(): Promise<void> {
  await http.post<ApiEnvelope<null>>('/auth/logout')
}

/** 获取当前用户档案、角色、权限与数据范围。 */
export async function fetchMe(): Promise<MeResult> {
  const response = await http.get<ApiEnvelope<MeResult>>('/auth/me')
  return response.data.data as MeResult
}

/** 修改本人密码：成功后后端撤销全部会话，前端需重新登录。 */
export async function changePassword(payload: ChangePasswordPayload): Promise<void> {
  await http.put<ApiEnvelope<null>>('/auth/password', payload)
}
