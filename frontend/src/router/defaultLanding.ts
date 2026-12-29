/**
 * 默认落地页计算（2026-10-22 调整）。
 *
 * 教研管理员 / 学院管理员 / 超管登录后统一直接进入统计分析；教师仍进工作台。
 * 多角色账号只要包含任一管理角色，也按管理角色落统计分析，避免入口视图不一致。
 *
 * 纯函数（不依赖 store / router），方便单测直接断言。
 */

/** 管理角色（教研 / 学院 / 超管）的默认落地页。 */
export const ADMIN_HOME = '/statistics'

/** 兼容旧命名：超管也使用统计分析首页。 */
export const SUPER_ADMIN_HOME = ADMIN_HOME

/** 教师/空角色默认落地页。 */
export const DEFAULT_HOME = '/dashboard'

/** Phase 346：档案检查（只读 + 打分）的默认落地页 —— 它没有 `statistics:view`，不能落统计分析。 */
export const INSPECTOR_HOME = '/archive-check'

const ADMIN_ROLES = new Set(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN', 'SUPER_ADMIN'])

/** 只有检查员角色时落「档案检查」；同时具备管理角色时仍按管理角色落统计分析。 */
const INSPECTOR_ROLES = new Set(['ARCHIVE_INSPECTOR'])

export function defaultLandingFor(roles: string[]): string {
  if (roles.some((role) => ADMIN_ROLES.has(role))) return ADMIN_HOME
  if (roles.some((role) => INSPECTOR_ROLES.has(role))) return INSPECTOR_HOME
  return DEFAULT_HOME
}

/**
 * 登录成功后到底去哪个页面（Phase 160 热修）。
 *
 * ```text
 * 问题：LoginView 原来无条件 `router.replace(route.query.redirect ?? '/')`。
 *      只要 URL 上带着 `?redirect=/task-center`（用户上次被踢、或收藏了那个地址），
 *      登录后就被带到任务中心 —— 角色默认落地（超管 /archives、其余 /dashboard）完全失效。
 * 口径：**只有「深链」才尊重 redirect**，「默认入口」一律按角色落地。
 *      深链 = 不是 `/`、不是 `/dashboard`、也不是任何「登录入口页」的地址。
 * ```
 *
 * 为什么 `/dashboard` 也算「默认入口」而不是深链：它是历史默认首页，
 * 登录页上带 `?redirect=/dashboard` 几乎全是守卫写进去的兜底值，不是用户意图。
 * 真正想去工作台的角色（教师 / 学院 / 教研）按角色落地本来就会落到 `/dashboard`，不受影响。
 */
const NON_DEEPLINK_PATHS = new Set(['/', '/dashboard'])

export function landingAfterLogin(roles: string[], redirect: unknown): string {
  const fallback = defaultLandingFor(roles)
  if (typeof redirect !== 'string') return fallback
  const raw = redirect.trim()
  if (!raw) return fallback
  // 只接受站内绝对路径：`//evil.com` 是协议相对 URL，必须挡掉（否则等于开放重定向）
  if (!raw.startsWith('/') || raw.startsWith('//')) return fallback
  const path = raw.split('#')[0].split('?')[0]
  if (path === '') return fallback
  if (NON_DEEPLINK_PATHS.has(path)) return fallback
  // 登录页自己（含 /login/super 等角色入口）不该成为落地目标：会原地打转
  if (path === '/login' || path.startsWith('/login/')) return fallback
  // 无权限页也不落地：守卫会把用户弹进 /403，不如按角色落地
  if (path === '/403' || path === '/404') return fallback
  return raw
}
