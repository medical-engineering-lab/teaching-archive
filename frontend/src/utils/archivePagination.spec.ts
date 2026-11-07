/**
 * Phase 61 追加修（#7）：实时刷新后的分页回退 —— 边界契约。
 *
 * 关键约束：**只回退一页**（返回单次目标页，不做递归），否则「数据全空」时会连退到第 1 页、
 * 或在极端情况下反复重拉。
 */
import { describe, expect, it } from 'vitest'

import { nextPageAfterRefresh } from '@/utils/archivePagination'

describe('实时刷新后的分页回退', () => {
  it('这一页有数据 → 不回退', () => {
    expect(nextPageAfterRefresh(20, 3)).toBeNull()
    expect(nextPageAfterRefresh(1, 5)).toBeNull()
  })

  it('第 1 页为空 → 不回退（没有上一页可退）', () => {
    expect(nextPageAfterRefresh(0, 1)).toBeNull()
  })

  it('第 N 页为空（N>1）→ 只回退一页', () => {
    expect(nextPageAfterRefresh(0, 3)).toBe(2)
    // 只退一页：即使数据全空也不会一次退到第 1 页
    expect(nextPageAfterRefresh(0, 9)).toBe(8)
  })
})
