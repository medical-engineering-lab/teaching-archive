/**
 * 填报页动作分流契约：档案型统一「保存并返回」，任务通道保留「保存草稿 + 提交」。
 *
 * 旧的 materialRevisionNo 提交门槛随统一改造下线，本文件改为盯住两条通道不能串线。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

describe('填报页动作分流', () => {
  const raw = source('./views/FormFillView.vue')

  it('档案型：保存并返回 + 返回详情，提交 / 审核 / 废弃不在填报页', () => {
    expect(raw).toContain('<template v-if="archiveEditId">')
    expect(raw).toContain('保存并返回')
    expect(raw).toContain("archiveEditId ? '返回详情' : '返回任务中心'")
    expect(raw).not.toContain('submitArchiveAmend')
    expect(raw).not.toContain('discardArchiveAmend')
  })

  it('任务通道：保留保存草稿 + 提交，不显示返回详情', () => {
    expect(raw).toContain('<template v-else>')
    expect(raw).toContain('保存草稿')
    expect(raw).toContain('{{ submitActionLabel }}')
    expect(raw).toContain("await router.push('/task-center')")
  })
})
