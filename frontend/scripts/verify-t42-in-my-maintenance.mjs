/**
 * Phase 238 验证：「我维护的档案」里能看到 T42 教学检查记录（回填前看不到）。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-t42-in-my-maintenance.mjs
 *
 * 只读，不提交任何内容。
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

const context = await browser.newContext({
  viewport: { width: 1440, height: 980 },
  deviceScaleFactor: 2,
  locale: 'zh-CN',
  timezoneId: 'Asia/Shanghai'
})
const page = await context.newPage()
const errors = []
page.on('pageerror', (e) => errors.push(String(e)))

try {
  await login(page, '030546', 'department')
  await page.goto(`${BASE}/task-center?tab=my-maintenance`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2500)

  const cardCount = await page.locator('.maint-card, .my-maint__card, .card').count()
  log.push(`卡片数（首屏）：${cardCount}`)

  // 逐页找 T42
  let found = false
  let pageNo = 1
  for (let i = 0; i < 8; i += 1) {
    const t42 = page.getByText('T42 教学检查记录', { exact: false }).first()
    if (await t42.count()) {
      found = true
      log.push(`第 ${pageNo} 页命中 T42`)
      await t42.scrollIntoViewIfNeeded().catch(() => {})
      break
    }
    const next = page.locator('.el-pagination button.btn-next')
    if (!(await next.count()) || (await next.isDisabled().catch(() => true))) {
      log.push(`第 ${pageNo} 页未命中，已到末页`)
      break
    }
    await next.click()
    pageNo += 1
    await page.waitForTimeout(900)
  }

  log.push(found ? 'T42 可见: 是' : 'T42 可见: 否')

  // 顺带看看同页别的 T 项，判断是整批补进来的还是个例
  const ttitles = await page
    .locator('.maint-card__title, .card__title')
    .allInnerTexts()
    .catch(() => [])
  if (ttitles.length) {
    log.push(`当前页标题：${ttitles.slice(0, 12).join(' | ')}`)
  }

  await page.screenshot({
    path: path.join(OUT, 'phase238-my-maintenance-t42.png'),
    fullPage: false
  })
  log.push('已截图 phase238-my-maintenance-t42.png')

  // 再截一张「当期档案」，两份列表并排对照
  await page.goto(`${BASE}/task-center?tab=current-year`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2200)
  await page.screenshot({
    path: path.join(OUT, 'phase238-current-year-t42.png'),
    fullPage: false
  })
  log.push('已截图 phase238-current-year-t42.png')
} catch (e) {
  log.push(`异常：${e instanceof Error ? e.message : String(e)}`)
  await page.screenshot({ path: path.join(OUT, 'phase238-error.png') }).catch(() => {})
} finally {
  await context.close()
  await browser.close()
}

log.push(errors.length ? `页面报错：${errors.slice(0, 3).join(' || ')}` : '页面无报错')
console.log(log.map((l) => `- ${l}`).join('\n'))
