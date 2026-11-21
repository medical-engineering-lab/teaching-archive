<script setup lang="ts">
/**
 * 教师版档案中心（Phase 29 第 2 轮）。
 *
 * ```text
 * 档案填报         负责人=本人 的项目档案（主任分配的台账）：编号 / 栏目 / 学年 / 状态，
 *                  点卡片直接进档案详情抽屉的「材料清单」（2026-11-18 新增，排第一）
 * 维护档案         项目名 / 表名 / 类型 / 负责人 / 我的角色 / 学年学期 / 截止时间 / 状态
 * 已提交           项目名 / 表名 / 类型 / 提交时间 / 审核状态 / 退回原因
 * 已归档           档案名称 / 项目名 / 类型 / 负责人 / 来源表 / 归档时间 / 清单 / 详情 · 下载
 *
 * 2026-10-05（需求）：①各页签统一显示「项目名」；②去掉恒为空的「表号」列；
 * ③有在线表格的行不再重复给「提交」（提交动作在填报页完成），仅附件行保留。
 * ```
 *
 * Phase 90 §2.2（`docs/phase90-archive-delete-list-parity-review-diff.md`）：
 * **操作列与维护档案对齐** —— 「材料 / 提交记录」不再排除项目档案行（两处入口同一个
 * `openMaterialTab`）；**删掉「我的附件」**（附件统一走详情抽屉「附件」页签，成员维度
 * 通道已在 `ArchiveAttachmentsTab.vue` §2.3 补齐）。§2.4：表名列「上传文件」改**不可点提示**。
 *
 * Phase 77 §2.2：本面板**删除「在线填报」入口**（连同「选择预设表格」弹窗一起下线）——
 * 填报唯一路径 = 「材料 / 提交记录」→ 档案详情抽屉「材料清单」→ 材料行的「修改」。
 * （Phase 240 起材料清单的「+ 新增材料」入口已下线，材料由系统按任务铺。）
 *
 * 「维护档案」页签（Phase 32 起可见名原为「我维护中的档案」，2026-11-18 改为「维护档案」，
 * 内部 `name` 仍为 `pending` 不动）就是原来独立的「我的档案」维护列表（Phase 24 的
 * `/maintenance/mine` 已删除，内容整块迁入这里），教师档案维护统一在档案中心完成。
 * 审核机制、档案落库方式、正式档号一律不变。
 *
 * Phase 34：列表加「类型」列（维护档案 / 项目档案）。
 *
 * ⚠️ 2026-10-13 用户裁决：**「操作」列整列下线**（行点击已改走档案详情抽屉），
 * 原先只服务操作列的**三个绑定**（主按钮文案 / 仅附件行提交按钮 / 提交分发）
 * **已整体删除** —— 它们自操作列下线后**零渲染点**，是孤儿形态（正是这次功能丢失的形状）。
 * 提交 / 标记完成仍有入口：档案详情抽屉的主操作（`can_submit_project` →
 * `submitArchive`；`confirm_project_member` → 标记完成接口）。
 *
 * Phase 35：顶部新增「手动上传」主按钮 —— 只 `emit` 通知父组件（`ArchivesView`）
 * 打开同一个「上传档案」弹窗，**不在这里复制第二套上传逻辑**（仍走 createArchive + submitArchive）。
 *
 * Phase 178：页签上方曾加**档案类型三段筛选**（全部 / 维护档案 / 项目档案）。
 *
 * **Phase 239（2026-11-20 用户裁决）已撤掉那排按钮** —— 用户原话：
 * 「去掉配置我的维护档案，维护档案，项目档案等选项」。四个页签本身已按状态分桶，
 * 类型区分由每行开头的「项目档案 / 维护档案」标签 + 列表内的类型分组标题承担。
 * 判定口径仍统一在 `utils/archiveType.ts`（`PROJECT` → 项目，其余一律个人，
 * 含 `archive_type` 为 `null` 的老数据）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  ensureArchiveForItem,
  listMyMaintenanceItems,
  type MaintenanceEntryBrief,
  type MaintenanceItem,
} from '@/api/maintenance'
import { revokeArchive, searchArchives, type ArchiveRow } from '@/api/archives'
import { fetchMyReviewers } from '@/api/business'
import { useAuthStore } from '@/stores/auth'
// 维护项用维护链路自己的标签（Phase 68 起：草稿 / 已提交 / 已取消，没有「已锁定」；
// Phase 153 C3 起 `finalized` 文案统一为「已提交」），不混用任务项语义
import {
  maintenanceStatusLabel,
  maintenanceStatusTag,
  normalizeMaintenanceStatus,
  termLabel,
} from '@/utils/maintenanceStatus'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import { fetchAllPages } from '@/utils/fetchAllPages'
// Phase 161：订阅 / 标脏 / TTL 交给查询层（本组件不再自己 onRealtime）
import {
  defineRealtimeQuery,
  uniqueQueryKey,
} from '@/utils/realtimeQueries'
import type { ArchiveTabKey } from '@/utils/archiveActions'
// Phase 178/239：档案类型判定 / 分组的**唯一真源**（与管理端「维护档案」共用）。
// Phase 239 起只保留「分组」能力，`filterByType` / `countTypes` 随类型筛选按钮一起下线。
import {
  archiveTypeOf,
  groupByType,
  PERSONAL_ARCHIVE_LABEL,
  PROJECT_ARCHIVE_LABEL,
} from '@/utils/archiveType'
import RoleTag from '@/components/RoleTag.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import { archiveDeadline } from '@/utils/archiveDeadline'
// Phase 168：档案级动作（整档下载 / 删除）—— 与管理端**同一份**执行体
import { downloadArchiveBundleToFile } from '@/utils/archiveDownload'
// Phase 135 批 3（F3）：档案级状态展示 —— 与列表页 / 详情页**同一份**映射
// （`utils/archiveStatus.ts`）；这里**不**自写 `{draft:'草稿', submitted:'审核中', …}`
// 映射（第二套口径必漂）。
import { archiveStatusTag, archiveStatusText } from '@/utils/archiveStatus'
import { absorbSeen, hasNewArchive, maxArchiveIdOf, readSeen } from '@/utils/newBadge'
import TabDot from '@/components/TabDot.vue'

const authStore = useAuthStore()
const emit = defineEmits<{
  'open-upload': []
  /**
   * 列表 → 打开**唯一一份**档案详情抽屉并落到指定页签，由父级（`ArchivesView`）执行，
   * **不在本组件复制第二套附件 / 历史 / 材料 UI**。
   *
   * Phase 70：原「年度记录」弹窗里的「管理附件 / 查看历史记录」走这里。
   * Phase 71 §4.1：已归档行的「详情」也走这里（`tab='overview'`）。
   * Phase 73 补丁 2（2026-10-07）：材料列的「材料 / 提交记录」不再弹「年度记录」对话框，
   * 直接落「材料清单」页签（`tab='content'`）—— 弹窗外壳 `ArchiveEntryPanel` 随之下线。
   * 页签联合类型直接复用 `ArchiveTabKey`（`resolveArchiveTabKeys` 那份），不再手抄一份。
   */
  'open-archive-tab': [archiveId: number, tab: ArchiveTabKey]
}>()

