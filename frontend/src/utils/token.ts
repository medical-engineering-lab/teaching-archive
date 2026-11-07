/**
 * Access Token 只保存在会话存储，不写入持久化存储与日志。
 *
 * Phase 184（认证续期）：除令牌本身外，**再存一个过期时刻**。
 * 令牌 30 分钟到期，这里按 `expires_in` 换算成绝对时间，并**一次性扣掉提前量**
 * （默认 60 秒）—— 之后所有判断都只是「now 与 expiresAt 比大小」，不必到处减。
 */

const TOKEN_KEY = 'tams.access_token'
const EXPIRES_KEY = 'tams.access_token_expires_at'

/**
 * 提前量：留出「刷新一次 + 重放原请求」的时间。
 *
 * 太短（如 5s）会在慢网络下出现「刚刷新完又过期」；太长（如 5 分钟）会让
 * 每次刷新都显得过于频繁。60 秒是方案给的口径。
 */
export const TOKEN_EXPIRY_LEEWAY_MS = 60_000

export function getAccessToken(): string {
  return sessionStorage.getItem(TOKEN_KEY) ?? ''
}

/**
 * 保存令牌（可选同时保存过期时刻）。
 *
 * `expiresIn` 单位是**秒**，直接来自登录 / 刷新响应的 `expires_in`。
 * 不传（或不合法）表示「过期时间未知」—— 此时**不主动刷新**，只走 401 兜底，
 * 这是为了让只有令牌、没有过期时间的旧调用点（含测试）行为保持不变。
 */
export function setAccessToken(token: string, expiresIn?: number): void {
  sessionStorage.setItem(TOKEN_KEY, token)
  if (typeof expiresIn === 'number' && Number.isFinite(expiresIn) && expiresIn > 0) {
    sessionStorage.setItem(
      EXPIRES_KEY,
      String(Date.now() + expiresIn * 1000 - TOKEN_EXPIRY_LEEWAY_MS),
    )
  } else {
    sessionStorage.removeItem(EXPIRES_KEY)
  }
}

/** 已扣掉提前量的过期时刻（毫秒）；未知返回 `null`。 */
export function getAccessTokenExpiresAt(): number | null {
  const raw = sessionStorage.getItem(EXPIRES_KEY)
  if (!raw) return null
  const value = Number(raw)
  return Number.isFinite(value) ? value : null
}

/**
 * 是否已进入「该刷新了」的窗口。
 *
 * 三条判据缺一不可：有令牌、过期时间已知、已到（含提前量扣减后的）时刻。
 * **没有令牌时返回 `false`** —— 未登录不该触发刷新，否则登录页会先打一次必失败的 `/auth/refresh`。
 */
export function isAccessTokenExpiringSoon(): boolean {
  if (!getAccessToken()) return false
  const expiresAt = getAccessTokenExpiresAt()
  if (expiresAt === null) return false
  return Date.now() >= expiresAt
}

export function clearAccessToken(): void {
  sessionStorage.removeItem(TOKEN_KEY)
  sessionStorage.removeItem(EXPIRES_KEY)
}
