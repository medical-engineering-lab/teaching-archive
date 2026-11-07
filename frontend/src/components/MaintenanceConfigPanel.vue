<script setup lang="ts">
/**
 * 「维护档案配置」面板（Phase 43 建立 / Phase 49 重做 / Phase 171 批量配置器）。
 *
 * ```text
 * [配置教师]        学院：本院教研室管理员；教研室：本室教师。平铺单选圆点，一次配一位。
 * [目前维护中的档案] 只展示**维护档案**（Phase 171：后端 maintenance_only 过滤，项目档案
 *                   走项目页签）；学年分组卡片，操作：查看 / 撤销 / 改派 / 催办 / 修改配置。
 * [新增配置]        三栏批量配置器（Phase 171）：
 *                   左 = 主题导航（可选 / 总数，含已选）
 *                   中 = 当前主题的表（复选框 + 四态徽标 + 不可选原因）
 *                   右 = 已选清单（跨主题保留，可单条移除 / 清空）
 *                   顶部 = 当前学年（只读）/ 学期 / 截止 / 说明 / 全局搜索
 *                   底部 = 预览 → 逐表提交（单表失败不中断）
 * ```
 *
 * 边界（后端强制，不靠前端）：学院只配本院、教研室只配本室；状态快照与提交时的判重
 * 都来自 `maintenance_dedupe` 同一份判据；截止日期留空由后端按学年周期兜底。
 *
 * Phase 172（配置器语义收口）：后端六态**继续保留**，只是不再透给用户 —— 见
 * `CONFIG_STATUS_LABELS`。界面上用户只需要知道「现在能不能配」，四态：
 * 可配置 / 维护中 / 待归档 / 不可配置。配置器只配**当前学年**（历史学年不再可选），
 * 「仅附件档案」入口已下线（后端 `form_id = null` 兼容路径不动）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  cancelAssignment,
  createMaintenanceAssignments,
  getAssignmentDetail,
  listAssignments,
  remindAssignment,
  reassignAssignment,
  updateAssignmentConfig,
  type MaintenanceAssignmentDetail,
  type MaintenanceAssignmentRow,
  type MaintenanceConfigOption,
} from '@/api/maintenance'
import { fetchUsersPage, listRooms, type UserRow } from '@/api/organization'
import { blockedCountNotice, describeBlocked } from '@/utils/maintenanceBlocked'
import { useAuthStore } from '@/stores/auth'
import { useCurrentAcademicYear } from '@/composables/useCurrentAcademicYear'
import {
  maintenanceCardStateLabel,
  maintenanceCardStateTag,
  maintenanceStatusLabel,
  maintenanceStatusTag,
  termLabel,
  termWord,
} from '@/utils/maintenanceStatus'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import { fetchAllPages } from '@/utils/fetchAllPages'
import AppFormDialog from '@/components/AppFormDialog.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import MaintenanceFormPicker from '@/components/MaintenanceFormPicker.vue'

/**
 * Phase 92 §I.3（候选 A）：`MaintenanceAssignmentRow.assignment_id` 已改**可空** ——
 * 「我维护的档案」面板会出现**合成行**（我是成员的项目档案下、未派发的材料，没有派发行）。
 * 本页（维护档案配置）的行**一律来自 `maintenance_assignment`**（后端 `list_assignments`
 * 只在 `force_user_id` 通道才产合成行），故必有派发行 → 在本页**一次性收窄**为该类型。
 */
type ConfiguredAssignmentRow = MaintenanceAssignmentRow & { assignment_id: number }

const authStore = useAuthStore()

const isCollege = computed(() => authStore.roles.includes('COLLEGE_ADMIN'))
const collegeId = computed<number | null>(() => authStore.profile.collegeId ?? null)
const departmentId = computed<number | null>(() => authStore.profile.departmentId ?? null)
const canConfig = computed(
  () => authStore.hasPermission('maintenance:configure') || authStore.hasPermission('maintenance:override'),
)

/** 学院端：先选本院教研室；教研室端固定本室。 */
const rooms = ref<{ id: number; name: string }[]>([])
const selectedRoomId = ref<number | null>(null)

/** 「配置教师」候选与已选（Phase 52：单选圆点，一次配一位教师）。 */
const teacherOptions = ref<UserRow[]>([])
const ALL_USERS = 0
const pickedUserId = ref<number | null>(ALL_USERS)
const teacherLoading = ref(false)
/** Phase 53：学院端「全部」= 本院教研室管理员（后端同样强制该角色，不靠前端）。 */
const COLLEGE_TARGET_ROLE = 'DEPARTMENT_ADMIN'

