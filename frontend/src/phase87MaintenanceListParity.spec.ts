/**
 * Phase 87（`docs/phase87-maintenance-list-parity.md`）：维护档案列表对齐。
 *
 * 三端「我维护的档案」列表统一：**去掉「要求」列 + 新增「立项人」列**；
 * 学院/教研操作列收成「材料/提交记录 · 查看 · 撤销」（「填报」直连与「修改配置」下线）；
 * `PROJECT_TABS` 补上 `history`；`ArchiveHistoryTab` 按档案类型分流数据源；
 * 孤儿维护项（`archive_id === null`）点进详情时**先按需补建**（幂等）。
 *
 * 这些多为「删旧入口 / 换唯一入口」型改动，靠源码审查盯住防回退。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

describe('Phase 87 §2.1 立项人列 · 去「要求」列（三端）', () => {
  it('教师端 TeacherArchiveTabs：有「立项人」、无「要求」', () => {
    const raw = source('./components/TeacherArchiveTabs.vue')
    // Phase 152：宽表 → 统一卡片行，「立项人」列改为卡片第二行的 meta 项
    // Phase 244：四页签合并后行类型换成 MyArchiveRow，字段仍是 initiatorName/initiatorRole
    expect(raw).toContain('立项人：{{ row.initiatorName }}')
    expect(raw).toContain(':role="row.initiatorRole"')
    expect(raw).not.toContain('label="要求"')
    expect(raw).not.toContain('选填')
  })

  it('学院 / 教研端 MyMaintenancePanel：卡片有「立项人」、无「要求」', () => {
    const raw = source('./components/MyMaintenancePanel.vue')
    // 2026-10-17 卡片化（Phase 151）：表头列 → 卡片 meta 行，信息不丢
    expect(raw).toContain('立项人：{{ row.initiator_name }}')
    expect(raw).toContain('row.initiator_name')
    expect(raw).not.toContain('label="要求"')
    expect(raw).not.toContain('选填')
  })

  it('api/maintenance：`initiator_id / initiator_name / initiator_role` 三端类型齐备', () => {
    const raw = source('./api/maintenance.ts')
    expect(raw).toContain('initiator_id')
    expect(raw).toContain('initiator_name')
    expect(raw).toContain('initiator_role')
  })
})

describe('Phase 87 §2.2 操作列归位（学院 / 教研）', () => {
  const raw = source('./components/MyMaintenancePanel.vue')

  it('⚠️ 2026-10-13 推翻：操作列**整列下线** → 详情抽屉；2026-10-17 卡片化后点卡片进详情（原钉「操作列 = 材料/提交记录 · 查看 · 撤销」）', () => {
    // Phase 152：统一卡片行，点卡片空白区 → 同一份 ArchiveDetailDrawer
    expect(raw).toContain('@open="openArchiveDetail(row)"')
    expect(raw).toContain('archiveDrawerTab.value = tab')
    // 防复活：卡片里不得再有「操作」列 —— 行内按钮的唯一容器
    // （留着它就是下次把「入口还在」误判成事实的源头）
    expect(raw).not.toContain('label="操作"')
    expect(raw).not.toContain('>材料 / 提交记录</el-button>')
  })

  it('「填报」直连已下线（一律走详情抽屉 → 材料清单）', () => {
    expect(raw).not.toContain('startFillMaintenanceItem')
    expect(raw).not.toContain('formPickerVisible')
    // 2026-10-13 用户裁决：「我的附件」按 (a) 落 —— 按钮随操作列下线，
    // 其**只读弹窗与分发函数整块删除**（内容已由「档案详情 → 附件」页签承担）。
    // 防复活：按钮文案不得回流。
    expect(raw).not.toContain('我的附件')
  })

  it('「修改配置」从本列表下线（只在「维护档案配置」页签）', () => {
    expect(raw).not.toContain('updateSelfAssignment')
    expect(raw).not.toContain('@click="onEditConfig(row)"')
  })
})

describe('Phase 87 §2.3 「材料/提交记录」→ 唯一那份档案详情抽屉', () => {
  it('教师端走 emit(open-archive-tab, id, content)（父级 ArchivesView 打开抽屉）', () => {
    const raw = source('./components/TeacherArchiveTabs.vue')
    expect(raw).toContain("emit('open-archive-tab', row.archiveId, 'content')")
  })

  it('学院 / 教研端复用**同一份** ArchiveDetailDrawer（不复制 UI/逻辑）', () => {
    const raw = source('./components/MyMaintenancePanel.vue')
    expect(raw).toContain("import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'")
    expect(raw).toContain('<ArchiveDetailDrawer')
    expect(raw).toContain(':initial-tab="archiveDrawerTab"')
  })
})

describe('Phase 87 §2.4 历史记录按档案类型分流（修「项目档案预览没反应」）', () => {
  it('Phase 154：页签集合统一为 MATERIAL_TABS 四个（归档文件 + 附件页签都退役）', () => {
    const raw = source('./utils/archiveActions.ts')
    expect(raw).toContain(`const MATERIAL_TABS: ArchiveTabKey[] = [
  'overview',
  'content',
  'history',
  'timeline',
]`)
    // 老的两套「有表 / 无表」常量、outcome、附件页签一并退役
    expect(raw).not.toContain('PROJECT_TABS: ArchiveTabKey[]')
    expect(raw).not.toContain("'outcome'")
    expect(raw).not.toContain("'attachments'")
  })

  it('抽屉把 archive_type 透给 ArchiveHistoryTab（分流依据）', () => {
    const raw = source('./components/ArchiveDetailDrawer.vue')
    expect(raw).toContain(':archive-type="detail.archive_type"')
  })

  it('ArchiveHistoryTab：Phase 105 §七 —— 项目档案改走**材料维度**，旧档案级只读保留', () => {
    const raw = source('./components/ArchiveHistoryTab.vue')
    // 材料维度（与维护档案同一套）
    expect(raw).toContain('listEntryRevisions')
    expect(raw).toContain('restoreEntryRevision')
    // 旧档案级历史：只读保留（Phase 93 写过的行仍可见）
    expect(raw).toContain('listArchiveRevisions(archiveId)')
    // Phase 156：预览不再 `window.open`，改 `openPdfPreview` + 惰性调 `fetchRevisionPdfBlob`
    expect(raw).toContain('fetchRevisionPdfBlob(row.revision_id)')
    expect(raw).toContain('openPdfPreview')
    // 置灰条件与数据源一致
    expect(raw).toContain(':disabled="!row.has_content"')
    // 失败必须透出后端文案（不静默）
    expect(raw).toContain('notifyError')
    // Phase 201：材料内对比只认**内容版本**（A/B 两个 `archive_revision` 各自渲染 PDF），
    // 文件版本那条链（`archive_version` / 预览票据 / 管理弹窗）整体下线
    expect(raw).toContain('RevisionPdfCompareDialog')
    expect(raw).toContain('openRevisionCompare')
    expect(raw).not.toContain('createVersionPreviewTicket')
    expect(raw).not.toContain('versionsForEntry')
    expect(raw).not.toContain('ArchiveVersionRow')
    expect(raw).not.toContain(':disabled="!row.file_id"')
    // 反面证据：本页签**不许**自己拿 `pdf_version_id` 兜底（那会指向整档当前版本）
    expect(raw).not.toMatch(/\.pdf_version_id/)
  })
})

describe('Phase 87 §2.5 孤儿维护项按需补建（幂等）', () => {
  it('api/maintenance：新增 ensureArchiveForItem → POST /maintenance/items/{id}/ensure-archive', () => {
    const raw = source('./api/maintenance.ts')
    expect(raw).toContain('export async function ensureArchiveForItem')
    expect(raw).toContain('`/maintenance/items/${itemId}/ensure-archive`')
  })

  it('教师端孤儿行：先补建再进详情（不再只提示「尚未生成」）', () => {
    const raw = source('./components/TeacherArchiveTabs.vue')
    expect(raw).toContain('await ensureArchiveForItem(row.itemId)')
    expect(raw).toContain('if (row.archiveId !== null)')
  })

  it('学院 / 教研端孤儿行：有材料才补建，无材料坏配置不展示', () => {
    const raw = source('./components/MyMaintenancePanel.vue')
    expect(raw).toContain('async function ensureRowArchive')
    expect(raw).toContain('await ensureArchiveForItem(itemId)')
    expect(raw).toContain('if (row.item_id === null) return false')
    expect(raw).not.toContain('repairMissingItem')
  })
})

/**
 * Phase 134（`docs/phase134-history-version-pdf.md`）：历史版本预览改「按该版本内容实时渲染 PDF」。
 *
 * 预览整条从「拉内容 → 字段级两列渲染（弹窗）」换成「取 PDF → 内联打开」——
 * 老渲染器在预览路径上**不再有消费者**，靠源码审查钉住不复活。
 */
