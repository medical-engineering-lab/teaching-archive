import axios, {
  type AxiosError,
  type AxiosInstance,
  type InternalAxiosRequestConfig,
} from 'axios'
import type { ApiEnvelope } from './types'
import {
  clearAccessToken,
  getAccessToken,
  isAccessTokenExpiringSoon,
} from '@/utils/token'
import { isAuthError, messageForCode } from '@/utils/error-message'
import { notifyError } from '@/utils/notify'

/** 后端下发的可读 CSRF Cookie 名，须与 backend/app/core/security.py 保持一致。 */
const CSRF_COOKIE_NAME = 'tams_csrf'

/** 会话彻底失效时对用户说的话（不再把 axios 的英文原文漏到页面）。 */
export const AUTH_EXPIRED_MESSAGE = '登录状态已失效，请重新登录'

/**
 * 认证端点：它们的失败**不由全局拦截器兜底**。
 *
 * - `/auth/login` 失败由登录页展示（用户名密码错、锁定）；
 * - `/auth/refresh` 失败由会话协调器决定「是结束会话还是网络抖动」；
 * - `/auth/logout` 失败无所谓（本地照样清）。
 *
 * 这三个端点既不参与「401 → 刷新 → 重放」，也不触发全局跳登录，
 * 否则恢复流程会自己把自己打断。
 */
const AUTH_ENDPOINTS = ['/auth/login', '/auth/refresh', '/auth/logout']

function isAuthEndpoint(url: string | undefined): boolean {
  const path = (url ?? '').split('?')[0]
  return AUTH_ENDPOINTS.some((endpoint) => path === endpoint || path.endsWith(endpoint))
}

/** 读取可读 Cookie（HttpOnly 的 Refresh Cookie 读不到，符合双提交设计）。 */
function getCookie(name: string): string {
  const escaped = name.replace(/([.?*+^$[\]\\(){}|-])/g, '\\$1')
  const match = document.cookie.match(new RegExp('(?:^|; )' + escaped + '=([^;]*)'))
  return match ? decodeURIComponent(match[1]) : ''
}

/** API 基地址：Axios 与 SSE（EventSource 不走 axios）共用，避免两处漂移。 */
export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

/** 统一 Axios 实例：请求带 Token 与请求 ID，响应失败统一提示。 */
const http: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20000,
  withCredentials: true,
})

/**
 * 令牌续期钩子（Phase 184）。
 *
 * 由 `main.ts` 注入 `ensureFreshAccessToken` —— `http.ts` **不直接 import 会话协调器**，
 * 否则 `authSession → api/auth → http` 会成环。注入失败（未安装）时退化为原来的
 * 「401 直接结束会话」行为。
 */
export type TokenRefresher = (options?: { force?: boolean }) => Promise<string | null>

let tokenRefresher: TokenRefresher | null = null

export function setTokenRefresher(refresher: TokenRefresher | null): void {
  tokenRefresher = refresher
}

let unauthorizedHandler: (() => void) | null = null

/** 注册 401 回调，避免此处直接依赖 router 造成循环引用。 */
export function onUnauthorized(handler: () => void): void {
  unauthorizedHandler = handler
}

/** 重放标记：只允许「刷新后重试一次」，防止 401 打成死循环。 */
type RetriableConfig = InternalAxiosRequestConfig & { _retryAfterRefresh?: boolean }

function requestId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`
}

http.interceptors.request.use(async (config) => {
  const url = config.url ?? ''
  const token = getAccessToken()
  // 主动续期：临近过期就先换一张，省掉「先 401 红一下再恢复」的观感。
  // 失败不在这里报错（网络抖动很常见），继续用旧令牌发请求，由 401 分支统一收口。
  if (token && tokenRefresher && !isAuthEndpoint(url) && isAccessTokenExpiringSoon()) {
    try {
      await tokenRefresher({ force: false })
    } catch {
      /* 续期失败不阻塞请求：交给 401 分支统一收口 */
    }
  }
  const usable = getAccessToken()
  if (usable) {
    config.headers.Authorization = `Bearer ${usable}`
  }
  config.headers['X-Request-ID'] = requestId()
  const method = (config.method ?? '').toLowerCase()
  if (['post', 'put', 'patch', 'delete'].includes(method)) {
    // 双提交 CSRF：请求头令牌必须等于可读 Cookie `tams_csrf` 的值（后端 verify_csrf 校验）。
    // 登录前该 Cookie 尚未下发，故仅在存在时才附加头；强制校验仅作用于 /auth/password。
    const csrf = getCookie(CSRF_COOKIE_NAME)
    if (csrf) {
      config.headers['X-CSRF-Token'] = csrf
    }
  }
  return config
})

http.interceptors.response.use(
  (response) => response,
  async (error: AxiosError<ApiEnvelope<unknown>>) => {
    const envelope = error.response?.data
    const code = envelope?.code ?? 0
    const status = error.response?.status ?? 0
    const config = error.config as RetriableConfig | undefined
    const url = config?.url

    if (status === 401 || isAuthError(code)) {
      // 认证端点自身的 401 交给调用方（登录页 / 会话协调器），这里不兜底
      if (isAuthEndpoint(url)) return Promise.reject(error)

      // 40106 = 已被另一终端挤下线：刷新也救不回来，别多发一次 /auth/refresh。
      if (code === 40106) {
        clearAccessToken()
        error.message = '该账号已在其他终端登录，请重新登录'
        unauthorizedHandler?.()
        return Promise.reject(error)
      }

      // 先尝试一次续期再重放：令牌 30 分钟到期是常态，不该直接踢人
      if (tokenRefresher && config && config._retryAfterRefresh !== true) {
        config._retryAfterRefresh = true
        const token = await tokenRefresher({ force: true })
        if (token) return http.request(config)
      }

      // 刷新也救不回来 → 真·会话结束
      clearAccessToken()
      error.message = AUTH_EXPIRED_MESSAGE
      unauthorizedHandler?.()
      return Promise.reject(error)
    }

    if (!error.config?.silent) {
      // B1：统一中文文案 + 去重。顺带把 error.message 换成业务文案，
      // 页面 catch 里 `err.message` 就不会再冒出 "Request failed with status code NNN"。
      const message = messageForCode(code, envelope?.message)
      error.message = message
      // Phase 61 追加修（#2）：**写操作（用户主动动作）的失败每次都弹** —— 否则连点两次、
      // 第二次被 1.2s 去重吞掉，用户以为按钮没反应（登录页最明显）；
      // GET 这类加载 / 实时刷新失败继续去重，避免后台重拉反复刷屏。
      const method = (error.config?.method ?? '').toLowerCase()
      const isUserAction = ['post', 'put', 'patch', 'delete'].includes(method)
      notifyError(message, { force: isUserAction })
    }
    return Promise.reject(error)
  },
)

export default http
