<script setup lang="ts">
/**
 * 项目档案工作台（Phase 50，需求源《整改.docx》）。
 *
 * ```text
 * 项目档案
 *   ├─ 左栏 我发布的项目档案（task_batch.created_by = 当前登录人）
 *   │        列：项目名 / 学年 / 截止日期 / 负责人 / 状态 / 说明 / 操作（查看·撤销·改派）
 *   │        底部「新增项目档案」：项目名 / 负责人 / 协作人 / 主题 / 档案编号 /
 *   │                           完成形式（表格 / 无表格）/ 说明
 *   └─ 右栏 学院的项目档案（数据范围内、非本人发布）
 *            操作按状态：待配置 → 配置；已配置 → 查看、撤销、改派
 * ```
 * 顶部两个选项切换聚焦；宽屏（≥1280px）左右两栏同屏，窄屏自动上下堆叠。
 * 改派（Phase 51）两种模式：重新指派 reset（清空进度）/ 保留改派 keep_progress（进度带走）。
 *
 * Phase 180（`docs/phase180-project-lists-to-cards.md`）：两栏**表格 → 卡片**，
 * 复用档案列表的统一卡片行 `ArchiveCompactRow`（与档案中心 / 维护档案 / 教师端同一套视觉）。
 * 只换展示形态：字段、状态、按钮判据与点击结果都未改；点卡片仍打开原详情抽屉 ——
 * 操作按钮由该组件的 `#actions` 统一 `stopPropagation`，所以不会连带打开详情。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cancelProject,
  createProject,
  deleteProjectRecord,
  getProjectDetail,
  listProjects,
  reassignProject,
  type ArchiveMode,
  type ProjectDetail,
  type ProjectMember,
  type ProjectReassignMode,
  type ProjectRow,
} from '@/api/maintenance'
import { listForms, type FormDef } from '@/api/forms'
import { fetchUsersPage, type UserRow } from '@/api/organization'
import {
  isProjectEditable,
  projectStatusMeta,
  projectConfigButtonText,
  projectNeedsConfig,
  PROJECT_STATUS_META,
  type ProjectStatusMeta,
} from '@/utils/projectStatus'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import { termLabel } from '@/utils/maintenanceStatus'
import { useAuthStore } from '@/stores/auth'
import UserSelect from '@/components/UserSelect.vue'
import ProjectConfigPanel from '@/components/ProjectConfigPanel.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import AppFormDialog from '@/components/AppFormDialog.vue'
import { absorbSeen, hasNewIds, markSeen, maxArchiveIdOf } from '@/utils/newBadge'
import TabDot from '@/components/TabDot.vue'

const authStore = useAuthStore()

/**
 * Phase 158：本板的红点摘要 —— 交给父级（`TaskCenterView`）决定亮不亮。
 *
 * ```text
 * newArchiveMax    ：我发布的项目档案里最大的 archive_id（父级据此判「新项目档案」）
 * pendingConfigIds ：学院的项目档案里处于「待配置」的 archive_id 集合（判「新待配置」）
 * ```
 *
 * **本组件不自己点灯**：主 tab 与子页签的亮灭都归 `TaskCenterView`（「进入哪个页签」这件事
 * 只有它知道，子组件各自计时会打成一团）。这里只负责「把看到的并进已看记录」和「报数」。
 */
const emit = defineEmits<{
  (
    e: 'dot-state',
    payload: {
      newArchiveMax: number
      pendingConfigIds: number[]
      /** 当前聚焦的子页签（父级据此决定「学院的项目档案」子页签的红点该不该灭）。 */
      focus: 'mine' | 'college'
    },
  ): void
}>()

const canCreate = computed(
  () =>
    authStore.hasPermission('maintenance:project:dispatch') ||
    authStore.hasPermission('maintenance:project:config'),
)

// ------------------------------------------------------------------ 状态展示

/** 状态标签口径在 utils/projectStatus（后端 _project_status 一一对应）。 */
const STATUS_META = PROJECT_STATUS_META

function statusMeta(row: ProjectRow): ProjectStatusMeta {
  return projectStatusMeta(row)
}

/** 待配置 / 进行中 / 已退回 允许 撤销与编辑；审核中与终态只读（后端同样强制）。 */
function isEditable(row: ProjectRow): boolean {
  return isProjectEditable(row)
}

