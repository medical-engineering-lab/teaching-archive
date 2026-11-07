import { describe, expect, it } from 'vitest'
import {
  canSubmitItem,
  itemStatusLabel,
  itemStatusTag,
  taskStatusLabel,
  taskStatusTag,
} from './taskStatus'

describe('任务状态展示映射（Phase 16.4 审核闭环）', () => {
  it('任务项 8 状态均有中文标签与色值', () => {
    expect(itemStatusLabel('pending')).toBe('待提交')
    expect(itemStatusLabel('submitted')).toBe('已提交')
    expect(itemStatusLabel('reviewing')).toBe('待审核')
    expect(itemStatusLabel('rejected')).toBe('已退回')
    expect(itemStatusLabel('completed')).toBe('已完成')
    expect(itemStatusLabel('overdue')).toBe('已逾期')
    expect(itemStatusLabel('waived')).toBe('已豁免')
    expect(itemStatusLabel('cancelled')).toBe('已取消')
    // 未知状态原样回退，不抛错
    expect(itemStatusLabel('unknown')).toBe('unknown')
    expect(itemStatusTag('unknown')).toBe('info')
    expect(itemStatusTag('completed')).toBe('success')
    expect(itemStatusTag('rejected')).toBe('danger')
  })

  it('任务汇总状态映射（不新增任务级状态，由计数派生）', () => {
    expect(taskStatusLabel('pending')).toBe('进行中')
    expect(taskStatusLabel('partial')).toBe('部分完成')
    expect(taskStatusLabel('completed')).toBe('已完成')
    expect(taskStatusTag('overdue')).toBe('danger')
    expect(taskStatusTag('partial')).toBe('warning')
  })

  it('可提交状态与后端 submit_item 前置一致（pending/overdue/rejected）', () => {
    expect(canSubmitItem('pending')).toBe(true)
    expect(canSubmitItem('overdue')).toBe(true)
    expect(canSubmitItem('rejected')).toBe(true)
    // 已提交/待审核/已完成 不可重复提交
    expect(canSubmitItem('submitted')).toBe(false)
    expect(canSubmitItem('reviewing')).toBe(false)
    expect(canSubmitItem('completed')).toBe(false)
    expect(canSubmitItem('waived')).toBe(false)
  })
})
