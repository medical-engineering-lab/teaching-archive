/**
 * Phase 91 §2.7：`ArchiveContentTab` 顶部横幅文案**按档案类型分流** ——
 * 此前写死维护档案口径（「维护档案不走审核…」），项目档案打开时文案串型。
 *
 * 本组件是薄外壳（内层 `ArchiveEntryContent` 打 stub），只断言 `el-alert` 的文案计算。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

import ArchiveContentTab from '@/components/ArchiveContentTab.vue'

const MAINTENANCE_TIP = '维护档案不走审核：保存即生成内容版本，可随时回退；作废只改状态，不删版本与文件。'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveContentTab, {
    props: { archiveId: 151, ...props },
    global: {
      plugins: [ElementPlus],
      stubs: { ArchiveEntryContent: true },
    },
  })
}

describe('ArchiveContentTab 横幅文案分流（Phase 91 §2.7）', () => {
  it('维护档案（MAINTENANCE）→ 原文案逐字保留', () => {
    const wrapper = factory({ archiveType: 'MAINTENANCE' })
    expect(wrapper.find('.el-alert').text()).toContain(MAINTENANCE_TIP)
  })

  it('项目档案（PROJECT，有表）→ 项目口径，不含「维护档案不走审核」', () => {
    const wrapper = factory({ archiveType: 'PROJECT', hasForm: true })
    const text = wrapper.find('.el-alert').text()
    expect(text).toContain('项目档案先由协作人确认')
    expect(text).toContain('无审核人时直接归档')
    expect(text).not.toContain('维护档案不走审核')
  })

  it('项目档案（PROJECT，仅文件 hasForm=false）→ 仅文件项目口径，无审核人直接归档', () => {
    const wrapper = factory({ archiveType: 'PROJECT', hasForm: false })
    const text = wrapper.find('.el-alert').text()
    // Phase 154：项目附件收敛为「文件材料」，口径文案改名「仅文件项目」
    expect(text).toContain('仅文件项目')
    expect(text).not.toContain('仅附件项目')
    expect(text).toContain('无审核人时直接归档')
    expect(text).not.toContain('维护档案不走审核')
  })

  it('未传 archiveType（老调用方）→ 回落维护档案原文案（向后兼容）', () => {
    const wrapper = factory()
    expect(wrapper.find('.el-alert').text()).toContain(MAINTENANCE_TIP)
  })
})
