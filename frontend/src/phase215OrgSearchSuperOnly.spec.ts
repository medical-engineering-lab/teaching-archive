/**
 * 2026-11-18（用户裁决）：「人员与组织」的搜索功能**仅超管可见**。
 *
 * 用户原话：「去掉除超管管理员之外的其他用户的人员与组织中的搜索功能」。
 *
 * ## 背景
 *
 * 「人员与组织」（/org-permission）上有三处搜索入口：
 * ```text
 * ① 顶部统一搜索卡（OrgPermissionView：组织名称 / 编码 → 层级浏览；人员姓名 / 用户名 → 成员列表）
 * ② 组织架构关键字框（OrganizationView：「搜索名称或编码」）
 * ③ 人员列表关键字框（UsersView：「姓名/工号/用户名」+ 查询按钮）
 * ```
 *
 * ## 契约
 *
 * 1. ① 整卡 `v-if="isSuperAdmin"` —— 其余角色连卡都不渲染（不是禁用）；
 * 2. ②③ 由 OrgPermissionView 的 `isSuperAdmin` 统一下发 `:show-search`（判据只在一处，
 *    子视图内不许散写 `authStore.profile.isSuper`）；纯教研分支保持既有 `:show-search="false"`；
 * 3. 两个子视图的 `showSearch` 缺省一律 **false**（fail-closed，忘传也不漏搜索）；
 * 4. 状态筛选（「全部状态」下拉）不是搜索，**不受门控影响**；导出 / 导入 / 新增同理。
 *
 * 本 spec 是**源码契约**（OrganizationView 无挂载测试台，沿本目录既有惯例）。
 * ⚠️ 断言前必须剥注释（否则注释里的说明文字会命中/干扰 needle）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

/** 模板段（剥注释后从 `<template>` 到**根** `</template>`），脚本里的合法判据不参与断言。 */
function templateOf(view: string): string {
  const start = view.indexOf('<template>')
  const end = view.lastIndexOf('</template>')
  expect(start).toBeGreaterThan(-1)
  expect(end).toBeGreaterThan(start)
  return view.slice(start, end)
}

const ORG_PERM = source('./views/OrgPermissionView.vue')
const ORG_VIEW = source('./views/OrganizationView.vue')
const USERS_VIEW = source('./views/UsersView.vue')

/** 顶部统一搜索卡的 el-card 开标签（v-if 与 class 同属这一个标签）。 */
function searchCard(): string {
  const classAt = ORG_PERM.indexOf('class="tams-card search-bar"')
  expect(classAt).toBeGreaterThan(-1)
  const tagStart = ORG_PERM.lastIndexOf('<el-card', classAt)
  const tagEnd = ORG_PERM.indexOf('>', classAt)
  return ORG_PERM.slice(tagStart, tagEnd)
}

/** 组织架构的筛选栏片段（关键字框 + 状态下拉所在的 org-filterbar）。 */
function orgFilterBar(): string {
  const start = ORG_VIEW.indexOf('class="org-filterbar"')
  expect(start).toBeGreaterThan(-1)
  return ORG_VIEW.slice(start, start + 800)
}

describe('§1 顶部统一搜索卡：整卡仅超管渲染', () => {
  it('搜索卡挂 v-if="isSuperAdmin"（其余角色连卡都不渲染）', () => {
    expect(searchCard()).toContain('v-if="isSuperAdmin"')
  })

  it('判据只有 isSuperAdmin 一处，不许散写 isSuper / 角色码', () => {
    // 模板只允许出现 computed `isSuperAdmin`（roles.includes('SUPER_ADMIN') 收在 script 一处），
    // 不许在模板里重新判角色（authStore.profile.isSuper / roles.includes 都算散写）
    const tpl = templateOf(ORG_PERM)
    expect(searchCard()).toContain('v-if="isSuperAdmin"')
    expect(tpl).not.toContain('authStore.profile.isSuper')
    expect(tpl).not.toContain('roles.includes')
  })
})

describe('§2 子视图 show-search：由 isSuperAdmin 统一下发', () => {
  it('完整形态的 4 个子视图实例全部 :show-search="isSuperAdmin"', () => {
    expect(countOf(ORG_PERM, ':show-search="isSuperAdmin"')).toBe(4)
  })

  it('纯教研分支保持 :show-search="false"（既有瘦身不受影响）', () => {
    expect(countOf(ORG_PERM, ':show-search="false"')).toBe(1)
  })
})

describe('§3 两个子视图：showSearch 缺省 false（fail-closed）', () => {
  it('OrganizationView 的 withDefaults 把 showSearch 缺省为 false', () => {
    expect(ORG_VIEW).toContain('showSearch: false')
    expect(ORG_VIEW).not.toContain('showSearch: true')
  })

  it('UsersView 的 withDefaults 把 showSearch 缺省为 false', () => {
    expect(USERS_VIEW).toContain('showSearch: false')
    expect(USERS_VIEW).not.toContain('showSearch: true')
  })

  it('OrganizationView 关键字框随 showSearch 收放（v-if="showSearch"）', () => {
    const bar = orgFilterBar()
    expect(bar).toContain('v-if="showSearch"')
    expect(bar).toContain('placeholder="搜索名称或编码"')
  })

  it('UsersView 关键字框与「查询」按钮都随 showSearch 收放', () => {
    expect(countOf(USERS_VIEW, 'v-if="showSearch"')).toBe(2)
    expect(USERS_VIEW).toContain('placeholder="姓名/工号/用户名"')
    expect(USERS_VIEW).toContain('@click="load">查询</el-button>')
  })
})

describe('§4 不是搜索的入口不受门控影响', () => {
  it('「全部状态」下拉没有 showSearch 门控（状态筛选 ≠ 搜索）', () => {
    const bar = orgFilterBar()
    expect(bar).toContain('placeholder="全部状态"')
    // 状态下拉自己那行不带 v-if="showSearch"
    const statusLine = bar
      .split('\n')
      .find((line) => line.includes('placeholder="全部状态"'))
    expect(statusLine).toBeTruthy()
    expect(statusLine).not.toContain('v-if="showSearch"')
  })

  it('UsersView 导出 / 导入 / 新增不受 showSearch 影响（权限码门控）', () => {
    expect(USERS_VIEW).toContain('@click="onExport">导出</el-button>')
    expect(USERS_VIEW).toContain('>新增人员</el-button>')
  })
})