/**
 * Phase 180：两栏卡片共用的一行元信息（**只做拼串**，与改前的表格列一一对应）。
 *
 * 左右两栏字段本来完全相同（项目名 / 学年 / 截止 / 立项人 / 负责人 / 状态），
 * 所以两处必须调同一个函数 —— 抄成两份迟早会出现「左栏改了右栏没改」。
 * 「进度」三项数字只有学院项目进度页要，本页不显示（`member_count` 等仍不动）。
 */
function cardMeta(row: ProjectRow): string[] {
  return [
    termLabel(row.year, row.term ?? 0),
    `截止：${row.deadline ?? '—'}`,
    `立项人：${row.creator_name ?? '—'}`,
    `负责人：${row.owner_name ?? '待配置'}`,
  ]
}

// ------------------------------------------------------------------ 数据加载

const focus = ref<'mine' | 'college'>('mine')
const mineProjects = ref<ProjectRow[]>([])
const collegeProjects = ref<ProjectRow[]>([])
const loadingMine = ref(false)
const loadingCollege = ref(false)

async function loadMine(): Promise<void> {
  loadingMine.value = true
  try {
    const result = await listProjects({ published_by: 'me', page: 1, page_size: 50 })
    mineProjects.value = result.items
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载我发布的项目失败')
  } finally {
    loadingMine.value = false
    // Phase 158：两份列表都到位后才立基线 / 上报（单边到位会误判「新增」）
    onBoardLoaded()
  }
}

async function loadCollege(): Promise<void> {
  loadingCollege.value = true
  try {
    const result = await listProjects({ published_by: 'others', page: 1, page_size: 50 })
    collegeProjects.value = result.items
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载学院的项目失败')
  } finally {
    loadingCollege.value = false
    onBoardLoaded()
  }
}

const myUserId = computed(() => authStore.profile.id ?? null)
// 2026-10-05：学院/超管才能管理任意项目（教研室管理员即使有 override 也不行）
const canOverrideProject = computed(
  () => authStore.profile.isSuper || authStore.hasPermission('maintenance:project:dispatch'),
)

/**
 * 2026-10-05（需求）：「撤销 / 改派」只给**立项人**（本人发布）或学院/超管（maintenance:override）。
 * 教研室管理员对学院发布的项目**无权撤销**（只能配置成员）。
 */
function canManageProject(row: ProjectRow): boolean {
  if (canOverrideProject.value) return true
  return row.created_by != null && row.created_by === myUserId.value
}

/**
 * 2026-10-05（需求）：项目**负责人（教研室主任）也能配置协作人** ——
 * 除了有 `maintenance:project:config` 的管理员，负责人自己也给「配置」入口（后端同样允许负责人）。
 */
function canConfigureProject(row: ProjectRow): boolean {
  if (authStore.hasPermission('maintenance:project:config')) return true
  return row.owner_user_id != null && row.owner_user_id === myUserId.value
}

// ------------------------------------------------------------------ 新增项目档案

const createVisible = ref(false)
const submitting = ref(false)
const userOptions = ref<UserRow[]>([])

const createForm = reactive({
  title: '',
  year: new Date().getFullYear(),
  term: 2,
  /** Phase 54：栏目不再由用户选择，仅在表格模式下作为「随表带出」的顺手值传给后端。 */
  category_id: 0,
  owner_id: null as number | null,
  contributor_ids: [] as number[],
  form_kind: 'form' as 'form' | 'attach',
  theme: '',
  form_ids: [] as number[],
  archive_no: '',
  deadline: '',
  description: '',
})

const UNCLASSIFIED = '__unclassified__'
const forms = ref<FormDef[]>([])

const topicOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of forms.value) {
    const code = item.theme_code || UNCLASSIFIED
    if (seen.has(code)) continue
    const topic = (item.topics ?? [])[0]
    seen.set(
      code,
      item.theme_code
        ? topic?.name
          ? `${item.theme_code} ${topic.name}`
          : item.theme_code
        : '未归类',
    )
  }
  return [...seen.entries()]
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => {
      if (a.code === UNCLASSIFIED) return 1
      if (b.code === UNCLASSIFIED) return -1
      return themeNoOf(a.code) - themeNoOf(b.code) || natCompare(a.code, b.code)
    })
})

const themeForms = computed(() =>
  forms.value.filter((item) => (item.theme_code || UNCLASSIFIED) === createForm.theme),
)

function onThemeChange(): void {
  const valid = new Set(themeForms.value.map((f) => f.id))
  createForm.form_ids = createForm.form_ids.filter((id) => valid.has(id))
}

