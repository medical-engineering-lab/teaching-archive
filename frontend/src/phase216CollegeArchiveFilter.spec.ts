/**
 * Phase 216（用户 2026-11-18 交办）：档案中心筛选栏「教研室」下拉要包含**院系档案**。
 *
 * 用户原话：「下拉列表中应该包括院系档案，档案类型是一样的」—— 贴的截图里
 * 「教研室」下拉只有 计算机应用教研室 / 信息系统教研室 / 学生部门 三项。
 *
 * 问题：院系级档案挂在**学院层级**（`archive.department_id === college_id`，
 * 与详情抽屉的「院系级公共池」标记同一判据），而 `/rooms` 只返回 ROOM 类型，
 * 所以这 5 份在下拉里没有入口 —— 只有「全部」时才混在列表里，翻页才找得到。
 * 它们与台账档案同类型、同状态机，理应被同一个下拉收敛。
 *
 * 实现：下拉拆成两组 `el-option-group`：「院系档案」（候选 `collegeArchiveOptions` ←
 * `/colleges`，学院管理员只有本院、超管全部）与「教研室」（候选 `allRooms`）。
 * 两组的值都灌进 `advanced.department_id`，仍是**同一处绑定**（Phase 145 §0 禁止第二套组织下拉）。
 *
 * ⚠️ 关键前提（本 spec 跨端钉住）：后端 `department_id` 必须是**等值**匹配，
 * 传学院 id 才不会把下属教研室的 81+81 份一起带出来。若哪天改成「含下级」，
 * 这里的选择语义就错了 —— 所以直接读 backend 的仓储源码断言。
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

function raw(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

const VIEW = source('./views/ArchivesView.vue')

/** 主筛选栏 = `load()` 那个 el-form（到它自己的 `</el-form>` 为止）。 */
function filterBar(): string {
  const start = VIEW.indexOf('<el-form :inline="true" @submit.prevent="load()">')
  expect(start).toBeGreaterThan(-1)
  const end = VIEW.indexOf('</el-form>', start)
  return VIEW.slice(start, end)
}

describe('Phase 216 §1 下拉补「院系档案」一组', () => {
  const bar = filterBar()

  it('下拉拆成两组 option-group：院系档案 + 教研室', () => {
    expect(bar).toContain('el-option-group')
    expect(bar).toContain('label="院系档案"')
    expect(bar).toContain('label="教研室"')
    // 两组各一处 el-option-group（多一处说明又塞了别的分组）
    expect(countOf(bar, '<el-option-group')).toBe(2)
  })

  it('院系档案组候选是 collegeArchiveOptions（学院列表），不是 allRooms', () => {
    const groupStart = bar.indexOf('label="院系档案"')
    const groupEnd = bar.indexOf('</el-option-group>', groupStart)
    const group = bar.slice(groupStart, groupEnd)
    expect(group).toContain('v-for="item in collegeArchiveOptions"')
    expect(group).not.toContain('allRooms')
  })

  it('教研室组仍在，候选仍是 allRooms（Phase 214 语义不退化）', () => {
    const groupStart = bar.indexOf('<el-option-group label="教研室"')
    expect(groupStart).toBeGreaterThan(-1)
    const groupEnd = bar.indexOf('</el-option-group>', groupStart)
    const group = bar.slice(groupStart, groupEnd)
    expect(group).toContain('v-for="item in allRooms"')
  })

  it('两组都用 `college-` 前缀做 key，避免与教研室 id 撞 key', () => {
    expect(bar).toContain(':key="`college-${item.id}`"')
  })

  it('院系档案组空候选时不渲染空分组（v-if 兜底）', () => {
    const groupStart = bar.indexOf('label="院系档案"')
    const line = bar.slice(Math.max(0, groupStart - 120), groupStart)
    expect(line).toContain('v-if="collegeArchiveOptions.length"')
  })

  it('字段名不再叫「教研室」（Phase 217：这一格已能筛院系）', () => {
    // 加了院系档案组之后，字段名仍写「教研室」会让「医学信息学系」挂在「全部教研室」下面，
    // 自相矛盾 —— 改名「归属」，placeholder 同步。
    expect(bar).toContain('label="归属"')
    expect(bar).not.toContain('<el-form-item v-if="showField(\'department\')" label="教研室">')
    expect(bar).toContain('placeholder="全部归属"')
  })
})

describe('Phase 216 §2 仍是同一处组织绑定（不给第二套下拉）', () => {
  it('全视图恰好一个 advanced.department_id 绑定', () => {
    expect(countOf(VIEW, 'v-model="advanced.department_id"')).toBe(1)
  })

  it('collegeArchiveOptions 来源于 colleges（/colleges 已按数据范围收窄）', () => {
    expect(VIEW).toContain('const collegeArchiveOptions = computed(() => colleges.value)')
  })

  it('选完院系档案也走同一个 @change 自动重拉', () => {
    const bar = filterBar()
    expect(bar).toContain('@change="onRoomFilterChange"')
  })
})

describe('Phase 216 §3 跨端前提：后端 department_id 是等值匹配', () => {
  const REPO = raw('../../backend/app/repositories/archive_repository.py')

  it('archive_repository 用 `Archive.department_id == department_id` 等值过滤', () => {
    expect(REPO).toContain('stmt = stmt.where(Archive.department_id == department_id)')
  })

  it('该过滤不是「含下级」展开（出现 in_ / 递归即说明语义变了）', () => {
    const idx = REPO.indexOf('stmt = stmt.where(Archive.department_id == department_id)')
    expect(idx).toBeGreaterThan(-1)
    // 同一行不得出现 in_ / subquery / descendants
    const line = REPO.slice(REPO.lastIndexOf('\n', idx) + 1, REPO.indexOf('\n', idx))
    expect(line).not.toContain('in_')
    expect(line).not.toContain('descendant')
  })
})
