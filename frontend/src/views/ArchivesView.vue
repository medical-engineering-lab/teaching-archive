<script setup lang="ts">
/**
 * Phase 159：显式声明组件 name —— `MainLayout` 的 `<keep-alive :include>` 依赖它。
 * `<script setup>` 默认按文件名推断，但**推断不可靠**（构建配置一变就静默失效），
 * 写死一行比事后查「为什么缓存没生效」便宜得多。
 */
defineOptions({ name: 'ArchivesView' })
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  searchArchives,
  checkArchiveNo,
  createArchive,
  restoreArchive,
  batchDeleteArchives,
  batchPurgeArchives,
  purgeArchive,
  exportArchives,
  type ArchiveQuery,
  type ArchiveRow,
  ARCHIVE_SOURCES,
  archiveSourceLabel,
} from '@/api/archives'
import { listForms, type FormDef } from '@/api/forms'
import { fetchCategoryTree, type CategoryNode } from '@/api/business'
import { listColleges, listRooms, type OrgNode } from '@/api/organization'
import { saveBlob, fileNameFromHeader } from '@/utils/download'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import {
  // Phase 130 §A5：带「修改中」标注的版本 —— 列表状态列显式显示「已归档 · 修改中」。
  archiveStatusTagWithAmend as statusTag,
  archiveStatusTextWithAmend as statusText,
} from '@/utils/archiveStatus'
import { batchDownloadArchives } from '@/api/files'
import { useAuthStore } from '@/stores/auth'
// Phase 29 第 2 轮：教师版档案中心（三页签：待维护 / 已提交 / 已归档）
import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'
// Phase 66：详情页拆成独立页壳（顶部 [主操作][更多] + 页签），本视图退回成**纯列表页**
import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import type { ArchiveTabKey } from '@/utils/archiveActions'
// Phase 168：卡片「下载 / 删除」的执行体 —— 与教师端**同一份**（不再各写一套文案）
import { downloadArchiveBundleToFile } from '@/utils/archiveDownload'
import UserSelect from '@/components/UserSelect.vue'
import { notifyError } from '@/utils/notify'
import { deleteArchiveWithConfirm } from '@/utils/archiveDelete'
import { nextPageAfterRefresh } from '@/utils/archivePagination'
// Phase 161：实时订阅 / 标脏 / TTL / 合并刷新统一由查询层接管（本页不再自己 onRealtime）
import {
  defineRealtimeAction,
  defineRealtimeQuery,
  uniqueQueryKey,
} from '@/utils/realtimeQueries'
import AppFormDialog from '@/components/AppFormDialog.vue'

const authStore = useAuthStore()

/**
 * Phase 29 第 2 轮：教师看的是「我待维护 / 已提交 / 已归档」（原独立「我的档案」已并入这里）；
 * 其余角色（超管 / 学院 / 教研室）仍是全量档案中心。
 */
const isTeacher = computed(() => authStore.roles.includes('TEACHER'))
const router = useRouter()
const route = useRoute()

/**
 * Phase 35：教师「手动上传」入口 —— 菜单项 `/archives?manual=1` 与档案中心顶部按钮
 * 都指向同一个「上传档案」弹窗（本文件根级唯一的那一个，教师 / 非教师共用）。
 */

const rows = ref<ArchiveRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const categories = ref<CategoryNode[]>([])
const colleges = ref<OrgNode[]>([])
const allRooms = ref<OrgNode[]>([])

/**
 * Phase 31：档案状态收口——只有 草稿 / 审核中 / 已归档 / 已撤销，
 * 不存在「待归档」「未归档」状态；它们只是派生筛选口径。
 *
 * Phase 164：`void` 的中文文案统一改叫「已撤销」（项目档案撤销仍在用这个状态值）。
 *
 * Phase 205：`rejected` 不再是状态值，也不再出现在管理端筛选项里。
 * 退回后档案落 `draft`（首次提交）或 `archived`（删除 / 修改申请），
 * 用户从审核记录与通知辨认退回原因，不再把审核结论伪装成第五种状态。
 */
/**
 * 状态文案 / 色值与转换状态文案统一走 `utils/archiveStatus.ts` / `utils/conversion.ts`
 * （Phase 66 起列表页与详情页共用同一份，不再各写一套）。
 */

const filters = reactive<ArchiveQuery>({ keyword: '', category_id: undefined, year: undefined })

/**
 * 高级搜索：后端已支持但未在主筛选区暴露的条件。
 *
 * Phase 164（用户 2026-10-19 裁决）：**按角色精简**。
 *
 * ```text
 * 超管    学院 / 教研室 / 负责人 / 状态 / 档案类型 / 来源 / 含已删除   （7）
 * 学院    教研室 / 负责人 / 状态 / 档案类型 / 来源 / 含已删除          （6）
 * 教研室  负责人 / 状态 / 档案类型 / 来源                              （4）
 * 教师    不显示高级搜索
 * ```
 *
 * 下线的五项（上传人 / 文件类型 / 转换 / 创建起 / 创建止）+ 排序：它们的判据
 * 与「这个档案归谁、什么状态」无关 —— 上传人换组织就失效、文件类型是档案内部的
 * 细节、转换状态是产物阶段、创建时间区间几乎没人按它找档案。留着只会让筛选栏
 * 变成一排没人用的下拉，还把 `listQuery.load` 与 `onExport` 的入参搅得更难对齐。
 *
 * `include_deleted` 保留字段但按角色控可见：教研室不给（后端对它本来就 403）。
 */
const advanced = reactive({
  college_id: undefined as number | undefined,
  department_id: undefined as number | undefined,
  responsible_user_id: undefined as number | undefined,
  status: 'archived',
  source: '',
  archive_type: '',
  include_deleted: false,
})
const advancedOpen = ref(false)

/**
 * Phase 164：**已删除**的可见范围 —— 与后端 `_deleted_visibility_allowed` 同口径。
 *
 * 后端只放 ALL / COLLEGE / 超管；教研室直连 `include_deleted=true` 仍 403。
 * 前端在这里收一道，避免「筛了却被拒」那种点了才报错的死路。
 */
const canSeeDeleted = computed(
  () =>
    authStore.profile.isSuper ||
    authStore.dataScope === 'ALL' ||
    authStore.dataScope === 'COLLEGE',
)

/** 超管才给「学院」筛选（其余角色的学院/教研室由后端按数据范围收窄）。 */
const canFilterCollege = computed(() => authStore.profile.isSuper)

/** 超管 + 学院管理员给「教研室」筛选。 */
const canFilterDepartment = computed(
  () => authStore.profile.isSuper || authStore.dataScope === 'COLLEGE',
)

/**
 * Phase 164：**筛选选项**按角色算一份，模板只读它 —— 不在模板里散写 `v-if`。
 *
 * 顺序即渲染顺序（与 §1 角色矩阵一致）；`showAdvanced` 为 false 时连入口都不给。
 */
const advancedFields = computed(() => [
  { key: 'college', label: '学院', visible: canFilterCollege.value },
  { key: 'department', label: '教研室', visible: canFilterDepartment.value },
  { key: 'responsible', label: '负责人', visible: true },
  { key: 'status', label: '状态', visible: true },
  { key: 'archive_type', label: '档案类型', visible: true },
  { key: 'source', label: '来源', visible: true },
  { key: 'include_deleted', label: '含已删除', visible: canSeeDeleted.value },
])

/** 教师端走 `TeacherArchiveTabs`，本来就没有筛选栏；这里再兜一道。 */
const showAdvanced = computed(() => !isTeacher.value)

function showField(key: string): boolean {
  return advancedFields.value.some((f) => f.key === key && f.visible)
}

/**
 * Phase 189：教研管理员没有可见的组织筛选，但账号本身固定属于一个教研室。
 * 负责人候选范围按数据范围统一推导，不按角色名特判。
 */
const fixedDepartmentId = computed<number | null>(() =>
  authStore.dataScope === 'DEPARTMENT'
    ? (authStore.profile.departmentId ?? null)
    : null,
)

/** 负责人候选实际使用的教研室：可见筛选优先，其次使用登录态固定教研室。 */
const responsibleDepartmentId = computed<number | null>(() =>
  advanced.department_id ?? fixedDepartmentId.value ?? null,
)

