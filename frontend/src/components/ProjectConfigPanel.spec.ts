/**
 * Phase 69：`ProjectConfigPanel`（教研室项目配置页）按**字段级能力**渲染。
 *
 * 重点守住三件事：
 * 1. **不再有拼锁** —— 源码里不得再出现 `collegeConfigLocked` / `themeLocked` /
 *    `formsLocked` / `remarkLocked` / `singleFormPick` / `canChangeOwner` 的**使用**
 *    （注释里提旧名字可以）；
 * 2. **按 capabilities 显隐** —— 学院设过的字段 disabled 且显示「已由学院设置」，
 *    逐表分配 / 协作人即使表格范围被锁也仍可改；说明未锁 → 可编辑；
 * 3. **提交走 PATCH 且只发可编辑字段** —— 被锁字段不进载荷（否则后端 403）。
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { nextTick } from 'vue'
import { readFileSync } from 'node:fs'

const state = vi.hoisted(() => ({
  capabilities: {
    can_edit_mode: false, // 学院已设模式
    can_edit_category: false, // 学院已设主题
    can_edit_form_scope: false, // 学院已设表格
    can_edit_form_assignment: true,
    can_edit_owner: false, // 学院已设负责人（use_director）
    can_edit_members: true,
    can_edit_deadline: false, // 学院已设截止
    can_edit_remark: true, // 说明未锁
  } as Record<string, boolean>,
  sources: {
    archive_mode: { source: 'COLLEGE', by: 9 },
    category_id: { source: 'COLLEGE', by: 9 },
    form_ids: { source: 'COLLEGE', by: 9 },
    owner_user_id: { source: 'COLLEGE', by: 9 },
    deadline: { source: 'COLLEGE', by: 9 },
  } as Record<string, { source: string }>,
}))

const mocks = vi.hoisted(() => ({
  patch: vi.fn(async (_archiveId: number, _payload: Record<string, unknown>) => ({
    item_count: 2,
    skipped_count: 0,
  })),
  post: vi.fn(async () => ({ item_count: 2, skipped_count: 0 })),
  failConfig: false as boolean,
}))

vi.mock('@/api/maintenance', () => ({
  listProjects: vi.fn(async () => ({
    items: [
      {
        archive_id: 11,
        project_id: 1,
        title: '2026 教学基本建设',
        archive_no: 'P-1',
        year: 2026,
        term: 0,
        status: 'draft',
        archive_mode: 'FORM_ONLY',
        category_id: 10,
        form_ids: [1],
        selected_form_ids: [1],
        deadline: '2026-12-31',
        owner_user_id: 8,
        owner_name: '张三',
        member_count: 1,
        ready_count: 0,
        done_count: 0,
        config_remark: '请按模板填写',
      },
    ],
    total: 1,
  })),
  getProjectDetail: vi.fn(async () => ({
    archive_id: 11,
    title: '2026 教学基本建设',
    archive_mode: 'FORM_ONLY',
    category_id: 10,
    form_ids: [1],
    deadline: '2026-12-31',
    members: [],
  })),
  listProjectMembers: vi.fn(async () => [
    {
      member_id: 1,
      user_id: 8,
      name: '张三',
      role: 'OWNER',
      status: 'pending',
      assigned_scope: [],
      item_ids: [],
      item_count: 0,
      ready_count: 0,
      archived_count: 0,
      attachment_count: 0,
    },
  ]),
  getProjectConfig: vi.fn(async () => {
    if (mocks.failConfig) throw new Error('boom')
    return {
      archive_id: 11,
      archive_mode: 'FORM_ONLY',
      category_id: 10,
      form_ids: [1],
      form_items: [],
      owner_user_id: 8,
      member_ids: [8],
      deadline: '2026-12-31',
      remark: null,
      config_status: 'configuring',
      config_sources: state.sources,
      capabilities: state.capabilities,
    }
  }),
  patchProjectConfig: (archiveId: number, payload: Record<string, unknown>) =>
    mocks.patch(archiveId, payload),
  configureProject: (...args: unknown[]) => mocks.post(...(args as [])),
}))

vi.mock('@/api/forms', () => ({
  listForms: vi.fn(async () => [
    { id: 1, title: '发展史', status: 1, theme_code: 'S1', theme_seq: 1, category_id: 10 },
  ]),
}))

vi.mock('@/api/organization', () => ({
  fetchUsersPage: vi.fn(async () => ({ items: [{ id: 8, real_name: '张三' }], total: 1 })),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    hasPermission: () => true,
    profile: { id: 8, collegeId: 10, departmentId: 20, isSuper: false },
  }),
}))

vi.mock('@/components/UserSelect.vue', () => ({ default: { template: '<div />' } }))

import ProjectConfigPanel from '@/components/ProjectConfigPanel.vue'

function factory() {
  return mount(ProjectConfigPanel, {
    props: { initialArchiveId: 11 },
    global: { plugins: [ElementPlus] },
  })
}

/** 等组件挂载后的串行异步（拉项目 → 明细 → 成员 → 能力）全部落地。 */
async function ready() {
  const wrapper = factory()
  await flushPromises()
  await nextTick()
  await flushPromises()
  return wrapper
}

