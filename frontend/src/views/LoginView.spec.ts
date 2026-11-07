/** 联调快捷登录：4 个管理/基座账号 + 8 位教师，按钮显示真实姓名。 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(): string {
  const fileUrl = new URL('./LoginView.vue', import.meta.url)
  return readFileSync(fileUrl.pathname.replace(/^\/+/, ''), 'utf-8')
}

describe('联调快捷登录账号', () => {
  it('显示真实姓名而不是角色名，并包含 8 位教师', () => {
    const code = source()
    const names = [
      '张明',
      '李建国',
      '王海峰',
      '张三',
      '王小明',
      '李晓梅',
      '张伟',
      '刘芳',
      '陈志强',
      '赵敏',
      '周海燕',
    ]
    for (const name of names) expect(code).toContain(`label: '${name}'`)
    expect(code.match(/role: 'TEACHER'/g)).toHaveLength(8)
  })
})