describe('Phase 134 历史版本预览改实时 PDF（反向守卫）', () => {
  const raw = source('./components/ArchiveHistoryTab.vue')
  const api = source('./api/forms.ts')

  it('预览走新端点：fetchRevisionPdfBlob(revision_id)（材料级 / 档案级同一通道）', () => {
    expect(raw).toContain('fetchRevisionPdfBlob(row.revision_id)')
    expect(raw).toContain('openPdfPreview')
    expect(api).toContain('/archive-forms/revisions/${revisionId}/pdf/render')
  })

  it('字段级渲染器与预览弹窗整块退役（防复活）', () => {
    expect(raw).not.toContain('entryContentRows')
    expect(raw).not.toContain('历史版本预览')
    expect(raw).not.toContain('viewArchiveSections')
    expect(raw).not.toContain('previewVisible')
  })

  it('预览**不再**拉 `/revisions` 详情；Phase 197 起字段对比退役 → 详情接口零消费者', () => {
    expect(raw).not.toContain('getEntryRevision(row.entry_id, row.revision_id)')
    expect(raw).not.toContain('getArchiveRevision')
    // Phase 197：旧「材料内对比」（`entryDiffRows` 字段差异表）整块下线 ——
    // 文件版本对比改为 A/B 双栏 PDF，`getEntryRevision` 在本页签**不再有任何消费者**。
    expect(raw).not.toContain('getEntryRevision')
    expect(raw).not.toContain('entryDiffRows')
  })

  it('置灰与防连点齐备（无内容不发请求；渲染中不叠点）', () => {
    expect(raw).toContain(':disabled="!row.has_content"')
    expect(raw).toContain('if (row.has_content === false) return')
    expect(raw).toContain('if (isPreviewing(key)) return')
    expect(raw).toContain('previewingKeys.value = []')
  })
})
