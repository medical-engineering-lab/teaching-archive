/**
 * Phase 221：栏目「填报类型」（文件上传 / 表格 / 自动计算）在前端的落地。
 *
 * 用户 2026-11-19 给了 81 项清单，把每个档案条目定为三种填报形态之一。
 * 类型是**栏目固有属性**（后端 `archive_category.entry_mode`），前端只负责：
 * 1) 类型定义与接口字段跟上（`api/business.ts`）；
 * 2) 表格配置页按栏目显示类型标签与「未配表」提示（`ConfigCenterView.vue`）。
 *
 * 这些都是「加一处、删一处」的改动，用源码审查盯住，避免有人把类型标签删了或
 * 在前端另造一套口径（真正约束在后端：建档继承 + 上传白名单）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

const api = source('./api/business.ts')
const view = source('./views/ConfigCenterView.vue')

describe('Phase 221 接口类型', () => {
  it('CategoryNode 暴露 entry_mode / needs_evidence', () => {
    expect(api).toContain('export type EntryMode = \'UPLOAD\' | \'FORM\' | \'AUTO\'')
    expect(api).toContain('entry_mode?: EntryMode')
    expect(api).toContain('needs_evidence?: boolean')
  })
})

describe('Phase 221 表格配置页显示类型', () => {
  it('三种类型都有中文标签，且标签是唯一来源', () => {
    expect(view).toContain("UPLOAD: '文件上传'")
    expect(view).toContain("FORM: '表格'")
    expect(view).toContain("AUTO: '自动计算'")
    expect(view).toContain('ENTRY_MODE_LABELS[group.entryMode]')
  })

  it('栏目分组携带类型与佐证标记', () => {
    expect(view).toContain('entryMode: cat.entry_mode ?? \'FORM\'')
    expect(view).toContain('needsEvidence: Boolean(cat.needs_evidence)')
    expect(view).toContain('需佐证材料')
  })

  it('表格类没配表要明确提示，不能让人以为能填', () => {
    // 用户口径：先只标记类型，模板以后再建 —— 所以界面必须说清「暂时只能传附件」
    expect(view).toContain("group.entryMode !== 'UPLOAD' && !group.forms.length")
    expect(view).toContain('尚未配置在线表格')
  })

  it('文件上传类**不列在线表格**（Phase 223 用户裁定，推翻「仅作备用」）', () => {
    // 2026-11-19 用户指出：「系部发展史是文件类型的你弄错了类型」——
    // 条目下面还挂着（停用的）演示表，会让人以为这是个「表格」条目。
    // 现在 UPLOAD 类分组直接跳过表，只留 word 模板入口。
    expect(view).toContain("if (group.entryMode === 'UPLOAD') continue")
    expect(view).not.toContain('仅作备用')
  })

  it('防回归：前端不得自己推导档案模式（口径只有后端一处）', () => {
    expect(view).not.toContain('ATTACHMENT_ONLY')
    expect(view).not.toContain('FORM_AND_ATTACHMENT')
  })
})
