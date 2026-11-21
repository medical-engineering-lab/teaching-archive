/**
 * Phase 98（`docs/phase98-assignment-item-integrity-hotfix.md` §13.2）：前端契约。
 *
 * 覆盖 §13.2 五条：
 * 1. `MyMaintenancePanel` 遇 `item_id === null` 不再只弹死提示 —— 显示「修复 / 重试」入口；
 * 2. 两个「建材料」入口（新增材料 / 上传文件）曾**只读后端能力位** `can_add_entry`
 *    （前端不判角色 / 状态）—— Phase 98 §13.2 当时的结论是「已归档一律不显示」，
 *    **Phase 126 §1.1 起已归档对管理员放开**（后端下 true）→ 前端**零改动**；
 *    Phase 130 §B1 曾把两个入口合并成一个 `+ 新增材料 ▾` 下拉；
 *    **Phase 240 用户裁决该入口与行内「上传文件」重复 → 整体下线**，
 *    本组断言随之翻转为「入口与能力位都不得回归」（不是删断言）；
 * 3. `finalized` item 不显示普通「撤销」（前端先判终态集合，后端同样 400）；
 * 4. `delete_mode === 'review'` 删除文案正确（**登记待删**；2026-10-17 DR-013 起送审走「提交修改并审核」）；
 * 5. `delete_mode === 'direct'` 删除文案正确（删除后不可恢复）。
 *
 * 这些改动多为「换入口 / 换文案 / 加闸门」型，靠源码审查盯住防回退。
 */
import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

const PANEL = source('./components/MyMaintenancePanel.vue')
const ENTRY_CONTENT = source('./components/ArchiveEntryContent.vue')
const HISTORY_TAB = source('./components/ArchiveHistoryTab.vue')
const MAINTENANCE_API = source('./api/maintenance.ts')

describe('Phase 98 §13.2-1 item_id === null 不再提供用户端修复', () => {
  it('缺失材料的坏配置行直接从列表隐藏', () => {
    expect(PANEL).toContain('if (row.item_id === null) return false')
    expect(PANEL).not.toContain('repairMissingItem(row)')
    expect(PANEL).not.toMatch(/>\s*修复\s*</)
  })

  it('用户端不再重放 createSelfAssignments 做修复', () => {
    expect(PANEL).not.toContain('async function repairMissingItem(')
    expect(PANEL).not.toContain('result.repaired ?? 0')
  })

  it('`ensureRowArchive` 只处理有材料、缺档案的正常自愈', () => {
    expect(PANEL).toContain('if (itemId === null) return null')
    expect(PANEL).not.toContain('const repairedId = await repairMissingItem(target)')
  })

  it('api/maintenance：保留 `repaired` 字段兼容后端内部自愈返回', () => {
    expect(MAINTENANCE_API).toContain('export interface SelfAssignmentResult {')
    expect(MAINTENANCE_API).toContain('repaired?: number')
  })
})

describe('Phase 98 §13.2-2 / Phase 240：材料清单头部不再有建材料入口', () => {
  it('Phase 240：`+ 新增材料 ▾` 与档案级能力位 `can_add_entry` 一起从 UI 退场', () => {
    // Phase 105 §三/§五 → Phase 121 → Phase 130 §B1 都在调「头部入口怎么摆」；
    // Phase 240 用户裁决它与行内「上传文件」重复 → 整体下线（能力位随之无 UI 消费点）。
    expect(ENTRY_CONTENT).not.toContain('v-if="allowAddEntry"')
    expect(ENTRY_CONTENT).not.toContain('allowAddEntry')
    expect(ENTRY_CONTENT).not.toContain('canAddEntry')
    expect(ENTRY_CONTENT).not.toContain('command="upload"')
    expect(ENTRY_CONTENT).not.toContain('command="form"')
    expect(ENTRY_CONTENT).not.toContain('attachmentOnly')
  })

  it('Phase 240：`capabilities.can_add_entry` 不再被读（前端不判角色 / 状态，也不再判这个位）', () => {
    expect(ENTRY_CONTENT).not.toContain('capabilities?.can_add_entry')
  })

  it('Phase 105 §三：「上传文件」入口已随归档文件页签退役并入材料清单', () => {
    expect(ENTRY_CONTENT).toContain('上传文件')
    // 退役组件不得再被引用（源码级防回归）
    expect(ENTRY_CONTENT).not.toContain("import ArchiveOutcomeTab")
  })
})

describe('Phase 98 §13.2-3 finalized item 不显示普通「撤销」', () => {
  it('终态集合与后端 `_ITEM_CANCEL_BLOCKED_STATUSES` 同口径', () => {
    expect(PANEL).toContain(
      "const TERMINAL_ITEM_STATUSES = ['finalized', 'archived', 'completed']",
    )
  })

  it('`canCancelRecord` 命中终态即 false（在超管短路之前）', () => {
    const body = PANEL.slice(
      PANEL.indexOf('function canCancelRecord('),
      PANEL.indexOf('function canCancelRecord(') + 400,
    )
    // Phase 191：项目档案的终态行不显示撤销；维护档案是否可撤销由后端能力位统一决定。
    expect(body).toContain("TERMINAL_ITEM_STATUSES.includes(String(row.item_status ?? ''))")
    expect(body).toContain('isProjectRow(row) &&')
    // 终态判断必须先于 isSuper 短路，否则超管仍会看到项目档案的「撤销」
    expect(body.indexOf('TERMINAL_ITEM_STATUSES')).toBeLessThan(body.indexOf('can_cancel_assignment'))
  })
})

