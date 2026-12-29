/**
 * Phase 345（2026-12-07 用户口径，截图：登录入口页）：
 *
 * > 这个测试页面去掉
 *
 * ```text
 * 截图里那块灰色「测试账号（联调专用）▾」+ 13 个一键登录按钮 + 「密码统一 1234567890」提示，
 * 是联调期为了跳过多角色登录准备的（Phase 2026-10-01 起）。正式交付后它是**安全隐患**：
 * 一屏列出超管/院系/教研室/教师真实姓名与工号，还直接把统一口令写在页面上。
 *
 * 处置：整块删掉 —— 模板、`QUICK_ACCOUNTS` 花名册、`onQuickLogin()`、`.quick-login*` 样式一并清掉，
 * 不留 `QUICK_LOGIN_ENABLED` 开关（留着开关等于留了一条随时能被改回来的后门）。
 * 登录入口页只剩四个角色卡片 → 各自进 `/login/{super|college|department|teacher}`。
 * ```
 *
 * ⚠️ 以后要给演示环境恢复快捷登录，请**另建一个只在开发构建里出现的组件**，
 * 别把真实姓名 + 统一口令写回这个页面。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

const VIEW = source('./views/LoginView.vue')

describe('Phase 345：登录页去掉测试账号快捷登录', () => {
  it('页面上不再出现「测试账号」区块与统一口令提示', () => {
    expect(VIEW).not.toContain('测试账号')
    expect(VIEW).not.toContain('联调专用')
    expect(VIEW).not.toContain('密码统一')
    expect(VIEW).not.toContain('quick-login')
  })

  it('连同开关与花名册一起删干净（不留 QUICK_LOGIN_ENABLED 后门）', () => {
    expect(VIEW).not.toContain('QUICK_LOGIN_ENABLED')
    expect(VIEW).not.toContain('QUICK_ACCOUNTS')
    expect(VIEW).not.toContain('QUICK_PASSWORD')
    expect(VIEW).not.toContain('onQuickLogin')
    // 真实姓名/工号不该再硬编码在这个文件里
    expect(VIEW).not.toContain('TEST001')
    expect(VIEW).not.toContain('079059')
  })

  it('角色入口与正式登录表单原样保留', () => {
    // Phase 346：新增第 5 个入口 /login/inspector（档案检查）——
    // 没有它，ARCHIVE_INSPECTOR 账号在「选择登录入口」页无路可走。
    for (const path of [
      '/login/super',
      '/login/college',
      '/login/department',
      '/login/teacher',
      '/login/inspector',
    ]) {
      expect(VIEW).toContain(`path: '${path}'`)
    }
    expect(VIEW).toContain('选择登录入口')
    expect(VIEW).toContain('@click="onSubmit"')
  })
})