/**
 * 2026-11-18：默认落在**第一个页签「档案填报」** —— 它排在最前，就该是进页面看到的东西；
 * 维护档案 / 已提交 / 已归档排在后面，按需切换（内部 `name` 不变，深链 `?tab=pending` 照旧可用）。
 */
const activeTab = ref<'pending' | 'submitted' | 'archived' | 'assigned'>('assigned')
const items = ref<MaintenanceItem[]>([])

/** Phase 161：切回本页 / 本页签时的新鲜期（30 秒内直接用缓存）。 */
const FRESH_TTL_MS = 30_000

/**
 * Phase 54：提交按钮**只按状态禁用** —— 不因「没有审核人 / 只上传附件 / 没有在线表格」
 * 隐藏或禁用（后端 `submit_item` 现在也允许仅附件维护项提交）。
 */
const hasReviewer = ref(false)

/**
 * 我是否有「档案类」审核人（决定提交按钮是「提交审核」还是「直接归档」）。
 *
 * Phase 161：`review-grants` 事件点名到人 —— 超管刚给这位教师配好审核人时，
 * 他这边不刷新就会一直显示「免审直通」，提交后才发现进了审核（口径对不上）。
 */
const reviewersQuery = defineRealtimeQuery<boolean>(uniqueQueryKey('archives:my-reviewers'), {
  topics: ['review-grants'],
  ttlMs: FRESH_TTL_MS,
  load: async () => (await fetchMyReviewers('ARCHIVE')).has_reviewer,
  apply: (value) => {
    hasReviewer.value = value
  },
  onError: () => {
    hasReviewer.value = false
  },
})

async function loadMyReviewers(): Promise<void> {
  await reviewersQuery.refresh({ force: true })
}

/**
 * Phase 90 §2.2 / §2.4：本组件**不再自带上传入口** ——
 * - 原「我的附件」弹窗（项目档案成员附件）整块下线：附件统一走详情抽屉的「附件」页签
 *   （Phase 90 §2.3 补齐成员维度通道；Phase 106 §一 起该页签为**只读**，
 *   上传 / 删除已收口到材料清单的**材料行**）；
 * - 原表名列「上传文件」按钮改为**不可点的灰字提示**（Phase 90 §2.4 推翻 phase88 §2.6）。
 * 当前上传入口统一在档案详情的材料清单中；本组件不再挂载任何上传弹窗。
 */

/**
 * 前端分桶（后端 `/maintenance/mine` 的 status 是单值过滤，这里一次拉全量再切分）。
 *
 * Phase 31 口径对齐：退回的档案 = **可继续修改重提**，与档案端一致算进
 * 「维护档案」桶（原可见名「我维护中的档案」），不该躺在「已提交」里让教师以为在审核队列。
 * Phase 200 §2A：退回后状态就是 `draft`，不再有 `rejected` 需要单独归桶。
 */
/**
 * Phase 64：**一行 = 一个逻辑档案**（Phase 72 保留）。
 *
 * 维护档案是一个长期档案挂多份材料，后端按材料返回多条
 * `maintenance_item`，前端按**真实 `archive_id`** 聚合成一行展示 ——
 * 这不是「按名称的假分组」（后端返回的确实同一个 `archive_id`）；
 * 材料切换与历史版本交给**档案详情抽屉的「材料清单」页签**（`ArchiveEntryContent`）。
 */
interface ArchiveRowView {
  key: string
  archive_id: number | null
  /** 该逻辑档案下的年度记录（后端 `entries`，已归一的 status）。 */
  entries: MaintenanceEntryBrief[]
  /** 该档案下的全部年度记录行（维护档案；项目档案即自身）。 */
  years: MaintenanceItem[]
  /** 代表行：优先「填报中」，否则最新年度；项目档案即自身。 */
  item: MaintenanceItem
}

/**
 * 项目档案开放态（仍走原任务/审核链路）。
 *
 * Phase 200 §2A：`rejected` 退出该集合 —— 退回后 `item.status` 被
 * `_sync_project_items_status()` 镜像成 `draft`，不会停在 `rejected`。
 */
const PROJECT_OPEN_STATUSES = ['pending', 'draft']

