/**
 * 「我的档案」合并视图 —— **工作台与档案中心共用的一份数据口径**（Phase 245）。
 *
 * ```text
 * 病象（2026-12-01 发现）
 *   教师端两处各算一套：
 *   · 档案中心（TeacherArchiveTabs）：档案为骨架（responsible=我 ∧ PROJECT）+ 材料挂靠 → 26 行
 *   · 工作台指标卡：只数材料（GET /maintenance/summary）        → total 10
 *   于是同一时刻工作台说「已归档 1」、档案中心说「已归档 17」。
 *
 * 根因不是谁算错，而是**分母不同**：2027 学年该教师 23 份项目档案里只有 7 条材料
 * （上传类栏目靠 Phase 238 回填才有材料），只数材料必然漏掉没材料的那批。
 * ```
 *
 * 所以这里把「合并 + 分桶」抽成纯函数，两个页面都调它：
 * **同一份数据源、同一个合并方式、同一个状态桶**，数字想不一致都难。
 *
 * - 合并以**档案为骨架**（教师认「T68 实习基地建设情况」，不认表名）；
 * - 材料按 `archive_id` 挂到档案上；剩下没挂上的材料（维护档案不在 PROJECT 查询里）单独成行；
 * - 分桶走 `resolveArchiveStatBucket`（档案级优先、材料级兜底），与管理端「维护档案」同源。
 */
import type { ArchiveRow } from '@/api/archives'
import type { MaintenanceItem } from '@/api/maintenance'
import { archiveTypeOf, PERSONAL_ARCHIVE_LABEL, PROJECT_ARCHIVE_LABEL } from '@/utils/archiveType'
import {
  maintenanceCardStateLabel,
  maintenanceStatusLabel,
  maintenanceStatusTag,
  resolveArchiveStatBucket,
  termWord,
  type ArchiveStatBucket,
  type TagType,
} from '@/utils/maintenanceStatus'

/** 合并后的一行（档案骨架 + 可选材料）。 */
export interface MyArchiveRow {
  key: string
  archiveId: number | null
  /** 材料 id：没有关联材料时为 null（撤销 / 生成档案要它）。 */
  itemId: number | null
  year: number
  bucket: ArchiveStatBucket
  name: string
  typeLabel: string
  typeTag: 'primary' | 'success'
  statusText: string
  statusTag: TagType
  meta: string[]
  overdue: boolean
  dueSoon: boolean
  initiatorName: string | null
  initiatorRole: string | null
  canRevoke: boolean
  canDownload: boolean
  downloadBlockedReason: string | null
  /** 材料提交时间（工作台排序用；没有材料就是 null）。 */
  submittedAt: string | null
  /** 档案归档时间（工作台「最近归档」排序用；没有材料时为 null）。 */
  archivedAt: string | null
}

/** 四张状态卡的计数（`all` = 应报 = todo + reviewing + archived，作废不计入）。 */
export interface ArchiveBucketCounts {
  all: number
  todo: number
  reviewing: number
  archived: number
  cancelled: number
}

function statusTextOf(bucket: ArchiveStatBucket, item: MaintenanceItem | null): string {
  if (bucket === 'archived') return maintenanceStatusLabel('archived')
  if (bucket === 'reviewing') return maintenanceStatusLabel('reviewing')
  if (bucket === 'cancelled') return maintenanceStatusLabel('cancelled')
  // 待填报：材料状态更具体（草稿 / 待维护），没有材料就按「待填报」说
  if (item) return maintenanceCardStateLabel(item.status, null)
  return maintenanceStatusLabel('todo')
}

function buildFromArchive(archive: ArchiveRow, item: MaintenanceItem | null): MyArchiveRow {
  const bucket = resolveArchiveStatBucket({
    materialStatus: item?.status,
    archiveStatus: archive.status,
    archiveLiveStatus: item?.archive_status,
  })
  const isProject = archiveTypeOf({ archive_type: archive.archive_type }) === 'project'
  // 第二行只放「谁负责 + 什么时候要交」—— 栏目名与档案名高度重复，铺上去只是噪音
  const meta = [`负责人：${archive.responsible_name ?? '我'}`]
  meta.push(item?.deadline ? `截止：${item.deadline}` : '截止：按学年周期')
  // 已归档 / 已撤销的行不再喊逾期：那已经翻篇了，标红只会让人以为还要动手
  const live = bucket === 'todo' || bucket === 'reviewing'
  return {
    key: `archive-${archive.id}`,
    archiveId: archive.id,
    itemId: item?.id ?? null,
    year: archive.year,
    bucket,
    name: archive.name,
    typeLabel: isProject ? PROJECT_ARCHIVE_LABEL : PERSONAL_ARCHIVE_LABEL,
    typeTag: isProject ? 'primary' : 'success',
    statusText: statusTextOf(bucket, item),
    statusTag: maintenanceStatusTag(bucket === 'todo' ? 'draft' : bucket),
    meta,
    overdue: live && Boolean(item?.overdue),
    dueSoon: live && Boolean(item?.due_soon),
    initiatorName: item?.initiator_name ?? null,
    initiatorRole: item?.initiator_role ?? null,
    canRevoke: Boolean(archive.can_revoke_archive),
    canDownload: Boolean(archive.can_download),
    downloadBlockedReason: archive.download_blocked_reason ?? null,
    submittedAt: item?.submitted_at ?? null,
    archivedAt: item?.archived_at ?? item?.reviewed_at ?? null,
  }
}