/**
 * Phase 80（用户口径）：一个项目档案只能配一张表 —— 表格改**单选**。
 * `form_ids` 仍存长度 ≤1 的数组（后端契约不变），不再有「选多张只取第一张」的隐式口径。
 */
function selectForm(id: number): void {
  createForm.form_ids = [id]
  // Phase 52：主题与栏目是一个东西 —— 栏目随所选表格自动带出
  const first = forms.value.find((f) => f.id === id)
  if (first?.category_id) createForm.category_id = first.category_id
}

async function loadUsers(): Promise<void> {
  try {
    const data = await fetchUsersPage({
      department_id: authStore.profile.departmentId ?? undefined,
      college_id:
        authStore.profile.departmentId == null
          ? authStore.profile.collegeId ?? undefined
          : undefined,
      page: 1,
      page_size: 100,
    })
    userOptions.value = data.items
  } catch {
    userOptions.value = []
  }
}

function openCreate(): void {
  createForm.title = ''
  createForm.year = new Date().getFullYear()
  createForm.term = 2
  createForm.owner_id = null
  createForm.contributor_ids = []
  createForm.form_kind = 'form'
  createForm.category_id = 0
  createForm.theme = ''
  createForm.form_ids = []
  createForm.archive_no = ''
  createForm.deadline = ''
  createForm.description = ''
  createVisible.value = true
  void loadUsers()
}

async function submitCreate(): Promise<void> {
  if (!createForm.title.trim()) {
    ElMessage.warning('请填写项目名称')
    return
  }
  const isForm = createForm.form_kind === 'form'
  // Phase 54：栏目由后端按所选表格解析；这里只是把「第一张表的栏目」顺手带给后端，
  // 解析不到也不拦截（后端会给明确业务错误，不再让用户选栏目）。
  if (isForm) {
    const first = forms.value.find((f) => f.id === createForm.form_ids[0])
    if (first?.category_id) createForm.category_id = first.category_id
  }
  if (!createForm.owner_id) {
    ElMessage.warning('负责人只能有一个，请先指定')
    return
  }
  if (isForm && !createForm.theme) {
    ElMessage.warning('请先选择主题，再选表格')
    return
  }
  if (isForm && createForm.form_ids.length === 0) {
    ElMessage.warning('表格模式请至少选择一张表（或改为无表格模式）')
    return
  }
  submitting.value = true
  try {
    await createProject({
      title: createForm.title.trim(),
      year: createForm.year,
      term: createForm.term,
      // Phase 54：栏目不再由用户选择 —— 有表格时带第一张表的栏目，否则留空由后端兜底
      category_id: createForm.form_kind === 'form' ? createForm.category_id || undefined : undefined,
      owner_user_id: createForm.owner_id,
      contributor_ids: createForm.contributor_ids.filter((id) => id !== createForm.owner_id),
      archive_mode: (isForm ? 'FORM_ONLY' : 'ATTACHMENT_ONLY') as ArchiveMode,
      form_ids: isForm ? createForm.form_ids : [],
      archive_no: createForm.archive_no.trim() || null,
      deadline: createForm.deadline || null,
      description: createForm.description.trim() || null,
    })
    createVisible.value = false
    ElMessage.success('项目档案已创建，进入「进行中」')
    await loadMine()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '新增项目档案失败')
  } finally {
    submitting.value = false
  }
}

// ------------------------------------------------------------------ 查看抽屉

const viewVisible = ref(false)
const viewLoading = ref(false)
const viewDetail = ref<ProjectDetail | null>(null)

const viewOwnerMembers = computed(() =>
  (viewDetail.value?.members ?? []).filter((member) => member.role === 'OWNER'),
)
const viewCollaboratorMembers = computed(() =>
  (viewDetail.value?.members ?? []).filter((member) => member.role !== 'OWNER'),
)

function viewMemberFormLabels(member: ProjectMember): string[] {
  return (member.assigned_scope ?? []).map((item) => {
    const form = forms.value.find((candidate) => candidate.id === item.form_id)
    return form ? `${form.display_no ?? form.form_no} ${form.name}` : `#${item.form_id}`
  })
}

/**
 * 打开详情（Phase 180 起由卡片 `@open` 触发）。
 *
 * 改前是 `el-table` 的 `@row-click` + 「按列名跳过操作列」的守卫；卡片化后**不再需要它**
 * —— `ArchiveCompactRow` 的操作区已统一 `stopPropagation`，点「撤销 / 改派 / 配置」
 * 不会冒泡到卡片本体，所以那个守卫连同其函数一起删掉了。
 */
