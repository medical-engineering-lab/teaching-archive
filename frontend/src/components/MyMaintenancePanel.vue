<script setup lang="ts">
/**
 * 「我维护的档案」面板（Phase 53 建立 / Phase 175 改三栏配置器）——
 * 学院管理员与教研室管理员配置**自己**的维护档案，界面完全一致。
 *
 * ```text
 * 我维护的档案
 *   ├─ 列表      点卡片 → 详情抽屉；撤销 / 删除记录留在卡片（按行能力位渲染）；
 *   │            无维护材料的坏配置行不展示；用户端不提供「修复」入口
 *   └─ 配置我的维护档案（Phase 175）
 *                配置对象 = 当前登录人（只读，不显示教师选择）
 *                顶部 = 当前学年（只读）/ 学期 / 截止（留空按学期结束日）/ 说明
 *                中间 = 三栏选表器（主题 / 表 / 已选），与管理端**同一份组件**
 *                底部 = 预览并提交（至少一张表，不再有「仅附件」）
 * ```
 *
 * 与「维护档案配置」的**唯一区别**是配置对象（自己 vs 下级）与提交接口
 * （`createSelfAssignments` 一次 `form_ids` vs 逐表下发），选表逻辑不重复实现。
 *
 * 边界：
 * - 本面板**没有**任何人员选择；
 * - 所有接口走 `/maintenance/self/*`，服务端强制 `user_id = 当前登录人`；
 * - 教师端不出现本面板（由页签按角色裁剪，后端也只认 maintenance:self:* ）；
 * - 组织范围校验仍然后端说了算 —— 前端不按角色另造一套范围规则。
 *
 * Phase 178（`docs/phase178-archive-type-filter.md`）：顶部类型筛选从「没设 placeholder 的
 * `el-select`（显示『请选择』）」换成显式三段筛选 `全部 / 维护档案 / 项目档案`（`ArchiveTypeFilter`）。
 * **教研管理员与院系管理员共用这一处** —— 同一组件、同一接口，不按角色分叉。
 * 判定口径统一在 `utils/archiveType.ts`（`PROJECT` → 项目档案，其余含 `null` 一律维护档案）；
 * 计数按「学年 + 状态」候选行统计（`全部 = 个人 + 项目`），切换筛选**不发请求**。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { ElMessage, ElMessageBox } from 'element-plus'
import { QuestionFilled } from '@element-plus/icons-vue'
import {
  cancelSelfAssignment,
  createSelfAssignments,
  deleteProjectRecord,
  deleteSelfAssignmentRecord,
  listSelfAssignments,
  ensureArchiveForItem,
  type CreateAssignmentsBlocked,
  type MaintenanceAssignmentRow,
  type MaintenanceConfigOption,
} from '@/api/maintenance'
import { blockedCountNotice, describeBlocked } from '@/utils/maintenanceBlocked'
import {
  maintenanceCardState,
  maintenanceCardStateLabel,
  maintenanceCardStateTag,
  termLabel,
  termWord,
} from '@/utils/maintenanceStatus'
import { useCurrentAcademicYear } from '@/composables/useCurrentAcademicYear'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import { fetchAllPages } from '@/utils/fetchAllPages'
import AppFormDialog from '@/components/AppFormDialog.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'
import MaintenanceFormPicker from '@/components/MaintenanceFormPicker.vue'
import RoleTag from '@/components/RoleTag.vue'
import type { ArchiveTabKey } from '@/utils/archiveActions'
// Phase 178：档案类型判定 / 计数 / 过滤的**唯一真源**（与教师端「我的档案」共用）
import {
  archiveTypeOf,
  countArchiveTypes,
  filterByArchiveType,
  PERSONAL_ARCHIVE_LABEL,
  PROJECT_ARCHIVE_LABEL,
  type ArchiveTypeValue,
} from '@/utils/archiveType'
import ArchiveTypeFilter from '@/components/ArchiveTypeFilter.vue'

const authStore = useAuthStore()
const route = useRoute()
const router = useRouter()

/**
 * Phase 98 §5.1：这些材料状态**禁止**普通「撤销」（撤销配置会把材料一起取消）。
 * 与后端 `maintenance_chain_service._ITEM_CANCEL_BLOCKED_STATUSES` 同口径。
 */
