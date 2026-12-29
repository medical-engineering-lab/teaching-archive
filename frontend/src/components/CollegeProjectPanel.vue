<script setup lang="ts">
/**
 * 学院「项目档案」工作台（Phase 55；**Phase 79 界面整改**）。
 *
 * ```text
 * 项目进度   本院项目一览：负责人 / 成员·已备齐·已归档 / 状态 / 截止 / 撤销
 * 项目下发   学院 → 教研室（**弹窗**）：项目名 / 学年学期 / 下发教研室（可多选、可空）
 *            / 档案类别（可「全部」） / 截止日期（可空，按学年周期） / 说明
 *            / 是否由教研室主任任负责人（**默认开启**）
 * ```
 *
 * 2026-11-19（用户裁决）：「表格」下拉**下线** —— 学院下发时不再挑表，表格一律由教研室在
 * 「项目中心 → 项目配置」里选（模式因此固定为"两可" `FORM_AND_ATTACHMENT`）。
 *
 * Phase 79 界面整改（`docs/phase79-dialog-modal-and-college-project-ui.md` §3）：
 * - **去掉「项目下发 / 项目进度」子页签** —— 页面常规直接渲染**项目进度**列表；
 * - 「项目下发」表单整块搬进 `AppFormDialog`，由进度卡片右上角 **「+ 项目下发」** 按钮打开；
 * - 发布成功 → **关闭弹窗 + 刷新进度**（不再自动跳转页签）；
 * - 弹窗点遮罩 / 按 ESC 不关（靠 `AppFormDialog` 固定属性），避免填一半丢数据。
 *
 * 边界：学院**只下发与看进度** —— 指定负责人、选表格、逐表逐人、加协作人
 * 全部由教研室在「项目中心 → 项目配置」完成（`ProjectConfigPanel`）。
 * 后端 `POST /maintenance/projects` 的下发通道（`department_ids` / `use_director`）既有且保留。
 *
 * Phase 180（`docs/phase180-project-lists-to-cards.md`）：项目进度**表格 → 卡片**，
 * 复用档案列表的统一卡片行 `ArchiveCompactRow`（只换展示形态，判据与按钮一字未改）。
 * 本页卡片**不可点击** —— 改前表格也没有行点击，不要顺手加「点卡片看详情」。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cancelProject,
  deleteProjectRecord,
  listProjects,
  type ProjectRow,
} from '@/api/maintenance'
import { useCurrentAcademicYear } from '@/composables/useCurrentAcademicYear'
import { fetchUsersPage, listRooms, type OrgNode } from '@/api/organization'
import {
  fetchAnnualTaskCategories,
  searchArchives,
  purgeAnnualTaskDrafts,
  previewAnnualTask,
  publishAnnualTask,
  type AnnualTaskCategory,
  type AnnualTaskPreview,
  type AnnualTaskPublishResult,
  type ArchiveRow,
} from '@/api/archives'
import { termLabel } from '@/utils/maintenanceStatus'
import { isProjectEditable, projectStatusMeta } from '@/utils/projectStatus'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import AppFormDialog from '@/components/AppFormDialog.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import { maxArchiveIdOf } from '@/utils/newBadge'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import TablePager from '@/components/TablePager.vue'
import {
  ROOM_TEMPLATE_EXCLUDED_TABLES,
  filterRoomTemplateCategories,
} from '@/utils/annualTaskRoomTemplate'

const router = useRouter()
const authStore = useAuthStore()
const props = withDefaults(defineProps<{ reviewArchiveIds?: number[] }>(), {
  reviewArchiveIds: () => [],
})
const emit = defineEmits<{
  (e: 'go-review'): void
  /**
   * Phase 158：本页可见性上报 —— 父级（`TaskCenterView`）据此决定「项目档案」主 tab
   * 的小圆点亮不亮（**进本页 = 已看到 = 灭灯**）。
   *
   * `maxArchiveId`：本院项目进度里最大的档案 id（判「新项目」）；
   * `pendingConfigIds`：仍待配置的档案 id 集合（判「新进入待配置」）。
   */
  (e: 'dot-state', payload: { maxArchiveId: number; pendingConfigIds: number[] }): void
}>()
const reviewArchiveIdSet = computed(() => new Set(props.reviewArchiveIds.map(Number)))
const rooms = ref<OrgNode[]>([])

/** 项目进度列表。 */
const projects = ref<ProjectRow[]>([])

/**
 * Phase 309（2026-12-04 用户口径）：「列出所有已经添加的信息而不是当前信息」。
 *
 * 项目进度列表只读 `project` 表，而**学年任务发布**铺出来的是档案（不带 project），
 * 于是发完 21 项这里仍显示「暂无项目」。补一份"本学年档案"清单：把当前学年
 * **所有已添加的档案**（项目档案 + 学年任务档案）列出来，才是"全部信息"。
 */
const yearArchives = ref<ArchiveRow[]>([])

