/**
 * Phase 35：教师档案中心顶部的「手动上传」按钮必须通知父组件打开上传弹窗
 * （**不复制第二套上传逻辑**，弹窗本体在 ArchivesView 根级）。
 *
 * 纯组件测试：把维护链路 API 与 router 打桩，只验证按钮存在 + emit。
 */
import { readFileSync } from 'node:fs'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import { resetRealtimeQueries } from '@/utils/realtimeQueries'

const push = vi.fn()
vi.mock('vue-router', () => ({
  useRouter: () => ({ push }),
}))

const mocks = vi.hoisted(() => ({
  listItems: vi.fn(
    async (): Promise<{ items: Record<string, unknown>[]; total: number }> => ({
      items: [],
      total: 0,
    }),
  ),
  // Phase 87 §2.5：孤儿项按需补建档案（默认返回已建好）
  ensureArchive: vi.fn(
    async (_itemId: number): Promise<Record<string, unknown>> => ({
      archive_id: 151,
      form_instance_id: 187,
      created: true,
    }),
  ),
  // Phase 141：进「我的档案」先清本人残留的手工草稿（默认清 0 条）
  discardStale: vi.fn(
    async (): Promise<{ discarded: number; skipped: number }> => ({ discarded: 0, skipped: 0 }),
  ),
  /** 调用顺序：`discard`=自动清理、`load`=拉列表 —— 清理必须在拉列表**之前**。 */
  order: [] as string[],
  notifyError: vi.fn(),
}))

vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: mocks.ensureArchive,
  markMemberReady: vi.fn(async () => ({})),
  submitMaintenanceItem: vi.fn(async () => ({})),
  // Phase 47：成员附件通道（本 spec 不触发，仅保证模块解析）
  listProjectMembers: vi.fn(async () => []),
  listProjectAttachments: vi.fn(async () => ({ items: [], total: 0 })),
  uploadProjectAttachment: vi.fn(async () => ({})),
  deleteProjectAttachment: vi.fn(async () => ({})),
}))

/** Phase 60：捕获订阅回调，验证「收到档案事件 → 重拉当前页签」。 */
const rt = vi.hoisted(() => ({
  topics: {} as Record<string, () => void>,
  ready: [] as (() => void)[],
}))

vi.mock('@/utils/realtime', () => ({
  onRealtime: (topic: string, handler: () => void) => {
    rt.topics[topic] = handler
    return () => {
      delete rt.topics[topic]
    }
  },
  onRealtimeReady: (handler: () => void) => {
    rt.ready.push(handler)
    return () => {}
  },
  debouncedRefresh: (refresh: () => void) => Object.assign(refresh, { cancel: () => {} }),
  startRealtime: vi.fn(),
  stopRealtime: vi.fn(),
}))

// Phase 47：组件用到登录态（判断是否项目负责人）→ 打桩，避免测试需要 pinia
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 1 }, roles: ['TEACHER'] }),
}))

vi.mock('@/api/forms', () => ({
  getFormInstance: vi.fn(async () => ({ id: 1 })),
}))

// Phase 141：`loadMyReviewers` 会真发 HTTP（失败时 axios 拦截器会弹「请求失败」），
// 与本 spec 无关且会污染「清理失败静默」的断言 —— 打桩掉，顺带去掉测试里的网络抖动。
vi.mock('@/api/business', () => ({
  fetchMyReviewers: vi.fn(async () => ({ has_reviewer: true })),
}))

vi.mock('@/api/archives', () => ({
  createArchivePreviewTicket: vi.fn(async () => ({ pending: false, content_url: 'x' })),
  downloadArchive: vi.fn(async () => new Blob(['x'])),
  listArchiveAttachments: vi.fn(async () => []),
  // Phase 141：进「我的档案」即清本人残留手工草稿
  discardStaleDrafts: mocks.discardStale,
}))

// Phase 141：清理**失败静默**（不弹错）—— 用桩替换真 ElMessage
vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))

import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'

/**
 * 只把「带作用域插槽、脱离 el-table 会拿不到 row」的元素替换成空壳，
 * 其余（含 el-button，用来找「手动上传」按钮）保留真实实现。
 */
// 只把「脱离 el-table 会拿不到 row 的作用域插槽」替换成空壳，
// 其余（el-button 等）装真 ElementPlus，按钮才渲染成可点触发的 <button>。
const STUBS = {
  // 渲染 label，便于断言列（默认插槽不渲染，行内按钮由导出函数单测）
  'el-table-column': { props: ['label'], template: '<div class="col-stub">{{ label }}</div>' },
}

