import { describe, expect, it } from 'vitest'
import {
  EDITABLE_MAINTENANCE_STATUSES,
  maintenanceStatusLabel,
  maintenanceStatusTag,
  normalizeMaintenanceStatus,
  SUBMITTABLE_MAINTENANCE_STATUSES,
  termLabel,
} from './maintenanceStatus'

describe('维护项状态映射（Phase 25 方案第四章「我的档案」）', () => {
  it('状态标签覆盖方案列出的全部口径', () => {
    expect(maintenanceStatusLabel('pending')).toBe('待维护')
    expect(maintenanceStatusLabel('draft')).toBe('草稿')
    expect(maintenanceStatusLabel('submitted')).toBe('已提交')
    expect(maintenanceStatusLabel('reviewing')).toBe('审核中')
    expect(maintenanceStatusLabel('archived')).toBe('已归档')
    expect(maintenanceStatusLabel('rejected')).toBe('已退回')
    // 与既有任务项「待提交」区分开，教师端不复用 taskStatus 标签
    expect(maintenanceStatusLabel('pending')).not.toBe('待提交')
  })

  it('Phase 64 年度记录状态机（不再走审核）', () => {
    expect(maintenanceStatusLabel('draft')).toBe('草稿')
    // Phase 153 C3：`finalized` 全站统一显示「已提交」（原「已确认」）
    expect(maintenanceStatusLabel('finalized')).toBe('已提交')
    expect(maintenanceStatusLabel('cancelled')).toBe('已取消')
    expect(maintenanceStatusTag('finalized')).toBe('success')
  })

  it('Phase 68：没有 locked —— 存量 locked 归一是「已提交」', () => {
    // 后端读时归一 + 迁移 0052 落库归一，前端不再把它当作一个独立状态
    expect(normalizeMaintenanceStatus('locked')).toBe('finalized')
    expect(maintenanceStatusTag('locked')).toBe('warning') // 仅存量兜底标签
  })

  it('Phase 68：草稿与已提交都可继续编辑（提交只是状态标记）', () => {
    expect([...EDITABLE_MAINTENANCE_STATUSES]).toEqual(['draft', 'finalized'])
    expect(EDITABLE_MAINTENANCE_STATUSES.includes('finalized')).toBe(true)
    // 真正不能编辑的只有「已取消」（需管理员撤销取消）
    expect(EDITABLE_MAINTENANCE_STATUSES.includes('cancelled')).toBe(false)
  })

  it('未知状态回退为原值（不吞掉后端新增状态）', () => {
    expect(maintenanceStatusLabel('weird')).toBe('weird')
    expect(maintenanceStatusTag('weird')).toBe('info')
  })

  it('只有待维护 / 草稿 / 已退回可重新提交（项目协作人历史链路）', () => {
    expect([...SUBMITTABLE_MAINTENANCE_STATUSES]).toEqual(['pending', 'rejected', 'draft'])
  })

  it('学年学期文案：year 存起始年', () => {
    expect(termLabel(2025, 1)).toBe('2025-2026 第一学期')
    expect(termLabel(2025, 2)).toBe('2025-2026 第二学期')
    expect(termLabel(2025, 0)).toBe('2025-2026 全学年')
  })
})
