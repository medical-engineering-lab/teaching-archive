import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import {
  filterRowsByKeyword,
  orderFromElement,
  useClientTableSort,
  useServerTableSort,
} from '@/composables/useTableSort'

describe('useTableSort', () => {
  it('orderFromElement 映射 Element Plus 的三态', () => {
    expect(orderFromElement('ascending')).toBe('asc')
    expect(orderFromElement('descending')).toBe('desc')
    expect(orderFromElement(null)).toBeNull()
  })

  it('useServerTableSort 取消排序时回到默认排序', () => {
    const s = useServerTableSort('name', 'asc')
    s.onSortChange({ prop: 'status', order: 'descending' })
    expect(s.sortBy.value).toBe('status')
    expect(s.sortOrder.value).toBe('desc')
    s.onSortChange({ prop: 'status', order: null })
    expect(s.sortBy.value).toBe('name')
    expect(s.sortOrder.value).toBe('asc')
  })

  it('useClientTableSort 按数字/中文排序且空值恒排末尾', () => {
    const rows = ref<Record<string, unknown>[]>([
      { name: '张三', count: 10 },
      { name: '李四', count: 2 },
      { name: '王五', count: null },
    ])
    const s = useClientTableSort(rows)
    s.onSortChange({ prop: 'count', order: 'ascending' })
    expect(s.sortedRows.value.map((r) => r.name)).toEqual(['李四', '张三', '王五'])
    s.onSortChange({ prop: 'count', order: 'descending' })
    expect(s.sortedRows.value.map((r) => r.name)).toEqual(['张三', '李四', '王五'])
    expect(rows.value.map((r) => r.name)).toEqual(['张三', '李四', '王五']) // 不改原数组
  })

  it('useClientTableSort 支持自定义取值函数（嵌套字段）', () => {
    const rows = ref<Record<string, unknown>[]>([
      { id: 1, owner: { name: '乙' } },
      { id: 2, owner: { name: '甲' } },
    ])
    const s = useClientTableSort(rows, {
      sortKeyOf: () => (row) => (row.owner as { name: string }).name,
    })
    s.onSortChange({ prop: 'owner_name', order: 'ascending' })
    expect(s.sortedRows.value.map((r) => r.id)).toEqual([2, 1])
  })

  it('filterRowsByKeyword 跨字段大小写不敏感', () => {
    const rows = [{ name: 'Archive', code: 'T01' }, { name: '计划', code: 'T02' }]
    expect(filterRowsByKeyword(rows, 't01', ['name', 'code'])).toEqual([rows[0]])
    expect(filterRowsByKeyword(rows, ' 划 ', ['name', 'code'])).toEqual([rows[1]])
  })
})
