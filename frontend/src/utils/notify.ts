import { ElMessage } from 'element-plus'

/**
 * 提示去重（Phase 61 引入；Phase 92 §4 升级为**按文案**去重；Phase 131 起**错误与警告共用**）。
 *
 * 现状：拦截器弹一条、页面 catch 再弹一条（且页面用的是 axios 的
 * `Request failed with status code NNN` 原文），一次失败弹两条、还有英文原码。
 *
 * 策略：拦截器先把错误对象的 message 换成中文业务文案（页面复用时自然一致），
 * 再统一走这里 —— **同一文案**在 `DEDUPE_WINDOW_MS` 窗口内只弹第一条，重复的自动吞掉。
 *
 * Phase 92 §4（2000ms + Map）：旧实现只记「最后一条文案」（单槽），交替出现的
 * A / B / A / B 全部放行 → 实测一次交互叠 4~5 条红条。现改为 `Map<message, timestamp>`：
 * 同文案窗口内只弹第一条；窗口外仍弹；**不同文案互不影响**。
 *
 * 为什么不用 `ElMessage` 的 `grouping`：它只合并「当前仍显示」的消息（首条关闭后
 * 重复触发会再弹一条），实现不了时间窗口语义，且与本文件 `force` 语义冲突。
 *
 * Phase 61 追加修（#2）：**「用户主动动作」的失败必须每次都反馈** —— 否则登录连续输错两次、
 * 第二次静默，用户会以为按钮没反应。所以提供 `force`：跳过去重判断但**仍写入去重状态**
 * （这样紧随其后来自页面 catch 的同文案提示依旧会被吞掉 → 一次失败仍只有一条）。
 */
export interface NotifyOptions {
  /** 强制弹出（跳过去重窗口判断），用于写操作等「每次都要有反馈」的动作。 */
  force?: boolean
}

const DEDUPE_WINDOW_MS = 2000

/**
 * 每条文案最近一次弹出时间（**按「级别 + 文案」各记各的**，互不干扰）。
 *
 * 键带级别：错误与警告共用一个 Map，但「同样的字」不该互相吞（一个是报错、一个是说明）。
 */
const lastShownAt = new Map<string, number>()

/** Map 上限：超过后清理过期项，防长会话内存增长（不改变弹窗行为）。 */
const MAX_TRACKED_MESSAGES = 50

function pruneExpired(now: number): void {
  for (const [msg, at] of lastShownAt) {
    if (now - at >= DEDUPE_WINDOW_MS) lastShownAt.delete(msg)
  }
}

function notify(kind: 'error' | 'warning', message: string, options: NotifyOptions): void {
  if (!message) return
  const key = `${kind}:${message}`
  const now = Date.now()
  const lastAt = lastShownAt.get(key) ?? 0
  const duplicated = !options.force && now - lastAt < DEDUPE_WINDOW_MS
  lastShownAt.set(key, now)
  if (duplicated) return
  ElMessage[kind](message)
  if (lastShownAt.size > MAX_TRACKED_MESSAGES) pruneExpired(now)
}

export function notifyError(message: string, options: NotifyOptions = {}): void {
  notify('error', message, options)
}

/**
 * 同款去重的**警告**提示（Phase 131）。
 *
 * ⚠️ 这里刻意**不用** `ElMessage` 的 `grouping` —— 理由与本文件头那条相同：`grouping` 只合并
 * 「当前仍显示」的消息，首条一关、再触发又是新的一条，做不出「时间窗口」语义；而且它没法与
 * `force` 共存。故复用的仍是同一个 `lastShownAt` 判据，只是换个出口 `ElMessage.warning`。
 *
 * 为什么需要它：**用户主动动作**类的说明性提示也会被连点叠出来 —— 实测「预览一张还没填写的
 * 材料」连点几行叠了 4 条一模一样的黄条（与 `notifyError` 当年要治的是同一个毛病）。
 */
export function notifyWarning(message: string, options: NotifyOptions = {}): void {
  notify('warning', message, options)
}

/** 仅供测试：清空去重状态（否则用例之间会互相吞提示）。 */
export function __resetNotifyForTest(): void {
  lastShownAt.clear()
}
