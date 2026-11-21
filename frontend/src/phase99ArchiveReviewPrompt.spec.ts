/**
 * Phase 99（`docs/phase99-material-draft-delete-and-instance-repair.md` §7）：前端契约。
 *
 * 盯住三件容易回退的事：
 * 1. **档案级审核链** —— 详情抽屉的「提交审核 / 提交并归档」只读后端下发的
 *    `detail.requires_review`，**不再**用「当前登录人」的 `fetchMyReviewers('ARCHIVE')` 猜
 *    （查看别人的档案时，那个答案属于看的人，不是这份档案）；
 * 2. **版本删除独立口径** —— 档案级 `delete_mode` 只有 `direct / review / deny` 三档；
 * 3. **材料删除保留 `draft_direct`** —— 材料行的 `delete_mode` 不受版本回退影响。
 *
 * 这类改动多为「换数据源 / 收紧联合类型」型，靠源码审查盯住防回退（注释先剥掉再断言）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 去掉注释（注释里允许提旧名字解释「为什么删」，但不算**使用**）。 */
function stripComments(raw: string): string {
  return raw
    .split('\n')
    .filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
    .join('\n')
}

const ARCHIVES_API = source('./api/archives.ts')
const ARCHIVES_API_CODE = stripComments(ARCHIVES_API)
const ENTRY_API = source('./api/archiveEntries.ts')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')
const DRAWER_CODE = stripComments(DRAWER)
const VIEW = source('./views/ArchivesView.vue')
const VIEW_CODE = stripComments(VIEW)
const ENTRY_CONTENT = source('./components/ArchiveEntryContent.vue')
const ENTRY_CONTENT_CODE = stripComments(ENTRY_CONTENT)
const HISTORY_TAB_CODE = stripComments(source('./components/ArchiveHistoryTab.vue'))

describe('Phase 99 §4 档案级审核链字段', () => {
  it('api/archives：ArchiveDetail 声明 reviewer_count / requires_review', () => {
    expect(ARCHIVES_API).toContain('reviewer_count?: number')
    expect(ARCHIVES_API).toContain('requires_review?: boolean')
  })

  it('抽屉：提交文案只读档案级 requires_review（不再吃父级 prop）', () => {
    expect(DRAWER).toContain('const archiveRequiresReview = computed(() => detail.value?.requires_review === true)')
    expect(DRAWER).toContain('hasReviewer: archiveRequiresReview.value,')
    expect(DRAWER).toContain("archiveRequiresReview.value ? '提交审核' : '提交并归档',")
    expect(DRAWER).toContain(
      "ElMessage.success(archiveRequiresReview.value ? '已提交审核' : '当前无审核人，已直接归档入库')",
    )
    // 代码里**不再**出现父级 prop 的取值（注释里提到旧名不算）
    expect(DRAWER_CODE).not.toContain('props.archiveHasReviewer')
  })

  it('ArchivesView：抽屉不再接收 archive-has-reviewer（Phase 102 后列表页连「我的审核人」也不拉了）', () => {
    expect(VIEW_CODE).not.toContain('archive-has-reviewer')
    expect(VIEW).toContain(':archive-id="detailArchiveId"')
    // Phase 102 §2.2：删除文案分流改读行能力位 `row.can_delete`（后端 can_delete 同一真源），
    // 「我的审核人」在列表页已无消费者 → 整个 `loadMyArchiveReviewers` 移除。
    expect(VIEW).not.toContain('loadMyArchiveReviewers')
    expect(VIEW).not.toContain('data-action="revoke"')
  })
})

describe('Phase 99 §5 版本删除独立口径', () => {
  it('api/archives：档案级 delete_mode 收窄为三档（无 draft_direct）', () => {
    expect(ARCHIVES_API).toContain("delete_mode?: 'direct' | 'review' | 'deny'")
    expect(ARCHIVES_API_CODE).not.toContain("'draft_direct'")
  })

  it('Phase 201：文件版本删除（含 `deleteMode` 三档）随「管理文件版本」一并退役', () => {
    // ⚠️ 不能对整份源码断言 —— **材料行**的 `delete_mode` 仍合法地含 `draft_direct`
    // （本档只针对**文件版本**的 `deleteMode` prop）。
    // 迁移链：归档文件页签 →（Phase 105 §三）材料清单 →（Phase 197）历史记录材料组
    // →（Phase 201）整体下线（历史记录只比内容版本，不再有文件版本删除）。
    expect(HISTORY_TAB_CODE).not.toContain('deleteMode')
    expect(HISTORY_TAB_CODE).not.toContain('canDeleteVersions')
    // 反向守卫：材料清单也不得声明文件版本的档位 prop（否则就是两套真源）
    expect(ENTRY_CONTENT_CODE).not.toContain("deleteMode?: 'direct' | 'review' | 'deny'")
  })
})

describe('Phase 99 §2 材料删除保留 draft_direct', () => {
  it('api/archiveEntries：材料行 delete_mode 仍含 draft_direct', () => {
    expect(ENTRY_API).toContain("delete_mode?: 'direct' | 'draft_direct' | 'review' | 'deny'")
  })

  it('ArchiveEntryContent：行内删除入口仍放行 draft_direct', () => {
    expect(ENTRY_CONTENT).toContain("if (row.delete_mode === 'direct' || row.delete_mode === 'draft_direct' || row.delete_mode === 'review') return true")
    expect(ENTRY_CONTENT).toContain("if (row.delete_mode === 'deny') return false")
  })
})
