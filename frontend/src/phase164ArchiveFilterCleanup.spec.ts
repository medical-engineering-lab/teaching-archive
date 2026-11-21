/**
 * Phase 164（用户 2026-10-19 裁决）：档案中心「高级筛选精简 + 已删除权限 + 文案」。
 *
 * 三件事：
 * 1. **按角色精简**（超管 7 / 学院 6 / 教研室 4 / 教师 0）—— 下线上传人、文件类型、
 *    转换、创建起、创建止、排序；
 * 2. **已删除只给看得到的人**（与后端 `_deleted_visibility_allowed` 同口径）；
 * 3. **「已作废」→「已撤销」**（`value` 仍是 `void`，项目档案还在用）。
 *
 * 为什么这套断言要「解析源码再求值」而不是匹配字符串：
 * 角色矩阵的判据是三个 computed 的组合，字符串断言只能钉住「写了什么」，
 * 钉不住「算出来几条」。这里把 `advancedFields` 的 `visible` 表达式与三个
 * computed 一起从源码里取出来求值 —— 改判据而没改矩阵，测试会红。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

const VIEW = source('./views/ArchivesView.vue')
const STATUS_UTILS = source('./utils/archiveStatus.ts')

/** 取出 `const <name> = computed(...)` 里那个箭头函数的表达式体（括号配对，不靠行号）。 */
function computedExpr(name: string): string {
  const head = VIEW.indexOf(`const ${name} = computed(`)
  if (head < 0) throw new Error(`computed not found: ${name}`)
  const open = VIEW.indexOf('(', head)
  let depth = 0
  let i = open
  for (; i < VIEW.length; i += 1) {
    const ch = VIEW[i]
    if (ch === '(') depth += 1
    else if (ch === ')') {
      depth -= 1
      if (depth === 0) break
    }
  }
  return VIEW.slice(open + 1, i)
    .replace(/^\s*\(\)\s*=>\s*/, '')
    .replace(/,\s*$/, '')
    .trim()
}

/** 用源码里的表达式做真实求值（不复制一份判据到测试里，避免两套口径漂移）。 */
function evalExpr(expr: string, authStore: { profile: { isSuper: boolean }; dataScope: string }) {
  return Boolean(new Function('authStore', `return (${expr})`)(authStore))
}

interface FieldSpec {
  key: string
  label: string
  visible: string
}

/** 从 `advancedFields` 里抠出每一项（key / label / visible 表达式）。 */
function advancedFields(): FieldSpec[] {
  const head = VIEW.indexOf('const advancedFields = computed(')
  const end = VIEW.indexOf('])', head)
  const block = VIEW.slice(head, end)
  const out: FieldSpec[] = []
  const re = /\{ key: '([a-z_]+)', label: '([^']+)', visible: ([^}]+?) \}/g
  let m: RegExpExecArray | null
  while ((m = re.exec(block)) !== null) {
    out.push({ key: m[1], label: m[2], visible: m[3] })
  }
  return out
}

/**
 * 某个角色能看到的筛选项（**跑源码里的判据**，不是抄一份规则）。
 *
 * `visible: true` 的字面量直接算可见；`xxx.value` 的取对应 computed 求值。
 */
function visibleFor(role: { isSuper: boolean; dataScope: string }): string[] {
  const authStore = { profile: { isSuper: role.isSuper }, dataScope: role.dataScope }
  return advancedFields()
    .filter((f) => {
      const expr = f.visible.trim()
      if (expr === 'true') return true
      if (expr === 'false') return false
      const m = /^([A-Za-z0-9_]+)\.value$/.exec(expr)
      if (!m) throw new Error(`unexpected visible expr: ${expr}`)
      return evalExpr(computedExpr(m[1]), authStore)
    })
    .map((f) => f.label)
}

const SUPER = { isSuper: true, dataScope: 'ALL' }
const COLLEGE = { isSuper: false, dataScope: 'COLLEGE' }
const DEPARTMENT = { isSuper: false, dataScope: 'DEPARTMENT' }
const SELF = { isSuper: false, dataScope: 'SELF' }

describe('Phase 164 §1 高级筛选角色矩阵', () => {
  it('筛选项只有 7 个（被下线的五项 + 排序都不在里面）', () => {
    const keys = advancedFields().map((f) => f.key)
    expect(keys).toEqual([
      'college',
      'department',
      'responsible',
      'status',
      'archive_type',
      'source',
      'include_deleted',
    ])
    // 下线项一个都不能留（模板/逻辑里出现即为回退）
    for (const gone of [
      'uploader',
      'file_type',
      'conversion',
      'created_from',
      'created_to',
      'sort',
    ]) {
      expect(keys.join(',')).not.toContain(gone)
    }
  })

  it('超管：学院、归属、负责人、状态、档案类型、来源、含已删除（7 项）', () => {
    // Phase 217：该项由「教研室」改名「归属」—— 下拉已含「院系档案」组，见 phase216 spec。
    expect(visibleFor(SUPER)).toEqual([
      '学院',
      '归属',
      '负责人',
      '状态',
      '档案类型',
      '来源',
      '含已删除',
    ])
  })

  it('学院：无「学院」，其余 6 项（含「含已删除」）', () => {
    expect(visibleFor(COLLEGE)).toEqual([
      '归属',
      '负责人',
      '状态',
      '档案类型',
      '来源',
      '含已删除',
    ])
  })

  it('教研室：只剩负责人 / 状态 / 档案类型 / 来源（4 项，无「含已删除」）', () => {
    expect(visibleFor(DEPARTMENT)).toEqual(['负责人', '状态', '档案类型', '来源'])
  })

  it('教师（SELF）：连「含已删除」都看不到', () => {
    expect(visibleFor(SELF)).toEqual(['负责人', '状态', '档案类型', '来源'])
  })

  it('「已删除」可见性 = 超管 / ALL / COLLEGE 三档（与后端 `_deleted_visibility_allowed` 同口径）', () => {
    const predicate = computedExpr('canSeeDeleted')
    expect(evalExpr(predicate, { profile: { isSuper: true }, dataScope: 'SELF' })).toBe(true)
    expect(evalExpr(predicate, { profile: { isSuper: false }, dataScope: 'ALL' })).toBe(true)
    expect(evalExpr(predicate, { profile: { isSuper: false }, dataScope: 'COLLEGE' })).toBe(true)
    expect(evalExpr(predicate, { profile: { isSuper: false }, dataScope: 'DEPARTMENT' })).toBe(
      false,
    )
    expect(evalExpr(predicate, { profile: { isSuper: false }, dataScope: 'SELF' })).toBe(false)
  })

  it('教师端没有筛选栏：`showAdvanced` 依赖 `!isTeacher`', () => {
    expect(VIEW).toContain('const showAdvanced = computed(() => !isTeacher.value)')
    expect(VIEW).toContain('v-if="advancedOpen && showAdvanced"')
  })
})

