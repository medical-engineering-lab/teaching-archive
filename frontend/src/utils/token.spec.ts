/**
 * Phase 184：令牌与过期时刻（`docs/phase184-auth-session-renewal.md`）。
 *
 * 这里是「什么时候该续期」的唯一判据，方案给的口径是：
 * ```text
 * expiresAt = Date.now() + expires_in * 1000 - 60000   （60 秒提前量）
 * ```
 * 60 秒是为了留出「刷新一次 + 重放原请求」的时间；太短会在慢网络下刚刷完又过期，
 * 太长会让刷新显得过于频繁。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  clearAccessToken,
  getAccessToken,
  getAccessTokenExpiresAt,
  isAccessTokenExpiringSoon,
  setAccessToken,
  TOKEN_EXPIRY_LEEWAY_MS,
} from './token'

beforeEach(() => {
  sessionStorage.clear()
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-10-22T12:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
})

describe('Phase 184 令牌过期时刻', () => {
  it('按 expires_in 换算成绝对时刻，并扣掉 60 秒提前量', () => {
    setAccessToken('at', 1800)

    expect(getAccessToken()).toBe('at')
    expect(getAccessTokenExpiresAt()).toBe(Date.now() + 1800 * 1000 - 60_000)
    expect(TOKEN_EXPIRY_LEEWAY_MS).toBe(60_000)
  })

  it('过期时刻落在 sessionStorage（与令牌同生命周期，关标签页即失效）', () => {
    setAccessToken('at', 1800)

    expect(sessionStorage.getItem('tams.access_token_expires_at')).not.toBeNull()
    expect(localStorage.getItem('tams.access_token_expires_at')).toBeNull()
  })

  it('不带 expires_in（或非法值）时不记过期时刻 → 不主动续期，只走 401 兜底', () => {
    setAccessToken('at')
    expect(getAccessTokenExpiresAt()).toBeNull()
    expect(isAccessTokenExpiringSoon()).toBe(false)

    setAccessToken('at', Number.NaN)
    expect(getAccessTokenExpiresAt()).toBeNull()

    setAccessToken('at', 0)
    expect(getAccessTokenExpiresAt()).toBeNull()
  })

  it('未进入窗口（还有 10 分钟）不判定为「该刷新了」', () => {
    setAccessToken('at', 600)
    expect(isAccessTokenExpiringSoon()).toBe(false)
  })

  it('进入提前量窗口即判定为「该刷新了」', () => {
    // expires_in=60s → expiresAt = now，立刻进入窗口
    setAccessToken('at', 60)
    expect(isAccessTokenExpiringSoon()).toBe(true)

    // expires_in=120s → 过 61 秒后才进入窗口
    setAccessToken('at', 120)
    expect(isAccessTokenExpiringSoon()).toBe(false)
    vi.advanceTimersByTime(61_000)
    expect(isAccessTokenExpiringSoon()).toBe(true)
  })

  it('没有令牌时不判定为「该刷新了」（否则登录页会先打一次必失败的 refresh）', () => {
    expect(isAccessTokenExpiringSoon()).toBe(false)

    setAccessToken('at', 60)
    clearAccessToken()
    expect(isAccessTokenExpiringSoon()).toBe(false)
  })

  it('clearAccessToken 同时清掉令牌与过期时刻', () => {
    setAccessToken('at', 1800)
    clearAccessToken()

    expect(getAccessToken()).toBe('')
    expect(getAccessTokenExpiresAt()).toBeNull()
    expect(sessionStorage.getItem('tams.access_token')).toBeNull()
    expect(sessionStorage.getItem('tams.access_token_expires_at')).toBeNull()
  })
})
