/**
 * 会话生命周期事件名（Phase 184，方案见 `docs/phase184-auth-session-renewal.md`）。
 *
 * 单独放一个**零依赖**模块，是为了让「产生事件的人」和「听到事件的人」都能引用同一个常量，
 * 又不互相 import：
 * ```text
 * api/authSession.ts      （发送方：会话协调器）
 *   ├── utils/realtime.ts        （接收方：停止 SSE 重连）
 *   ├── components/NotificationBell.vue （接收方：停止未读轮询）
 *   └── main.ts                  （接收方：跳登录页）
 * ```
 * 如果常量写在 `authSession.ts` 里，`realtime.ts` 一引用就会把
 * `authSession → api/auth → http` 整条链路拖进来（循环依赖 + 测试要跟着 mock 一串模块）。
 */

/** 同页 DOM 事件名：`window.dispatchEvent(new CustomEvent(...))`。 */
export const SESSION_ENDED_EVENT = 'tams:auth:session-ended'
