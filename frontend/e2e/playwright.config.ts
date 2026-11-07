/**
 * TAMS E2E 配置（Phase 14 脚手架，Q23）。
 *
 * E2E 需要完整栈（PostgreSQL / Redis / LibreOffice / 后端 / 前端），
 * 本地开发机不具备；用例随 Phase 15 部署环境实跑：
 *
 *   cd frontend && npx playwright install --with-deps
 *   npm run test:e2e
 */
import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: /.*\.e2e\.spec\.ts/,
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:8080',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: process.env.E2E_NO_SERVER
    ? undefined
    : {
        // 本地联调时可指向 docker compose 起的整套服务；CI 由部署任务提供。
        url: process.env.E2E_BASE_URL ?? 'http://localhost:8080',
        reuseExistingServer: true,
      },
})