async function openView(row: ProjectRow): Promise<void> {
  viewVisible.value = true
  viewLoading.value = true
  viewDetail.value = null
  try {
    viewDetail.value = await getProjectDetail(row.archive_id)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载项目详情失败')
    viewVisible.value = false
  } finally {
    viewLoading.value = false
  }
}

// ------------------------------------------------------------------ 改派（两种模式，Phase 51）

const editVisible = ref(false)
const editTarget = ref<ProjectRow | null>(null)
const editForm = reactive({
  user_id: null as number | null,
  mode: 'keep_progress' as ProjectReassignMode,
  reason: '',
})

/** 打开改派：重新指派（清空进度）/ 保留改派（进度带走），默认保留进度。 */
function openEdit(row: ProjectRow): void {
  editTarget.value = row
  editForm.user_id = null
  editForm.mode = 'keep_progress'
  editForm.reason = ''
  editVisible.value = true
  void loadUsers()
}

async function submitEdit(): Promise<void> {
  const target = editTarget.value
  if (!target) return
  if (!editForm.user_id) {
    ElMessage.warning('请选择新负责人')
    return
  }
  if (editForm.user_id === target.owner_user_id) {
    ElMessage.warning('新负责人与当前负责人相同')
    return
  }
  if (editForm.mode === 'reset') {
    try {
      await ElMessageBox.confirm(
        '重新指派：原负责人的维护进度不保留（未完成的项作废），新负责人从待维护（pending）开始。确认继续？',
        '重新指派（不保留进度）',
        { type: 'warning', confirmButtonText: '确认重新指派', cancelButtonText: '再想想' },
      )
    } catch {
      return
    }
  }
  submitting.value = true
  try {
    await reassignProject(target.archive_id, {
      user_id: editForm.user_id,
      mode: editForm.mode,
      reason: editForm.reason.trim() || null,
    })
    editVisible.value = false
    ElMessage.success(
      editForm.mode === 'keep_progress'
        ? '已保留改派：进度与内容原样转交新负责人'
        : '已重新指派：新负责人从待维护开始',
    )
    reload()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '改派失败')
  } finally {
    submitting.value = false
  }
}

// ------------------------------------------------------------------ 撤销

async function onDeleteRecord(row: ProjectRow): Promise<void> {
  if (row.can_delete_record !== true) return
  const confirmed = await ElMessageBox.confirm(
    `删除项目档案“${row.title}”后，档案、材料、文件与配置将永久删除，无法恢复。确认删除记录？`,
    '删除记录',
    {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
    },
  ).catch(() => null)
  if (!confirmed) return
  try {
    await deleteProjectRecord(row.archive_id)
    ElMessage.success('项目记录已删除')
    reload()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除记录失败')
  }
}

async function onCancel(row: ProjectRow): Promise<void> {
  const reason = await promptArchiveRevokeReason(
    '撤销项目档案',
    '撤销不是删除：项目「' + row.title + '」状态改为已撤销，记录与审计保留，成员会收到通知。请填写撤销原因：',
  )
  if (!reason) return
  try {
    await cancelProject(row.archive_id, reason)
    ElMessage.success('项目档案已撤销')
    reload()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  }
}

// ------------------------------------------------------------------ 配置抽屉（右栏「待配置」）

const configVisible = ref(false)
const configArchiveId = ref<number | null>(null)

function openConfig(row: ProjectRow): void {
  configArchiveId.value = row.archive_id
  configVisible.value = true
}

/**
 * Phase 69：配置按钮文案按**配置维度状态**区分。
 * `config_status` 缺失时回落到流程维度的 `project_status`（旧数据 / 未回填）。
 */
function configButtonText(row: ProjectRow): string {
  return projectConfigButtonText(row)
}

function onConfigured(): void {
  configVisible.value = false
  reload()
}

/**
 * 刷新入口：两份列表都重拉（进入页面、实时事件、配置保存后都走它）。
 * 实时事件可能让项目在「我发布的 / 学院的项目」两个列表之间移动，只刷当前焦点会漏。
 */
function reload(): void {
  void loadMine()
  void loadCollege()
}

// ------------------------------------------------------------------ Phase 158 红点

const NEW_KEY_COLLEGE = 'project-college' as const
/** 两份列表都到过一轮才上报（否则首屏空数组会把「全部待配置」当成新增）。 */
const boardLoaded = ref(false)

