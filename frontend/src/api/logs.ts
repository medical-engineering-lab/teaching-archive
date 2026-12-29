import http from './http'
import type { ApiEnvelope, PageData } from './types'

/** 操作日志行（列表）。 */
export interface OperationLogRow {
  id: number
  user_id: number | null
  username: string
  module: string
  operation_type: string
  target_type: string | null
  target_id: number | null
  target_name: string | null
  request_ip: string | null
  user_agent: string | null
  request_id: string | null
  result: string
  duration_ms: number | null
  created_at: string
}

export interface OperationLogDetail extends OperationLogRow {
  detail: Record<string, unknown> | null
}

export interface LoginLogRow {
  id: number
  user_id: number | null
  username: string
  event_type: string
  result: string
  failure_reason: string | null
  request_ip: string | null
  request_id: string | null
  created_at: string
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

export async function listOperationLogs(params: {
  username?: string
  module?: string
  operation_type?: string
  result?: string
  start_time?: string
  end_time?: string
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
} = {}): Promise<PageData<OperationLogRow>> {
  const response = await http.get<ApiEnvelope<PageData<OperationLogRow>>>('/operation-logs', {
    params,
  })
  return unwrap(response.data)
}

export async function getOperationLog(logId: number): Promise<OperationLogDetail> {
  const response = await http.get<ApiEnvelope<OperationLogDetail>>(`/operation-logs/${logId}`)
  return unwrap(response.data)
}

export async function listLoginLogs(params: {
  username?: string
  event_type?: string
  result?: string
  start_time?: string
  end_time?: string
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
} = {}): Promise<PageData<LoginLogRow>> {
  const response = await http.get<ApiEnvelope<PageData<LoginLogRow>>>('/login-logs', { params })
  return unwrap(response.data)
}

export async function exportLogs(params: {
  username?: string
  module?: string
  event_type?: string
  result?: string
  start_time?: string
  end_time?: string
} = {}): Promise<Blob> {
  const response = await http.get('/logs/export', { params, responseType: 'blob' })
  return response.data as Blob
}
