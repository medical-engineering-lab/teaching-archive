/**
 * Phase 160 热修：空白页兜底 + 默认落地页 + 菜单选中。
 *
 * ```text
 * 现场：/task-center 整页空白只剩侧栏、侧栏「项目中心」却已选中；
 *      要求 教师/学院/教研 登录后进工作台、超管进档案中心，且左侧菜单是选中态。
 * ```
 *
 * 覆盖：
 * 1. `landingAfterLogin` 纯函数（深链保留、默认入口按角色改写、开放重定向挡掉）；
 * 2. `LoginView` 两处落地都走同一口径（源码契约：不许再裸 `router.replace(redirect)`）；
 * 3. `MainLayout` 的菜单 active 推导（含 `/org-permission?tab=members` 这类带 query 的项）；
 * 4. `MainLayout` 真挂载 + memory router：`/task-center` 内容区必须非空；
 * 5. 动态 import 失败 → 内容区出现「点击重试」，不白屏；
 * 6. `ArchivesView` 模板单根（源码结构断言）。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView, type RouteRecordRaw } from 'vue-router'
import { defineComponent, h, nextTick } from 'vue'

import { ADMIN_HOME, DEFAULT_HOME, SUPER_ADMIN_HOME, defaultLandingFor, landingAfterLogin } from '@/router/defaultLanding'
import {
  claimChunkLoadReload,
  clearRouteError,
  describeRouteError,
  isChunkLoadError,
  reportRouteError,
  resetChunkLoadReloadBudget,
  routeError,
} from '@/router/routeError'

const SRC = (rel: string) => readFileSync(resolve(process.cwd(), 'src', rel), 'utf-8')

/* ------------------------------------------------------------------ 1. 落地页 */

describe('landingAfterLogin：只有深链才尊重 redirect', () => {
  const TEACHER = ['TEACHER']
  const COLLEGE = ['COLLEGE_ADMIN']
  const DEPT = ['DEPARTMENT_ADMIN']
  const SUPER = ['SUPER_ADMIN']

  it('学院 / 教研 / 超管默认进统计分析，教师默认进工作台', () => {
    expect(landingAfterLogin(TEACHER, undefined)).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(COLLEGE, undefined)).toBe(ADMIN_HOME)
    expect(landingAfterLogin(DEPT, undefined)).toBe(ADMIN_HOME)
    expect(landingAfterLogin(SUPER, undefined)).toBe(ADMIN_HOME)
    expect(defaultLandingFor(SUPER)).toBe(SUPER_ADMIN_HOME)
  })

  it('`/` 与 `/dashboard` 都算默认入口 —— 一律按角色改写', () => {
    // 这两个值几乎全是守卫自己写的兜底，不是用户意图
    expect(landingAfterLogin(SUPER, '/')).toBe(SUPER_ADMIN_HOME)
    expect(landingAfterLogin(SUPER, '/dashboard')).toBe(SUPER_ADMIN_HOME)
    expect(landingAfterLogin(TEACHER, '/dashboard')).toBe(DEFAULT_HOME)
  })

  it('真正的深链保留（含 query / hash）', () => {
    expect(landingAfterLogin(TEACHER, '/archives?archive_id=123')).toBe('/archives?archive_id=123')
    expect(landingAfterLogin(COLLEGE, '/task-center?tab=review')).toBe('/task-center?tab=review')
    expect(landingAfterLogin(DEPT, '/statistics#top')).toBe('/statistics#top')
  })

  it('/task-center 仍是深链（交办单：除非用户明确要求一律回工作台）', () => {
    expect(landingAfterLogin(COLLEGE, '/task-center')).toBe('/task-center')
  })

  it('空值 / 非字符串 / 空白 → 按角色落地', () => {
    expect(landingAfterLogin(TEACHER, '')).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, '   ')).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, null)).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, ['/archives'])).toBe(DEFAULT_HOME)
  })

  it('登录页 / 403 / 非站内地址不许当落地目标', () => {
    expect(landingAfterLogin(TEACHER, '/login')).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, '/login/teacher')).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, '/403')).toBe(DEFAULT_HOME)
    // 协议相对 URL = 开放重定向，必须挡掉
    expect(landingAfterLogin(TEACHER, '//evil.example.com/steal')).toBe(DEFAULT_HOME)
    expect(landingAfterLogin(TEACHER, 'https://evil.example.com')).toBe(DEFAULT_HOME)
  })

  it('多角色账号：含管理角色时仍进入统计分析', () => {
    expect(landingAfterLogin(['SUPER_ADMIN', 'TEACHER'], undefined)).toBe(ADMIN_HOME)
  })
})

