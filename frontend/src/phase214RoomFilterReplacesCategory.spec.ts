/**
 * Phase 214（用户 2026-11-18 交办）：档案中心筛选栏「栏目」→「教研室」。
 *
 * 用户原话：贴了档案中心筛选栏的图（「栏目」树下拉），说「栏目改为按照教研室检索」。
 *
 * ## 为什么换
 *
 * 卡片正文砍到只剩编号之后（Phase 211），学院管理员看到的同栏目四份台账**名称完全相同**、
 * 只有编号尾段不同 —— 按教研室收敛是唯一好用的入口，可它藏在高级搜索里；
 * 「栏目」树（校级 / 院级 / 课程类…）反而没人用。于是主筛选栏的「栏目」直接让位给「教研室」。
 *
 * 改前  主栏：关键字 | 栏目（树下拉，绑 filters.category_id）| 学年 | 按钮
 *       高级：学院 | 教研室 | 负责人 | 状态 | 档案类型 | 来源 | 含已删除
 *
 * 改后  主栏：关键字 | 教研室（绑 advanced.department_id）| 学年 | 按钮
 *       高级：学院 | 负责人 | 状态 | 档案类型 | 来源 | 含已删除
 *
 * ## 契约
 *
 * 1. 主筛选栏不再有「栏目」——`filters.category_id` 连根拔掉（声明 / 重置 / 查询体三处），
 *    查询体不再传 `category_id`；
 * 2. 「教研室」顶上原「栏目」的位置：绑 `advanced.department_id`（负责人级联判据**不换源**）、
 *    候选 `allRooms`（`/rooms` 后端已按数据范围收窄）、可见性走 `showField('department')`
 *    —— 判据仍只在 `advancedFields` 注册表一处，模板不许散写 `v-if="canFilterDepartment"`；
 * 3. 高级卡片里的「教研室」下拉随之撤掉 —— 全视图**恰好一个**
 *    `v-model="advanced.department_id"`（有第二处就是 Phase 145 §0 禁止的「第二套组织下拉」）；
 * 4. 角色口径不变（phase164 §1 钉着注册表）：超管 + 学院可见；教研室主任的组织是
 *    登录态固定的（Phase 189），不给一选一的下拉。
 *
 * 本 spec 是**源码契约**（ArchivesView 无挂载测试台，沿本目录既有惯例）。
 * ⚠️ 断言前必须剥注释（否则注释里的说明文字会命中/干扰 needle）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

const VIEW = source('./views/ArchivesView.vue')

/** 主筛选栏 = `load()` 那个 el-form（到它自己的 `</el-form>` 为止；栏内没有嵌套 el-form）。 */
function filterBar(): string {
  const start = VIEW.indexOf('<el-form :inline="true" @submit.prevent="load()">')
  expect(start).toBeGreaterThan(-1)
  const end = VIEW.indexOf('</el-form>', start)
  return VIEW.slice(start, end)
}

/** 高级搜索卡片片段（到第一个 `</el-card>` 为止）。 */
function advancedCard(): string {
  const start = VIEW.indexOf('class="advanced-card"')
  const card = VIEW.slice(start)
  return card.slice(0, card.indexOf('</el-card>'))
}