/** 负责人候选实际使用的学院：选中教研室后不再按学院兜底。 */
const responsibleCollegeId = computed<number | null>(() =>
  advanced.department_id ? null : (advanced.college_id ?? null),
)

/** 至少存在一个负责人候选组织范围。 */
const orgReady = computed(() =>
  Boolean(responsibleDepartmentId.value || responsibleCollegeId.value),
)

/** Phase 145/189：负责人下拉占位按实际候选范围分三档。 */
const personPlaceholder = computed(() =>
  responsibleDepartmentId.value
    ? '搜索本教研室人员'
    : responsibleCollegeId.value
      ? '搜索本院人员（建议先选教研室）'
      : '请先选择学院 / 教研室',
)

watch(
  () => advanced.status,
  (value) => {
    // Phase 164：`deleted` 只有能看已删除的角色才选得到；其余角色即使残留该值也不连带打开开关
    if (value === 'deleted' && canSeeDeleted.value) advanced.include_deleted = true
  },
)

/**
 * Phase 145：级联语义「学院 → 教研室 → 人」——组织一变，已选的人就不在新候选范围内，**清空**。
 *
 * 只依赖 `college_id` / `department_id` 两个字段（不挂 status 等无关条件，避免改状态误清人）。
 */
watch(
  () => [advanced.college_id, advanced.department_id],
  () => {
    advanced.responsible_user_id = undefined
  },
)

function resetFilters(): void {
  filters.keyword = ''
  filters.category_id = undefined
  filters.year = undefined
  Object.assign(advanced, {
    college_id: undefined,
    department_id: undefined,
    responsible_user_id: undefined,
    status: 'archived',
    source: '',
    archive_type: '',
    include_deleted: false,
  })
}

/**
 * Phase 164：**列表与导出共用的唯一查询体**。
 *
 * 旧写法两处各拼一份，结果列表有 `archive_type` 而导出没有、列表有
 * `created_from/to` 而导出接口又不支持 —— 「筛了但导出没筛」，用户拿到的是
 * 另一份数据且看不出来。现在两处都调 `currentQuery()`。
 *
 * 两处兜底（都在「角色看不到」时生效）：
 * - `include_deleted`：看不到已删除的角色一律不传 true；
 * - `status='deleted'`：同样不传，避免教研直连 403。
 */
function currentQuery(): ArchiveQuery {
  return {
    keyword: filters.keyword || undefined,
    category_id: filters.category_id || undefined,
    year: filters.year || undefined,
    college_id: canFilterCollege.value ? advanced.college_id : undefined,
    department_id: canFilterDepartment.value ? advanced.department_id : undefined,
    responsible_user_id: advanced.responsible_user_id,
    status:
      advanced.status === 'deleted' && !canSeeDeleted.value
        ? undefined
        : advanced.status || undefined,
    archive_type: advanced.archive_type || undefined,
    source: advanced.source || undefined,
    include_deleted: canSeeDeleted.value
      ? advanced.include_deleted || advanced.status === 'deleted'
        ? true
        : undefined
      : undefined,
  }
}

// ------------------------------ 列表 ---------------------------------- //
/**
 * Phase 161：列表数据收进查询层（主题 → 标脏 → 在屏才刷 → TTL 30 秒）。
 *
 * ```text
 * 旧写法                     问题
 * ------------------------  --------------------------------------------------
 * 各自 onRealtime('archives')  教师端分支整块没订阅；事件来了列表不动
 * await load() 之后再订阅       启动窗口里的事件丢
 * 切回 keep-alive 页签不拉      点回来还是旧数据
 * 没有 requestSeq             慢的老请求回来把新筛选结果覆盖掉
 * ```
 *
 * `load` 只**发请求**，落地在 `apply` 里 —— 查询层用它自己的 `seq` 护住「只认最后一次」，
 * 失败不改已有数据（后台刷新不闪空态）。
 */
const FRESH_TTL_MS = 30_000

interface ArchivePagePayload {
  items: ArchiveRow[]
  total: number
}

const listQuery = defineRealtimeQuery<ArchivePagePayload>(uniqueQueryKey('archives:admin-list'), {
  topics: ['archives'],
  ttlMs: FRESH_TTL_MS,
  load: () =>
    searchArchives({
      // Phase 164：列表与导出同一份查询体（`currentQuery()`），不再各拼一套
      ...currentQuery(),
      page: page.value,
      page_size: pageSize.value,
    }),
  apply: (payload) => {
    rows.value = payload.items
    total.value = payload.total
    // Phase 152：列表数据换了 → 清空勾选（与原宽表「数据变化即清空 selection」一致）
    selection.value = []
  },
  onError: (err) => notifyError(err instanceof Error ? err.message : '加载档案失败'),
})

/**
 * 列表加载（保留原签名：调用点很多）。
 *
 * `keepLoading` = 后台刷新（不闪整页 loading 遮罩，用户可能正在看表 / 翻页）；
 * 参数（筛选 / 翻页）一变就 `force`：上一笔还在飞也要发新的，旧的回来按序号丢弃。
 */
async function load(options?: { keepLoading?: boolean }): Promise<void> {
  await listQuery.refresh({
    background: options?.keepLoading ?? listQuery.ready.value,
    force: true,
  })
}

/** 首次加载中才盖遮罩（后台刷新保留旧数据，不闪空态）。 */
const loading = listQuery.loading

// Phase 35：/archives?manual=1（教师菜单「手动上传」）进入即开弹窗，随后清掉 query 避免重复弹窗
watch(
  () => route.query.manual,
  (value) => {
    if (value !== '1' && value !== 'true') return
    void openUpload()
    void router.replace({ path: '/archives' })
  },
  { immediate: true },
)

// ------------------------------------------------------ 实时刷新（Phase 161）
/**
 * 档案中心实时更新：服务端只推「变更信号」（topic `archives`：建档/提交/审核/删除/恢复/
 * 版本/附件；topic `review-grants`：谁有审核权变了 → 详情里的「提交后是否送审」要重算）。
 *
 * ```text
 * 管理端  列表   ← 查询层（topics: archives + review-grants，TTL 30s）
 *         详情   ← 动作查询（只重拉抽屉当前页签的数据，Phase 66 §4.2）
 * 教师端  列表   ← TeacherArchiveTabs 自己的查询（**单一数据源**，父级不重复拉）
 *         详情   ← 同一个动作查询（requires_review / 提交按钮文案会跟着变）
 * ```
 */
async function refreshOpenDetail(): Promise<void> {
  // Phase 66：详情数据由详情抽屉自己持有，并按其当前页签刷新
  await drawerRef.value?.refresh()
}

/**
 * 教师端三页签面板的句柄（Phase 161）。
 *
 * 父级要能在「切页签 / 从 keep-alive 回来 / 深链 `?tab=archived`」时驱动它，而不是自己
 * 再拉一遍教师列表 —— 数据源只有一份（面板自己），父级只下指令。
 */
const teacherTabsRef = ref<{
  reload: () => void
  setTab: (tab: string) => void
  refreshDot: () => void
  refreshIfStale: () => Promise<void>
} | null>(null)

/** 打开中的详情抽屉：档案或审核授权一变就按它的当前页签重拉。 */
const detailAction = defineRealtimeAction(uniqueQueryKey('archives:open-detail'), {
  topics: ['archives', 'review-grants'],
  ttlMs: FRESH_TTL_MS,
  run: refreshOpenDetail,
})

/**
 * 刷新列表：静默重拉（不闪 loading）。若结果为空且不在第 1 页（例如最后一页的
 * 档案被删/被撤回），**只回退一页**再拉 —— 否则用户会停在空页上（不递归，见纯函数单测）。
 */
async function refreshList(): Promise<void> {
  await load({ keepLoading: true })
  const fallback = nextPageAfterRefresh(rows.value.length, page.value)
  if (fallback !== null) {
    page.value = fallback
    await load({ keepLoading: true })
  }
}

/**
 * Phase 161：深链 `/archives?archive_id=…`（通知点进来的那条路）。
 *
 * 旧实现只在 `onMounted` 读一次 —— 已经在档案中心时再点一条通知
 * （同路由、只变 query）组件不重建，**详情不会打开**，用户以为通知坏了。
 */
