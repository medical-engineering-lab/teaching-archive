/**
 * Phase 100（`docs/phase100-collaborator-scope-and-bundle-download.md`）前端契约。
 *
 * 盯住六件事（都是「换数据源 / 加能力位」型改动，容易在后续阶段被顺手改回去）：
 * 1. **取消确认**（§1）—— 主操作优先级 `取消确认 > 确认 > 提交项目 > 查看归档文件`，
 *    且抽屉分支真的调 `unconfirmProjectMember`；
 * 2. **确认后锁自己**（§2）—— 只读原因码 `member_confirmed`（后端下发，前端只渲染）；
 * 3. **协作人只看自己**（§3）—— 材料行按行级 `can_preview` / `can_download` 显隐按钮，
 *    未下发时按 `true` 兜底（旧响应 / 维护档案不回归）；
 * 4. **整档下载闸**（§4）—— 列表行「下载」在 `draft` / `rejected` 置灰 + 点击兜底；
 * 5. **整档 ZIP**（§5）—— 走 `downloadArchiveBundle`（打包），不再是「下一个当前版本文件」；
 * 6. **材料分组**（§6）—— 表格数据源改成 `displayEntries`（负责人第一组、协作人按姓名）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { ArchiveDetail } from '@/api/archives'
import { resolvePrimaryAction } from '@/utils/archiveActions'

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

const ACTIONS = source('./utils/archiveActions.ts')
const ACTIONS_CODE = stripComments(ACTIONS)
const MAINT_API = source('./api/maintenance.ts')
const ARCHIVES_API = source('./api/archives.ts')
const ENTRIES_API = source('./api/archiveEntries.ts')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')
const DRAWER_CODE = stripComments(DRAWER)
const ENTRY_CONTENT = source('./components/ArchiveEntryContent.vue')
const ENTRY_CONTENT_CODE = stripComments(ENTRY_CONTENT)
const VIEW = source('./views/ArchivesView.vue')

/** 详情 fixture（只填与主操作解析相关的字段）。 */
function detail(patch: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 261,
    name: '教学活动',
    archive_no: 'P-261',
    category_id: 1,
    category_name: '教学活动',
    college_id: 1,
    college_name: '信息学院',
    department_id: 3,
    department_name: '软件教研室',
    year: 2026,
    responsible_user_id: 9,
    responsible_name: '王老师',
    uploader_id: 9,
    uploader_name: '王老师',
    task_item_id: null,
    task_kind: null,
    archive_type: 'PROJECT',
    status: 'draft',
    current_version_id: null,
    created_at: '2026-10-09T10:00:00',
    description: null,
    deleted_at: null,
    versions: [],
    has_online_form: true,
    has_form: true,
    can_edit_metadata: false,
    can_submit_project: false,
    can_manage_archive: false,
    can_review_archive: false,
    can_attempt_submit_maintenance: false,
    ...patch,
  }
}

describe('Phase 100 §1 协作人取消确认', () => {
  it('archiveActions：新增动作码与两个输入字段', () => {
    expect(ACTIONS).toContain("| 'unconfirm_project_member'")
    expect(ACTIONS).toContain('can_unconfirm_member?: boolean')
    expect(ACTIONS).toContain('unconfirm_blocked_reason?: string | null')
  })

  it('archiveActions：优先级 = 取消确认 > 确认（源码顺序）', () => {
    const unconfirmAt = ACTIONS_CODE.indexOf('if (input.can_unconfirm_member')
    const confirmAt = ACTIONS_CODE.indexOf('if (input.can_confirm_member)')
    expect(unconfirmAt).toBeGreaterThan(-1)
    expect(confirmAt).toBeGreaterThan(-1)
    expect(unconfirmAt).toBeLessThan(confirmAt)
  })

  it('resolvePrimaryAction：已确认 → 主操作「取消确认」（可点）', () => {
    const action = resolvePrimaryAction({
      can_unconfirm_member: true,
      detail: detail(),
      entry: null,
    })
    expect(action?.code).toBe('unconfirm_project_member')
    expect(action?.label).toBe('取消确认')
    expect(action?.type).toBe('info')
    expect(action?.disabled).toBe(false)
  })

  it('resolvePrimaryAction：档案已提交 → 入口保留但置灰 + 原因', () => {
    const action = resolvePrimaryAction({
      can_unconfirm_member: false,
      unconfirm_blocked_reason: '当前档案状态不允许取消确认',
      detail: detail({ status: 'submitted' }),
      entry: null,
    })
    expect(action?.code).toBe('unconfirm_project_member')
    expect(action?.disabled).toBe(true)
    expect(action?.disabledReason).toBe('当前档案状态不允许取消确认')
  })

  it('api/maintenance：unconfirmProjectMember 打到 unconfirm 端点', () => {
    expect(MAINT_API).toContain('export async function unconfirmProjectMember(')
    expect(MAINT_API).toContain('`/maintenance/projects/${archiveId}/members/${memberId}/unconfirm`')
  })

  it('抽屉：装配能力位 + 分支真的调接口', () => {
    expect(DRAWER).toContain('can_unconfirm_member: detail.value?.can_unconfirm_member === true')
    expect(DRAWER).toContain(
      'unconfirm_blocked_reason: detail.value?.unconfirm_blocked_reason ?? null',
    )
    expect(DRAWER).toContain("case 'unconfirm_project_member': {")
    expect(DRAWER_CODE).toContain('await unconfirmProjectMember(')
    expect(DRAWER).toContain(
      "import { markMemberReady, unconfirmProjectMember } from '@/api/maintenance'",
    )
  })
})

