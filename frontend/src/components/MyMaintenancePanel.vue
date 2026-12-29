<script setup lang="ts">
/**
 * 「维护档案」面板（Phase 53 建立 / Phase 175 加自配置 / Phase 239 按用户裁决精简）。
 *
 * ```text
 * 维护档案
 *   ├─ 状态统计卡   应报 / 待填报 / 审核中 / 已归档（**可点击** → 下面列表只剩这一类）
 *   ├─ 学年下拉     只在已加载数据里筛，不发请求
 *   └─ 列表         点卡片 → 详情抽屉；撤销 / 删除记录留在卡片（按行能力位渲染）；
 *                   无维护材料的坏配置行不展示；用户端不提供「修复」入口
 * ```
 *
 * **Phase 239（2026-11-20 用户裁决）**，用户原话：
 *
 * > 教研室主任和普通教师的 我维护的档案改为维护档案，去掉配置我的维护档案，
 * > 维护档案，项目档案等选项；提供应报，已归档，审核中，待填报等点击标题，
 * > 在下面看到对应的档案
 *
 * 三件事：
 *
 * 1. **改名**：页签与面板标题「我维护的档案」→「维护档案」（`?tab=my-maintenance` 深链不变）；
 * 2. **摘掉自配置入口**：删「配置我的维护档案」按钮与该弹窗（含三栏选表器、预览、结果）。
 *    档案由院系在项目中心发布学年任务时铺开（Phase 226/238），老师不再自己配；
 *    后端 `/maintenance/self/assignments` 接口**保留**（只下线前端入口，需要时可恢复）。
 * 3. **类型筛选换成状态统计卡**：原 `全部 / 维护档案 / 项目档案`（`ArchiveTypeFilter`）撤掉 ——
 *    项目档案与维护档案在列表里已经有「项目档案」标签区分，且老师的真实疑问是
 *    「我还有几份没交」，不是「哪个类型有几份」。四张卡与「当期档案」同一套视觉
 *    （`CurrentYearArchivesPanel` 的 `.stat-cell`），一眼对得上两个页签的数字。
 *
 * ⚠️ **「已归档」要能点开，后端必须下发归档行**：Phase 150 曾裁决「归档后从
 * 『维护档案配置 / 我维护的档案』两处列表消失」（`visible_condition`），而本期要求
 * 「点『已归档』看到对应档案」必然推翻它。做法是给 `/self/assignments` 加
 * `include_archived` 开关（**默认仍 False**），只在本面板传 True ——
 * 「维护档案配置」等其它入口的 Phase 150 口径原样保留。
 *
 * 边界（不变）：
 * - 本面板**没有**任何人员选择；
 * - 所有接口走 `/maintenance/self/*`，服务端强制 `user_id = 当前登录人`；
 * - 教师端不出现本面板（由页签按角色裁剪，后端也只认 maintenance:self:* ）；
 * - 组织范围校验仍然后端说了算 —— 前端不按角色另造一套范围规则。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { QuestionFilled } from '@element-plus/icons-vue'
import {
  cancelSelfAssignment,
  deleteProjectRecord,
  deleteSelfAssignmentRecord,
  listSelfAssignments,
  ensureArchiveForItem,
  type MaintenanceAssignmentRow,
} from '@/api/maintenance'
import {
  maintenanceCardStateLabel,
  maintenanceCardStateTag,
  maintenanceStatusLabel,
  maintenanceStatusTag,
  resolveArchiveStatBucket,
  termWord,
  type TagType,
} from '@/utils/maintenanceStatus'
import { notifyError } from '@/utils/notify'
import { compareArchiveLabel } from '@/utils/archiveOrder'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import { fetchAllPages } from '@/utils/fetchAllPages'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'
import RoleTag from '@/components/RoleTag.vue'
import type { ArchiveTabKey } from '@/utils/archiveActions'
// 档案类型判定（卡片上的「项目档案 / 维护档案」标签仍用它）
import {
  archiveTypeOf,
  PERSONAL_ARCHIVE_LABEL,
  PROJECT_ARCHIVE_LABEL,
} from '@/utils/archiveType'

const route = useRoute()
const router = useRouter()

/**
 * Phase 98 §5.1：这些材料状态**禁止**普通「撤销」（撤销配置会把材料一起取消）。
 * 与后端 `maintenance_chain_service._ITEM_CANCEL_BLOCKED_STATUSES` 同口径。
 */