watch(
  // 不能只盯 archive_id：从填报页回来时 query 仍是同一个 archive_id，
  // 只改 path（/forms/instances/... → /archives）不会触发旧的 watch，
  // 抽屉就停在关闭状态。path 必须一起进依赖。
  () => [route.path, route.query.archive_id, route.query.tab] as const,
  ([path, value, tab]) => {
    if (path !== '/archives') return
    const archiveId = Number(value ?? 0)
    if (!archiveId) return
    void openDetailById(
      archiveId,
      typeof tab === 'string' ? (tab as ArchiveTabKey) : undefined,
    )
  },
)

/**
 * 管理端 `?tab=` → 状态筛选。
 *
 * 教师端的三个页签由 `TeacherArchiveTabs.setTab` 接管（pending / submitted / archived），
 * 管理端没有「页签」，只有状态筛选，所以这里做一次显式映射 —— **不要**猜，未知值不动作。
 */
const ADMIN_TAB_STATUS: Record<string, string> = {
  pending: 'draft',
  draft: 'draft',
  submitted: 'submitted',
  archived: 'archived',
  deleted: 'deleted',
}

watch(
  () => route.query.tab,
  (value) => {
    const tab = typeof value === 'string' ? value : ''
    if (!tab) return
    if (isTeacher.value) {
      teacherTabsRef.value?.setTab(tab)
      return
    }
    const status = ADMIN_TAB_STATUS[tab]
    if (!status || advanced.status === status) return
    advanced.status = status
    void load({ keepLoading: true })
  },
)

/**
 * 冷启动时 `watch` 不会跑：`?tab=` 必须在这里再应用一次。
 * 教师端交给 TeacherArchiveTabs.setTab；管理端映射到状态筛选。
 */
async function applyInitialRouteTab(tab: string | undefined): Promise<void> {
  if (!tab) return
  if (isTeacher.value) {
    // 子组件先挂载，父级 onMounted 时 ref 已就绪；nextTick 兜一层
    await nextTick()
    teacherTabsRef.value?.setTab(tab)
    return
  }
  const status = ADMIN_TAB_STATUS[tab]
  if (status) advanced.status = status
}

onMounted(async () => {
  // 教师端走维护项口径（由 TeacherArchiveTabs 自取数据），不拉全量档案列表
  const queryArchiveId = Number(route.query.archive_id ?? 0)
  const queryTab =
    typeof route.query.tab === 'string' ? (route.query.tab as ArchiveTabKey) : undefined
  // 详情抽屉的实时刷新两端都要（教师 / 管理员）
  detailAction.activate()
  await applyInitialRouteTab(queryTab)
  if (isTeacher.value) {
    if (queryArchiveId) void openDetailById(queryArchiveId, queryTab)
    return
  }
  // 列表查询在 setup 已注册（订阅已建立），这里才发首屏请求 —— 顺序不能反
  listQuery.activate()
  // Phase 141 收口：管理端也清一次**自己建的**残留手工草稿 ——
  // 管理员代教师建档时 `uploader_id = 管理员`，教师端的清理（`uploader_id = 本人`）清不到它；
  // 又没有夜间兜底，所以管理端挂载时补一刀（失败静默，不打扰）。
  await load()
  if (queryArchiveId) void openDetailById(queryArchiveId, queryTab)
  try {
    categories.value = await fetchCategoryTree()
    colleges.value = await listColleges()
    allRooms.value = await listRooms()
  } catch {
    /* 选择器加载失败不阻塞列表 */
  }
})

/**
 * keep-alive 回来：**首次激活跳过**（首次挂载已经加载过），之后按「脏 / 超 TTL」决定。
 *
 * 30 秒内回来直接用缓存（不转圈、不闪空态）；超了才静默重拉，旧数据一直在屏幕上。
 */
async function refreshOnActivate(): Promise<void> {
  if (isTeacher.value) {
    // 子组件自己按 TTL 判断（它的数据源在它自己手里，父级不重复拉）
    await teacherTabsRef.value?.refreshIfStale()
  } else {
    // 30 秒 TTL：不是每次切回来都强拉；脏了 / 过期才拉
    await listQuery.ensureFresh()
  }
  // 详情同样按 TTL（detailAction 的 run 才是 refreshOpenDetail）
  await detailAction.ensureFresh()
}

let firstActivation = true
onActivated(() => {
  if (firstActivation) {
    firstActivation = false
    return
  }
  void refreshOnActivate()
})

onBeforeUnmount(() => {
  listQuery.dispose()
  detailAction.dispose()
})

// ------------------------------ 上传 ---------------------------------- //
/**
 * Phase 92 §G：手动上传 = **只登记**（必须选表）—— 「上传文件 / 在线填表」二选一通道
 * 已下线，弹窗只剩「选主题 → 选表格 → …」这一套表单。
 */
const uploadVisible = ref(false)
const uploading = ref(false)
const rooms = ref<OrgNode[]>([])
const noCheck = ref<{ available: boolean; message: string | null } | null>(null)

function currentAcademicYear(): number {
  const now = new Date()
  return now.getMonth() + 1 >= 9 ? now.getFullYear() : now.getFullYear() - 1
}

const form = reactive({
  name: '',
  archive_no: '',
  /**
   * Phase 92 §A / §F.A：手动建档**只建项目档案**（`archive_type` 恒为 `'PROJECT'`）——
   * 维护档案只由维护链生成（手动传 MAINTENANCE 后端直接 400），「手工档案」选项已下线。
   * 断言保留 `'PROJECT' | ''` 以对齐 `createArchive` 的入参类型。
   */
  archive_type: 'PROJECT' as '' | 'PROJECT',
  category_id: undefined as number | undefined,
  college_id: undefined as number | undefined,
  department_id: undefined as number | undefined,
  year: currentAcademicYear(),
  responsible_user_id: undefined as number | undefined,
  description: '',
  /** Phase 92 §G：手动建档**必须选表** —— 选中的表 id + 学期。 */
  form_id: undefined as number | undefined,
  term: 0,
  /**
   * Phase 96 §0-2：建档方式 —— `true` = 要表格（主题 + 表格 + 学期）；
   * `false` = 不要表格（改选「栏目」，建 ATTACHMENT_ONLY 无表项目档案）。
   */
  has_form: true,
})

// ---------------------- 在线填表建档（选表） ---------------------------- //
const formOptions = ref<FormDef[]>([])
const formOptionsLoading = ref(false)
const formKeyword = ref('')

/**
 * Phase 42：选表统一「**先选主题，再选表**」。
 * 主题从表列表的 `theme_code` 去重得到；未选主题时表格下拉禁用，
 * 不再把全量表一次性摆出来让用户自己找。
 */
const topicFilter = ref<string | null>(null)

const topicOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of formOptions.value) {
    const code = item.theme_code || '__unclassified__'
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
  // Phase 48：主题按 S 序号数字排序（S1 → S2 → S10），未归类永远最后
  return [...seen.entries()]
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => {
      if (a.code === '__unclassified__') return 1
      if (b.code === '__unclassified__') return -1
      return themeNoOf(a.code) - themeNoOf(b.code) || natCompare(a.code, b.code)
    })
})

/**
 * Phase 96 §0-2：切换「要表格 / 不要表格」时清掉**另一模式**的取值，避免残留串档
 * （有表模式用 `form_id`/`term`；无表模式用 `category_id` 由「栏目」下拉填）。
 */
function onHasFormChange(): void {
  form.form_id = undefined
  form.term = 0
  form.category_id = undefined
  topicFilter.value = null
}

function onTopicFilterChange(): void {
  // 换主题后，已选表格若不属于新主题就清空
  const stillValid = formOptionsFiltered.value.some((item) => item.id === form.form_id)
  if (!stillValid) form.form_id = undefined
}

const formOptionsFiltered = computed<FormDef[]>(() =>
  formOptions.value.filter(
    // Phase 92 §G：只剩「选表建档」通道 —— 栏目随表带出，不再用栏目收窄表格（Phase 52）
    (item) => !topicFilter.value || (item.theme_code || '__unclassified__') === topicFilter.value,
  ),
)

async function loadFormOptions(): Promise<void> {
  formOptionsLoading.value = true
  try {
    const keyword = formKeyword.value.trim()
    const rows = await listForms({
      status: 1,
      keyword: keyword || undefined,
    })
    formOptions.value = Array.isArray(rows) ? rows : []
  } catch {
    ElMessage.warning('在线表格列表加载失败，请重试')
    formOptions.value = []
  } finally {
    formOptionsLoading.value = false
  }
}

