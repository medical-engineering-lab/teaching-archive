/**
 * Phase 130（DR-009）：归档后「本轮新增材料」—— 前端契约（§A5 显式化 / §B1 / §B2）。
 *
 * 覆盖（对应交办的前端断言，**正反成对**）：
 * g) `review_kind=ARCHIVE_AMEND_DRAFT` → 详情 tag / 列表状态列显示「修改中」；材料清单顶部
 *    给出「本档案有未提交的修改」提示；
 * h) 有表档案下**两种建材料入口都还在**（绑表新建 + 上传文件建材料）；填报页有「任务附件」
 *    —— **反向钉**：谁再把入口砍掉，本文件必红。
 *
 * ⚠️ 源码审查断言前**必须先剥注释**（JSDoc 会文档化端点 / 符号，裸断言必误挂）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

import {
  archiveStatusTagWithAmend,
  archiveStatusTextWithAmend,
  isAmendDraft,
} from '@/utils/archiveStatus'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = fileUrl.pathname.replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

const entryContent = source('./components/ArchiveEntryContent.vue')
const formFill = source('./views/FormFillView.vue')

describe('Phase 130 §A5 「修改中」显式化', () => {
  it('文案：修改中 → 「已归档 · 修改中」；非修改中不变', () => {
    expect(isAmendDraft('ARCHIVE_AMEND_DRAFT')).toBe(true)
    expect(isAmendDraft('ARCHIVE_AMEND')).toBe(false)
    expect(isAmendDraft(null)).toBe(false)
    expect(archiveStatusTextWithAmend('archived', 'ARCHIVE_AMEND_DRAFT')).toBe('已归档 · 修改中')
    expect(archiveStatusTextWithAmend('archived', null)).toBe('已归档')
    expect(archiveStatusTextWithAmend('draft', 'ARCHIVE_AMEND_DRAFT')).toBe('草稿 · 修改中')
  })

  it('色值：修改中 → warning（与「审核中」同色系，不冒充纯成功态）', () => {
    expect(archiveStatusTagWithAmend('archived', 'ARCHIVE_AMEND_DRAFT')).toBe('warning')
    expect(archiveStatusTagWithAmend('archived', null)).toBe('success')
  })

  it('详情抽屉 tag 读 review_kind（不再只显示「已归档」）', () => {
    const view = source('./components/ArchiveDetailDrawer.vue')
    expect(view).toContain('archiveStatusTextWithAmend(detail.status, detail.review_kind)')
    expect(view).toContain('archiveStatusTagWithAmend(detail.status, detail.review_kind)')
  })

  it('列表状态列读 row.review_kind', () => {
    const view = source('./views/ArchivesView.vue')
    expect(view).toContain('statusTag(row.status, row.review_kind)')
    expect(view).toContain('statusText(row.status, row.review_kind)')
  })

  it('概览卡片 tag 同样读 review_kind', () => {
    const view = source('./components/ArchiveOverviewTab.vue')
    expect(view).toContain('archiveStatusTextWithAmend(detail.status, detail.review_kind)')
  })

  it('材料清单顶部给出「本档案有未提交的修改」（读后端 review_kind）', () => {
    expect(entryContent).toContain('isAmendDraft(props.reviewKind)')
    expect(entryContent).toContain('v-if="amendPending"')
    expect(entryContent).toContain('本档案有未提交的修改')
  })
})

describe('Phase 130 §B1 材料清单：一个入口、两种建材料方式', () => {
  it('下拉两项都在（绑表新建 + 上传文件建材料）—— 能力不丢', () => {
    expect(entryContent).toContain('新建空白材料（绑表）')
    expect(entryContent).toContain('上传文件建材料')
    expect(entryContent).toContain('onAddMaterialCommand')
  })

  it('「新建空白材料」项**仅**无表档案隐藏；「上传文件建材料」项恒在', () => {
    expect(entryContent).toContain('v-if="!attachmentOnly" command="form"')
    // ⚠️ 反向钉：Phase 121 那个「只在仅附件档案出现」的写法不得回归
    expect(entryContent).not.toContain('canAddEntry && attachmentOnly')
  })

  it('上传链没有被新写 —— 仍复用 onUploadMaterial（只是触发方式换成下拉项）', () => {
    expect(entryContent).toContain(':on-change="onUploadMaterial"')
    expect(entryContent).toContain('materialUploadRef')
    // 隐藏 file input 的程序化触发（换行排版无关，分两段断言）
    expect(entryContent).toContain('querySelector<HTMLInputElement>(')
    expect(entryContent).toContain(`'input[type="file"]'`)
    // 反向钉：上传链没被另写一套（不新调用别处接口）
    expect(entryContent).toContain('uploadArchiveEntry(')
  })
})

describe('Phase 154 第 2 批：填报页的附件区块**整体下线**（Phase 130 §B2 的结论已被推翻）', () => {
  it('`attachmentSections` / `attachmentFields` 已从填报页删除（不是按通道隐藏）', () => {
    expect(formFill).not.toContain('const attachmentSections')
    expect(formFill).not.toContain('attachmentFields')
  })

  it('填报页不再出现「任务附件」与附件上传入口', () => {
    expect(formFill).not.toContain("label: '任务附件'")
    expect(formFill).not.toContain('GENERAL_ATTACHMENT_KEY')
    expect(formFill).not.toContain('onUploadAttachment')
    expect(formFill).not.toContain('上传附件')
  })
})
