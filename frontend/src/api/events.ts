import http from './http'
import type { ApiEnvelope } from './types'

/** 实时通道票据（60s 内有效、用后即焚）。`GET /events/ticket`（Bearer 鉴权）。 */
export interface RealtimeTicket {
  ticket: string
  expires_in: number
}

export async function fetchRealtimeTicket(): Promise<RealtimeTicket> {
  const response = await http.get<ApiEnvelope<RealtimeTicket>>('/events/ticket', { silent: true })
  return response.data.data as RealtimeTicket
}