const TERMINAL_ITEM_STATUSES = ['finalized', 'archived', 'completed']


/** 维护档案列表（服务端只返回本人）。 */
const rows = ref<MaintenanceAssignmentRow[]>([])
const listLoading = ref(false)

/**
 * Phase 151（2026-10-17 用户裁决）：筛选**只过滤当前已加载列表**，不塞进请求参数。
 *
 * Phase 239（2026-11-20 用户裁决）：撤掉「类型」与「状态下拉」两处筛选 ——
 * 类型由四张状态卡取代（列表行仍有「项目档案 / 维护档案」标签），
 * 状态下拉与状态卡是两套口径（`pending/draft/finalized` vs
 * `待填报/审核中/已归档`），并存必然出现「卡上 46、列表里 12」的对不上。
 */
const yearFilter = ref<number | null>(null)

/**
 * Phase 322（2026-12-04 用户口径「区分教研室档案和院系档案，不要混在一起」）：
 * 院系档案（`department_id == college_id`）与教研室档案在同一个列表里会混得看不清，
 * 这里给一个"档案类型"筛选，取值由后端按 `archive_scope` 过滤。
 */
const scopeFilter = ref<'' | 'college' | 'department'>('')

/**
 * 卡片列表：按学年分组 + 前端分页。
 *
 * Phase 343：分页器统一成 `TablePager`，每页条数读全站共享那份（默认 20，可切 20/50/100）。
 */
const { pageSize } = useTablePageSize()
const page = ref(1)
const expandedYears = ref<number[]>([])

/**
 * 一行属于哪个状态桶（Phase 239）。
 */
type StatBucket = 'todo' | 'reviewing' | 'archived' | 'cancelled'

/**
 * 状态桶判定 —— Phase 244 起抽到 `utils/maintenanceStatus.resolveArchiveStatBucket`，
 * 与教师端「我的档案」**共用同一份口径**（两处各写一套，同一份数据在两端数字就会对不上）。
 */
function statBucketOf(row: MaintenanceAssignmentRow): StatBucket {
  return resolveArchiveStatBucket({
    materialStatus: row.item_status,
    archiveStatus: row.status,
    archiveLiveStatus: row.archive_status,
  })
}

const yearOptions = computed(() => {
  const years = new Set<number>()
  for (const row of rows.value) {
    if (row.item_id === null) continue
    years.add(row.year)
  }
  return [...years].sort((a, b) => b - a)
})

/**
 * **候选行** = 只要「有材料 + 学年对」的行，**不按状态剔** ——
 * 四张卡的计数从它统计，所以「应报 = 待填报 + 审核中 + 已归档」恒成立，
 * 且数字随学年联动（换个学年，四个数字一起变）。
 */
const candidateRows = computed(() =>
  rows.value.filter((row) => {
    // 用户端不展示没有维护材料的坏配置行，也不提供「修复」入口。
    if (row.item_id === null) return false
    if (yearFilter.value !== null && row.year !== yearFilter.value) return false
    return true
  }),
)

/** 四张统计卡：应报 / 待填报 / 审核中 / 已归档。 */
interface StatCard {
  key: 'all' | 'todo' | 'reviewing' | 'archived'
  label: string
  count: number
  tone: 'plain' | 'done' | 'review' | 'todo'
}

