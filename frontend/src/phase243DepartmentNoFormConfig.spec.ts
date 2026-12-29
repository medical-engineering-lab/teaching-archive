/**
 * Phase 243（2026-12-01 用户裁决）：**去掉教研室主任的「表格配置」**，归院系管理员与超管。
 *
 * 用户原话：
 *
 * > 去掉教研室主任的表格配置功能，这个功能归院系管理员和超级管理员
 *
 * 为什么不是"把菜单藏起来"就够了：
 *
 * 1. 菜单只是**软约束** —— 深链 `/config-center`、书签、历史记录都能绕过；
 * 2. `form:view` **不能**当判据：那个码四个角色都有（教师在线填报要读表字段定义），
 *    撤掉会把填报链路一起弄坏 —— 所以路由用 `roles` 白名单收口；
 * 3. 后端写入口本来就安全（`form:manage` 只授学院 + 超管），这里补一条反向断言，
 *    防止以后有人"顺手"把它给教研室。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { MENU_MATRIX } from '@/layouts/menuMatrix'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const ROUTER = source('./router/index.ts').replace(/\r\n/g, '\n')
const BOOTSTRAP = source('../../backend/app/core/bootstrap_data.py').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

describe('Phase 243 §1 菜单：教研室没有「表格配置」', () => {
  it('教研室管理员菜单里没有 /config-center', () => {
    const indexes = (MENU_MATRIX.DEPARTMENT_ADMIN ?? []).map((item) => item.index)
    expect(indexes).not.toContain('/config-center')
    const titles = (MENU_MATRIX.DEPARTMENT_ADMIN ?? []).map((item) => item.title)
    expect(titles).not.toContain('表格配置')
    expect(titles).not.toContain('配置中心')
  })

  it('学院管理员与超管仍然保留（一个叫「表格配置」、一个叫「配置中心」）', () => {
    expect((MENU_MATRIX.COLLEGE_ADMIN ?? []).map((i) => i.index)).toContain('/config-center')
    expect((MENU_MATRIX.COLLEGE_ADMIN ?? []).map((i) => i.title)).toContain('表格配置')
    expect((MENU_MATRIX.SUPER_ADMIN ?? []).map((i) => i.index)).toContain('/config-center')
  })

  it('教研室菜单其余项没被误删（统计分析 / 工作台 / 项目中心 / 档案中心 / 人员与组织）', () => {
    expect((MENU_MATRIX.DEPARTMENT_ADMIN ?? []).map((i) => i.title)).toEqual([
      '统计分析',
      // Phase 327：统计分析下面的「档案检查」
      '档案检查',
      '工作台',
      '项目中心',
      '档案中心',
      // Phase 321：备份/还原独立成左侧功能
      '备份与还原',
      '人员与组织',
    ])
  })
})

describe('Phase 243 §2 路由：深链也进不去（roles 白名单，不是 form:view）', () => {
  it('/config-center 的 meta 带 roles 白名单，只含学院管理员与超管', () => {
    const block = slice(ROUTER, "path: 'config-center'", 620)
    expect(block).toContain("roles: ['COLLEGE_ADMIN', 'SUPER_ADMIN']")
    // 仍保留 form:view（四角色共有，作为能力位兜底），但判定不能只靠它
    expect(block).toContain("permission: 'form:view'")
  })

  it('守卫真的读了 meta.roles（只写 meta 不判定等于没写）', () => {
    const guard = slice(ROUTER, 'const roles = to.meta.roles as string[] | undefined', 220)
    expect(guard).toContain('roles.some((role) => auth.roles.includes(role))')
    expect(guard).toContain("path: '/403'")
  })
})

describe('Phase 243 §3 后端权限：写入口本来就不给教研室', () => {
  it('教研室权限清单有 form:view、没有 form:manage', () => {
    const block = slice(BOOTSTRAP, '_DEPARTMENT_ADMIN_PERMISSIONS = [', 2000)
    expect(block).toContain('"form:view"')
    expect(block).not.toContain('"form:manage"')
  })

  it('学院管理员有 form:manage；超管拿全量（ALL_PERMISSION_CODES）', () => {
    expect(slice(BOOTSTRAP, '_COLLEGE_ADMIN_PERMISSIONS = [', 2000)).toContain('"form:manage"')
    expect(BOOTSTRAP).toContain('"SUPER_ADMIN": ALL_PERMISSION_CODES')
    // 权限码本身在 PERMISSIONS 里注册过（否则上面那行拿不到它）
    expect(BOOTSTRAP).toContain('"form:manage",')
  })

  it('form:view 仍授教师（填报要读字段定义）—— 别为了"收口"把它撤了', () => {
    expect(slice(BOOTSTRAP, '_TEACHER_PERMISSIONS = [', 2000)).toContain('"form:view"')
  })
})