const TERMINAL_ITEM_STATUSES = ['finalized', 'archived', 'completed']

/** 配置我的维护档案（Phase 175：三栏选表器 + 预览）。 */
const createVisible = ref(false)
const previewVisible = ref(false)
const submitResultVisible = ref(false)
const submitting = ref(false)
/** 已选表（由选表器 `change` 回传解析结果；`selectedFormIds` 仍是唯一的勾选真源）。 */
const selectedFormIds = ref<number[]>([])
const selectedForms = ref<MaintenanceConfigOption[]>([])
const UNCLASSIFIED = '__unclassified__'

/**
 * 配置对象固定为当前登录人 —— 学院管理员与教研室管理员走同一条路径。
 * 后端仍按登录人的组织范围校验，前端不另造规则。
 */
const OWNER_ID = computed<number | null>(() => authStore.profile.id)
const ownerLabel = computed(() => authStore.displayName)

/** 只配当前学年（`listAcademicYears()` 里 `is_current && status === 1`）。 */
const { text: academicYearText, startYear, load: loadAcademicYears } = useCurrentAcademicYear()

/**
 * 顶部业务参数。`year` 不在表单里 —— 它就是「当前学年」，改了才是错的；
 * 截止留空由后端按所选学年 / 学期结束日补默认。
 */
const createForm = ref({
  term: 0,
  deadline: '' as string | null,
  remark: '',
})

/** 提交结果：单次请求只回计数，逐条原因靠 `blocked_details`。 */
interface SubmitSummary {
  created: number
  skipped: number
  repaired: number
  blocked: Array<{ label: string; reason: string }>
  failed: Array<{ label: string; message: string }>
}
const submitResult = ref<SubmitSummary | null>(null)

const TERM_OPTIONS = [
  { value: 0, label: '全学年' },
  { value: 1, label: '第一学期' },
  { value: 2, label: '第二学期' },
]

/** 我维护的档案列表（服务端只返回本人）。 */
const rows = ref<MaintenanceAssignmentRow[]>([])
const listLoading = ref(false)

/**
 * Phase 151（2026-10-17 用户裁决）：顶部筛选**只过滤当前已加载列表** ——
 * 学年 / 类型 / 状态三个下拉，不再把它们塞进请求参数（后端接口零改动）。
 *
 * Phase 178：类型那个下拉换成**显式三段筛选**（`ArchiveTypeFilter`）—— 原先的
 * `el-select` 没设 placeholder，空值显示「请选择」，用户第一眼不知道这里能筛什么。
 * 值域同时从 `'' | 'MAINTENANCE' | 'PROJECT'` 收敛成 `'all' | 'personal' | 'project'`：
 * 严格比 `'MAINTENANCE'` 会把 `archive_type` 为 `null` 的老数据漏掉（「全部 10 条、
 * 个人 7 条」对不上）。
 */
const yearFilter = ref<number | null>(null)
const typeFilter = ref<ArchiveTypeValue>('all')
const stateFilter = ref<string>('')

const STATE_FILTERS = [
  { value: '', label: '全部状态' },
  { value: 'pending', label: '待维护' },
  { value: 'draft', label: '草稿' },
  { value: 'finalized', label: '已提交' },
]

/** 卡片列表：按学年分组 + 前端分页。 */
const PAGE_SIZE = 10
const page = ref(1)
const expandedYears = ref<number[]>([])

/** 已归档档案不在这两个页面出现（2026-10-17 用户裁决；后端已不下发，这里是兜底）。 */
function isArchivedRow(row: MaintenanceAssignmentRow): boolean {
  const raw = String(row.item_status ?? '')
  return raw === 'archived' || row.status === 'archived'
}

const yearOptions = computed(() => {
  const years = new Set<number>()
  for (const row of rows.value) if (!isArchivedRow(row)) years.add(row.year)
  return [...years].sort((a, b) => b - a)
})

/**
 * Phase 178：**候选行** = 「学年 ∩ 状态」筛完、**还没按类型筛**的行。
 *
 * 三段筛选上的计数从它统计 —— `全部 = 个人 + 项目` 恒成立，且数字随学年 / 状态联动
 * （换个学年，三个数字一起变），不会出现「全部 10、个人 7、项目 0」这种缺口。
 */
