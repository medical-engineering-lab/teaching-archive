/**
 * 主链路冒烟（testing.md §10）：管理员登录 → 进入工作台 → 退出。
 *
 * 运行前置（Phase 15 部署环境）：完整栈可用，初始管理员账号由
 * SEED_ADMIN_USERNAME / SEED_ADMIN_PASSWORD 环境变量提供。
 */
import { expect, test } from '@playwright/test'

const USERNAME = process.env.E2E_ADMIN_USERNAME ?? 'admin'
const PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? ''

test.skip(!PASSWORD, '需要 E2E_ADMIN_PASSWORD 才能运行主链路 E2E')

test('管理员登录后可见 Dashboard 指标卡并可退出', async ({ page }) => {
  await page.goto('/login')
  await page.getByPlaceholder(/用户名/).fill(USERNAME)
  await page.getByPlaceholder(/密码/).fill(PASSWORD)
  await page.getByRole('button', { name: /登录/ }).click()

  // 登录成功：跳转工作台，Dashboard summary 已加载（指标卡出现）
  await expect(page).toHaveURL(/\/(dashboard|\/)?/)
  await expect(page.getByText(/档案总数|总档案/)).toBeVisible({ timeout: 10_000 })

  // 退出后回到登录页
  await page.getByRole('button', { name: /退出/ }).click()
  await expect(page).toHaveURL(/login/)
})
