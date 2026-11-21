/**
 * 批量截取 TAMS 关键页面，输出到 docs/screenshots/。
 *
 * 前置：
 *   1. 服务已启动（bash scripts/start_services.sh），http://localhost:8088 可访问
 *   2. 演示数据已灌入（bash scripts/refresh_demo.sh）
 *   3. 本机有 Chrome，且当前目录装过 playwright-core：
 *        npm i playwright-core
 *
 * 用法：
 *   node scripts/screenshot_pages.mjs            # 全部重截
 *   node scripts/screenshot_pages.mjs archives   # 只截文件名含 archives 的页面
 *
 * 说明：
 *   - 登录页是两步式（先选角色入口）：/login/super、/login/college、/login/department、/login/teacher
 *   - 用独立 context 隔离各角色会话，避免串号
 *   - 设备像素比 2，出图适合放进文档与 PPT
 */

import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const CHROME =
  process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
const BASE = process.env.TAMS_BASE || 'http://localhost:8088'
const OUT = path.resolve('docs/screenshots')
const PWD = process.env.TAMS_DEMO_PWD || '1234567890'
const FILTER = process.argv[2] || ''

// archive_id 取自演示库；换数据后按需调整，或改成先查接口再取第一条
const SHOTS = [
  { file: '01-login-portals.png', url: '/login', note: '登录入口' },
  { file: '02-login-form.png', url: '/login/super', note: '超管登录表单' },
  { file: '03-statistics-admin.png', role: 'GM', portal: 'super', url: '/statistics', note: '统计分析' },
  { file: '04-archives-admin.png', role: 'GM', portal: 'super', url: '/archives', note: '档案中心' },
  { file: '05-task-center.png', role: 'GM', portal: 'super', url: '/task-center', note: '任务中心' },
  { file: '06-org-permission.png', role: 'GM', portal: 'super', url: '/org-permission', note: '组织与人员' },
  { file: '07-review-grants.png', role: 'GM', portal: 'super', url: '/config-center?tab=grants', note: '审核授权' },
  { file: '08-logs.png', role: 'GM', portal: 'super', url: '/logs', note: '日志审计' },
  { file: '15-system-configs.png', role: 'GM', portal: 'super', url: '/system/configs', note: '系统参数' },
  { file: '17-config-years.png', role: 'GM', portal: 'super', url: '/config-center?tab=years', note: '学年与周期' },
  { file: '12-archive-detail.png', role: 'GM', portal: 'super', url: '/archives?archive_id=372', note: '档案详情' },
  { file: '09-dashboard-teacher.png', role: 'wangxm', portal: 'teacher', url: '/dashboard', note: '教师工作台' },
  { file: '10-archives-teacher.png', role: 'wangxm', portal: 'teacher', url: '/archives', note: '教师档案' },
  { file: '16-login-teacher.png', url: '/login/teacher', note: '教师登录' },
  { file: '11-archives-college.png', role: '院系管理员', portal: 'college', url: '/archives', note: '学院视角' },
  { file: '14-notifications.png', role: 'GM', portal: 'super', url: '/notifications', note: '通知中心' }
]

const HIDE_CSS = `
  .el-message, .el-notification, .el-overlay-message-box { display: none !important; }
  * { animation: none !important; transition: none !important; }
`

async function login(page, username, portal) {
  await page.goto(`${BASE}/login/${portal}`, { waitUntil: 'networkidle' })
  await page.getByPlaceholder('用户名').fill(username)
  await page.getByPlaceholder('密码').fill(PWD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 25000 })
  await page.waitForLoadState('networkidle')
}

fs.mkdirSync(OUT, { recursive: true })
const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const log = []

for (const shot of SHOTS) {
  if (FILTER && !shot.file.includes(FILTER)) continue
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  try {
    if (shot.role) {
      await login(page, shot.role, shot.portal)
      if (shot.url) await page.goto(`${BASE}${shot.url}`, { waitUntil: 'networkidle' })
    } else {
      await page.goto(`${BASE}${shot.url}`, { waitUntil: 'networkidle' })
    }
    await page.addStyleTag({ content: HIDE_CSS })
    await page.waitForTimeout(1600)
    const target = path.join(OUT, shot.file)
    await page.screenshot({ path: target, fullPage: false })
    log.push(`OK   ${shot.file}  ${Math.round(fs.statSync(target).size / 1024)}KB  ${shot.note}`)
  } catch (err) {
    log.push(`FAIL ${shot.file}  ${String(err).split('\n')[0].slice(0, 120)}`)
  } finally {
    await context.close()
  }
}

await browser.close()
console.log(log.join('\n'))