/** 我发布的项目档案里最大的 `archive_id`（判「新项目档案」）。 */
const mineArchiveIds = computed(() => mineProjects.value.map((row) => row.archive_id))
const mineMaxArchiveId = computed(() => maxArchiveIdOf(mineArchiveIds.value))

/** 学院的项目档案里「待配置」的 `archive_id` 集合（判「新待配置」）。 */
const pendingConfigIds = computed(() =>
  collegeProjects.value
    .filter((row) => projectNeedsConfig(row))
    .map((row) => row.archive_id),
)

/** 学院的项目档案子页签：亮不亮（不在该子页签时才算「新」，正在看就直接并入）。 */
const showCollegeSubDot = ref(false)

/** 供父级（`TaskCenterView`）在**切进本 board**时调用：把当前看到的并进已看、灭灯。 */
function markCollegeSeen(): void {
  if (!boardLoaded.value) return
  absorbSeen(authStore.profile.id, NEW_KEY_COLLEGE, pendingConfigIds.value, { mergeIds: true })
  showCollegeSubDot.value = false
  emit('dot-state', {
    newArchiveMax: mineMaxArchiveId.value,
    pendingConfigIds: [...pendingConfigIds.value],
    focus: focus.value,
  })
}

function refreshBoardDot(): void {
  const userId = authStore.profile.id
  if (!boardLoaded.value) return
  if (focus.value === 'college') {
    // 正在看：并入已看，不亮
    showCollegeSubDot.value = false
    absorbSeen(userId, NEW_KEY_COLLEGE, pendingConfigIds.value, { mergeIds: true })
  } else {
    showCollegeSubDot.value = hasNewIds(userId, NEW_KEY_COLLEGE, pendingConfigIds.value)
  }
  emit('dot-state', {
    newArchiveMax: mineMaxArchiveId.value,
    pendingConfigIds: [...pendingConfigIds.value],
    focus: focus.value,
  })
}

watch([mineMaxArchiveId, pendingConfigIds], () => refreshBoardDot())
// 切子页签（两份列表在宽屏下同屏，但红点只该对「当前正在看的那个」灭）
watch(focus, () => refreshBoardDot())

/**
 * 首次拿到数据后立基线：「学院的项目档案」把当前 pending 集合记为已看过。
 * （`markSeen` 幂等且只进不退，重复调用无害；基线必须在**真实数据**到位后才写。）
 */
function ensureCollegeBaseline(): void {
  markSeen(authStore.profile.id, NEW_KEY_COLLEGE, pendingConfigIds.value, { mergeIds: true })
}

/** 任一列表加载结束都走一遍：第一次成功 → 立基线 + 开始上报；之后 → 重算红点。 */
function onBoardLoaded(): void {
  if (loadingMine.value || loadingCollege.value) return
  if (!boardLoaded.value) {
    boardLoaded.value = true
    ensureCollegeBaseline()
  }
  refreshBoardDot()
}

onMounted(() => {
  reload()
  void listForms()
    .then((rows) => {
      forms.value = rows
        .filter((f) => f.status === 1)
        .sort(
          (a, b) =>
            themeNoOf(a.theme_code) - themeNoOf(b.theme_code) ||
            (a.theme_seq ?? 0) - (b.theme_seq ?? 0),
        )
    })
    .catch(() => {
      forms.value = []
    })
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, markCollegeSeen })

</script>