const pendingRows = computed<ArchiveRowView[]>(() => {
  const projectsByArchive = new Map<number, MaintenanceItem[]>()
  const orphans: ArchiveRowView[] = []
  const groups = new Map<number, MaintenanceItem[]>()
  for (const item of items.value) {
    // 2026-10-06 修复：已作废（cancelled）的材料不进「维护档案」——
    // 作废 ≠ 待办；此前维护档案分支不判状态，作废项会一直挂在列表里。
    if (normalizeMaintenanceStatus(item.status) === 'cancelled') continue
    if (isProjectItem(item)) {
      // Phase 109：项目档案与维护档案**同一判据** —— 先按**档案状态**排除已归档。
      // 材料状态只是档案状态的镜像（`_sync_project_items_status` 维护），
      // 历史上「归档后修改」的三条终态路径漏同步过 → 镜像会漂成 draft，
      // 已归档档案就会同时进「我维护中」并从「已归档」漏掉（docs/phase109-*.md）。
      if (item.archive_status === 'archived') continue
      // 在审（含 ARCHIVE_AMEND）→ 归「已提交」。后端对归档后修改按 Phase 110
      // 豁免材料状态同步，`item.status` 可能仍是 draft，不能只看材料状态。
      if (item.archive_status === 'submitted') continue
      if (PROJECT_OPEN_STATUSES.includes(item.status) && item.archive_id !== null) {
        const list = projectsByArchive.get(item.archive_id) ?? []
        list.push(item)
        projectsByArchive.set(item.archive_id, list)
      }
      continue
    }
    if (item.archive_id === null) {
      orphans.push({ key: `x${item.id}`, archive_id: null, entries: [], years: [item], item })
      continue
    }
    // Phase 78 §2.1：维护档案**已归档**（`archive_status === 'archived'`）→ 归「已归档」页签，
    // 不再留在「我维护中」（提交归档后**只出现一处**）。
    if (item.archive_status === 'archived') continue
    // Phase 135 批 3（F5 = 裁决 A）：维护档案「**归档后修改**」在审
    // （`archive_status === 'submitted'`）→ 归「已提交」页签，同样**只出现一处**
    // （判据与 `submittedRows` **同源、同字面量**，两桶互斥）。
    // 只认**档案状态**：不要写 `'reviewing'`（它不是档案状态值），也不要写 `item.status`
    // —— 材料状态只是镜像，在审的维护档名下材料可能是 `cancelled` / `draft`，按它判会**漏**。
    if (item.archive_status === 'submitted') continue
    const list = groups.get(item.archive_id) ?? []
    list.push(item)
    groups.set(item.archive_id, list)
  }
  const merged: ArchiveRowView[] = []
  for (const [archiveId, list] of groups) {
    const sorted = [...list].sort((a, b) => a.year - b.year || a.term - b.term)
    const pick =
      sorted.find((row) => normalizeMaintenanceStatus(row.status) === 'draft') ??
      sorted[sorted.length - 1]
    merged.push({
      key: `a${archiveId}`,
      archive_id: archiveId,
      entries: pick.entries ?? [],
      years: sorted,
      item: pick,
    })
  }
  const projectRows: ArchiveRowView[] = []
  for (const [archiveId, list] of projectsByArchive) {
    const sorted = [...list].sort((a, b) => b.id - a.id)
    const pick = sorted.find((row) => row.status === 'draft') ?? sorted[0]
    projectRows.push({
      key: `p${archiveId}`,
      archive_id: archiveId,
      entries: pick.entries ?? [],
      years: sorted,
      item: pick,
    })
  }
  return [...merged, ...orphans, ...projectRows]
})

/**
 * 已提交：**项目档在审 ∪ 维护档「归档后修改」在审**。
 *
 * 维护档**首次提交**不走审核（Phase 64 起；`_reject_maintenance_review` 对未归档维护档
 * 一律 400），所以本桶里出现的维护档必然是「归档后修改」那一段 —— 管理侧首次保存即进
 * 「修改中」（Phase 78 §2.3 (B)「直接改」），提交后 `archive.status = submitted`。
 */
function dedupeProjectRows(list: MaintenanceItem[]): MaintenanceItem[] {
  const seen = new Set<number>()
  const out: MaintenanceItem[] = []
  for (const item of list) {
    if (isProjectItem(item) && item.archive_id !== null) {
      if (seen.has(item.archive_id)) continue
      seen.add(item.archive_id)
    }
    out.push(item)
  }
  return out
}

const submittedRows = computed(() =>
  dedupeProjectRows(
    items.value.filter(
      (item) =>
        // 项目档案分支：普通提交看材料状态；「归档后修改」在审时后端按 Phase 110
        // 不把材料从 draft 顶成 submitted，必须同时看档案状态。
        (isProjectItem(item) &&
          (item.archive_status === 'submitted' ||
            ['submitted', 'reviewing'].includes(item.status))) ||
        // Phase 135 批 3（F5 = 裁决 A）：维护档案「归档后修改」在审 —— 按**档案状态**判。
        // 不要写 `'reviewing'`（不是档案状态值），也不要写 `item.status` —— 在审的维护档
        // 名下材料可能是 `cancelled` / `draft`，按材料状态判会**漏**。判据与 `pendingRows`
        // 的排除分支**同源**（同一字面量），两桶互斥、同一档案只出现一处。
        (!isProjectItem(item) && item.archive_status === 'submitted'),
    ),
  ),
)

/**
 * 已归档（Phase 78 §2.1 **口径变更**；Phase 109 把两个档案类型**统一到同一判据**）。
 *
 * 旧口径（phase64 时代）：维护档案的 `archive.status` **恒为 `archived`（登记态）**，
 * 拿它当「已归档」没有意义 → 这里只收项目档案，维护档案一律留在「我维护中」。
 *
 * 新口径（phase73/75/76 之后，`archive.status` 有了真实含义：`draft` = 未归档 /
 * `archived` = 已归档，维护档案也有了「提交即归档」的终态）：
 *
 * - **维护档案**（Phase 78 §2.1）：按**档案** `archive_status === 'archived'` → 提交归档后
 *   **从「我维护中」移到这里**，只出现一处（`pendingRows` 同时排除它们，两处不重复）；
 * - **项目档案**（Phase 109 统一）：**同判据、同数据源**。此前它只看**材料**
 *   `item.status === 'archived'`，而材料状态是 `archive.status` 的**镜像**
 *   （由后端 `_sync_project_items_status` 维护）。镜像一旦漂移（「归档后修改」的三条
 *   终态路径曾漏同步），已归档档案就会**同时**出现在「我维护中」并从本页签漏掉
 *   —— 见 `docs/phase109-project-archive-bucket-and-item-status-sync.md`。
 */
function isArchivedRow(item: MaintenanceItem): boolean {
  if (item.archive_id === null) return false
  return item.archive_status === 'archived'
}

const archivedRows = computed(() =>
  dedupeProjectRows(
    items.value
      .filter((item) => isArchivedRow(item))
      .sort((a, b) =>
        (a.reviewed_at ?? a.submitted_at ?? '').localeCompare(
          b.reviewed_at ?? b.submitted_at ?? '',
        ),
      ),
  ),
)

/**
 * 2026-10-17（用户需求）：**「已归档」页签支持按年筛选**。
 *
 * - 年份候选 = 当前已归档行里出现过的 `item.year`（倒序），不查后端、不新造接口；
 * - 默认「全部年份」；只影响本页签的表格，**页签上的徽标仍显示总数**（一眼能看到共几份）；
 * - 维护档案同一逻辑档案下每年一条材料 ⇒ 按年筛选正好把「某一年的归档」单独拎出来。
 */
const archivedYear = ref<number | null>(null)