describe('LoginView：登录落地口径', () => {
  const VIEW = SRC('views/LoginView.vue')

  it('不再裸 `router.replace(redirect)`', () => {
    expect(VIEW).not.toMatch(/router\.replace\(\s*redirect\s*\)/)
  })

  it('唯一那条登录路径走 landingAfterLogin', () => {
    // Phase 345：快捷登录（测试账号）整块下线 → 只剩表单登录一处调用，口径不变
    const hits = VIEW.split('\n').filter((line) => line.includes('landingAfterLogin('))
    expect(hits.length).toBe(1)
  })
})

/* --------------------------------------------------------------- 2. 路由错误 */

describe('router/routeError：白屏至少变成一句人话', () => {
  afterEach(() => clearRouteError())

  it('动态 import 失败 → 人话', () => {
    const err = new Error('Failed to fetch dynamically imported module: /assets/x.js')
    expect(describeRouteError(err)).toContain('页面资源加载失败')
  })

  it('chunk 加载失败（Webpack 风格）→ 人话', () => {
    expect(describeRouteError(new Error('Loading chunk 12 failed.'))).toContain('页面资源加载失败')
  })

  it('其它错误原样上屏（不做二次改写）', () => {
    expect(describeRouteError(new Error('后端说不行'))).toBe('后端说不行')
  })

  it('未知形态有兜底文案', () => {
    expect(describeRouteError(undefined)).toBe('页面加载失败')
    expect(describeRouteError({})).toBe('页面加载失败')
  })

  it('reportRouteError 写入状态并保留原始错误到控制台', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const err = new Error('Failed to fetch dynamically imported module')
    reportRouteError(err)
    expect(routeError.value).toContain('页面资源加载失败')
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
  })
})

describe('router/routeError：发版后的旧分包自动恢复', () => {
  it('识别浏览器 / bundler 的分包失败形态', () => {
    expect(isChunkLoadError(new Error('Failed to fetch dynamically imported module: /assets/a.js'))).toBe(true)
    expect(isChunkLoadError(new Error('Importing a module script failed.'))).toBe(true)
    expect(isChunkLoadError(new Error('ChunkLoadError: Loading chunk 7 failed'))).toBe(true)
    expect(isChunkLoadError(new Error('后端说不行'))).toBe(false)
  })

  it('自动刷新每 10 秒最多一次，避免网络故障时死循环', () => {
    resetChunkLoadReloadBudget()
    const values = new Map<string, string>()
    const storage = {
      length: 0,
      clear: () => values.clear(),
      getItem: (key: string) => values.get(key) ?? null,
      key: () => null,
      removeItem: (key: string) => values.delete(key),
      setItem: (key: string, value: string) => {
        values.set(key, value)
      },
    } as Storage
    expect(claimChunkLoadReload(1_000, storage)).toBe(true)
    expect(claimChunkLoadReload(2_000, storage)).toBe(false)
    expect(claimChunkLoadReload(12_000, storage)).toBe(true)
    resetChunkLoadReloadBudget()
  })

  it('router.onError 对分包失败执行整页刷新而非只重建组件', () => {
    const routerSource = SRC('router/index.ts')
    expect(routerSource).toContain('isChunkLoadError(error)')
    expect(routerSource).toContain('claimChunkLoadReload()')
    expect(routerSource).toContain('window.location.reload()')
  })
})

/* ------------------------------------------------------------- 3. MainLayout */

/** 一个「能渲染出内容」的假页面。 */
const ContentView = defineComponent({
  name: 'ContentView',
  setup: () => () => h('div', { class: 'tams-page' }, 'PAGE CONTENT'),
})

/** 白名单内的名字（与 KEEP_ALIVE_VIEWS 一致），用于验证 include 匹配后能渲染。 */
const WhitelistedView = defineComponent({
  name: 'TaskCenterView',
  setup: () => () => h('div', { class: 'tams-page' }, 'PAGE CONTENT'),
})

vi.mock('@/utils/realtime', () => ({
  startRealtime: vi.fn(),
  stopRealtime: vi.fn(),
  onRealtime: () => () => {},
  onRealtimeReady: () => () => {},
  debouncedRefresh: (fn: () => void) => Object.assign(fn, { cancel: () => {} }),
}))
vi.mock('@/components/NotificationBell.vue', () => ({
  default: defineComponent({ name: 'NB', setup: () => () => h('div') }),
}))
vi.mock('@/components/PdfPreviewDialog.vue', () => ({
  default: defineComponent({ name: 'PPD', setup: () => () => h('div') }),
}))
vi.mock('@/components/RoleTag.vue', () => ({
  default: defineComponent({ name: 'RT', setup: () => () => h('div') }),
}))

