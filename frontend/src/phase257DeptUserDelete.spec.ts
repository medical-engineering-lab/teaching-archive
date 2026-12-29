/**
 * Phase 257（2026-12-02 用户裁决，截图是教研室主任的「人员」页）：
 *
 * > 人员管理应该删除人员的操作
 *
 * 排查结论：**前端按钮早就写好了**（`UsersView` 的「删除」→ `deleteUser` → 二次确认），
 * 后端接口也在（`DELETE /users/{id}` = 软删除）。教研室主任看不到它，是因为
 * `_DEPARTMENT_ADMIN_PERMISSIONS` 里**没有 `user:delete`**（学院/超管有）。
 *
 * 定案：给教研室主任补这个权限码。删除仍是**软删除 + 多道守卫**：
 * 只能删本教研室的人、不能删自己、不能删权限更高的人、名下有未完成任务/未归档档案时 409。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const BOOTSTRAP = source('../../backend/app/core/bootstrap_data.py')
const USER_SERVICE = source('../../backend/app/services/user_service.py')
const USERS_VIEW = source('./views/UsersView.vue')

/** 取某个角色权限常量的内容（从 `_X = [` 到配对的 `]`）。 */
function permissionBlock(name: string): string {
  const head = BOOTSTRAP.indexOf(`${name} = [`)
  expect(head, `找不到 ${name}`).toBeGreaterThan(-1)
  const end = BOOTSTRAP.indexOf(']', head)
  return BOOTSTRAP.slice(head, end)
}

describe('Phase 257 §1 教研室主任有 user:delete', () => {
  it('教研室权限里有它，学院 / 超管本来就有', () => {
    expect(permissionBlock('_DEPARTMENT_ADMIN_PERMISSIONS')).toContain('"user:delete"')
    expect(permissionBlock('_COLLEGE_ADMIN_PERMISSIONS')).toContain('"user:delete"')
    // 教师不该有（删人是管理动作）
    expect(permissionBlock('_TEACHER_PERMISSIONS')).not.toContain('"user:delete"')
  })
})

describe('Phase 257 §2 删除仍是软删除 + 多道守卫（不是放开乱删）', () => {
  it('service 层守卫一条不少', () => {
    const head = USER_SERVICE.indexOf('async def delete_user(')
    const body = USER_SERVICE.slice(head, USER_SERVICE.indexOf('async def set_roles(', head))
    expect(body).toContain('_ensure_user_manage_scope(principal, user)') // 只能删自己范围内的人
    expect(body).toContain('user.id == principal.user_id') // 不能删自己
    expect(body).toContain('_ensure_not_higher_privilege(session, principal, user)') // 不能删权限更高的人
    expect(body).toContain('count_unfinished_items_for_user') // 有未完成任务 → 拦
    expect(body).toContain('count_unarchived_for_user') // 有未归档档案 → 拦
    expect(body).toContain('user_repository.soft_delete') // 软删除，不是物理删
  })
})

describe('Phase 257 §3 前端按钮与确认文案（原本就绪，防回退）', () => {
  it('「删除」按 canDelete 显隐，且要求能管这一行', () => {
    expect(USERS_VIEW).toContain("const canDelete = computed(() => authStore.hasPermission('user:delete'))")
    expect(USERS_VIEW).toContain('v-if="canDelete && canManageRow(row)"')
    expect(USERS_VIEW).toContain('@click="onDelete(row)"')
  })

  it('二次确认说清「软删除 + 需先交接」', () => {
    const head = USERS_VIEW.indexOf('async function onDelete(')
    const body = USERS_VIEW.slice(head, head + 900)
    expect(body).toContain('确认删除')
    expect(body).toContain('软删除')
    expect(body).toContain('需先完成交接')
    expect(body).toContain('deleteUser(row.id)')
  })
})
