/**
 * Phase 239 实景验证：「我维护的档案」→「维护档案」+ 四张状态卡 + 去掉配置/类型入口。
 *
 * 用法（必须从 `frontend/` 跑）：
 *   cd frontend && node scripts/verify-maintenance-status-cards.mjs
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
const errors = []

async function newPage() {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 980 },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai'
  })
  const page = await context.newPage()
  page.on('pageerror', (e) => errors.push(String(e)))
  return { context, page }
}

async function readCards(page) {
  return page.$$eval('.stat-bar .stat-cell', (els) =>
    els.map((el) => ({
      label: el.querySelector('.stat-label')?.textContent?.trim() ?? '',
      count: el.querySelector('.stat-value')?.textContent?.trim() ?? '',
      active: el.classList.contains('is-active')
    }))
  )
}

// ---------------------------------------------------------------- 教研室主任
{
  const { context, page } = await newPage()
  try {
    await login(page, '030546', 'department')
    await page.goto(`${BASE}/task-center?tab=my-maintenance`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(2500)

    // 页签文案
    const tabText = await page.locator('.el-tabs__item').allInnerTexts()
    log.push(`页签：${tabText.map((t) => t.replace(/\s+/g, '')).join(' | ')}`)

    // 面板标题
    const title = await page.locator('.panel-title span').first().innerText()
    log.push(`面板标题：${title}`)

    // 四张卡
    const cards = await readCards(page)
    log.push(`状态卡：${cards.map((c) => `${c.label}${c.count}${c.active ? '（选中）' : ''}`).join(' / ')}`)

    // 已撤掉的入口
    const bodyText = await page.locator('.my-maintenance').innerText()
    log.push(`含「配置我的维护档案」：${bodyText.includes('配置我的维护档案')}`)
    log.push(`含类型筛选组件：${(await page.locator('.archive-type-filter').count()) > 0}`)
    log.push(`含状态下拉（STATE_FILTERS 那格）：${(await page.locator('.filter-select').count())} 个下拉`)

    await page.screenshot({
      path: path.join(OUT, 'phase239-1-maintenance-cards.png'),
      fullPage: false
    })
    log.push('已截图 phase239-1-maintenance-cards.png')

    // 点「已归档」
    const archivedCard = page.locator('.stat-bar .stat-cell', { hasText: '已归档' }).first()
    await archivedCard.click()
    await page.waitForTimeout(1200)
    const afterCards = await readCards(page)
    log.push(`点「已归档」后选中：${afterCards.filter((c) => c.active).map((c) => c.label).join(',')}`)
    const listText = await page.locator('.card-list').innerText()
    log.push(`归档列表前 160 字：${listText.replace(/\s+/g, ' ').slice(0, 160)}`)
    await page.screenshot({
      path: path.join(OUT, 'phase239-2-archived-filter.png'),
      fullPage: false
    })
    log.push('已截图 phase239-2-archived-filter.png')

    // 再点「待填报」
    await page.locator('.stat-bar .stat-cell', { hasText: '待填报' }).first().click()
    await page.waitForTimeout(1200)
    const todoText = await page.locator('.card-list').innerText()
    log.push(`待填报列表前 120 字：${todoText.replace(/\s+/g, ' ').slice(0, 120)}`)
  } catch (e) {
    log.push(`教研室主任页异常：${e instanceof Error ? e.message : String(e)}`)
    await page.screenshot({ path: path.join(OUT, 'phase239-error-dept.png') }).catch(() => {})
  } finally {
    await context.close()
  }
}

// ---------------------------------------------------------------- 普通教师
{
  const { context, page } = await newPage()
  try {
    await login(page, '079054', 'teacher')
    await page.goto(`${BASE}/archives?tab=pending`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(2500)

    const tabs = await page.locator('.el-tabs__item').allInnerTexts()
    log.push(`教师端页签：${tabs.map((t) => t.replace(/\s+/g, '')).join(' | ')}`)
    log.push(`教师端类型筛选组件：${await page.locator('.archive-type-filter').count()} 个`)
    log.push(`教师端类型筛选条：${await page.locator('.type-filter-bar').count()} 个`)
    const groups = await page.locator('.type-group-title').allInnerTexts()
    log.push(`教师端类型分组标题：${groups.map((g) => g.replace(/\s+/g, ' ')).join(' / ') || '（无）'}`)

    await page.screenshot({
      path: path.join(OUT, 'phase239-3-teacher-no-type-filter.png'),
      fullPage: false
    })
    log.push('已截图 phase239-3-teacher-no-type-filter.png')
  } catch (e) {
    log.push(`教师端异常：${e instanceof Error ? e.message : String(e)}`)
    await page.screenshot({ path: path.join(OUT, 'phase239-error-teacher.png') }).catch(() => {})
  } finally {
    await context.close()
  }
}

await browser.close()
log.push(errors.length ? `页面报错：${errors.slice(0, 3).join(' || ')}` : '页面无报错')
console.log(log.map((l) => `- ${l}`).join('\n'))
