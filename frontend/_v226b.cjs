/**
 * Phase 226（第二轮）浏览器实测：**院系负责人**在「项目管理」里发布学年档案任务。
 *
 * 用法（frontend 目录）：node _v226b.cjs
 */
const { chromium } = require('playwright-core')
const path = require('path')

const BASE = 'http://127.0.0.1:8088'
const OUT = path.resolve(__dirname, '../docs/screenshots')

const ACCOUNTS = {
  college: ['院系管理员', '1234567890', '学院管理员登录'],
  dept: ['030546', '1234567890', '教研室管理员登录'],
}

async function loginAs(page, who) {
  const [user, pwd, label] = ACCOUNTS[who]
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.getByText(label, { exact: false }).first().click()
  await page.waitForTimeout(400)
  const inputs = page.locator('input')
  await inputs.nth(0).fill(user)
  await inputs.nth(1).fill(pwd)
  await page.getByRole('button', { name: /登\s*录/ }).first().click()
  await page.waitForTimeout(2500)
}

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true })

  // ---------- 院系负责人：项目中心 ----------
  const page = await browser.newPage({ viewport: { width: 1440, height: 950 } })
  await loginAs(page, 'college')
  await page.goto(`${BASE}/task-center`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1800)
  console.log('项目中心 URL：', page.url())
  console.log('页签：', await page.locator('.el-tabs__item').allInnerTexts())
  await page.screenshot({ path: path.join(OUT, 'phase226b-college-projects.png') })

  const btn = page.getByRole('button', { name: '发布学年档案任务' })
  console.log('发布按钮数：', await btn.count())
  await btn.first().click()
  await page.waitForTimeout(2200)
  const dlg = page.locator('.el-dialog:visible').first()
  console.log('弹窗文本：', (await dlg.innerText()).replace(/\n+/g, ' | ').slice(0, 420))
  await page.screenshot({ path: path.join(OUT, 'phase226b-publish-dialog.png') })

  // 展开「下发教研室」看默认全选
  const tags = await dlg.locator('.el-select__tags .el-tag').allInnerTexts()
  console.log('默认选中教研室：', tags)

  // 切学年到 2028（空学年）看「将新建」的实时盘点
  const yearInput = dlg.locator('.el-input-number input').first()
  await yearInput.fill('2028')
  await yearInput.press('Enter')
  await page.waitForTimeout(1800)
  console.log('2028 盘点：', (await dlg.innerText()).replace(/\n+/g, ' | ').slice(0, 300))
  await page.screenshot({ path: path.join(OUT, 'phase226b-preview-2028.png') })
  await dlg.getByRole('button', { name: '取消' }).click()
  await page.waitForTimeout(400)

  // ---------- 教研室主任：档案中心接收 ----------
  const dept = await browser.newPage({ viewport: { width: 1440, height: 950 } })
  await loginAs(dept, 'dept')
  await dept.goto(`${BASE}/archives`, { waitUntil: 'networkidle' })
  await dept.waitForTimeout(1200)
  const yearField = dept.locator('.el-input-number input').first()
  await yearField.fill('2027')
  await yearField.press('Enter')
  await dept.getByRole('button', { name: '查询' }).first().click()
  await dept.waitForTimeout(1800)
  const rows = dept.locator('.archive-row:visible')
  console.log('教研室主任 2027 行数：', await rows.count())
  console.log('首行：', (await rows.first().innerText()).replace(/\n/g, ' | '))
  console.log(
    '档案中心还有发布按钮吗：',
    await dept.getByRole('button', { name: '发布学年档案任务' }).count(),
  )
  await dept.screenshot({ path: path.join(OUT, 'phase226b-dept-received.png') })

  await browser.close()
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