describe('Phase 214 §1 主筛选栏：「栏目」下线，「教研室」顶位', () => {
  const bar = filterBar()

  it('主栏不再有「栏目」，也不再有栏目树下拉', () => {
    expect(bar).not.toContain('label="栏目"')
    expect(bar).not.toContain('el-tree-select')
    expect(bar).not.toContain('filters.category_id')
  })

  it('主栏「归属」下拉绑 advanced.department_id / allRooms / 全部归属占位', () => {
    // Phase 217：这一格同时能筛院系（Phase 216 加的「院系档案」组），字段名与 placeholder
    // 由「教研室」改为「归属」；绑定与候选来源不变，Phase 214 的语义不受影响。
    expect(bar).toContain('label="归属"')
    expect(bar).toContain('v-model="advanced.department_id"')
    expect(bar).toContain('v-for="item in allRooms"')
    expect(bar).toContain('placeholder="全部归属"')
    expect(bar).toContain('clearable')
  })

  it('可见性走注册表 showField，不在模板散写 canFilterDepartment', () => {
    expect(bar).toContain("v-if=\"showField('department')\"")
    // 判据只有一处：模板里出现裸的 canFilterDepartment 角色判断即为回退
    expect(VIEW).not.toContain('v-if="canFilterDepartment"')
    // 注册表里 department 一项仍在，可见性表达式仍是 canFilterDepartment
    expect(VIEW).toContain("{ key: 'department', label: '归属', visible: canFilterDepartment.value }")
  })

  it('关键字 / 学年两栏未被本次改动波及', () => {
    expect(bar).toContain('label="关键字"')
    expect(bar).toContain('label="学年"')
  })
})

describe('Phase 214 §2 不给第二套组织下拉', () => {
  it('全视图恰好一个 advanced.department_id 绑定（主栏那处）', () => {
    expect(countOf(VIEW, 'v-model="advanced.department_id"')).toBe(1)
  })

  it('高级卡片里没有教研室下拉了', () => {
    const card = advancedCard()
    expect(card).not.toContain('label="教研室"')
    expect(card).not.toContain('v-model="advanced.department_id"')
    // 学院下拉仍在高级卡片里（超管用）
    expect(countOf(VIEW, 'v-model="advanced.college_id"')).toBe(1)
  })
})

describe('Phase 214 §3 category_id 连根拔掉（状态 / 重置 / 查询体）', () => {
  it('filters 不再有 category_id', () => {
    expect(VIEW).toContain("const filters = reactive<ArchiveQuery>({ keyword: '', year: undefined })")
    expect(VIEW).not.toContain('filters.category_id')
  })

  it('resetFilters 不再重置 category_id', () => {
    const start = VIEW.indexOf('function resetFilters(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).not.toContain('category_id')
    // 其余复位项仍在（别顺手砍多）
    expect(body).toContain('filters.keyword')
    expect(body).toContain('filters.year')
  })

  it('currentQuery 不传 category_id（筛没了还传键 = 镜像回退）', () => {
    const start = VIEW.indexOf('function currentQuery(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}\n', start))
    expect(body).not.toContain('category_id')
    expect(body).toContain('department_id')
  })
})

describe('Phase 214 §4 不伤及建档弹窗的「栏目」', () => {
  it('「不要表格」模式的 form.category_id 下拉还在（本次只动筛选栏）', () => {
    expect(VIEW).toContain('v-model="form.category_id"')
    // 栏目树数据源仍有人用（建档弹窗 / categoryHint），fetchCategoryTree 不许删
    expect(VIEW).toContain('fetchCategoryTree')
    expect(VIEW).toContain('categories.value = await fetchCategoryTree()')
  })
})

describe('Phase 214 §5 选完教研室列表跟着切（2026-11-18 用户反馈补丁）', () => {
  it('主栏教研室下拉挂 @change 自动重拉（只改值不拉数 = 本次修的 bug）', () => {
    expect(filterBar()).toContain('@change="onRoomFilterChange"')
  })

  it('onRoomFilterChange 回第 1 页再 load（级联清人后再查，避免恒查空）', () => {
    const start = VIEW.indexOf('async function onRoomFilterChange(')
    expect(start).toBeGreaterThan(-1)
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).toContain('page.value = 1')
    expect(body).toContain('nextTick()')
    expect(body).toContain('load()')
  })

  it('resetFilters 末尾也回第 1 页重拉（清空后列表跟着回全量）', () => {
    const start = VIEW.indexOf('function resetFilters(')
    const body = VIEW.slice(start, VIEW.indexOf('\n}', start))
    expect(body).toContain('page.value = 1')
    expect(body).toContain('load()')
  })
})
