/**
 * Phase 208：手工上传建档、从未提交的草稿，关闭详情时提示并可直接丢弃。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

describe('Phase 208：关闭详情可丢弃手工未提交草稿', () => {
  it('ArchiveDetailDrawer 接入 discard-draft 并读取后端能力位', () => {
    const drawer = source('./components/ArchiveDetailDrawer.vue')
    expect(drawer).toContain('discardDraftArchive(')
    expect(drawer).toContain('can_discard_draft === true')
    expect(drawer).toContain('放弃并离开')
    expect(drawer).toContain('继续填写')
  })
})
