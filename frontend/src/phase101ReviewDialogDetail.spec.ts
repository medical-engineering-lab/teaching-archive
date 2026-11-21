/**
 * Phase 101 收尾：审核弹窗详细化（只改前端）—— 契约。
 *
 * **Phase 154 第 2 批（2026-10-18）**：审核弹窗重写 —— 附件区块整体下线、材料清单改为
 * `review-materials`（`FORM` / `FILE` 两类），「档案文件」区块与其组件一并删除。
 * 下列 ① 附件行内预览 / ④ 档案文件空态 等条目随功能删除而失效，已按新口径改写。
 *
 * 覆盖：
 * ① ~~附件行内预览 / 下载~~ → **附件区块下线**（改为材料清单里的文件材料预览 / 下载）；
 * ② 对比区原件**按版本下载**（`onDownloadOriginalVersion(block)`）；
 * ③ 审核类型中文名**五态补全**（补 `ARCHIVE_AMEND` / `ARCHIVE_AMEND_DRAFT`）；
 * ④ 审核结果文案**不写死**「项目档案已归档」；
 * ⑤ 表格核对 `only_changed` 按审核类型分流（`ARCHIVE_SUBMIT` → 全量）；
 * ⑥ 删除申请**不出比对按钮**，提示「删除申请无需比对表格，直接审核即可」；
 * ⑦「档案文件」区空态：标题常驻 + `el-empty`「暂无档案文件」。
 *
 * ⚠️ 源码审查断言前**必须先剥注释**（JSDoc 会文档化端点 / 符号，裸断言必误挂）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
}))

vi.mock('@/api/http', () => ({
  default: { get: mocks.get, post: vi.fn() },
}))

import { listArchiveReviewFormInstances } from '@/api/archives'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
})

describe('Phase 101 §B 表格核对 only_changed 参数', () => {
  it('默认只列改过的表（only_changed=true）', async () => {
    mocks.get.mockResolvedValue(envelope([]))
    await listArchiveReviewFormInstances(7)
    const [url, config] = mocks.get.mock.calls[0]
    expect(url).toBe('/archives/7/review-form-instances')
    expect(config.params.only_changed).toBe(true)
  })

  it('传 false → 退回全量（项目档案归档审核核对全部材料）', async () => {
    mocks.get.mockResolvedValue(envelope([]))
    await listArchiveReviewFormInstances(7, false)
    expect(mocks.get.mock.calls[0][1].params.only_changed).toBe(false)
  })
})

describe('Phase 154：审核弹窗附件区块下线 → 材料清单（FORM / FILE）', () => {
  const view = source('./views/TaskCenterView.vue')

  it('不再导入 / 调用任何附件 API（附件概念已下线）', () => {
    for (const banned of [
      'previewFormAttachmentPdf',
      'downloadFormAttachment',
      'listArchiveAttachments',
      'ArchiveAttachmentRow',
      'reviewAttachments',
    ]) {
      expect(view, banned).not.toContain(banned)
    }
    // 改为材料清单 DTO + 文件材料单文件通道
    expect(view).toContain('listArchiveReviewMaterials')
    expect(view).toContain('type ReviewMaterialRow')
    // Phase 155 / Phase 156：预览走后端转 PDF 的统一弹窗（`usePdfPreview`），下载仍走 material-file
    expect(view).toContain('openPdfPreview')
    expect(view).toContain('downloadMaterialFile')
    // Phase 155 反向守卫：不再有「拿原件 window.open」的预览通道
    expect(view).not.toContain('previewMaterialFile')
    // Phase 169 改向：`window.open` 只放行**一处** —— 删除审核弹窗的「查看档案」
    // 新标签页跳转（`window.open(href, '_blank')`），它不是预览通道；预览仍必须走
    // 统一弹窗（`openPdfPreview`）。断言口径由此从「全禁止」收窄为「除它之外全禁止」。
    expect(view.split("window.open(href, '_blank')").join('')).not.toContain('window.open')
    // ⚠️ 2026-10-16（审核比对左栏回归修复）仍成立：原件按**该版本的内容快照**即时渲染
    expect(view).toContain('fetchRevisionPdfBlob')
    expect(view).not.toContain('createVersionPreviewTicket')
  })

  it('文件材料行有「预览 · 下载」两个入口，且只读 `preview_available`', () => {
    expect(view).toContain('@click="onPreviewReviewFile(row)"')
    expect(view).toContain('@click="onDownloadReviewFile(row)"')
    expect(view).toContain(':disabled="!row.preview_available"')
    // 2026-11-20：在线表格材料的填报内容**内联**在材料行下方（不再需要点一下才看得见）
    expect(view).toContain('review-material-form')
    expect(view).toContain('inlineFormFor(row)')
    // 只有取不到实例（如删除材料没有当前内容）时才退回按钮
    expect(view).toContain('查看填报内容')
  })

  it('材料行展示类型标签 / 变更类型 / 名称 / 规模，不再有附件列', () => {
    expect(view).toContain("row.material_type === 'FILE' ? '文件材料' : '在线表格'")
    expect(view).toContain('changeTypeLabel(row.change_type)')
    // Phase 202：展示名改读后端下发的 `material_display_name`（不再前端回落 form_name）
    expect(view).toContain('materialDisplayName(row)')
    expect(view).toContain('formatAttachmentSize(row.file_size)')
    // 附件时代的列 / Blob 预览已随区块删除
    expect(view).not.toContain('label="所属材料"')
    // ⚠️ `URL.createObjectURL(blob)` 仍在 —— 它是**原件按内容快照渲染**（比对左栏）用的，
    // 与已下线的「附件行内预览」无关。
    expect(view).toContain('URL.createObjectURL(blob)')
  })
})

describe('Phase 101 对比区：原件按**内容快照**渲染（2026-10-16 回归修复）', () => {
  const view = source('./views/TaskCenterView.vue')

  it('每块下载的原件 = **已经渲出来的那份 blob**（不二次请求、不另开端点）', () => {
    expect(view).toContain('async function onDownloadOriginalVersion(block: ReviewCompareBlock)')
    // ⚠️ 原实现是 `downloadArchiveVersion(block.original.id, …)`（按 `archive_version` **文件版本**）；
    // 而那只在「免审直通」或**审核通过之后**才产生 ⇒ 审核人当场配不到原件（改过的材料也显示
    // 「无原件（新增）」）。现改为复用按**内容快照**渲出来的 blob。
    expect(view).toContain('saveBlob(block.originalBlob, ')
    expect(view).not.toContain('downloadArchiveVersion(block.original.id')
    expect(view).toContain('@click="onDownloadOriginalVersion(block)"')
  })
})

describe('Phase 101 审核类型中文名：五态补全', () => {
  const view = source('./views/TaskCenterView.vue')

  it('Phase 154 §3.1：类型名字收敛为四类（归档提交 / 归档后修改 / 删除申请 / 信息修改）', () => {
    expect(view).toContain("item?.review_kind === 'ARCHIVE_AMEND') return '归档后修改'")
    expect(view).toContain("item?.review_kind === 'ARCHIVE_AMEND_DRAFT') return '归档后修改'")
    expect(view).toContain("item?.review_kind === 'ARCHIVE_DELETE') return '删除申请'")
    expect(view).toContain("item?.review_kind === 'ARCHIVE_EDIT') return '信息修改'")
    expect(view).toContain("return '归档提交'")
    // 旧的长名字不再出现（类型标签只保留四类）
    expect(view).not.toContain('归档后修改审核')
    expect(view).not.toContain('项目档案归档')
  })
})

describe('Phase 101 审核结果文案不写死', () => {
  const view = source('./views/TaskCenterView.vue')

  it('通过 / 退回都不再写成「项目档案已归档 / 已退回」', () => {
    expect(view).toContain("'审核已通过'")
    expect(view).toContain("'审核已退回'")
    expect(view).not.toContain('项目档案已归档')
  })
})

describe('Phase 101 表格核对按审核类型分流', () => {
  const view = source('./views/TaskCenterView.vue')

  it('ARCHIVE_SUBMIT → 全量；其余 → 只列改过的表', () => {
    expect(view).toContain("const onlyChanged = item.review_kind !== 'ARCHIVE_SUBMIT'")
    expect(view).toContain('listArchiveReviewFormInstances(item.id, onlyChanged)')
  })
})

describe('Phase 101 删除申请：不比对表格', () => {
  const view = source('./views/TaskCenterView.vue')

  it('删除申请：只显示删除说明，不列材料、不给对比按钮', () => {
    // 材料清单 / 对比入口整体走 `v-else`（删除申请分支只有一段说明）
    expect(view).toContain('<section v-else class="review-block">')
    expect(view).toContain('通过后进入删除流程')
    expect(view).toContain('退回则保持原样')
  })

  it('保留删除申请的后果警示', () => {
    expect(view).toContain('这是删除申请：通过后档案会被删除')
  })
})

describe('Phase 154 §3.3 / Phase 155：对比入口文案按审核类型取（不再用 computed）', () => {
  const view = source('./views/TaskCenterView.vue')

  it('首次归档（ARCHIVE_SUBMIT）：内容直接内联，不再有「查看表格材料」入口', () => {
    // 2026-11-20 用户口径「两个查看是重复的，省略查看步骤」：区块标题旁的按钮撤掉，
    // 填报内容直接铺在材料行下面；对比弹窗只留给「归档后修改」（那时才有原件可比）。
    expect(view).not.toContain('查看表格材料')
    expect(view).not.toContain('hasFormMaterial')
    expect(view).toContain('inlineFormFor(row)')
    expect(view).not.toContain('查看原件和修改件')
  })

  it('归档后修改说「查看原件与本次修改」，且只在变更区块里出现', () => {
    expect(view).toContain('查看原件与本次修改')
    expect(view).toContain('isAmendReview')
  })

  it('不再有「查看档案材料」兜底文案 / `archiveCompareLabel` 计算属性', () => {
    // Phase 154 起弹窗结构固定（提交 / 修改 / 删除三种），不需要第四种兜底
    expect(view).not.toContain('查看档案材料')
    expect(view).not.toContain('archiveCompareLabel')
  })
})

describe('2026-10-17 审核弹窗「提交人」与列表同源', () => {
  const view = source('./views/TaskCenterView.vue')

  it('弹窗用 `submitter_name`（真实提交人），并回落到 `uploader_name`', () => {
    const dialogBlock = view.slice(view.indexOf('label="提交人"'))
    expect(dialogBlock).toContain('archiveReviewTarget?.submitter_name')
    expect(dialogBlock).toContain('archiveReviewTarget?.uploader_name')
    // 顺序：submitter 必须在 uploader 之前（回落链），不能反过来
    expect(dialogBlock.indexOf('submitter_name')).toBeLessThan(
      dialogBlock.indexOf('uploader_name'),
    )
  })

  it('弹窗的角色标签同样走 `submitter_role` → `uploader_role`', () => {
    const dialogBlock = view.slice(view.indexOf('label="提交人"'))
    expect(dialogBlock).toContain('archiveReviewTarget?.submitter_role')
  })
})

describe('Phase 154：档案文件区已随审核弹窗重写删除', () => {
  const view = source('./views/TaskCenterView.vue')

  it('弹窗不再挂载 `ArchiveFileVersions`，组件文件也已删除', () => {
    expect(view).not.toContain('ArchiveFileVersions')
    const path = decodeURIComponent(new URL('./components/ArchiveFileVersions.vue', import.meta.url).pathname)
    expect(existsSync(path.replace(/^\/+/, ''))).toBe(false)
  })
})