/**
 * 新增维护档案（Phase 171 三栏批量配置器 / **Phase 175 抽成共用选择器**）。
 *
 * 三栏选表器 `MaintenanceFormPicker` 自己拉状态快照、自己维护勾选 / 搜索 / 全选；
 * 本组件只负责「配置对象（教师）× 学年 / 学期 / 截止 / 说明」这些业务参数，以及
 * 逐表提交（管理端仍逐表 POST：某张表被挡住不能影响其余表）。
 */
const createVisible = ref(false)
const submitting = ref(false)
const previewVisible = ref(false)
const submitResultVisible = ref(false)
/** v-model 给选择器；`selectedForms` 是解析后的明细（预览分组 + 提交标签用）。 */
const selectedFormIds = ref<number[]>([])
const selectedForms = ref<MaintenanceConfigOption[]>([])

/** 逐表提交的汇总：单表失败不影响其余表，全部结果在这里交代。 */
interface SubmitSummary {
  created: number
  skipped: number
  blocked: Array<{ label: string; reason: string }>
  failed: Array<{ label: string; message: string }>
}
const submitResult = ref<SubmitSummary | null>(null)

/**
 * Phase 172：配置器**只配当前学年**。学年的判据 / 只读文案 / 自然年兜底全在
 * `useCurrentAcademicYear`（Phase 175 抽出，与「我维护的档案」共用同一份）。
 */
const createForm = ref({
  term: 0,
  deadline: '' as string | null,
  remark: '',
})

const {
  loaded: academicYearsLoaded,
  text: academicYearText,
  startYear,
  load: loadAcademicYears,
} = useCurrentAcademicYear()

const UNCLASSIFIED = '__unclassified__'

const TERM_OPTIONS = [
  { value: 0, label: '全学年' },
  { value: 1, label: '第一学期' },
  { value: 2, label: '第二学期' },
]

/** 目前维护中的档案。 */
const rows = ref<ConfiguredAssignmentRow[]>([])
const listLoading = ref(false)
/**
 * 撤销是物理删除、不留记录；配置页只展示「生效中」，不再提供已撤销筛选。
 */

/**
 * 卡片列表：按学年分组 + 前端分页（Phase 153 C2：数据源按 total 拉全，
 * 不再固定 50 条 —— 分页器与卡片结构不变）。
 */
const PAGE_SIZE = 10
const page = ref(1)
const pageRows = computed(() =>
  rows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE),
)
const yearGroups = computed(() => {
  const map = new Map<number, ConfiguredAssignmentRow[]>()
  for (const row of pageRows.value) {
    const list = map.get(row.year) ?? []
    list.push(row)
    map.set(row.year, list)
  }
  return [...map.entries()]
    .sort((a, b) => b[0] - a[0])
    .map(([year, items]) => ({ year, items }))
})

/** 当前所选人员（卡片区标题用，与上方单选同步）。 */
const currentSelectionLabel = computed(() => {
  if (pickedUserId.value === ALL_USERS) {
    return isCollege.value ? '本院教研室管理员（全部）' : '本教研室教师（全部）'
  }
  const picked = pickedUserId.value
  return picked ? userLabel(picked) : '未选择'
})

/** 卡片标题：项目档案取项目名；维护档案取「编号 + 表名」，无表即不可点提示「上传文件」。 */
function rowTitle(row: ConfiguredAssignmentRow): string {
  if (isProjectRow(row)) return row.project_name ?? '未命名项目'
  if (!row.form_id) return '上传文件'
  return `${row.display_no ?? ''} ${row.form_name ?? ''}`.trim() || '维护档案'
}

/** 卡片第二行：负责人 · 截止 · 学期（学年已在分组标题里）。 */
function cardMeta(row: ConfiguredAssignmentRow): string[] {
  return [
    `负责人：${row.user_name ?? `#${row.user_id}`}`,
    `截止：${row.deadline ?? '按学年周期'}`,
    termWord(row.term),
  ]
}

function resetPage(): void {
  page.value = 1
}

/** 查看 / 改派 / 修改配置 弹窗。 */
const detailVisible = ref(false)
const detailLoading = ref(false)
const detail = ref<MaintenanceAssignmentDetail | null>(null)
const reassignVisible = ref(false)
const reassignTarget = ref<ConfiguredAssignmentRow | null>(null)
const reassignMode = ref<'reset' | 'keep_progress'>('reset')
const reassignUserId = ref<number | null>(null)
const reassignReason = ref('')
const configEditVisible = ref(false)
const configEditTarget = ref<ConfiguredAssignmentRow | null>(null)
const configEditForm = ref({ deadline: '' as string | null, remark: '' })