const statCards = computed<StatCard[]>(() => {
  let todo = 0
  let reviewing = 0
  let archived = 0
  for (const row of candidateRows.value) {
    const bucket = statBucketOf(row)
    if (bucket === 'todo') todo += 1
    else if (bucket === 'reviewing') reviewing += 1
    else if (bucket === 'archived') archived += 1
  }
  return [
    { key: 'all', label: '应报', count: todo + reviewing + archived, tone: 'plain' },
    { key: 'todo', label: '待填报', count: todo, tone: 'todo' },
    { key: 'reviewing', label: '审核中', count: reviewing, tone: 'review' },
    { key: 'archived', label: '已归档', count: archived, tone: 'done' },
  ]
})

/** 当前选中的卡；`all` = 应报（含已归档）。 */
const statFilter = ref<StatCard['key']>('all')

/**
 * 最终可见行 = 候选行按选中的卡过滤 —— 纯前端，不发请求。
 *
 * Phase 335：**先排序再分页**。用户反馈列表是 T05→T01 倒序，要求「档案编号升序」。
 * 排序必须在这里做（`visibleRows`），不能放到 `yearGroups` 里 —— 后者拿的是
 * `pageRows`（已按页切片），在切片之后排序只会把**当前页**排好，跨页仍是乱的。
 *
 * 次序：学年倒序（新的在前，与分组标题一致）→ 同一年内按档案编号升序。
 * `.filter()` 已返回新数组，这里的 `.sort()` 不会改动 `candidateRows`。
 */
const visibleRows = computed(() =>
  candidateRows.value
    .filter((row) => {
      if (statFilter.value === 'all') return statBucketOf(row) !== 'cancelled'
      return statBucketOf(row) === statFilter.value
    })
    .sort((a, b) => {
      if (a.year !== b.year) return b.year - a.year
      return compareArchiveLabel(cardName(a), cardName(b))
    }),
)

/** 点卡片：切筛选并回到第一页（不刷新数据）。 */
function selectStat(key: StatCard['key']): void {
  statFilter.value = key
  page.value = 1
  // 换桶之后可见的学年组会变（比如只看「已归档」时只剩 2025 那一组）——
  // 必须**清空再重算**展开态：`syncExpandedYears` 会「保留仍在的展开项」，
  // 若沿用上一个桶的展开记录，新桶的组会整段折叠着，用户点了卡却看不到东西。
  expandedYears.value = []
  syncExpandedYears()
}

const pageRows = computed(() => slicePage(visibleRows.value, page.value, pageSize.value))

const yearGroups = computed(() => {
  const map = new Map<number, MaintenanceAssignmentRow[]>()
  for (const row of pageRows.value) {
    const list = map.get(row.year) ?? []
    list.push(row)
    map.set(row.year, list)
  }
  return [...map.entries()]
    .sort((a, b) => b[0] - a[0])
    .map(([year, items]) => ({ year, items }))
})

/** 当前学年：8 月起算新学年（与后端学年周期同口径）。 */
function currentAcademicYear(): number {
  const now = new Date()
  return now.getMonth() >= 7 ? now.getFullYear() : now.getFullYear() - 1
}

function isExpanded(year: number): boolean {
  return expandedYears.value.includes(year)
}

function toggleYear(year: number): void {
  expandedYears.value = isExpanded(year)
    ? expandedYears.value.filter((item) => item !== year)
    : [...expandedYears.value, year]
}

/** 默认展开**当前学年**；没有当前学年数据则展开第一组。 */
function syncExpandedYears(): void {
  const years = yearGroups.value.map((group) => group.year)
  if (!years.length) return
  const kept = expandedYears.value.filter((year) => years.includes(year))
  if (kept.length) {
    expandedYears.value = kept
    return
  }
  const current = currentAcademicYear()
  expandedYears.value = years.includes(current) ? [current] : [years[0]]
}

watch(yearFilter, () => {
  page.value = 1
  syncExpandedYears()
})

/** 卡片标题：项目档案取项目名；维护档案取「编号 + 表名」，无表即「上传文件」。 */
function cardName(row: MaintenanceAssignmentRow): string {
  if (isProjectRow(row)) return row.project_name ?? '未命名项目'
  if (!row.form_id) return '上传文件'
  return `${row.display_no ?? ''} ${row.form_name ?? ''}`.trim() || '维护档案'
}

