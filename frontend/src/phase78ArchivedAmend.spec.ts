/**
 * Phase 78（跨文件源码审查 + 纯函数直测）：
 * ① 归档后维护档案的可见性分流 ② 预览走票据 ③ 归档修改走审核（口径 (B)）。
 *
 * 这几条都落在「删旧写法 / 换通道」型改动上，用源码审查盯住防止回退；
 * 主操作解析是纯函数，直接单测行为。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { resolvePrimaryAction } from './utils/archiveActions'
import type { ArchiveDetail } from './api/archives'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

function maintenanceDetail(over: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 1,
    archive_type: 'MAINTENANCE',
    status: 'archived',
    review_kind: null,
    ...over,
  } as unknown as ArchiveDetail
}

describe('Phase 78 §2.1 归档后分流（TeacherArchiveTabs）', () => {
  const raw = source('./components/TeacherArchiveTabs.vue')

  it('维护档案按**档案状态**分流：archived → 已归档，draft → 我维护中', () => {
    expect(raw).toContain('function isArchivedRow(item: MaintenanceItem): boolean {')
    expect(raw).toContain("item.archive_status === 'archived'")
    expect(raw).toContain("if (item.archive_status === 'archived') continue")
  })

  it('旧口径注释（「维护档案改为在『我维护中的档案』展示，这里只留项目档案」）已改掉', () => {
    expect(raw).not.toContain('维护档案改为在「我维护中的档案」按逻辑档案展示，这里只留项目档案')
    expect(raw).toContain('Phase 78 §2.1 **口径变更**')
  })

  it('维护档案归档时间回落材料提交时间（没有档案级 reviewed_at）', () => {
    expect(raw).toContain("row.reviewed_at ?? row.submitted_at ?? '—'")
  })
})

describe('Phase 78 §2.2 预览走既有票据通道（ArchiveEntryContent）', () => {
  const raw = source('./components/ArchiveEntryContent.vue')

  it('onPreview 走 createVersionPreviewTicket + 统一预览弹窗（Phase 156 不再 window.open）', () => {
    // Phase 105 §三：`@/api/files` 又多带了转换重试（归档文件页签退役后搬入），
    // 故断言只钉「导入了 createVersionPreviewTicket」，不钉整行的其它成员。
    expect(raw).toContain('createVersionPreviewTicket')
    expect(raw).toContain("from '@/api/files'")
    expect(raw).toContain('const ticket = await createVersionPreviewTicket(row.pdf_version_id)')
    // Phase 156：票据地址交给 `usePdfPreview` 的统一弹窗（`content_url` 原样作为 `src`），
    // 不再 `window.open` 开新标签 —— 反向守卫见 phase156PreviewUnification.spec.ts。
    expect(raw).toContain('ticket.content_url')
    expect(raw).not.toContain('window.open')
  })

  it('头注释不再自称「不走预览票据接口」（同源句已清）', () => {
    expect(raw).not.toContain('不走预览票据接口')
    expect(raw).toContain('Phase 78 §2.2：**真内联预览**')
  })

  it('「下载」仍直连下载接口（分工：预览=看，下载=存）', () => {
    expect(raw).toContain('await downloadArchiveVersion(versionId,')
  })
})

describe('Phase 78 §2.4 归档修改走审核（口径 (B)）', () => {
  it('Phase 83 §2.2：维护档案「修改中」→ **详情页不给提交入口**（回落「查看内容」）', () => {
    const action = resolvePrimaryAction({
      detail: maintenanceDetail({ review_kind: 'ARCHIVE_AMEND_DRAFT' }),
      entry: null,
    })
    // 旧版在这里给「提交修改」（只看 review_kind、不看人 → 非申请人点了一律 403）；
    // 提交入口已迁到填报页（唯一提交点，按 can_submit_amend 显隐）。
    expect(action).toEqual({ code: 'view_content', label: '查看内容', type: 'primary' })
  })

  it('未归档维护档案「提交」不受影响（回归）', () => {
    const action = resolvePrimaryAction({
      detail: maintenanceDetail({
        status: 'draft',
        review_kind: null,
        can_attempt_submit_maintenance: true,
      }),
      entry: null,
    })
    expect(action?.code).toBe('submit_maintenance')
  })

  it('档案填报页不承载提交入口：提交 / 审核 / 废弃都回详情页', () => {
    const raw = source('./views/FormFillView.vue')
    expect(raw).not.toContain('isArchivedMaintenance')
    expect(raw).not.toContain('onSaveAndSubmitMaterial')
    expect(raw).toContain('保存并返回')
    expect(raw).toContain('提交、审核、废弃均在详情页完成')
  })
})
