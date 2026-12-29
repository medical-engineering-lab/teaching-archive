import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

/**
 * Phase 233（2026-11-20 用户裁决）：项目中心新增「当期档案」。
 *
 * 用户原话：
 *
 * > 保留催办，教研室主任主任和院系管理员、超级管理员在项目中心中-当期档案中
 * > 应该看到所有当期档案的进展，不同管理员看到的范围不一样
 *
 * 三条要钉住的东西：
 * 1. 页签给**三个管理角色**（`isAdmin || isSuper`），教师没有；
 * 2. **范围不由前端筛** —— 只传 `year`，其余靠后端 `data_scope`；
 * 3. 催办走 `POST /archives/remind`（按档案 id），**不是**任务项催办
 *    （台账档案的 `task_item_id` 为空，按任务项催会整批 404）。
 */

const PANEL = readFileSync('src/components/CurrentYearArchivesPanel.vue', 'utf8').replace(
  /\r\n/g,
  '\n',
)
const TASK_CENTER = readFileSync('src/views/TaskCenterView.vue', 'utf8').replace(/\r\n/g, '\n')
const API = readFileSync('src/api/archives.ts', 'utf8').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

describe('当期档案：页签与角色（Phase 233）', () => {
  it('页签给 教研室 / 学院 / 超管，教师看不到', () => {
    expect(TASK_CENTER).toContain(
      "const canCurrentYear = computed(() => isAdmin.value || authStore.profile.isSuper === true)",
    )
    expect(TASK_CENTER).toContain('<el-tab-pane v-if="canCurrentYear" name="current-year">')
    expect(slice(TASK_CENTER, 'const availableTabs', 420)).toContain(
      "if (canCurrentYear.value) names.push('current-year')",
    )
  })

  it('当期 = 当前学年（is_current），不按自然年猜', () => {
    expect(PANEL).toContain('useCurrentAcademicYear')
    expect(PANEL).toContain('startYear.value')
    expect(PANEL).not.toContain('new Date().getFullYear()')
  })

  it('范围不前端筛：只传 year，不传 department_id / college_id', () => {
    const body = slice(PANEL, 'await searchArchives({', 200)
    expect(body).toContain('year')
    expect(body).not.toContain('department_id')
    expect(body).not.toContain('college_id')
  })

  it('分页拉全量（后端 page_size 上限 100）', () => {
    expect(PANEL).toContain('const PAGE_SIZE = 100')
    expect(slice(PANEL, 'async function fetchAll', 600)).toContain('all.length >= data.total')
  })
})

describe('当期档案：催办（Phase 233）', () => {
  it('催办走 `POST /archives/remind`，不是任务项催办', () => {
    expect(API).toContain("'/archives/remind'")
    expect(API).toContain('export async function remindArchives')
    expect(PANEL).toContain('remindArchives(')
    expect(PANEL).not.toContain('remindTaskItems')
  })

  it('可催办的判据 = 草稿 + 已分配 + 有负责人（已归档 / 审核中不催）', () => {
    const body = slice(PANEL, 'function remindable', 260)
    expect(body).toContain("row.status === 'draft'")
    expect(body).toContain("row.assign_status !== 'unassigned'")
    expect(body).toContain('responsible_user_id')
    // 权限位在 `canRemind`（与后端 `task:manage` 同一码）
    expect(slice(PANEL, 'const canRemind', 120)).toContain("hasPermission('task:manage')")
  })

  it('催办只剩**顶部全量**一个入口（2026-12-01 用户裁决推翻原来的三粒度）', () => {
    expect(PANEL).toContain('@click="remindAll"')
    expect(PANEL).toContain(':loading="remindingAll"')
    // 分组标题与行内的「催办」都已下线
    expect(PANEL).not.toContain('remindRow')
    expect(PANEL).not.toContain('remindGroup')
    expect(PANEL).not.toContain('groupRemindableCount')
    expect(PANEL).not.toContain('isReminding')
  })
})

describe('当期档案：进展口径', () => {
  it('汇总 = 应报 / 已归档 / 审核中 / 待填报 / 未分配 + 完成率', () => {
    for (const label of ['应报', '已归档', '审核中', '待填报', '未分配', '完成率']) {
      expect(PANEL, `缺少 ${label}`).toContain(label)
    }
  })

  it('完成率 = 已归档 / (已归档 + 审核中 + 草稿)，已撤销不计入分母', () => {
    const body = slice(PANEL, 'function doneRate', 180)
    expect(body).toContain('bucket.archived + bucket.submitted + bucket.draft')
  })

  it('按教研室分组，未完成的排前面；**默认全部收起**（2026-12-03 用户口径）', () => {
    expect(PANEL).toContain('department_name')
    expect(slice(PANEL, 'const groups = computed', 700)).toContain('pendingOf(b) - pendingOf(a)')
    // 改前是「有未完成的展开、100% 的收起」；现在反过来：只存展开的 key，初始为空 = 全收起
    expect(PANEL).toContain('const expandedKeys = ref<string[]>([])')
    expect(slice(PANEL, 'function isExpanded', 120)).toContain('expandedKeys.value.includes(group.key)')
    // 那条"按完成率自动折"的 watch 已删除（默认全收起后它会把用户展开的组又收回去）
    expect(PANEL).not.toContain('watch(groups')
  })
})
