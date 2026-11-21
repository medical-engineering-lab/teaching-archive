/**
 * `ArchiveOverviewTab` —— 概览页签组件契约。
 *
 * 口径见 `docs/phase67-archive-detail-ia-v2.md` §4.1。**入口口径 2026-10-13 经用户变更**：
 * ①只放**只读元数据**；②右上角**仅在有元数据编辑权限时**渲染「编辑信息」——
 * **没有编辑权限就不给入口**（推翻 Phase 75 §2.1 的「恒显 + 查看信息只读弹窗」）；
 * ③**不再有**授权块（前端授权维护入口 Phase 67 下线）。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { ArchiveDetail } from '@/api/archives'
import ArchiveOverviewTab from '@/components/ArchiveOverviewTab.vue'

function detail(patch: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 151,
    name: '教学活动',
    archive_no: 'M-151',
    category_id: 12,
    category_name: '教学活动',
    college_id: 1,
    college_name: '信息学院',
    department_id: 3,
    department_name: '软件教研室',
    year: 2026,
    responsible_user_id: 9,
    responsible_name: '张三',
    uploader_id: 9,
    uploader_name: '张三',
    task_item_id: null,
    task_kind: null,
    archive_type: 'MAINTENANCE',
    status: 'archived',
    current_version_id: null,
    current_version: null,
    created_at: '2026-10-06T10:00:00',
    updated_at: '2026-10-06T11:00:00',
    description: '说明文本',
    deleted_at: null,
    versions: [],
    ...patch,
  }
}

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveOverviewTab, {
    props: { detail: detail(), canEditMetadata: false, ...props },
    global: { plugins: [ElementPlus] },
  })
}

describe('ArchiveOverviewTab（Phase 67）', () => {
  /**
   * 2026-11-18 用户裁决：「这种页面都改为只显示档案标题和编号就可以」。
   * 概览从 9 行属性表砍到 2 行 —— 断言从「包含全部标签」翻转成「只包含这两个 + 其余都不在」。
   */
  it('只渲染「档案名称 + 档案编号」两行（2026-11-18 精简）', () => {
    const wrapper = factory()
    const text = wrapper.text()
    expect(text).toContain('档案名称')
    expect(text).toContain('教学活动')
    expect(text).toContain('档案编号')
    expect(text).toContain('M-151')

    // 下线字段：一个都不许回流
    for (const gone of [
      '档案类型',
      '栏目',
      '学年',
      '负责人',
      '上传人',
      '档案状态',
      '最近更新',
      '截止日期',
      '说明',
    ]) {
      expect(text).not.toContain(gone)
    }
    expect(text).not.toContain('说明文本')
  })

  it('表格只剩 2 个描述项（不是靠 CSS 藏起来）', () => {
    const wrapper = factory()
    expect(wrapper.findAll('.el-descriptions__label')).toHaveLength(2)
  })

  it('状态不靠概览表呈现 —— 该由抽屉顶部标签承担', () => {
    // 组件里不再 import 状态工具函数，避免两处各渲染一次状态
    expect(factory().text()).not.toContain('已归档')
  })

  it('can_edit_metadata=false → **不渲染任何信息入口**（2026-10-13 用户口径：没编辑权限就不给入口）', () => {
    const wrapper = factory({ canEditMetadata: false })
    const buttons = wrapper.findAll('button').map((b) => b.text())
    expect(buttons.some((text) => text.includes('编辑信息'))).toBe(false)
    expect(buttons.some((text) => text.includes('查看信息'))).toBe(false)
  })

  it('can_edit_metadata=true → 渲染「编辑信息」并 emit `edit-info`', async () => {
    const wrapper = factory({ canEditMetadata: true })
    const button = wrapper.findAll('button').find((b) => b.text().includes('编辑信息'))
    expect(button).toBeTruthy()
    await button?.trigger('click')
    expect(wrapper.emitted('edit-info')).toHaveLength(1)
  })


  it('Phase 67：**没有**授权块（授权前端入口已下线）', () => {
    const wrapper = factory({ canEditMetadata: true })
    expect(wrapper.text()).not.toContain('授权')
    expect(wrapper.find('.el-table').exists()).toBe(false)
  })

  it('项目档案「修改中」→ 顶部提示；普通档案不显示', () => {
    expect(factory({ inAmendDraft: true }).text()).toContain('修改中')
    expect(factory({ inAmendDraft: false }).text()).not.toContain('修改中')
  })
})
