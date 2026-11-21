/**
 * Phase 240 实景验证：材料清单头部**不再有「+ 新增材料」**，文件上传只剩行内「上传文件」。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-phase240-no-add-material.mjs
 *   cd frontend && node scripts/verify-phase240-no-add-material.mjs 1018
 *
 * 只读：不点上传、不建材料、不提交。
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
/** 默认 T42（archive 1018）—— Phase 238 那条线，一定有一条文件材料。 */
const ARCHIVE_ID = Number(process.argv[2] ?? 1018)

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
  timezoneId: 'Asia/Shanghai'
})
const page = await ctx.newPage()
page.on('pageerror', (e) => errors.push(String(e)))

/** Phase 235 起档案中心列表不可点开 → 走深链 `?archive_id=&tab=content` 直落材料清单。 */
async function openMaterials(archiveId) {
  await page.goto(`${BASE}/archives?archive_id=${archiveId}&tab=content`, {
    waitUntil: 'networkidle'
  })
  await page.waitForTimeout(3000)
  return (await page.locator('.el-drawer').count()) > 0
}

try {
  await login(page, '030546', 'department')
  const opened = await openMaterials(ARCHIVE_ID)
  log.push(`档案 ${ARCHIVE_ID} 详情抽屉打开：${opened}`)

  const drawer = page.locator('.el-drawer').first()
  const drawerText = (await drawer.count()) ? await drawer.innerText() : ''
  log.push(`抽屉里出现「新增材料」：${drawerText.includes('新增材料')}`)
  log.push(`抽屉里出现「上传文件建材料」：${drawerText.includes('上传文件建材料')}`)

  const headBtns = await page
    .locator('.material-actions button')
    .allInnerTexts()
    .catch(() => [])
  log.push(`材料清单头部按钮：${headBtns.map((t) => t.trim()).join(' / ') || '（无）'}`)
  log.push(
    `头部下拉 ${await page.locator('.material-actions .el-dropdown').count()} 个；` +
      `头部隐藏上传控件 ${await page.locator('.material-actions .el-upload').count()} 个`
  )

  const rowActions = await page
    .locator('.material-table .row-actions button')
    .allInnerTexts()
    .catch(() => [])
  log.push(
    `行内按钮（去重）：${[...new Set(rowActions.map((t) => t.trim()))].join(' / ') || '（无）'}`
  )
  const matCount = await page.locator('.material-table .el-table__row').count()
  log.push(`材料行数：${matCount}；只读提示条：${drawerText.includes('只读查看')}`)

  await page.screenshot({
    path: path.join(OUT, 'phase240-1-material-list-head.png'),
    fullPage: false
  })
  log.push('已截图 phase240-1-material-list-head.png')
} catch (e) {
  log.push(`异常：${e instanceof Error ? e.message : String(e)}`)
  await page.screenshot({ path: path.join(OUT, 'phase240-error.png') }).catch(() => {})
} finally {
  await ctx.close()
}

// ---------------------------------------------------------------- 教师端（可写视角）
{
  const ctx2 = await browser.newContext({
    viewport: { width: 1440, height: 980 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const p2 = await ctx2.newPage()
  p2.on('pageerror', (e) => errors.push(String(e)))
  try {
    await login(p2, '079054', 'teacher')
    await p2.goto(`${BASE}/archives?tab=pending&archive_id=${ARCHIVE_ID}&tab=content`, {
      waitUntil: 'networkidle'
    })
    await p2.waitForTimeout(3000)
    const has = await p2.locator('.el-drawer').count()
    log.push(`教师端抽屉打开：${has > 0}`)
    if (has) {
      const body = await p2.locator('.el-drawer').first().innerText()
      log.push(`教师端抽屉出现「新增材料」：${body.includes('新增材料')}`)
      const acts = await p2
        .locator('.material-actions button')
        .allInnerTexts()
        .catch(() => [])
      log.push(`教师端材料清单头部：${acts.map((t) => t.trim()).join(' / ') || '（无）'}`)
      await p2.screenshot({
        path: path.join(OUT, 'phase240-2-teacher-materials.png'),
        fullPage: false
      })
      log.push('已截图 phase240-2-teacher-materials.png')
    }
  } catch (e) {
    log.push(`教师端异常：${e instanceof Error ? e.message : String(e)}`)
  } finally {
    await ctx2.close()
  }
}

await browser.close()

console.log(log.join('\n'))
console.log(`\n页面 JS 错误：${errors.length ? errors.join(' ; ') : '无'}`)

