/**
 * Phase 109：项目档案分桶判据统一到**档案状态**（`archive_status`）。
 *
 * 口径见 `docs/phase109-project-archive-bucket-and-item-status-sync.md`：
 *
 * - **病象**：项目档案 `archive.status = archived`，但材料 `item.status` 停在 `draft`
 *   （后端「归档后修改」三条终态路径曾漏同步）→ 该档案**同时**出现在「我维护中的档案」
 *   并从「已归档」漏掉。
 * - **修法**：`pendingRows` 的 PROJECT 分支与 `isArchivedRow` 都改按 `item.archive_status`
 *   判 —— 与维护档案（Phase 78 §2.1）**同源**，不再依赖会漂移的材料状态镜像。
 */
import { readFileSync } from 'node:fs'

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const push = vi.fn()
vi.mock('@/utils/currentAcademicYear', () => ({
  // Phase 259：首屏默认只看当前学年 —— 测试里固定成 2027（fixture 的学年），
  // 否则 jsdom 下 API 取不到会按 9 月兜底成 2026，行全被筛掉。
  resolveCurrentAcademicYear: async () => 2027,
  fallbackAcademicYear: () => 2027,
  pickCurrentStartYear: () => 2027,
}))

vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))

const mocks = vi.hoisted(() => ({
  listItems: vi.fn(
    async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
      items: [],
      total: 0,
    }),
  ),
  searchArchives: vi.fn(
    async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
      items: [],
      total: 0,
    }),
  ),
}))

vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: vi.fn(async () => ({ archive_id: 151, form_instance_id: null })),
  markMemberReady: vi.fn(async () => ({})),
  submitMaintenanceItem: vi.fn(async () => ({})),
  listProjectMembers: vi.fn(async () => []),
  listProjectAttachments: vi.fn(async () => ({ items: [], total: 0 })),
  uploadProjectAttachment: vi.fn(async () => ({})),
  deleteProjectAttachment: vi.fn(async () => ({})),
}))

vi.mock('@/utils/realtime', () => ({
  onRealtime: () => () => {},
  onRealtimeReady: () => () => {},
  debouncedRefresh: (refresh: () => void) => Object.assign(refresh, { cancel: () => {} }),
  startRealtime: vi.fn(),
  stopRealtime: vi.fn(),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 1 }, roles: ['TEACHER'], displayName: '张三' }),
}))

vi.mock('@/api/forms', () => ({ getFormInstance: vi.fn(async () => ({ id: 1 })) }))

vi.mock('@/api/archives', () => ({
  // Phase 244：教师端已合并成「我的档案」，档案侧是第二条数据源（本 spec 只喂材料行）
  searchArchives: mocks.searchArchives,
  revokeArchive: vi.fn(async () => ({})),
  discardDraftArchive: vi.fn(async () => ({})),
  createArchivePreviewTicket: vi.fn(async () => ({ pending: false, content_url: 'x' })),
  downloadArchive: vi.fn(async () => new Blob(['x'])),
  listArchiveAttachments: vi.fn(async () => []),
  // Phase 141：挂载时先清本人残留的手工草稿（本 spec 不校验它，只需模块能解析）
  discardStaleDrafts: vi.fn(async () => ({ discarded: 0, skipped: 0 })),
}))

import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'

/** 源码审查：先剥掉注释，避免自家注释里的旧写法把 `not.toContain` 误命中。 */
function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  const raw = readFileSync(filePath, 'utf-8')
  return raw
    .replace(/\/\*[\s\S]*?\*\//g, '') // 块注释（含 script 顶部 JSDoc）
    .replace(/^\s*\/\/.*$/gm, '') // 行注释
}

const STUBS = {
  'el-table-column': { props: ['label'], template: '<div class="col-stub">{{ label }}</div>' },
}

/** 一条项目档案材料行（`status` 是材料状态 = `archive_status` 的镜像）。 */
function projectItem(over: Record<string, unknown> = {}) {
  return {
    id: 755,
    year: 2027,
    term: 0,
    status: 'draft',
    assignment_id: null,
    form_id: 7,
    form_version_id: 33,
    entry_id: null,
    user_id: 3,
    deadline: null,
    submitted_at: null,
    reviewed_at: null,
    reject_reason: null,
    archive_id: 519,
    archive_type: 'PROJECT',
    archive_status: 'archived',
    member_id: null,
    form_instance_id: null,
    remark: null,
    due_soon: false,
    overdue: false,
    form_no: 'F1',
    form_name: '教学活动',
    entry_code: 'S1-1',
    entries: [],
    current_entry_id: 755,
    ...over,
  }
}