const archivedYearOptions = computed(() => {
  const years = new Set<number>()
  for (const row of archivedRows.value) {
    if (typeof row.year === 'number') years.add(row.year)
  }
  return [...years].sort((a, b) => b - a)
})

const archivedRowsFiltered = computed(() =>
  archivedYear.value === null
    ? archivedRows.value
    : archivedRows.value.filter((row) => row.year === archivedYear.value),
)

// 数据变化后若选中年份已不存在 → 自动回到「全部年份」（避免表格莫名空掉）
watch(archivedYearOptions, (years) => {
  if (archivedYear.value !== null && !years.includes(archivedYear.value)) {
    archivedYear.value = null
  }
})

/* ---------------------------------------------------------------------------
 * Phase 178 → Phase 239：**类型筛选按钮已撤**（用户 2026-11-20 裁决）。
 *
 * 「全部 / 维护档案 / 项目档案」那排按钮是冗余的 —— 四个页签本身已按状态分桶，
 * 类型区分由每行开头的「项目档案 / 维护档案」标签承担。这里只保留**分组**：
 * 列表仍按类型分成两段（组标题），但不再有筛选、不再有计数。
 *
 * 判定口径仍统一从 `utils/archiveType.ts` 取，本组件**不写第二份 `=== 'PROJECT'`**
 * （「已归档」页签先按年筛，再按类型分组；年份逻辑原样不动）。
 * ------------------------------------------------------------------------- */

/** 「我维护中」是聚合视图，类型挂在**代表行** `.item` 上（另两个页签就是 `MaintenanceItem` 本身）。 */
const isPendingProjectRow = (row: ArchiveRowView): boolean => archiveTypeOf(row.item) === 'project'

const pendingGroups = computed(() => groupByType(pendingRows.value, isPendingProjectRow))
const submittedGroups = computed(() => groupByType(submittedRows.value, isProjectItem))
const archivedGroups = computed(() => groupByType(archivedRowsFiltered.value, isProjectItem))

/**
 * Phase 73 补丁 2（2026-10-07）：材料列的「材料 / 提交记录」**不再弹「年度记录」对话框** ——
 * 直接让父级打开**唯一一份**档案详情抽屉并落到「材料清单」页签。
 *
 * 原弹窗外壳 `ArchiveEntryPanel.vue`（Phase 64 的「列表按钮 → 弹窗」）随之整块下线：
 * 材料列表 / 附件 / 历史 / 保存 / 提交只保留详情抽屉那一份，不再「弹窗里操作、抽屉里看」
 * 两套状态。
 *
 * Phase 87 §2.5：**孤儿项不再只提示** —— `archive_id === null` 时先调
 * `POST /maintenance/items/{id}/ensure-archive`（幂等）补建，拿到 id 再进详情
 * （修掉「进不去 → 永远补不上 archive」的死锁）；该行也不置灰。
 */
async function openMaterialTab(view: ArchiveRowView): Promise<void> {
  let archiveId = view.archive_id
  if (archiveId === null) {
    try {
      const result = await ensureArchiveForItem(view.item.id)
      archiveId = result.archive_id
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '生成维护档案失败')
      return
    }
    if (archiveId === null) {
      ElMessage.warning('该档案尚未生成，请稍后刷新')
      return
    }
    await load()
  }
  emit('open-archive-tab', archiveId, 'content')
}

function onPendingRowClick(row: ArchiveRowView): void {
  void openMaterialTab(row)
}

function onSubmittedRowClick(row: MaintenanceItem): void {
  if (row.archive_id !== null) emit('open-archive-tab', row.archive_id, 'overview')
}

function onArchivedRowClick(row: MaintenanceItem): void {
  openArchivedDetail(row)
}

/** 材料列文案（Phase 72）：`材料 3 份 · 最近提交 2026-10-06 18:44`（未提交则只给份数）。 */
function entryYearsText(view: ArchiveRowView): string {
  const count = view.entries.length || view.years.length
  const times = (view.entries.length ? view.years : view.years)
    .map((row) => row.submitted_at)
    .filter((value): value is string => Boolean(value))
    .sort()
  const latest = times[times.length - 1]
  const base = `材料 ${count} 份`
  return latest ? `${base} · 最近提交 ${latest.slice(0, 16).replace('T', ' ')}` : base
}

/** 行状态用**代表行**的状态（Phase 68 归一后只有 draft/finalized/cancelled）。 */
function rowStatus(view: ArchiveRowView): string {
  return normalizeMaintenanceStatus(view.item.status)
}

/* ---------------------------------------------------------------------------
 * Phase 152（2026-10-17 用户裁决）：宽表 → 统一卡片行。
 *
 * 原列定义一律保留口径，只是搬到「卡片标题 + 第二行 meta」：
 * 项目名 / 表名 → 标题；负责人 / 我的角色 / 立项人 / 材料份数 / 截止 → meta。
 * 教师端**没有**配置类操作，故卡片操作区为空，点卡片直接进详情抽屉。
 * ------------------------------------------------------------------------- */

function pendingCardName(view: ArchiveRowView): string {
  const item = view.item
  if (isProjectItem(item)) return item.project_name ?? '未命名项目'
  if (!item.form_id) return '上传文件'
  return `${item.entry_code ?? item.form_no ?? ''} ${item.form_name ?? ''}`.trim() || '维护档案'
}

function pendingCardMeta(view: ArchiveRowView): string[] {
  const item = view.item
  const role = item.member_role === 'OWNER' ? '负责人' : item.member_role ? '协作人' : '—'
  return [
    `负责人：${item.owner_name ?? (isProjectItem(item) ? '—' : authStore.displayName)}`,
    `我的角色：${role}`,
    isProjectItem(item) ? termLabel(item.year, item.term) : entryYearsText(view),
    `截止：${archiveDeadline(view.years) ?? '未设截止'}`,
  ]
}

function submittedCardName(row: MaintenanceItem): string {
  return row.form_name ?? row.project_name ?? '—'
}

function submittedCardMeta(row: MaintenanceItem): string[] {
  const items = [`项目名：${row.project_name ?? '—'}`]
  if (row.submitted_at) items.push(`提交时间：${row.submitted_at}`)
  items.push(`退回原因：${row.reject_reason ?? '—'}`)
  return items
}

/**
 * 「已提交」页签的审核状态：**按行类型分岔** —— 维护档读**档案状态**
 * （其 `archive_status` 恒为 `submitted` → 「审核中」），项目档维持材料状态口径。
 */
