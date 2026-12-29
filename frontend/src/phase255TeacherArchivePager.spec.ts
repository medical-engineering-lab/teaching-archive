/**
 * Phase 255（2026-12-02 用户截图）：
 * > 教师端的档案中心改为项目中心样式
 *
 * 截图是项目中心「维护档案」面板：四张状态卡 + 学年下拉 + 按学年分组 + **右下角分页**（10 条/页）。
 * 教师「我的档案」Phase 244 已经做成同一套卡片，但**没有分页**，一屏把几十条全铺开。
 *
 * 这轮只补「样式与交互对齐」：分页口径与 `MyMaintenancePanel` 完全一致，外加间距/标题字号/卡片内对齐。
 *
 * **Phase 343（2026-12-06 用户口径「将所有的分页都统一成这种样式」）**：两边都不再自己写
 * `PAGE_SIZE=10` + 裸 `el-pagination`，统一换成 `TablePager`（共 N 条 / N 条每页 / 页码），
 * 每页条数读全站共享那份（默认 **20**，可切 20/50/100）。本文件的对应用例随之改为 20 条口径。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import { resetRealtimeQueries } from '@/utils/realtimeQueries'
import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'

const mocks = vi.hoisted(() => ({
  searchArchives: vi.fn(),
  listItems: vi.fn(),
  notifyError: vi.fn(),
}))

vi.mock('@/api/archives', () => ({
  searchArchives: mocks.searchArchives,
  revokeArchive: vi.fn(async () => ({})),
}))
vi.mock('@/api/maintenance', () => ({
  listMyMaintenanceItems: mocks.listItems,
  ensureArchiveForItem: vi.fn(async () => ({ archive_id: 1, form_instance_id: null })),
}))
vi.mock('@/utils/currentAcademicYear', () => ({
  // Phase 259：首屏默认只看当前学年 —— 测试里固定成 2027（fixture 的学年），
  // 否则 jsdom 下 API 取不到会按 9 月兜底成 2026，行全被筛掉。
  resolveCurrentAcademicYear: async () => 2027,
  fallbackAcademicYear: () => 2027,
  pickCurrentStartYear: () => 2027,
}))

vi.mock('@/utils/notify', () => ({ notifyError: mocks.notifyError }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profile: { id: 7, collegeId: 1, departmentId: 1 }, roles: ['TEACHER'] }),
}))

function archive(id: number, year: number): Record<string, unknown> {
  return {
    id,
    name: `T${id} 档案`,
    archive_no: `A-${id}`,
    category_id: 1,
    category_name: '类别',
    college_id: 1,
    college_name: null,
    department_id: 1,
    department_name: '计算机应用教研室',
    year,
    responsible_user_id: 7,
    responsible_name: '教师A',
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
  }
}

/**
 * 25 条、**都落在当前学年**（2027）→ 第 1 页 20 条、第 2 页 5 条。
 *
 * Phase 259 起首屏默认只看当前学年，所以分页用例的数据也必须落在这一年，
 * 否则会被默认筛选筛掉（跨学年的场景见下面 §4）。
 */
function seed(count = 25) {
  const items = Array.from({ length: count }, (_, i) => archive(i + 1, 2027))
  mocks.searchArchives.mockResolvedValue({ items, total: count })
  mocks.listItems.mockResolvedValue({ items: [], total: 0 })
}

async function mountPanel() {
  const wrapper = mount(TeacherArchiveTabs, { global: { plugins: [ElementPlus] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  resetRealtimeQueries()
  mocks.searchArchives.mockReset()
  mocks.listItems.mockReset()
  mocks.notifyError.mockReset()
  seed()
})

describe('Phase 255 §1 超过一页才分页（Phase 343 起一页 20 条）', () => {
  it('25 条 → 首屏 20 行，且出现统一分页条', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.findAll('.archive-row')).toHaveLength(20)
    expect(wrapper.find('.table-pager').exists()).toBe(true)
    wrapper.unmount()
  })

  it('不足一页（15 条）→ 全部渲染，但分页条仍显示（Phase 349）', async () => {
    seed(15)
    const wrapper = await mountPanel()
    expect(wrapper.findAll('.archive-row')).toHaveLength(15)
    expect(wrapper.find('.table-pager').exists()).toBe(true)
    wrapper.unmount()
  })

  it('翻到第 2 页只剩后 5 条', async () => {
    const wrapper = await mountPanel()
    const next = wrapper.find('.table-pager .el-pager li:nth-child(2), .table-pager .btn-next')
    await next.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(5)
    wrapper.unmount()
  })
})

describe('Phase 255 §2 换筛选回第 1 页（不然会停在空页）', () => {
  it('点状态卡后页码重置', async () => {
    const wrapper = await mountPanel()
    const vm = wrapper.vm as unknown as { page: number }
    vm.page = 2
    await flushPromises()
    // 点「应报」以外的卡：这里点第 2 张（待填报），数据全是 draft → 12 条仍在
    await wrapper.findAll('.stat-cell')[1].trigger('click')
    await flushPromises()
    expect(vm.page).toBe(1)
    wrapper.unmount()
  })

  it('切学年也重置（学年筛选是前端筛，总数会变）', async () => {
    const wrapper = await mountPanel()
    const vm = wrapper.vm as unknown as { page: number; yearFilter: number | null }
    vm.page = 2
    vm.yearFilter = 2026
    await flushPromises()
    expect(vm.page).toBe(1)
    wrapper.unmount()
  })
})

describe('Phase 255 §3 与项目中心「维护档案」同一套视觉', () => {
  it('两边都走统一的 TablePager（Phase 343：不再各写一套 PAGE_SIZE + el-pagination）', async () => {
    const { readFileSync } = await import('node:fs')
    const read = (rel: string) =>
      readFileSync(decodeURIComponent(new URL(rel, import.meta.url).pathname).replace(/^\/+/, ''), 'utf-8')
        .replace(/\r\n/g, '\n')
    const teacher = read('./components/TeacherArchiveTabs.vue')
    const panel = read('./components/MyMaintenancePanel.vue')

    for (const src of [teacher, panel]) {
      expect(src).toContain("import TablePager from '@/components/TablePager.vue'")
      expect(src).toContain('<TablePager v-model:page="page" :total="visibleRows.length" />')
      expect(src).not.toContain('el-pagination')
      expect(src).not.toContain('const PAGE_SIZE')
    }
    // 间距 / 标题字号仍与面板一致
    expect(teacher).toMatch(/\.my-archives\s*\{[^}]*gap:\s*16px/)
    expect(teacher).toMatch(/\.panel-title\s*\{[^}]*font-size:\s*16px/)
  })
})

describe('Phase 259 §4 默认只看当前学年（右上角可切换）', () => {
  it('跨两个学年时首屏只出当前学年；清空学年筛选后两组都在', async () => {
    const items = [
      archive(1, 2027),
      archive(2, 2027),
      archive(3, 2026),
      archive(4, 2026),
    ]
    mocks.searchArchives.mockResolvedValue({ items, total: 4 })
    const wrapper = await mountPanel()
    const vm = wrapper.vm as unknown as { yearFilter: number | null }

    expect(vm.yearFilter).toBe(2027)
    expect(wrapper.findAll('.archive-row')).toHaveLength(2)
    expect(wrapper.findAll('.year-group__title')).toHaveLength(1)

    vm.yearFilter = null
    await flushPromises()
    expect(wrapper.findAll('.archive-row')).toHaveLength(4)
    expect(wrapper.findAll('.year-group__title')).toHaveLength(2)
    wrapper.unmount()
  })
})
