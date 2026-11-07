import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * Phase 79 §2.4 —— 表单类弹窗守卫（防复发）。
 *
 * 规则：`src/**\/*.vue` 里凡出现 `<el-dialog …>…</el-dialog>`，且**同一标签块内含**
 * `el-input | el-select | el-textarea | el-upload | el-form | el-checkbox | el-radio`，
 * 必须满足二者之一，否则本测试失败并打印文件名：
 *   ① 改用 `AppFormDialog`（那就不会是 `<el-dialog` 了）；
 *   ② 显式写了 `close-on-click-modal="false"`。
 *
 * 为什么需要它：Phase 79 把「点遮罩 / 按 ESC 不误关」统一收敛到 `AppFormDialog`，
 * 但日后有人新增表单弹窗若忘了用，`CI` 必须直接红 —— 这是「一步到位」的关键。
 */
const SRC = locateSrc()
const INPUT_RE = /<(el-input|el-select|el-textarea|el-upload|el-form|el-checkbox|el-radio)\b/
/** `AppFormDialog.vue` 自身就是那个 `<el-dialog` 外壳，豁免。 */
const EXEMPT = new Set(['components/AppFormDialog.vue'])

/** 从 cwd 向上找到含 `src/components` 的目录（vitest root = 前端目录）。 */
function locateSrc(): string {
  let dir = process.cwd()
  for (let i = 0; i < 6; i += 1) {
    const candidate = path.join(dir, 'src')
    if (fs.existsSync(path.join(candidate, 'components'))) return candidate
    dir = path.dirname(dir)
  }
  throw new Error(`未找到 src/ 目录（cwd=${process.cwd()}）`)
}

function listVueFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) out.push(...listVueFiles(full))
    else if (entry.name.endsWith('.vue')) out.push(full)
  }
  return out
}

interface Offense {
  file: string
  line: number
  title: string
}

/** 返回违反规则的 `<el-dialog` 块。 */
function scan(source: string): Offense[] {
  const offenses: Offense[] = []
  const re = /<el-dialog\b/g
  let m: RegExpExecArray | null
  while ((m = re.exec(source)) !== null) {
    const start = m.index
    const end = source.indexOf('</el-dialog>', start)
    const block = end < 0 ? source.slice(start) : source.slice(start, end)
    if (!INPUT_RE.test(block)) continue
    if (/close-on-click-modal="false"/.test(block)) continue
    const tm = block.match(/title="([^"]*)"/)
    offenses.push({
      file: '',
      line: source.slice(0, start).split('\n').length,
      title: tm ? tm[1] : '(动态 title)',
    })
  }
  return offenses
}

describe('Phase 79 弹窗守卫：表单类 <el-dialog> 必须 AppFormDialog 或关闭点遮罩', () => {
  it('规则自身有效（探针：含输入控件且未关点遮罩 → 命中）', () => {
    const bad = '<el-dialog v-model="x" title="t"><el-input v-model="a" /></el-dialog>'
    expect(scan(bad)).toHaveLength(1)
    const okExplicit =
      '<el-dialog v-model="x" title="t" :close-on-click-modal="false"><el-select /></el-dialog>'
    expect(scan(okExplicit)).toHaveLength(0)
    // 纯展示（无输入控件）→ 不命中
    const viewer = '<el-dialog v-model="x" title="t"><el-table /></el-dialog>'
    expect(scan(viewer)).toHaveLength(0)
  })

  it('全库 src/**/*.vue 无违反', () => {
    const root = SRC
    const offenders: string[] = []
    for (const file of listVueFiles(root)) {
      const rel = path.relative(root, file).split(path.sep).join('/')
      if (EXEMPT.has(rel)) continue
      const source = fs.readFileSync(file, 'utf-8')
      for (const o of scan(source)) {
        offenders.push(`${rel}:${o.line}  title=${o.title}`)
      }
    }
    if (offenders.length) {
      // 失败信息里带上文件名，方便直接定位
      throw new Error(
        `以下表单类 <el-dialog> 既未改用 AppFormDialog，也没写 :close-on-click-modal="false"：\n` +
          offenders.map((o) => `  - ${o}`).join('\n'),
      )
    }
    expect(offenders).toHaveLength(0)
  })
})