function submittedStatusText(row: MaintenanceItem): string {
  return isProjectItem(row)
    ? maintenanceStatusLabel(row.status)
    : archiveStatusText(row.archive_status)
}

function submittedStatusTag(row: MaintenanceItem): string {
  return isProjectItem(row)
    ? maintenanceStatusTag(row.status)
    : archiveStatusTag(row.archive_status)
}

function archivedCardName(row: MaintenanceItem): string {
  return row.project_name ?? row.form_name ?? '—'
}

function archivedCardMeta(row: MaintenanceItem): string[] {
  return [
    `项目名：${row.project_name ?? '—'}`,
    `负责人：${row.owner_name ?? (isProjectItem(row) ? '—' : authStore.displayName)}`,
    `来源表：${row.entry_code ?? row.form_no ?? '—'}`,
    // Phase 78 §2.1：维护档案没有档案级 `reviewed_at`，归档时间回落材料提交时间
    `归档时间：${row.archived_at ?? row.reviewed_at ?? row.submitted_at ?? '—'}`,
    `清单：${row.form_name ?? row.project_name ?? '—'}`,
  ]
}

/**
 * Phase 158（口径变更）：页签红点 = **「自上次查看后多了新档案」**，不再是待办数量。
 *
 * ```text
 * 亮：当前页签的 archive_id 最大值 > 上次进入该页签时记录的最大值
 * 灭：进入该页签（把当前最大值写进记录）；之后再出现更大的 id → 再亮
 * 首次打开：以当前值为基线、**不亮**（老用户不该一登录就一屏红点）
 * ```
 *
 * 只挂在「维护档案」：「已提交」是等别人审、「已归档」是已完成，都不是「有新东西
 * 需要你看一眼」。记录按 `userId` 隔离，存 `localStorage`（本轮不建表，见 `utils/newBadge`）。
 */
const NEW_KEY = 'teacher-pending' as const

/** 当前「维护档案」页签的档案 id（孤儿行 `archive_id === null` 不参与）。 */
const pendingArchiveIds = computed(() =>
  pendingRows.value
    .map((row) => row.archive_id)
    .filter((id): id is number => typeof id === 'number'),
)

/** 亮不亮：纯由「记录 vs 当前最大值」决定（记录未建立时 `hasNewArchive` 恒 false）。 */
const showPendingDot = ref(false)

/** 页面数据是否至少到过一轮（不到就用空列表写基线 = 把全部档案判成新增）。 */
const loadedOnce = ref(false)

function refreshPendingDot(): void {
  if (activeTab.value !== 'pending') {
    // 不在该页签：看的是「有没有比自己上次看到的新档案」
    showPendingDot.value = hasNewArchive(
      authStore.profile.id,
      NEW_KEY,
      maxArchiveIdOf(pendingArchiveIds.value),
    )
    return
  }
  // 正在该页签：看到的东西直接并入已看，**不亮**
  showPendingDot.value = false
  absorbSeen(authStore.profile.id, NEW_KEY, pendingArchiveIds.value)
}

// 列表变化（首次加载 / 实时刷新）后重算：当前页签并入、非当前页签亮灯
watch(pendingArchiveIds, () => refreshPendingDot())
// 切页签：进入 pending 即写入记录并灭灯
watch(activeTab, () => refreshPendingDot())

/** 首次拿到数据后才立基线（保证基线来自真实列表，而不是挂载瞬间的空数组）。 */
function ensurePendingBaseline(): void {
  if (readSeen(authStore.profile.id, NEW_KEY)) return
  absorbSeen(authStore.profile.id, NEW_KEY, pendingArchiveIds.value)
}

/**
 * 三页签的**唯一**数据源（Phase 161：收进查询层）。
 *
 * ```text
 * topics: ['archives']  建档 / 提交 / 审核 / 删除 / 版本 / 附件 任一变化都算「我的档案变了」
 * 事件到达时不在本页 → 只标脏；回到本页（onActivated / 父级 ensureFresh）才拉
 * 在飞时又来事件 → 合并成一轮，不会连打三遍 `/maintenance/mine`
 * ```
 */
const itemsQuery = defineRealtimeQuery<MaintenanceItem[]>(uniqueQueryKey('archives:teacher-items'), {
  topics: ['archives'],
  ttlMs: FRESH_TTL_MS,
  // Phase 153 C2：按 `total` 拉完所有分页（原先固定 100 条，第 101 条起静默丢失）。
  load: () =>
    fetchAllPages((page, pageSize) => listMyMaintenanceItems({ page, page_size: pageSize })),
  apply: (rows) => {
    items.value = rows
    // Phase 158：数据到位后才写基线（空列表写入会把「已有档案」全判成新增）
    loadedOnce.value = true
    ensurePendingBaseline()
    refreshPendingDot()
  },
  onError: (err) => {
    items.value = []
    notifyError(err instanceof Error ? err.message : '加载维护项失败')
  },
})

/**
 * 2026-11-17：**「档案填报」页签**（原叫「分配给我的」，2026-11-18 改名并排到第一）。
 *
 * ```text
 * 场景   教研室主任把台账档案的负责人改成某位教师（= 分配）
 * 问题   这些档案不是维护项，`listMyMaintenanceItems` 一条都列不出来 ——
 *        主任那边"分配成功"，教师界面上却没有任何入口（只能等通知或深链）
 * 做法   独立页签，直接查 `archive`：负责人 = 我 ∧ 项目档案
 * ```
 *
 * 为什么不并进前三个页签：那三个页签的数据是 `MaintenanceItem`（维护链路的口径，
 * 带截止日 / 逾期 / 材料状态），项目档案是 `ArchiveRow`，字段与动作都不同。
 * 硬合并要么造一层适配、要么把两套状态语义搅在一起 —— 独立页签更清楚。
 */
const assignedRows = ref<ArchiveRow[]>([])

const assignedQuery = defineRealtimeQuery<ArchiveRow[]>(
  uniqueQueryKey('archives:teacher-assigned'),
  {
    topics: ['archives'],
    ttlMs: FRESH_TTL_MS,
    load: () =>
      fetchAllPages((page, pageSize) =>
        searchArchives({
          responsible_user_id: authStore.profile.id ?? undefined,
          archive_type: 'PROJECT',
          page,
          page_size: pageSize,
        }),
      ),
    apply: (rows) => {
      assignedRows.value = rows
    },
    onError: (err) => {
      assignedRows.value = []
      notifyError(err instanceof Error ? err.message : '加载分配给本人的档案失败')
    },
  },
)