/** 行是否来自项目档案（与「我维护的档案」同口径）。 */
function isProjectRow(row: ConfiguredAssignmentRow): boolean {
  return row.archive_type === 'PROJECT'
}

/* ------------------------------------------------------------------ */
/* Phase 175：三栏选表器已抽到 MaintenanceFormPicker.vue                */
/*                                                                    */
/* 本组件只留「预览分组」需要的那点主题知识（拿已选表的 theme_name 拼标签）*/
/* —— 状态映射 / 搜索 / 全选 / 跨主题保留全在选择器里，两处共用一份。    */
/* ------------------------------------------------------------------ */

/** 一张表属于哪个主题（后端未归类时 `theme_code` 为 null）。 */
function themeKeyOf(option: MaintenanceConfigOption): string {
  return option.theme_code || UNCLASSIFIED
}

/** 预览分组标题：`S1 教学建设` / `未归类`（表名来自已选表自身，不用再查快照）。 */
function themeLabelOf(code: string, sample?: MaintenanceConfigOption): string {
  const name = sample?.theme_name ?? ''
  if (code === UNCLASSIFIED) return name ? `未归类 ${name}` : '未归类'
  return name ? `${code} ${name}` : code
}

/** 选择器回传的解析结果 —— 预览分组与提交标签都用它，不再自己解析 id。 */
function onPickerChange(payload: { ids: number[]; forms: MaintenanceConfigOption[] }): void {
  selectedFormIds.value = payload.ids
  selectedForms.value = payload.forms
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

function userLabel(id: number): string {
  const hit = teacherOptions.value.find((u) => u.id === id)
  return hit ? hit.real_name || hit.username : `#${id}`
}

async function loadRooms(): Promise<void> {
  if (!isCollege.value || !collegeId.value) return
  try {
    rooms.value = (await listRooms(collegeId.value)).map((r) => ({ id: r.id, name: r.name }))
  } catch {
    rooms.value = []
  }
}

async function loadTeachers(): Promise<void> {
  teacherLoading.value = true
  try {
    // Phase 53：学院端候选 = **本院教研室管理员**（直接显示，教研室下拉只是可选过滤）；
    // 教研室端候选 = 本室教师。
    // Phase 153 C1：改为**服务端按角色直查 + 拉全所有分页** —— 原先「先拉 100 人再前端过滤」
    // 会让第 100 名之后的候选凭空消失（学院管理员不止 100 人时就会漏）。
    const roleCode = isCollege.value ? 'DEPARTMENT_ADMIN' : 'TEACHER'
    const users = await fetchAllPages<UserRow>((page, pageSize) =>
      fetchUsersPage({
        college_id: isCollege.value ? collegeId.value ?? undefined : undefined,
        department_id: isCollege.value
          ? selectedRoomId.value ?? undefined
          : departmentId.value ?? undefined,
        role_code: roleCode,
        page,
        page_size: pageSize,
      }),
    )
    teacherOptions.value = users
    if (pickedUserId.value !== ALL_USERS) pickedUserId.value = ALL_USERS
  } catch {
    teacherOptions.value = []
  } finally {
    teacherLoading.value = false
  }
}

function onRoomChange(): void {
  pickedUserId.value = ALL_USERS
  void loadTeachers().then(() => loadRows())
}

async function loadRows(): Promise<void> {
  listLoading.value = true
  try {
    // Phase 53：「全部」不能等于不传参 —— 学院端要显式按 DEPARTMENT_ADMIN 角色过滤，
    // 否则会看到本院普通教师的档案；教研室端只按本室范围（后端已强制）。
    // Phase 153 C2：按 `total` 拉全所有分页（原先固定 page_size=50，第 51 条起静默丢失）。
    const items = await fetchAllPages((page, pageSize) =>
      listAssignments({
        status: 'active',
        user_id: pickedUserId.value && pickedUserId.value > 0 ? pickedUserId.value : undefined,
        role_code: !pickedUserId.value && isCollege.value ? COLLEGE_TARGET_ROLE : undefined,
        // Phase 171：本面板只管维护档案（项目档案在项目页签）
        maintenance_only: true,
        page,
        page_size: pageSize,
      }),
    )
    // 配置页行必有派发行 → 收窄（见 `ConfiguredAssignmentRow`）
    rows.value = items as ConfiguredAssignmentRow[]
    // 分页越界纠正（切筛选 / 刷新后条数变少）
    const maxPage = Math.max(1, Math.ceil(rows.value.length / PAGE_SIZE))
    if (page.value > maxPage) page.value = maxPage
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载维护档案失败')
  } finally {
    listLoading.value = false
    // Phase 158：数据到位后上报（父级据此判「有没有新配置」）
    emitDotState()
  }
}

/**
 * 打开批量配置器：已选清空（换教师 / 重新进入不继承旧勾选）。
 *
 * 状态快照交给 `MaintenanceFormPicker` 自己拉 —— 它 `v-if` 挂载，打开即取一次，
 * 换了学年 / 学期 / 教研室也会自己重取（那四元组变了，判重结果就会变）。
 */
async function openCreate(): Promise<void> {
  if (!pickedUserId.value || pickedUserId.value === ALL_USERS) {
    ElMessage.warning('请先在上方「配置教师」选择教师')
    return
  }
  // 快照按学年算，必须先把「当前学年」拿到（否则会用自然年问一次多余的快照）
  if (!academicYearsLoaded.value) await loadAcademicYears()
  selectedFormIds.value = []
  selectedForms.value = []
  createForm.value.remark = ''
  createVisible.value = true
}

/** 提交前预览：没有勾选就只说一句，不打开空弹窗。 */
function openPreview(): void {
  if (!selectedForms.value.length) {
    ElMessage.warning('请先在中间栏勾选要配置的表格')
    return
  }
  previewVisible.value = true
}

/**
 * 逐表提交（Phase 171 关键口径）。
 *
 * 为什么不是一次批量接口：V1 明确**不做**后端 `form_ids` 批量接口，前端只能循环调用
 * 现有的 `POST /maintenance/assignments`。因此：
 *
 * - **每张表独立 try/catch**：某张表失败（网络 / 校验）不能中断其余表；
 * - 后端仍会逐表重新判重（预览到提交之间状态可能变化），这里如实汇总
 *   `created / skipped / blocked / failed`，不把「挡住」伪装成「成功」。
 */
async function submitSelected(): Promise<void> {
  const teacherId = pickedUserId.value
  if (!teacherId || teacherId === ALL_USERS) return
  const formsToSubmit = [...selectedForms.value]
  if (!formsToSubmit.length) {
    ElMessage.warning('请先勾选要配置的表格')
    return
  }
  previewVisible.value = false
  submitting.value = true
  const summary: SubmitSummary = {
    created: 0,
    skipped: 0,
    blocked: [],
    failed: [],
  }
  for (const form of formsToSubmit) {
    const label = `${form.display_no} ${form.form_name}`
    try {
      const result = await createMaintenanceAssignments({
        target_department_id: isCollege.value ? selectedRoomId.value : null,
        user_ids: [teacherId],
        form_id: form.form_id,
        year: startYear.value,
        term: createForm.value.term,
        deadline: createForm.value.deadline || null,
        remark: createForm.value.remark || null,
      })
      summary.created += result?.created ?? 0
      summary.skipped += result?.skipped ?? 0
      const details = result?.blocked_details ?? []
      if (details.length) {
        // 与「我维护的档案」共用同一份文案（Phase 165G），不在这里另拼一套
        for (const detail of details) {
          summary.blocked.push({ label, reason: describeBlocked(detail) })
        }
      } else if ((result?.blocked ?? 0) > 0) {
        summary.blocked.push({ label, reason: blockedCountNotice(result?.blocked ?? 0) })
      }
    } catch (err) {
      summary.failed.push({
        label,
        message: err instanceof Error ? err.message : '提交失败',
      })
    }
  }
  submitting.value = false
  finishSubmit(summary)
}

/** 收尾：关配置器、清勾选、刷新列表、弹结果汇总。 */
function finishSubmit(summary: SubmitSummary): void {
  submitResult.value = summary
  submitResultVisible.value = true
  createVisible.value = false
  selectedFormIds.value = []
  selectedForms.value = []
  createForm.value.remark = ''
  void loadRows()
}

async function onView(row: ConfiguredAssignmentRow): Promise<void> {
  detailVisible.value = true
  detailLoading.value = true
  try {
    detail.value = await getAssignmentDetail(row.assignment_id)
  } catch (err) {
    detail.value = null
    notifyError(err instanceof Error ? err.message : '加载详情失败')
  } finally {
    detailLoading.value = false
  }
}

function isTerminalRow(row: ConfiguredAssignmentRow): boolean {
  const st = String(row.item_status ?? row.status)
  return st === 'archived' || st === 'completed' || row.status === 'cancelled'
}

async function onCancel(row: ConfiguredAssignmentRow): Promise<void> {
  const isProject = row.archive_type === 'PROJECT'
  const materials = row.live_material_count ?? 0
  const message = isProject
    ? '撤销后该教师不再需要维护此档案，项目档案记录与审计保留。请填写撤销原因：'
    : '撤销后该维护档案及 ' + materials + ' 份材料会直接删除，不可恢复；审计记录保留。请填写撤销原因：'
  const reason = await promptArchiveRevokeReason(
    isProject ? '撤销维护配置' : '撤销维护档案',
    message,
  )
  if (!reason) return
  try {
    await cancelAssignment(row.assignment_id, reason)
    if (detail.value?.assignment_id === row.assignment_id) detailVisible.value = false
    ElMessage.success(isProject ? '已撤销该维护配置' : '维护档案已删除')
    await loadRows()
  } catch (err) {
    const msg = err instanceof Error ? err.message : '撤销失败'
    notifyError(msg)
  }
}

function onReassign(row: ConfiguredAssignmentRow): void {
  reassignTarget.value = row
  reassignMode.value = 'reset'
  reassignUserId.value = null
  reassignReason.value = ''
  reassignVisible.value = true
}

async function submitReassign(): Promise<void> {
  const target = reassignTarget.value
  if (!target || !reassignUserId.value) {
    ElMessage.warning('请选择新的维护教师')
    return
  }
  try {
    await reassignAssignment(target.assignment_id, {
      mode: reassignMode.value,
      user_id: reassignUserId.value,
      reason: reassignReason.value || null,
    })
    ElMessage.success(reassignMode.value === 'reset' ? '已重新指派（进度不保留）' : '已改派（保留原进度）')
    reassignVisible.value = false
    await loadRows()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '改派失败')
  }
}

