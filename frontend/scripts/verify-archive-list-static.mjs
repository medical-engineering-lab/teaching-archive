/**
 * Phase 235 验证：档案中心列表整行不可点开。
 *
 * 用法（必须从 `frontend/` 跑，`playwright-core` 装在这里）：
 *   cd frontend && node scripts/verify-archive-list-static.mjs
 *
 * 判定：点标题 / 点卡片空白区 → **不弹详情**；`.archive-row` 的 computed cursor 不是 pointer；
 *       缺省无 `role=button`、无 `tabindex`；右侧「分配」按钮与左侧复选框仍可点。
 */
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = 'http://localhost:8088'
const PWD = '1234567890'
const OUT = path.resolve(import.meta.dirname, '../../docs/screenshots')
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 2,
  locale: 'zh-CN',
  timezoneId: 'Asia/Shanghai'
})
const page = await context.newPage()
const log = []

try {
  // 教研室主任（白雪峰），档案中心就是截图里那一页
  await page.goto(`${BASE}/login/department`, { waitUntil: 'networkidle' })
  await page.getByPlaceholder('用户名').fill('030740')
  await page.getByPlaceholder('密码').fill(PWD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 25000 })
  await page.goto(`${BASE}/archives`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2000)

  const row = page.locator('.archive-row').first()
  await row.waitFor({ state: 'visible', timeout: 15000 })

  const cursor = await row.evaluate((el) => getComputedStyle(el).cursor)
  const role = await row.getAttribute('role')
  const tabindex = await row.getAttribute('tabindex')
  const hasClickableClass = (await row.getAttribute('class'))?.includes('is-clickable') ?? false
  log.push(`卡片 cursor=${cursor} role=${role} tabindex=${tabindex} is-clickable=${hasClickableClass}`)

  // 点标题
  await page.locator('.archive-row__name').first().click()
  await page.waitForTimeout(900)
  const afterTitle = await page.locator('.el-dialog').count()
  log.push(`点标题后弹窗数=${afterTitle}`)

  // 点卡片右侧空白区（靠 meta 行中间）
  await page.locator('.archive-row__meta').first().click({ position: { x: 120, y: 6 } })
  await page.waitForTimeout(900)
  const afterBlank = await page.locator('.el-dialog').count()
  log.push(`点空白区后弹窗数=${afterBlank}`)

  await page.screenshot({ path: path.join(OUT, 'phase235-1-archive-list-static.png'), fullPage: false })

  // 复选框仍可用
  await page.locator('.archive-row .el-checkbox__inner').first().click({ force: true })
  await page.waitForTimeout(500)
  const summary = await page.locator('.list-summary').first().innerText()
  log.push(`勾选后列表摘要=${summary}`)
  await page.screenshot({ path: path.join(OUT, 'phase235-2-checkbox-ok.png'), fullPage: false })

  // 教师端不受影响：教师点自己的卡片仍进详情
  await page.goto(`${BASE}/login/teacher`, { waitUntil: 'networkidle' })
  await page.getByPlaceholder('用户名').fill('079056')
  await page.getByPlaceholder('密码').fill(PWD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 25000 })
  await page.goto(`${BASE}/archives`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2000)
  const teacherRow = page.locator('.archive-row.is-clickable').first()
  const teacherClickable = await teacherRow.count()
  log.push(`教师端可点卡片数=${teacherClickable}`)
} catch (err) {
  log.push(`FAIL ${String(err).split('\n')[0].slice(0, 160)}`)
} finally {
  await context.close()
  await browser.close()
}

console.log(log.join('\n'))