function onFormSelect(id: number | undefined): void {
  form.form_id = id
  if (!id) return
  const picked = formOptions.value.find((item) => item.id === id)
  if (picked && !form.name) form.name = picked.name
  // Phase 52：主题与栏目是一个东西 —— 栏目随所选表格自动带出，界面不再单独选
  if (picked?.category_id) form.category_id = picked.category_id
}

/** 教师手工上传：组织与负责人只能落在本人所属范围内（后端 also 强制，这里是前端兜底）。 */
function applyTeacherScope(): void {
  form.college_id = authStore.profile.collegeId ?? form.college_id
  form.department_id = authStore.profile.departmentId ?? form.department_id
  form.responsible_user_id = authStore.profile.id ?? form.responsible_user_id
}

/** 教师所属教研室下拉（学院下拉被禁用不会触发 onCollegeChange，这里手动预取）。 */
async function loadTeacherRooms(): Promise<void> {
  const collegeId = authStore.profile.collegeId
  if (!collegeId || rooms.value.length) return
  try {
    rooms.value = await listRooms(collegeId)
  } catch {
    /* 教研室列表加载失败不阻塞弹窗 */
  }
}

/**
 * 学院管理员 / 教研室管理员建档：组织只能落在自己管辖范围内，直接预置并拉好教研室，
 * 避免出现「学院已填、教研室下拉却是空白（无数据）」的空下拉。
 */
async function applyManagerScope(): Promise<void> {
  if (isTeacher.value) return
  const collegeId = authStore.profile.collegeId
  if (!collegeId) return
  if (!form.college_id) form.college_id = collegeId
  if (!rooms.value.length) {
    try {
      rooms.value = await listRooms(collegeId)
    } catch {
      /* 忽略：用户仍可手动改学院重新触发加载 */
    }
  }
  const roomId = authStore.profile.departmentId
  if (authStore.dataScope === 'DEPARTMENT' && roomId && !form.department_id) {
    form.department_id = roomId
  }
}

async function openUpload(): Promise<void> {
  form.name = ''
  form.archive_no = ''
  form.form_id = undefined
  form.term = 0
  // Phase 96 §0-2：每次打开都回到默认「要表格」，并清掉上一次的栏目残留
  form.has_form = true
  form.category_id = undefined
  formKeyword.value = ''
  noCheck.value = null
  if (isTeacher.value) applyTeacherScope()
  uploadVisible.value = true
  void loadFormOptions()
  // 教师分支 onMounted 不拉下拉数据（全量档案中心才需要），这里补上
  if (isTeacher.value) await loadTeacherRooms()
  else await applyManagerScope()
  if (isTeacher.value && !categories.value.length) {
    try {
      categories.value = await fetchCategoryTree()
      colleges.value = await listColleges()
      allRooms.value = await listRooms()
    } catch {
      /* 选择器加载失败不阻塞弹窗 */
    }
  }
}

async function onCollegeChange(collegeId: number | undefined): Promise<void> {
  form.department_id = undefined
  rooms.value = collegeId ? await listRooms(collegeId) : []
}

async function checkNo(): Promise<void> {
  if (!form.archive_no) return
  const result = await checkArchiveNo(form.archive_no, form.college_id)
  noCheck.value = { available: result.available, message: result.message }
}

/**
 * 建档（Phase 92 §G：手动上传 = **只登记** —— 必须选表）。
 *
 * 建档成功后**不跳**填报页 / 详情：关弹窗 + 提示，回列表刷新；填写走
 * 详情 →「材料清单」→「+ 新增材料」（自动绑建档那张表）→「修改」→ 保存 → 负责人整档提交。
 */
async function submitUpload(): Promise<void> {
  // Phase 96 §0-2：建档方式分两态 —— 要表格（主题 + 表格 + 学期）／不要表格（栏目）
  const hasForm = form.has_form !== false
  if (hasForm) {
    // Phase 92 §G：**要表格**时**必须选表**，不选表阻断建档（旧「空档案起步」已下线）
    if (!form.form_id) {
      ElMessage.warning('请选择表格')
      return
    }
    // Phase 54：栏目随所选表格带出，解析不出来给明确提示（后端同源判据也会兜底）
    if (!form.category_id) {
      const picked = formOptions.value.find((item) => item.id === form.form_id)
      ElMessage.warning(
        `所选表格「${picked?.name ?? ''}」未绑定档案栏目，无法自动带出栏目，请先给该表绑定栏目`,
      )
      return
    }
  } else if (!form.category_id) {
    // Phase 96 §0-2：**不要表格**时「栏目」下拉必选（`archive.category_id` 为 NOT NULL）
    ElMessage.warning('请选择栏目')
    return
  }
  if (!form.college_id || !form.responsible_user_id || !form.name) {
    // Phase 37：档案编号改为后端统一生成，不再作为必填项校验
    ElMessage.warning('请填写完整：名称/学院/负责人')
    return
  }
  uploading.value = true
  try {
    const created = await createArchive({
      name: form.name,
      archive_no: form.archive_no,
      // Phase 92 §A / §F.A：恒传 PROJECT —— 手动建档只建项目档案
      archive_type: form.archive_type || undefined,
      category_id: form.category_id,
      college_id: form.college_id,
      department_id: form.department_id,
      year: form.year,
      responsible_user_id: form.responsible_user_id,
      description: form.description || null,
      // Phase 92 §G：不传文件，只登记表单（后端对「要表格」通道强制选表）
      // Phase 96 §0-2：不要表格 → 不传 form_id / term，改传 ATTACHMENT_ONLY
      form_id: hasForm ? form.form_id : undefined,
      term: hasForm ? form.term : undefined,
      archive_mode: hasForm ? undefined : 'ATTACHMENT_ONLY',
    })
    uploadVisible.value = false
    ElMessage.success('已建档')
    await load()
    // 手动档案直接进详情；未提交关闭详情时由后端能力位触发物理删除。
    if (created?.archive_id) await openDetailById(created.archive_id)
  } catch (err) {
    // Phase 35：直接显示后端给的业务错误，不再回落成笼统的「上传失败」
    notifyError(err instanceof Error ? err.message : '建档失败，请稍后重试')
  } finally {
    uploading.value = false
  }
}

// ------------------------------ 详情（Phase 66：独立页壳） ------------------------------ //
/** 详情抽屉可见性。 */
const detailVisible = ref(false)
/** 详情抽屉当前打开的档案 id（换档案靠它触发抽屉重新加载）。 */
const detailArchiveId = ref<number | null>(null)
/** Phase 70：打开详情时希望落到哪个页签（来自「年度记录 →附件/历史」跳转）。 */
const detailInitialTab = ref<ArchiveTabKey | undefined>(undefined)
/** 详情抽屉句柄：实时刷新时让它按当前页签自己重拉数据。 */
const drawerRef = ref<InstanceType<typeof ArchiveDetailDrawer> | null>(null)

/**
 * 打开列表卡片的详情（Phase 152：卡片空白区 = 唯一入口，不再有「详情」按钮 /
 * 单条下载 / 单条删除按钮 —— 那些都进了详情）。
 */
function openDetail(row: ArchiveRow): void {
  // 从列表打开也要把 archive_id 写进地址栏：否则填报页按浏览器后退时，
  // 回到的是没有 archive_id 的 /archives，详情不会再打开。
  void openDetailById(row.id)
}

/** Phase 55：按 id 打开详情（供「我维护的档案」等入口 `?archive_id=` 跳转）。 */
async function openDetailById(archiveId: number, tab?: ArchiveTabKey): Promise<void> {
  detailInitialTab.value = tab
  detailArchiveId.value = archiveId
  detailVisible.value = true
  if (Number(route.query.archive_id) !== archiveId) {
    void router.replace({
      path: route.path,
      query: { ...route.query, archive_id: String(archiveId) },
    })
  }
}

/**
 * 关闭详情时清掉 `archive_id`：
 * 既避免刷新页面又自动弹详情，也避免后续同路由跳转被误判成「打开详情」。
 * 去填报页时 route.path 已不是 /archives，这里不会误删填报页的 archive_id。
 */