/** 人员 → 所属部门（Phase 323：判断"档案算哪个部门承担的"用）。 */
async function loadUserDeptMap(): Promise<void> {
  if (Object.keys(userDeptMap.value).length) return
  try {
    const page = await fetchUsersPage({ page: 1, page_size: 100 })
    const map: Record<number, number> = {}
    for (const user of page.items ?? []) {
      if (user.department_id != null) map[user.id] = Number(user.department_id)
    }
    userDeptMap.value = map
    const kinds: Record<number, string> = {}
    for (const room of rooms.value) kinds[room.id] = room.kind ?? 'TEACHING'
    deptKindMap.value = kinds
  } catch {
    /* 映射失败就用档案自身的 department_id 归属 */
  }
}
const yearArchiveTotal = ref(0)

/**
 * Phase 310：按部门汇总本学年档案数。
 *
 * Phase 323（2026-12-04 用户口径）：「应该显示**所有部门**承担的档案工作，点详细能看具体是哪些档案」——
 * 所以这里以**部门清单为骨架**（院系 + 全部教研室/职能部门，0 条也列），
 * 每条带自己的档案明细，供展开查看。
 *
 * 归属口径：默认按 `archive.department_id`；若该档案的**负责人在职能部门**
 * （学生部门/实验中心/科研/教学运行），就算到那个部门名下 —— 职能部门维护的是院系档案，
 * 按 department_id 统计它们会永远是 0。
 */
const userDeptMap = ref<Record<number, number>>({})
const deptKindMap = ref<Record<number, string>>({})

/** 部门清单：院系 + 全部教研室/职能部门（只统计启用中的）。 */
const deptRows = computed(() => {
  const rows: {
    id: number
    name: string
    kind: string
    total: number
    draft: number
    reviewing: number
    archived: number
    archives: ArchiveRow[]
  }[] = []
  const collegeId = authStore.profile.collegeId
  const byId = new Map<number, (typeof rows)[number]>()
  if (collegeId) {
    const college = rows.push({
      id: collegeId,
      name: authStore.profile.collegeName ?? '院系',
      kind: 'COLLEGE',
      total: 0,
      draft: 0,
      reviewing: 0,
      archived: 0,
      archives: [],
    })
    byId.set(collegeId, rows[college - 1])
  }
  for (const room of rooms.value) {
    if (room.status === 0) continue
    const row = {
      id: room.id,
      name: room.name,
      kind: room.kind ?? 'TEACHING',
      total: 0,
      draft: 0,
      reviewing: 0,
      archived: 0,
      archives: [] as ArchiveRow[],
    }
    rows.push(row)
    byId.set(room.id, row)
  }

  const bump = (row: (typeof rows)[number], archive: ArchiveRow): void => {
    row.total += 1
    row.archives.push(archive)
    const status = String(archive.status)
    if (status === 'draft') row.draft += 1
    else if (status === 'archived') row.archived += 1
    else if (status === 'submitted' || status === 'reviewing' || status === 'rejected')
      row.reviewing += 1
  }

  for (const archive of yearArchives.value) {
    const deptId = Number(archive.department_id ?? 0)
    const ownerDept = userDeptMap.value[archive.responsible_user_id ?? -1]
    const ownerKind = ownerDept ? deptKindMap.value[ownerDept] : undefined

    // ① 院系档案（department_id === college_id）：**全部计入院系行** ——
    //    用户要的是"院系档案的明细"，不能因为分给职能部门维护就从这行消失。
    const ownRow = byId.get(deptId)
    if (ownRow) bump(ownRow, archive)

    // ② 院系档案若由**职能部门**的负责人承担，再记一笔到该部门（维护分工，与院系行重叠）
    if (
      ownerDept &&
      ownerKind === 'FUNCTIONAL' &&
      ownerDept !== deptId &&
      byId.has(ownerDept) &&
      deptId === Number(authStore.profile.collegeId ?? -1)
    ) {
      bump(byId.get(ownerDept)!, archive)
    }
  }
  return rows.sort((a, b) => b.total - a.total || a.name.localeCompare(b.name))
})

/** Phase 323：展开行（按部门看具体档案）。 */
const expandedDeptIds = ref<number[]>([])

function toggleDeptExpand(deptId: number): void {
  expandedDeptIds.value = expandedDeptIds.value.includes(deptId)
    ? expandedDeptIds.value.filter((id) => id !== deptId)
    : [...expandedDeptIds.value, deptId]
}

const ARCHIVE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  submitted: '待审核',
  reviewing: '审核中',
  archived: '已归档',
  rejected: '已退回',
  void: '已作废',
}
const loading = ref(false)
const keyword = ref('')

/**
 * 2026-11-19：「档案类别」下拉 = **9 个一级类别的全称**（S1 基本建设 … S9 教师奖惩）。
 *
 * 不再从表格的 `theme_code` 去重反推 —— 那样只能看到"配了在线表格的 5 个主题"，
 * 让人误以为分类只有 5 类。这里直接读栏目树的一级节点，另在模板里补首项「全部」。
 */

