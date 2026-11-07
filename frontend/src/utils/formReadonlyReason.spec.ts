import { describe, expect, it } from 'vitest'

import { FORM_READONLY_REASON_FALLBACK, readonlyHint } from './formReadonlyReason'

describe('readonlyHint（Phase 71：只读原因唯一映射）', () => {
  it('可编辑（空原因）返回 null，不显示提示', () => {
    expect(readonlyHint(null)).toBeNull()
    expect(readonlyHint(undefined)).toBeNull()
    expect(readonlyHint('')).toBeNull()
  })

  it('材料已删除 → 提示撤销取消（不再是视图推断）', () => {
    expect(readonlyHint('maintenance_cancelled')).toBe('该材料已删除，不可再编辑；如需恢复请联系管理员「撤销取消」。')
  })

  it('已过截止（Phase 72）→ 提示联系教研室', () => {
    expect(readonlyHint('deadline_passed')).toBe('已到截止时间并自动提交，如需修改请联系教研室。')
  })

  it('任务环节锁定 → 已提交 / 审核中 / 已完成', () => {
    expect(readonlyHint('task_item_locked')).toBe('当前任务环节已锁定（已提交 / 审核中 / 已完成），不能再修改。')
  })

  it('档案状态闸门 → 提示发起修改申请', () => {
    const hint = readonlyHint('archive_status')
    expect(hint).toContain('已提交 / 审核中 / 已归档')
    expect(hint).toContain('修改申请')
  })

  it('未识别的枚举值回落兜底文案，不抛错', () => {
    expect(readonlyHint('something_new')).toBe(FORM_READONLY_REASON_FALLBACK)
  })
})
