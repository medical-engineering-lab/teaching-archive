/**
 * 通知已读状态的**跨组件同步**（Phase 41）。
 *
 * 问题：铃铛（`NotificationBell`）、工作台「我的通知」卡片（`DashboardView`）、
 * 通知中心页（`NotificationsView`）各自持有一份未读数据 —— 在铃铛里点「全部已读」，
 * 工作台卡片的未读数不会变，必须刷新页面才归零。
 *
 * 解法：一个极轻的事件总线（`window` 自定义事件），任何一处改变了已读状态就广播，
 * 其它持有方收到后重新拉取自己的那份数据。刻意不引入 Pinia store —— 通知数据是
 * 「按需拉取 + 短生命周期」，用事件同步比造全局状态更简单、且不会出现陈旧副本。
 */

export const NOTIFICATIONS_CHANGED_EVENT = 'tams:notifications-changed'

/** 广播「通知已读状态变了」（单条已读 / 全部已读 / 新通知到达）。 */
export function emitNotificationsChanged(): void {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED_EVENT))
}

/** 订阅变更，返回取消订阅函数（组件 `onBeforeUnmount` 里调用）。 */
export function onNotificationsChanged(handler: () => void): () => void {
  if (typeof window === 'undefined') return () => {}
  window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, handler)
  return () => window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, handler)
}
