/**
 * Phase 191：进入档案中心不再自动物理清理草稿。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

describe('Phase 191：管理端不再自动清理草稿', () => {
  const view = source('./views/ArchivesView.vue')

  it('ArchivesView 不再引入或调用 discardStaleDrafts', () => {
    expect(view).not.toContain('discardStaleDrafts')
    expect(view).not.toContain('discardDraftArchive')
  })
})