async function loadRooms(): Promise<void> {
  const collegeId = authStore.profile.collegeId
  if (!collegeId) {
    rooms.value = []
    return
  }
  try {
    rooms.value = await listRooms(collegeId)
  } catch {
    rooms.value = []
  }
}

function goArchiveCenter(): void {
  router.push('/archives')
}

async function loadProgress(): Promise<void> {
  loading.value = true
  try {
    const result = await listProjects({
      keyword: keyword.value.trim() || undefined,
      page: 1,
      page_size: 100,
    })
    projects.value = result.items
    // 本学年**所有已添加的档案**（含学年任务铺出来的，不只是 project）
    try {
      // ⚠️ 当前学年是异步拉的，不 await 会读到空值 → 传 undefined/去年 → 拉到空列表
      await loadCurrentYear()
      const year = currentYearStart.value
      // 后端单页上限 100，本学年档案可能更多（院系 + 各教研室）→ 翻页取全，
      // 否则表头写「115 条」、分页条却只有 100 条，对不上。
      await loadUserDeptMap()
      const collected: ArchiveRow[] = []
      let total = 0
      for (let page = 1; page <= 10; page += 1) {
        const chunk = await searchArchives({
          year: year ?? undefined,
          page,
          page_size: 100,
        })
        total = chunk.total ?? 0
        collected.push(...(chunk.items ?? []))
        if (collected.length >= total || !(chunk.items ?? []).length) break
      }
      yearArchives.value = collected
      yearArchiveTotal.value = total
    } catch {
      yearArchives.value = []
      yearArchiveTotal.value = 0
    }
  } catch (err) {
    projects.value = []
    notifyError(err instanceof Error ? err.message : '加载项目进度失败')
  } finally {
    loading.value = false
    // Phase 158：每次刷新都上报（父级据此维护「新增」记录；首次上报即基线）
    emitDotState()
  }
}

/**
 * Phase 158：把本院项目进度的摘要交给父级。
 *
 * 本组件没有子页签、整页可见即「看得到」，所以**这里直接上报当前状态**，
 * 由父级负责「进本页就灭灯」的记账（见 `TaskCenterView.onDotState`）。
 */
function emitDotState(): void {
  const ids = projects.value.map((row) => row.archive_id)
  emit('dot-state', {
    maxArchiveId: maxArchiveIdOf(ids),
    pendingConfigIds: projects.value
      .filter((row) => row.project_status === 'pending_config')
      .map((row) => row.archive_id),
  })
}

function statusMeta(row: ProjectRow) {
  return projectStatusMeta(row)
}

function progressText(row: ProjectRow): string {
  return `成员 ${row.member_count} · 已备齐 ${row.ready_count} · 已归档 ${row.done_count}`
}

/**
 * Phase 180：卡片上的一行元信息（**只做拼串**，口径与改前的表格列一一对应）。
 *
 * 用 `ArchiveCompactRow` 而不是新建卡片组件 —— 档案中心 / 维护档案 / 教师端四个页面
 * 已经用它，项目列表跟它们长一个样；点击、hover、操作区防外溢都由它统一兜住。
 * 项目进度**不可点击**（改前表格也没有行点击），所以模板里要显式 `:clickable="false"`
 * —— 该 prop 默认 true，漏传会凭空多出「点卡片」交互。
 */
function cardMeta(row: ProjectRow): string[] {
  return [
    termLabel(row.year, row.term ?? 0),
    `截止：${row.deadline ?? '—'}`,
    `负责人：${row.owner_name ?? '待配置'}`,
    progressText(row),
  ]
}

/** Phase 79：打开下发表单弹窗。 */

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
    '撤销后项目「' + row.title + '」会变为只读的“已撤销”，记录与审计保留。请填写撤销原因：',
  )
  if (!reason) return
  try {
    await cancelProject(row.archive_id, reason)
    ElMessage.success('项目档案已撤销')
    await loadProgress()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  }
}

/**
 * Phase 226（2026-11-19 用户口径，第二轮）：**院系负责人**在这里发布「本学年档案任务」。
 *
 * 与「项目下发」的区别：
 * - 项目下发 = 一个**具体项目**（一份档案 + 若干材料），下发后由教研室配置表格与人；
 * - 学年任务 = 把**整年 81 个档案条目**一次性铺成本院各室的草稿档案，各室主任再逐项分给老师。
 *
 * 放在「项目管理」而不是档案中心，是用户明确的：**发布是院系负责人的动作**，
 * 教研室主任只在档案中心接收与分配。
 */
const annualVisible = ref(false)
const annualLoading = ref(false)
const annualPublishing = ref(false)
const annualYear = ref<number>(new Date().getFullYear())
/**
 * Phase 301（2026-12-03 用户口径）：「下发教研室」→ **下发对象**，下拉里同时包含
 * **院系本身 + 各教研室**（不再用单独的"院系本身"开关）。
 */
const annualTargetIds = ref<number[]>([])

/** 本院节点的 id（`null` = 超管视角下看不出本院，那就不提供"院系"选项）。 */
const annualCollegeId = computed(() => authStore.profile.collegeId ?? null)

