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
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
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
    // Phase 245：卡片文案随合并逻辑搬到 `utils/myArchives.ts`（无表材料如实说「上传文件」）
    expect(source('./utils/myArchives.ts')).toContain("'上传文件'")
  })
})

describe('材料上传唯一实现：ArchiveEntryContent / FormFillView', () => {
  /**
   * Phase 105 §三 曾让管理员在材料清单里**代负责人上传**（`canDelegateUpload` +
   * `uploadOwnerUserId`，透传 `owner_user_id`）；**Phase 240** 那条链（`+ 新增材料 →
   * 上传文件建材料`）整体下线 —— 代传能力随之消失（行内「上传文件」只挂本人可编辑的空材料）。
   * 本节改为反向守卫：谁再把代传链路加回来，先想清楚 `owner_user_id` 该从哪来。
   */
  it('Phase 240：代负责人上传链路已随「+ 新增材料」入口下线', () => {
    const raw = source('./components/ArchiveEntryContent.vue')
    expect(raw).not.toContain('canDelegateUpload')
    expect(raw).not.toContain('uploadOwnerUserId')
    expect(raw).not.toContain('uploadArchiveEntry')
    expect(raw).not.toContain("authStore.hasPermission('maintenance:configure')")
    // 上传能力仍在：行内「上传文件」→ 替换文件材料正文
    expect(raw).toContain('async function onReplaceFile(')
  })

  it('Phase 240：只剩一个上传入口（替换文件材料正文），预检只有一处', () => {
    const raw = source('./components/ArchiveEntryContent.vue')
    // Phase 154 曾有「上传即建材料」+「替换正文」两个入口；Phase 240 前者下线 → 只剩一个。
    expect(raw.match(/attachmentUploadError\(/g)).toHaveLength(1)
    expect(raw).not.toContain('async function onUploadMaterial(')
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
    // 2026-12-23：预检的第 3 参改为 `uploadPolicyFor(row)`（表29 佐证行用压缩包策略，
    // 其余行用材料链策略）—— 它内部返回的就是后端下发的 `allowed_extensions`。
    expect(raw).toContain('function uploadPolicyFor(')
    expect(raw).toContain('allowed_extensions')
    for (const call of calls) {
      // 2026-12-23：传入的是 `const policy = uploadPolicyFor(row)` 的 `policy?.allowed_extensions`
      // 与 `policy?.max_bytes`（上限随策略下发：材料链 50MB / 表29 佐证 100MB）。
      expect(call, ' 的 ' + call + ' 未接后端下发清单').toMatch(/policy\?\.allowed_extensions/)
      expect(call, ' 的 ' + call + ' 未接后端下发上限').toMatch(/policy\?\.max_bytes/)
    }
    expect(raw).toContain('const policy = uploadPolicyFor(row)')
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
