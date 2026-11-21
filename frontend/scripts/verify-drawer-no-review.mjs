/**
 * Phase 237 验证：教研室主任的档案弹出页**没有「审核」按钮**，审核只在「待我审核」里做。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-drawer-no-review.mjs
 *
 * 只读验证，不点「通过」。
 */
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = 'http://localhost:8088'
const PWD = '1234567890'
const OUT = path.resolve(import.meta.dirname, '../../docs/screenshots')
const ARCHIVE_ID = 1026 // M-C-JX-R-JX-RJ-57-202700-030546 · T57 学生处分记录（审核中）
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

// 1) 教研室主任打开自己的「审核中」档案详情
{
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  try {
    await login(page, '030546', 'department')
    await page.goto(`${BASE}/archives?archive_id=${ARCHIVE_ID}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(2000)
    const dialog = page.locator('.el-dialog').filter({ hasText: 'T57' }).first()
    await dialog.waitFor({ state: 'visible', timeout: 15000 })
    const text = await dialog.innerText()
    const headButtons = await dialog.locator('.head-actions button').allInnerTexts()
    log.push(`抽屉状态标签=${/审核中/.test(text)}`)
    log.push(`右上角按钮=${JSON.stringify(headButtons.map((s) => s.replace(/\s+/g, '')))}`)
    log.push(`含「审核」按钮=${headButtons.some((s) => s.replace(/\s+/g, '') === '审核')}`)
    log.push(`含「查看审核进度」=${headButtons.some((s) => s.includes('查看审核进度'))}`)
    await page.screenshot({ path: path.join(OUT, 'phase237-1-drawer-no-review.png'), fullPage: false })
  } catch (err) {
    log.push(`FAIL 抽屉 ${String(err).split('\n')[0].slice(0, 140)}`)
  } finally {
    await context.close()
  }
}

// 2) 「待我审核」里的行内「审核」按钮必须还在
{
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  try {
    await login(page, '030546', 'department')
    await page.goto(`${BASE}/task-center?tab=review`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(2200)
    const reviewBtns = await page.getByRole('button', { name: '审核', exact: true }).count()
    log.push(`待我审核页「审核」按钮数=${reviewBtns}`)
    await page.screenshot({ path: path.join(OUT, 'phase237-2-review-queue-keeps-button.png'), fullPage: false })
  } catch (err) {
    log.push(`FAIL 待我审核 ${String(err).split('\n')[0].slice(0, 140)}`)
  } finally {
    await context.close()
  }
}

await browser.close()
console.log(log.join('\n'))
