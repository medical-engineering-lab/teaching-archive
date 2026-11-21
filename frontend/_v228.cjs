/**
 * Phase 228 浏览器实测：
 *   1) 档案中心工具栏**没有**「上传档案」按钮；
 *   2) 学年筛选默认落在**当前学年**（academic_year.is_current），不是全部学年；
 *   3) 清空学年 → 能看到全部学年（总数变大）；
 *   4) 切到上一学年 → 列表跟着变。
 *
 * 用法（frontend 目录）：node _v228.cjs
 */
const { chromium } = require('playwright-core')
const path = require('path')

const BASE = 'http://127.0.0.1:8088'
const OUT = path.resolve(__dirname, '../docs/screenshots')

async function loginAs(page, user, pwd = '1234567890', label = '教研室管理员登录') {
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.getByText(label, { exact: false }).first().click()
  await page.waitForTimeout(400)
  const inputs = page.locator('input')
  await inputs.nth(0).fill(user)
  await inputs.nth(1).fill(pwd)
  await page.getByRole('button', { name: /登\s*录/ }).first().click()
  await page.waitForTimeout(2500)
}

async function summary(page) {
  return (await page.locator('.list-summary').first().innerText()).trim()
}

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 950 } })

  await loginAs(page, '030546')
  await page.goto(`${BASE}/archives`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2200)

  const buttons = await page.locator('.el-form .el-button').allInnerTexts()
  console.log('工具栏按钮：', buttons.join(' / '))
  console.log('「上传档案」按钮数：', await page.getByRole('button', { name: '上传档案' }).count())

  const yearSelect = page.locator('.el-form-item', { hasText: '学年' }).locator('.el-select').first()
  console.log('学年控件文本：', (await yearSelect.innerText()).trim())
  const defaultSummary = await summary(page)
  console.log('默认列表：', defaultSummary)
  await page.screenshot({ path: path.join(OUT, 'phase228-default-current-year.png') })

  // 清空学年 → 全部学年
  await yearSelect.hover()
  await page.waitForTimeout(400)
  const clearIcon = yearSelect.locator('.el-select__clear').first()
  console.log('清空图标数：', await clearIcon.count())
  if (await clearIcon.count()) {
    await clearIcon.click({ force: true })
  } else {
    await page.keyboard.press('Escape')
  }
  await page.getByRole('button', { name: '查询' }).first().click()
  await page.waitForTimeout(2000)
  const allSummary = await summary(page)
  console.log('清空学年后：', allSummary, '· 控件文本：', (await yearSelect.innerText()).trim() || '(空)')
  await page.screenshot({ path: path.join(OUT, 'phase228-all-years.png') })

  // 切到上一学年（2025-2026）
  await yearSelect.click()
  await page.waitForTimeout(600)
  const option2025 = page.locator('.el-select-dropdown__item:visible', { hasText: '2025-2026' }).first()
  console.log('学年选项：', (await page.locator('.el-select-dropdown__item:visible').allInnerTexts()).join(' / '))
  await option2025.click()
  await page.getByRole('button', { name: '查询' }).first().click()
  await page.waitForTimeout(2000)
  console.log('切到 2025-2026：', await summary(page), '· 控件文本：', (await yearSelect.innerText()).trim())

  // 按「重置」应回到当前学年
  await page.getByRole('button', { name: '重置' }).first().click()
  await page.waitForTimeout(2000)
  console.log('重置后：', await summary(page), '· 控件文本：', (await yearSelect.innerText()).trim())

  await browser.close()
}

main().catch((err) => {
  console.error('脚本失败：', err)
  process.exit(1)
})
