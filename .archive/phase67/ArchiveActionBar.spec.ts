/**
 * Phase 66：`ArchiveActionBar`（详情顶部操作条）—— 组件契约。
 *
 * 本组件**不含任何权限判断**：`primary` / `more` 由 `utils/archiveActions.ts` 纯函数解析后传入，
 * 这里只负责渲染（危险动作置底标红）与转发 `action` 事件。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import ArchiveActionBar from '@/components/ArchiveActionBar.vue'
import type { ArchiveAction } from '@/utils/archiveActions'

function factory(props: Record<string, unknown> = {}) {
  return mount(ArchiveActionBar, {
    props: {
      primary: { code: 'continue_fill', label: '继续填写', type: 'primary' } as ArchiveAction,
      more: [
        { code: 'view_overview', label: '查看详情' },
        { code: 'attachments', label: '管理附件' },
        { code: 'void_archive', label: '作废档案', danger: true } as ArchiveAction,
      ] as ArchiveAction[],
      ...props,
    },
    global: { plugins: [ElementPlus] },
  })
}

interface BarVm {
  safeItems: ArchiveAction[]
  dangerItems: ArchiveAction[]
}

function vmOf(wrapper: ReturnType<typeof factory>): BarVm {
  return wrapper.vm as unknown as BarVm
}

describe('ArchiveActionBar（Phase 66）', () => {
  it('渲染一个主操作，点击上抛其 code', async () => {
    const wrapper = factory()
    const buttons = wrapper.findAll('button')
    const primary = buttons.find((b) => b.text() === '继续填写')
    expect(primary).toBeTruthy()
    await primary?.trigger('click')
    expect(wrapper.emitted('action')?.[0]).toEqual(['continue_fill'])
  })

  it('主操作为 null 时不渲染主按钮（只剩「更多」）', () => {
    const wrapper = factory({ primary: null })
    expect(wrapper.findAll('button').map((b) => b.text())).not.toContain('继续填写')
    expect(wrapper.text()).toContain('更多')
  })

  it('更多项为空时不渲染「更多」按钮', () => {
    const wrapper = factory({ more: [] })
    expect(wrapper.text()).not.toContain('更多')
  })

  it('危险动作与安全动作分离（危险项只在菜单尾部，便于置底标红）', () => {
    const wrapper = factory()
    const vm = vmOf(wrapper)
    expect(vm.safeItems.map((i) => i.code)).toEqual(['view_overview', 'attachments'])
    expect(vm.dangerItems.map((i) => i.code)).toEqual(['void_archive'])
    expect(vm.dangerItems.every((i) => i.danger)).toBe(true)
  })

  it('busy=true（如预览票据加载中）→ 主操作禁用防连点', () => {
    const wrapper = factory({ busy: true })
    const primary = wrapper.findAll('button').find((b) => b.text() === '继续填写')
    expect(primary?.attributes('disabled')).toBeDefined()
  })
})