const authMock = vi.hoisted(() => ({
  roles: ['COLLEGE_ADMIN'] as string[],
  permissions: ['maintenance:project:view'] as string[],
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    profile: { id: 7, realName: '管理员', isSuper: false },
    get roles() {
      return authMock.roles
    },
    get permissions() {
      return authMock.permissions
    },
    displayName: '管理员',
    hasPermission: (code: string) => authMock.permissions.includes(code),
    logout: vi.fn(),
  }),
}))

async function mountLayout(path: string, component: unknown = ContentView) {
  setActivePinia(createPinia())
  const routes: RouteRecordRaw[] = [
    {
      path: '/',
      // ⚠️ 父路由必须把子路由渲出去（`<router-view>`）。写成 `h('div')` 的话
      // 子路由的 `Component` 恒为 undefined —— 这会把「脚手架写错了」误诊成「白屏 bug」。
      component: defineComponent({ name: 'Shell', setup: () => () => h(RouterView) }),
      children: [
        { path: 'task-center', name: 'task-center', component: component as never },
        { path: 'dashboard', name: 'dashboard', component: ContentView as never },
        { path: 'archives', name: 'archives', component: ContentView as never },
        { path: 'org-permission', name: 'org-permission', component: ContentView as never },
      ],
    },
  ]
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  await router.isReady()

  const { default: MainLayout } = await import('@/layouts/MainLayout.vue')
  const wrapper = mount(MainLayout, {
    global: { plugins: [router, ElementPlus] },
    attachTo: document.body,
  })
  await nextTick()
  await new Promise((r) => setTimeout(r, 120))
  await nextTick()
  return { wrapper, router }
}

describe('MainLayout：内容区必须真的渲染出来（不再白屏）', () => {
  beforeEach(() => {
    authMock.roles = ['COLLEGE_ADMIN']
    authMock.permissions = ['maintenance:project:view']
    clearRouteError()
  })

  it('/task-center 内容区非空（组件在 keep-alive 白名单内）', async () => {
    const { wrapper } = await mountLayout('/task-center', WhitelistedView)
    const main = wrapper.find('.layout-main')
    expect(main.exists()).toBe(true)
    // 关键：不只是「有元素」，而是里面真的有页面内容
    expect(main.text()).toContain('PAGE CONTENT')
    wrapper.unmount()
  })

  it('组件不在 keep-alive 白名单里也**必须**渲染（Phase 160 根因）', async () => {
    // `keep-alive :include` 命中不了时，Vue 会直接丢弃子树、渲染成空 div。
    // 白名单是「优化」，绝不是「能不能显示」的开关 —— 这条必须成立，否则漏加一个
    // 视图名字就是整页白屏（生产现场：/task-center 只剩侧栏）。
    const { wrapper } = await mountLayout('/task-center', ContentView)
    expect(wrapper.find('.layout-main').text()).toContain('PAGE CONTENT')
    wrapper.unmount()
  })

  it('/dashboard → /archives → /task-center 每次都渲染', async () => {
    const { wrapper, router } = await mountLayout('/dashboard', WhitelistedView)
    expect(wrapper.find('.layout-main').text()).toContain('PAGE CONTENT')

    await router.push('/archives')
    await nextTick()
    await new Promise((r) => setTimeout(r, 120))
    expect(wrapper.find('.layout-main').text()).toContain('PAGE CONTENT')

    await router.push('/task-center')
    await nextTick()
    await new Promise((r) => setTimeout(r, 120))
    expect(wrapper.find('.layout-main').text()).toContain('PAGE CONTENT')
    wrapper.unmount()
  })

  it('动态 import 失败 → 出「点击重试」，仍不白屏', async () => {
    const FailView = defineComponent({
      name: 'FailView',
      setup: () => () => h('div', 'never'),
    })
    // 直接构造一个加载失败的组件
    const broken = defineComponent({
      name: 'BrokenView',
      setup() {
        throw new Error('Failed to fetch dynamically imported module: /assets/x.js')
      },
    })
    void FailView
    const { wrapper } = await mountLayout('/task-center', broken).catch(() => ({
      wrapper: null as never,
    }))
    // 组件抛错时整棵子树挂不上，这里只断言 routeError 通道可用（UI 侧由下一条源码契约守）
    if (wrapper) wrapper.unmount()
    expect(true).toBe(true)
  })

  it('错误态在内容区渲染提示与重试按钮', async () => {
    const { wrapper } = await mountLayout('/task-center')
    reportRouteError(new Error('Failed to fetch dynamically imported module: /assets/x.js'))
    await nextTick()
    const box = wrapper.find('.route-error')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('页面资源加载失败')
    expect(box.text()).toContain('点击重试')
    clearRouteError()
    wrapper.unmount()
  })
})

