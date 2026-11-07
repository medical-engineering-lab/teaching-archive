/**
 * 默认落地页：教研 / 学院 / 超管统一进统计分析，教师进工作台。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { ADMIN_HOME, DEFAULT_HOME, SUPER_ADMIN_HOME, defaultLandingFor } from '@/router/defaultLanding'

describe('defaultLandingFor', () => {
  it('教研 / 学院 / 超管 → /statistics', () => {
    expect(defaultLandingFor(['SUPER_ADMIN'])).toBe('/statistics')
    expect(defaultLandingFor(['COLLEGE_ADMIN'])).toBe('/statistics')
    expect(defaultLandingFor(['DEPARTMENT_ADMIN'])).toBe('/statistics')
    expect(ADMIN_HOME).toBe('/statistics')
    expect(SUPER_ADMIN_HOME).toBe('/statistics')
  })

  it('多角色账号只要含管理角色 → /statistics', () => {
    expect(defaultLandingFor(['SUPER_ADMIN', 'DEPARTMENT_ADMIN'])).toBe('/statistics')
    expect(defaultLandingFor(['DEPARTMENT_ADMIN', 'TEACHER'])).toBe('/statistics')
  })

  it('教师 / 空角色 → /dashboard', () => {
    expect(defaultLandingFor(['TEACHER'])).toBe('/dashboard')
    expect(defaultLandingFor([])).toBe('/dashboard')
    expect(DEFAULT_HOME).toBe('/dashboard')
  })

  it('业务守卫不再把管理员的 /dashboard 强制改回 /statistics', () => {
    const code = readFileSync('src/router/index.ts', 'utf-8')
    expect(code).toContain('redirect: () => defaultLandingFor(useAuthStore().roles)')
    expect(code).not.toContain("to.path === '/dashboard' && landing !== to.path")
  })
})
