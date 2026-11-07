/**
 * Phase 60（P0-1）：实时连接提升为「全站一条」——页面壳的建连/断连契约。
 *
 * 覆盖：①挂载即 startRealtime（登录后只此一处建连）②卸载即 stopRealtime
 * ③点「退出」后也断连（不留带旧 token 的长连接）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { existsSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  push: vi.fn(async () => {}),
  logout: vi.fn(async () => {}),
  start: vi.fn(),
  stop: vi.fn(),
}))

/**
 * Phase 160：`MainLayout` 新增了 `useRoute()`（算 `activeMenu` 菜单高亮）。
 * 这里 mock 一份可变的 route —— 不补这个 export，组件 setup 直接抛
 * `No "useRoute" export is defined on the "vue-router" mock`，三个用例全红。
 */
const routeState = { path: '/dashboard', fullPath: '/dashboard', query: {} as Record<string, string> }
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.push }),
  useRoute: () => routeState,
}))
vi.mock('@/utils/realtime', () => ({
  startRealtime: mocks.start,
  stopRealtime: mocks.stop,
  onRealtime: () => () => {},
  onRealtimeReady: () => () => {},
}))
vi.mock('@/stores/app', () => ({
  useAppStore: () => ({ sidebarCollapsed: false, toggleSidebar: () => {} }),
}))
const authState = vi.hoisted(() => ({
  roles: ['TEACHER'] as string[],
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    get roles() {
      return authState.roles
    },
    displayName: '教师甲',
    hasPermission: () => true,
    logout: mocks.logout,
  }),
}))

import MainLayout from '@/layouts/MainLayout.vue'

beforeEach(() => {
  mocks.start.mockClear()
  mocks.stop.mockClear()
  mocks.logout.mockClear()
  authState.roles = ['TEACHER']
})

function factory() {
  return mount(MainLayout, {
    global: {
      plugins: [ElementPlus],
      stubs: { 'router-link': true, 'router-view': true, NotificationBell: true },
    },
  })
}

describe('Phase 70：顶栏角色标签（表明是什么权限的用户）', () => {
  it('用户名旁渲染角色标签，不是入口按钮', () => {
    const wrapper = factory()
    const userBar = wrapper.find('.layout-user')
    expect(userBar.exists()).toBe(true)
    expect(userBar.text()).toContain('教师')
    // 标签是纯展示：不应是可点击的按钮
    const tagButtons = userBar.findAll('button').filter((b) => b.text().includes('教师'))
    expect(tagButtons).toHaveLength(0)
  })
})

describe('Phase 207：顶栏帮助下载角色手册', () => {
  const cases = [
    ['TEACHER', '/help/tams-teacher-guide.docx', 'TAMS-教师使用说明.docx'],
    ['DEPARTMENT_ADMIN', '/help/tams-department-admin-guide.docx', 'TAMS-教研室管理员使用说明.docx'],
    ['COLLEGE_ADMIN', '/help/tams-college-admin-guide.docx', 'TAMS-学院管理员使用说明.docx'],
    ['SUPER_ADMIN', '/help/tams-super-admin-guide.docx', 'TAMS-超级管理员使用说明.docx'],
  ] as const

  it.each(cases)('%s 下载对应 Word 手册，且位于个人中心前', (role, href, download) => {
    authState.roles = [role]
    const wrapper = factory()
    const help = wrapper.find('.layout-help')
    expect(help.exists()).toBe(true)
    expect(help.text()).toBe('帮助')
    expect(help.attributes('href')).toBe(href)
    expect(help.attributes('download')).toBe(download)
    expect(wrapper.html().indexOf('layout-help')).toBeLessThan(wrapper.html().indexOf('个人中心'))
    wrapper.unmount()
  })

  it.each(cases)('%s 对应的 Word 静态文件已构建', (_role, href) => {
    const file = resolve(process.cwd(), 'public', href.replace(/^\//, ''))
    expect(existsSync(file)).toBe(true)
    expect(statSync(file).size).toBeGreaterThan(30_000)
  })

  it('多角色账号按管理级别取最高角色手册', () => {
    authState.roles = ['TEACHER', 'DEPARTMENT_ADMIN']
    const wrapper = factory()
    expect(wrapper.find('.layout-help').attributes('download')).toBe(
      'TAMS-教研室管理员使用说明.docx',
    )
    wrapper.unmount()
  })
})

describe('Phase 179：菜单文案随角色改写（文案不改矩阵）', () => {
  function menuText(roles: string[]): string {
    authState.roles = roles
    const wrapper = factory()
    const text = wrapper.find('.layout-menu').text()
    wrapper.unmount()
    return text
  }

  it('纯教研管理员：菜单叫「人员」，不再出现「人员与组织」', () => {
    const text = menuText(['DEPARTMENT_ADMIN'])
    expect(text).toContain('人员')
    expect(text).not.toContain('人员与组织')
  })

  it('学院管理员 / 超管：文案保持「人员与组织」', () => {
    expect(menuText(['COLLEGE_ADMIN'])).toContain('人员与组织')
    expect(menuText(['SUPER_ADMIN'])).toContain('人员与组织')
  })

  it('多角色（教研 + 学院）：不降级成「人员」，且只出现一项（去重键没被改写）', () => {
    const text = menuText(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN'])
    expect(text).toContain('人员与组织')
    expect(text.split('人员').length - 1).toBe(1)
  })
})

describe('全站实时连接（页面壳）', () => {
  it('挂载即建立连接、卸载即断开', () => {
    const wrapper = factory()
    expect(mocks.start).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    expect(mocks.stop).toHaveBeenCalledTimes(1)
  })

  it('退出登录后断开连接', async () => {
    const wrapper = factory()
    mocks.stop.mockClear()

    const logoutButton = wrapper.findAll('button').find((b) => b.text().includes('退出'))
    expect(logoutButton).toBeTruthy()
    await logoutButton!.trigger('click')

    await vi.waitFor(() => expect(mocks.logout).toHaveBeenCalled())
    await vi.waitFor(() => expect(mocks.stop).toHaveBeenCalled())
  })
})
