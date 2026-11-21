/**
 * Phase 210（2026-11-17）：教师端新增**「分配给我的」**页签。
 *
 * ```text
 * 场景  教研室主任把台账档案的负责人改成某位教师（= 分配 20 项）
 * 缺口  这些档案不是维护项，`listMyMaintenanceItems` 一条都列不出来 ——
 *       主任那边分配成功，教师界面上没有任何入口（只能等通知或深链）
 * 做法  第四个页签，数据源直接查 archive：负责人 = 我 ∧ 项目档案
 * ```
 *
 * 为什么不再并进前三个页签：那三个页签的数据是 `MaintenanceItem`（维护链路口径，
 * 带截止日 / 逾期 / 材料状态），项目档案是 `ArchiveRow` —— 字段与动作都不同，
 * 硬合并要么加一层适配、要么把两套状态语义搅在一起。
 *
 * 这里用「读源码钉结构」的口径（与 phase169 一致）：本组件是整页面板，挂载成本高，
 * 而这次要钉的是「数据源换没换、页签登记没登记」，结构断言足够。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  // 中文/空格路径下 `URL.pathname` 是百分号编码的，必须解码；CRLF 检出统一成 LF
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const TABS = source('./components/TeacherArchiveTabs.vue')

describe('Phase 210 §1 「分配给我的」数据源', () => {
  it('按「负责人 = 我 ∧ 项目档案」查 archive，而不是维护项', () => {
    expect(TABS).toContain('responsible_user_id: authStore.profile.id ?? undefined')
    expect(TABS).toContain("archive_type: 'PROJECT'")
    expect(TABS).toContain('searchArchives({')
    // 分页拉全（后端单页上限 100，教师名下可能上百条）
    expect(TABS).toContain('fetchAllPages((page, pageSize) =>')
  })

  it('订阅 `archives` 主题：主任改派后教师端能自动刷到', () => {
    const start = TABS.indexOf('const assignedQuery = defineRealtimeQuery')
    expect(start).toBeGreaterThan(-1)
    const body = TABS.slice(start, TABS.indexOf('\n)\n', start))
    expect(body).toContain("topics: ['archives']")
    expect(body).toContain('assignedRows.value = rows')
  })

  it('草稿排最前（那才是要教师动手的），其余按 id 倒序', () => {
    expect(TABS).toContain('const ASSIGNED_ORDER')
    expect(TABS).toContain("{ draft: 0, submitted: 1, archived: 2 }")
  })
})

describe('Phase 210 §2 页签登记与刷新链路', () => {
  it('`activeTab` 联合类型含 `assigned`，默认落在「档案填报」', () => {
    expect(TABS).toContain(
      "const activeTab = ref<'pending' | 'submitted' | 'archived' | 'assigned'>('assigned')",
    )
  })

  it('「档案填报」排第一，「维护档案」排第二（2026-11-18 用户裁决）', () => {
    const assigned = TABS.indexOf('<el-tab-pane name="assigned">')
    const pending = TABS.indexOf('<el-tab-pane name="pending">')
    expect(assigned).toBeGreaterThan(-1)
    expect(pending).toBeGreaterThan(-1)
    expect(assigned).toBeLessThan(pending)
    expect(TABS).toContain('档案填报')
    expect(TABS).toContain('维护档案')
  })

  it('`setTab` 白名单含 `assigned`（深链 / 父级切页签都能落到这个页签）', () => {
    expect(TABS).toContain("const TEACHER_TABS = ['pending', 'submitted', 'archived', 'assigned']")
    expect(TABS).toContain('if (!(TEACHER_TABS as readonly string[]).includes(tab)) return')
  })

  it('模板里确实有 `name="assigned"` 的页签，点卡片进「材料清单」', () => {
    expect(TABS).toContain('<el-tab-pane name="assigned">')
    expect(TABS).toContain("emit('open-archive-tab', row.id, 'content')")
    expect(TABS).toContain('暂无需要你填报的档案')
  })

  it('刷新 / 切回本页会带上这条查询（否则主任改派后看不到变化）', () => {
    expect(TABS).toContain("if (activeTab.value === 'assigned') {")
    expect(TABS).toContain('assignedQuery.ensureFresh()')
    expect(TABS).toContain('assignedQuery.activate()')
    expect(TABS).toContain('assignedQuery.dispose()')
  })

  it('首次挂载两条数据源都拉（默认在「档案填报」，切到「维护档案」不能是空列表）', () => {
    const start = TABS.indexOf('onMounted(() => {')
    const body = TABS.slice(start, TABS.indexOf('\n})', start))
    expect(body).toContain('itemsQuery.refresh({ force: true })')
    expect(body).toContain('assignedQuery.refresh({ force: true })')
  })
})