/** 分配给本人的档案：按状态分三组展示，草稿排最前（那才是要他动手的）。 */
const ASSIGNED_ORDER: Record<string, number> = { draft: 0, submitted: 1, archived: 2 }

const assignedSorted = computed(() =>
  [...assignedRows.value].sort((a, b) => {
    const rank = (ASSIGNED_ORDER[String(a.status)] ?? 9) - (ASSIGNED_ORDER[String(b.status)] ?? 9)
    return rank !== 0 ? rank : b.id - a.id
  }),
)

const assignedLoading = assignedQuery.loading

/** 「档案填报」卡片第二行：编号 · 栏目 · 学年。 */
/**
 * 「档案填报」卡片第二行：**只留编号**（2026-11-18 用户裁决「只显示编号 档案名称」）。
 *
 * 栏目与学年原本也铺在这一行，但教师进这个页签只需要认「是哪一份、编号多少」——
 * 栏目是他要填的内容本身，学年在编号里已经带（`…-202600-…`），再铺一遍就是噪声。
 */
function assignedMeta(row: ArchiveRow): string[] {
  return [`编号：${row.archive_no ?? '—'}`]
}

/**
 * 拉三页签的数据（保留原名字：`刷新` 按钮 / `@tab-change` / 父级 `reload()` 都在用）。
 *
 * `force`：这是**用户主动要新数据**（点刷新、切页签），不复用在飞请求。
 * 停在「档案填报」页签时，刷新刷的是那条查询（两套数据源）。
 */
async function load(): Promise<void> {
  if (activeTab.value === 'assigned') {
    await assignedQuery.refresh({ force: true })
    return
  }
  await itemsQuery.refresh({ force: true })
}

/** 首次加载中才盖遮罩（后台刷新保留旧数据）。 */
const loading = itemsQuery.loading

/**
 * 供父组件（`ArchivesView`）驱动（Phase 161）。
 *
 * ```text
 * reload()        无条件重拉（父级明确要求新数据）
 * refreshIfStale() 脏了 / 超 TTL 才拉（切回 keep-alive 页签时用）
 * setTab(tab)     只接受四个真实页签，未知值忽略（深链 `?tab=xxx` 不炸页面）
 * refreshDot()    父级切页签时重算红点
 * ```
 */
const TEACHER_TABS = ['pending', 'submitted', 'archived', 'assigned'] as const

function setTab(tab: string): void {
  if (!(TEACHER_TABS as readonly string[]).includes(tab)) return
  activeTab.value = tab as (typeof TEACHER_TABS)[number]
}

async function refreshIfStale(): Promise<void> {
  // 列表和「我有没有审核人」都要按 TTL 补：后者决定提交按钮文案，
  // 断线期间漏掉 review-grants 事件时，切回来仍可能是旧文案。
  // 2026-11-17：分配给本人的项目档案也按 TTL 补（主任改派后不刷新会看到旧归属）。
  await Promise.all([
    itemsQuery.ensureFresh(),
    reviewersQuery.ensureFresh(),
    assignedQuery.ensureFresh(),
  ])
}

defineExpose({ reload: load, setTab, refreshDot: refreshPendingDot, refreshIfStale })

/**
 * 档案类型判据（`archive_type`）—— 现在**只用于展示**（类型标签上色 / 文案 / 类型筛选）。
 * ⚠️ 2026-10-13：原先这里还承担「操作列按类型分流」的口径；操作列下线后
 * 分流逻辑随 `onSubmit` 一并删除（提交入口见文件头注记）。
 *
 * Phase 178：判定**下沉到 `utils/archiveType.ts`** —— 与「我维护的档案」同一份口径，
 * 本组件不再写 `=== 'PROJECT'`（两份迟早漂）。
 */
const isProjectItem = (row: MaintenanceItem): boolean => archiveTypeOf(row) === 'project'

/** 已归档页签也会混进项目档案（项目档案审核通过＝归档），标签要能上色。 */
const archiveTypeTag = (row: MaintenanceItem): 'primary' | 'success' =>
  isProjectItem(row) ? 'primary' : 'success'

/** Phase 178：类型文案与筛选按钮**同源**（「维护档案」→「维护档案」）。 */
function archiveTypeText(row: MaintenanceItem): string {
  return isProjectItem(row) ? PROJECT_ARCHIVE_LABEL : PERSONAL_ARCHIVE_LABEL
}

/**
 * Phase 71 §4.1：已归档行的「详情」升级为**打开档案详情抽屉**（概览页签）——
 * 不再弹「维护项详情」小弹窗（那个弹窗保留给「我维护中的 / 已提交」页签看**维护项状态**）。
 * 档案尚未生成（`archive_id === null`）只提示不跳转。
 */
/**
 * Phase 168（2026-10-20 用户裁决）：**只有「已归档」页签**的卡片给「下载」「删除 / 申请删除」。
 *
 * - 「我维护中」「已提交」**不加**：档案还没定稿 / 还在别人手上，整档下载与删除都不是
 *   这两段的动作（提交 / 撤回在详情抽屉的主操作里）；
 * - 文案**只读后端能力位**：`delete_mode = direct` →「删除」，`review` →「申请删除」，
 *   `deny`（以及后端没下发时）→ 不渲染，绝不按角色写死「教研 = 申请删除」；
 * - 执行体与 `ArchivesView` 共用 `utils/archiveDownload.ts` / `utils/archiveDelete.ts`，
 *   两端的确认框文案、错误提示、文件名兜底不会漂。
 */
async function onArchivedRowAction(row: MaintenanceItem, key: string): Promise<void> {
  if (row.archive_id === null || key !== 'download') return
  if (row.can_download === false) {
    ElMessage.warning(row.download_blocked_reason ?? '暂不可下载该档案')
    return
  }
  await downloadArchiveBundleToFile(
    row.archive_id,
    row.archive_no ?? 'archive-' + row.archive_id,
  )
}

async function onRevokeRow(row: MaintenanceItem): Promise<void> {
  if (row.archive_id === null || !row.can_revoke_archive) return
  const reason = await promptArchiveRevokeReason(
    '撤销档案',
    '撤销档案「' + (row.project_name ?? row.form_name ?? row.archive_no ?? '该档案') +
      '」后，档案将变为只读的“已撤销”，关联材料与审计保留。请填写撤销原因：',
  )
  if (!reason) return
  try {
    await revokeArchive(row.archive_id, reason)
    ElMessage.success('档案已撤销')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  }
}