async function onRemind(row: ConfiguredAssignmentRow): Promise<void> {
  try {
    const result = await remindAssignment(row.assignment_id)
    ElMessage.success(result.deduplicated ? '今天已催办过，通知不会重复发送' : '已发送催办通知')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '催办失败')
  }
}

function onEditConfig(row: ConfiguredAssignmentRow): void {
  configEditTarget.value = row
  configEditForm.value = { deadline: row.deadline ?? '', remark: row.remark ?? '' }
  configEditVisible.value = true
}

async function submitConfigEdit(): Promise<void> {
  const target = configEditTarget.value
  if (!target) return
  try {
    await updateAssignmentConfig(target.assignment_id, {
      deadline: configEditForm.value.deadline || null,
      remark: configEditForm.value.remark || null,
    })
    ElMessage.success('配置已更新')
    configEditVisible.value = false
    await loadRows()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '修改配置失败')
  }
}

function historyActionLabel(action: string): string {
  const map: Record<string, string> = {
    cancel: '撤销',
    remind: '催办',
    reassign: '改派',
    config_update: '修改配置',
  }
  return map[action] ?? action
}

watch(pickedUserId, () => {
  resetPage()
  void loadRows()
})

/** 实时刷新入口（Phase 59）：项目中心收到实时事件时重拉「目前维护中的档案」。 */
function reload(): void {
  void loadRows()
}