describe('Phase 98 §13.2-4/5 删除文案随 delete_mode 分档', () => {
  it('材料行（行内 delete_mode）：review 进审核 / direct 不可恢复', () => {
    expect(ENTRY_CONTENT).toContain(
      "const reviewMode = (row.delete_mode ?? (row.can_delete ? 'direct' : 'deny')) === 'review'",
    )
    // 2026-10-17 反转（DR-013）：review = **登记待删**，送审走右上角「提交修改并审核」
    expect(ENTRY_CONTENT).toContain('删除后将显示为「已删除」')
    expect(ENTRY_CONTENT).toContain('点右上角「提交修改并审核」后才会送审')
    // 旧文案（登记即送审）不得回潮
    expect(ENTRY_CONTENT).not.toContain('将提交**删除申请**进入档案级审核')
    expect(ENTRY_CONTENT).toContain('不可恢复')
  })

  it('Phase 201：文件版本删除入口整体退役（历史记录页签不再有 `deleteMode`）', () => {
    // 迁移链：归档文件页签 →（Phase 105 §三）材料清单 →（Phase 197）历史记录材料组
    // →（Phase 201）**整体下线**：历史记录只比**内容版本**，「管理文件版本」（预览 / 下载 /
    // 删除 / 转换重试）连同 `deleteMode` 档位一起移除。
    expect(HISTORY_TAB).not.toContain('deleteMode')
    expect(HISTORY_TAB).not.toContain('canDeleteVersions')
    expect(HISTORY_TAB).not.toContain('deleteArchiveVersion')
    // 反向守卫：材料清单不得再留一套档位判断（同一事实只留一处副本）
    expect(ENTRY_CONTENT).not.toContain("deleteMode?: 'direct' | 'review' | 'deny'")
    expect(ENTRY_CONTENT).not.toContain('canDeleteVersions')
  })

  it('deny 不渲染删除入口（只读 `delete_mode`，不拼角色）', () => {
    expect(ENTRY_CONTENT).toContain("if (row.delete_mode === 'deny') return false")
  })
})

describe('Phase 154：附件页签退役（源码审查防复活）', () => {
  /** 去掉 JS 块 / 行注释与 HTML 注释 —— 只审真正会执行 / 会渲染的内容。 */
  function stripComments(text: string): string {
    return text
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/<!--[\s\S]*?-->/g, '')
  }
  const PANEL_CODE = stripComments(PANEL)
  const ENTRY_CODE = stripComments(ENTRY_CONTENT)

  it('附件页签组件已删除（不是「只读保留」）', () => {
    const tabUrl = new URL('./components/ArchiveAttachmentsTab.vue', import.meta.url)
    // 2026-11-17：中文/空格路径下 `URL.pathname` 是百分号编码的，必须先解码
    expect(existsSync(decodeURIComponent(tabUrl.pathname).replace(/^\/+/, ''))).toBe(false)
  })

  it('两个面板都**不再**出现任何附件接口调用', () => {
    // ⚠️ `uploadArchiveEntry`（上传即建材料）**不在此列** —— 它是文件材料的唯一创建入口。
    for (const banned of [
      'uploadEntryAttachment',
      'deleteArchiveAttachment',
      'uploadProjectAttachment',
      'deleteProjectAttachment',
      'listProjectAttachments',
      'listArchiveEntryAttachments',
    ]) {
      expect(PANEL_CODE).not.toContain(banned)
      expect(ENTRY_CODE).not.toContain(banned)
    }
  })

  it('材料链不再有「附件」入口与附件能力位消费点', () => {
    expect(ENTRY_CODE).not.toContain('openAttachDialog')
    expect(ENTRY_CODE).not.toContain('can_manage_attachments')
    // 文件材料的正文：读 → material-file；写 → 替换（§3）
    expect(ENTRY_CODE).toContain('replaceMaterialFile')
    expect(ENTRY_CODE).toContain('triggerReplaceFile')
    expect(ENTRY_CODE).toContain('isFileMaterial')
  })

  it('⚠️ 2026-10-13：「我的附件」只读弹窗已**整块退役**', () => {
    // 原钉的是「弹窗还在、只是只读」；用户裁决后该弹窗随操作列下线一并删除。
    // 防复活：本面板不得再出现附件上传 / 删除接口，也不得回流该弹窗。
    expect(PANEL_CODE).not.toContain('uploadProjectAttachment')
    expect(PANEL_CODE).not.toContain('deleteProjectAttachment')
    expect(PANEL).not.toContain('我的附件')
  })
})
