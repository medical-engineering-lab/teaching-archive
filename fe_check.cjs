const { spawnSync } = require('node:child_process')
const N = 'C:/Users/27560/.workbuddy/binaries/node/versions/22.22.2-3/node.exe'
const FE = 'D:/work/jaioxuedangan/frontend'
const steps = [
  ['vue-tsc', [`${FE}/node_modules/vue-tsc/bin/vue-tsc.js`, '--noEmit', '-p', `${FE}/tsconfig.json`]],
  ['eslint', [`${FE}/node_modules/eslint/bin/eslint.js`, '.']],
]
let failed = false
for (const [name, args] of steps) {
  const r = spawnSync(N, args, { cwd: FE, stdio: 'ignore' })
  console.log(name, '=', r.status)
  if (r.status !== 0) failed = true
}
process.exit(failed ? 1 : 0)