function factory() {
  return mount(TeacherArchiveTabs, {
    attachTo: document.body,
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
}

beforeEach(() => {
  mocks.listItems.mockClear()
  mocks.ensureArchive.mockClear()
  mocks.discardStale.mockClear()
  mocks.notifyError.mockClear()
  mocks.order.length = 0
  // Phase 141：两处调用各自记一笔，用来钉「先清理、后拉列表」的顺序
  mocks.discardStale.mockImplementation(async () => {
    mocks.order.push('discard')
    return { discarded: 0, skipped: 0 }
  })
  mocks.listItems.mockImplementation(async () => {
    mocks.order.push('load')
    return { items: [], total: 0 }
  })
  rt.topics = {}
  rt.ready = []
  // Phase 161：订阅改由 `utils/realtimeQueries` 统一做（模块单例，一个主题全局一条）。
  // 不清空的话第二件用例挂载时「已经有了」→ 不再调 `onRealtime` → `rt.topics` 里没有记录。
  resetRealtimeQueries()
})

describe('TeacherArchiveTabs 手动上传入口', () => {
  it('顶部有「手动上传」按钮，点击 emit open-upload', async () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('button').filter((b) => b.text().includes('手动上传'))
    expect(buttons.length).toBe(1)
    expect(wrapper.text()).toContain('我的档案')

    await buttons[0].trigger('click')
    expect(wrapper.emitted('open-upload')).toBeTruthy()
    expect(wrapper.emitted('open-upload')).toHaveLength(1)
  })

  it('emit 不带额外参数（由父组件决定是否预填组织与负责人）', async () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('button').filter((b) => b.text().includes('手动上传'))
    await buttons[0].trigger('click')
    const payload = wrapper.emitted('open-upload')?.[0]
    expect(payload).toEqual([])
  })
})

describe('TeacherArchiveTabs 卡片内容（2026-10-05 需求 / Phase 152 卡片化）', () => {
  /** 一条维护档案材料行（卡片化后用于验证标题 / 第二行 meta）。 */
  function pendingItem(over: Record<string, unknown> = {}) {
    return {
      id: 701,
      year: 2026,
      term: 0,
      status: 'draft',
      assignment_id: null,
      form_id: 7,
      form_version_id: 33,
      entry_id: null,
      user_id: 9,
      deadline: null,
      submitted_at: null,
      reviewed_at: null,
      reject_reason: null,
      archive_id: 151,
      archive_type: 'MAINTENANCE',
      member_id: null,
      form_instance_id: 187,
      remark: null,
      due_soon: false,
      overdue: false,
      form_no: 'F1',
      form_name: '教学活动',
      entry_code: 'S1-1',
      entries: [],
      current_entry_id: 701,
      project_name: '课程建设项目',
      owner_name: '王小明',
      initiator_name: '张立项',
      initiator_role: 'COLLEGE_ADMIN',
      ...over,
    }
  }

  it('三个页签都以卡片展示档案名，恒为空的「表号」不再出现', async () => {
    mocks.listItems.mockResolvedValue({ items: [pendingItem()], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('S1-1 教学活动'))
    expect(wrapper.text()).not.toContain('表号')
    expect(wrapper.findAll('.archive-row').length).toBe(1)
  })

  it('Phase 87 §2.1：卡片第二行有「立项人」，且没有「要求」/「选填」', async () => {
    mocks.listItems.mockResolvedValue({ items: [pendingItem()], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => expect(wrapper.text()).toContain('立项人：张立项'))
    expect(wrapper.text()).not.toContain('要求')
    expect(wrapper.text()).not.toContain('选填')
  })

  // 2026-10-13 用户裁决：原「有在线表格的行不再重复给「提交」；仅附件行保留」
  // 用的分发改由「档案详情抽屉主操作」承担，列表侧的三个绑定已整体删除。
  it('⚠️ 2026-10-13 用户裁决：列表行内不再有「提交 / 标记完成」入口', () => {
    const wrapper = factory()
    // 防复活：行内按钮若回流，这里立刻变红
    const labels = wrapper.findAll('button').map((b) => b.text().trim())
    expect(labels).not.toContain('提交')
    expect(labels).not.toContain('标记完成')
  })
})

describe('TeacherArchiveTabs 保留教师档案中心三页签', () => {
  it('入口区与 tabs 容器都在（我维护中的档案 / 已提交 / 已归档三页签不回流成全量档案中心）', () => {
    const wrapper = factory()
    expect(wrapper.find('.teacher-archive-head').exists()).toBe(true)
    expect(wrapper.find('.teacher-archive').exists()).toBe(true)
  })
})

describe('TeacherArchiveTabs 逻辑档案一行聚合（Phase 64）', () => {
  it('同一 archive_id 的 2026 / 2027 年度记录合并成一行，年度可切换', async () => {
    const entries = [
      { id: 701, year: 2026, term: 0, status: 'draft', revision_count: 2, current_revision_no: 2 },
      { id: 702, year: 2027, term: 0, status: 'finalized', revision_count: 1, current_revision_no: 1 },
    ]
    const base = {
      assignment_id: null,
      form_id: 7,
      form_version_id: 33,
      entry_id: null,
      user_id: 9,
      term: 0,
      deadline: null,
      submitted_at: null,
      reviewed_at: null,
      reject_reason: null,
      archive_id: 151,
      archive_type: 'MAINTENANCE',
      member_id: null,
      form_instance_id: null,
      remark: null,
      due_soon: false,
      overdue: false,
      form_no: 'F1',
      form_name: '教学活动',
      entry_code: 'S1-1',
      entries,
      current_entry_id: 701,
    }
    mocks.listItems.mockResolvedValueOnce({
      items: [
        { ...base, id: 701, year: 2026, status: 'draft' },
        { ...base, id: 702, year: 2027, status: 'finalized' },
      ],
      total: 2,
    })

    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (
        wrapper.vm as unknown as { pendingRows: Array<{ entries: unknown[] }> }
      ).pendingRows
      expect(rows.length).toBe(1)
    })

    // 一行 = 一个逻辑档案：2026 / 2027 不再各占一行
    const vm = wrapper.vm as unknown as {
      pendingRows: Array<{ key: string; item: { form_name: string | null } }>
      entryYearsText: (view: unknown) => string
      rowStatus: (view: unknown) => string
    }
    expect(vm.pendingRows[0].key).toBe('a151')
    // Phase 72：材料列文案 —— 材料份数（不再按年展示）
    expect(vm.entryYearsText(vm.pendingRows[0])).toBe('材料 2 份')
    // 代表行取「填报中」的那条（2026）
    expect(vm.rowStatus(vm.pendingRows[0])).toBe('draft')
  })
})

