/**
 * Phase 169：删除审核弹窗的「查看档案」入口。
 *
 * 背景（流程缺口）：删除申请审核弹窗只渲染一段删除说明 —— 材料清单区块被 `v-else`
 * 跳过，审核人**看不到任何材料内容**就要点「通过」把整个档案删掉。
 * 本单只补一个**新标签页**入口：点「查看档案」→ 新页打开
 * `/archives?archive_id=<id>&tab=content`，审核弹窗原样留在本页。
 *
 * 口径（与需求逐条对齐）：
 * 1. 只有 `review_kind === 'ARCHIVE_DELETE'`（`isDeleteReview`）时出现；
 * 2. 点击走 `router.resolve` 拼地址 + `window.open(..., '_blank')`，**不是** `router.push`；
 * 3. 审核弹窗保持打开（不碰 `archiveReviewVisible`）；
 * 4. 非删除审核不渲染该按钮；
 * 5. 没有 `archiveReviewTarget.id` 时直接 return，不调 `window.open`；
 * 6. 浏览器拦截新标签页（`window.open` 返回 `null`）→ warning 提示。
 *
 * ⚠️ 为什么用「源码契约」而不是挂载组件：`TaskCenterView` 是整页组件（页签 + 七个子面板
 * + 查询层 + 实时订阅），仓库里针对它的 11 个 spec（phase101 / 155 / 156 / 157 …）全部
 * 用「读源码钉结构」的同一口径；本文件沿用，避免为一条入口拉整套挂载脚手架。
 *
 * ⚠️ 与 Phase 155 / 156 的 `window.open` 反向守卫的关系：那些守卫钉的是
 * 「**不许用 `window.open` 做预览**」（`window.open(blob)` / Office 原件开新页）。
 * 这里是**地址跳转**（同源 `/archives?...`），不是预览通道 —— 三个旧守卫已同步改向，
 * 只放行 `window.open(href, '_blank')` 这一处真实调用。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  // 2026-11-17：`TaskCenterView.vue` 在本机是 CRLF 检出，`fnBody` 靠 `\n}\n` 找
  // 顶格右括号 —— 统一归一成 LF，否则切片会一路吃到文件末尾（断言随之假失败）。
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

/** 去掉注释（避免「只写在注释里」被当成实现 —— 本函数的注释里就写了反面例子）。 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

const VIEW = source('./views/TaskCenterView.vue')
const RAW = stripComments(VIEW)

/** 取 `<section …>` 到最近的 `</section>`（找不到就返回空串，让断言自然失败）。 */
function sectionBlock(startMarker: string): string {
  const start = RAW.indexOf(startMarker)
  if (start === -1) return ''
  const end = RAW.indexOf('</section>', start)
  return RAW.slice(start, end === -1 ? RAW.length : end)
}

/** 取函数体：从签名行到**顶格**的 `}`（内层缩进的 `}` 不会误判）。 */
function fnBody(signature: string): string {
  const start = RAW.indexOf(signature)
  if (start === -1) return ''
  const rest = RAW.slice(start)
  const end = rest.search(/\n}\n/)
  return end === -1 ? rest : rest.slice(0, end + 3)
}

const DELETE_SECTION = sectionBlock('<section v-if="isDeleteReview" class="review-block">')
const MATERIALS_SECTION = sectionBlock('<section v-else class="review-block">')
const VIEW_FN = fnBody('function viewArchiveForReview')
const SUBMIT_FN = fnBody('async function submitArchiveReview')

// --------------------------------------------------------------------------- #
// 1) 只在删除审核区块里出现
// --------------------------------------------------------------------------- #
describe('Phase 169 §1：入口只出现在删除审核区块', () => {
  it('删除申请区块里有「查看档案」，绑到 `viewArchiveForReview`', () => {
    expect(DELETE_SECTION).not.toBe('')
    expect(DELETE_SECTION).toContain('删除申请')
    expect(DELETE_SECTION).toContain('@click="viewArchiveForReview"')
    expect(DELETE_SECTION).toContain('查看档案')
  })

  it('材料清单区块（`v-else`）里没有「查看档案」（不重复给入口）', () => {
    expect(MATERIALS_SECTION).not.toBe('')
    expect(MATERIALS_SECTION).toContain('reviewMaterials')
    expect(MATERIALS_SECTION).not.toContain('查看档案')
  })

  it('按钮由 `isDeleteReview` 守卫：区块开头就是 `v-if="isDeleteReview"`', () => {
    // 判据本身只认 ARCHIVE_DELETE（不是「有 review_kind 就是」）
    const idx = RAW.indexOf('const isDeleteReview')
    expect(idx).toBeGreaterThan(-1)
    const body = RAW.slice(idx, idx + 200)
    expect(body).toContain("review_kind === 'ARCHIVE_DELETE'")
    // 区块与按钮同属一个 v-if 分支
    expect(DELETE_SECTION.startsWith('<section v-if="isDeleteReview"')).toBe(true)
  })

  it('按钮旁边有一句「审核弹窗会保留」，避免审核人以为跳走了', () => {
    expect(DELETE_SECTION).toContain('在新标签页查看档案内容和材料，审核弹窗会保留。')
  })

  it('没有把材料清单塞回删除审核区块（本轮刻意不加重弹窗）', () => {
    expect(DELETE_SECTION).not.toContain('reviewMaterials')
    expect(DELETE_SECTION).not.toContain('onPreviewReviewFile')
    expect(DELETE_SECTION).not.toContain('openArchiveCompare')
  })
})

