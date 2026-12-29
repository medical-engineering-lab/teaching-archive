import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

/**
 * Phase 234（2026-11-20 用户裁决）：**档案中心只是分配人员的地方，不能编辑档案**。
 *
 * 用户原话（贴的是管理视角的档案中心截图）：
 *
 * > 档案中心中的档案标题不能点开填写内容，这个只是分配人员，不能编辑档案
 *
 * 澄清后的方案：**标题仍可点开，但只读** —— 能看概览 / 材料 / 历史 / 流转，
 * 能预览和下载 PDF；没有填报、编辑档案信息、提交、审核这些写操作。
 *
 * 收口的三条口径（改之前请先读这三条，别直接放开按钮）：
 * 1. 只读判据 = **分配视图 + 不是本人负责**（`responsible_user_id`），**不是角色** ——
 *    负责人即填报人，按角色收口会把院系管理员自己的院系级档案也锁死；
 * 2. 抽屉里唯一放行的动作码只有 `view_content` / `view_timeline`（纯看）；
 * 3. 教师视角（`isTeacher`）**不传** `assignment-mode`，填报路径一字未改。
 *
 * 这是**源码契约测试**：组件在 jsdom 里不会渲染 el-table 的单元格，
 * 只能对源码切片断言（与 phase232 同一手法）。
 */

const DRAWER = readFileSync('src/components/ArchiveDetailDrawer.vue', 'utf8').replace(/\r\n/g, '\n')
const VIEW = readFileSync('src/views/ArchivesView.vue', 'utf8').replace(/\r\n/g, '\n')
const CONTENT_TAB = readFileSync('src/components/ArchiveContentTab.vue', 'utf8').replace(/\r\n/g, '\n')
const ENTRY = readFileSync('src/components/ArchiveEntryContent.vue', 'utf8').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

describe('档案中心详情只读（Phase 234）', () => {
  it('抽屉按「分配视图 + 不是本人负责」判只读，不按角色', () => {
    expect(DRAWER).toContain('assignmentMode?: boolean')
    const body = slice(DRAWER, 'const readOnly = computed', 420)
    expect(body).toContain('if (!props.assignmentMode) return false')
    expect(body).toContain('current.responsible_user_id !== me')
    // 只读判定里不许出现角色判断（角色收口会锁死院系管理员自己的档）
    expect(body).not.toContain('roles.includes')
  })

  it('只读态只放行「看」的动作码，写动作一律解析成 null', () => {
    const codes = slice(DRAWER, 'const READONLY_ACTION_CODES', 120)
    expect(codes).toContain("'view_content'")
    expect(codes).toContain("'view_timeline'")
    // 主操作解析后二次过滤
    expect(DRAWER).toContain(
      'if (readOnly.value && !READONLY_ACTION_CODES.includes(action.code)) return null',
    )
    // 分发表也要拦（按钮不渲染是第一道，这里是第二道）
    expect(slice(DRAWER, 'async function runPrimaryAction', 300)).toContain(
      'if (readOnly.value && !READONLY_ACTION_CODES.includes(code)) return',
    )
  })

  it('「重新打开 / 编辑信息 / 申请修改」在只读态全部关闭', () => {
    expect(DRAWER).toContain('v-if="detail?.can_reopen && !readOnly"')
    expect(DRAWER).toContain(
      ':can-edit-metadata="Boolean(detail.can_edit_metadata) && !readOnly"',
    )
    expect(slice(DRAWER, 'const canRequestAmend = computed', 320)).toContain('!readOnly.value')
    // 编辑信息弹窗本身也退回只读
    expect(DRAWER).toContain(
      'const editReadonly = computed(() => readOnly.value || !detail.value?.can_edit_metadata)',
    )
  })

  it('「修改」在只读态降级成只读预览，不打开可写填报页', () => {
    const body = slice(DRAWER, 'async function openEditContent', 520)
    expect(body).toContain('if (readOnly.value)')
    expect(body).toContain('await openViewContent(target)')
    // 只读分支必须在打开可写通道之前 return
    expect(body.indexOf('if (readOnly.value)')).toBeLessThan(body.indexOf('allowFormNavigation = true'))
  })

  it('只读标记逐层透传：抽屉 → 材料清单页签 → 材料清单 → 行内写按钮', () => {
    expect(DRAWER).toContain(':readonly="readOnly"')
    expect(CONTENT_TAB).toContain('readonly?: boolean')
    expect(CONTENT_TAB).toContain(':readonly="readonly"')
    expect(ENTRY).toContain('readonly?: boolean')
    expect(ENTRY).toContain('const isReadonly = computed(() => props.readonly === true)')
  })

  it('材料清单的写入口全部叠了 !isReadonly（修改 / 上传 / 删除 / 改名）', () => {
    // Phase 240：头部的「+ 新增材料」入口已下线 → 现在只剩**行内**写操作要叠只读闸门
    expect(ENTRY).not.toContain('allowAddEntry')
    expect(ENTRY).not.toContain('v-if="allowAddEntry"')
    // 行内写操作（Phase 246 起「修改」还要排除文件材料 —— 它没有在线表格）
    expect(ENTRY).toContain('v-if="row.can_edit && !isReadonly && !isFileMaterial(row)"')
    expect(ENTRY).toContain('v-if="canDeleteRow(row) && !isReadonly"')
    expect(ENTRY).toContain('row.attachment_count === 0 && !isReadonly"')
    // 改名：图标与点击都要关
    expect(ENTRY).toContain(":class=\"{ 'is-editable': row.can_rename && !isReadonly }\"")
    expect(ENTRY).toContain('v-if="row.can_rename && !isReadonly"')
    expect(slice(ENTRY, 'function onMaterialNameClick', 240)).toContain('if (isReadonly.value')
  })

  it('只给「看」的能力原样保留：预览 / 下载 / 下载空白表模板不受只读影响', () => {
    expect(ENTRY).toContain('v-if="canPreviewRow(row)"')
    // Phase 246：空文件材料（还没上传文件）不给「下载」—— 后端只会报「还没有上传文件」
    // 2026-12-23：表29「佐证材料」行上传压缩包后同样提供「下载」（用户反馈看不到下载按钮），
    // 与「更换压缩包」并存；下载走同一 material-file 接口，对压缩包返回原件。
    expect(ENTRY).toContain('v-if="canDownloadRow(row) && !isEmptyFileMaterial(row)"')
    expect(ENTRY).toContain('v-if="hasTemplate && categoryCode"')
    // 只读态给一句说明，避免把「按钮不见了」当成故障
    expect(ENTRY).toContain('档案中心只负责分配人员')
  })

  it('档案中心只在管理视角传 assignment-mode，教师视角不传', () => {
    expect(VIEW).toContain(':assignment-mode="!isTeacher"')
    // 教师端填报主战场不能被牵动
    expect(slice(VIEW, ':assignment-mode="!isTeacher"', 160)).not.toContain('true"')
  })
})
