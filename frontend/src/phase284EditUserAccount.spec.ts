/**
 * Phase 284（2026-12-03 用户口径，截图「编辑人员」只有姓名/学院/教研室）：
 *
 * > 编辑里需要修改用户名和工号
 *
 * ```text
 * 改前  用户名 / 工号 只在「新增人员」出现（v-if="!editingId"），编辑时改不了；
 *       后端 UserUpdate 也写明"登录名不可修改"。
 * 改后  两者编辑态可改：后端加唯一性校验（重名 409），前端回填 + 提交带上。
 *       改用户名 = 改登录名，改完要用新用户名登录。
 * ```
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

const VIEW = source('./views/UsersView.vue')
const API = source('./api/admin.ts')
const SCHEMA = source('../../backend/app/schemas/users.py')
const SERVICE = source('../../backend/app/services/user_service.py')

describe('Phase 284 编辑人员可改用户名 / 工号', () => {
  it('弹窗里用户名与工号不再只在新增态出现', () => {
    expect(VIEW).toContain('<el-form-item label="用户名" required>')
    expect(VIEW).toContain('<el-form-item label="工号" required>')
    expect(VIEW).not.toContain('v-if="!editingId" label="用户名"')
    expect(VIEW).not.toContain('v-if="!editingId" label="工号"')
  })

  it('打开编辑时回填用户名与工号（否则一保存就把账号清空）', () => {
    const head = VIEW.indexOf('async function openEdit(')
    const body = VIEW.slice(head, head + 400)
    expect(body).toContain("form.username = row.username ?? ''")
    expect(body).toContain("form.employee_no = row.employee_no ?? ''")
  })

  it('提交时带上两个字段，API 类型也支持', () => {
    expect(VIEW).toContain('username: form.username.trim(),')
    expect(VIEW).toContain('employee_no: form.employee_no.trim(),')
    expect(API).toContain('username: string')
  })

  it('后端允许改用户名，并做唯一性校验（重名 409）', () => {
    expect(SCHEMA).toContain('class UserUpdate(BaseModel):')
    expect(SCHEMA).toContain('username: str | None = Field(default=None, min_length=3, max_length=50)')
    expect(SERVICE).toContain('get_active_by_username(session, new_username)')
    expect(SERVICE).toContain('raise conflict("用户名已存在", ErrorCode.DUPLICATE_KEY)')
  })
})
