import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { clearAccessToken, setAccessToken } from '@/utils/token'
import {
  changePassword as apiChangePassword,
  fetchMe,
  login as apiLogin,
  logout as apiLogout,
} from '@/api/auth'
import {
  endSessionEverywhere,
  isExplicitlyEnded,
  markSessionActive,
  refreshAccessTokenSingleFlight,
} from '@/api/authSession'
import type { DataScope, LoginPayload, MeResult } from '@/api/auth'

export interface UserProfile {
  /** Phase 94：所属组织名（顶栏直接展示，非按钮）。 */
  collegeName?: string | null
  departmentName?: string | null
  id: number | null
  username: string
  realName: string
  collegeId: number | null
  departmentId: number | null
  isSuper: boolean
}

/** 前端只渲染与菜单可见性；真正的权限强制在后端。 */
export const useAuthStore = defineStore('auth', () => {
  const token = ref('')
  const profile = ref<UserProfile>({
    id: null,
    username: '',
    realName: '',
    collegeId: null,
    departmentId: null,
    isSuper: false,
  })
  const roles = ref<string[]>([])
  const permissions = ref<string[]>([])
  const dataScope = ref<DataScope>('SELF')

  const isAuthenticated = computed(() => token.value.length > 0)
  const displayName = computed(() => profile.value.realName || profile.value.username || '未登录')

  /**
   * 写入令牌（可选带 `expires_in` 秒数）。
   *
   * Phase 184：过期时间也一起落 sessionStorage —— 请求拦截器靠它判断「该不该主动续期」。
   * 不带 `expires_in` 时只记令牌、不记过期时间（此时不主动刷新，只走 401 兜底）。
   */
  function setToken(value: string, expiresIn?: number): void {
    token.value = value
    setAccessToken(value, expiresIn)
    if (value) markSessionActive()
  }

  /** 用 /auth/me 的响应填充档案、角色、权限与数据范围（后端蛇形 -> 前端驼峰）。 */
  function applyMe(me: MeResult): void {
    profile.value = {
      id: me.id,
      username: me.username,
      realName: me.real_name,
      collegeId: me.college_id,
      departmentId: me.department_id,
      collegeName: me.college_name ?? null,
      departmentName: me.department_name ?? null,
      isSuper: me.is_super,
    }
    roles.value = me.roles
    permissions.value = me.permissions
    dataScope.value = me.data_scope
  }

  /**
   * 其他标签页刷新成功后同步令牌（Phase 184）。
   *
   * **只落令牌**，不请求 `/auth/refresh`、不广播（广播方已经发过了）——
   * 否则两个标签页会就同一张 Cookie 互相刷新，把对方踢下线。
   */
  function applyAccessToken(value: string, expiresIn?: number): void {
    token.value = value
    setAccessToken(value, expiresIn)
    if (value) markSessionActive()
  }

  /** 用户名密码登录：写入 Access Token，并补拉完整档案（含组织与 is_super）。 */
  async function login(payload: LoginPayload): Promise<void> {
    const result = await apiLogin(payload)
    setToken(result.access_token, result.expires_in)
    profile.value = {
      id: result.user.id,
      username: result.user.username,
      realName: result.user.realName,
      collegeId: null,
      departmentId: null,
      isSuper: false,
    }
    roles.value = result.roles
    permissions.value = result.permissions
    dataScope.value = result.data_scope
    const me = await fetchMe()
    applyMe(me)
  }

  /**
   * 用 Refresh Cookie 静默续期 Access Token。
   *
   * Phase 184：走**页面内单飞**（并发调用只发一次 `/auth/refresh`），
   * 并在成功后由协调器广播给其他标签页。
   */
  async function refresh(): Promise<void> {
    const next = await refreshAccessTokenSingleFlight()
    if (!next) throw new Error('登录状态已失效，请重新登录')
    token.value = next
  }

  /** 拉取当前用户档案，刷新内存中的主体信息。 */
  async function loadMe(): Promise<void> {
    const me = await fetchMe()
    applyMe(me)
  }

  /**
   * 启动自检：尝试用 Refresh Cookie 续期并加载档案；失败则视为未登录。
   *
   * Phase 200 §2B：**用户明确退出过就不再自动恢复** —— 新标签页 / 重开浏览器都
   * 走这一句判断。否则刚点完「退出」，随手点一个下载链接开新标签页，人又被
   * Refresh Cookie 悄悄登回来了（`isExplicitlyEnded()` 是持久标记，见 authSession）。
   */
  async function bootstrap(): Promise<void> {
    if (isExplicitlyEnded()) {
      reset()
      return
    }
    try {
      await refresh()
      await loadMe()
    } catch {
      reset()
    }
  }

  /**
   * 退出：先通知后端撤销令牌，再清理本地会话并**广播给所有标签页**。
   *
   * Phase 184：广播是关键 —— 否则别的标签页还拿着旧 Access Token 继续请求，
   * 直到 30 分钟后才各自撞 401。
   */
  async function logout(): Promise<void> {
    try {
      await apiLogout()
    } finally {
      endSessionEverywhere()
      reset()
    }
  }

  /** 改密：成功后后端撤销全部会话，前端（含其他标签页）回到未登录态。 */
  async function changePassword(oldPassword: string, newPassword: string): Promise<void> {
    await apiChangePassword({ old_password: oldPassword, new_password: newPassword })
    endSessionEverywhere()
    reset()
  }

  function hasPermission(code: string): boolean {
    return permissions.value.includes(code)
  }

  function hasAnyPermission(codes: string[]): boolean {
    return codes.some((code) => permissions.value.includes(code))
  }

  /**
   * 只清**当前标签页**的内存与令牌。
   *
   * Phase 184：这里**不调用后端 `/auth/logout`、也不广播**。进入登录页时用它 ——
   * 之前进 `/login` 会真撤销共享的 Refresh Cookie，把其他标签页一起踢下线。
   */
  function reset(): void {
    token.value = ''
    profile.value = {
      id: null,
      username: '',
      realName: '',
      collegeId: null,
      departmentId: null,
      isSuper: false,
    }
    roles.value = []
    permissions.value = []
    dataScope.value = 'SELF'
    clearAccessToken()
  }

  return {
    token,
    profile,
    roles,
    permissions,
    dataScope,
    isAuthenticated,
    displayName,
    setToken,
    applyAccessToken,
    applyMe,
    login,
    refresh,
    loadMe,
    bootstrap,
    logout,
    changePassword,
    hasPermission,
    hasAnyPermission,
    reset,
  }
})