watch(detailVisible, (visible) => {
  if (visible || route.path !== '/archives' || !route.query.archive_id) return
  const query = { ...route.query }
  delete query.archive_id
  void router.replace({ path: route.path, query })
})

/**
 * 教师端列表 → 打开**唯一一份**档案详情抽屉，并落到指定页签。
 *
 * Phase 70：原来的「年度记录」弹窗 → 附件 / 历史，落到同一详情抽屉的对应页签。
 * Phase 71 §4.1：已归档行「详情」也走这里（`tab='overview'`）。
 * Phase 73 补丁 2（2026-10-07）：材料列的「材料 / 提交记录」不再弹对话框，
 * 直接落「材料清单」页签（`tab='content'`）—— 页签集合直接复用 `ArchiveTabKey`，
 * 不在这里再抄一份联合类型（抄一份就会与 `resolveArchiveTabKeys` 漂移）。
 */
function onOpenArchiveTab(archiveId: number, tab: ArchiveTabKey): void {
  void openDetailById(archiveId, tab)
}

/** 展平栏目树，便于按 id 取到栏目备注（对应纵表表号 + 填报周期）。 */
const flatCategories = computed(() => {
  const result: CategoryNode[] = []
  const walk = (nodes: CategoryNode[]): void => {
    for (const node of nodes) {
      result.push(node)
      if (node.children?.length) walk(node.children)
    }
  }
  walk(categories.value)
  return result
})

/** 85 表映射提示：选中的栏目显示「对应纵表 + 填报周期」（docs/archive-forms-mapping.md）。 */
const categoryHint = computed(
  () => flatCategories.value.find((item) => item.id === form.category_id)?.description ?? '',
)

// ------------------------------ 批量 ---------------------------------- //
/**
 * Phase 152（2026-10-17 用户裁决）：批量选择改为**卡片左侧复选框**（宽表的 selection 列下线）。
 *
 * 批量下载 / 批量删除 / 一键永久删除 / 全选**全部保留**（方案 §D：批量操作留在列表顶部，
 * 单条下载 / 删除 / 恢复进详情）。
 */
const selection = ref<ArchiveRow[]>([])
const selectedIdSet = computed(() => new Set(selection.value.map((item) => item.id)))

/** Phase 195：档案中心单条删除只对未删除的已归档档案开放。 */
function canDeleteArchived(row: ArchiveRow): boolean {
  return !row.deleted_at && row.status === 'archived' && row.can_delete === true
}

function canPurgeDeleted(row: ArchiveRow): boolean {
  return Boolean(row.deleted_at && row.can_purge)
}

/** 只有至少支持一种批量动作的行才显示复选框。 */
function selectableForBatch(row: ArchiveRow): boolean {
  return Boolean(row.can_download) || canDeleteArchived(row) || canPurgeDeleted(row)
}

/** 与后端 `_delete_checker` + `can_delete_archived_archive()` 同口径。 */
const canBatchDeleteArchives = computed(
  () =>
    authStore.hasPermission('archive:delete') &&
    (authStore.profile.isSuper || authStore.dataScope === 'COLLEGE'),
)

const batchSelectableRows = computed(() => rows.value.filter(selectableForBatch))

function isSelected(row: ArchiveRow): boolean {
  return selectedIdSet.value.has(row.id)
}

function toggleSelect(row: ArchiveRow, checked: boolean): void {
  if (!selectableForBatch(row)) return
  if (checked) {
    if (!isSelected(row)) selection.value = [...selection.value, row]
    return
  }
  selection.value = selection.value.filter((item) => item.id !== row.id)
}

const allSelected = computed(
  () =>
    batchSelectableRows.value.length > 0 &&
    batchSelectableRows.value.every((row) => selectedIdSet.value.has(row.id)),
)
const partiallySelected = computed(
  () =>
    !allSelected.value &&
    batchSelectableRows.value.some((row) => selectedIdSet.value.has(row.id)),
)

/** 全选 / 取消全选：只作用于**当前页可批量操作的行**。 */
function toggleSelectAll(checked: unknown): void {
  if (checked) {
    const merged = new Map(selection.value.map((item) => [item.id, item]))
    for (const row of batchSelectableRows.value) merged.set(row.id, row)
    selection.value = [...merged.values()]
    return
  }
  const pageIds = new Set(batchSelectableRows.value.map((row) => row.id))
  selection.value = selection.value.filter((item) => !pageIds.has(item.id))
}

const canBatchPurgeArchives = computed(
  () => authStore.hasPermission('archive:purge') && canSeeDeleted.value,
)

/** 永久删除：仅针对已软删除档案，二次强确认。 */
async function onPurge(row: ArchiveRow): Promise<boolean> {
  if (!canPurgeDeleted(row)) {
    ElMessage.warning('当前账号无权永久删除该档案')
    return false
  }
  try {
    await ElMessageBox.confirm(
      `永久删除档案「${row.name}」？数据库记录、版本、PDF、附件和物理文件都将清理，无法恢复。`,
      '永久删除档案',
      {
        type: 'error',
        confirmButtonText: '永久删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return false
  }
  try {
    await purgeArchive(row.id)
    ElMessage.success('档案已永久删除')
    await load()
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '永久删除失败')
    return false
  }
}

async function onBatchPurge(): Promise<void> {
  if (!selection.value.length) {
    ElMessage.warning('请先勾选已删除档案')
    return
  }
  const invalid = selection.value.filter((item) => !canPurgeDeleted(item))
  if (invalid.length || selection.value.length > 50) {
    ElMessage.warning('批量永久删除仅支持已删除且当前账号有权清理的档案，单次最多 50 份')
    return
  }
  try {
    await ElMessageBox.confirm(
      `永久删除选中的 ${selection.value.length} 份已删除档案？数据库记录和全部文件都将清理，无法恢复。`,
      '批量永久删除',
      {
        type: 'error',
        confirmButtonText: '永久删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  try {
    const result = await batchPurgeArchives(selection.value.map((item) => item.id))
    ElMessage.success(`已永久删除 ${result.purged} 份档案`)
    selection.value = []
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '批量永久删除失败')
  }
}
/** 批量下载：同步小批量 ZIP（后端上限 50 份，逐条鉴权）。 */
async function onBatchDownload(): Promise<void> {
  if (!selection.value.length) {
    ElMessage.warning('请先勾选档案')
    return
  }
  if (selection.value.length > 50) {
    ElMessage.warning('单次最多勾选 50 份档案')
    return
  }
  const blocked = selection.value.filter((item) => item.can_download !== true)
  if (blocked.length) {
    ElMessage.warning('选中项包含暂不可下载的档案，请取消选择后再批量下载')
    return
  }
  try {
    const blob = await batchDownloadArchives(selection.value.map((item) => item.id))
    saveBlob(blob, fileNameFromHeader(undefined, 'archives.zip'))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '批量下载失败')
  }
}

/** 批量删除：只接受已归档档案；混入草稿/审核中/已撤销等任一项时整批拒绝。 */
async function onBatchDelete(): Promise<void> {
  if (!selection.value.length) {
    ElMessage.warning('请先勾选已归档档案')
    return
  }
  if (selection.value.length > 50) {
    ElMessage.warning('单次最多勾选 50 份档案')
    return
  }
  const notArchived = selection.value.filter((item) => item.status !== 'archived')
  if (notArchived.length) {
    ElMessage.warning('批量删除仅支持已归档档案，请取消选择草稿、审核中或已撤销档案')
    return
  }
  const forbidden = selection.value.filter((item) => !canDeleteArchived(item))
  if (forbidden.length) {
    ElMessage.warning('选中项包含当前账号无权删除的档案')
    return
  }
  const confirmed = await ElMessageBox.prompt(
    `批量删除选中的 ${selection.value.length} 份已归档档案？删除后可在「含已删除」中恢复。\n可填写删除原因（可选）：`,
    '批量删除已归档档案',
    {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
      inputType: 'textarea',
      inputPlaceholder: '例如：重复上传、历史无效数据',
    },
  ).catch(() => null)
  if (!confirmed) return
  try {
    const result = await batchDeleteArchives(
      selection.value.map((item) => item.id),
      (confirmed.value || '').trim() || undefined,
    )
    ElMessage.success(`已删除 ${result.deleted} 份已归档档案，可在「含已删除」中恢复`)
    selection.value = []
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '批量删除失败')
  }
}
/**
 * 卡片「下载」：整档 ZIP，文件名取后端 `Content-Disposition`（原文件名），不硬编码 .bin。
 *
 * Phase 168：按钮已按后端能力位 `row.can_download` 置灰（tooltip 给
 * `download_blocked_reason`），这里只兜一道「拿不到新数据的老行」——
 * 真正的状态闸 / 数据范围闸仍在后端（`can_download_archive()`），错误按原文上屏。
 */