/**
 * Phase 158：把配置列表涉及的档案 id 交给父级（`TaskCenterView`），由它判「有没有新增」。
 *
 * 判据取派发行的 `archive_id`：配置 = 给某人建一批维护项，`archive_id` 是「这批东西」的
 * 稳定标识；新配一批 → 出现更大的 id → 父级页签亮小圆点。本组件不做红点判定。
 */
const emit = defineEmits<{ (e: 'dot-state', payload: { archiveIds: number[] }): void }>()

function emitDotState(): void {
  emit('dot-state', {
    archiveIds: rows.value
      .map((row) => row.archive_id)
      .filter((id): id is number => typeof id === 'number'),
  })
}

onMounted(async () => {
  // 只管「当前学年」这一件事，失败了不影响下面三步（回退自然年）
  void loadAcademicYears()
  await loadRooms()
  await loadTeachers()
  await loadRows()
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, emitDotState })
/** 页面说明从整条灰底提示收进标题旁的 `?`（2026-10-17 用户裁决）。 */
const helpText = computed(() =>
  isCollege.value
    ? '配置本院教研室管理员日常需要维护的档案（不依赖项目）：上方选人，下方按学年管理配置；「全部」= 本院所有教研室管理员。'
    : '配置本教研室教师日常需要维护的档案（不依赖项目）：上方选教师，下方按学年管理配置；「全部」= 本教研室范围。',
)

</script>

