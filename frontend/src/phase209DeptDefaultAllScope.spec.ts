/**
 * Phase 209（用户 2026-11-17 裁决）：**档案中心默认状态筛选 = 全部**。
 *
 * 起因是两句质疑：「默认教研室主任看到的是全部」+「将以归档的档案退回」。
 *
 * ```text
 * 角色          改前            改后          为什么
 * -----------  -------------  ------------  --------------------------------
 * 教研室主任   archived       不传（全部）  默认藏起草稿/审核中 → 数字对不上
 * 学院 / 超管  archived       不传（全部）  全库退回草稿后 archived 为空 → 列表像坏了
 * ```
 *
 * 两次都是同一个坑：**默认值替用户藏了东西，他又看不出被藏过**。
 * 所以默认值只负责「不藏东西」，想只看归档由用户自己在状态筛选里选。
 *
 * 断言分两层：源码结构（默认值、重置、占位、提示）+ 把 `defaultStatusFilter`
 * 抠出来真跑一遍（钉住「算出来是空串」而不是「写了什么」）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  // 2026-11-17：中文/空格路径下 `URL.pathname` 是百分号编码的，必须先解码
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const VIEW = source('./views/ArchivesView.vue')

/** 括号配对地取出一个函数声明（含函数体），不靠行号。 */
function extractFunction(name: string): string {
  const head = VIEW.indexOf(`function ${name}(`)
  if (head < 0) throw new Error(`function not found: ${name}`)
  const open = VIEW.indexOf('{', VIEW.indexOf(')', head))
  let depth = 0
  let i = open
  for (; i < VIEW.length; i += 1) {
    if (VIEW[i] === '{') depth += 1
    else if (VIEW[i] === '}') {
      depth -= 1
      if (depth === 0) break
    }
  }
  return VIEW.slice(head, i + 1)
}

/** 去掉 TypeScript 类型标注后当普通 JS 求值 —— 只为比较「算出来的值」。 */
function loadDefaultStatusFilter(): () => string {
  const js = extractFunction('defaultStatusFilter').replace(/:\s*string/g, '')
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(`${js}\nreturn defaultStatusFilter`)() as () => string
}

describe('Phase 209 §1 默认不筛状态', () => {
  it('默认值是空串（= 不传 status = 全部），不再区分数据范围', () => {
    expect(loadDefaultStatusFilter()()).toBe('')
  })

  it('不再保留按范围分流的 `statusDefaultFor`（结构上就该消失）', () => {
    expect(VIEW).not.toContain('function statusDefaultFor(')
    expect(VIEW).not.toContain('scope === \'DEPARTMENT\'')
  })

  it('`advanced` 的初始值走它，而不是写死的 `archived`', () => {
    const start = VIEW.indexOf('const advanced = reactive({')
    const body = VIEW.slice(start, VIEW.indexOf('\n})', start))
    expect(body).toContain('status: defaultStatusFilter()')
    expect(body).not.toContain("status: 'archived'")
  })

  it('`resetFilters()` 回到同一个默认值（否则一按「重置」又藏掉草稿）', () => {
    const start = VIEW.indexOf('function resetFilters(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).toContain('status: defaultStatusFilter()')
    expect(body).not.toContain("status: 'archived'")
    expect(body).toContain('include_deleted: false')
  })
})

describe('Phase 209 §2 空值链路（不传 status = 全部）', () => {
  it('`currentQuery()` 把空串落成 `undefined`（不是把空串发给后端）', () => {
    expect(VIEW).toContain('advanced.status || undefined')
  })

  it('状态筛选带「全部」占位，空值不会显示成一片空白', () => {
    expect(VIEW).toContain('v-model="advanced.status"')
    expect(VIEW).toContain('placeholder="全部"')
  })

  it('「未分配」仍是伪值：只落 `assign_status`，不连带传 status', () => {
    expect(VIEW).toContain("const poolOnly = advanced.status === 'unassigned'")
    expect(VIEW).toContain('status: poolOnly')
  })
})

describe('Phase 209 §3 教师端与公共池不受影响', () => {
  it('教师端在 `onMounted` 里提前返回，不会拉这份列表', () => {
    const start = VIEW.indexOf('onMounted(async () => {')
    const body = VIEW.slice(start, VIEW.indexOf('\n})', start))
    const teacherBranch = body.indexOf('if (isTeacher.value) {')
    const activate = body.indexOf('listQuery.activate()')
    expect(teacherBranch).toBeGreaterThan(-1)
    expect(teacherBranch).toBeLessThan(activate)
  })

  it('公共池提示条仍只在教研室范围计数（学院 / 超管不重复探）', () => {
    const start = VIEW.indexOf('async function refreshPoolCount(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).toContain("if (authStore.dataScope !== 'DEPARTMENT') {")
    expect(body).toContain('page_size: 1')
  })
})