/** 卡片第二行：负责人 · 截止 · 学期（学年已在分组标题里）。 */
function cardMeta(row: MaintenanceAssignmentRow): string[] {
  return [
    `负责人：${row.owner_name ?? row.user_name ?? '—'}`,
    `截止：${row.deadline ?? '按学年周期'}`,
    termWord(row.term),
  ]
}

/**
 * 卡片状态文案 / 颜色（Phase 239）。
 *
 * 为什么不直接 `maintenanceCardStateLabel(item_status, status)`：那个函数只有
 * `pending / draft / finalized / cancelled` 四态（维护档案的状态机），
 * 项目档案的 `submitted` / `archived` 会被归一成「草稿」——
 * 归档行会显示成草稿，等审核的行也显示成草稿，与顶上的状态卡自相矛盾。
 * 这里按 `statBucketOf` 的四桶取文案，桶与卡**同源**。
 */
function cardStateText(row: MaintenanceAssignmentRow): string {
  const bucket = statBucketOf(row)
  if (bucket === 'archived') return maintenanceStatusLabel('archived')
  if (bucket === 'reviewing') return maintenanceStatusLabel('reviewing')
  if (bucket === 'cancelled') return maintenanceStatusLabel('cancelled')
  return maintenanceCardStateLabel(row.item_status, row.status)
}

function cardStateTag(row: MaintenanceAssignmentRow): TagType {
  const bucket = statBucketOf(row)
  if (bucket === 'archived') return maintenanceStatusTag('archived')
  if (bucket === 'reviewing') return maintenanceStatusTag('reviewing')
  if (bucket === 'cancelled') return maintenanceStatusTag('cancelled')
  return maintenanceCardStateTag(row.item_status, row.status)
}

/** 卡片 key：合成行（无派发行）用 item 兜底，避免同键。 */
function rowKey(row: MaintenanceAssignmentRow): string {
  return String(row.assignment_id ?? `item-${row.item_id ?? 'none'}`)
}

/** Phase 87 §2.3：档案详情抽屉（与教师端**同一份** `ArchiveDetailDrawer`，不复制 UI/逻辑）。 */
const archiveDrawerVisible = ref(false)
/** Phase 118：打开抽屉时记住**哪一行** —— 抽屉里的档案级操作按它的能力位算。 */
const archiveDrawerRow = ref<MaintenanceAssignmentRow | null>(null)
const archiveDrawerId = ref<number | null>(null)
const archiveDrawerTab = ref<ArchiveTabKey>('content')

async function loadRows(): Promise<void> {
  listLoading.value = true
  try {
    // Phase 151：筛选全在前端做 → 这里拉全，不再传 status / term。
    // Phase 153 C2：按 `total` 拉完所有分页（原先固定 100 条，第 101 条起静默丢失）。
    // Phase 239：`include_archived` **只为这一页开** —— 四张状态卡里有「已归档」，
    // 不下发归档行就永远是 0（Phase 150 的排除口径在其它入口仍然生效）。
    const items = await fetchAllPages((page, pageSize) =>
      listSelfAssignments({
        page,
        page_size: pageSize,
        include_archived: true,
        archive_scope: scopeFilter.value || undefined,
      }),
    )
    rows.value = items
    page.value = clampPage(page.value, visibleRows.value.length, pageSize.value)
    syncExpandedYears()
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载维护档案失败')
  } finally {
    listLoading.value = false
    // Phase 158：数据到位后上报档案 id（父级据此判「新增」；失败时给空数组 = 不亮）
    emitDotState()
  }
}