describe('TeacherArchiveTabs 已作废材料不显示（2026-10-06 修复）', () => {
  it('cancelled 的维护材料不进「我维护中的档案」，draft 的仍在', async () => {
    const base = {
      assignment_id: null,
      form_id: 7,
      form_version_id: 33,
      entry_id: null,
      user_id: 9,
      term: 0,
      deadline: null,
      submitted_at: null,
      reviewed_at: null,
      reject_reason: null,
      archive_id: 300,
      archive_type: 'MAINTENANCE',
      member_id: null,
      form_instance_id: null,
      remark: null,
      due_soon: false,
      overdue: false,
      form_no: 'F1',
      form_name: '教学活动',
      entry_code: 'S1-1',
      entries: [],
      current_entry_id: null,
    }
    mocks.listItems.mockResolvedValueOnce({
      items: [
        { ...base, id: 801, year: 2026, status: 'draft' },
        // 已作废：不能出现在「我维护中的档案」（作废 ≠ 待办）
        { ...base, id: 802, year: 2026, status: 'cancelled' },
      ],
      total: 2,
    })

    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (
        wrapper.vm as unknown as { pendingRows: Array<{ years: unknown[] }> }
      ).pendingRows
      expect(rows.length).toBe(1)
    })

    const vm = wrapper.vm as unknown as {
      pendingRows: Array<{ years: Array<{ id: number; status: string }> }>
    }
    expect(vm.pendingRows[0].years.map((y) => y.id)).toEqual([801])
    expect(vm.pendingRows[0].years.every((y) => y.status !== 'cancelled')).toBe(true)
  })
})

describe('TeacherArchiveTabs 实时刷新（Phase 60 / P1-1）', () => {
  it('订阅 archives 主题，收到事件后重拉当前页签；重连时补拉', async () => {
    factory()
    await vi.waitFor(() => expect(mocks.listItems).toHaveBeenCalled())
    await vi.waitFor(() => expect(rt.topics.archives).toBeTruthy())

    mocks.listItems.mockClear()
    rt.topics.archives()
    await vi.waitFor(() => expect(mocks.listItems).toHaveBeenCalled())

    mocks.listItems.mockClear()
    // 首次 ready = 刚连上：不补拉；第二次 = 重连才补拉
    rt.ready.forEach((handler) => handler())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(mocks.listItems).not.toHaveBeenCalled()

    rt.ready.forEach((handler) => handler())
    await vi.waitFor(() => expect(mocks.listItems).toHaveBeenCalled())
  })
})

describe('TeacherArchiveTabs 已归档行：删预览、详情升级为档案抽屉（Phase 71 §4.1）', () => {
  /** 造一条已归档行（archive_id 可控）。 */
  function archivedItem(archiveId: number | null) {
    return {
      id: 901, year: 2026, term: 0, status: 'archived', revision_count: 1,
      current_revision_no: 1, assignment_id: null, form_id: 7, form_version_id: 33,
      entry_id: null, user_id: 9, deadline: null, submitted_at: '2026-10-01',
      reviewed_at: '2026-10-02', reject_reason: null, archive_id: archiveId,
      // Phase 109：分桶改按**档案状态**判 → 项目档案夹具必须给 archive_status
      // （否则「已归档」页签收不到它）。行为有意变更 → 显式补字段，不改断言方向。
      archive_type: 'PROJECT', archive_status: 'archived', member_id: null, form_instance_id: null,
      remark: null, due_soon: false, overdue: false, form_no: 'F1',
      form_name: '教学活动', entry_code: 'S1-1', entries: [], current_entry_id: null,
    }
  }

  it('① 已归档行不再有「预览」入口（onPreview 已删，票据 API 依赖一并摘除）', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [archivedItem(151)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { archivedRows: unknown[] }).archivedRows
      expect(rows.length).toBe(1)
    })
    const vm = wrapper.vm as unknown as { onPreview?: unknown }
    // Phase 71 §4.1：预览入口整体删除（归档内容统一走档案详情抽屉的 PDF 查看器）
    expect(vm.onPreview).toBeUndefined()
    expect(wrapper.text()).not.toContain('预览')
  })

  it('② 点「详情」emit (open-archive-tab, archive_id, overview)；档案未生成只提示不 emit', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [archivedItem(151)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { archivedRows: unknown[] }).archivedRows
      expect(rows.length).toBe(1)
    })
    const vm = wrapper.vm as unknown as {
      openArchivedDetail: (row: { archive_id: number | null }) => void
    }

    vm.openArchivedDetail({ archive_id: 151 })
    const emitted = wrapper.emitted('open-archive-tab')
    expect(emitted).toBeTruthy()
    expect(emitted?.[0]).toEqual([151, 'overview'])

    // 档案尚未生成 → 只警告，不上抛
    vm.openArchivedDetail({ archive_id: null })
    expect(wrapper.emitted('open-archive-tab')).toHaveLength(1)
  })

  it('③ ⚠️ 2026-10-13 推翻：维护项详情弹窗已整块退役 —— 「查看」并入行点击上抛档案抽屉', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [archivedItem(151)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { archivedRows: unknown[] }).archivedRows
      expect(rows.length).toBe(1)
    })
    const vm = wrapper.vm as unknown as Record<string, unknown>
    // 旧入口（维护项详情弹窗）已不存在
    expect(vm.openDetail).toBeUndefined()
    expect(vm.detailVisible).toBeUndefined()
    // 取而代之：行点击 → 同一份档案详情抽屉
    expect(typeof vm.openArchivedDetail).toBe('function')
    const openArchivedDetail = vm.openArchivedDetail as (row: { archive_id: number }) => void
    openArchivedDetail({ archive_id: 151 })
    expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([151, 'overview'])
  })
})

