/**
 * Phase 91 §2.7 的**横幅已被 Phase 260 撤下**（2026-12-02 用户口径「去掉灰色的解释文字」）。
 *
 * ```text
 * 改前  材料清单页签顶部一条 el-alert：按档案类型分流（项目档案 / 仅文件项目 / 维护档案）
 * 改后  没有这条灰条；口径写进代码注释，靠能力位与顶部主操作表达
 * ```
 *
 * 本组件仍是薄外壳（内层 `ArchiveEntryContent` 打 stub），所以这里只钉两件事：
 * 灰条不再出现、内层内容照常渲染（别把外壳做成空壳）。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import ArchiveContentTab from '@/components/ArchiveContentTab.vue'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveContentTab, {
    props: { archiveId: 151, ...props },
    global: {
      plugins: [ElementPlus],
      stubs: { ArchiveEntryContent: true },
    },
  })
}

describe('Phase 260：材料清单页签不再有灰色说明条', () => {
  it.each([
    ['项目档案（有表）', { archiveType: 'PROJECT', hasForm: true }],
    ['项目档案（仅文件）', { archiveType: 'PROJECT', hasForm: false }],
    ['维护档案', { archiveType: 'MAINTENANCE' }],
    ['老调用方（不传 archiveType）', {}],
  ])('%s → 没有任何 el-alert，也没有那几句说明', (_name, props) => {
    const wrapper = factory(props)
    expect(wrapper.find('.el-alert').exists()).toBe(false)
    const text = wrapper.text()
    expect(text).not.toContain('项目档案先由协作人确认')
    expect(text).not.toContain('维护档案不走审核')
    expect(text).not.toContain('仅文件项目')
  })

  it('内层材料清单照常渲染（外壳不是空壳）', () => {
    const wrapper = factory({ archiveType: 'PROJECT' })
    expect(wrapper.findComponent({ name: 'ArchiveEntryContent' }).exists()).toBe(true)
  })
})
