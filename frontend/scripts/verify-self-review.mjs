/**
 * Phase 236 验证：教研室主任的「待我审核」里出现自己提交的档案，学院那边不再有。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-self-review.mjs
 *
 * 只做**读**操作，不点「通过」（那是用户的真实数据）。
 */
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = 'http://localhost:8088'
const PWD = '1234567890'
const OUT = path.resolve(import.meta.dirname, '../../docs/screenshots')
fs.mkdirSync(OUT, { recursive: true })

async function login(page, username, portal) {
  await page.goto(`${BASE}/login/${portal}`, { waitUntil: 'networkidle' })
  await page.getByPlaceholder('用户名').fill(username)
  await page.getByPlaceholder('密码').fill(PWD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 25000 })
  await page.waitForLoadState('networkidle')
}

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const log = []

for (const c of [
  { file: 'phase236-1-director-review-queue.png', user: '030546', portal: 'department', note: '教研室主任（刘跃娟）' },
  { file: 'phase236-2-college-review-queue.png', user: '院系管理员', portal: 'college', note: '学院管理员（李建国）' }
]) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  try {
    await login(page, c.user, c.portal)
    await page.goto(`${BASE}/task-center?tab=review`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(2200)
    const body = await page.locator('.tams-page').innerText().catch(() => page.locator('body').innerText())
    const hasT02 = body.includes('T02') || body.includes('历届负责人')
    const emptyHint = /暂无/.test(body)
    log.push(`${c.note} | 待我审核含 T02=${hasT02} | 空列表提示=${emptyHint}`)
    await page.screenshot({ path: path.join(OUT, c.file), fullPage: false })
  } catch (err) {
    log.push(`FAIL ${c.file} ${String(err).split('\n')[0].slice(0, 140)}`)
  } finally {
    await context.close()
  }
}

await browser.close()
console.log(log.join('\n'))