describe('TeacherArchiveTabs 材料列直开详情抽屉（Phase 73 补丁 2）', () => {
  /** 造一条维护档案行（`archive_id` 可控）。 */
  function maintenanceItem(archiveId: number | null) {
    return {
      id: 951, year: 2026, term: 0, status: 'draft', revision_count: 2,
      current_revision_no: 2, assignment_id: null, form_id: 7, form_version_id: 33,
      entry_id: null, user_id: 9, deadline: null, submitted_at: null,
      reviewed_at: null, reject_reason: null, archive_id: archiveId,
      archive_type: 'MAINTENANCE', member_id: null, form_instance_id: 187,
      remark: null, due_soon: false, overdue: false, form_no: 'F1',
      form_name: '教学活动', entry_code: 'S1-1',
      entries: [{ id: 951, year: 2026, term: 0, status: 'draft', revision_count: 2, current_revision_no: 2 }],
      current_entry_id: 951,
    }
  }

  it('① 「材料 / 提交记录」→ emit (open-archive-tab, archive_id, content)，不再弹「年度记录」对话框', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [maintenanceItem(151)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })
    const vm = wrapper.vm as unknown as {
      openMaterialTab: (view: unknown) => Promise<void>
    }

    // 直接落到详情抽屉的「材料清单」页签（材料列表只有详情抽屉那一份）
    await vm.openMaterialTab({ archive_id: 151 })
    const emitted = wrapper.emitted('open-archive-tab')
    expect(emitted).toBeTruthy()
    expect(emitted?.[0]).toEqual([151, 'content'])
    // 已有 archive_id → 不触发补建
    expect(mocks.ensureArchive).not.toHaveBeenCalled()

    // Phase 87 §2.5：孤儿行（archive_id=null）→ **先补建再进详情**（不再只提示、不再置灰）
    mocks.ensureArchive.mockResolvedValueOnce({
      archive_id: 152,
      form_instance_id: 288,
      created: true,
    })
    await vm.openMaterialTab({ archive_id: null, item: { id: 951 } })
    expect(mocks.ensureArchive).toHaveBeenCalledWith(951)
    const all = wrapper.emitted('open-archive-tab')
    expect(all).toHaveLength(2)
    expect(all?.[1]).toEqual([152, 'content'])
  })

  it('①-b 补建后 archive_id 仍为空 → 只警告，不上抛（不静默当成功）', async () => {
    mocks.listItems.mockResolvedValue({ items: [maintenanceItem(null)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })
    mocks.ensureArchive.mockResolvedValueOnce({
      archive_id: null,
      form_instance_id: null,
      created: false,
    })
    const vm = wrapper.vm as unknown as {
      openMaterialTab: (view: unknown) => Promise<void>
    }
    await vm.openMaterialTab({ archive_id: null, item: { id: 951 } })
    expect(wrapper.emitted('open-archive-tab')).toBeFalsy()
  })

  it('② 弹窗外壳已下线：openEntries / entryPanelVisible / openEntryTab 全部移除', () => {
    const wrapper = factory()
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.openEntries).toBeUndefined()
    expect(vm.openEntryTab).toBeUndefined()
    expect(vm.entryPanelVisible).toBeUndefined()
    expect(vm.entryPanelArchiveId).toBeUndefined()
    // 取而代之的是直开抽屉的入口
    expect(typeof vm.openMaterialTab).toBe('function')
    // 「年度记录」对话框文案不再出现在列表页
    expect(wrapper.text()).not.toContain('年度记录')
  })

  it('③ ⚠️ 2026-10-13 推翻：维护项详情弹窗已退役 —— 「我维护中的档案」行直开档案抽屉（content）', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [maintenanceItem(151)], total: 1 })
    const wrapper = factory()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })
    const vm = wrapper.vm as unknown as Record<string, unknown>
    expect(vm.openDetail).toBeUndefined()
    expect(vm.detailVisible).toBeUndefined()
    const onPendingRowClick = vm.onPendingRowClick as (row: unknown) => void
    onPendingRowClick({ archive_id: 151, item: { id: 951 } })
    expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([151, 'content'])
  })
})

