/**
 * Phase 88 / 90 / 105 / 116：材料上传入口的源码契约。
 *
 * 历史背景：UploadMaterialDialog 曾在多处列表复用；后续版本已把上传统一收口到
 * 档案详情「材料清单」，该组件不再被任何生产代码引用，已随死代码清理删除。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = fileUrl.pathname.replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

describe('材料上传入口：列表不再直连上传', () => {
  const LIST_CONSUMERS = ['MyMaintenancePanel', 'MaintenanceConfigPanel']

  it.each(LIST_CONSUMERS)('%s 只显示不可点提示', (name) => {
    const raw = source('./components/' + name + '.vue')
    expect(raw).not.toContain('UploadMaterialDialog')
    expect(raw).not.toContain('/entries/upload')
    expect(raw).toContain("return '上传文件'")
  })

  it('教师端档案列表也不挂上传弹窗', () => {
    const raw = source('./components/TeacherArchiveTabs.vue')
    expect(raw).not.toContain('UploadMaterialDialog')
    expect(raw).not.toContain('@click="openUploadMaterial(row)"')
    expect(raw).toContain("return '上传文件'")
  })
})

describe('材料上传唯一实现：ArchiveEntryContent / FormFillView', () => {
  it('ArchiveEntryContent 支持代负责人上传', () => {
    const raw = source('./components/ArchiveEntryContent.vue')
    expect(raw).toContain('const canDelegateUpload = computed(')
    expect(raw).toContain('uploadArchiveEntry(archiveId, file, null, uploadOwnerUserId.value)')
    expect(raw).toContain("authStore.hasPermission('maintenance:configure')")
  })

  it('两个上传入口（上传即建材料 / 替换文件材料正文）都过附件预检', () => {
    const raw = source('./components/ArchiveEntryContent.vue')
    // Phase 154：「上传即建材料」+「替换文件材料正文」是仅有的两个文件入口，
    // 两者都必须先过同一份预检（扩展名只认后端下发清单）。
    expect(raw.match(/attachmentUploadError\(/g)).toHaveLength(2)
    expect(raw).toContain('async function onUploadMaterial(')
    expect(raw).toContain('async function onReplaceFile(')
    // 旧的多附件「行内上传」入口已删除（附件弹窗随之下线）
    expect(raw).not.toContain('onUploadRowAttachment')
  })

  it('上传预检的扩展名清单只来自后端策略', () => {
    // Phase 154：材料上传的正文编辑侧只剩 `ArchiveEntryContent`（`FormFillView`
    // 已不再接受附件上传 —— 表单材料只能填表格，文件材料由材料清单上传）。
    const raw = source('./components/ArchiveEntryContent.vue')
    const calls = raw.match(/attachmentUploadError\([^)]*\)/gs) ?? []
    expect(calls.length).toBeGreaterThan(0)
    for (const call of calls) {
      expect(call, ' 的 ' + call + ' 未接后端下发清单').toMatch(/allowed_extensions/)
    }
    expect(raw).toContain("from '@/utils/uploadPolicy'")
    expect(raw).not.toContain('ATTACHMENT_ACCEPT_EXTENSIONS')

    // 反向守卫：`FormFillView` 不再持有上传预检 / 上传错误提示
    const fill = source('./views/FormFillView.vue')
    expect(fill).not.toContain('attachmentUploadError')
  })
})

describe('旁路：归档后修改申请附件走另一条链', () => {
  it('ArchiveDetailDrawer 不接材料上传预检', () => {
    const raw = source('./components/ArchiveDetailDrawer.vue')
    expect(raw).not.toContain('attachmentUploadError')
    expect(raw).not.toContain("from '@/utils/uploadPolicy'")
  })

  it('attachment 工具不再持有本地扩展名快照', () => {
    const raw = source('./utils/attachment.ts')
    expect(raw).not.toContain('ATTACHMENT_ACCEPT_EXTENSIONS')
    expect(raw).not.toContain('ATTACHMENT_ACCEPT')
    expect(raw).not.toContain("'.docx'")
    expect(raw).not.toContain("'.gif'")
  })
})
