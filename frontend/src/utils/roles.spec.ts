/**
 * Phase 179：`isDepartmentOnlyAdmin` —— 「纯教研管理员」的唯一判定口径。
 *
 * 这个判定同时决定三件事，任一处走偏都会出现「页面只剩人员、菜单却叫人员与组织」
 * 这类自相矛盾的形态：
 * ```text
 * ① 人员页瘦身（OrgPermissionView）：是否渲染搜索卡 / 组织树 / 页签
 * ② 菜单文案（menuMatrix.resolveOrgMenuTitle）：叫「人员」还是「人员与组织」
 * ③ 组织列显隐（UsersView）：是否渲染「所属学院 / 教研室」列
 * ```
 * 所以这里把边界钉死：**必须有 DEPARTMENT_ADMIN，且不能同时持有更高权级的
 * COLLEGE_ADMIN / SUPER_ADMIN**（多角色按最高权级处理，与 `ROLE_ORDER` 同源）。
 */
import { describe, expect, it } from 'vitest'

import { isDepartmentOnlyAdmin, primaryRoleCode } from './roles'

describe('isDepartmentOnlyAdmin', () => {
  it('只有 DEPARTMENT_ADMIN → true', () => {
    expect(isDepartmentOnlyAdmin(['DEPARTMENT_ADMIN'])).toBe(true)
  })

  it('教研 + 教师 → 仍是纯教研（教师不会抬高权级）', () => {
    expect(isDepartmentOnlyAdmin(['DEPARTMENT_ADMIN', 'TEACHER'])).toBe(true)
  })

  it('教研 + 学院 → false（组织页还在，不能瘦身）', () => {
    expect(isDepartmentOnlyAdmin(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN'])).toBe(false)
  })

  it('教研 + 超管 → false', () => {
    expect(isDepartmentOnlyAdmin(['DEPARTMENT_ADMIN', 'SUPER_ADMIN'])).toBe(false)
  })

  it('没有 DEPARTMENT_ADMIN 的角色组合一律 false', () => {
    for (const roles of [
      ['TEACHER'],
      ['COLLEGE_ADMIN'],
      ['SUPER_ADMIN'],
      ['COLLEGE_ADMIN', 'TEACHER'],
      ['SUPER_ADMIN', 'COLLEGE_ADMIN'],
    ]) {
      expect(isDepartmentOnlyAdmin(roles)).toBe(false)
    }
  })

  it('空 / null / undefined → false（不放大权限）', () => {
    expect(isDepartmentOnlyAdmin([])).toBe(false)
    expect(isDepartmentOnlyAdmin(null)).toBe(false)
    expect(isDepartmentOnlyAdmin(undefined)).toBe(false)
  })

  it('与 primaryRoleCode 同源：多角色取权级最高者', () => {
    expect(primaryRoleCode([{ code: 'DEPARTMENT_ADMIN' }, { code: 'TEACHER' }])).toBe(
      'DEPARTMENT_ADMIN',
    )
    expect(primaryRoleCode([{ code: 'DEPARTMENT_ADMIN' }, { code: 'COLLEGE_ADMIN' }])).toBe(
      'COLLEGE_ADMIN',
    )
  })
})
