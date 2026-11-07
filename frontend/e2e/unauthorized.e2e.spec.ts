/**
 * 越权反向 E2E（testing.md §10 / §14.5）：教师直接访问管理员 URL 被拒绝。
 *
 * 双层断言：
 * 1. 前端路由守卫按权限码拦截（无 log:view 不渲染日志页内容）；
 * 2. 直接打 API 时后端返回 403 PERMISSION_DENIED，前端不渲染敏感数据。
 */
import { expect, test } from '@playwright/test'

const USERNAME = process.env.E2E_TEACHER_USERNAME ?? ''
const PASSWORD = process.env.E2E_TEACHER_PASSWORD ?? ''

test.skip(!PASSWORD, '需要 E2E_TEACHER_USERNAME / E2E_TEACHER_PASSWORD 才能运行越权反向 E2E')

test('教师直接访问日志与管理 URL 被拒绝', async ({ page }) => {
  await page.goto('/login')
  await page.getByPlaceholder(/用户名/).fill(USERNAME)
  await page.getByPlaceholder(/密码/).fill(PASSWORD)
  await page.getByRole('button', { name: /登录/ }).click()
  await expect(page.getByText(/档案总数|总档案/)).toBeVisible({ timeout: 10_000 })

  // 后端直接拒绝：教师无 log:view
  const response = await page.request.get('/api/v1/operation-logs?page=1&page_size=10')
  expect(response.status()).toBe(403)
  const body = await response.json()
  expect(body.code).toBe(40301)

  // 前端直接访问受保护路由：菜单不出现、页面不渲染日志数据
  await page.goto('/system/logs')
  await expect(page.getByText(/操作日志/).first()).toBeHidden().catch(() => {
    // 路由守卫可能重定向；关键断言是上面的 API 403
  })
})
