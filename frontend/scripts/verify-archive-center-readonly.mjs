/**
 * Phase 234 验证：档案中心详情「只读查看」在四个角色上的表现。
 *
 * 前置：`http://localhost:8088` 可访问、演示数据已灌入、本目录装过 `playwright-core`。
 * 用法（**必须从 `frontend/` 跑**，`playwright-core` 装在这里）：
 *   cd frontend && node scripts/verify-archive-center-readonly.mjs
 *
 * 输出到 `../docs/screenshots/phase234-*.png`，同时打印每个用例的关键判定结果
 * （是否出现「只读查看」/「提交项目」/「新增材料」/「修改」）。
 *
 * 期望（四条都对才算过）：
 *   教研室主任看老师的档 → 只读；教研室主任看自己的档 → 可写；
 *   超管看老师的档 → 只读；教师看自己的档 → 可写（填报路径一字未改）。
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

const CASES = [
  { file: 'phase234-1-dept-teacher-archive.png', user: '030740', portal: 'department', archiveId: 1135, tab: '概览', note: '教研室主任看刘圆圆的档' },
  { file: 'phase234-2-dept-own-archive.png', user: '004008', portal: 'department', archiveId: 1378, tab: '概览', note: '教研室主任看自己的档' },
  { file: 'phase234-3-super-other-archive.png', user: 'GM', portal: 'super', archiveId: 1135, tab: '概览', note: '超管看老师的档' },
  { file: 'phase234-4-teacher-own-archive.png', user: '079056', portal: 'teacher', archiveId: 1135, tab: '概览', note: '教师看自己的档' }
]

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const log = []

for (const c of CASES) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  try {
    await login(page, c.user, c.portal)
    await page.goto(`${BASE}/archives?archive_id=${c.archiveId}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(1800)
    const dialog = page.locator('.el-dialog').filter({ hasText: '档案' }).first()
    await dialog.waitFor({ state: 'visible', timeout: 15000 })
    const head = await dialog.innerText()
    const readonlyTag = head.includes('只读查看')
    const submit = /提交项目|提交修改|审\s*核|重新打开/.test(head)

    await page.screenshot({ path: path.join(OUT, c.file), fullPage: false })

    // 切到材料清单，看行内写按钮
    const contentTab = dialog.locator('.el-tabs__item', { hasText: '材料清单' }).first()
    let rowActions = ''
    let readonlyAlert = false
    if (await contentTab.count()) {
      await contentTab.click()
      await page.waitForTimeout(1500)
      readonlyAlert = (await dialog.innerText()).includes('档案中心只负责分配人员')
      rowActions = await dialog.locator('.row-actions').first().innerText().catch(() => '')
      const addBtn = await dialog.locator('button', { hasText: '新增材料' }).count()
      await page.screenshot({ path: path.join(OUT, c.file.replace('.png', '-content.png')), fullPage: false })
      log.push(`${c.note} | 只读标记=${readonlyTag} | 顶部写操作=${submit} | 只读提示=${readonlyAlert} | 新增材料按钮=${addBtn} | 行内=${JSON.stringify(rowActions.replace(/\n/g, ' '))}`)
    } else {
      log.push(`${c.note} | 只读标记=${readonlyTag} | 顶部写操作=${submit} | 无材料清单页签`)
    }
  } catch (err) {
    log.push(`FAIL ${c.file} ${String(err).split('\n')[0].slice(0, 160)}`)
  } finally {
    await context.close()
  }
}

await browser.close()
console.log(log.join('\n'))