<template>
  <div class="maintenance-config">
    <div class="panel-head">
      <h3 class="panel-title">
        <span>维护档案配置</span>
        <el-tooltip :content="helpText" placement="top" effect="dark">
          <el-icon class="help-icon"><QuestionFilled /></el-icon>
        </el-tooltip>
      </h3>
    </div>

    <!-- ------------------------------------------------------ 配置教师（最上方） -->
    <el-card shadow="never" class="tams-card">
      <template #header>配置教师</template>
      <el-form label-width="90px" inline>
        <!-- Phase 53：教研室下拉退化为**可选过滤**，候选直接显示本院教研室管理员 -->
        <el-form-item v-if="isCollege" label="教研室">
          <el-select
            v-model="selectedRoomId"
            placeholder="全部教研室（可按需筛选）"
            filterable
            clearable
            class="room-select"
            :disabled="!canConfig"
            @change="onRoomChange"
          >
            <el-option v-for="r in rooms" :key="r.id" :label="r.name" :value="r.id" />
          </el-select>
        </el-form-item>
        <!-- Phase 52：配置教师改为平铺成员的单选圆点（一次配一位），不再是搜索下拉 -->
        <el-form-item :label="isCollege ? '教研室管理员' : '教师'">
          <div v-loading="teacherLoading" class="teacher-radio-list">
            <el-radio-group v-model="pickedUserId" :disabled="!canConfig">
              <el-radio :value="ALL_USERS">全部</el-radio>
              <el-radio v-for="u in teacherOptions" :key="u.id" :value="u.id">
                {{ u.real_name || u.username }}
              </el-radio>
            </el-radio-group>
            <div v-if="!teacherOptions.length" class="no-check muted">
              {{ isCollege ? '本院暂无教研室管理员' : '该教研室暂无成员' }}
            </div>
          </div>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- ------------------------------------------------ 目前维护中的档案 -->
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="list-head">
          <span class="selection-label">当前选择：{{ currentSelectionLabel }}</span>
          <div class="list-tools">
            <el-button :disabled="!canConfig" @click="loadRows">刷新</el-button>
            <el-button type="primary" :disabled="!canConfig" @click="openCreate">
              新增配置
            </el-button>
          </div>
        </div>
      </template>
      <div v-loading="listLoading" class="card-list">
        <section v-for="group in yearGroups" :key="group.year" class="year-group">
          <h4 class="year-group__title">{{ group.year }}-{{ group.year + 1 }} 学年</h4>
          <!-- Phase 152：统一卡片行（点卡片 → 详情；配置类操作留在卡片） -->
          <ArchiveCompactRow
            v-for="row in group.items"
            :key="row.assignment_id"
            :type-label="isProjectRow(row) ? '项目档案' : '维护档案'"
            :type-tag="isProjectRow(row) ? 'primary' : 'success'"
            :name="rowTitle(row)"
            :status-text="maintenanceCardStateLabel(row.item_status ?? row.status, row.status)"
            :status-tag="maintenanceCardStateTag(row.item_status ?? row.status, row.status)"
            :meta-items="cardMeta(row)"
            @open="onView(row)"
          >
            <template #actions>
              <!-- 配置类操作：处理函数与二次确认原样复用（方案 §0） -->
              <el-button
                link
                size="small"
                type="primary"
                :disabled="!canConfig || row.status === 'cancelled'"
                @click.stop="onReassign(row)"
              >
                改派
              </el-button>
              <el-button
                link
                size="small"
                type="primary"
                :disabled="!canConfig || row.status === 'cancelled'"
                @click.stop="onRemind(row)"
              >
                催办
              </el-button>
              <el-button
                link
                size="small"
                type="primary"
                :disabled="!canConfig || row.status === 'cancelled'"
                @click.stop="onEditConfig(row)"
              >
                修改配置
              </el-button>
              <el-button
                v-if="!isTerminalRow(row)"
                link
                size="small"
                type="danger"
                :disabled="!canConfig || row.can_cancel_assignment === false"
                :title="
                  row.can_cancel_assignment === false
                    ? (row.cancel_blocked_reason ?? '当前状态不能撤销')
                    : undefined
                "
                @click.stop="onCancel(row)"
              >
                撤销
              </el-button>
            </template>
          </ArchiveCompactRow>
        </section>
        <p v-if="!listLoading && !rows.length" class="empty-hint">暂无配置记录</p>
      </div>

      <div v-if="rows.length > PAGE_SIZE" class="pager">
        <el-pagination
          v-model:current-page="page"
          layout="prev, pager, next"
          :page-size="PAGE_SIZE"
          :total="rows.length"
          background
        />
      </div>
    </el-card>

    <!-- ------------------------------------------- 新增维护档案（Phase 171 三栏配置器） -->
    <AppFormDialog
      v-model="createVisible"
      title="批量配置维护档案"
      width="1080px"
      :close-on-click-modal="false"
    >
      <!-- 顶部：教师 / 学年 / 学期 / 截止 / 说明（搜索在三栏选表器里，属它的职责） -->
      <div class="cfg-head">
        <div class="cfg-head__row">
          <span class="cfg-teacher">
            配置教师：<b>{{ pickedUserId ? userLabel(pickedUserId) : '—' }}</b>
          </span>
          <!-- Phase 172：只配当前学年，历史学年不再可选（不是下拉，是只读事实） -->
          <span class="cfg-academic-year">
            当前学年：<b>{{ academicYearText }}</b>
          </span>
          <el-radio-group v-model="createForm.term" size="small">
            <el-radio v-for="t in TERM_OPTIONS" :key="t.value" :value="t.value">
              {{ t.label }}
            </el-radio>
          </el-radio-group>
          <div class="cfg-deadline">
            <el-date-picker
              v-model="createForm.deadline"
              type="date"
              value-format="YYYY-MM-DD"
              size="default"
              class="cfg-deadline__input"
              placeholder="留空则按学年或学期结束日自动设置"
            />
            <p class="cfg-deadline__hint">
              全学年取学年结束日；第一学期取第一学期结束日；第二学期取第二学期结束日。
            </p>
          </div>
        </div>
        <div class="cfg-head__row">
          <el-input
            v-model="createForm.remark"
            class="cfg-remark"
            maxlength="500"
            placeholder="说明（可空）"
          />
        </div>
      </div>

      <!-- 三栏选表器：主题 / 表状态 / 待选清单（与「我维护的档案」同一份组件） -->
      <MaintenanceFormPicker
        v-if="createVisible"
        v-model="selectedFormIds"
        :teacher-id="pickedUserId && pickedUserId > 0 ? pickedUserId : null"
        :year="startYear"
        :term="createForm.term"
        :target-department-id="isCollege ? selectedRoomId : null"
        @change="onPickerChange"
      />

      <template #footer>
        <div class="cfg-footer">
          <div class="cfg-footer__right">
            <el-button @click="createVisible = false">取消</el-button>
            <el-button
              type="primary"
              :disabled="!canConfig || !selectedForms.length"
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
        <el-descriptions-item label="配置教师">
          {{ pickedUserId ? userLabel(pickedUserId) : '—' }}
        </el-descriptions-item>
        <el-descriptions-item label="学年 / 学期">
          {{ termLabel(startYear, createForm.term) }}
        </el-descriptions-item>
        <el-descriptions-item label="表格张数">{{ selectedForms.length }} 张</el-descriptions-item>
        <el-descriptions-item label="截止日期">
          {{ createForm.deadline || '按所选学年/学期结束日自动设置' }}
        </el-descriptions-item>
        <el-descriptions-item label="说明" :span="2">
          {{ createForm.remark || '—' }}
        </el-descriptions-item>
      </el-descriptions>

      <div v-for="group in previewGroups" :key="group.code" class="cfg-preview-group">
        <h4 class="cfg-preview-title">{{ group.label }}（{{ group.items.length }}）</h4>
        <div class="cfg-preview-items">
          <span v-for="form in group.items" :key="form.form_id" class="cfg-preview-item">
            {{ form.display_no }} {{ form.form_name }}
          </span>
        </div>
      </div>

      <p class="hint">
        提交时会逐表调用后端校验：已被占用的表会被跳过并给出原因，不影响其余表。
      </p>
      <template #footer>
        <el-button @click="previewVisible = false">返回修改</el-button>
        <el-button type="primary" :loading="submitting" :disabled="!canConfig" @click="submitSelected">
          确认提交 {{ selectedForms.length }} 张
        </el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 提交结果 -->
    <AppFormDialog v-model="submitResultVisible" title="提交结果" width="560px">
      <template v-if="submitResult">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="已生成">{{ submitResult.created }}</el-descriptions-item>
          <el-descriptions-item label="已有跳过">{{ submitResult.skipped }}</el-descriptions-item>
          <el-descriptions-item label="旧档案挡住">
            {{ submitResult.blocked.length }}
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="submitResult.blocked.length" class="cfg-result-block">
          <h4>未下发（旧档案挡路）</h4>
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
        <p v-if="!submitResult.blocked.length && !submitResult.failed.length" class="hint">
          全部处理完成，列表已刷新。
        </p>
      </template>
      <template #footer>
        <el-button type="primary" @click="submitResultVisible = false">知道了</el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 改派（两种模式） -->
    <AppFormDialog v-model="reassignVisible" title="改派" width="480px">
      <el-form label-width="90px">
        <el-form-item label="改派方式">
          <el-radio-group v-model="reassignMode">
            <el-radio value="reset">重新指派（不保留原教师进度）</el-radio>
            <el-radio value="keep_progress">保留改派（保留原教师进度）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="新教师">
          <UserSelect
            :model-value="reassignUserId"
            org-first
            :college-id="collegeId"
            placeholder="选择新的维护教师"
            @update:model-value="reassignUserId = $event as number | null"
          />
        </el-form-item>
        <el-form-item label="原因">
          <el-input
            v-model="reassignReason"
            type="textarea"
            :rows="2"
            maxlength="500"
            placeholder="如：原负责人调岗 / 工作交接"
          />
        </el-form-item>
      </el-form>
      <div class="hint">
        重新指派：原记录保留为「已撤销」，给新教师生成待维护项；保留改派：新教师继续原维护项（进度与内容保留）。
        原教师与新教师都会收到通知，操作会写审计。
      </div>
      <template #footer>
        <el-button @click="reassignVisible = false">取消</el-button>
        <el-button type="primary" @click="submitReassign">确认改派</el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 修改配置 -->
    <AppFormDialog v-model="configEditVisible" title="修改配置" width="460px">
      <el-form label-width="90px">
        <el-form-item label="截止时间">
          <el-date-picker
            v-model="configEditForm.deadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空则按学年周期取结束日期"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input
            v-model="configEditForm.remark"
            type="textarea"
            :rows="2"
            maxlength="500"
          />
        </el-form-item>
      </el-form>
      <div class="hint">只允许修改截止时间与说明；教师、主题、表格请通过撤销 / 改派调整。</div>
      <template #footer>
        <el-button @click="configEditVisible = false">取消</el-button>
        <el-button type="primary" @click="submitConfigEdit">保存</el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------ 查看 -->
    <el-dialog v-model="detailVisible" title="维护档案详情" width="620px">
      <div v-loading="detailLoading">
        <el-descriptions v-if="detail" :column="2" border size="small">
          <el-descriptions-item label="教师">{{ detail.user_name ?? `#${detail.user_id}` }}</el-descriptions-item>
          <el-descriptions-item label="主题">
            {{ detail.theme_code ? `${detail.theme_code} ${detail.theme_name ?? ''}` : '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="表格">
            <el-tag v-if="!detail.form_id" size="small" type="warning" effect="plain">仅文件</el-tag>
            <span v-else>{{ detail.display_no ?? detail.form_id }} {{ detail.form_name ?? '' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="学年 / 学期">
            {{ termLabel(detail.year, detail.term) }}
          </el-descriptions-item>
          <el-descriptions-item label="截止时间">{{ detail.deadline ?? '按学年周期' }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small" :type="maintenanceStatusTag(detail.item_status ?? detail.status)">
              {{ maintenanceStatusLabel(detail.item_status ?? detail.status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="提交时间">{{ detail.submitted_at ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="说明">{{ detail.remark ?? '—' }}</el-descriptions-item>
          <el-descriptions-item v-if="detail.reject_reason" label="退回原因" :span="2">
            {{ detail.reject_reason }}
          </el-descriptions-item>
        </el-descriptions>
        <h4 class="history-title">历史记录</h4>
        <el-table :data="detail?.history ?? []" border size="small" max-height="220">
          <el-table-column label="操作" width="110">
            <template #default="{ row }">{{ historyActionLabel(row.action) }}</template>
          </el-table-column>
          <el-table-column prop="operator_name" label="操作人" width="120" />
          <el-table-column prop="created_at" label="时间" width="170" />
          <el-table-column label="内容" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.detail ? JSON.stringify(row.detail) : '—' }}
            </template>
          </el-table-column>
          <template #empty>暂无历史记录</template>
        </el-table>
      </div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>

  </div>
</template>

<style scoped>
/* Phase 151（2026-10-17 用户裁决）：宽表 → 学年分组卡片；说明收进标题旁的 `?`。 */
.maintenance-config {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-head {
  display: flex;
  align-items: center;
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
  margin: 0;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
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

.room-select {
  width: 200px;
}

/* Phase 52：配置教师 —— 平铺本室成员单选圆点 */
.teacher-radio-list {
  width: 100%;
  padding: 4px 0;
}

.teacher-radio-list .el-radio-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
}

.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.list-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.wide {
  width: 100%;
}

.history-title {
  margin: 12px 0 8px;
}

.hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* ------------------------------------------------------------------ */
/* Phase 171：三栏批量配置器                                            */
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

.cfg-teacher {
  font-size: 13px;
  color: var(--el-text-color-regular);
}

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

/* Phase 175：三栏（主题 / 表格 / 已选）的样式随组件搬到 MaintenanceFormPicker.vue */

.cfg-remark {
  flex: 1;
  min-width: 220px;
}

.cfg-footer {
  display: flex;
  align-items: center;
  /* Phase 172：左侧「仅附件档案」入口下线后只剩右侧按钮组，靠右对齐 */
  justify-content: flex-end;
}

.cfg-footer__right {
  display: flex;
  gap: 8px;
}

/* 预览 */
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

/* 结果 */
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
</style>
