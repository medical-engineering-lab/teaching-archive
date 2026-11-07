/**
 * 前端门禁一键跑（Phase 66 起）。
 *
 * 为什么需要它：本机 `npm run` 会被安全策略拦死（`wsl.exe` BLOCKED），且
 * Bash 工具没有 `cd`，直接用相对 cwd 跑 vue-tsc / eslint / vitest 会**假通过或假失败**
 * （详见 `docs/frontend.md`「门禁」一节）。本脚本用绝对路径 + `cwd=frontend` 转发。
 *
 * 用法（在项目根目录）：
 *   node fe_gate.cjs            # tsc + lint + vitest 全跑
 *   node fe_gate.cjs tsc        # 只跑类型检查
 *   node fe_gate.cjs lint       # 只跑 eslint
 *   node fe_gate.cjs vitest     # 只跑单测
 *   node fe_gate.cjs vitest src/components/ArchiveDetailDrawer.spec.ts   # 只跑指定 spec
 *
 * 退出码：任一步失败即 1。
 */
const { spawnSync } = require('node:child_process')

const NODE = 'C:/Users/27560/.workbuddy/binaries/node/versions/22.22.2-3/node.exe'
const FE = 'D:/work/jaioxuedangan/frontend'

const steps = {
  tsc: [`${FE}/node_modules/vue-tsc/bin/vue-tsc.js`, '--noEmit'],
  lint: [`${FE}/node_modules/eslint/bin/eslint.js`, '.'],
  vitest: [
    `${FE}/node_modules/vitest/vitest.mjs`,
    'run',
    '--reporter=basic',
    '--silent',
    ...process.argv.slice(3),
  ],
}

const which = process.argv[2] || 'all'
const picked = which === 'all' ? Object.keys(steps) : [which]
let failed = false

for (const key of picked) {
  const args = steps[key]
  if (!args) {
    console.error(`未知步骤：${key}（可选：all / tsc / lint / vitest）`)
    process.exit(2)
  }
  const r = spawnSync(NODE, args, { cwd: FE, stdio: 'inherit' })
  console.log(`\n=== ${key} exit=${r.status} ===`)
  if (r.status !== 0) failed = true
}

process.exit(failed ? 1 : 0)