<template>
  <div class="project-board">
    <!-- 顶部两个选项：切换聚焦（宽屏两栏同屏，窄屏上下堆叠） -->
    <div class="board-switch">
      <el-radio-group v-model="focus" size="default">
        <el-radio-button value="mine">我发布的项目档案</el-radio-button>
        <el-radio-button value="college">
          <!--
            Phase 158：只有「学院的项目档案」挂小圆点（新的待配置项目）。
            「我发布的项目档案」**不挂** —— 自己发布的项目自己知道；新项目档案的红点
            落在上级「项目档案」主 tab 上（由 `TaskCenterView` 统一判定）。
          -->
          <span class="focus-label">
            学院的项目档案
            <TabDot :show="showCollegeSubDot" />
          </span>
        </el-radio-button>
      </el-radio-group>
    </div>

    <div class="board-columns">
      <!-- ------------------------------------------------ 左栏：我发布的项目档案 -->
      <section v-show="focus === 'mine'" class="board-pane" :class="{ focused: focus === 'mine' }">
        <div class="pane-head">
          <span class="pane-title">我发布的项目档案</span>
          <el-button v-if="canCreate" type="primary" size="small" @click="openCreate">
            新增项目档案
          </el-button>
        </div>
        <!--
          Phase 180：表格 → 卡片（复用 `ArchiveCompactRow`，与档案中心同一套视觉）。
          点卡片空白区打开原详情抽屉；`#actions` 里的按钮由该组件统一 `stopPropagation`，
          所以点「撤销 / 改派」不会同时打开详情（改前靠 `column.label === '操作'` 判断列名）。
        -->
        <div v-loading="loadingMine" class="card-list">
          <ArchiveCompactRow
            v-for="row in mineProjects"
            :key="row.archive_id"
            :name="row.title"
            :status-text="statusMeta(row).label"
            :status-tag="statusMeta(row).tag"
            :meta-items="cardMeta(row)"
            @open="openView(row)"
          >
            <template #actions>
              <el-button
                v-if="row.can_delete_record === true"
                link
                size="small"
                type="danger"
                @click.stop="onDeleteRecord(row)"
              >
                删除记录
              </el-button>
              <template v-if="isEditable(row)">
                <el-button
                  v-if="canManageProject(row)"
                  link
                  size="small"
                  type="danger"
                  @click="onCancel(row)"
                >
                  撤销
                </el-button>
                <el-button
                  v-if="canManageProject(row) && row.owner_user_id"
                  link
                  size="small"
                  type="warning"
                  @click="openEdit(row)"
                >
                  改派
                </el-button>
              </template>
            </template>
          </ArchiveCompactRow>
          <p v-if="!loadingMine && !mineProjects.length" class="empty-hint">暂无项目</p>
        </div>
      </section>

      <!-- ------------------------------------------------ 右栏：学院的项目档案 -->
      <section v-show="focus === 'college'" class="board-pane" :class="{ focused: focus === 'college' }">
        <div class="pane-head">
          <span class="pane-title">学院的项目档案</span>
        </div>
        <div v-loading="loadingCollege" class="card-list">
          <ArchiveCompactRow
            v-for="row in collegeProjects"
            :key="row.archive_id"
            :name="row.title"
            :status-text="statusMeta(row).label"
            :status-tag="statusMeta(row).tag"
            :meta-items="cardMeta(row)"
            @open="openView(row)"
          >
            <template #actions>
              <el-button
                v-if="row.can_delete_record === true"
                link
                size="small"
                type="danger"
                @click.stop="onDeleteRecord(row)"
              >
                删除记录
              </el-button>
              <template v-if="isEditable(row)">
                <el-button
                  v-if="canManageProject(row)"
                  link
                  size="small"
                  type="danger"
                  @click="onCancel(row)"
                >
                  撤销
                </el-button>
                <el-button
                  v-if="canManageProject(row) && row.owner_user_id"
                  link
                  size="small"
                  type="warning"
                  @click="openEdit(row)"
                >
                  改派
                </el-button>
                <!-- 配置按钮文案只由 config_status 决定（pending/configuring/configured），
                     不许改回「有没有负责人」的判断 -->
                <el-button
                  v-if="canConfigureProject(row) && isEditable(row)"
                  link
                  size="small"
                  type="success"
                  @click="openConfig(row)"
                >
                  {{ configButtonText(row) }}
                </el-button>
              </template>
            </template>
          </ArchiveCompactRow>
          <p v-if="!loadingCollege && !collegeProjects.length" class="empty-hint">暂无项目</p>
        </div>
      </section>
    </div>

    <!-- ------------------------------------------------------------ 新增项目档案 -->
    <AppFormDialog v-model="createVisible" title="新增项目档案" width="680px">
      <el-form label-width="110px">
        <el-form-item label="项目名">
          <el-input v-model="createForm.title" maxlength="200" placeholder="例如：2025-2026 学年课程建设档案" />
        </el-form-item>
        <!--
          Phase 54：新增项目档案不再让用户选栏目 —— 主题与栏目是一个东西，
          栏目由所选表格自动带出（无表格模式由后端按主题兜底）。
        -->
        <el-form-item label="负责人">
          <UserSelect
            :model-value="createForm.owner_id"
            org-first
            :college-id="authStore.profile.collegeId ?? null"
            :department-id="authStore.profile.departmentId ?? null"
            placeholder="搜索并指定唯一负责人（必选）"
            @update:model-value="(v: number | undefined) => (createForm.owner_id = v ?? null)"
          />
        </el-form-item>
        <el-form-item label="协作人">
          <el-select
            v-model="createForm.contributor_ids"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="搜索姓名 / 工号选择协作人（可多选）"
            class="user-multi"
          >
            <el-option
              v-for="u in userOptions"
              :key="u.id"
              :label="u.real_name || u.username"
              :value="u.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="学年 / 学期">
          <el-input-number v-model="createForm.year" :min="2000" :max="2100" />
          <el-select v-model="createForm.term" class="term-select">
            <el-option label="全学年" :value="0" />
            <el-option label="第一学期" :value="1" />
            <el-option label="第二学期" :value="2" />
          </el-select>
        </el-form-item>
        <el-form-item label="完成形式">
          <el-radio-group v-model="createForm.form_kind">
            <el-radio value="form">表格</el-radio>
            <el-radio value="attach">无表格</el-radio>
          </el-radio-group>
          <span v-if="createForm.form_kind === 'attach'" class="hint">
            无表格：每位成员各交一份文件材料，负责人汇总提交。
          </span>
        </el-form-item>
        <template v-if="createForm.form_kind === 'form'">
          <el-form-item label="主题">
            <el-select
              v-model="createForm.theme"
              placeholder="先选主题（S1 / S2 …）"
              class="theme-select"
              @change="onThemeChange"
            >
              <el-option v-for="t in topicOptions" :key="t.code" :label="t.label" :value="t.code" />
            </el-select>
          </el-form-item>
          <el-form-item label="表格（必选一张）">
            <el-select
              :model-value="createForm.form_ids[0] ?? null"
              filterable
              placeholder="先选主题，再选该主题下的一张表格"
              class="theme-select"
              @update:model-value="(v: number) => selectForm(v)"
            >
              <el-option
                v-for="f in themeForms"
                :key="f.id"
                :label="`${f.display_no ?? f.form_no} ${f.name}`"
                :value="f.id"
              />
            </el-select>
            <div v-if="createForm.theme && !themeForms.length" class="hint">
              该主题下没有可用表格。
            </div>
            <div v-if="!createForm.theme" class="hint">请先选择主题，再选一张表格。</div>
          </el-form-item>
        </template>
        <el-form-item label="档案编号">
          <el-input
            v-model="createForm.archive_no"
            maxlength="64"
            placeholder="留空由后端自动生成；手填需唯一（后端校验）"
          />
        </el-form-item>
        <el-form-item label="截止日期">
          <el-date-picker
            v-model="createForm.deadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="可不填：按所选学期自动取学年结束日期"
          />
          <div class="hint">
            不填则按所选学期自动取学年配置的结束日期写入项目；手工填写优先。
          </div>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="createForm.description" type="textarea" :rows="3" maxlength="2000" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitCreate">创建项目</el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------------ 改派（两种模式） -->
    <AppFormDialog
      :title="`改派负责人：${editTarget?.title ?? ''}`"
      :model-value="editVisible"
      width="560px"
      @update:model-value="editVisible = $event"
    >
      <el-form label-width="110px">
        <el-form-item label="当前负责人">
          <span>{{ editTarget?.owner_name ?? '待配置' }}</span>
        </el-form-item>
        <el-form-item label="新负责人">
          <UserSelect
            :model-value="editForm.user_id"
            org-first
            :college-id="authStore.profile.collegeId ?? null"
            :department-id="authStore.profile.departmentId ?? null"
            placeholder="搜索并选择新负责人"
            @update:model-value="(v: number | undefined) => (editForm.user_id = v ?? null)"
          />
        </el-form-item>
        <el-form-item label="改派方式">
          <el-radio-group v-model="editForm.mode">
            <el-radio value="keep_progress">保留改派（进度带走）</el-radio>
            <el-radio value="reset">重新指派（从待维护开始）</el-radio>
          </el-radio-group>
          <div class="hint">
            保留改派：原负责人已完成的进度与内容原样转交，新负责人继续维护。
            重新指派：原负责人的进度不保留（未完成的项作废），新负责人从待维护（pending）开始。
          </div>
        </el-form-item>
        <el-form-item label="改派原因">
          <el-input
            v-model="editForm.reason"
            type="textarea"
            :rows="2"
            maxlength="500"
            placeholder="选填（写审计日志并通知新旧负责人）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitEdit">确认改派</el-button>
      </template>
    </AppFormDialog>

    <!-- ------------------------------------------------------------ 查看抽屉 -->
    <el-dialog v-model="viewVisible" title="项目档案详情" width="94vw" :close-on-click-modal="false" :close-on-press-escape="false" align-center append-to-body>
      <div v-loading="viewLoading">
        <template v-if="viewDetail">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="项目名" :span="2">
              {{ viewDetail.title }}
            </el-descriptions-item>
            <el-descriptions-item label="档案编号">
              {{ viewDetail.archive_no || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag size="small">
                {{ STATUS_META[viewDetail.project_status ?? 'in_progress']?.label ?? viewDetail.status }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="立项人">
              {{ viewDetail.creator_name ?? '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="负责人">
              {{ viewDetail.owner_name ?? '待配置' }}
            </el-descriptions-item>
            <el-descriptions-item label="学年学期">
              {{ termLabel(viewDetail.year, viewDetail.term ?? 0) }}
            </el-descriptions-item>
            <el-descriptions-item label="截止日期">
              {{ viewDetail.deadline ?? '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="说明" :span="2">
              {{ viewDetail.description || '—' }}
            </el-descriptions-item>
          </el-descriptions>

          <template v-if="viewCollaboratorMembers.length">
            <div class="view-members-head">协作人（{{ viewCollaboratorMembers.length }}）</div>
            <el-table :data="viewCollaboratorMembers" border size="small" max-height="320">
              <el-table-column label="成员" min-width="120" show-overflow-tooltip>
                <template #default="{ row }">
                  {{ row.name ?? row.user_id }}
                  <el-tag size="small" type="info">协作人</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="表格" min-width="220">
                <template #default="{ row }">
                  <el-tag
                    v-for="label in viewMemberFormLabels(row as ProjectMember)"
                    :key="label"
                    size="small"
                    effect="plain"
                    class="member-form-tag"
                  >
                    {{ label }}
                  </el-tag>
                  <span v-if="!viewMemberFormLabels(row as ProjectMember).length">—</span>
                </template>
              </el-table-column>
              <el-table-column label="已确认" width="100" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.status === 'ready' ? 'success' : 'info'">
                    {{ row.status === 'ready' ? '已确认' : '未确认' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="attachment_count" label="文件" width="70" align="center" />
            </el-table>
          </template>

          <div class="view-members-head">负责人</div>
          <el-table :data="viewOwnerMembers" border size="small" max-height="240">
            <el-table-column label="成员" min-width="120" show-overflow-tooltip>
              <template #default="{ row }">
                {{ row.name ?? row.user_id }}
                <el-tag size="small" type="warning">负责人</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="表格" min-width="220">
              <template #default="{ row }">
                <el-tag
                  v-for="label in viewMemberFormLabels(row as ProjectMember)"
                  :key="label"
                  size="small"
                  effect="plain"
                  class="member-form-tag"
                >
                  {{ label }}
                </el-tag>
                <span v-if="!viewMemberFormLabels(row as ProjectMember).length">—</span>
              </template>
            </el-table-column>
            <el-table-column prop="attachment_count" label="文件" width="70" align="center" />
          </el-table>
        </template>
      </div>
    </el-dialog>

    <!-- ------------------------------------------------------------ 配置抽屉（复用 Phase 47 面板） -->
    <el-dialog v-model="configVisible" title="项目配置（负责人 / 协作人 / 完成形式 / 主题表格）" width="94vw" :close-on-click-modal="false" :close-on-press-escape="false" align-center append-to-body>
      <ProjectConfigPanel
        v-if="configVisible && configArchiveId"
        :initial-archive-id="configArchiveId"
        @configured="onConfigured"
      />
    </el-dialog>
  </div>
</template>

<style scoped>
.project-board {
  width: 100%;
  min-width: 0;
}

.board-switch {
  margin-bottom: 12px;
}

/* Phase 158：子页签标签内联（文案 + 可选小圆点） */
.focus-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.board-columns {
  display: block;
  width: 100%;
}

.board-pane {
  width: 100%;
  min-width: 0;
}

/* Phase 180：卡片列表容器（与「我维护的档案」同一套间距 / 空态文案样式） */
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

.pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.pane-title {
  font-weight: 600;
}

.user-multi {
  width: 100%;
}

.term-select {
  width: 140px;
  margin-left: 12px;
}

.theme-select {
  width: 260px;
}

.hint {
  margin-left: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.member-form-tag {
  margin: 2px 4px 2px 0;
}

.view-members-head {
  margin: 14px 0 8px;
  font-weight: 600;
}
</style>
