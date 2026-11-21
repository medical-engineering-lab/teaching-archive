/**
 * Phase 130（DR-009）：归档后「本轮新增材料」—— 前端契约（§A5 显式化 / §B1 / §B2）。
 *
 * 覆盖（对应交办的前端断言，**正反成对**）：
 * g) `review_kind=ARCHIVE_AMEND_DRAFT` → 详情 tag / 列表状态列显示「修改中」；材料清单顶部
 *    给出「本档案有未提交的修改」提示；
 * h) Phase 130 §B1 曾把两种建材料方式合并进材料清单的 `+ 新增材料 ▾`；**Phase 240 用户裁决
 *    该入口与行内「上传文件」重复 → 整体下线**，本文件对应小节改为反向守卫
 *    （谁再把下拉 / 隐藏 file input 加回来，本文件必红）。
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
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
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

  /**
   * 2026-11-18：概览表砍到「名称 + 编号」两行，状态 tag **整体迁到抽屉顶部** ——
   * 所以这条从「概览里有」翻转为「概览里没有、抽屉头部有」，保证状态没有被精简掉。
   */
  it('概览里的状态 tag 已迁到抽屉头部，且仍读 review_kind', () => {
    const overview = source('./components/ArchiveOverviewTab.vue')
    expect(overview).not.toContain('archiveStatusTextWithAmend')

    const drawer = source('./components/ArchiveDetailDrawer.vue')
    expect(drawer).toContain('archiveStatusTextWithAmend(detail.status, detail.review_kind)')
  })

  it('材料清单顶部给出「本档案有未提交的修改」（读后端 review_kind）', () => {
    expect(entryContent).toContain('isAmendDraft(props.reviewKind)')
    expect(entryContent).toContain('v-if="amendPending"')
    expect(entryContent).toContain('本档案有未提交的修改')
  })
})

/**
 * Phase 130 §B1 把「绑表新建 + 上传文件建材料」合并成一个 `+ 新增材料 ▾` 下拉；
 * **Phase 240** 用户裁决该入口与行内「上传文件」重复 → **整体下线**。
 * 本节从「能力不丢」翻转为「入口不得回归 + 上传能力仍在行内」。
 */
describe('Phase 240 推翻 Phase 130 §B1：「+ 新增材料 ▾」入口整体下线', () => {
  it('下拉项 / 分发器 / 隐藏 file input 全部不再存在', () => {
    expect(entryContent).not.toContain('新建空白材料（绑表）')
    expect(entryContent).not.toContain('上传文件建材料')
    expect(entryContent).not.toContain('onAddMaterialCommand')
    expect(entryContent).not.toContain('materialUploadRef')
    expect(entryContent).not.toContain(':on-change="onUploadMaterial"')
    expect(entryContent).not.toContain('attachmentOnly')
    expect(entryContent).not.toContain('allowAddEntry')
  })

  it('建材料类 API 不再被本组件调用（前端零入口）', () => {
    expect(entryContent).not.toContain('uploadArchiveEntry(')
    expect(entryContent).not.toContain('addArchiveEntry(')
    expect(entryContent).not.toContain('submitAdd')
  })

  it('上传能力没丢 —— 收敛到行内「上传文件」（原地挂正文、不新建材料）', () => {
    expect(entryContent).toContain('triggerReplaceFile(row)')
    expect(entryContent).toContain('async function onReplaceFile(')
    expect(entryContent).toContain('replaceMaterialFile(')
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
