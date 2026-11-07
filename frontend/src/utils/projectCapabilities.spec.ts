import { describe, expect, it } from 'vitest'

import type { ProjectCapabilities } from '@/api/maintenance'
import {
  emptyCapabilities,
  fieldHint,
  isFieldEditable,
  lockedHint,
  PROJECT_CONFIG_FIELDS,
  PROJECT_CONFIG_FIELD_LABELS,
  sourceText,
} from './projectCapabilities'

function caps(overrides: Partial<ProjectCapabilities> = {}): ProjectCapabilities {
  return { ...emptyCapabilities(), ...overrides }
}

describe('projectCapabilities', () => {
  it('默认全 false（未加载到配置时不放大权限）', () => {
    const empty = emptyCapabilities()
    for (const field of PROJECT_CONFIG_FIELDS) {
      expect(isFieldEditable(empty, field)).toBe(false)
    }
  })

  it('caps 为空 / undefined 一律不可编辑', () => {
    for (const field of PROJECT_CONFIG_FIELDS) {
      expect(isFieldEditable(null, field)).toBe(false)
      expect(isFieldEditable(undefined, field)).toBe(false)
    }
  })

  it('8 个能力位与 8 个字段一一对应', () => {
    expect(PROJECT_CONFIG_FIELDS).toHaveLength(8)
    const all = caps({
      can_edit_mode: true,
      can_edit_category: true,
      can_edit_form_scope: true,
      can_edit_form_assignment: true,
      can_edit_owner: true,
      can_edit_members: true,
      can_edit_deadline: true,
      can_edit_remark: true,
    })
    for (const field of PROJECT_CONFIG_FIELDS) {
      expect(isFieldEditable(all, field)).toBe(true)
    }
  })

  it('Phase 69：表格范围被锁，但逐表分配与协作人仍可改', () => {
    // 学院定了「哪些表」≠ 不能给人分表 —— 这是字段级锁定与旧「整页禁用」的关键差别
    const c = caps({ can_edit_form_assignment: true, can_edit_members: true })
    expect(isFieldEditable(c, 'form_scope')).toBe(false)
    expect(isFieldEditable(c, 'form_assignment')).toBe(true)
    expect(isFieldEditable(c, 'members')).toBe(true)
  })

  it('lockedHint：可编辑返回 null，不可编辑返回「{字段}已由学院设置」', () => {
    const c = caps({ can_edit_mode: true })
    expect(lockedHint(c, 'mode')).toBeNull()
    expect(lockedHint(c, 'deadline')).toBe('截止日期已由学院设置')
    expect(lockedHint(c, 'remark')).toBe('项目说明已由学院设置')
  })

  it('fieldHint：提示**带字段名**，避免连着几个「学院已设置」看不出说的是谁', () => {
    const c = caps({ can_edit_mode: true })
    expect(fieldHint(c, 'mode', { source: 'COLLEGE' })).toBe('档案模式已由学院设置')
    expect(fieldHint(c, 'deadline', { source: 'DEPARTMENT' })).toBe('截止日期已由教研室设置')
    expect(fieldHint(c, 'form_scope', { source: 'ADMIN' })).toBe('表格范围已由管理员设置')
    expect(fieldHint(c, 'deadline', { source: 'SYSTEM' })).toBe('截止日期：系统默认')
    // 无来源：可编辑 → null；不可编辑 → 回落到「{字段}已由学院设置」
    expect(fieldHint(c, 'mode', null)).toBeNull()
    expect(fieldHint(c, 'deadline', null)).toBe('截止日期已由学院设置')
  })

  it('每个字段都有中文标签', () => {
    for (const field of PROJECT_CONFIG_FIELDS) {
      expect(PROJECT_CONFIG_FIELD_LABELS[field]).toBeTruthy()
    }
    expect(PROJECT_CONFIG_FIELD_LABELS.form_scope).toBe('表格范围')
  })

  it('sourceText：按来源给展示文案', () => {
    expect(sourceText({ source: 'COLLEGE' })).toBe('学院已设置')
    expect(sourceText({ source: 'DEPARTMENT' })).toBe('教研室已设置')
    expect(sourceText({ source: 'ADMIN' })).toBe('管理员已设置')
    expect(sourceText({ source: 'OVERRIDE' })).toBe('管理员已设置')
    expect(sourceText({ source: 'SYSTEM' })).toBe('系统默认')
    expect(sourceText(undefined)).toBeNull()
    expect(sourceText(null)).toBeNull()
  })
})