/** 下拉选项：第一项是院系，后面跟各教研室。 */
const annualTargetOptions = computed(() => {
  const items: { id: number; name: string; isCollege: boolean; isFunctional?: boolean }[] = []
  if (annualCollegeId.value) {
    items.push({
      id: annualCollegeId.value,
      name: `${authStore.profile.collegeName ?? '院系'}（院系）`,
      isCollege: true,
    })
  }
  for (const room of rooms.value) {
    items.push({
      id: room.id,
      name: room.name,
      isCollege: false,
      // Phase 307：职能部门（学生部门/实验中心/科研/教学运行）维护的是院系档案
      isFunctional: room.kind === 'FUNCTIONAL',
    })
  }
  return items
})

/** 拆给接口：教研室列表 + 是否含院系。 */
const annualDeptIds = computed(() =>
  annualTargetIds.value.filter((id) => id !== annualCollegeId.value),
)
const annualIncludeCollege = computed(
  () => Boolean(annualCollegeId.value) && annualTargetIds.value.includes(annualCollegeId.value as number),
)
/** 院系本身那套（`department_id === college_id`）：与 2026 存量「院系也有 81 项」同形。 */
const annualPreview = ref<AnnualTaskPreview | null>(null)

/**
 * Phase 306（2026-12-04 用户口径）：「发布任务之后在下面应该有一个统计的表格，说明发布成功」。
 * 保存最近一次发布的结果（逐目标：条目数 / 已有 / 本次新建），在项目进度下方渲染成一张表。
 */
const annualResult = ref<AnnualTaskPublishResult | null>(null)

/** Phase 348：部门总表全量列排序 + 名称搜索后再分页切片。 */
const { onSortChange: onDeptSortChange, sortedRows: sortedDeptRows } = useClientTableSort(deptRows)
const deptKeyword = ref('')
const filteredDeptRows = computed(() =>
  filterRowsByKeyword(sortedDeptRows.value, deptKeyword.value, ['name']),
)
/** 2026-12-22：学院管理员可见的四张表统一分页（部门总表 / 展开的档案表 / 发布结果 / 发布预览）。 */
const { page: deptPage, pageRows: deptPageRows } = usePagedRows(() => filteredDeptRows.value)
const { page: annualResultPage, pageRows: annualResultPageRows } = usePagedRows(
  () => annualResult.value?.targets ?? [],
)
const { page: annualPreviewPage, pageRows: annualPreviewPageRows } = usePagedRows(
  () => annualPreview.value?.targets ?? [],
)
const { pageSize } = useTablePageSize()
/** 展开行里的档案表按部门各持一页（部门 id 作键）。 */
const nestedArchivePages = reactive<Record<number, number>>({})
function nestedArchivePage(row: { id: number; archives: ArchiveRow[] }): number {
  return clampPage(nestedArchivePages[row.id] ?? 1, row.archives.length, pageSize.value)
}
function nestedArchiveRows(row: { id: number; archives: ArchiveRow[] }): ArchiveRow[] {
  return slicePage(row.archives, nestedArchivePage(row), pageSize.value)
}

/**
 * Phase 277（2026-12-03 用户口径）：「有的教研室做全部档案，有的只做一部分」。
 *
 * `annualScopes[deptId]`：`all=true` → 该室做全部末级栏目（老口径）；
 * `all=false` + `ids` → 只做勾中的那些。没建的室按 `all=true` 兜底。
 */
const { startYear: currentYearStart, load: loadCurrentYear } = useCurrentAcademicYear()
const annualCategories = ref<AnnualTaskCategory[]>([])
const annualScopes = reactive<Record<number, { all: boolean; ids: number[] }>>({})

function scopeOf(deptId: number): { all: boolean; ids: number[] } {
  if (!annualScopes[deptId]) annualScopes[deptId] = { all: true, ids: [] }
  return annualScopes[deptId]
}

function onToggleAllScopes(deptId: number, all: boolean): void {
  const scope = scopeOf(deptId)
  scope.all = all
  if (all) scope.ids = []
}

/**
 * Phase 341（2026-12-05 用户口径）：「新增一个教研室模版按钮，功能是分配除去
 * 47、55、56、57、68、20、21、60、61、63 之后的所有表格，实现快速分配」。
 *
 * 规则本体在 `utils/annualTaskRoomTemplate.ts`（纯函数，可单测）：排除的是**院系通用、
 * 不由教研室承担**的表 —— 实验（实习）/ 实习基地 / 学生奖惩 / 教学投入 / 教学设备 /
 * 实验室 / 毕业生反馈；按**表号主号**匹配，`T21-1`、`T21-2` 一起排除。
 */
const roomTemplateCategoryIds = computed(() =>
  filterRoomTemplateCategories(annualCategories.value).map((category) => category.id),
)

/**
 * 一键套模版：**每个已选教研室**都切成「自定义」并勾上模版栏目，然后重算预览。
 * 逐个室都套（而不是只套第一个）—— 学年任务通常全院一起发，逐室点一遍没有意义。
 */