describe('TeacherArchiveTabs Phase 77（删「在线填报」入口 + 截止列文案）', () => {
  /** 造一条维护档案行（`archive_id` / `deadline` 可控）。 */
  function rowItem(archiveId: number, deadline: string | null) {
    return {
      id: 951, year: 2026, term: 0, status: 'draft', revision_count: 2,
      current_revision_no: 2, assignment_id: null, form_id: 7, form_version_id: 33,
      entry_id: null, user_id: 9, deadline, submitted_at: null,
      reviewed_at: null, reject_reason: null, archive_id: archiveId,
      archive_type: 'MAINTENANCE', member_id: null, form_instance_id: 187,
      remark: null, due_soon: false, overdue: false, form_no: 'F1',
      form_name: '教学活动', entry_code: 'S1-1',
      entries: [{ id: 951, year: 2026, term: 0, status: 'draft', revision_count: 2, current_revision_no: 2 }],
      current_entry_id: 951,
    }
  }

  /** 不套 stubs：真实 el-table 才会把作用域插槽的 `row` 交给行内按钮。 */
  function factoryReal() {
    return mount(TeacherArchiveTabs, {
      attachTo: document.body,
      global: { plugins: [ElementPlus] },
    })
  }

  it('① ⚠️ 2026-10-13 推翻：「材料 / 提交记录 · 查看」按钮已随操作列下线（改为列 + 行点击）', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [rowItem(151, null)], total: 1 })
    const wrapper = factoryReal()
    await vi.waitFor(() => {
      const rows = (wrapper.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })

    const texts = wrapper.findAll('button').map((b) => b.text())
    expect(texts.some((t) => t.includes('在线填报'))).toBe(false)
    // 入口已不再是按钮：材料 / 提交记录 降级为**列名**，「查看」按钮不存在
    // （原为 texts 里必须找得到「材料 / 提交记录」与「查看」）
    expect(texts.some((t) => t.includes('材料 / 提交记录'))).toBe(false)
    expect(texts.some((t) => t === '查看')).toBe(false)
    // 取而代之：行点击直开「材料清单」页签（同一份档案详情抽屉）
    const vm = wrapper.vm as unknown as { onPendingRowClick: (row: unknown) => void }
    vm.onPendingRowClick({ archive_id: 151, item: { id: 951 } })
    expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([151, 'content'])
    // 「选择预设表格」弹窗随之下线
    expect(wrapper.text()).not.toContain('选择预设表格')
  })

  it('② 死代码清理：formPicker 状态与四个 handler 全部不在 vm 上', () => {
    const wrapper = factory()
    const vm = wrapper.vm as unknown as Record<string, unknown>
    for (const key of [
      'formPickerVisible',
      'formPickerLoading',
      'formPickerTarget',
      'formPickerId',
      'presetForms',
      'goFill',
      'openFormPicker',
      'chooseFillForm',
      'submitFormPicker',
    ]) {
      expect(vm[key], key).toBeUndefined()
    }
    // ⚠️ 2026-10-13 推翻：维护项详情弹窗已退役（`openDetail` 不存在）；直开材料清单保留
    expect(vm.openDetail).toBeUndefined()
    expect(typeof vm.openMaterialTab).toBe('function')
  })

  it('③ 截止时间为空 → 显示「未设截止」；有值 → 显示日期（不再是 —）', async () => {
    mocks.listItems.mockResolvedValueOnce({ items: [rowItem(151, null)], total: 1 })
    const empty = factoryReal()
    await vi.waitFor(() => {
      const rows = (empty.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })
    await vi.waitFor(() => expect(empty.text()).toContain('未设截止'))

    mocks.listItems.mockResolvedValueOnce({ items: [rowItem(151, '2027-08-31')], total: 1 })
    const filled = factoryReal()
    await vi.waitFor(() => {
      const rows = (filled.vm as unknown as { pendingRows: unknown[] }).pendingRows
      expect(rows.length).toBe(1)
    })
    await vi.waitFor(() => expect(filled.text()).toContain('2027-08-31'))
  })
})
/**
 * Phase 135 批 3（F3 两态并呈 + F5 在审并入「已提交」，裁决 A）。
 *
 * ⚠️ 本组与 `phase109ProjectArchiveBucket.spec.ts`（**项目档**分桶）**成对**存在：任一边被
 * 「顺手统一」（把维护档判据换成材料状态镜像、或让两桶重叠）都会有一处变红。
 *
 * ⚠️ 有意口径：教师端「修改中」**没有任何可执行动作**（`can_submit_amend` /
 * `can_discard_amend` 只认申请人本人，而维护档的「修改中」恒由管理侧触发）
 * ⇒ 教师端列表**有意**只显示「档案 · 已归档」、**不加**「· 修改中」后缀
 * （不是藏行为：详情抽屉仍显示「已归档 · 修改中」，见 `ArchiveDetailDrawer`）。
 */