const candidateRows = computed(() =>
  rows.value.filter((row) => {
    // 用户端不展示没有维护材料的坏配置行，也不提供「修复」入口。
    if (row.item_id === null) return false
    if (isArchivedRow(row)) return false
    if (yearFilter.value !== null && row.year !== yearFilter.value) return false
    if (stateFilter.value && maintenanceCardState(row.item_status, row.status) !== stateFilter.value) {
      return false
    }
    return true
  }),
)

const typeCounts = computed(() => countArchiveTypes(candidateRows.value))

/** 最终可见行 = 候选行再按类型过滤（学年 ∩ 状态 ∩ 类型）—— 纯前端，不发请求。 */
const visibleRows = computed(() => filterByArchiveType(typeFilter.value, candidateRows.value))

const pageRows = computed(() =>
  visibleRows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE),
)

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

watch([yearFilter, typeFilter, stateFilter], () => {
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


/** 一张表属于哪个主题（后端未归类时 `theme_code` 为 null）。 */
function themeKeyOf(option: MaintenanceConfigOption): string {
  return option.theme_code || UNCLASSIFIED
}

/** 分组标题：`S1 教学建设` / `未归类`（主题名来自已选表自身，不用再查一遍表的全集）。 */
function themeLabelOf(code: string, sample?: MaintenanceConfigOption): string {
  const name = sample?.theme_name ?? ''
  if (code === UNCLASSIFIED) return name ? `未归类 ${name}` : '未归类'
  return name ? `${code} ${name}` : code
}

function formLabel(option: Pick<MaintenanceConfigOption, 'display_no' | 'form_name'>): string {
  return `${option.display_no ?? ''} ${option.form_name ?? ''}`.trim()
}

/** 选择器回传的解析结果 —— 预览分组与提交标签都用它，不再自己按 id 反查。 */
function onPickerChange(payload: { ids: number[]; forms: MaintenanceConfigOption[] }): void {
  selectedFormIds.value = payload.ids
  selectedForms.value = payload.forms
}

/** 预览 / 结果里按 `form_id` 找回表名（`blocked_details` 只给 id）。 */
function labelOfFormId(formId: number | null | undefined): string {
  if (formId == null) return '（未指定表格）'
  const hit = selectedForms.value.find((form) => form.form_id === formId)
  return hit ? formLabel(hit) : `#${formId}`
}

/** 预览：按主题分组的已选清单。 */
const previewGroups = computed(() => {
  const groups = new Map<string, MaintenanceConfigOption[]>()
  for (const form of selectedForms.value) {
    const key = themeKeyOf(form)
    const list = groups.get(key) ?? []
    list.push(form)
    groups.set(key, list)
  }
  return [...groups.entries()].map(([code, items]) => ({
    code,
    label: themeLabelOf(code, items[0]),
    items,
  }))
})

async function loadRows(): Promise<void> {
  listLoading.value = true
  try {
    // Phase 151：筛选全在前端做 → 这里拉全，不再传 status / term。
    // Phase 153 C2：按 `total` 拉完所有分页（原先固定 100 条，第 101 条起静默丢失）。
    const items = await fetchAllPages((page, pageSize) =>
      listSelfAssignments({ page, page_size: pageSize }),
    )
    rows.value = items
    const maxPage = Math.max(1, Math.ceil(visibleRows.value.length / PAGE_SIZE))
    if (page.value > maxPage) page.value = maxPage
    syncExpandedYears()
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载我的维护档案失败')
  } finally {
    listLoading.value = false
    // Phase 158：数据到位后上报档案 id（父级据此判「新增」；失败时给空数组 = 不亮）
    emitDotState()
  }
}

/**
 * 打开「配置我的维护档案」：每次进来都从空白开始（不继承上次勾选）。
 *
 * 先把当前学年拿到再开弹窗 —— 选表器用它拉状态快照，用自然年问一次是白跑。
 * 配置对象固定为当前登录人，这里**没有**教师选择参数。
 */
async function openCreate(): Promise<void> {
  if (!OWNER_ID.value) {
    ElMessage.warning('登录信息缺失，请重新登录后再试')
    return
  }
  await loadAcademicYears()
  selectedFormIds.value = []
  selectedForms.value = []
  createForm.value = { term: 0, deadline: '', remark: '' }
  createVisible.value = true
}

/** 提交前预览：一张表都没选就只说一句，不打开空弹窗。 */
function openPreview(): void {
  if (!selectedForms.value.length) {
    ElMessage.warning('请至少选择一张表')
    return
  }
  previewVisible.value = true
}

/**
 * 提交（Phase 175：一次 `form_ids`）。
 *
 * 与配置页的逐表提交不同：自维护没有「逐表下发」的语义，后端一次判重、
 * 一次落库，结果只有「建了几张 / 跳过几张 / 被旧档案挡住几条」。
 * 因此这里**不循环**，把 `blocked_details` 逐条翻成人话即可。
 */
async function submitCreate(): Promise<void> {
  const forms = [...selectedForms.value]
  if (!forms.length) {
    ElMessage.warning('请至少选择一张表')
    return
  }
  previewVisible.value = false
  submitting.value = true
  const summary: SubmitSummary = { created: 0, skipped: 0, repaired: 0, blocked: [], failed: [] }
  try {
    const result = await createSelfAssignments({
      year: startYear.value,
      term: createForm.value.term,
      form_ids: forms.map((form) => form.form_id),
      deadline: createForm.value.deadline || null,
      required: true,
      remark: createForm.value.remark || null,
    })
    summary.created = result?.created ?? 0
    summary.skipped = result?.skipped ?? 0
    summary.repaired = result?.repaired ?? 0
    const details: CreateAssignmentsBlocked[] = result?.blocked_details ?? []
    for (const detail of details) {
      // 与配置页共用同一份文案（Phase 165G），不在这里另拼一套
      summary.blocked.push({ label: labelOfFormId(detail.form_id), reason: describeBlocked(detail) })
    }
    // 只回了计数没回明细时也要说话（否则用户看到「0 张」却不知道为什么）
    const blockedTotal = result?.blocked ?? 0
    if (blockedTotal > details.length) {
      summary.blocked.push({
        label: `${blockedTotal - details.length} 张表`,
        reason: blockedCountNotice(blockedTotal - details.length, '未创建'),
      })
    }
  } catch (err) {
    // 整批请求失败：一条都没建成，如实按「全部失败」报
    const message = err instanceof Error ? err.message : '提交失败'
    for (const form of forms) summary.failed.push({ label: formLabel(form), message })
  } finally {
    submitting.value = false
  }
  // 这里 await：结果弹窗打开、列表刷新、提示都做完才算提交结束（调用方可直接 await）
  await finishSubmit(summary)
}

/** 收尾：关配置器、清勾选、刷新列表（`loadRows` 内部会重算红点）、弹结果。 */
async function finishSubmit(summary: SubmitSummary): Promise<void> {
  submitResult.value = summary
  submitResultVisible.value = true
  createVisible.value = false
  selectedFormIds.value = []
  selectedForms.value = []
  createForm.value = { term: 0, deadline: '', remark: '' }
  await loadRows()
  if (!summary.blocked.length && !summary.failed.length) {
    if (summary.created > 0) ElMessage.success(`已新增 ${summary.created} 张表的维护档案`)
    else if (summary.repaired > 0) ElMessage.success(`已补齐 ${summary.repaired} 张表的缺失材料`)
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
 * + 新增材料 → 修改 → 填报页」。「修改配置」只在「维护档案配置」页签，本列表不再给。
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
  // 当前学年与列表都在挂载时取一次：弹窗里只读展示，不等到点开才闪一下
  await loadAcademicYears()
  await loadRows()
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, emitDotState })

</script>

<template>
  <div class="my-maintenance">
    <div class="panel-head">
      <h3 class="panel-title">
        <span>我维护的档案</span>
        <el-tooltip
          content="这里只配置你自己的维护档案（不配下级）。维护档案只填报，到期由定时任务自动归档；项目档案仅负责人能提交。"
          placement="top"
          effect="dark"
        >
          <el-icon class="help-icon"><QuestionFilled /></el-icon>
        </el-tooltip>
      </h3>
      <div class="list-tools">
        <!-- Phase 178：类型从「请选择」下拉升级为显式三段筛选（计数按学年 + 状态联动） -->
        <ArchiveTypeFilter v-model="typeFilter" :counts="typeCounts" />
        <el-select v-model="yearFilter" clearable placeholder="全部学年" class="filter-select">
          <el-option
            v-for="y in yearOptions"
            :key="y"
            :label="`${y}-${y + 1} 学年`"
            :value="y"
          />
        </el-select>
        <el-select v-model="stateFilter" class="filter-select">
          <el-option v-for="s in STATE_FILTERS" :key="s.value" :label="s.label" :value="s.value" />
        </el-select>
        <el-button @click="loadRows">刷新</el-button>
        <el-button type="primary" @click="openCreate">配置我的维护档案</el-button>
      </div>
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
              :status-text="maintenanceCardStateLabel(row.item_status, row.status)"
              :status-tag="maintenanceCardStateTag(row.item_status, row.status)"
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
          {{ rows.length ? '没有符合筛选条件的档案' : '暂无我维护的档案' }}
        </p>
      </div>

      <div v-if="visibleRows.length > PAGE_SIZE" class="pager">
        <el-pagination
          v-model:current-page="page"
          layout="prev, pager, next"
          :page-size="PAGE_SIZE"
          :total="visibleRows.length"
          background
        />
      </div>
    </el-card>

    <!-- ---------------------------------------------- 配置我的维护档案（Phase 175）
         与「维护档案配置」同一套三栏选表器；区别只在配置对象（自己）与提交接口。 -->
    <AppFormDialog
      v-model="createVisible"
      title="配置我的维护档案"
      width="1040px"
      :close-on-click-modal="false"
    >
      <div class="cfg-head">
        <div class="cfg-head__row">
          <span class="cfg-owner">
            配置对象：<b>{{ ownerLabel }}</b>
            <span class="muted">（当前登录人，只能给自己配置）</span>
          </span>
          <span class="cfg-academic-year">当前学年：<b>{{ academicYearText }}</b></span>
          <el-radio-group v-model="createForm.term" size="small">
            <el-radio v-for="t in TERM_OPTIONS" :key="t.value" :value="t.value">
              {{ t.label }}
            </el-radio>
          </el-radio-group>
        </div>
        <div class="cfg-head__row">
          <div class="cfg-deadline">
            <el-date-picker
              v-model="createForm.deadline"
              type="date"
              value-format="YYYY-MM-DD"
              class="cfg-deadline__input"
              placeholder="留空则按学年或学期结束日自动设置"
            />
            <p class="cfg-deadline__hint">
              全学年取学年结束日；第一学期取第一学期结束日；第二学期取第二学期结束日。
            </p>
          </div>
          <el-input
            v-model="createForm.remark"
            class="cfg-remark"
            maxlength="500"
            placeholder="说明（可空）"
          />
        </div>
      </div>

      <!-- 三栏选表器：主题 / 表状态 / 已选清单（管理端同款） -->
      <MaintenanceFormPicker
        v-if="createVisible && OWNER_ID"
        v-model="selectedFormIds"
        :teacher-id="OWNER_ID"
        :year="startYear"
        :term="createForm.term"
        :target-department-id="null"
        @change="onPickerChange"
      />

      <template #footer>
        <div class="cfg-footer">
          <span class="muted">至少选择一张表才能提交</span>
          <div class="cfg-footer__right">
            <el-button @click="createVisible = false">取消</el-button>
            <el-button
              type="primary"
              :disabled="!selectedForms.length"
              @click="openPreview"
            >
              预览并提交（{{ selectedForms.length }}）
            </el-button>
          </div>
        </div>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 提交前预览 -->
    <AppFormDialog v-model="previewVisible" title="提交前预览" width="620px">
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="配置对象">{{ ownerLabel }}</el-descriptions-item>
        <el-descriptions-item label="学年 / 学期">
          {{ termLabel(startYear, createForm.term) }}
        </el-descriptions-item>
        <el-descriptions-item label="截止日期">
          {{ createForm.deadline || '按所选学年/学期结束日自动设置' }}
        </el-descriptions-item>
        <el-descriptions-item label="共选择">{{ selectedForms.length }} 张</el-descriptions-item>
        <el-descriptions-item label="说明" :span="2">
          {{ createForm.remark || '—' }}
        </el-descriptions-item>
      </el-descriptions>

      <div v-for="group in previewGroups" :key="group.code" class="cfg-preview-group">
        <h4 class="cfg-preview-title">{{ group.label }}（{{ group.items.length }}）</h4>
        <div class="cfg-preview-items">
          <span v-for="form in group.items" :key="form.form_id" class="cfg-preview-item">
            {{ formLabel(form) }}
          </span>
        </div>
      </div>

      <p class="hint">
        提交时后端会统一判重：已被占用的表会被跳过并给出原因，不影响其余表。
      </p>
      <template #footer>
        <el-button @click="previewVisible = false">返回修改</el-button>
        <el-button type="primary" :loading="submitting" @click="submitCreate">
          确认提交 {{ selectedForms.length }} 张
        </el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 提交结果 -->
    <AppFormDialog v-model="submitResultVisible" title="提交结果" width="560px">
      <template v-if="submitResult">
        <el-descriptions :column="4" border size="small">
          <el-descriptions-item label="已新增">{{ submitResult.created }}</el-descriptions-item>
          <el-descriptions-item label="已存在跳过">{{ submitResult.skipped }}</el-descriptions-item>
          <el-descriptions-item label="旧档案挡住">{{ submitResult.blocked.length }}</el-descriptions-item>
          <el-descriptions-item label="失败">{{ submitResult.failed.length }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="submitResult.repaired" class="cfg-result-block">
          <p>其中 {{ submitResult.repaired }} 张补齐了缺失材料。</p>
        </div>
        <div v-if="submitResult.blocked.length" class="cfg-result-block">
          <h4>未创建（旧档案挡路）</h4>
          <p v-for="(item, index) in submitResult.blocked" :key="`b${index}`">
            <b>{{ item.label }}</b>：{{ item.reason }}
          </p>
        </div>
        <div v-if="submitResult.failed.length" class="cfg-result-block cfg-result-block--error">
          <h4>提交失败</h4>
          <p v-for="(item, index) in submitResult.failed" :key="`f${index}`">
            <b>{{ item.label }}</b>：{{ item.message }}
          </p>
        </div>
        <p v-if="submitResult.skipped && !submitResult.blocked.length" class="hint">
          跳过的是你已有同类维护记录的表；如需重建请先撤销旧档案。
        </p>
        <p v-if="!submitResult.blocked.length && !submitResult.failed.length" class="hint">
          列表已刷新。
        </p>
      </template>
      <template #footer>
        <el-button type="primary" @click="submitResultVisible = false">知道了</el-button>
      </template>
    </AppFormDialog>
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

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

/* ------------------------------------------------------------------ */
/* Phase 175：配置我的维护档案（三栏选表器的外壳部分）                  */
/* 三栏本身的样式在 MaintenanceFormPicker.vue；这里只管顶部参数 /       */
/* footer / 预览 / 结果 —— 与管理端保持一致，避免两个弹窗长得不一样。  */
/* ------------------------------------------------------------------ */
.cfg-head {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.cfg-head__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.cfg-owner,
.cfg-academic-year {
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.cfg-deadline {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.cfg-deadline__input {
  width: 180px;
}

.cfg-deadline__hint {
  margin: 0;
  max-width: 320px;
  font-size: 12px;
  line-height: 1.4;
  color: var(--el-text-color-secondary);
}

.cfg-remark {
  flex: 1;
  min-width: 220px;
}

.cfg-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.cfg-footer__right {
  display: flex;
  gap: 8px;
}

.cfg-preview-group {
  margin-top: 14px;
}

.cfg-preview-title {
  margin: 0 0 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.cfg-preview-items {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.cfg-preview-item {
  padding: 3px 8px;
  border-radius: 4px;
  background: var(--el-fill-color-light);
  font-size: 12px;
  color: var(--el-text-color-regular);
}

.cfg-result-block {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--el-color-warning-light-9);
  font-size: 13px;
}

.cfg-result-block h4 {
  margin: 0 0 6px;
  font-size: 13px;
}

.cfg-result-block p {
  margin: 4px 0;
  color: var(--el-text-color-regular);
}

.cfg-result-block--error {
  background: var(--el-color-danger-light-9);
}

.muted {
  color: var(--el-text-color-secondary);
}

/* 2026-10-13：`.table-detail-link*` 三个规则随「操作列 → 行点击」重构后**零引用**，
   已删除（留着它就是下次误判成「入口还在」的源头）。 */


</style>