/** 材料有、档案列表里没有的行（维护档案不在 `archive_type='PROJECT'` 的查询里）。 */
function buildFromItem(item: MaintenanceItem): MyArchiveRow {
  const bucket = resolveArchiveStatBucket({
    materialStatus: item.status,
    archiveLiveStatus: item.archive_status,
  })
  const isProject = String(item.archive_type ?? '') === 'PROJECT'
  /**
   * 名称与管理端「维护档案」同一套口径（`MyMaintenancePanel.cardName`）：
   * 项目档案 → 项目名；**无表材料 → 「上传文件」**；其余 → 编号 + 表名。
   * 别退成「档案」这种什么都没说的词 —— 截图上会出现一整列「档案」。
   */
  const hasForm = item.form_id != null
  const fallback = [item.form_no, item.form_name].filter(Boolean).join(' ').trim()
  const name = item.project_name ?? (hasForm ? fallback || '维护档案' : '上传文件')
  const meta = [`负责人：${item.owner_name ?? '我'}`]
  if (hasForm && item.form_name) meta.push(`表：${item.form_name}`)
  meta.push(item.deadline ? `截止：${item.deadline}` : `学期：${termWord(item.term)}`)
  const live = bucket === 'todo' || bucket === 'reviewing'
  return {
    key: `item-${item.id}`,
    archiveId: item.archive_id ?? null,
    itemId: item.id,
    year: item.year,
    bucket,
    name,
    typeLabel: isProject ? PROJECT_ARCHIVE_LABEL : PERSONAL_ARCHIVE_LABEL,
    typeTag: isProject ? 'primary' : 'success',
    statusText: statusTextOf(bucket, item),
    statusTag: maintenanceStatusTag(bucket === 'todo' ? 'draft' : bucket),
    meta,
    overdue: live && item.overdue,
    dueSoon: live && item.due_soon,
    initiatorName: item.initiator_name ?? null,
    initiatorRole: item.initiator_role ?? null,
    canRevoke: Boolean(item.can_revoke_archive),
    canDownload: false,
    downloadBlockedReason: null,
    submittedAt: item.submitted_at ?? null,
    archivedAt: item.archived_at ?? item.reviewed_at ?? null,
  }
}

/**
 * 合并：**档案为骨架**，按 `archive_id` 挂材料；剩下没被挂上的材料单独成行。
 *
 * 不用「材料为骨架」是因为教师认的是「T68 实习基地建设情况」这种档案名，而不是表名。
 */
export function buildMyArchiveRows(
  archives: readonly ArchiveRow[],
  items: readonly MaintenanceItem[],
): MyArchiveRow[] {
  // 2026-12-23 用户截图「为什么有 2 条？当期档案不是只有一个吗」：
  // 一个档案下现在可能有多条材料（如 T29 正文 + 「佐证材料」行），旧实现按 archive_id
  // 只留**最后一条**材料挂上去，另一条被当成"没有档案的材料"又单独成行 → 同一档案两条同名卡。
  // 现在：按 archive_id 归组 → 一条档案只出一行；被挂到档案的材料全部记为已用，
  // 不再流入"独立材料行"分支。代表材料优先取**正文材料**（没有佐证标题的），
  // 这样逾期/截止按正文材料判断，而不是随机取最后一条。
  const itemsByArchiveId = new Map<number, MaintenanceItem[]>()
  for (const item of items) {
    if (item.archive_id == null) continue
    const list = itemsByArchiveId.get(item.archive_id)
    if (list) list.push(item)
    else itemsByArchiveId.set(item.archive_id, [item])
  }
  const rows: MyArchiveRow[] = []
  const usedItems = new Set<number>()
  for (const archive of archives) {
    const group = itemsByArchiveId.get(archive.id) ?? []
    // 正文材料优先（佐证材料行是附加的，不该决定逾期与截止）
    const primary = group.find((it) => !/佐证/.test(it.title ?? '')) ?? group[0] ?? null
    for (const it of group) usedItems.add(it.id)
    rows.push(buildFromArchive(archive, primary))
  }
  for (const item of items) {
    if (usedItems.has(item.id)) continue
    rows.push(buildFromItem(item))
  }
  return rows
}

/** 四桶计数 —— 工作台指标卡与档案中心状态卡**必须**用它，别各数各的。 */
export function countArchiveBuckets(rows: readonly MyArchiveRow[]): ArchiveBucketCounts {
  const counts: ArchiveBucketCounts = {
    all: 0,
    todo: 0,
    reviewing: 0,
    archived: 0,
    cancelled: 0,
  }
  for (const row of rows) {
    if (row.bucket === 'cancelled') {
      counts.cancelled += 1
      continue
    }
    counts[row.bucket] += 1
  }
  // 应报 = 待填报 + 审核中 + 已归档（作废不计入）
  counts.all = counts.todo + counts.reviewing + counts.archived
  return counts
}

/**
 * 某一桶的行，**要人动手的排前面**（工作台「待我处理」Top 5 用）：
 * 逾期 → 即将到期 → 其余按档案 id 倒序（新建的靠前）。
 */
export function rowsInBucket(rows: readonly MyArchiveRow[], bucket: ArchiveStatBucket): MyArchiveRow[] {
  const urgency = (row: MyArchiveRow): number => (row.overdue ? 0 : row.dueSoon ? 1 : 2)
  return rows
    .filter((row) => row.bucket === bucket)
    .sort((a, b) => urgency(a) - urgency(b) || (b.archiveId ?? 0) - (a.archiveId ?? 0))
}