async function onDownload(row: ArchiveRow): Promise<void> {
  if (row.can_download === false) {
    ElMessage.warning(row.download_blocked_reason ?? '暂不可下载该档案')
    return
  }
  await downloadArchiveBundleToFile(row.id, row.archive_no)
}

/* ------------------- Phase 152：卡片行文案（原宽表的列 → 卡片） ------------------- */

/** 类型标签文案（原「类型」列）。 */
function archiveTypeText(type: string | null | undefined): string {
  if (type === 'PROJECT') return '项目档案'
  if (type === 'MAINTENANCE') return '维护档案'
  return '—'
}

/** 类型标签配色（项目主色 / 维护成功色 / 其余中性）。 */
function archiveTypeTag(type: string | null | undefined): string {
  if (type === 'PROJECT') return 'primary'
  if (type === 'MAINTENANCE') return 'success'
  return 'info'
}

/** 卡片第二行：编号 · 栏目 · 负责人 · 学年 · 来源。 */
function archiveCardMeta(row: ArchiveRow): string[] {
  return [
    `编号：${row.archive_no ?? '—'}`,
    `栏目：${row.category_name ?? '—'}`,
    `负责人：${row.responsible_name ?? '—'}`,
    `${row.year}`,
    `来源：${archiveSourceLabel(row.source)}`,
  ]
}

/** 单条删除：只允许删除已归档档案，软删除后可在“含已删除”中恢复。 */
async function onDelete(row: ArchiveRow): Promise<boolean> {
  if (!canDeleteArchived(row)) {
    ElMessage.warning('档案中心仅支持删除已归档档案')
    return false
  }
  const ok = await deleteArchiveWithConfirm({
    archiveId: row.id,
    name: row.name,
    canDelete: row.delete_mode !== 'review',
  })
  if (ok) await load()
  return ok
}

/** 列表行「恢复」（已软删档案）。 */
async function onRestoreRow(row: ArchiveRow): Promise<boolean> {
  try {
    await restoreArchive(row.id)
    ElMessage.success('已恢复')
    await load()
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '恢复失败')
    return false
  }
}

function hasRowAction(row: ArchiveRow): boolean {
  return Boolean(
    row.can_download ||
      canDeleteArchived(row) ||
      canPurgeDeleted(row) ||
      (row.deleted_at && authStore.hasPermission('archive:restore')),
  )
}

/** 无按钮时解释原因，避免留下看起来能点但实际无效的控件。 */
function rowActionHint(row: ArchiveRow): string {
  if (row.deleted_at) return '当前账号无权恢复或永久删除该档案'
  if (row.status === 'draft') {
    return '档案仍在业务处理中，请到项目配置或维护配置中处理；提交归档后可下载'
  }
  if (row.status === 'archived') return '当前账号无下载或删除该已归档档案的权限'
  return '当前状态暂无可用操作'
}
/**
 * Phase 168（用户裁决）：**档案级操作回到卡片**。
 *
 * Phase 152 曾把「下载整档 / 删除 / 恢复 / 永久删除」全部收进详情抽屉顶部；
 * 现在改为卡片右侧直接给按钮 —— 列表上点一下就能下载 / 删除，不必先进详情。
 * `ArchiveCompactRow` 的操作区已经 `stopPropagation`，点按钮**不会**打开详情；
 * 点卡片空白区仍然进详情（两条路径互不干扰）。
 *
 * 只做分发，不改各动作的执行体（`onDownload` / `onDelete` / `onRestoreRow` /
 * `onPurgeRow` 原样复用，下载与删除内部走 `utils/archive*` 共用工具）。
 */
async function onRowAction(row: ArchiveRow, key: string): Promise<void> {
  if (key === 'download') {
    await onDownload(row)
    return
  }
  if (key === 'delete') {
    await onDelete(row)
    return
  }
  if (key === 'restore') {
    await onRestoreRow(row)
    return
  }
  if (key === 'purge') {
    await onPurge(row)
  }
}

/**
 * 清单导出（xlsx），条件与当前筛选一致。
 *
 * Phase 164：与列表**同一份** `currentQuery()` —— 之前这里漏 `archive_type`、
 * 又多塞了导出接口不认的 `created_from/to` / `sort`，同一个筛选栏导出的却是
 * 另一份数据。现在两边只差 `page/page_size`（导出本来就全量）。
 */
async function onExport(): Promise<void> {
  const blob = await exportArchives(currentQuery())
  saveBlob(blob, 'archives.xlsx')
}

</script>

