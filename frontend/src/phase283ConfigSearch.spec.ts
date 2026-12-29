/**
 * Phase 283（2026-12-03 用户反馈「表格配置中为什么看不到」）：
 *
 * ```text
 * 病象  刚补的 4 张表（S4-1~S4-4）在「表格配置」里搜不到：搜 S4-1 出来 81 个栏目组
 *       （80 个是空的），搜 T23（栏目编号）直接 0 结果 —— 搜索框却写着"栏目编号 / 表号 / 表名"。
 * 根因  ① 前端只过滤"表"，不收起无关栏目组；② 关键词不匹配栏目编号；③ 后端关键词只认表名。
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

const VIEW = source('./views/ConfigCenterView.vue')
const SERVICE = source('../../backend/app/services/form_service.py')

describe('Phase 283 §1 前端：搜索结果收组 + 认栏目编号', () => {
  it('统一的表命中判据（表号 / 主题码 / form_no / 表名）', () => {
    expect(VIEW).toContain('function formMatchesKeyword(')
    expect(VIEW).toContain("[form.display_no ?? '', form.theme_code ?? '', form.form_no, form.name]")
  })

  it('搜到栏目编号/名称时，挂上该栏目的**全部**表', () => {
    expect(VIEW).toContain('const matchedGroupCodes = new Set<string>()')
    expect(VIEW).toContain('group.code.toLowerCase().includes(kw)')
    expect(VIEW).toContain('if (kw && !matchedGroupCodes.has(cat.code) && !formMatchesKeyword(form, kw)) continue')
  })

  it('有关键词时只保留命中的栏目，别让 80 个空组把结果埋掉', () => {
    expect(VIEW).toContain('return sorted.filter((group) => group.forms.length > 0 || matchedGroupCodes.has(group.code))')
  })
})

describe('Phase 283 §2 后端：关键词四路都认', () => {
  it('表名 / form_no / 展示表号 / 所属栏目编号或名称', () => {
    const head = SERVICE.indexOf('async def list_forms(')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def ', head + 10))
    expect(body).toContain('ArchiveForm.name.ilike(like)')
    expect(body).toContain('ArchiveForm.form_no.ilike(like)')
    expect(body).toContain("func.concat(")
    expect(body).toContain('ArchiveCategory.code.ilike(like)')
    expect(body).toContain('ArchiveCategory.name.ilike(like)')
  })
})
