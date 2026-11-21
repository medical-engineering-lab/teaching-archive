/**
 * Phase 240：材料清单头部的「+ 新增材料 ▾」入口**整体下线**。
 *
 * 用户裁决原话：「去掉新增材料按钮，这个功能重复了」——它提供的两条路径都被别的入口覆盖：
 * - 「新建空白材料（绑表）」→ 材料由后端按**任务 / 栏目**自动铺（`create_archive` /
 *   学年任务发布），不需要人工再建一条；
 * - 「上传文件建材料」→ 行内「上传文件」（仅**空**文件材料出现，原地挂正文、不新建材料）
 *   已经覆盖了「补交这个文件」这个真实诉求。
 *
 * 本文件是**反向守卫**：谁把入口 / 隐藏 file input / 建材料 API 调用加回来，这里必红。
 * 行为细节（预览提示文案、空态文案、只读闸门）分别由
 * `components/ArchiveEntryContent.spec.ts` / `phase234ArchiveCenterReadonly.spec.ts` 覆盖。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

/** 剥注释后的源码（JSDoc 会文档化被删符号，裸断言必误挂）。 */
function code(rel: string): string {
  return source(rel)
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

const ENTRY_CODE = code('./components/ArchiveEntryContent.vue')
const ENTRY_RAW = source('./components/ArchiveEntryContent.vue')
const CONTENT_TAB = code('./components/ArchiveContentTab.vue')

describe('Phase 240：`+ 新增材料 ▾` 入口已删除', () => {
  it('下拉、隐藏 el-upload、程序化触发全部不存在', () => {
    expect(ENTRY_CODE).not.toContain('新增材料')
    expect(ENTRY_CODE).not.toContain('上传文件建材料')
    expect(ENTRY_CODE).not.toContain('el-dropdown')
    expect(ENTRY_CODE).not.toContain('el-upload')
    expect(ENTRY_CODE).not.toContain('onAddMaterialCommand')
    expect(ENTRY_CODE).not.toContain('clickMaterialUploadInput')
    expect(ENTRY_CODE).not.toContain('materialUploadRef')
    // 随之消失的样式类也该清干净
    expect(ENTRY_CODE).not.toContain('.upload-entry-hidden')
    expect(ENTRY_CODE).not.toContain('.upload-hidden-trigger')
  })

  it('新增材料弹窗与提交函数删除（`openAdd` / `submitAdd` / `addVisible` / `addForm`）', () => {
    for (const symbol of ['openAdd', 'submitAdd', 'addVisible', 'addForm']) {
      expect(ENTRY_CODE).not.toContain(symbol)
    }
  })

  it('建材料 / 上传即建材料 API 不再被本组件 import 或调用', () => {
    expect(ENTRY_CODE).not.toContain('addArchiveEntry')
    expect(ENTRY_CODE).not.toContain('uploadArchiveEntry')
    // 单文件正文通道（行内「上传文件」）仍在
    expect(ENTRY_CODE).toContain('replaceMaterialFile')
  })

  it('能力位 `can_add_entry` 与只读派生 `allowAddEntry` 一并退场', () => {
    expect(ENTRY_CODE).not.toContain('can_add_entry')
    expect(ENTRY_CODE).not.toContain('canAddEntry')
    expect(ENTRY_CODE).not.toContain('allowAddEntry')
    // 透传壳也不必再向本组件转发这两项能力
    expect(CONTENT_TAB).not.toContain('can_add_entry')
  })
})

describe('Phase 240：留下的入口足以覆盖真实诉求', () => {
  it('头部只剩「下载空白表模板」（有模板才渲染）', () => {
    expect(ENTRY_RAW).toContain('v-if="hasTemplate && categoryCode"')
    expect(ENTRY_RAW).toContain('下载空白表模板')
  })

  it('文件上传走**行内**「上传文件」：只对空文件材料出现', () => {
    // 判据三元：文件材料 **且** 可编辑 **且** 无附件 **且** 非只读态
    expect(ENTRY_RAW).toContain(
      'v-if="isFileMaterial(row) && row.can_edit && row.attachment_count === 0 && !isReadonly"',
    )
    // Phase 161：已有文件不再提供「重新上传」（会绕过审核）
    expect(ENTRY_CODE).not.toContain('重新上传')
  })

  it('空态不再引导建材料（零材料意味着没铺到栏目，不是让用户手搓一条）', () => {
    expect(ENTRY_RAW).toContain('尚无材料（由系统按任务自动生成）')
    expect(ENTRY_RAW).not.toContain('点「+ 新增材料」开始')
  })

  it('预览提示改指**真实存在**的行内按钮', () => {
    expect(ENTRY_RAW).toContain('点该行的「上传文件」上传后即可预览')
    expect(ENTRY_RAW).not.toContain('上传文件建材料」上传后即可预览')
  })
})