function openArchivedDetail(row: MaintenanceItem): void {
  if (row.archive_id === null) {
    ElMessage.warning('该档案尚未生成，请稍后刷新')
    return
  }
  emit('open-archive-tab', row.archive_id, 'overview')
}

/**
 * Phase 152（2026-10-17）：列表曾把「详情 · 下载」整列下线，下载统一收进详情抽屉。
 *
 * **Phase 168（2026-10-20 用户裁决）推翻该口径**：整档下载 / 删除是「对这份档案」的动作，
 * 每看一次都要先进详情太重 —— 已归档卡片直接给「下载」「删除 / 申请删除」按钮
 * （见 `onArchivedRowAction`），能力位由后端 `MaintenanceItem` 批量下发。
 */

/**
 * Phase 161：实时刷新的**订阅**已经在 `defineRealtimeQuery` 里建立（见上方 itemsQuery /
 * reviewersQuery），这里只剩生命周期。
 *
 * 顺序：先激活查询（此时订阅已就位）→ 再清残留草稿 → 再拉列表。
 * 旧实现是「拉完列表才 `onRealtime`」，启动那一小段时间里到的事件会丢。
 */


onMounted(() => {
  itemsQuery.activate()
  reviewersQuery.activate()
  assignedQuery.activate()
  // 2026-11-18：默认落地页签是「档案填报」，但维护档案那条也必须先备好 ——
  // 否则切到「维护档案」时会看到空列表（`load()` 只刷当前页签那一条数据源）。
  void itemsQuery.refresh({ force: true })
  void assignedQuery.refresh({ force: true })
  void loadMyReviewers()
})

onBeforeUnmount(() => {
  itemsQuery.dispose()
  reviewersQuery.dispose()
  assignedQuery.dispose()
})
</script>

