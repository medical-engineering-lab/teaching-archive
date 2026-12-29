/**
 * Phase 244（2026-12-01 用户裁决）：教师端档案中心**四页签合并成一个「我的档案」**。
 *
 * 用户原话（附管理端「维护档案」面板截图：四张状态卡 + 学年下拉 + 一个列表）：
 *
 * > 按照这个模式重新设计教师-档案中心去掉多余的功能
 *
 * 确认过两条口径：**四个页签全合成一个列表** · **去掉「手动上传」按钮**。
 *
 * 本文件同时接管老 Phase 29/35/71/73/77/87/90/135/152/211 关于教师端的那批断言 ——
 * 它们断言的四页签 / 表格列 / 手动上传都已被本轮裁决推翻，结论合并到这里。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import { resetRealtimeQueries } from '@/utils/realtimeQueries'
import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'

const mocks = vi.hoisted(() => ({
  searchArchives: vi.fn(),
  listItems: vi.fn(),
  ensureArchive: vi.fn(),
  notifyError: vi.fn(),
}))

vi.mock('@/api/archives', () => ({
  searchArchives: mocks.searchArchives,
}))

vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: mocks.ensureArchive,
}))

vi.mock('@/utils/currentAcademicYear', () => ({
  // Phase 259：首屏默认只看当前学年 —— 测试里固定成 2027（fixture 的学年），
  // 否则 jsdom 下 API 取不到会按 9 月兜底成 2026，行全被筛掉。
  resolveCurrentAcademicYear: async () => 2027,
  fallbackAcademicYear: () => 2027,
  pickCurrentStartYear: () => 2027,
}))

vi.mock('@/utils/notify', () => ({
  notifyError: mocks.notifyError,
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 7, collegeId: 1, departmentId: 1 }, roles: ['TEACHER'] }),
}))

function archive(partial: Record<string, unknown>): Record<string, unknown> {
  return {
    id: 1,
    name: 'T01 发展史',
    archive_no: 'A-001',
    category_id: 1,
    category_name: '发展史',
    college_id: 1,
    college_name: null,
    department_id: 1,
    department_name: '计算机应用教研室',
    year: 2027,
    responsible_user_id: 7,
    responsible_name: '么建欣',
    uploader_id: null,
    uploader_name: null,
    task_item_id: null,
    task_kind: null,
    status: 'draft',
    assign_status: 'assigned',
    archive_type: 'PROJECT',
    current_version_id: null,
    created_at: '2026-09-01T00:00:00Z',
    can_revoke_archive: false,
    can_download: false,
    ...partial,
  }
}

function item(partial: Record<string, unknown>): Record<string, unknown> {
  return {
    id: 100,
    assignment_id: 10,
    form_id: 1,
    form_version_id: 1,
    entry_id: null,
    user_id: 7,
    year: 2027,
    term: 0,
    status: 'draft',
    deadline: '2027-06-30',
    submitted_at: null,
    reviewed_at: null,
    reject_reason: null,
    archive_id: 1,
    archive_type: 'PROJECT',
    archive_status: 'draft',
    form_instance_id: null,
    due_soon: false,
    overdue: false,
    form_no: 'T01',
    form_name: '发展史',
    entry_code: null,
    ...partial,
  }
}

function mountPanel() {
  return mount(TeacherArchiveTabs, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  resetRealtimeQueries()
  mocks.searchArchives.mockReset()
  mocks.listItems.mockReset()
  mocks.ensureArchive.mockReset()
  mocks.notifyError.mockReset()
  mocks.searchArchives.mockResolvedValue({ items: [], total: 0 })
  mocks.listItems.mockResolvedValue({ items: [], total: 0 })
})

describe('Phase 244 §1 页签收成一个：只剩「我的档案」', () => {
  it('没有四个页签容器，也没有「手动上传」按钮', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.find('.el-tabs').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('手动上传')
    expect(wrapper.text()).not.toContain('档案填报')
    expect(wrapper.text()).not.toContain('已提交')
  })

  it('顶部是「我的档案」+ 学年下拉 + 刷新', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.text()).toContain('我的档案')
    expect(wrapper.find('.filter-select').exists()).toBe(true)
    const buttons = wrapper.findAll('.list-tools button').map((btn) => btn.text())
    expect(buttons).toEqual(['刷新'])
  })
})

describe('Phase 244 §2 四张状态卡', () => {
  beforeEach(() => {
    mocks.searchArchives.mockResolvedValue({
      items: [
        archive({ id: 1, status: 'draft' }),
        archive({ id: 2, status: 'submitted' }),
        archive({ id: 3, status: 'archived' }),
        archive({ id: 4, status: 'void' }),
      ],
      total: 4,
    })
    mocks.listItems.mockResolvedValue({
      items: [
        item({ id: 101, archive_id: 1, status: 'draft', archive_status: 'draft' }),
        item({ id: 102, archive_id: 2, status: 'finalized', archive_status: 'submitted' }),
        item({ id: 103, archive_id: 3, status: 'archived', archive_status: 'archived' }),
        item({ id: 104, archive_id: 4, status: 'cancelled', archive_status: 'void' }),
      ],
      total: 4,
    })
  })

  it('应报 / 待填报 / 审核中 / 已归档 四张卡都在，且应报不含作废', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const cards = wrapper.findAll('.stat-cell')
    expect(cards).toHaveLength(4)
    const labels = cards.map((card) => card.find('.stat-label').text())
    expect(labels).toEqual(['应报', '待填报', '审核中', '已归档'])
    const counts = cards.map((card) => card.find('.stat-value').text())
    // 应报 = 待填报 1 + 审核中 1 + 已归档 1（作废那条不计入）
    expect(counts).toEqual(['3', '1', '1', '1'])
  })

  it('点卡片只留那一类（点「待填报」后列表只剩 1 行）', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(4)
    await wrapper.findAll('.stat-cell')[1].trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)
  })
})

describe('Phase 244 §3 合并：档案为骨架、材料按 archive_id 挂上', () => {
  it('同一档案不会重复出现（档案行 + 材料行只留一条）', async () => {
    mocks.searchArchives.mockResolvedValue({ items: [archive({ id: 1 })], total: 1 })
    mocks.listItems.mockResolvedValue({ items: [item({ id: 101, archive_id: 1 })], total: 1 })
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)
    // 名字取档案名（教师认的是「T01 发展史」，不是表名）
    expect(wrapper.text()).toContain('T01 发展史')
  })

  it('材料有、档案没有（维护档案）单独成一行', async () => {
    mocks.searchArchives.mockResolvedValue({ items: [], total: 0 })
    mocks.listItems.mockResolvedValue({
      items: [
        item({
          id: 200,
          archive_id: 99,
          archive_type: 'MAINTENANCE',
          project_name: '信息-基础工作量统计表',
        }),
      ],
      total: 1,
    })
    const wrapper = mountPanel()
    await flushPromises()
    const rows = wrapper.findAll('.archive-row')
    expect(rows).toHaveLength(1)
    expect(wrapper.text()).toContain('信息-基础工作量统计表')
  })

  it('默认只看当前学年；清空筛选才看全部，切到往年只看那一年（Phase 259）', async () => {
    mocks.searchArchives.mockResolvedValue({
      items: [archive({ id: 1, year: 2027 }), archive({ id: 2, year: 2026 })],
      total: 2,
    })
    mocks.listItems.mockResolvedValue({ items: [], total: 0 })
    const wrapper = mountPanel()
    await flushPromises()
    const vm = wrapper.vm as unknown as { yearFilter: number | null }

    // 首屏：学年默认 = 当前学年（mock 的 resolveCurrentAcademicYear → 2027），只剩 1 组
    expect(vm.yearFilter).toBe(2027)
    expect(wrapper.findAll('.year-group__title')).toHaveLength(1)
    expect(wrapper.findAll('.stat-cell')[0].find('.stat-value').text()).toBe('1')

    // 右上角清空 = 全部学年 → 两组都在
    vm.yearFilter = null
    await flushPromises()
    expect(wrapper.findAll('.year-group__title')).toHaveLength(2)
    expect(wrapper.findAll('.stat-cell')[0].find('.stat-value').text()).toBe('2')

    // 选往年 → 只看那一年
    vm.yearFilter = 2026
    await flushPromises()
    expect(wrapper.findAll('.year-group__title')).toHaveLength(1)
    expect(wrapper.findAll('.stat-cell')[0].find('.stat-value').text()).toBe('1')
  })
})

describe('Phase 244 §4 点行 → 档案详情「材料清单」', () => {
  it('有档案 id 直接上抛，不调补建接口', async () => {
    mocks.searchArchives.mockResolvedValue({ items: [archive({ id: 33 })], total: 1 })
    mocks.listItems.mockResolvedValue({ items: [item({ id: 301, archive_id: 33 })], total: 1 })
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('.archive-row').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([33, 'content'])
    expect(mocks.ensureArchive).not.toHaveBeenCalled()
  })

  it('孤儿材料先补建档案，再上抛（不静默当成功）', async () => {
    mocks.searchArchives.mockResolvedValue({ items: [], total: 0 })
    mocks.listItems.mockResolvedValue({
      items: [item({ id: 400, archive_id: null, archive_type: 'MAINTENANCE' })],
      total: 1,
    })
    mocks.ensureArchive.mockResolvedValue({ archive_id: 151, form_instance_id: 1, created: true })
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('.archive-row').trigger('click')
    await flushPromises()
    expect(mocks.ensureArchive).toHaveBeenCalledWith(400)
    expect(wrapper.emitted('open-archive-tab')?.[0]).toEqual([151, 'content'])
  })
})

describe('Phase 244 §5 深链 tab 兼容（旧书签不能点了没反应）', () => {
  it('assigned/pending/submitted/archived 都映射到对应状态卡', async () => {
    mocks.searchArchives.mockResolvedValue({
      items: [
        archive({ id: 1, status: 'draft' }),
        archive({ id: 2, status: 'submitted' }),
        archive({ id: 3, status: 'archived' }),
      ],
      total: 3,
    })
    mocks.listItems.mockResolvedValue({ items: [], total: 0 })
    const wrapper = mountPanel()
    await flushPromises()
    const vm = wrapper.vm as unknown as { setTab: (tab: string) => void }

    vm.setTab('pending')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)

    vm.setTab('submitted')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)

    vm.setTab('archived')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(1)

    vm.setTab('assigned')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(3)

    // 未知值不炸页面（保持当前筛选）
    vm.setTab('whatever')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(3)
  })
})
