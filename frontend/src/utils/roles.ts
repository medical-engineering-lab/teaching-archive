/**
 * 人员权限标签的统一口径（与后端 user_repository.primary_role_code 一致）。
 *
 * 2026-10-01：所有「显示人物」的位置（人员列表、成员下拉、负责人筛选…）
 * 都用它取主角色，再交给 RoleTag.vue 渲染彩色方框。
 */

const ROLE_ORDER: Record<string, number> = {
  SUPER_ADMIN: 4,
  COLLEGE_ADMIN: 3,
  // Phase 346：档案检查的可见范围与学院同级（COLLEGE），但没有档案写权限
  // → 显示优先级排学院之后、教研室之前（谁同时是学院管理员+检查员，标签显示「学院」）
  ARCHIVE_INSPECTOR: 2.5,
  DEPARTMENT_ADMIN: 2,
  TEACHER: 1,
}

export interface RoleLike {
  code: string
}

/** 多角色取权级最高者；无角色返回 null（不渲染方框）。 */
export function primaryRoleCode(roles?: RoleLike[] | null): string | null {
  if (!roles || roles.length === 0) return null
  const codes = roles.map((role) => role.code)
  codes.sort((a, b) => (ROLE_ORDER[b] ?? 0) - (ROLE_ORDER[a] ?? 0))
  return codes[0] ?? null
}

/**
 * 纯教研管理员：有 `DEPARTMENT_ADMIN`，且**没有**比它权级更高的
 * `COLLEGE_ADMIN` / `SUPER_ADMIN`（Phase 179）。
 *
 * 三处共用这一份判定，不允许各写一份 `includes` 组合：
 * ① 人员页瘦身（`OrgPermissionView`）；② 菜单文案（`menuMatrix.resolveOrgMenuTitle`）；
 * ③ 人员列表「所属学院 / 教研室」列显隐（`UsersView`）。
 *
 * 多角色账号一律按「最高权级」处理 —— 与 `ROLE_ORDER` 的次序同源：
 * 教研 + 学院 / 超管 都不算「纯教研」，页面与文案保持完整形态。
 */
export function isDepartmentOnlyAdmin(roles?: string[] | null): boolean {
  if (!roles || roles.length === 0) return false
  const codes = new Set(roles)
  return (
    codes.has('DEPARTMENT_ADMIN') && !codes.has('COLLEGE_ADMIN') && !codes.has('SUPER_ADMIN')
  )
}