async function onCancel(row: MaintenanceAssignmentRow): Promise<boolean> {
  if (row.assignment_id == null) return false
  const isProject = isProjectRow(row)
  const materials = row.live_material_count ?? 0
  const scope = materials > 0 ? '全部 ' + materials + ' 份材料' : '全部材料'
  const message = isProject
    ? '撤销后你不再需要维护此档案，项目档案记录与审计保留。请填写撤销原因：'
    : '撤销后该维护档案及其 ' + scope + '会直接删除，不可恢复；审计记录保留。请填写撤销原因：'
  const reason = await promptArchiveRevokeReason(
    isProject ? '撤销维护配置' : '撤销维护档案',
    message,
  )
  if (!reason) return false
  try {
    await cancelSelfAssignment(row.assignment_id, reason)
    if (archiveDrawerRow.value?.assignment_id === row.assignment_id) {
      archiveDrawerVisible.value = false
    }
    ElMessage.success(isProject ? '已撤销' : '维护档案已删除')
    await loadRows()
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
    return false
  }
}

/** Phase 178：判定下沉到 `utils/archiveType.ts`（`PROJECT` → 项目，其余一律个人）。 */
function isProjectRow(row: MaintenanceAssignmentRow): boolean {
  return archiveTypeOf(row) === 'project'
}

/**
 * 2026-10-05（需求）：**学院配置的维护档案不能被配置人自己撤销** ——
 * 只有本人（或超管）创建的配置才给「撤销」按钮。
 *
 * Phase 163：维护档案的撤销改成**整档物理删除**，所以 Phase 98 §5.1 的
 * 「已提交 / 已归档 / 已完成不能撤销」**不再适用**（那条护栏只在项目档案分支保留）。
 * 项目档案仍按老口径隐藏入（后端同样 400 拒绝）。
 *
 * 「档案里有别人的材料」不在这里判 —— 那是后端 403（`_REVOKE_OTHERS_MESSAGE`），
 * 前端拿不到可靠的计数，硬判只会多一套会漂移的口径。
 */
function canCancelRecord(row: MaintenanceAssignmentRow): boolean {
  if (row.assignment_id == null) return false
  if (isProjectRow(row) && TERMINAL_ITEM_STATUSES.includes(String(row.item_status ?? ''))) {
    return false
  }
  return row.can_cancel_assignment !== false
}

/** Phase 209：终态记录清理；能力位完全由后端按角色 / 状态计算。 */
function canDeleteRecord(row: MaintenanceAssignmentRow): boolean {
  return row.can_delete_record === true
}

