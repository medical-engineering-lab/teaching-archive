/**
 * Phase 69：项目档案「字段级能力」纯函数。
 *
 * 学院和教研室不再共同修改同一个大对象 —— 后端逐字段返回 `capabilities`，
 * 前端**只按这些位**决定按钮 / 输入框的显隐与提示，
 * 不再拼 `config_locked` / `themeLocked` / `formsLocked` / `remarkLocked`。
 *
 * 口径见 `docs/phase69-project-dispatch-field-config.md` §6.1 / §7.1。
 */

import type { ConfigSource, ProjectCapabilities } from '@/api/maintenance'

/** 配置字段（前端侧短名，与后端 `can_edit_*` 一一对应）。 */
export type ProjectConfigField =
  | 'mode'
  | 'category'
  | 'form_scope'
  | 'form_assignment'
  | 'owner'
  | 'members'
  | 'deadline'
  | 'remark'

export const PROJECT_CONFIG_FIELDS: ProjectConfigField[] = [
  'mode',
  'category',
  'form_scope',
  'form_assignment',
  'owner',
  'members',
  'deadline',
  'remark',
]

export const PROJECT_CONFIG_FIELD_LABELS: Record<ProjectConfigField, string> = {
  mode: '档案模式',
  category: '档案主题',
  form_scope: '表格范围',
  form_assignment: '逐表分配',
  owner: '项目负责人',
  members: '协作人',
  deadline: '截止日期',
  remark: '项目说明',
}

/**
 * 前端字段 → 后端 `config_sources` 的 key（用于展示「谁定的」）。
 * `form_assignment` / `members` 是教研室专属、后端**不记来源**，故为空串。
 */
export const PROJECT_CONFIG_SOURCE_KEYS: Record<ProjectConfigField, string> = {
  mode: 'archive_mode',
  category: 'category_id',
  form_scope: 'form_ids',
  form_assignment: '',
  owner: 'owner_user_id',
  members: '',
  deadline: 'deadline',
  remark: 'remark',
}

const CAPABILITY_KEYS: Record<ProjectConfigField, keyof ProjectCapabilities> = {
  mode: 'can_edit_mode',
  category: 'can_edit_category',
  form_scope: 'can_edit_form_scope',
  form_assignment: 'can_edit_form_assignment',
  owner: 'can_edit_owner',
  members: 'can_edit_members',
  deadline: 'can_edit_deadline',
  remark: 'can_edit_remark',
}

/** 全 false（未加载到配置 / 无写权限时的安全默认 —— **一律不可编辑**）。 */
export function emptyCapabilities(): ProjectCapabilities {
  return {
    can_edit_mode: false,
    can_edit_category: false,
    can_edit_form_scope: false,
    can_edit_form_assignment: false,
    can_edit_owner: false,
    can_edit_members: false,
    can_edit_deadline: false,
    can_edit_remark: false,
  }
}

/** 该字段当前是否可编辑。缺省按**不可编辑**处理（不放大权限）。 */
export function isFieldEditable(
  caps: ProjectCapabilities | null | undefined,
  field: ProjectConfigField,
): boolean {
  if (!caps) return false
  return caps[CAPABILITY_KEYS[field]] === true
}

/**
 * 不可编辑时给用户的提示文案；可编辑时返回 `null`。
 *
 * 统一为「{字段}已由学院设置」——后端只在来源为 `COLLEGE` / `ADMIN` / `OVERRIDE` 时置 false。
 */
export function lockedHint(
  caps: ProjectCapabilities | null | undefined,
  field: ProjectConfigField,
): string | null {
  if (isFieldEditable(caps, field)) return null
  return `${PROJECT_CONFIG_FIELD_LABELS[field]}已由学院设置`
}

/** 来源 → 中文主体（用于拼「{字段}已由{主体}设置」）。 */
const SOURCE_ACTORS: Record<string, string> = {
  COLLEGE: '学院',
  DEPARTMENT: '教研室',
  ADMIN: '管理员',
  OVERRIDE: '管理员',
  SYSTEM: '系统',
}

/**
 * 字段的展示提示：**带上字段名**，避免页面上连着几个「学院已设置」看不出说的是谁。
 *
 * - 有来源 → 「{字段}已由{主体}设置」（SYSTEM 特殊化为「{字段}：系统默认」）；
 * - 没有来源但不可编辑 → 回落到 `lockedHint`（「{字段}已由学院设置」）；
 * - 可编辑且无来源 → `null`（不占版面）。
 */
export function fieldHint(
  caps: ProjectCapabilities | null | undefined,
  field: ProjectConfigField,
  source?: ConfigSource | null,
): string | null {
  const actor = SOURCE_ACTORS[source?.source ?? '']
  if (!actor) return lockedHint(caps, field)
  const label = PROJECT_CONFIG_FIELD_LABELS[field]
  if (source?.source === 'SYSTEM') return `${label}：系统默认`
  return `${label}已由${actor}设置`
}

/** 字段来源的展示文案（「学院已设置」/「教研室已设置」/「管理员已设置」/「系统默认」）。 */
export function sourceText(source?: ConfigSource | null): string | null {
  switch (source?.source) {
    case 'COLLEGE':
      return '学院已设置'
    case 'DEPARTMENT':
      return '教研室已设置'
    case 'ADMIN':
    case 'OVERRIDE':
      return '管理员已设置'
    case 'SYSTEM':
      return '系统默认'
    default:
      return null
  }
}
