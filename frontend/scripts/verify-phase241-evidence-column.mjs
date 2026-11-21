/**
 * Phase 241 实景验证：重复表出现「佐证内容」列 + 行内「上传 PDF」。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-phase241-evidence-column.mjs
 *   cd frontend && node scripts/verify-phase241-evidence-column.mjs 356 004008
 *
 * 只读：只点「新增一行」把空行的上传按钮显出来，**不选文件、不保存**。
 */
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = 'http://localhost:8088'
const PWD = '1234567890'
const OUT = path.resolve(import.meta.dirname, '../../docs/screenshots')
fs.mkdirSync(OUT, { recursive: true })
const INSTANCE_ID = Number(process.argv[2] ?? 356)
const USER = process.argv[3] ?? '004008'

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
const errors = []
const ctx = await browser.newContext({
  viewport: { width: 1440, height: 980 },
  deviceScaleFactor: 2,
  locale: 'zh-CN',
  timezoneId: 'Asia/Shanghai',
})
const page = await ctx.newPage()
page.on('pageerror', (e) => errors.push(String(e)))

try {
  await login(page, USER, 'teacher')
  await page.goto(`${BASE}/forms/instances/${INSTANCE_ID}`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1800)

  const body = await page.locator('body').innerText()
  log.push(`页面含「佐证内容」列：${body.includes('佐证内容')}`)
  log.push(`页面含「上传 PDF」按钮：${body.includes('上传 PDF')}`)

  // 空草稿没有数据行 → 点一次「新增一行」，让上传入口显出来（不保存）
  if (!body.includes('上传 PDF')) {
    const addRow = page.getByRole('button', { name: '新增一行' })
    if (await addRow.count()) {
      await addRow.first().click()
      await page.waitForTimeout(500)
      log.push('已点「新增一行」（未保存）')
    }
  }
  const after = await page.locator('body').innerText()
  const uploadButtons = await page.getByRole('button', { name: '上传 PDF' }).count()
  log.push(`新增行后「上传 PDF」按钮数：${uploadButtons}`)

  const headers = await page.locator('.el-table__header th').allInnerTexts()
  log.push(`表头：${headers.filter(Boolean).join(' | ')}`)

  await page.screenshot({ path: path.join(OUT, 'phase241-evidence-column.png'), fullPage: true })
  log.push('截图：docs/screenshots/phase241-evidence-column.png')

  const pass =
    after.includes('佐证内容') && uploadButtons >= 1 && errors.length === 0
  console.log(log.join('\n'))
  if (errors.length) console.log('页面错误：', errors)
  console.log(pass ? '\nPASS' : '\nFAIL')
  process.exitCode = pass ? 0 : 1
} finally {
  await browser.close()
}