async function ready(items: Record<string, unknown>[]) {
  mocks.listItems.mockResolvedValueOnce({ items, total: items.length })
  const wrapper = mount(TeacherArchiveTabs, {
    attachTo: document.body,
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
  await vi.waitFor(() => {
    const vm = wrapper.vm as unknown as { items: unknown[] }
    expect(vm.items.length).toBe(items.length)
  })
  return wrapper
}

function rowsOf(wrapper: ReturnType<typeof mount>) {
  return (
    wrapper.vm as unknown as {
      mergedRows: Array<{ bucket: string; archiveId: number | null; itemId: number | null }>
    }
  ).mergedRows
}

beforeEach(() => {
  mocks.listItems.mockClear()
  mocks.searchArchives.mockClear()
})

describe('Phase 244/245 取代 Phase 109 §2.2：分桶判据收敛到唯一真源', () => {
  const code = source('./components/TeacherArchiveTabs.vue')
  // Phase 245：合并 + 分桶整体搬到 `utils/myArchives.ts`，工作台与档案中心共用
  const merge = source('./utils/myArchives.ts')
  const tool = source('./utils/maintenanceStatus.ts')

  it('两条构建分支（档案骨架 / 材料兜底）都调 resolveArchiveStatBucket', () => {
    expect(merge).toContain('resolveArchiveStatBucket({')
    expect(merge.match(/resolveArchiveStatBucket\(\{/g)?.length).toBe(2)
    // 两处都把后端下发的档案最新状态传进去 —— 它就是漂移时唯一可信的那一列
    expect(merge.match(/archiveLiveStatus: item\??\.archive_status/g)?.length).toBe(2)
    // 组件自己不再算，只调共享函数
    expect(code).toContain('buildMyArchiveRows(archives.value, items.value)')
    expect(code).not.toContain('resolveArchiveStatBucket(')
  })

  it('判据本身：档案级优先于材料级（旧错位就是只看材料状态造成的）', () => {
    // 归档：live 与 material 任一为 archived 都算，live 排在最前
    expect(tool).toContain("if (live === 'archived' || material === 'archived' || archive === 'archived')")
    // 合并层不再拿原始状态自己比对归档（两边漂移的源头）；只允许比对已算好的桶名
    expect(merge).not.toContain("item.status === 'archived'")
    expect(merge).not.toContain("item.archive_status === 'archived'")
    expect(merge).not.toContain("archive.status === 'archived'")
  })
})

describe('Phase 244 取代 Phase 109 §2.2 行为：漂移数据分桶正确', () => {
  it('① 已归档档案 + 材料停在 draft（线上 519 的形态）→ 只进「已归档」', async () => {
    const wrapper = await ready([
      projectItem({ id: 755, status: 'draft', archive_status: 'archived' }),
      projectItem({ id: 756, status: 'draft', archive_status: 'archived' }),
    ])

    expect(rowsOf(wrapper).map((row) => row.bucket)).toEqual(['archived', 'archived'])
  })

  it('② 回归：真正在改的项目档案（archive_status=draft）仍进「待填报」', async () => {
    const wrapper = await ready([projectItem({ id: 755, status: 'draft', archive_status: 'draft' })])

    const rows = rowsOf(wrapper)
    expect(rows.map((row) => row.bucket)).toEqual(['todo'])
    expect(rows[0].archiveId).toBe(519)
  })

  it('③ 回归：已提交的项目档案只进「审核中」（不进待填报）', async () => {
    const wrapper = await ready([
      projectItem({ id: 755, status: 'submitted', archive_status: 'submitted' }),
    ])

    expect(rowsOf(wrapper).map((row) => row.bucket)).toEqual(['reviewing'])
  })

  it('④ 回落：archive_status 缺失（老数据 / 未下发）→ 不误判归档，仍在「待填报」', async () => {
    const item = projectItem({ id: 755, status: 'draft' })
    delete (item as Record<string, unknown>).archive_status
    const wrapper = await ready([item])

    expect(rowsOf(wrapper).map((row) => row.bucket)).toEqual(['todo'])
  })
})
