/**
 * Phase 289（2026-12-03 用户口径，截图「表格配置」一长串折叠组）：
 *
 * > 做分页每页默认显示10条
 *
 * ```text
 * 改前  81 个栏目折叠组一次铺开，一屏滚不到头
 * 改后  按**栏目组**分页，默认 10 组/页；分页条可选 10/20/50
 * 注意  全站表格口径是 20 行（Phase 264/265），这里走 TablePager 的**受控模式**，
 *       不改全局「N 条/页」记忆
 * ```
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const VIEW = source('./views/ConfigCenterView.vue')
const PAGER = source('./components/TablePager.vue')

describe('Phase 289 表格配置按栏目组分页（默认 10）', () => {
  it('页面持有组页码与条数，默认 10', () => {
    expect(VIEW).toContain('const groupPage = ref(1)')
    expect(VIEW).toContain('const groupPageSize = ref(10)')
    expect(VIEW).toContain('const GROUP_PAGE_SIZES = [10, 20, 50] as const')
    expect(VIEW).toContain('slicePage(formGroups.value, groupPage.value, groupPageSize.value)')
  })

  it('模板渲染当前页的组，并在折叠区下方挂分页条', () => {
    expect(VIEW).toContain('v-for="group in pagedGroups"')
    expect(VIEW).toContain(':page-size="groupPageSize"')
    expect(VIEW).toContain('@update:page-size="groupPageSize = $event"')
  })

  it('换关键词/组数变化时页码夹回范围内', () => {
    expect(VIEW).toContain('groupPage.value = clampPage(groupPage.value, formGroups.value.length, groupPageSize.value)')
  })

  it('TablePager 支持受控 pageSize / options，不污染全站设置', () => {
    expect(PAGER).toContain('pageSize?: number')
    expect(PAGER).toContain('options?: readonly number[]')
    expect(PAGER).toContain('const controlled = computed(() => typeof props.pageSize === \'number\')')
    expect(PAGER).toContain("emit('update:pageSize', size)")
  })
})