<template>
  <div class="teacher-archive">
    <!-- Phase 35：手动上传入口 —— 交给父组件（ArchivesView）打开同一个弹窗 -->
    <div class="teacher-archive-head">
      <span class="teacher-archive-title">我的档案</span>
      <div class="teacher-archive-tools">
        <el-button @click="load">刷新</el-button>
        <el-button type="primary" @click="emit('open-upload')">手动上传</el-button>
      </div>
    </div>

    <!--
      Phase 239（2026-11-20 用户裁决）：撤掉「全部 / 维护档案 / 项目档案」类型筛选。
      四个页签本身已按状态分桶（档案填报 / 维护档案 / 已提交 / 已归档），
      类型区分由每行开头的「项目档案」标签承担 —— 多一层筛选只是噪音。
    -->

    <el-tabs v-model="activeTab" @tab-change="load">
      <!--
        2026-11-18：**「档案填报」排在最前**（原「分配给我的」改名为「档案填报」）。

        教研室主任把台账档案的负责人改成某位教师后，它落在 `archive.responsible_user_id`，
        不属于维护项 —— 后面三个页签（数据源 `listMyMaintenanceItems`）列不出来。
        教师真正要动手的就是这一批，所以放在第一个页签并设为默认落地页；
        点卡片直接进档案详情抽屉的「材料清单」。
      -->
      <el-tab-pane name="assigned">
        <template #label>
          <span class="tab-label">
            档案填报
            <el-tag
              v-if="assignedRows.length"
              size="small"
              type="info"
              effect="plain"
              class="tab-count"
            >
              {{ assignedRows.length }}
            </el-tag>
          </span>
        </template>
        <div v-loading="assignedLoading" class="card-list">
          <ArchiveCompactRow
            v-for="row in assignedSorted"
            :key="row.id"
            type-label="项目档案"
            type-tag="primary"
            :name="row.name"
            :status-text="archiveStatusText(row.status)"
            :status-tag="archiveStatusTag(row.status)"
            :meta-items="assignedMeta(row)"
            @open="emit('open-archive-tab', row.id, 'content')"
          />
          <p v-if="!assignedLoading && !assignedRows.length" class="empty-hint">
            暂无需要你填报的档案
          </p>
        </div>
      </el-tab-pane>

      <!-- 维护档案：原「我维护中的档案」维护列表（2026-11-18 改名） -->
      <el-tab-pane name="pending">
        <template #label>
          <span class="tab-label">
            <!-- 2026-11-18：文案「我维护中的档案」→「维护档案」（内部 name 仍是 pending） -->
            维护档案
            <!--
              Phase 158：**改口径** —— 红点 = 「自上次查看后多了新档案」，不再是待办数量。
              页签上一律**不显示数字**（`TabDot` 是纯小圆点）。
              已提交 / 已归档都不挂：等待别人 / 已完成，不是「有新东西需要你看一眼」。
            -->
            <TabDot :show="showPendingDot" />
          </span>
        </template>
        <!-- Phase 152：统一卡片行（教师无配置类操作 → 卡片操作区为空；点卡片 → 详情） -->
        <!-- Phase 178：「全部」模式按类型分组；单选模式不显示组标题（只有一组，标题是噪音） -->
        <div v-loading="loading" class="card-list">
          <template v-for="group in pendingGroups" :key="group.key">
            <p class="type-group-title">
              {{ group.label }}（{{ group.rows.length }}）
            </p>
            <ArchiveCompactRow
              v-for="row in group.rows"
              :key="row.key"
              :type-label="archiveTypeText(row.item)"
              :type-tag="archiveTypeTag(row.item)"
              :name="pendingCardName(row)"
              :status-text="maintenanceStatusLabel(rowStatus(row))"
              :status-tag="maintenanceStatusTag(rowStatus(row))"
              :meta-items="pendingCardMeta(row)"
              @open="onPendingRowClick(row)"
            >
              <template #meta>
                <!-- Phase 87 §2.1：立项人（发起人）—— 姓名 + 角色标签 -->
                <span v-if="row.item.initiator_name" class="initiator">
                  立项人：{{ row.item.initiator_name }}
                  <RoleTag :role="row.item.initiator_role" />
                </span>
              </template>
              <template #detailExtra>
                <el-tag v-if="row.item.overdue" type="danger" size="small" effect="plain">
                  逾期
                </el-tag>
                <el-tag v-else-if="row.item.due_soon" type="warning" size="small" effect="plain">
                  即将到期
                </el-tag>
                <!--
                  Phase 135 批 3（F3 = 裁决 A）：**两态并呈** —— 材料状态与档案级状态都真实。
                  用**不带 `WithAmend`** 的两个：教师对「修改中」没有任何可执行动作。
                -->
                <el-tag
                  v-if="row.item.archive_status"
                  :type="archiveStatusTag(row.item.archive_status)"
                  size="small"
                  effect="plain"
                >
                  档案 · {{ archiveStatusText(row.item.archive_status) }}
                </el-tag>
              </template>
              <template #actions>
                <el-button
                  v-if="row.item.can_revoke_archive"
                  link
                  size="small"
                  type="danger"
                  data-action="revoke"
                  @click.stop="onRevokeRow(row.item)"
                >
                  撤销档案
                </el-button>
              </template>
            </ArchiveCompactRow>
          </template>
          <p v-if="!loading && !pendingRows.length" class="empty-hint">暂无维护中的档案</p>
        </div>
      </el-tab-pane>

      <!-- 已提交：审核链上的维护项 -->
      <el-tab-pane name="submitted">
        <template #label>
          <!-- Phase 157：已提交 = 等别人审，**不挂红点**，也不显示灰色数字（页签本身就是这段列表） -->
          <span class="tab-label">已提交</span>
        </template>
        <div v-loading="loading" class="card-list">
          <template v-for="group in submittedGroups" :key="group.key">
            <p class="type-group-title">
              {{ group.label }}（{{ group.rows.length }}）
            </p>
            <ArchiveCompactRow
              v-for="row in group.rows"
              :key="row.id"
              :type-label="archiveTypeText(row)"
              :type-tag="archiveTypeTag(row)"
              :name="submittedCardName(row)"
              :status-text="submittedStatusText(row)"
              :status-tag="submittedStatusTag(row)"
              :meta-items="submittedCardMeta(row)"
              @open="onSubmittedRowClick(row)"
            />
          </template>
          <p v-if="!loading && !submittedRows.length" class="empty-hint">暂无已提交的档案</p>
        </div>
      </el-tab-pane>

      <!-- 已归档：正式档案 -->
      <el-tab-pane name="archived">
        <template #label>
          <!-- Phase 157：已归档**去掉 badge**（已完成的存量，不是待办；数量看页签内容自己数） -->
          <span class="tab-label">已归档</span>
        </template>
        <!-- 2026-10-17：按年筛选（只作用于本页签；徽标仍显示总数） -->
        <div class="archived-filter">
          <span class="archived-filter-label">按年</span>
          <div class="archived-year-tabs" role="tablist" aria-label="归档年份">
            <button
              type="button"
              role="tab"
              class="archived-year-tab"
              :class="{ 'is-active': archivedYear === null }"
              :aria-selected="archivedYear === null"
              @click="archivedYear = null"
            >
              全部年份
            </button>
            <button
              v-for="year in archivedYearOptions"
              :key="year"
              type="button"
              role="tab"
              class="archived-year-tab"
              :class="{ 'is-active': archivedYear === year }"
              :aria-selected="archivedYear === year"
              @click="archivedYear = year"
            >
              {{ year }} 年
            </button>
          </div>
        </div>
        <div v-loading="loading" class="card-list">
          <template v-for="group in archivedGroups" :key="group.key">
            <p class="type-group-title">
              {{ group.label }}（{{ group.rows.length }}）
            </p>
            <ArchiveCompactRow
              v-for="row in group.rows"
              :key="row.id"
              :type-label="archiveTypeText(row)"
              :type-tag="archiveTypeTag(row)"
              :name="archivedCardName(row)"
              :status-text="archiveStatusText(row.archive_status)"
              :status-tag="archiveStatusTag(row.archive_status)"
              :meta-items="archivedCardMeta(row)"
              @open="onArchivedRowClick(row)"
              @action="onArchivedRowAction(row, $event)"
            >
              <!--
                Phase 168：档案级操作回到卡片 —— 下载（整档 ZIP）+ 删除 / 申请删除。
                文案与显隐**只读后端能力位**（`can_download` / `delete_mode`）；
                操作区由 `ArchiveCompactRow` 统一 `stopPropagation`，点按钮不会打开详情。
              -->
              <template #actions>
                <el-button
                  link
                  size="small"
                  type="primary"
                  data-action="download"
                  :disabled="!row.can_download"
                  :title="row.download_blocked_reason ?? undefined"
                >
                  下载
                </el-button>

                
              </template>
            </ArchiveCompactRow>
          </template>
          <p v-if="!loading && !archivedRowsFiltered.length" class="empty-hint">
            {{ archivedYear === null ? '暂无已归档档案' : '该年份暂无归档' }}
          </p>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!--
      Phase 90 §2.2 / §2.4：原「项目档案附件」弹窗（Phase 47）与「上传文件」弹窗
      （Phase 88 §2.6）**均已下线** —— 附件 / 上传统一在**详情抽屉**完成
      （「附件」页签 = 成员附件通道；「材料清单」/「归档文件」页签 = 材料与归档文件）。
    -->

  </div>
</template>

<style scoped>
.teacher-archive :deep(.el-tabs__item) {
  font-size: 14px;
}

/* Phase 157：页签标签内联（文案 + 可选 badge），不用裸文本节点 */
.tab-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

/* 「档案填报」页签右上角的条数（其他三个页签只用红点，不显示数字） */
.tab-count {
  transform: scale(0.85);
  transform-origin: left center;
}

/* 2026-10-17：已归档页签的按年筛选条 */
.archived-filter {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.archived-filter-label {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.archived-year-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}

.archived-year-tab {
  padding: 4px 10px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
}

.archived-year-tab:hover {
  color: var(--el-color-primary);
}

.archived-year-tab.is-active {
  background: var(--el-bg-color);
  color: var(--el-color-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
}

/* Phase 178：类型筛选条（页签上方；三个页签共用） */


/* Phase 178：「全部」模式下的小组标题（维护档案 / 项目档案） */
.type-group-title {
  margin: 6px 0 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}

/* Phase 152：三个页签统一卡片列表（卡片间距 10px） */
.card-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.empty-hint {
  margin: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-placeholder);
}

.teacher-archive-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.teacher-archive-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.teacher-archive-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
</style>