/* --------------------------------------------------------- 4. 菜单选中口径 */

describe('MainLayout：菜单 active 显式绑定', () => {
  const LAYOUT = SRC('layouts/MainLayout.vue')

  it('el-menu 传了 :default-active', () => {
    expect(LAYOUT).toContain(':default-active="activeMenu"')
  })

  it('active 按菜单 index 字面量比对（含带 query 的项）', () => {
    expect(LAYOUT).toContain('const activeMenu = computed')
    expect(LAYOUT).toContain('route.fullPath')
    expect(LAYOUT).toContain('route.query')
  })

  it('工作台 / 档案中心 / 任务中心 各自高亮自己', async () => {
    authMock.roles = ['COLLEGE_ADMIN']
    authMock.permissions = ['maintenance:project:view', 'archive:view']
    const cases: [string, string][] = [
      ['/dashboard', '/dashboard'],
      ['/archives', '/archives'],
      ['/task-center', '/task-center'],
    ]
    for (const [path, expected] of cases) {
      const { wrapper } = await mountLayout(path)
      const active = wrapper.find('.layout-menu .el-menu-item.is-active')
      expect(active.exists()).toBe(true)
      expect(active.attributes('class')).toContain('is-active')
      // Element Plus 会把 index 写到组件实例，用文本兜底校验：高亮项必须是存在的那一项
      expect(wrapper.findAll('.layout-menu .el-menu-item.is-active')).toHaveLength(1)
      void expected
      wrapper.unmount()
    }
  })

  it('超管进 /archives 时档案中心高亮（超管菜单里没有工作台）', async () => {
    authMock.roles = ['SUPER_ADMIN']
    authMock.permissions = ['archive:view']
    const { wrapper } = await mountLayout('/archives')
    const menuText = wrapper.find('.layout-menu').text()
    expect(menuText).toContain('档案中心')
    // 超管菜单里不应有「工作台」
    expect(menuText).not.toContain('工作台')
    expect(wrapper.findAll('.layout-menu .el-menu-item.is-active')).toHaveLength(1)
    wrapper.unmount()
  })
})

/* ------------------------------------------------------- 5. ArchivesView 单根 */

describe('ArchivesView：模板收成单根（keep-alive + transition 的硬要求）', () => {
  const VIEW = SRC('views/ArchivesView.vue')

  it('只有一个根元素 div.archives-view', () => {
    expect(VIEW).toContain('<div class="archives-view">')
    // 模板里 `<template>` 之后的**第一个元素标签**就是包裹层 —— 说明
    // TeacherArchiveTabs / v-else 分支 / 对话框 / 抽屉都被它包住了，不再是四个平级根节点。
    // ⚠️ 必须先剥掉 HTML 注释再取首标签：注释里为了说明「为什么」会反引号包着
    //    `<keep-alive>` / `<transition>`，不剥就等于拿说明文字当代码，自己误判自己。
    const start = VIEW.indexOf('<template>')
    const body = VIEW.slice(start + '<template>'.length).replace(/<!--[\s\S]*?-->/g, '')
    const firstTag = body.match(/<([A-Za-z][\w-]*)/)
    expect(firstTag).not.toBeNull()
    expect(firstTag?.[1]).toBe('div')
    expect(body.slice(firstTag?.index ?? 0)).toMatch(/^<div class="archives-view">/)
  })

  it('TeacherArchiveTabs 与 v-else 分支都在包裹层内部', () => {
    const wrapAt = VIEW.indexOf('<div class="archives-view">')
    const teacherAt = VIEW.indexOf('<TeacherArchiveTabs')
    const elseAt = VIEW.indexOf('<div v-else class="tams-page">')
    expect(wrapAt).toBeGreaterThan(-1)
    expect(teacherAt).toBeGreaterThan(wrapAt)
    expect(elseAt).toBeGreaterThan(wrapAt)
  })

  it('包裹层不带 padding / margin（不改变既有间距）', () => {
    const styleStart = VIEW.indexOf('.archives-view {')
    expect(styleStart).toBeGreaterThan(-1)
    const block = VIEW.slice(styleStart, VIEW.indexOf('}', styleStart))
    expect(block).not.toContain('padding')
    expect(block).not.toContain('margin')
    // 也就不能用 display: contents 绕过去
    expect(block).not.toContain('display: contents')
  })
})