<template>
  <!--
    Phase 160 热修：**收成单根**。

    原模板有 4 个根节点（TeacherArchiveTabs / 列表 div / AppFormDialog / ArchiveDetailDrawer）。
    根组件被 `<keep-alive>` + `<transition>` 包裹时，多根意味着根是 Fragment：
    `:key` 绑上去的是 Fragment 而不是元素，过渡也无法对 Fragment 做动画
    （Vue 会告警 `renders non-element root node that cannot be animated`，
    切页时可能闪空）。这里统一包一层 `div`，保证根是**唯一元素**。
  -->
  <div class="archives-view">
    <!-- Phase 29 第 2 轮：教师版档案中心（待维护 / 已提交 / 已归档）；其余角色走下方全量档案中心 -->
    <TeacherArchiveTabs
      v-if="isTeacher"
      ref="teacherTabsRef"
      @open-upload="openUpload"
      @open-archive-tab="onOpenArchiveTab"
    />
    <div v-else class="tams-page">
    <el-card shadow="never" class="tams-card">
      <el-form :inline="true" @submit.prevent="load()">
        <el-form-item label="关键字">
          <el-input v-model="filters.keyword" placeholder="名称或编号" clearable style="width: 180px" />
        </el-form-item>
        <el-form-item label="栏目">
          <el-tree-select
            v-model="filters.category_id"
            :data="categories"
            :props="{ label: 'name', children: 'children' }"
            value-key="id"
            node-key="id"
            check-strictly
            clearable
            placeholder="全部栏目"
            style="width: 220px"
          />
        </el-form-item>
        <el-form-item label="学年">
          <el-input-number v-model="filters.year" :min="2000" :max="2100" controls-position="right" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load()">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
          <el-button v-if="showAdvanced" link type="primary" @click="advancedOpen = !advancedOpen">
            {{ advancedOpen ? '收起高级' : '高级搜索' }}
          </el-button>
          <el-button @click="onExport">导出</el-button>
          <el-button :disabled="!selection.length" @click="onBatchDownload">
            批量下载{{ selection.length ? `（${selection.length}）` : '' }}
          </el-button>
          <el-button
            v-if="canBatchDeleteArchives"
            type="danger"
            plain
            :disabled="!selection.length"
            @click="onBatchDelete"
          >
            批量删除{{ selection.length ? `（${selection.length}）` : '' }}
          </el-button>
          <el-button
            v-if="canBatchPurgeArchives"
            type="danger"
            plain
            :disabled="!selection.length"
            @click="onBatchPurge"
          >
            批量永久删除{{ selection.length ? `（${selection.length}）` : '' }}
          </el-button>
          <el-button v-if="authStore.hasPermission('archive:create')" type="success" @click="openUpload">
            上传档案
          </el-button>
        </el-form-item>
      </el-form>

      <!-- 高级搜索 -->
      <el-card v-if="advancedOpen && showAdvanced" shadow="never" class="advanced-card">
        <el-form :inline="true" size="small">
          <!--
            Phase 164：字段按角色显隐，顺序即 `advancedFields` 的定义顺序。
            模板只调 `showField(key)`，不在模板里散写角色判断 —— 判据只有一处。
          -->
          <el-form-item v-if="showField('college')" label="学院">
            <el-select v-model="advanced.college_id" clearable style="width: 150px">
              <el-option v-for="item in colleges" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="showField('department')" label="教研室">
            <el-select v-model="advanced.department_id" clearable style="width: 150px">
              <el-option v-for="item in allRooms" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="负责人">
            <!--
              Phase 144：随「学院 / 教研室」筛选收窄候选（不传 org ⇒ 全学院平铺）。
              Phase 145：级联 —— 未定组织时**禁用**（占位文案按组织状态三档）；
              换组织时由下方 watch 自动清空已选的人。
              Phase 189：DEPARTMENT 账号直接使用登录态固定教研室，无需可见组织筛选。
            -->
            <UserSelect
              v-model="advanced.responsible_user_id"
              :department-id="responsibleDepartmentId"
              :college-id="responsibleCollegeId"
              :disabled="!orgReady"
              :placeholder="personPlaceholder"
              clearable
              style="width: 180px"
            />
          </el-form-item>
          <el-form-item label="状态">
            <el-select v-model="advanced.status" clearable style="width: 140px">
              <!--
                Phase 31：archive.status 可流转状态只有 5 个；
                Phase 37：「未归档」仍是派生口径（draft+submitted+rejected），
                但作为**汇总筛选项**提供（后端按同一份口径常量展开，不新增状态值）。
                Phase 164：文案「已作废」→「已撤销」（`value` 仍为 `void`，项目档案还在用）；
                Phase 193：撤销不留痕，状态筛选撤下「已撤销」，历史档案的状态展示仍保留；
                「已删除」只给看得到已删除的角色（教研室直连会被后端 403）。
              -->
              <el-option label="未归档" value="unarchived" />
              <el-option label="草稿" value="draft" />
              <el-option label="审核中" value="submitted" />
              <!--
                Phase 205：退回是审核结论，不是档案状态；管理端状态筛选不再
                展示「已退回」。退回后的档案按实际落点显示草稿或已归档。
              -->
              <el-option label="已归档" value="archived" />
              <el-option v-if="canSeeDeleted" label="已删除" value="deleted" />
            </el-select>
          </el-form-item>
          <el-form-item label="档案类型">
            <!-- Phase 34：两类档案共表（archive.archive_type），收口后必须能筛 -->
            <el-select v-model="advanced.archive_type" clearable style="width: 130px">
              <el-option label="维护档案" value="MAINTENANCE" />
              <el-option label="项目档案" value="PROJECT" />
            </el-select>
          </el-form-item>
          <el-form-item label="来源">
            <!--
              Phase 54：来源口径统一为三种（手工上传 / 维护生成 / 项目生成）。
              旧的「年度任务 / 临时任务」只保留后端兼容映射，前台不再出现。
            -->
            <el-select v-model="advanced.source" clearable style="width: 150px">
              <el-option
                v-for="item in ARCHIVE_SOURCES"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-if="showField('include_deleted')" label="含已删除">
            <el-switch v-model="advanced.include_deleted" />
          </el-form-item>
        </el-form>
      </el-card>

      <!-- Phase 152：宽表 → 统一卡片行；批量选择留在左侧复选框，单条档案操作进详情 -->
      <div class="list-head">
        <el-checkbox
          :model-value="allSelected"
          :indeterminate="partiallySelected"
          :disabled="!batchSelectableRows.length"
          @change="toggleSelectAll"
        >
          全选
        </el-checkbox>
        <span class="list-summary">已选 {{ selection.length }} 条 · 共 {{ total }} 条</span>
      </div>

      <div v-loading="loading" class="archive-cards">
        <ArchiveCompactRow
          v-for="row in rows"
          :key="row.id"
          :selectable="selectableForBatch(row)"
          show-leading
          :selected="isSelected(row)"
          :type-label="archiveTypeText(row.archive_type)"
          :type-tag="archiveTypeTag(row.archive_type)"
          :name="row.name"
          :status-text="statusText(row.status, row.review_kind)"
          :status-tag="statusTag(row.status, row.review_kind)"
          :meta-items="archiveCardMeta(row)"
          @select="toggleSelect(row, $event)"
          @open="openDetail(row)"
          @action="onRowAction(row, $event)"
        >
          <template #detailExtra>
            <el-tag v-if="row.deleted_at" size="small" type="danger">已删除</el-tag>
          </template>
          <!--
            Phase 195：单条只渲染实际可用动作，不用禁用按钮占位。
            已归档档案可按能力位下载/删除；草稿只显示原因提示，
            撤销统一回项目配置或维护配置。
          -->
          <template #actions>
            <el-button
              v-if="row.can_download"
              link
              size="small"
              type="primary"
              data-action="download"
            >
              下载
            </el-button>

            <template v-if="row.deleted_at">
              <el-button
                v-if="authStore.hasPermission('archive:restore')"
                link
                size="small"
                data-action="restore"
              >
                恢复
              </el-button>
              <el-button
                v-if="canPurgeDeleted(row)"
                link
                size="small"
                type="danger"
                data-action="purge"
              >
                永久删除
              </el-button>
            </template>

            <el-button
              v-else-if="canDeleteArchived(row)"
              link
              size="small"
              type="danger"
              data-action="delete"
            >
              删除
            </el-button>

            <el-tooltip
              v-if="!hasRowAction(row)"
              :content="rowActionHint(row)"
              placement="top"
            >
              <span class="archive-action-hint">暂无可用操作 ⓘ</span>
            </el-tooltip>
          </template>
        </ArchiveCompactRow>
        <p v-if="!loading && !rows.length" class="empty-hint">暂无符合条件的档案</p>
      </div>

      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        layout="total, sizes, prev, pager, next"
        :page-sizes="[20, 50, 100]"
        @current-change="load()"
        @size-change="load()"
      />
    </el-card>

    <!-- Phase 35：全量档案中心分支在这里结束；「上传档案」弹窗提到根级，
         教师（菜单「手动上传」/ 档案中心顶部按钮）与非教师共用同一个弹窗，不复制第二套逻辑 -->
  </div>

  <!-- 上传档案（根级，教师 / 非教师共用） -->
  <AppFormDialog v-model="uploadVisible" title="上传档案" width="680px">
      <!-- Phase 35：教师手工上传的审核须知（2026-10-17：未配置审核人 = 直接归档，不再拒绝） -->
      <el-alert
        v-if="isTeacher"
        type="warning"
        :closable="false"
        show-icon
        title="手工上传将按审核授权提交审核；未配置审核人时直接归档（免审）。"
        description="学院 / 教研室 / 负责人已按你的所属范围自动填入，不能改选其他组织或人员。"
        style="margin-bottom: 12px"
      />

      <el-form label-width="100px">
        <!--
          Phase 92 §A / §F.A：手动建档**只建项目档案** —— 维护档案只由维护链生成
          （后端对手动传 MAINTENANCE 直接 400）；「手工档案」选项已下线。
        -->
        <el-form-item label="档案类型">
          <!-- Phase 92 §F.A：只留「项目档案」——「维护档案」「手工档案」选项均已下线 -->
          <el-radio-group v-model="form.archive_type">
            <el-radio value="PROJECT">项目档案</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="建档方式">
          <!-- Phase 96 §0-2：要表格（默认，必选 主题 + 表格 + 学期）／不要表格（改选「栏目」） -->
          <el-radio-group v-model="form.has_form" @change="onHasFormChange">
            <el-radio :value="true">要表格</el-radio>
            <el-radio :value="false">不要表格</el-radio>
          </el-radio-group>
          <div v-if="form.has_form === false" class="no-check muted">
            不要表格：建「仅文件项目档案」，建档后在「材料清单」上传文件
          </div>
        </el-form-item>
        <el-form-item v-if="form.has_form !== false" label="先选主题">
          <el-select
            v-model="topicFilter"
            placeholder="请选择主题（如基本建设、师资队伍）"
            clearable
            style="width: 260px"
            @change="onTopicFilterChange"
          >
            <el-option v-for="t in topicOptions" :key="t.code" :label="t.label" :value="t.code" />
          </el-select>
          <el-button style="margin-left: 8px" :loading="formOptionsLoading" @click="loadFormOptions">
            刷新表格
          </el-button>
        </el-form-item>
        <el-form-item v-if="form.has_form !== false" label="选择表格">
          <el-select
            :model-value="form.form_id"
            :loading="formOptionsLoading"
            :disabled="!topicFilter"
            :placeholder="topicFilter ? '在该主题下选择表格' : '请先选择主题'"
            filterable
            style="width: 100%"
            @update:model-value="onFormSelect"
          >
            <el-option
              v-for="item in formOptionsFiltered"
              :key="item.id"
              :label="`${item.display_no ?? item.form_no} ${item.name}`"
              :value="item.id"
            >
              <!-- Phase 42：显示统一编号（S1-1 表名）；旧 form_no 仅作兼容提示 -->
              <span>{{ item.display_no ?? item.form_no }} {{ item.name }}</span>
              <span style="float: right; color: #909399; font-size: 12px">
                {{ item.theme_code ? item.theme_code : '未归类' }}
              </span>
            </el-option>
          </el-select>
          <div v-if="topicFilter && !formOptionsFiltered.length" class="no-check muted">
            该主题下暂无可选表格
          </div>
          <div v-else-if="!topicFilter" class="no-check muted">请先选择主题，再选择表格</div>
        </el-form-item>
        <el-form-item v-if="form.has_form !== false" label="学期">
          <el-select v-model="form.term" style="width: 160px">
            <el-option :value="0" label="全学年" />
            <el-option :value="1" label="第一学期" />
            <el-option :value="2" label="第二学期" />
          </el-select>
        </el-form-item>
        <!-- Phase 92 §G：栏目不再手选，随所选表格带出（Phase 52）；此处只读回显 -->
        <el-form-item v-if="form.has_form !== false && categoryHint" label="栏目">
          <div class="no-check ok">{{ categoryHint }}</div>
        </el-form-item>
        <!-- Phase 96 §0-2：不要表格 → 「栏目」必选（归档数据 category_id 为 NOT NULL） -->
        <el-form-item v-else-if="form.has_form === false" label="栏目">
          <el-select
            v-model="form.category_id"
            filterable
            placeholder="选择栏目"
            style="width: 100%"
          >
            <el-option
              v-for="item in flatCategories"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-alert
          type="info"
          :closable="false"
          show-icon
          :title="
            form.has_form === false
              ? '建档后请到档案详情 →「材料清单」→「上传文件」开始上传（无表格项目档案）。'
              : '建档后请到档案详情 →「材料清单」→「+ 新增材料」开始填写（自动绑定所选表格）。'
          "
          style="margin-bottom: 12px"
        />
        <el-form-item label="档案名称">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="档案编号">
          <!--
            Phase 37/39：编号由后端统一生成；留空即自动生成。
            **只有超管**能手工覆盖（用于人工纠错），其余角色输入框禁用。
          -->
          <el-input
            v-model="form.archive_no"
            placeholder="留空即自动生成（M/P-学院-教研室-表格/主题-学年-工号）；也可手工填写"
            clearable
            @blur="checkNo"
          >
            <template #append>
              <el-button @click="checkNo">校验</el-button>
            </template>
          </el-input>
          <div v-if="noCheck" class="no-check" :class="noCheck.available ? 'ok' : 'bad'">
            {{ noCheck.message ?? (noCheck.available ? '编号可用' : '编号不可用') }}
          </div>
        </el-form-item>
        <!--
          Phase 54 / §G：**不再显示可选「栏目」** —— 主题与栏目是一个东西，
          栏目由所选表格自动带出（后端 `resolve_category_for_form` 解析）；上方只读回显。
        -->
        <!-- Phase 35：教师手工上传时学院 / 教研室 / 负责人锁定为本人所属范围 -->
        <el-form-item label="学院">
          <el-select
            v-model="form.college_id"
            :disabled="isTeacher"
            placeholder="选择学院"
            @change="onCollegeChange"
            style="width: 100%"
          >
            <el-option v-for="item in colleges" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="教研室">
          <!-- Phase 54：学院管理员可以不选教研室（留空 → 后端归到学院节点） -->
          <el-select
            v-model="form.department_id"
            :disabled="isTeacher"
            clearable
            placeholder="可不选（不选则归到所选学院）"
            style="width: 100%"
          >
            <el-option v-for="item in rooms" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
          <div v-if="!isTeacher && !form.department_id" class="no-check muted">
            不选教研室：档案归到所选学院，负责人从全院可选（含本人）
          </div>
        </el-form-item>
        <el-form-item label="负责人">
          <UserSelect
            v-model="form.responsible_user_id"
            :department-id="form.department_id ?? null"
            :college-id="form.department_id ? undefined : form.college_id"
            :disabled="isTeacher"
            include-self
            placeholder="搜索姓名/工号并选择（可指定自己）"
            style="width: 100%"
          />
          <div v-if="isTeacher" class="no-check muted">负责人自动填为你本人（{{ authStore.displayName }}）</div>
        </el-form-item>
        <el-form-item label="学年">
          <el-input-number v-model="form.year" :min="2000" :max="2100" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="提交规则：未配置审核人时直接归档（免审）；已配置时按授权送审（教师 → 教研室审核人，未设则送学院审核人；教研室管理员 → 学院审核人）。院系管理员与超管提交免审直通。"
        />
      </el-form>
      <template #footer>
        <el-button @click="uploadVisible = false">取消</el-button>
        <!-- Phase 92 §G：手动建档只有一个主操作「建档」（必须选表）；提交在详情里走标准流程 -->
        <el-button type="primary" :loading="uploading" @click="submitUpload()">建档</el-button>
      </template>
    </AppFormDialog>

    <!-- 详情 -->
  <!--
    Phase 66：详情页 = 独立页壳（顶部主操作 + 页签）；本视图只做列表。
    Phase 168：抽屉**不再接收任何档案级操作**（下载 / 删除 / 恢复 / 永久删除已回卡片）。
  -->
  <ArchiveDetailDrawer
    ref="drawerRef"
    v-model:visible="detailVisible"
    :archive-id="detailArchiveId"
    :initial-tab="detailInitialTab"
    @changed="refreshList"
  />
  </div>