function applyRoomTemplate(): void {
  if (!annualCategories.value.length) {
    void loadAnnualCategories().then(() => {
      if (annualCategories.value.length) applyRoomTemplate()
    })
    return
  }
  const ids = [...roomTemplateCategoryIds.value]
  for (const room of annualSelectedRooms.value) {
    const scope = scopeOf(room.id)
    scope.all = false
    scope.ids = [...ids]
  }
  void refreshAnnualPreview()
}

/** 勾了「下发教研室」的那些室（栏目范围只对它们有意义）。 */
const annualSelectedRooms = computed(() => rooms.value.filter((room) => annualDeptIds.value.includes(room.id)))

/** 组装 `{department_id: [category_id…]}` —— 只带"自定义"的室；全选的室不传（后端按全部）。 */
function annualCategoryScope(): Record<number, number[]> | undefined {
  const scope: Record<number, number[]> = {}
  for (const room of annualSelectedRooms.value) {
    const item = scopeOf(room.id)
    if (!item.all) scope[room.id] = [...item.ids]
  }
  return Object.keys(scope).length ? scope : undefined
}

/** 自定义但一个栏目都没选 → 拦下来（不然那个室会一条都不铺）。 */
function hasEmptyScope(): boolean {
  return annualSelectedRooms.value.some((room) => {
    const item = scopeOf(room.id)
    return !item.all && item.ids.length === 0
  })
}

/** 项目下发与学年任务都要求「学院范围」，判据同源。 */
const canPublishAnnualTask = computed(
  () =>
    authStore.hasPermission('archive:create') &&
    (authStore.dataScope === 'COLLEGE' || authStore.profile.isSuper),
)

async function openAnnualTask(): Promise<void> {
  annualVisible.value = true
  void loadAnnualCategories()
  // Phase 277：默认**当前学年**（与「当期档案」同源），别让院系负责人一开弹窗就落在上一学年。
  // ⚠️ 必须 `await`：当前学年是异步拉的，先赋值会读到空值 → 落回 `form.year`（上一学年）。
  await loadCurrentYear()
  annualYear.value = currentYearStart.value || new Date().getFullYear()
  // 默认全选本院教研室 —— 学年任务是「全院一盘棋」，逐室勾选是例外
  annualTargetIds.value = annualTargetOptions.value.map((item) => item.id)
  void refreshAnnualPreview()
}

/** 栏目清单只拉一次（81 条，给「自定义栏目」下拉用）。 */
async function loadAnnualCategories(): Promise<void> {
  if (annualCategories.value.length) return
  try {
    annualCategories.value = await fetchAnnualTaskCategories()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '栏目清单加载失败')
  }
}

/**
 * 删除学年档案任务（Phase 302）：只删**本学年、学年任务铺的、还没人填过**的草稿。
 *
 * 用户选的口径是「只删未填报的草稿」——已填 / 已提交 / 已归档一条不动，
 * 而且后端是软删（可在档案中心「已删除」里找回）。
 */