describe('TeacherArchiveTabs Phase 135 批 3（F3 两态并呈 / F5 在审并入「已提交」）', () => {
  /** 一条维护档案材料行：`archive_status`（档案级）与 `status`（材料级）**分别可控**。 */
  function maintItem(over: Record<string, unknown> = {}) {
    return {
      id: 631,
      year: 2026,
      term: 0,
      status: 'draft',
      assignment_id: null,
      form_id: 7,
      form_version_id: 33,
      entry_id: null,
      user_id: 9,
      deadline: null,
      submitted_at: null,
      reviewed_at: null,
      reject_reason: null,
      archive_id: 602,
      archive_type: 'MAINTENANCE',
      archive_status: 'draft',
      member_id: null,
      form_instance_id: 187,
      remark: null,
      due_soon: false,
      overdue: false,
      form_no: 'F1',
      form_name: '教学活动',
      entry_code: 'S1-1',
      entries: [],
      current_entry_id: 631,
      ...over,
    }
  }

  interface Buckets {
    pendingRows: Array<{ item: { id: number } }>
    submittedRows: Array<{ id: number }>
    archivedRows: Array<{ id: number }>
  }

  function bucketsOf(wrapper: ReturnType<typeof mount>) {
    const vm = wrapper.vm as unknown as Buckets
    return {
      pending: vm.pendingRows.map((row) => row.item.id),
      submitted: vm.submittedRows.map((row) => row.id),
      archived: vm.archivedRows.map((row) => row.id),
    }
  }

  /**
   * 常驻（非 `Once`）地喂数据 —— 桶断言型用例只读 computed，不重新 load；
   * 但真实 el-table 型用例可能要切页签（会触发 `@tab-change="load"`），
   * 常驻实现保证多拉一次也拿到同一批行。
   */
  async function mountWith(
    items: Record<string, unknown>[],
    real = false,
  ): Promise<ReturnType<typeof mount>> {
    mocks.listItems.mockResolvedValue({ items, total: items.length })
    const wrapper = real
      ? mount(TeacherArchiveTabs, { attachTo: document.body, global: { plugins: [ElementPlus] } })
      : factory()
    await vi.waitFor(() => {
      const vm = wrapper.vm as unknown as { items: unknown[] }
      expect(vm.items.length).toBe(items.length)
    })
    return wrapper
  }

  function source(rel: string): string {
    const fileUrl = new URL(rel, import.meta.url)
    const filePath = fileUrl.pathname.replace(/^\/+/, '')
    return readFileSync(filePath, 'utf-8')
  }

  it('① 在审维护档（档案 submitted）→ 进「已提交」，且**不在**「我维护中」', async () => {
    const wrapper = await mountWith([maintItem({ archive_status: 'submitted' })])
    expect(bucketsOf(wrapper)).toEqual({ pending: [], submitted: [631], archived: [] })
  })

  it('② 回归（与 phase109 成对）：在审**项目**档案仍只进「已提交」', async () => {
    const wrapper = await mountWith([
      maintItem({
        id: 755,
        status: 'submitted',
        archive_type: 'PROJECT',
        archive_status: 'submitted',
      }),
    ])
    expect(bucketsOf(wrapper)).toEqual({ pending: [], submitted: [755], archived: [] })
  })

  it('②′ 归档后修改在审：项目档 status=draft + archive_status=submitted → 只进「已提交」', async () => {
    const wrapper = await mountWith([
      maintItem({
        id: 756,
        status: 'draft',
        archive_type: 'PROJECT',
        archive_status: 'submitted',
      }),
    ])
    expect(bucketsOf(wrapper)).toEqual({ pending: [], submitted: [756], archived: [] })
  })

  it('③ 「归档后修改」中的维护档（档案 archived）→ 仍在「已归档」，**不进**「已提交」', async () => {
    const wrapper = await mountWith([
      maintItem({ archive_status: 'archived', status: 'finalized' }),
    ])
    expect(bucketsOf(wrapper)).toEqual({ pending: [], submitted: [], archived: [631] })
  })

  it('③-b 有意口径（源码）：教师端只用**不带 WithAmend** 的档案状态映射 ⇒ 不出现「· 修改中」后缀', () => {
    const raw = source('./TeacherArchiveTabs.vue')
    expect(raw).toContain('archiveStatusText(row.item.archive_status)')
    expect(raw).toContain('archiveStatusTag(row.item.archive_status)')
    expect(raw).not.toContain('archiveStatusTextWithAmend')
    expect(raw).not.toContain('archiveStatusTagWithAmend')
  })

  it('④ 「审核状态」列按**行类型分岔**：材料 cancelled + 档案 submitted → 显示「审核中」', async () => {
    const wrapper = await mountWith(
      [maintItem({ status: 'cancelled', archive_status: 'submitted' })],
      true,
    )
    const vm = wrapper.vm as unknown as { activeTab: string }
    vm.activeTab = 'submitted'
    await nextTick()
    await vi.waitFor(() => expect(wrapper.text()).toContain('审核中'))
    const text = wrapper.text()
    // 档案状态（submitted）必须出现；材料状态（cancelled）**不得**漏进该列
    expect(text).not.toContain('已取消')
    expect(text).not.toContain('已作废')
    expect(text).not.toContain('cancelled')
  })

  it('⑤ 反向：**首次提交后未归档**的维护档（档案 draft + 材料 submitted）仍留在「我维护中」', async () => {
    const wrapper = await mountWith([maintItem({ archive_status: 'draft', status: 'submitted' })])
    expect(bucketsOf(wrapper)).toEqual({ pending: [631], submitted: [], archived: [] })
  })

  it('⑥ F3：材料状态与档案级标签**并呈**于同一单元格（材料「已提交」+「档案 · 草稿」）', async () => {
    const wrapper = await mountWith(
      [maintItem({ status: 'finalized', archive_status: 'draft' })],
      true,
    )
    await vi.waitFor(() => expect(wrapper.text()).toContain('档案 · 草稿'))
    // 材料状态**仍在**（没有被档案级标签顶掉）—— 两态并呈，不是替换
    expect(wrapper.text()).toContain('已提交')
  })

  it('⑦ F3 反向：archive_status 为空 → 只渲染材料状态，**不渲染**空 tag', async () => {
    const item = maintItem({ status: 'draft' })
    delete (item as Record<string, unknown>).archive_status
    const wrapper = await mountWith([item], true)
    await vi.waitFor(() => expect(wrapper.text()).toContain('草稿'))
    expect(wrapper.text()).not.toContain('档案 · ')
  })

  /* ---------------- 2026-10-17（用户需求）：已归档按年筛选 ---------------- */

  it('⑧ 已归档按年筛选：年份候选**去重且倒序**，默认「全部年份」', async () => {
    const wrapper = await mountWith([
      maintItem({ id: 801, archive_id: 802, year: 2026, archive_status: 'archived' }),
      maintItem({ id: 803, archive_id: 804, year: 2025, archive_status: 'archived' }),
      maintItem({ id: 805, archive_id: 802, year: 2026, archive_status: 'archived' }),
    ])
    const vm = wrapper.vm as unknown as {
      archivedYear: number | null
      archivedYearOptions: number[]
      archivedRowsFiltered: Array<{ id: number }>
    }
    expect(vm.archivedYearOptions).toEqual([2026, 2025])
    expect(vm.archivedYear).toBeNull()
    expect(vm.archivedRowsFiltered.map((row) => row.id).sort()).toEqual([801, 803, 805])
  })

  it('⑨ 选中年份 → 只保留该年；清空 → 恢复全部', async () => {
    const wrapper = await mountWith([
      maintItem({ id: 801, archive_id: 802, year: 2026, archive_status: 'archived' }),
      maintItem({ id: 803, archive_id: 804, year: 2025, archive_status: 'archived' }),
    ])
    const vm = wrapper.vm as unknown as {
      archivedYear: number | null
      archivedRowsFiltered: Array<{ id: number }>
    }
    vm.archivedYear = 2025
    await flushPromises()
    expect(vm.archivedRowsFiltered.map((row) => row.id)).toEqual([803])
    vm.archivedYear = null
    await flushPromises()
    expect(vm.archivedRowsFiltered.map((row) => row.id).sort()).toEqual([801, 803])
  })

  it('⑩ 选中年份在新数据里消失 → **自动回到「全部年份」**（避免表格莫名空掉）', async () => {
    const wrapper = await mountWith([
      maintItem({ id: 801, archive_id: 802, year: 2026, archive_status: 'archived' }),
      maintItem({ id: 803, archive_id: 804, year: 2025, archive_status: 'archived' }),
    ])
    const vm = wrapper.vm as unknown as {
      items: Array<Record<string, unknown>>
      archivedYear: number | null
      archivedYearOptions: number[]
    }
    vm.archivedYear = 2025
    await flushPromises()
    // 数据刷新后只剩 2026（模拟"该年的档案被删/改"）→ watch 回落到 null
    vm.items = [maintItem({ id: 801, archive_id: 802, year: 2026, archive_status: 'archived' })]
    await vi.waitFor(() => expect(vm.archivedYear).toBeNull())
    expect(vm.archivedYearOptions).toEqual([2026])
  })


  it('⑪ 已归档年份筛选改为分页标签，不再使用下拉框', () => {
    const code = source('./TeacherArchiveTabs.vue')
    expect(code).toContain('class="archived-year-tabs"')
    expect(code).toContain('@click="archivedYear = year"')
    expect(code).not.toContain('<el-select')
  })
})

