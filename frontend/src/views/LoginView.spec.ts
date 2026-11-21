/** 联调快捷登录：2 个系统账号 + 3 位教研室主任 + 每室 2 位教师代表，按钮显示真实姓名。 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(): string {
  const fileUrl = new URL('./LoginView.vue', import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

describe('联调快捷登录账号', () => {
  it('显示真实姓名而不是角色名，并包含 6 位教师代表', () => {
    // 2026-11-18：按《信息-2026年基础工作量统计表》真实花名册重建（登录名 = 工号）；
    // 旧测试账号（张三 / 王海峰 / 孙丽…）一个都不许再出现在快捷登录里。
    const code = source()
    const names = [
      '张明',
      '李建国',
      '刘跃娟',
      '白雪峰',
      '崔文娟',
      '赵峻',
      '李学沧',
      '韩晓乐',
      '邢开原',
      '毕禛',
      '张秀秀',
    ]
    for (const name of names) expect(code).toContain(`label: '${name}'`)
    expect(code.match(/role: 'TEACHER'/g)).toHaveLength(6)
    for (const gone of ['张三', '王小明', '王海峰', '孙丽', '周强', '钱伟', '赵德海']) {
      expect(code).not.toContain(`label: '${gone}'`)
    }
  })
})