</template>

<style scoped>
/*
 * Phase 160：单根包裹层（纯结构性）。
 *
 * 不用 `display: contents`：那会让包裹层在部分浏览器的可访问性树里「消失」，
 * 也让 `keep-alive` 的 DOM 快照更难判。这里就是一个普通块，高度由子内容撑开，
 * 内层 `.tams-page` 自己负责 padding，所以不引入任何间距变化。
 */
.archives-view {
  min-height: 100%;
}

/* Phase 152：卡片列表（原宽表样式随之退役） */
.list-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 12px 0 8px;
}

.list-summary {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.archive-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 80px;
}

.archive-action-hint {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
  white-space: nowrap;
  cursor: help;
}
.empty-hint {
  margin: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-placeholder);
}

.preview-actions {
  display: flex;
  justify-content: flex-end;
  margin: 8px 0;
}

/* Phase 52：图片原件预览 */
.image-preview {
  display: flex;
  justify-content: center;
  align-items: center;
  max-height: 560px;
  overflow: auto;
  border: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-light);
}

.image-preview.fullscreen {
  max-height: calc(100vh - 150px);
}

.image-preview img {
  max-width: 100%;
  max-height: inherit;
  object-fit: contain;
}


.no-check {
  font-size: 12px;
  margin-top: 4px;
}

.no-check.ok {
  color: #67c23a;
}

.no-check.bad {
  color: #f56c6c;
}

.no-check.muted {
  color: #909399;
}

.amend-draft-tip {
  margin: 12px 0;
}

.drawer-actions {
  margin: 12px 0;
  display: flex;
  gap: 8px;
}

.conversion-alert {
  margin: 8px 0 12px;
}

.timeline-op {
  font-weight: 600;
  margin-right: 8px;
}

.timeline-actor {
  color: #606266;
  margin-right: 8px;
}

.timeline-text {
  color: #909399;
}

.preview-frame {
  width: 100%;
  height: 520px;
  border: 1px solid #ebeef5;
  margin-bottom: 12px;
}

h4 {
  margin: 16px 0 8px;
  font-size: 14px;
}

.compare-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.compare-col {
  border: 1px solid #ebeef5;
  border-radius: 4px;
  padding: 8px;
}

.compare-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.compare-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  background: #409eff;
  color: #fff;
  font-weight: 600;
  font-size: 13px;
}
</style>