// --------------------------------------------------------------------------- #
// 2) 点击 = 新标签页打开 /archives?archive_id=…&tab=content
// --------------------------------------------------------------------------- #
describe('Phase 169 §2：新标签页打开档案材料清单', () => {
  it('`viewArchiveForReview` 存在，且拿的是 `archiveReviewTarget.id`', () => {
    expect(VIEW_FN).not.toBe('')
    expect(VIEW_FN).toContain('archiveReviewTarget.value?.id')
  })

  it('地址用 `router.resolve` 拼（当前页不动）', () => {
    expect(VIEW_FN).toContain('router.resolve({')
    // 反向守卫：当前页跳转会丢掉审核弹窗状态
    expect(VIEW_FN).not.toContain('router.push')
    expect(VIEW_FN).not.toContain('router.replace')
  })

  it('path = `/archives`，query 带 `archive_id` 与 `tab: \'content\'`', () => {
    expect(VIEW_FN).toContain("path: '/archives'")
    expect(VIEW_FN).toContain('archive_id: String(archiveId)')
    expect(VIEW_FN).toContain("tab: 'content'")
  })

  it("`window.open(href, '_blank')`：真的是新标签页", () => {
    expect(VIEW_FN).toContain("window.open(href, '_blank')")
  })

  it('⚠️ 不把 `noopener` 写进 windowFeatures（那会让返回值恒为 null → 每次误报被拦截）', () => {
    // 规范行为：带 noopener 时 window.open() 永远返回 null，无法区分「成功」与「被拦截」。
    // 等价安全性由下面这行手动兜住。
    expect(VIEW_FN).not.toContain('noopener,noreferrer')
    expect(VIEW_FN).toContain('opened.opener = null')
  })
})

// --------------------------------------------------------------------------- #
// 3) 审核弹窗保持打开
// --------------------------------------------------------------------------- #
describe('Phase 169 §3：审核弹窗保持打开（不关、不改结论）', () => {
  it('`viewArchiveForReview` 完全不碰 `archiveReviewVisible`', () => {
    expect(VIEW_FN).not.toContain('archiveReviewVisible')
  })

  it('整页只有 `submitArchiveReview` 会关弹窗（点「取消」是模板里的事）', () => {
    const closes = RAW.split('archiveReviewVisible.value = false').length - 1
    expect(closes).toBe(1)
    expect(SUBMIT_FN).toContain('archiveReviewVisible.value = false')
  })

  it('不改审核动作状态（`archiveReviewAction` / 退回原因都由审核人自己动）', () => {
    expect(VIEW_FN).not.toContain('archiveReviewAction')
    expect(VIEW_FN).not.toContain('archiveRejectReason')
  })
})

// --------------------------------------------------------------------------- #
// 4) 非删除审核不渲染 / 5) 无 id 不调用 / 6) 被拦截要提示
// --------------------------------------------------------------------------- #
describe('Phase 169 §4-6：边界条件', () => {
  it('§4 非删除审核不渲染：`v-if` 只认 `isDeleteReview`（不是 `isSubmitReview`）', () => {
    expect(DELETE_SECTION).toContain('v-if="isDeleteReview"')
    expect(DELETE_SECTION).not.toContain('isSubmitReview')
    expect(DELETE_SECTION).not.toContain('isAmendReview')
  })

  it('§5 没有档案 id → 直接 return，且在 `window.open` **之前**', () => {
    expect(VIEW_FN).toContain('if (!archiveId) return')
    expect(VIEW_FN.indexOf('if (!archiveId) return')).toBeLessThan(
      VIEW_FN.indexOf('window.open('),
    )
  })

  it('§6 浏览器拦截（返回 null）→ warning 提示允许弹窗', () => {
    expect(VIEW_FN).toContain('if (!opened) {')
    expect(VIEW_FN).toContain('浏览器阻止了新标签页，请允许弹窗后重试')
    expect(VIEW_FN).toContain('ElMessage.warning(')
    // 拦截分支必须先于 `opened.opener`（null 上取属性会抛 TypeError）
    expect(VIEW_FN.indexOf('if (!opened)')).toBeLessThan(VIEW_FN.indexOf('opened.opener = null'))
  })
})

// --------------------------------------------------------------------------- #
// 7) 没有动「通过 / 退回」
// --------------------------------------------------------------------------- #
describe('Phase 169 §7：审核结论逻辑原样', () => {
  it('`submitArchiveReview` 仍调 `reviewArchiveRecord`，动作只有 approve / reject', () => {
    expect(SUBMIT_FN).toContain('reviewArchiveRecord(archiveReviewTarget.value.id')
    expect(SUBMIT_FN).toContain('action: archiveReviewAction.value')
    expect(SUBMIT_FN).not.toContain('window.open')
  })

  it('删除审核区块仍保留原来的删除说明（没被入口挤掉）', () => {
    expect(DELETE_SECTION).toContain('申请删除：整个档案。')
    expect(DELETE_SECTION).toContain('通过后进入删除流程')
  })
})
