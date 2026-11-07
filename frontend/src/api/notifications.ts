import http from './http'
import type { ApiEnvelope, PageData } from './types'

/**
 * 站内通知类型 —— **必须与后端 `app/models/enums.py::NotificationType` 逐条对齐**（Phase 157）。
 *
 * Phase 157 之前只有 7 个，漏了 `maintenance_assigned` / `maintenance_auto_submitted`，
 * 于是界面直接把 snake_case 枚举值当标签显示（截图里的 `maintenance_auto_submitted`）。
 * 后端加新枚举时**同步加这里**，否则又会出现原文。
 */
export type NotificationType =
  | 'item_due'
  | 'item_overdue'
  | 'item_rejected'
  | 'review_pending'
  | 'manual_remind'
  | 'review_chain_missing'
  | 'task_assigned'
  | 'maintenance_assigned'
  | 'maintenance_auto_submitted'
  | 'project_dispatched'

export interface NotificationRow {
  id: number
  type: NotificationType
  level: 'INFO' | 'WARNING' | 'DANGER'
  title: string
  message: string
  ref_type: string | null
  ref_id: number | null
  is_read: boolean
  read_at: string | null
  created_at: string
}

export interface UnreadCount {
  unread: number
  by_type: Record<string, number>
}

export interface RemindResult {
  created: number
  skipped: number
}

/**
 * 类型 → 中文标签（Phase 157：**九个**全部齐，与后端 `NotificationType` 同源）。
 *
 * 界面只在**未知类型**时回落原文（`?? item.type`）—— 正常情况下列表里不该出现 snake_case。
 * 值类型仍是 `Record<string, string>`：后端将来先上线新枚举、前端尚未重新构建时，
 * 界面要能优雅回落，而不是把整个对象窄化成联合键后索引报错。
 * 「数量 / 键名与后端一致」由 `NOTIFICATION_TYPE_KEYS` + `api/notifications.spec.ts` 守住。
 */
export const NOTIFICATION_TYPE_LABELS: Record<string, string> = {
  item_due: '临近截止',
  item_overdue: '已逾期',
  item_rejected: '被退回',
  review_pending: '待审核',
  manual_remind: '催办提醒',
  review_chain_missing: '审核链未配置',
  task_assigned: '任务改派',
  maintenance_assigned: '维护任务分配',
  maintenance_auto_submitted: '自动提交',
  project_dispatched: '项目下发',
}

/**
 * 与 `NotificationType` 联合成员**逐条对应**的键列表。
 *
 * 用途：测试里断言「枚举成员 ↔ 映射表键」一一齐平（只加类型不加映射 → 界面显示原文，
 * 这类漏项肉眼很难发现，用一次断言钉死）。
 */
export const NOTIFICATION_TYPE_KEYS: NotificationType[] = [
  'item_due',
  'item_overdue',
  'item_rejected',
  'review_pending',
  'manual_remind',
  'review_chain_missing',
  'task_assigned',
  'maintenance_assigned',
  'maintenance_auto_submitted',
  'project_dispatched',
]

export const NOTIFICATION_LEVEL_TAGS: Record<string, 'info' | 'warning' | 'danger'> = {
  INFO: 'info',
  WARNING: 'warning',
  DANGER: 'danger',
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

/**
 * 我的通知分页：未读优先、再按时间倒序。
 * 站内通知是个人资源（后端服务层强制 `user_id = 当前用户`），因此无需权限码。
 */
export async function listNotifications(params: {
  is_read?: boolean
  page?: number
  page_size?: number
} = {}): Promise<PageData<NotificationRow>> {
  const response = await http.get<ApiEnvelope<PageData<NotificationRow>>>('/notifications', {
    params,
  })
  return unwrap(response.data)
}

/** 未读数与按类型分布（顶栏角标）。 */
export async function fetchUnreadCount(): Promise<UnreadCount> {
  const response = await http.get<ApiEnvelope<UnreadCount>>('/notifications/unread-count')
  return unwrap(response.data)
}

/** 标记单条已读；非本人记录后端返回 404。 */
export async function markNotificationRead(id: number): Promise<NotificationRow> {
  const response = await http.post<ApiEnvelope<NotificationRow>>(
    `/notifications/${id}/read`,
  )
  return unwrap(response.data)
}

/** 全部标记已读，返回受影响条数。 */
export async function markAllNotificationsRead(): Promise<number> {
  const response = await http.post<ApiEnvelope<{ updated: number }>>(
    '/notifications/read-all',
  )
  return unwrap(response.data).updated
}

/**
 * 手动催办：对指定任务项提醒其负责人（`task:manage`）。
 * 同一任务项同一天重复催办不产生第二条通知（后端幂等键）。
 */
export async function remindTaskItems(
  itemIds: number[],
  note?: string | null,
): Promise<RemindResult> {
  const response = await http.post<ApiEnvelope<RemindResult>>('/notifications/remind', {
    item_ids: itemIds,
    note: note?.trim() || null,
  })
  return unwrap(response.data)
}
