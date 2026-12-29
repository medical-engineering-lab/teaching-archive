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
 * **Phase 244 起**（用户裁决「四个全合成一个『我的档案』」）：四个页签合并成一个列表，
 * 档案侧（本项目引入的这条数据源）仍是骨架，材料侧按 `archive_id` 挂上去 ——
 * 所以本文件钉的「数据源换没换、深链还认不认」两条依然有效，只是载体从页签换成了状态卡。
 *
 * 这里用「读源码钉结构」的口径（与 phase169 一致）：本组件是整页面板，挂载成本高，
 * 而这次要钉的是「数据源换没换、筛选登记没登记」，结构断言足够。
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

describe('Phase 210 §1 「分配给我的」数据源（Phase 244 合并后仍是档案侧主数据源）', () => {
  it('按「负责人 = 我 ∧ 项目档案」查 archive，而不是维护项', () => {
    expect(TABS).toContain('responsible_user_id: authStore.profile.id ?? undefined')
    expect(TABS).toContain("archive_type: 'PROJECT'")
    expect(TABS).toContain('searchArchives({')
    // 分页拉全（后端单页上限 100，教师名下可能上百条）
    expect(TABS).toContain('fetchAllPages((page, pageSize) =>')
  })

  it('订阅 `archives` 主题：主任改派后教师端能自动刷到', () => {
    const start = TABS.indexOf('const archivesQuery = defineRealtimeQuery')
    expect(start).toBeGreaterThan(-1)
    const body = TABS.slice(start, TABS.indexOf('\n)\n', start))
    expect(body).toContain("topics: ['archives']")
    expect(body).toContain('archives.value = rows')
  })

  it('待填报排最前（那才是要教师动手的），同桶内按档案 id 倒序', () => {
    expect(TABS).toContain('const BUCKET_ORDER')
    expect(TABS).toContain('todo: 0')
    expect(TABS).toContain("(b.archiveId ?? 0) - (a.archiveId ?? 0)")
  })
})

describe('Phase 210 §2 筛选与刷新链路（Phase 244 起是状态卡 + 深链映射）', () => {
  it('筛选态是「四桶 + all」，默认为 all（应报）', () => {
    expect(TABS).toContain("const statFilter = ref<'all' | ArchiveStatBucket>('all')")
  })

  it('旧深链白名单全部保留：assigned / pending / submitted / archived 都能落位', () => {
    expect(TABS).toContain("assigned: 'all'")
    expect(TABS).toContain("pending: 'todo'")
    expect(TABS).toContain("submitted: 'reviewing'")
    expect(TABS).toContain("archived: 'archived'")
  })

  it('点行落到「材料清单」；空态文案不再说「暂无需要你填报的档案」', () => {
    expect(TABS).toContain("emit('open-archive-tab', row.archiveId, 'content')")
    expect(TABS).toContain('当前没有要填报的档案')
  })

  it('刷新 / keep-alive 回来带上两条查询', () => {
    expect(TABS).toContain('archivesQuery.activate()')
    expect(TABS).toContain('archivesQuery.dispose()')
    expect(TABS).toContain('itemsQuery.activate()')
    expect(TABS).toContain('itemsQuery.dispose()')
    expect(TABS).toContain('archivesQuery.isStale() || itemsQuery.isStale()')
  })

  it('首次挂载两条数据源都拉（默认「应报」是合并视图，缺一条就少一半）', () => {
    // Phase 259 起 onMounted 是 async（要等「当前学年」解析完再定默认筛选）
    const start = TABS.indexOf('onMounted(async () => {')
    const body = TABS.slice(start, TABS.indexOf('\n})', start))
    expect(body).toContain('archivesQuery.activate()')
    expect(body).toContain('itemsQuery.activate()')
    expect(body).toContain('void reload()')
  })
})