async function onDeleteRecord(row: MaintenanceAssignmentRow): Promise<void> {
  if (!canDeleteRecord(row)) return
  const isProject = isProjectRow(row)
  if (isProject && row.archive_id == null) return
  if (!isProject && row.assignment_id == null) return
  const name = isProject
    ? (row.project_name ?? row.form_name ?? '该项目档案')
    : (row.form_name ?? '该维护档案')
  const message = isProject
    ? `删除项目档案“${name}”后，档案、材料、文件与配置将永久删除，无法恢复。确认删除记录？`
    : `删除“${name}”的维护配置记录？已归档档案和历史材料会保留，但这条记录不再显示。`
  try {
    await ElMessageBox.confirm(message, '删除记录', {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    if (isProject) {
      await deleteProjectRecord(Number(row.archive_id))
    } else {
      await deleteSelfAssignmentRecord(Number(row.assignment_id))
    }
    if (row.archive_id != null && archiveDrawerId.value === row.archive_id) {
      archiveDrawerVisible.value = false
    }
    ElMessage.success('记录已删除')
    await loadRows()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除记录失败')
  }
}

/**
 * Phase 92 §I.3（候选 A）：合成行（`assignment_id == null`）没有派发行 ——
 * 「撤销」按 `assignment_id` 打接口，故不渲染；
 * Phase 209 的「删除记录」只认后端 `can_delete_record`，项目终态按 `archive_id` 删除。
 */
function canOperateAssignment(row: MaintenanceAssignmentRow): boolean {
  return row.assignment_id != null
}

/**
 * Phase 87 §2.3/§2.5：「材料 / 提交记录」= 打开**唯一一份**档案详情抽屉（落「材料清单」）。
 *
 * 与教师端同构 —— 学院 / 教研不再有「填报」直连：一律「抽屉 → 材料清单 →
 * 材料行的『修改』→ 填报页」（Phase 240 起「+ 新增材料」入口已下线，材料由系统铺）。
 * 「修改配置」只在「维护档案配置」页签，本列表不再给。
 *
 * `archive_id` 为空（历史孤儿）时先调 `ensure-archive`（幂等）补建再进详情 ——
 * 修掉「进不去 → 永远补不上 archive」的死锁；该行**不置灰**。
 */
async function openArchiveDetail(
  row: MaintenanceAssignmentRow,
  tab: ArchiveTabKey = 'content',
): Promise<void> {
  let archiveId = row.archive_id
  if (!archiveId) {
    const ensured = await ensureRowArchive(row)
    if (ensured === null) return
    archiveId = ensured
  }
  archiveDrawerRow.value = row
  archiveDrawerId.value = archiveId
  archiveDrawerTab.value = tab
  archiveDrawerVisible.value = true
}

/**
 * 从填报页返回项目中心时（`/task-center?tab=my-maintenance&archive_id=...`），
 * 重新打开同一档案的详情抽屉。否则 FormFillView 虽然回到了项目中心，抽屉仍是关闭的。
 */
watch(
  () => [route.query.archive_id, rows.value] as const,
  () => {
    if (route.path !== '/task-center' || archiveDrawerVisible.value) return
    const archiveId = Number(route.query.archive_id ?? 0)
    if (!archiveId) return
    const row = rows.value.find((item) => item.archive_id === archiveId)
    if (!row) return
    const tab =
      typeof route.query.detail_tab === 'string'
        ? (route.query.detail_tab as ArchiveTabKey)
        : 'content'
    void openArchiveDetail(row, tab)
  },
)

/** 关闭详情时清掉返回参数，避免刷新 / 切页后又被这条 watcher 打开。 */
watch(archiveDrawerVisible, (visible) => {
  if (visible || route.path !== '/task-center' || !route.query.archive_id) return
  const query = { ...route.query }
  delete query.archive_id
  delete query.detail_tab
  void router.replace({ path: route.path, query })
})

/**
 * Phase 163（用户 2026-10-19 裁决）：**「作废」入口整体下线**。
 *
 * 维护档案只剩一个动作 —— 「撤销」，而它现在是**整档物理删除**
 * （配置 / 材料 / 文件 / 版本 / 审核记录 / 授权行 / 档案本体）。
 * 既然撤销已经删干净，就不存在「作废」这种「留一条空壳档案」的中间态了。
 *
 * Phase 152 曾把「作废整个档案」放在详情抽屉（档案级操作）—— 现在它没有对应物，
 * 抽屉的 `extra-actions` 也一并摘掉，不再传空数组占位。
 */

/** 孤儿项按需补建档案：成功返回 archive_id；失败 / 无维护项返回 null（已提示）。 */
async function ensureRowArchive(row: MaintenanceAssignmentRow): Promise<number | null> {
  // 坏配置行不在用户端展示；这里只处理「有材料但还没有档案」的正常自愈。
  const itemId = row.item_id
  if (itemId === null) return null
  try {
    const result = await ensureArchiveForItem(itemId)
    if (!result.archive_id) {
      ElMessage.warning('该维护档案尚未生成，请稍后刷新')
      return null
    }
    await loadRows()
    return result.archive_id
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '生成维护档案失败')
    return null
  }
}

/** 实时刷新入口（Phase 59）：项目中心收到实时事件时重拉「我维护的档案」。 */
function reload(): void {
  void loadRows()
}

/**
 * Phase 158：把列表里的档案 id 交给父级（`TaskCenterView`），由它判「有没有新档案」。
 *
 * 本面板不做红点判定 —— 「父级页签当前是不是正被查看」只有父级知道，子组件自己计时
 * 会和父级打成一团。这里只负责 `emit` 一次最新数据。
 */
const emit = defineEmits<{ (e: 'dot-state', payload: { archiveIds: number[] }): void }>()

function emitDotState(): void {
  emit('dot-state', {
    // 孤儿维护项（`archive_id === null`）还没生成档案，不参与「新增档案」判定
    archiveIds: rows.value
      .map((row) => row.archive_id)
      .filter((id): id is number => typeof id === 'number'),
  })
}

onMounted(async () => {
  // 列表在挂载时取一次（Phase 239：自配置弹窗已下线，不再预取当前学年）
  await loadRows()
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, emitDotState })

</script>

<template>
  <div class="my-maintenance">
    <div class="panel-head">
      <h3 class="panel-title">
        <span>维护档案</span>
        <el-tooltip
          content="你自己要维护的档案。维护档案只填报，到期由定时任务自动归档；项目档案仅负责人能提交。点上面的状态卡可只看对应档案。"
          placement="top"
          effect="dark"
        >
          <el-icon class="help-icon"><QuestionFilled /></el-icon>
        </el-tooltip>
      </h3>
      <div class="list-tools">
        <el-radio-group v-model="scopeFilter" size="small" class="scope-filter" @change="loadRows">
          <el-radio-button value="">全部</el-radio-button>
          <el-radio-button value="college">院系档案</el-radio-button>
          <el-radio-button value="department">教研室档案</el-radio-button>
        </el-radio-group>
        <el-select v-model="yearFilter" clearable placeholder="全部学年" class="filter-select">
          <el-option
            v-for="y in yearOptions"
            :key="y"
            :label="`${y}-${y + 1} 学年`"
            :value="y"
          />
        </el-select>
        <el-button @click="loadRows">刷新</el-button>
      </div>
    </div>

    <!-- Phase 239：状态统计卡（可点击 → 下面列表只剩这一类）。
         视觉与「当期档案」同一套 `.stat-cell`，两个页签的数字一眼对得上。 -->
    <div class="stat-bar" role="tablist" aria-label="按状态筛选">
      <button
        v-for="card in statCards"
        :key="card.key"
        type="button"
        role="tab"
        :aria-selected="statFilter === card.key"
        class="stat-cell"
        :class="[`is-${card.tone}`, { 'is-active': statFilter === card.key }]"
        @click="selectStat(card.key)"
      >
        <span class="stat-label">{{ card.label }}</span>
        <span class="stat-value">{{ card.count }}</span>
      </button>
    </div>

    <el-card shadow="never" class="tams-card">
      <div v-loading="listLoading" class="card-list">
        <section v-for="group in yearGroups" :key="group.year" class="year-group">
          <button type="button" class="year-group__title" @click="toggleYear(group.year)">
            <span class="chevron" :class="{ 'is-open': isExpanded(group.year) }">▸</span>
            <span>{{ group.year }}-{{ group.year + 1 }} 学年</span>
            <span class="year-group__count">{{ group.items.length }}</span>
          </button>
          <template v-if="isExpanded(group.year)">
            <!-- Phase 152：统一卡片行（点卡片 → 详情；配置类操作留在卡片） -->
            <ArchiveCompactRow
              v-for="row in group.items"
              :key="rowKey(row)"
              :type-label="isProjectRow(row) ? PROJECT_ARCHIVE_LABEL : PERSONAL_ARCHIVE_LABEL"
              :type-tag="isProjectRow(row) ? 'primary' : 'success'"
              :name="cardName(row)"
              :status-text="cardStateText(row)"
              :status-tag="cardStateTag(row)"
              :meta-items="cardMeta(row)"
              :clickable="row.item_id !== null"
              @open="openArchiveDetail(row)"
            >
              <template #meta>
                <!-- Phase 87 §2.1：立项人（发起人）；与「负责人」不同，取不到不显示 -->
                <span v-if="row.initiator_name" class="initiator">
                  立项人：{{ row.initiator_name }}
                  <RoleTag :role="row.initiator_role" />
                </span>
              </template>
              <template #actions>
                <template v-if="canOperateAssignment(row) || canDeleteRecord(row)">
                  <!-- 配置类操作：撤销 / 删除记录。
                       撤销只给进行中；删除记录只给后端标记的终态行。 -->
                  <el-button
                    v-if="canCancelRecord(row)"
                    link
                    size="small"
                    type="danger"
                    :disabled="row.can_cancel_assignment === false"
                    :title="
                      row.can_cancel_assignment === false
                        ? (row.cancel_blocked_reason ?? '当前状态不能撤销')
                        : undefined
                    "
                    @click.stop="onCancel(row)"
                  >
                    撤销
                  </el-button>
                  <el-button
                    v-if="canDeleteRecord(row)"
                    link
                    size="small"
                    type="danger"
                    @click.stop="onDeleteRecord(row)"
                  >
                    删除记录
                  </el-button>
                </template>
              </template>
            </ArchiveCompactRow>
          </template>
        </section>
        <p v-if="!listLoading && !visibleRows.length" class="empty-hint">
          {{ rows.length ? '该状态下暂无档案' : '暂无维护档案' }}
        </p>
      </div>

      <TablePager v-model:page="page" :total="visibleRows.length" />
    </el-card>

    <!-- Phase 87 §2.3：本面板不在 ArchivesView 下（挂 TaskCenterView），
         自带一个实例但**复用同一组件**（不复制 UI / 逻辑） -->
    <ArchiveDetailDrawer
      v-model:visible="archiveDrawerVisible"
      :archive-id="archiveDrawerId"
      :initial-tab="archiveDrawerTab"
      :allow-discard-draft="false"
      return-path="/task-center?tab=my-maintenance"
      @changed="loadRows"
    />

  </div>
</template>

<style scoped>
/* Phase 322：档案类型筛选（院系 / 教研室） */
.scope-filter {
  margin-right: 8px;
}

/* Phase 151（2026-10-17 用户裁决）：宽表 → 学年分组卡片；说明收进标题旁的 `?`。 */
.my-maintenance {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.panel-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.help-icon {
  font-size: 14px;
  color: var(--el-text-color-placeholder);
  cursor: help;
}

.list-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.filter-select {
  width: 130px;
}

/* ------------------------------------------------------------------ */
/* Phase 239：状态统计卡（应报 / 待填报 / 审核中 / 已归档，可点击）      */
/* 视觉对齐「当期档案」的 `.stat-cell`（CurrentYearArchivesPanel），     */
/* 区别只在于这里是 button + 选中态，那边是纯展示格。                   */
/* ------------------------------------------------------------------ */
.stat-bar {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.stat-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s;
}

.stat-cell:hover {
  border-color: var(--el-color-primary-light-5);
}

.stat-cell.is-active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--el-text-color-primary);
}

.stat-cell.is-active .stat-value,
.stat-cell.is-active .stat-label {
  color: var(--el-color-primary);
}

/* 与「当期档案」同口径：待填报 = 红、审核中 = 橙、已归档 = 绿（应报保持中性） */
.stat-cell.is-todo .stat-value {
  color: var(--el-color-danger);
}

.stat-cell.is-review .stat-value {
  color: var(--el-color-warning);
}

.stat-cell.is-done .stat-value {
  color: var(--el-color-success);
}

.card-list {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.year-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.year-group__title {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  margin: 0;
  padding: 0 0 6px;
  border: none;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: none;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
  text-align: left;
  cursor: pointer;
}

.chevron {
  display: inline-block;
  font-size: 11px;
  transition: transform 0.15s;
}

.chevron.is-open {
  transform: rotate(90deg);
}

.year-group__count {
  margin-left: 4px;
  font-weight: 400;
  color: var(--el-text-color-placeholder);
}

.empty-hint {
  margin: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-placeholder);
}

.muted {
  color: var(--el-text-color-secondary);
}

/* 2026-10-13：`.table-detail-link*` 三个规则随「操作列 → 行点击」重构后**零引用**，
   已删除（留着它就是下次误判成「入口还在」的源头）。 */


</style>
