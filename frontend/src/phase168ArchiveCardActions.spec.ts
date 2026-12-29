/**
 * Phase 191：档案卡片只保留下载 / 恢复 / 撤销。
 * 普通删除、申请删除、批量删除、永久删除全部下线。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

function renderArea(text: string): string {
  const stripped = text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
  const i = stripped.indexOf('<template>')
  return i < 0 ? '' : stripped.slice(i)
}

const CENTER = source('./views/ArchivesView.vue')
const TEACHER = source('./components/TeacherArchiveTabs.vue')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')
const ARCHIVES_API = source('./api/archives.ts')

describe('Phase 195：管理端档案卡片', () => {
  it('渲染下载 / 恢复 / 删除 / 永久删除，不再渲染撤销', () => {
    const tpl = renderArea(CENTER)
    for (const action of ['download', 'restore', 'delete', 'purge']) {
      expect(tpl).toContain('data-action="' + action + '"')
    }
    expect(tpl).not.toContain('data-action="revoke"')
  })

  it('下载按钮只在能力位为真时渲染，不再保留禁用按钮', () => {
    const tpl = renderArea(CENTER)
    expect(tpl).toContain('v-if="row.can_download"')
    expect(tpl).not.toContain(':disabled="!row.can_download"')
  })

  it('单条删除只接受已归档档案', () => {
    const tpl = renderArea(CENTER)
    expect(tpl).toContain('v-else-if="canDeleteArchived(row)"')
    expect(CENTER).toContain("!row.deleted_at && row.status === 'archived' && row.can_delete === true")
    expect(CENTER).toContain('deleteArchiveWithConfirm(')
  })

  it('批量删除只接受已归档档案', () => {
    expect(CENTER).toContain('async function onBatchDelete()')
    expect(CENTER).toContain("item.status !== 'archived'")
    expect(CENTER).toContain('批量删除仅支持已归档档案')
    expect(CENTER).toContain('batchDeleteArchives(')
  })

  it('永久删除只读取后端 can_purge（Phase 274 起只剩行内单条，批量入口下线）', () => {
    expect(CENTER).toContain('return Boolean(row.deleted_at && row.can_purge)')
    expect(CENTER).toContain('canPurgeDeleted(row)')
    expect(CENTER).toContain('async function onPurge(')
    // 「批量永久删除」按钮 / 处理函数 / API 调用都已从页面移除
    expect(CENTER).not.toContain('onBatchPurge')
    // 注释里仍会提到这个词（说明下线原因），所以只钉按钮模板
    expect(CENTER).not.toContain('批量永久删除{{')
    expect(CENTER).not.toContain('batchPurgeArchives(')
  })

  it('无可用动作时显示原因提示，不留空操作区', () => {
    expect(CENTER).toContain('v-if="!hasRowAction(row)"')
    expect(CENTER).toContain('rowActionHint(row)')
    expect(CENTER).toContain('暂无可用操作')
  })

  it('详情抽屉不再接收档案级动作', () => {
    expect(CENTER).not.toContain(':extra-actions')
    expect(CENTER).not.toContain('@extra-action')
    expect(renderArea(DRAWER)).not.toContain('beforeCloseAsync')
  })
})
describe('Phase 191 / Phase 244：教师端档案卡片（能力不变）', () => {
  it('已归档只保留下载；未归档负责人可撤销', () => {
    const tpl = renderArea(TEACHER)
    expect(tpl).toContain('data-action="download"')
    expect(tpl).toContain('data-action="revoke"')
    // Phase 244：四页签合并成 MyArchiveRow 后，能力位仍在行上（后端给，前端不自己判状态）
    expect(tpl).toContain('v-if="row.canRevoke"')
    expect(tpl).toContain('v-if="row.canDownload"')
    expect(tpl).not.toContain('删除')
    expect(tpl).not.toContain('申请删除')
    expect(TEACHER).not.toContain('deleteArchiveWithConfirm')
  })

  it('撤销走统一 revokeArchive，不再有旧 delete 工具', () => {
    expect(TEACHER).toContain('revokeArchive(')
    expect(TEACHER).toContain('promptArchiveRevokeReason(')
  })
})

describe('Phase 195：API 能力位', () => {
  it('保留撤销能力位，并新增批量删除接口', () => {
    expect(ARCHIVES_API).toContain('can_revoke_archive')
    expect(ARCHIVES_API).toContain('revokeArchive(')
    expect(ARCHIVES_API).toContain('batchDeleteArchives(')
    expect(ARCHIVES_API).toContain('batchPurgeArchives(')
    expect(ARCHIVES_API).toContain("'/archives/batch-delete'")
  })
})