async function onPurgeAnnualTask(): Promise<void> {
  // ⚠️ 当前学年是异步拉的，不 await 会读到空值、回退成「去年」（实测会去删 2026 学年 → 一份都没有）
  await loadCurrentYear()
  const year = currentYearStart.value || annualYear.value
  // 先算一遍（dry-run）：把"这次会删多少、留多少"摆出来再确认，别让人盲点
  let preview: { deleted: number; kept: number }
  try {
    preview = await purgeAnnualTaskDrafts(year, true)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '统计失败')
    return
  }
  if (!preview.deleted) {
    ElMessage.info(
      preview.kept
        ? `${year} 学年没有可删的草稿（${preview.kept} 份有填报痕迹已保留）`
        : `${year} 学年没有学年任务草稿`,
    )
    return
  }
  try {
    await ElMessageBox.confirm(
      `将删除 ${year} 学年的 ${preview.deleted} 份未填报草稿` +
        (preview.kept ? `（另有 ${preview.kept} 份有填报痕迹会保留）` : '') +
        '。\n范围包含「院系本身和各教研室」；删除是软删，可在「档案中心 → 已删除」里还原。',
      '删除学年档案任务',
      { type: 'warning', confirmButtonText: '删除草稿', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const result = await purgeAnnualTaskDrafts(year)
    if (result.deleted) {
      ElMessage.success(`已删除 ${result.deleted} 份未填报草稿${result.kept ? `，${result.kept} 份有填报痕迹已保留` : ''}`)
    } else {
      ElMessage.info(`没有可删的草稿${result.kept ? `（${result.kept} 份有填报痕迹已保留）` : ''}`)
    }
    await loadProgress()
    emitDotState()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

async function refreshAnnualPreview(): Promise<void> {
  if (hasEmptyScope()) {
    // 自定义但没勾栏目 → 不预览（否则那个室会显示 0 项，容易误确认）
    annualPreview.value = null
    return
  }
  annualLoading.value = true
  try {
    annualPreview.value = await previewAnnualTask(
      annualYear.value,
      annualDeptIds.value,
      annualIncludeCollege.value,
      annualCategoryScope(),
    )
  } catch (err) {
    annualPreview.value = null
    notifyError(err instanceof Error ? err.message : '盘点失败')
  } finally {
    annualLoading.value = false
  }
}

async function submitAnnualTask(): Promise<void> {
  if (hasEmptyScope()) {
    ElMessage.warning('「自定义」的教研室至少要选一个栏目')
    return
  }
  annualPublishing.value = true
  try {
    // Phase 312：档案已经齐全时，这个按钮的语义是「**指定维护部门**」——
    // 把这些档案的负责人改派到本次选中的对象（只动草稿，已提交/已归档不碰）。
    const onlyReassign = annualPreview.value?.missing === 0
    const result = await publishAnnualTask(
      annualYear.value,
      annualDeptIds.value,
      annualIncludeCollege.value,
      annualCategoryScope(),
      { reassignExisting: onlyReassign },
    )
    ElMessage.success(
      onlyReassign
        ? `已把 ${result.created} 项档案的负责人指定给所选部门`
        : result.created
          ? `已发布 ${result.year} 学年档案任务：新建 ${result.created} 项，已有 ${result.skipped} 项`
          : `${result.year} 学年任务已齐全（${result.skipped} 项），无需新建`,
    )
    annualResult.value = result
    annualVisible.value = false
    await loadProgress()
    emitDotState()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '发布失败')
  } finally {
    annualPublishing.value = false
  }
}

/**
 * 实时刷新入口（Phase 59）：项目中心收到实时事件时调它重拉「项目进度」。
 * 只重拉数据、不重建组件，因此不会关掉正在打开的弹窗。
 */
function reload(): void {
  void loadProgress()
}

onMounted(() => {
  void loadRooms()
  void loadProgress()
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, emitDotState })
</script>

<template>
  <div class="college-project">
    <!-- ------------------------------------------------------------ 项目进度 -->
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="list-head">
          <span>项目进度（本院）</span>
          <div class="list-tools">
            <!--
              Phase 226：**院系负责人**每年在这里发布一学年档案任务（整年条目铺成各室草稿档案）。
              Phase 302（2026-12-04 用户口径）：这个动作排在「项目下发」**前面**，并配一个「删除学年档案任务」。
            -->
            <el-button
              v-if="canPublishAnnualTask"
              type="primary"
              @click="openAnnualTask"
            >
              发布学年档案任务
            </el-button>
            <el-button v-if="canPublishAnnualTask" plain type="danger" @click="onPurgeAnnualTask">
              删除学年档案任务
            </el-button>
            <!-- Phase 324（2026-12-04 用户口径）：「项目下发」整体下线，
                 下发统一走「发布学年档案任务」（选对象 + 栏目范围，一次铺完）。 -->
            <el-input
              v-model="keyword"
              class="kw"
              clearable
              placeholder="项目名关键字"
              @keyup.enter="loadProgress"
            />
            <el-button @click="loadProgress">刷新</el-button>
          </div>
        </div>
      </template>
      <!--
        Phase 180：表格 → 紧凑卡片（与档案中心 / 维护档案同一套 `ArchiveCompactRow`）。
        只换展示形态：操作按钮的判据、顺序、点击结果与改前的操作列**逐字一致**。
      -->
      <div v-loading="loading" class="card-list">
        <ArchiveCompactRow
          v-for="row in projects"
          :key="row.archive_id"
          :name="row.title"
          :status-text="statusMeta(row).label"
          :status-tag="statusMeta(row).tag"
          :meta-items="cardMeta(row)"
          :clickable="false"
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
            <el-button
              v-if="isProjectEditable(row)"
              link
              size="small"
              type="danger"
              @click="onCancel(row)"
            >
              撤销
            </el-button>
            
            <el-button
              v-else-if="
                row.project_status === 'submitted' &&
                reviewArchiveIdSet.has(Number(row.archive_id))
              "
              link
              size="small"
              type="primary"
              @click="emit('go-review')"
            >
              去审核
            </el-button>
            <el-tag v-else-if="row.project_status === 'submitted'" size="small" type="warning">
              待审核
            </el-tag>
          </template>
        </ArchiveCompactRow>
        <p v-if="!loading && !projects.length" class="empty-hint">暂无项目</p>
      </div>

      <!--
        Phase 309（2026-12-04 用户口径）：把**本学年所有已添加的档案**列出来 ——
        项目进度只读 project 表，学年任务铺出来的档案不在其中，列表会显示「暂无项目」。
      -->
      <div v-if="yearArchiveTotal" class="year-archives">
        <div class="year-archives-head">
          <span>本学年各部门档案数（合计 {{ yearArchiveTotal }} 条；职能部门行为院系档案的维护分工，与「医学信息学系」行有重叠）</span>
          <el-button link type="primary" size="small" @click="goArchiveCenter">
            去档案中心查看
          </el-button>
        </div>
        <div class="dept-toolbar">
          <el-input
            v-model="deptKeyword"
            clearable
            size="small"
            placeholder="搜索部门"
            style="width: 220px"
          />
        </div>
        <el-table
          :data="deptPageRows"
          size="small"
          border
          row-key="id"
          :expand-row-keys="expandedDeptIds"
          @sort-change="onDeptSortChange"
        >
          <!-- Phase 323：展开行 = 这个部门承担的具体档案 -->
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="dept-detail">
                <p v-if="!row.archives.length" class="dept-detail-empty">该部门本学年暂无档案</p>
                <el-table v-else :data="nestedArchiveRows(row)" size="small" border>
                  <el-table-column label="档案名称" min-width="260" show-overflow-tooltip>
                    <template #default="{ row: archive }">{{ archive.name }}</template>
                  </el-table-column>
                  <el-table-column label="负责人" width="140">
                    <template #default="{ row: archive }">{{ archive.responsible_name ?? '—' }}</template>
                  </el-table-column>
                  <el-table-column label="状态" width="110">
                    <template #default="{ row: archive }">
                      <el-tag size="small" effect="plain">
                        {{ ARCHIVE_STATUS_LABELS[archive.status] ?? archive.status }}
                      </el-tag>
                    </template>
                  </el-table-column>
                </el-table>
                <TablePager
                  v-if="row.archives.length"
                  :page="nestedArchivePage(row)"
                  :total="row.archives.length"
                  @update:page="nestedArchivePages[row.id] = $event"
                />
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="name" label="部门" min-width="220" sortable="custom">
            <template #default="{ row }">
              {{ row.name }}
              <el-tag v-if="row.kind === 'FUNCTIONAL'" size="small" type="warning" style="margin-left: 6px">
                职能部门
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="total" label="档案数" width="100" align="right" sortable="custom" />
          <el-table-column prop="draft" label="草稿" width="90" align="right" sortable="custom" />
          <el-table-column prop="reviewing" label="待审/审核中" width="120" align="right" sortable="custom" />
          <el-table-column prop="archived" label="已归档" width="90" align="right" sortable="custom" />
          <el-table-column label="操作" width="90" align="center">
            <template #default="{ row }">
              <el-button link type="primary" @click="toggleDeptExpand(row.id)">详细</el-button>
            </template>
          </el-table-column>
        </el-table>
        <TablePager v-model:page="deptPage" :total="filteredDeptRows.length" />
      </div>

      <!--
        Phase 306（2026-12-04 用户口径）：发布学年任务之后，在列表下面显示一张**结果统计表**，
        逐目标列「条目数 / 已有 / 本次新建」，并明确写出"发布成功"。
      -->
      <div v-if="annualResult" class="annual-result">
        <div class="annual-result-head">
          <el-tag type="success" size="small" effect="dark">发布成功</el-tag>
          <span class="annual-result-title">
            {{ annualResult.year }} 学年档案任务：共 {{ annualResult.total }} 项 ·
            本次新建 {{ annualResult.created }} 项 · 已有 {{ annualResult.skipped }} 项
          </span>
          <el-button link type="primary" size="small" @click="annualResult = null">收起</el-button>
        </div>
        <el-table :data="annualResultPageRows" size="small" border>
          <el-table-column label="下发对象" min-width="180">
            <template #default="{ row }">
              {{ row.department_name }}
              <el-tag v-if="row.is_college" size="small" type="info" style="margin-left: 6px">院系</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="total" label="条目数" width="100" align="right" />
          <el-table-column prop="existing" label="已有" width="100" align="right" />
          <el-table-column label="本次新建" width="110" align="right">
            <template #default="{ row }">
              <span :class="{ 'is-created': row.created > 0 }">{{ row.created ?? 0 }}</span>
            </template>
          </el-table-column>
        </el-table>
        <TablePager
          v-model:page="annualResultPage"
          :total="annualResult.targets.length"
        />
      </div>
    </el-card>

    <!-- Phase 324：「项目下发」弹窗已下线（统一走学年任务） -->

    <!--
      Phase 226：发布学年档案任务。
      先说清「每个室共 N 项 / 已有 M / 将新建 N-M」再让点确认 —— 幂等由后端保证，
      但院系负责人需要看到这一次点下去到底会动多少数据。
    -->
    <AppFormDialog v-model="annualVisible" title="发布学年档案任务" width="720px">
      <el-form label-width="96px">
        <el-form-item label="学年">
          <el-input-number
            v-model="annualYear"
            :min="2000"
            :max="2100"
            controls-position="right"
            @change="refreshAnnualPreview()"
          />
        </el-form-item>
        <!-- Phase 301：下发对象 = 院系本身 + 各教研室（同一个下拉里选） -->
        <el-form-item label="下发对象">
          <el-select
            v-model="annualTargetIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            placeholder="默认本院全部（院系 + 各教研室）"
            style="width: 100%"
            @change="refreshAnnualPreview()"
          >
            <el-option
              v-for="item in annualTargetOptions"
              :key="`annual-${item.id}`"
              :label="item.name"
              :value="item.id"
            >
              <span>{{ item.name }}</span>
              <el-tag v-if="item.isCollege" size="small" type="info" style="margin-left: 8px">院系</el-tag>
              <el-tag
                v-else-if="item.isFunctional"
                size="small"
                type="warning"
                style="margin-left: 8px"
              >
                职能部门
              </el-tag>
            </el-option>
          </el-select>
        </el-form-item>
        <!-- Phase 277：逐教研室选栏目 —— 有的室做全部，有的室只做一部分 -->
        <el-form-item label="栏目范围">
          <div class="annual-scope">
            <!-- Phase 341：一键套「教研室模版」（排除院系通用表，见 ROOM_TEMPLATE_EXCLUDED_TABLES） -->
            <div class="annual-scope-toolbar">
              <el-tooltip
                placement="top"
                :content="`勾选除 ${ROOM_TEMPLATE_EXCLUDED_TABLES.join('、')} 号表之外的全部表格`"
              >
                <el-button size="small" plain type="primary" @click="applyRoomTemplate">
                  教研室模版
                </el-button>
              </el-tooltip>
            </div>
            <div
              v-for="room in annualSelectedRooms"
              :key="`scope-${room.id}`"
              class="annual-scope-row"
            >
              <span class="annual-scope-name">{{ room.name }}</span>
              <el-switch
                :model-value="scopeOf(room.id).all"
                active-text="全部"
                inactive-text="自定义"
                @change="onToggleAllScopes(room.id, Boolean($event))"
              />
              <el-select
                v-if="!scopeOf(room.id).all"
                v-model="scopeOf(room.id).ids"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                placeholder="选择这个室要做的栏目"
                class="annual-scope-select"
                @change="refreshAnnualPreview()"
              >
                <el-option
                  v-for="category in annualCategories"
                  :key="`cat-${category.id}`"
                  :label="`${category.code ?? ''} ${category.name ?? ''}`.trim()"
                  :value="category.id"
                />
              </el-select>
              <span v-else class="annual-tip">
                全部 {{ annualCategories.length || 81 }} 项
              </span>
            </div>
            <span v-if="!annualSelectedRooms.length" class="annual-tip">先选要下发的教研室</span>
          </div>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="annualPreview"
        type="info"
        :closable="false"
        show-icon
        :title="`${annualPreview.year} 学年：共 ${annualPreview.total} 项 · 已有 ${annualPreview.existing} · 本次新建 ${annualPreview.missing}`"
      />
      <el-skeleton v-else :rows="3" animated />

      <el-table
        v-if="annualPreview"
        :data="annualPreviewPageRows"
        size="small"
        class="annual-table"
        max-height="240"
      >
        <el-table-column prop="department_name" label="下发对象" min-width="160">
          <template #default="{ row }">
            {{ row.department_name }}
            <el-tag v-if="row.is_college" size="small" type="info">院系</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total" label="条目录数" width="90" align="right" />
        <el-table-column prop="existing" label="已有" width="80" align="right" />
        <el-table-column prop="missing" label="将新建" width="90" align="right">
          <template #default="{ row }">
            <b>{{ row.missing }}</b>
          </template>
        </el-table-column>
      </el-table>
      <TablePager
        v-if="annualPreview"
        v-model:page="annualPreviewPage"
        :total="annualPreview.targets.length"
      />

      <template #footer>
        <el-button @click="annualVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="annualPublishing || annualLoading"
          :disabled="!annualPreview"
          @click="submitAnnualTask()"
        >
          {{ annualPreview && annualPreview.missing === 0 ? '指定给所选部门' : '发布任务' }}
        </el-button>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>
/* Phase 323：部门汇总的展开行 */
.dept-detail {
  padding: 8px 12px;
  background: var(--el-fill-color-lighter);
}

.dept-detail-empty {
  margin: 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 309：本学年已添加档案 */
.year-archives {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--el-border-color-lighter);
}

.year-archives-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}

/* Phase 306：发布结果统计表 */
.annual-result {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--el-border-color-lighter);
}

.annual-result-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.annual-result-title {
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.annual-result .is-created {
  color: var(--el-color-primary);
  font-weight: 600;
}

/* Phase 277：逐教研室栏目范围 */
.annual-scope {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.annual-scope-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

/* Phase 341：「教研室模版」按钮独占一行，不挤在某个教研室那一行里 */
.annual-scope-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.annual-scope-name {
  width: 140px;
  font-size: 13px;
  color: var(--el-text-color-regular);
  flex-shrink: 0;
}

.annual-scope-select {
  flex: 1;
  min-width: 0;
}

.dispatch-form {
  max-width: 760px;
}

.wide {
  width: 100%;
}

.term-select {
  width: 120px;
  margin-left: 8px;
}

.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.list-tools {
  display: flex;
  gap: 8px;
}

.kw {
  width: 200px;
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

.dispatch-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

/* Phase 226：学年任务弹窗 */
.annual-tip {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.annual-table {
  margin-top: 10px;
}

/* Phase 348：部门总表搜索条 */
.dept-toolbar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}
</style>