describe('Phase 100 §3 协作人只看自己的材料（行级能力位）', () => {
  it('api/archiveEntries：材料行声明 can_preview / can_download', () => {
    expect(ENTRIES_API).toContain('can_preview?: boolean')
    expect(ENTRIES_API).toContain('can_download?: boolean')
  })

  it('ArchiveEntryContent：行级按钮只读后端能力位，未下发按 true 兜底', () => {
    expect(ENTRY_CONTENT).toContain('function canPreviewRow(row: ArchiveEntry): boolean {')
    expect(ENTRY_CONTENT).toContain('return row.can_preview !== false')
    expect(ENTRY_CONTENT).toContain('function canDownloadRow(row: ArchiveEntry): boolean {')
    expect(ENTRY_CONTENT).toContain('return row.can_download !== false')
    expect(ENTRY_CONTENT_CODE).toContain('v-if="canPreviewRow(row)"')
    // Phase 246：下载在能力位之外还叠了一条「空文件材料不给下载」的闸门
    expect(ENTRY_CONTENT_CODE).toMatch(/v-if="canDownloadRow\(row\)(\s*&&[^"]*)?"/)
  })
})

describe('Phase 100 §6 材料列表按提交人分组', () => {
  it('表格数据源改成 displayEntries（不是裸 entries）', () => {
    // Phase 264：表格绑的是分页后的切片（数据源仍是 displayEntries）
    expect(ENTRY_CONTENT_CODE).toContain(':data="pageEntries"')
    expect(ENTRY_CONTENT_CODE).toContain('const displayEntries = computed<ArchiveEntry[]>(() => {')
  })

  it('排序口径：负责人第一组 → 同组按姓名 → 组内按材料 id', () => {
    expect(ENTRY_CONTENT_CODE).toContain(
      'const rank = (uid: number) => (ownerId !== null && uid === ownerId ? 0 : 1)',
    )
    expect(ENTRY_CONTENT_CODE).toContain("return nameOf(a.user_id).localeCompare(nameOf(b.user_id), 'zh-Hans-CN')")
    expect(ENTRY_CONTENT_CODE).toContain('return a.entry_id - b.entry_id')
  })

  it('非项目档案（无 archive_member）原样返回，不引入排序抖动', () => {
    expect(ENTRY_CONTENT_CODE).toContain(
      'if (!isProjectArchive.value || !list.length) return list',
    )
  })
})

describe('Phase 100 §4/§5 整档下载：填报中置灰 + 打包 ZIP', () => {
  it('api/archives：声明整档下载能力位 + 原因', () => {
    expect(ARCHIVES_API).toContain('can_download?: boolean')
    expect(ARCHIVES_API).toContain('download_blocked_reason?: string | null')
  })

  it('api/archives：downloadArchiveBundle 打 bundle-download 且按 blob 收', () => {
    expect(ARCHIVES_API).toContain('export async function downloadArchiveBundle(')
    expect(ARCHIVES_API).toContain('`/archives/${archiveId}/bundle-download`')
    expect(ARCHIVES_API).toContain("responseType: 'blob'")
  })

  it('ArchivesView：下载走共用工具（整档 ZIP），按钮按后端能力位置灰（Phase 168 改向）', () => {
    // Phase 168：执行体收进 `utils/archiveDownload.ts`（管理端 / 教师端共用一份），
    // 视图只保留「置灰兜底 + 调用」；`draft/rejected` 的判断已交回后端能力位。
    expect(VIEW).toContain('await downloadArchiveBundleToFile(row.id, row.archive_no)')
    expect(VIEW).toContain('if (row.can_download === false) {')
    expect(VIEW).toContain('data-action="download"')
    expect(VIEW).toContain('@action="onRowAction(row, $event)"')
    // Phase 168：整档下载回到卡片，不再挂详情抽屉的档案级操作
    expect(VIEW).not.toContain(':extra-actions="detailExtraActions"')
    expect(VIEW).not.toContain('archiveDownloadBlocked')
  })
})