/**
 * Phase 191：进入“我的档案”不再自动物理清理草稿；草稿只能显式撤销。
 */
describe('Phase 191：不再自动清理手工草稿', () => {
  it('挂载时只拉列表，不调用 discardStaleDrafts', async () => {
    const wrapper = factory()
    await flushPromises()

    expect(mocks.order).toEqual(['load'])
    expect(mocks.discardStale).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

/**
 * Phase 178：教师端「我的档案」加**档案类型三段筛选**（`全部 / 维护档案 / 项目档案`）。
 *
 * 覆盖：①三段出现、默认「全部」、计数按当前页签；②「全部」模式按类型分组、单选不分组；
 * ③个人 / 项目互斥且不漏老数据（`archive_type` 为 null）；④「已归档」= 年份 ∩ 类型；
 * ⑤切换筛选不重新请求；⑥筛选后点卡片行为不变（仍 emit 打开详情）。
 */
describe('TeacherArchiveTabs Phase 178：档案类型三段筛选', () => {
  /** 一条可进「我维护中」的行（档案 draft，未被归档 / 在审）。 */
  function item(over: Record<string, unknown> = {}) {
    return {
      id: 1001,
      year: 2026,
      term: 0,
      status: 'draft',
      assignment_id: null,
      form_id: 7,
      form_version_id: 33,
      entry_id: null,
      user_id: 9,
      deadline: null,
      submitted_at: null,
      reviewed_at: null,
      reject_reason: null,
      archive_id: 151,
      archive_type: 'MAINTENANCE',
      archive_status: 'draft',
      member_role: null,
      member_id: null,
      form_instance_id: 187,
      remark: null,
      due_soon: false,
      overdue: false,
      form_no: 'F1',
      form_name: '教学活动',
      entry_code: 'S1-1',
      entries: [],
      current_entry_id: 1001,
      project_name: null,
      owner_name: '王小明',
      ...over,
    }
  }

  /** 常驻喂数据（切页签会触发 `@tab-change="load"`，每次都要拿到同一批）。 */
  async function mountWith(items: Record<string, unknown>[]): Promise<ReturnType<typeof mount>> {
    mocks.listItems.mockResolvedValue({ items, total: items.length })
    const wrapper = factory()
    await vi.waitFor(() => {
      const vm = wrapper.vm as unknown as { items: unknown[] }
      expect(vm.items.length).toBe(items.length)
    })
    return wrapper
  }

  function typeTabs(wrapper: ReturnType<typeof mount>): string[] {
    return wrapper
      .findAll('.archive-type-filter [role="tab"]')
      .map((tab) => tab.text().replace(/\s+/g, ' '))
  }

  function groupTitles(wrapper: ReturnType<typeof mount>): string[] {
    return wrapper
      .findAll('.type-group-title')
      .map((el) => el.text().replace(/\s+/g, ' '))
  }

  function cardTypeLabels(wrapper: ReturnType<typeof mount>): string[] {
    return wrapper.findAll('.archive-row__title .el-tag').map((el) => el.text())
  }

  /** 两条个人（其中一条 `archive_type` 为 null 的老数据）+ 一条项目。 */
  const MIXED = [
    item({ id: 1001, archive_id: 151, entry_code: 'S1-1', form_name: '个人材料A' }),
    item({
      id: 1002,
      archive_id: 152,
      entry_code: 'S2-2',
      form_name: '个人材料B',
      archive_type: null,
    }),
    item({
      id: 1003,
      archive_id: 153,
      entry_code: null,
      form_name: null,
      archive_type: 'PROJECT',
      project_name: '课程建设项目',
      member_role: 'OWNER',
    }),
  ]

  it('① 顶部有三段筛选、默认「全部」，计数按**当前页签**统计', async () => {
    const wrapper = await mountWith(MIXED)
    expect(typeTabs(wrapper)).toEqual(['全部 (3)', '维护档案 (2)', '项目档案 (1)'])
    // 默认「全部」：个人与项目同屏
    expect(wrapper.text()).toContain('个人材料A')
    expect(wrapper.text()).toContain('课程建设项目')
    // 卡片类型标签与筛选文案同源（不再是「个人档案」）
    expect(cardTypeLabels(wrapper)).toContain('维护档案')
    expect(cardTypeLabels(wrapper)).toContain('项目档案')
    expect(cardTypeLabels(wrapper)).not.toContain('个人档案')
  })

  it('② 「全部」模式按类型分组：个人在前、项目在后，空组不出现', async () => {
    const wrapper = await mountWith(MIXED)
    expect(groupTitles(wrapper)).toEqual(['维护档案（2）', '项目档案（1）'])
  })

  it('③ 单选「维护档案」：只留个人（含 `archive_type` 为 null 的老数据）、不显示组标题', async () => {
    const wrapper = await mountWith(MIXED)
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'personal'
    await nextTick()
    const text = wrapper.text()
    expect(text).toContain('个人材料A')
    expect(text).toContain('个人材料B')
    expect(text).not.toContain('课程建设项目')
    // 单选模式只有一组，组标题是噪音
    expect(groupTitles(wrapper)).toEqual([])
    // 计数不变（仍按当前页签的全体算）
    expect(typeTabs(wrapper)).toEqual(['全部 (3)', '维护档案 (2)', '项目档案 (1)'])
  })

  it('④ 单选「项目档案」：只留项目', async () => {
    const wrapper = await mountWith(MIXED)
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'project'
    await nextTick()
    const text = wrapper.text()
    expect(text).toContain('课程建设项目')
    expect(text).not.toContain('个人材料A')
    expect(text).not.toContain('个人材料B')
  })

  it('⑤ 「已归档」= 年份 ∩ 类型（先按年，再按类型；计数跟着年份走）', async () => {
    const wrapper = await mountWith([
      item({ id: 1101, archive_id: 601, year: 2026, archive_status: 'archived' }),
      item({
        id: 1102,
        archive_id: 602,
        year: 2025,
        archive_status: 'archived',
        form_name: '往年材料',
      }),
      item({
        id: 1103,
        archive_id: 603,
        year: 2026,
        archive_status: 'archived',
        archive_type: 'PROJECT',
        form_name: null,
        entry_code: null,
        project_name: '归档项目',
      }),
    ])
    const vm = wrapper.vm as unknown as {
      activeTab: string
      archivedYear: number | null
      typeFilter: string
    }
    vm.activeTab = 'archived'
    await flushPromises()

    // 不限年份：3 条（个人 2、项目 1）
    expect(typeTabs(wrapper)).toEqual(['全部 (3)', '维护档案 (2)', '项目档案 (1)'])

    // 选 2026：计数随之收敛（往年那条不再计入）
    vm.archivedYear = 2026
    await flushPromises()
    expect(typeTabs(wrapper)).toEqual(['全部 (2)', '维护档案 (1)', '项目档案 (1)'])

    // 再叠类型：只剩当年的项目
    vm.typeFilter = 'project'
    await flushPromises()
    expect(wrapper.text()).toContain('归档项目')
    expect(wrapper.text()).not.toContain('往年材料')
  })

  it('⑥ 切换类型筛选**不重新请求**（纯前端 computed）', async () => {
    const wrapper = await mountWith(MIXED)
    const before = mocks.listItems.mock.calls.length
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'personal'
    await nextTick()
    vm.typeFilter = 'project'
    await nextTick()
    expect(mocks.listItems.mock.calls.length).toBe(before)
  })

  it('⑦ 筛选后点卡片行为不变：仍 emit (open-archive-tab, archive_id, content)', async () => {
    const wrapper = await mountWith(MIXED)
    const vm = wrapper.vm as unknown as { typeFilter: string }
    vm.typeFilter = 'project'
    await nextTick()
    const cards = wrapper.findAll('.archive-row')
    expect(cards).toHaveLength(1)
    await cards[0].trigger('click')
    await vi.waitFor(() =>
      expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([153, 'content']),
    )
  })
})
