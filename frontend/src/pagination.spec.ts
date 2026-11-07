import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * 跨模块守卫：后端分页统一上限 100
 * （`docs/api.md`「page_size 最大 100」；`backend/app/api/deps.py::pagination_params` le=100）。
 * 任何 page_size 字面量超过 100 都会使请求直接 422 —— 组织页曾因 listRooms / listUsers
 * 传 200 导致整页 load() 失败、表现为「无法创建组织」。
 */
const MAX_PAGE_SIZE = 100

function collectSourceFiles(dir: string, acc: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) collectSourceFiles(full, acc)
    else if (/\.(ts|vue)$/.test(name) && !name.endsWith('.spec.ts')) acc.push(full)
  }
  return acc
}

describe('分页参数契约（page_size ≤ 100）', () => {
  it('源码中不存在超过后端上限的 page_size 字面量', () => {
    const offenders: string[] = []
    for (const file of collectSourceFiles(join(process.cwd(), 'src'))) {
      const text = readFileSync(file, 'utf8')
      const re = /page_size\s*[:=]\s*(\d+)/g
      let match: RegExpExecArray | null
      while ((match = re.exec(text)) !== null) {
        if (Number(match[1]) > MAX_PAGE_SIZE) {
          offenders.push(`${file} -> page_size=${match[1]}`)
        }
      }
    }
    expect(offenders, offenders.join('\n')).toEqual([])
  })
})
