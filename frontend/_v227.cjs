/**
 * Phase 227 浏览器实测：档案中心**勾选多条 → 一次分给同一位老师**。
 *
 * 用法（frontend 目录）：node _v227.cjs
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

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 950 } })

  await loginAs(page, '030546')
  await page.goto(`${BASE}/archives`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2000)

  // 只看 2027 学年（本轮演示数据都在这里）
  const yearInput = page.locator('.el-input-number input').first()
  await yearInput.fill('2027')
  await yearInput.press('Enter')
  await page.waitForTimeout(1800)

  const rows = page.locator('.archive-row:visible')
  const rowCount = await rows.count()
  console.log('列表可见行数：', rowCount)

  const boxes = page.locator('.archive-row:visible .el-checkbox')
  const boxCount = await boxes.count()
  const firstEnabled = await boxes.first().isEnabled()
  console.log('复选框数：', boxCount, '· 首个可用：', firstEnabled)

  const batchBtn = page.getByRole('button', { name: /批量分配/ })
  console.log('未勾选时「批量分配」按钮：', await batchBtn.count(),
    '· 是否禁用：', (await batchBtn.count()) ? await batchBtn.first().isDisabled() : 'n/a')

  // 勾前 3 行（挑「负责人不是李学沧」的，否则全是 skipped，看不出真的改了人）
  const pickedNames = []
  const pickedIdx = []
  for (let i = 0; i < rowCount && pickedIdx.length < 3; i += 1) {
    const text = await rows.nth(i).innerText()
    if (text.includes('负责人：李学沧')) continue
    pickedIdx.push(i)
    pickedNames.push((await rows.nth(i).locator('.archive-row__name').first().innerText()).trim())
  }
  for (const i of pickedIdx) {
    await boxes.nth(i).click()
    await page.waitForTimeout(250)
  }
  console.log('勾选：', pickedNames.join(' / '))
  console.log('勾选后按钮文字：', (await batchBtn.first().innerText()).trim(),
    '· 禁用：', await batchBtn.first().isDisabled())
  await page.screenshot({ path: path.join(OUT, 'phase227-selected.png') })

  await batchBtn.first().click()
  await page.waitForTimeout(900)
  const dlg = page.locator('.el-dialog:visible').first()
  const dlgText = (await dlg.innerText()).replace(/\n+/g, ' | ')
  console.log('弹窗：', dlgText.slice(0, 300))
  await page.screenshot({ path: path.join(OUT, 'phase227-batch-dialog.png') })

  // 选人：搜索「赵峻」后点第一个选项
  const picker = dlg.locator('.assign-panel .el-select input').first()
  await picker.click()
  await picker.fill('李学沧')
  await page.waitForTimeout(1500)
  const option = page.locator('.tams-user-select-popper .el-select-dropdown__item:visible').first()
  console.log('候选人数：', await page.locator('.tams-user-select-popper .el-select-dropdown__item:visible').count())
  console.log('选中：', (await option.innerText()).replace(/\n+/g, ' '))
  await option.click()
  await page.waitForTimeout(500)
  await page.screenshot({ path: path.join(OUT, 'phase227-batch-dialog-filled.png') })

  const confirmBtn = dlg.getByRole('button', { name: /确认分配/ }).first()
  console.log('确认按钮：', (await confirmBtn.innerText()).trim())
  await confirmBtn.click()
  await page.waitForTimeout(2500)

  const msg = await page.locator('.el-message').allInnerTexts()
  console.log('提示：', msg.join(' | '))
  console.log('弹窗是否还在：', await page.locator('.el-dialog:visible').count())
  await page.waitForTimeout(1200)
  await page.screenshot({ path: path.join(OUT, 'phase227-after-assign.png') })

  const after = await page.locator('.archive-row:visible').allInnerTexts()
  for (const name of pickedNames.slice(0, 3)) {
    const hit = after.find((text) => text.includes(name.slice(0, 12)))
    console.log(`  ${name.slice(0, 16)} ->`, hit ? hit.replace(/\n+/g, ' | ').slice(0, 150) : '未找到')
  }

  await browser.close()
}

main().catch((err) => {
  console.error('脚本失败：', err)
  process.exit(1)
})
