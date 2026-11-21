/**
 * Phase 83（`docs/phase83-amend-submit-in-form.md`）→ **Phase 102 §4 重写**：
 *
 * Phase 83 曾把「提交修改」入口统一迁到填报页（详情页删掉），原因是旧详情入口
 * 「只看状态不看人、非申请人一点就 403」。Phase 102 改为**两段式**：
 *
 * - **填报页**：档案型页面统一「保存并返回」，只落草稿；
 * - **详情页**：主按钮「提交修改（并审核）」，提交 / 废弃 / 继续都在详情页裁决。
 *
 * 本文件随 Phase 102 改写：原「删旧通道防回退」断言反转为「两段式新契约」断言。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

describe('Phase 102 §4.3 详情页主按钮「提交修改」（取代 Phase 83 §2.2）', () => {
  it('archiveActions：`submit_amend` 动作码回到详情页主操作', () => {
    const raw = source('./utils/archiveActions.ts')
    expect(raw).toContain("code: 'submit_amend'")
    expect(raw).toContain("label: detail.requires_review ? '提交修改并审核' : '提交修改'")
  })

  it('ArchiveDetailDrawer：接线 `submitArchiveAmend` + 分发 `submit_amend`', () => {
    const raw = source('./components/ArchiveDetailDrawer.vue')
    expect(raw).toContain('submitArchiveAmend')
    expect(raw).toContain("case 'submit_amend':")
  })
})

describe('Phase 102 §4.3 填报页 = 统一保存并返回（取代 Phase 83 §2.3 唯一提交入口）', () => {
  const raw = source('./views/FormFillView.vue')

  it('填报页不承载 amend 提交能力，只保留统一返回动作', () => {
    expect(raw).not.toContain('can_submit_amend')
    expect(raw).not.toContain('submitArchiveAmend')
    expect(raw).not.toContain('discardArchiveAmend')
    expect(raw).toContain('保存并返回')
    expect(raw).toContain("archiveEditId ? '返回详情' : '返回任务中心'")
  })

  it('退出拦截统一为保存并返回 / 放弃修改 / 继续编辑', () => {
    expect(raw).toContain("confirmButtonText: '保存并返回'")
    expect(raw).toContain("cancelButtonText: '放弃修改'")
    expect(raw).toContain('await performSaveDraft()')
  })
})

describe('Phase 83 §2.1 提交返回体带 `approved`（免审直通，保持不变）', () => {
  it('api/archives：`submitArchiveAmend` 返回 `ArchiveAmendSubmitResult`', () => {
    const raw = source('./api/archives.ts')
    expect(raw).toContain('export interface ArchiveAmendSubmitResult')
    expect(raw).toContain('approved: boolean')
    expect(raw).toContain('Promise<ArchiveAmendSubmitResult>')
  })

  it('api/forms：`FormInstanceRead` 带 `can_submit_amend`', () => {
    const raw = source('./api/forms.ts')
    expect(raw).toContain('can_submit_amend?: boolean')
  })
})