function source(): string {
  const fileUrl = new URL('./ProjectConfigPanel.vue', import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 去掉注释（注释里允许提旧名字解释「为什么删」，但不算**使用**）。 */
function stripComments(raw: string): string {
  return raw
    .split('\n')
    .filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
    .join('\n')
}

function isDisabled(el: { classes: () => string[] }): boolean {
  return el.classes().includes('is-disabled')
}

describe('ProjectConfigPanel 字段级配置（Phase 69）', () => {
  it('源码里不再有 6 个拼锁 computed 的**使用**', () => {
    const raw = stripComments(source())
    // 注释里允许提旧名字（说明删它的原因），但代码里不允许再出现绑定 / 取值
    for (const needle of [
      'collegeConfigLocked',
      'formsLocked',
      'themeLocked',
      'remarkLocked',
      'singleFormPick',
      'canChangeOwner',
    ]) {
      expect(raw).not.toContain(needle)
    }
    expect(raw).toContain("from '@/utils/projectCapabilities'")
  })

  it('学院设过的字段显示「已由学院设置」，说明未锁时不提示', async () => {
    const wrapper = await ready()
    const text = wrapper.text()
    expect(text).toContain('档案模式已由学院设置')
    expect(text).toContain('项目负责人已由学院设置')
    expect(text).toContain('截止日期已由学院设置')
    // 说明（can_edit_remark=true）不该出现锁定提示
    expect(text).not.toContain('项目说明已由学院设置')
    wrapper.unmount()
  })

  it('学院设过模式 / 负责人 / 主题 / 表格 / 截止 → 这些控件 disabled', async () => {
    const wrapper = await ready()
    // 直接看组件 props（`is-disabled` 类在 el-select 内层 DOM 上，DOM 断言会漏）
    const lockedSelects = wrapper
      .findAllComponents({ name: 'ElSelect' })
      .filter((c) => c.props('disabled') === true)
    // 模式 + 负责人 + 主题 + 表格 = 4
    expect(lockedSelects.length).toBeGreaterThanOrEqual(4)
    const lockedPickers = wrapper
      .findAllComponents({ name: 'ElDatePicker' })
      .filter((c) => c.props('disabled') === true)
    expect(lockedPickers.length).toBe(1) // 截止日期
    wrapper.unmount()
  })

  it('表格范围被锁 ≠ 不能加人：「+ 添加教师」仍可用', async () => {
    const wrapper = await ready()
    const addBtn = wrapper.findAll('button').filter((b) => b.text().includes('添加教师'))
    expect(addBtn.length).toBe(1)
    expect(isDisabled(addBtn[0]!)).toBe(false)
    wrapper.unmount()
  })

  it('保存走 PATCH，且**只发可编辑字段**（被学院锁定的字段不进载荷）', async () => {
    mocks.patch.mockClear()
    mocks.post.mockClear()
    const wrapper = await ready()
    const save = wrapper.findAll('button').filter((b) => b.text().includes('保存'))
    expect(save.length).toBe(1)
    await save[0]!.trigger('click')
    await flushPromises()

    expect(mocks.patch).toHaveBeenCalledTimes(1)
    expect(mocks.post).not.toHaveBeenCalled() // 旧 POST 通道不再用
    const payload = mocks.patch.mock.calls[0]![1]
    expect(payload).toHaveProperty('member_ids')
    expect(payload).toHaveProperty('remark')
    // 学院锁定的字段一律不进载荷（否则后端 403）
    expect(payload).not.toHaveProperty('archive_mode')
    expect(payload).not.toHaveProperty('owner_user_id')
    expect(payload).not.toHaveProperty('deadline')
    expect(payload).not.toHaveProperty('form_ids')
    wrapper.unmount()
  })

  it('能力位未加载（接口失败）→ 一律不可编辑，不放大权限', async () => {
    mocks.failConfig = true
    try {
      const wrapper = await ready()
      const addBtn = wrapper.findAll('button').filter((b) => b.text().includes('添加教师'))
      expect(addBtn.length).toBe(1)
      expect(isDisabled(addBtn[0]!)).toBe(true)
      wrapper.unmount()
    } finally {
      mocks.failConfig = false
    }
  })
})
