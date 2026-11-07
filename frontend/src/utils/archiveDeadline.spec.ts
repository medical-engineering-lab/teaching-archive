import { describe, expect, it } from 'vitest'
import { archiveDeadline } from './archiveDeadline'

describe('archiveDeadline（Phase 91b 1：整档截止口径）', () => {
  it('多份材料只有一份有 deadline -> 取它（不再显示未设截止）', () => {
    expect(archiveDeadline([{ deadline: null }, { deadline: '2027-08-31' }, {}])).toBe('2027-08-31')
  })

  it('多份都有 -> 取最晚（与详情 max 口径一致）', () => {
    expect(
      archiveDeadline([{ deadline: '2027-08-03' }, { deadline: '2027-08-31' }, { deadline: '2026-12-01' }]),
    ).toBe('2027-08-31')
  })

  it('全空 / 空数组 / null -> null（调用方回落「未设截止」）', () => {
    expect(archiveDeadline([])).toBeNull()
    expect(archiveDeadline(null)).toBeNull()
    expect(archiveDeadline([{ deadline: null }, {}])).toBeNull()
  })

  it('单份材料 -> 与改动前行为一致（回归）', () => {
    expect(archiveDeadline([{ deadline: '2027-08-31' }])).toBe('2027-08-31')
    expect(archiveDeadline([{ deadline: null }])).toBeNull()
  })
})