describe('Phase 164 §2 已删除的查询兜底', () => {
  it('`include_deleted` 只对看得到的人传 true', () => {
    expect(VIEW).toContain('include_deleted: canSeeDeleted.value')
    // 三元里必须再收一道 —— 看得到才允许 `include_deleted || status === deleted`
    expect(VIEW).toContain("advanced.include_deleted || advanced.status === 'deleted'")
  })

  it("`status='deleted'` 对看不到的人不传（教研室直连会被后端 403）", () => {
    expect(VIEW).toContain("advanced.status === 'deleted' && !canSeeDeleted.value")
  })

  it('状态下拉里「已删除」带 `v-if="canSeeDeleted"`', () => {
    expect(VIEW).toContain('<el-option v-if="canSeeDeleted" label="已删除" value="deleted" />')
  })

  it('`status` 变化只在看得到时联动打开开关（不看的人不会被动带上 include_deleted）', () => {
    expect(VIEW).toContain("if (value === 'deleted' && canSeeDeleted.value) advanced.include_deleted = true")
  })

  it('`resetFilters()` 仍把 `include_deleted` 复位成 false', () => {
    const start = VIEW.indexOf('function resetFilters(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).toContain('include_deleted: false')
    // 2026-11-17（Phase 209）：默认状态改按数据范围分流（教研室=全部），
    // 重置必须回到同一个默认值，不能再写死 `archived`
    expect(body).toContain('status: defaultStatusFilter()')
  })
})

describe('Phase 164 §3 列表与导出同一份查询体', () => {
  it('列表（`listQuery.load`）用 `currentQuery()`', () => {
    expect(VIEW).toContain('...currentQuery(),')
  })

  it('导出（`onExport`）也用 `currentQuery()` —— 不再各拼一套', () => {
    expect(VIEW).toContain('exportArchives(currentQuery())')
    // 导出里不得再出现这套逐字段拼装
    const start = VIEW.indexOf('async function onExport(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).not.toContain('uploader_id')
    expect(body).not.toContain('conversion_status')
    expect(body).not.toContain('created_from')
  })

  it('`currentQuery()` 覆盖 7 个留存筛选 + 两个基础项', () => {
    // 2026-11-18（phase214）：「栏目」下拉下线 → `category_id` 从查询体摘除
    //（基础项 3 → 2：只剩 keyword / year）。筛选没了还传键，是「筛了没生效」的镜像回退。
    const start = VIEW.indexOf('function currentQuery(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}\n', start))
    for (const key of [
      'keyword',
      'year',
      'college_id',
      'department_id',
      'responsible_user_id',
      'status',
      'archive_type',
      'source',
      'include_deleted',
    ]) {
      expect(body).toContain(key)
    }
    expect(body).not.toContain('category_id')
  })
})

describe('Phase 164 §4 文案：「已作废」→「已撤销」', () => {
  it('档案状态表里 `void` 显示「已撤销」，且不删这个状态值', () => {
    expect(STATUS_UTILS).toContain("void: '已撤销',")
    expect(STATUS_UTILS).not.toContain("void: '已作废',")
    // 项目档案撤销还在用 void → 值不能删
    expect(STATUS_UTILS).toContain('void:')
  })

  it('状态筛选不再提供「已撤销」，也不再接受对应深链', () => {
    const start = VIEW.indexOf('<el-select v-model="advanced.status"')
    const end = VIEW.indexOf('</el-select>', start)
    const statusSelect = VIEW.slice(start, end)
    expect(statusSelect).not.toContain('label="已撤销"')
    expect(statusSelect).not.toContain('value="void"')
    expect(VIEW).not.toContain("void: 'void',")
    expect(VIEW).not.toContain('label="已作废"')
    expect(VIEW).not.toContain('value="revoked"')
  })

  it('页面里不再出现「已作废」的下拉/开关（材料级的「已作废」不在这个文件）', () => {
    // 去掉注释后再查，避免把「文案从已作废改成已撤销」这句沿革注释算成回退
    const code = VIEW.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '')
    expect(code).not.toContain('已作废')
  })
})

describe('Phase 164 §5 前端兜底不替代后端', () => {
  it('判据的最终解释权在后端 —— 前端只是「不主动传」，注释里写死了这条', () => {
    expect(VIEW).toContain('后端只放 ALL / COLLEGE / 超管')
    expect(VIEW).toContain('教研室直连 `include_deleted=true` 仍 403')
  })
})
