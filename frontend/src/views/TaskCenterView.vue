<script setup lang="ts">
/**
 * 项目中心（Phase 34 档案体系重构；Phase 50 页签收口）。
 *
 * ```text
 * 项目中心
 *   ├─ 项目档案       —— **学院 / 超管**（ProjectArchiveBoard / CollegeProjectPanel）：
 *   │                    新增 / 撤销 / 编辑 / 变更人员 / 配置 / 查看（Phase 50 需求）。
 *   │                    ⚠️ 2026-11-20 用户裁决：**教研室主任不再有这个页签**。
 *   ├─ 当期档案       —— 教研室 / 学院 / 超管：**当前学年全部档案的进展** + 逐条催办
 *   │                    （`CurrentYearArchivesPanel`；范围由后端 `data_scope` 决定）。
 *   ├─ 维护档案配置   —— **仅学院**（MaintenanceConfigPanel 配本院教研室管理员，Phase 53）。
 *   │                    ⚠️ 2026-11-20 用户裁决：教研室那一路撤掉（该能力已在档案中心
 *   │                    「分配 / 批量分配」里实现，见 Phase 226/227）。
 *   ├─ 我维护的档案   —— 学院 / 教研室管理员配**自己**的维护档案（MyMaintenancePanel，
 *   │                    Phase 53；与「维护档案配置」严格分离，没有任何人员选择）。
 *   └─ 待我审核       —— 只审**项目档案**的最终成果（维护档案免审直通，不进这里）。
 * ```
 * Phase 50 删除的页签：项目进度 / 我的项目 / 项目配置 / 维护进度；
 * Phase 51 短暂恢复的「项目下发」在 Phase 52 再次下线（整改.docx：院系不用这个界面），
 * 学院统一走「项目档案 → 新增项目档案」直建（ProjectDispatchPanel / ProjectProgressPanel / MyProjectsPanel 均下线）。
 * 旧 `?tab=dispatch|mine|config|maintenance|progress` 深链统一落到「项目档案」。
 */
import { computed, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { fetchMyTasks } from '@/api/business'
import {
  fetchRevisionPdfBlob,
  listArchiveReviewFormInstances,
  listArchiveReviewMaterials,
  reviewArchive as reviewArchiveRecord,
  type ArchiveRow,
  type ReviewMaterialRow,
} from '@/api/archives'
import { type FormInstance } from '@/api/forms'
import { downloadMaterialFile, previewMaterialPdf } from '@/api/archiveEntries'
import { formatAttachmentSize } from '@/utils/attachment'
import { saveBlob } from '@/utils/download'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { useAuthStore } from '@/stores/auth'
// Phase 161：实时订阅 / 标脏 / TTL / 合并刷新统一由查询层接管（页面不再自己 onRealtime）
import {
  defineRealtimeAction,
  defineRealtimeQuery,
  uniqueQueryKey,
} from '@/utils/realtimeQueries'
import RoleTag from '@/components/RoleTag.vue'
import PdfViewer from '@/components/PdfViewer.vue'
import FormRenderer from '@/components/FormRenderer.vue'
// Phase 50：项目档案统一工作台（列表：撤销 / 改派 / 查看）
// Phase 52：学院不再用「项目下发」界面，统一走「新增项目档案」直建（ProjectDispatchPanel 下线）
import ProjectArchiveBoard from '@/components/ProjectArchiveBoard.vue'
import CurrentYearArchivesPanel from '@/components/CurrentYearArchivesPanel.vue'
// Phase 55：学院项目档案 = 项目下发 + 项目进度（教研室/超管仍用 ProjectArchiveBoard）
import CollegeProjectPanel from '@/components/CollegeProjectPanel.vue'
// Phase 43：维护档案配置（学院：本院教研室管理员 / 教研室：本室教师；教师端不出现）
import MaintenanceConfigPanel from '@/components/MaintenanceConfigPanel.vue'
// Phase 53：「我维护的档案」—— 学院 / 教研室管理员配置**自己**的维护档案（与配置页分离）
import MyMaintenancePanel from '@/components/MyMaintenancePanel.vue'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
// Phase 158：页签红点统一为「新增」小圆点（不再显示任何待办数量）
import TabDot from '@/components/TabDot.vue'
import { absorbSeen, hasNewArchive, hasNewIds, markSeen, maxArchiveIdOf } from '@/utils/newBadge'

/** Phase 156：预览统一走全局弹窗（`MainLayout` 挂的唯一实例）—— 本页不再自带预览弹窗。 */
const pdfPreview = usePdfPreview()

/** Phase 159：显式 name —— `MainLayout` 的 `<keep-alive :include>` 依赖它。 */
defineOptions({ name: 'TaskCenterView' })

const authStore = useAuthStore()
const route = useRoute()
const router = useRouter()

const isCollege = computed(() => authStore.roles.includes('COLLEGE_ADMIN'))
/** 超管（只有它还留着「维护档案配置」页签；学院管理员 2026-12-03 起没有）。 */
const isSuper = computed(() => authStore.profile.isSuper === true)
const isDepartment = computed(() => authStore.roles.includes('DEPARTMENT_ADMIN'))
const canProjectView = computed(() => authStore.hasPermission('maintenance:project:view'))
/**
 * Phase 53：「我维护的档案」只给**管理员本人**（学院 / 教研室），
 * 教师端不出现（教师走档案中心的「我的档案」）。
 */
const isAdmin = computed(() => isCollege.value || isDepartment.value)
/**
 * 2026-11-20 用户裁决：**当期档案**页签给三个管理角色看（教研室主任 / 院系管理员 / 超管），
 * 范围由后端数据范围决定（本室 / 本院 / 全部），前端不额外筛。
 */
const canCurrentYear = computed(() => isAdmin.value || authStore.profile.isSuper === true)
const canSelfMaintain = computed(
  () => isAdmin.value && authStore.hasPermission('maintenance:self:view'),
)
/**
 * Phase 158（口径变更，用户裁决）：页签红点 = **「自上次查看后出现了新东西」**，
 * 不再显示任何**待办数量**。全站统一为小圆点（`TabDot`），进入对应页签即灭。
 *
 * ```text
 * 页签              什么时候亮                                        什么时候灭
 * 项目档案（主 tab）  新项目档案（教研；学院走 CollegeProjectPanel）        进「项目档案」
 *                   或 新的待配置项目（学院 / 教研口径不同，见下）
 *   └ 学院的项目档案  新进入 pending_config 的项目                       切到该子页签
 * 待我审核          自上次查看后新进入审核队列的档案                      进「待我审核」
 * 我维护的档案      新分配 / 新建的维护档案                              进「我维护的档案」
 * 维护档案配置      自上次查看后新增的维护配置                            进「维护档案配置」
 * ```
 *
 * 记录存 `localStorage`（按 userId + 页签隔离，见 `utils/newBadge`），**不建后端表**。
 * 子组件只负责「把看到的列表 id 报上来」（`dot-state` 事件），亮不亮、何时并入已看
 * 全部由这里判定 —— 「哪个页签正在被看」只有本组件知道。
 */
const NEW = {
  projectMain: 'project-main',
  projectCollege: 'project-college',
  collegeProgress: 'college-progress',
  review: 'review',
  myMaintenance: 'my-maintenance',
  maintenanceConfig: 'maintenance-config',
} as const

/** 四个页签的小圆点状态（唯一渲染来源）。 */
const dots = reactive({
  project: false,
  projectCollege: false,
  review: false,
  myMaintenance: false,
  maintenanceConfig: false,
})

/** 各页签的数据快照（子组件上报，或本页自己拉）。 */
const reviewIds = ref<number[]>([])
/** 教研：ProjectArchiveBoard 报上来的「我发布的项目档案最大 id」。 */
const mineMaxArchiveId = ref(-1)
/** 教研：ProjectArchiveBoard 报上来的「学院的项目档案里待配置的 id 集合」。 */
const boardPendingConfigIds = ref<number[]>([])
/** 学院：CollegeProjectPanel 报上来的项目进度快照。 */
const collegeSummary = reactive<{ maxArchiveId: number; pendingConfigIds: number[] }>({
  maxArchiveId: -1,
  pendingConfigIds: [],
})
const myMaintenanceIds = ref<number[]>([])
const configArchiveIds = ref<number[]>([])

/** 数据是否至少到位过一次（不到位就写基线 = 把全部存量判成新增）。 */
const arrived = reactive({
  review: false,
  board: false,
  college: false,
  myMaintenance: false,
  maintenanceConfig: false,
})

const userId = computed(() => authStore.profile.id)
const isProjectTab = computed(() => tab.value === 'projects')
const isConfigTab = computed(() => tab.value === 'maintenance-config')

/** 当前是否「正看着某个判定用页签」（看着就不点亮，直接把数据并入已看）。 */
function isViewing(key: (typeof NEW)[keyof typeof NEW]): boolean {
  if (key === NEW.projectMain) return isProjectTab.value
  if (key === NEW.projectCollege) {
    // 学院没有这个子页签（面板本身就是「学院的项目档案」）
    return isCollege.value && isProjectTab.value
  }
  if (key === NEW.collegeProgress) return isCollege.value && isProjectTab.value
  if (key === NEW.review) return tab.value === 'review'
  if (key === NEW.myMaintenance) return tab.value === 'my-maintenance'
  if (key === NEW.maintenanceConfig) return isConfigTab.value
  return false
}

/**
 * 统一的红点账本 —— **每次数据或页签变化都跑一遍**。
 *
 * 规则：正在看的页签 → 并入已看 + 灭灯；没在看的页签 → 与已看记录比较决定亮灭。
 * 首次拿到数据时 `hasNewArchive` / `hasNewIds` 恒 false（无记录），随后 `markSeen`
 * 把当前值写成基线 —— 这就是「首次打开不亮」。
 */
function refreshDots(): void {
  const uid = userId.value
  const viewingProjects = isProjectTab.value

  // ---------------------------------------------------- 项目档案（两条通道，按角色）
  //
  // 学院只有一个面板（CollegeProjectPanel），它**没有子页签**，看到主 tab 即看到全部；
  // 教研有两个子页签，主 tab 亮 = 任一子页签有新，但只有真正切到「学院的项目档案」
  // 才把它那一份并入已看（切到「我发布的」不该替用户销掉别人的新项目）。
  if (isCollege.value) {
    if (arrived.college) {
      const maxId = collegeSummary.maxArchiveId
      const pendingIds = collegeSummary.pendingConfigIds
      if (viewingProjects) {
        markSeen(uid, NEW.collegeProgress, [maxId, ...pendingIds], { mergeIds: true })
        dots.project = false
      } else {
        dots.project =
          hasNewArchive(uid, NEW.collegeProgress, maxId) ||
          hasNewIds(uid, NEW.collegeProgress, pendingIds)
      }
    }
  } else if (arrived.board) {
    const focus = boardFocus.value
    const newArchive = hasNewArchive(uid, NEW.projectMain, mineMaxArchiveId.value)
    const newPending = hasNewIds(uid, NEW.projectCollege, boardPendingConfigIds.value)
    if (viewingProjects && focus === 'college') {
      // 正在看「学院的项目档案」→ 这一份并入已看（`ProjectArchiveBoard` 自己也会并，
      // 两边都走 `markSeen` 的幂等写入，谁先谁后结果一致；不额外调组件方法，避免循环）
      markSeen(uid, NEW.projectCollege, boardPendingConfigIds.value, { mergeIds: true })
    }
    if (viewingProjects) {
      // 主 tab 亮着就点开过：新档案部分直接算看过（列表就在眼前）
      absorbSeen(uid, NEW.projectMain, [mineMaxArchiveId.value])
      dots.project = false
      dots.projectCollege = focus === 'mine' && newPending
    } else {
      dots.project = newArchive || newPending
      dots.projectCollege = newPending
    }
  }

  // ---- 待我审核 ----
  if (arrived.review) {
    if (isViewing(NEW.review)) {
      markSeen(uid, NEW.review, reviewIds.value)
      dots.review = false
    } else {
      dots.review = hasNewArchive(uid, NEW.review, maxArchiveIdOf(reviewIds.value))
    }
  }

  // ---- 我维护的档案 ----
  if (arrived.myMaintenance) {
    if (isViewing(NEW.myMaintenance)) {
      markSeen(uid, NEW.myMaintenance, myMaintenanceIds.value)
      dots.myMaintenance = false
    } else {
      dots.myMaintenance = hasNewArchive(
        uid,
        NEW.myMaintenance,
        maxArchiveIdOf(myMaintenanceIds.value),
      )
    }
  }

  // ---- 维护档案配置 ----
  if (arrived.maintenanceConfig) {
    if (isViewing(NEW.maintenanceConfig)) {
      markSeen(uid, NEW.maintenanceConfig, configArchiveIds.value)
      dots.maintenanceConfig = false
    } else {
      dots.maintenanceConfig = hasNewArchive(
        uid,
        NEW.maintenanceConfig,
        maxArchiveIdOf(configArchiveIds.value),
      )
    }
  }
}

/** 面板当前聚焦的子页签（由面板自己上报；学院端恒为 `null`）。 */
const boardFocus = ref<'mine' | 'college' | null>(null)

/** 审核入口显隐：由「审核授权」决定，与职务/权限码无关。 */
const isReviewer = ref(false)
const canArchiveReview = computed(
  () => authStore.hasPermission('archive:review') || isReviewer.value,
)

const requestedTab = typeof route.query.tab === 'string' ? route.query.tab : ''
/**
 * Phase 52：学院不再用「项目下发」界面（整改.docx）——dispatch 并入旧页签名，
 * 与 progress/mine/config/maintenance 一起落到「项目档案」列表页。
 */
const LEGACY_TABS: Record<string, string> = {
  dispatch: 'projects',
  progress: 'projects',
  mine: 'projects',
  config: 'maintenance-config',
  maintenance: 'maintenance-config',
}

/** 本账号落不到指定页签时的兜底（2026-11-20：教研室主任没有 projects / maintenance-config）。 */
function firstAvailableTab(): string {
  if (canProjectView.value && !isDepartment.value) return 'projects'
  // 教研室主任没有项目档案，落地页就是「当期档案」（Progress 一目了然）
  if (canCurrentYear.value) return 'current-year'
  if (canSelfMaintain.value) return 'my-maintenance'
  return 'review'
}

/**
 * 初始页签。
 *
 * ⚠️ 2026-11-20 用户裁决：教研室主任不再有「项目档案」「维护档案配置」两个页签
 * ⇒ 旧深链（`?tab=projects|maintenance-config|dispatch|config|...`）对这类账号必须落到
 * 一个**真实存在**的页签，否则 `v-model` 指向不存在的 pane，页面会是一片空白。
 */
const tab = ref<string>(
  (() => {
    const wanted = LEGACY_TABS[requestedTab] ?? requestedTab
    if (wanted === 'projects' && canProjectView.value && !isDepartment.value) return 'projects'
    if (wanted === 'maintenance-config' && isSuper.value && canProjectView.value) {
      return 'maintenance-config'
    }
    if (wanted === 'current-year' && canCurrentYear.value) return 'current-year'
    if (wanted === 'my-maintenance' && canSelfMaintain.value) return 'my-maintenance'
    if (wanted === 'review') return 'review'
    return firstAvailableTab()
  })(),
)
/** 待我审核：数据来自「我的任务」（服务端已按审核授权收口）。 */
const reviewArchives = ref<ArchiveRow[]>([])
const reviewArchiveIds = computed(() => reviewArchives.value.map((row) => row.id))
/**
 * Phase 348：待我审核是全量下拉 + 前端切片分页 → 列排序 / 关键字筛选都作用于**全量行**，
 * 避免只排当前 20 行造成的错序。
 */
const reviewKeyword = ref('')
const { onSortChange: onReviewSortChange, sortedRows: sortedReviewArchives } =
  useClientTableSort(reviewArchives, {
    sortKeyOf: (prop) =>
      prop === 'submitter_name'
        ? (row) => row.submitter_name ?? row.uploader_name ?? ''
        : undefined,
  })
const filteredReviewArchives = computed(() =>
  filterRowsByKeyword(sortedReviewArchives.value, reviewKeyword.value, [
    'name',
    'archive_no',
    'submitter_name',
    'uploader_name',
  ]),
)
/** 待我审核表格分页（2026-12-22：院系管理员所有表格都要分页）。 */
const { page: reviewPage, pageRows: reviewPageRows } = usePagedRows(
  () => filteredReviewArchives.value,
)
watch(reviewKeyword, () => {
  reviewPage.value = 1
})

/**
 * Phase 161：**页签级新鲜度**（keep-alive 页签的统一模型）。
 *
 * ```text
 * dirtyTabs     事件到达时不在当前页签 → 只标脏（不拉），切过去才拉
 * lastLoadedAt  每个页签上次加载时间；TTL 30 秒内切回来直接用缓存
 * requestSeq    由查询层按 query 维护：只认最后一次响应，慢的老请求回来不覆盖新数据
 * ```
 * 有了 keep-alive，页面切走再回来**不会重新挂载**，`onActivated` 是唯一能发现
 * 「数据可能已经旧了」的钩子 —— 这也是「点回页签还是旧数据」的根因。
 */
const FRESH_TTL_MS = 30_000
/**
 * 本页所有数据都依赖这四个主题。
 *
 * 早先只订了 `task-center` + `notifications`：别人核了档案（`archives`）、
 * 超管改了审核授权（`review-grants`）时，本页一直显示旧数据 —— 少一个主题就是一类
 * 「实时更新差」的投诉。
 */
const REALTIME_TOPICS = ['task-center', 'notifications', 'archives', 'review-grants'] as const

interface ReviewPayload {
  rows: ArchiveRow[]
  isReviewer: boolean
}

/**
 * 「待我审核」列表的查询。
 *
 * ⚠️ **先注册、后发请求**：注册发生在 setup（`defineRealtimeQuery` 立即建订阅），
 * 首次加载在 `onMounted`。顺序反过来（先 await 首屏、后注册订阅）会有一个
 * 「页面还没开始监听」的窗口，那段时间里到的变更事件直接丢 —— 用户看到的就是
 * 「刚提交的东西没出现在待审里，手动刷新才有」。
 */
const reviewQuery = defineRealtimeQuery<ReviewPayload>(uniqueQueryKey('task-center:review'), {
  topics: REALTIME_TOPICS,
  ttlMs: FRESH_TTL_MS,
  load: async () => {
    const result = await fetchMyTasks()
    return {
      rows: (result.review_archives ?? []).filter((row) => row.status !== 'archived'),
      isReviewer: result.is_reviewer === true,
    }
  },
  apply: (payload) => {
    reviewArchives.value = payload.rows
    isReviewer.value = payload.isReviewer
    // Phase 158：数据到位后才记账（空数组写基线会把「待审的存量」全判成新增）
    reviewIds.value = payload.rows.map((row) => row.id)
    arrived.review = true
    refreshDots()
  },
  onError: (err) => notifyError(err instanceof Error ? err.message : '加载待我审核失败'),
})

/** 首次加载中（还没有任何数据）→ 审核表 / 空态盖一层 loading。 */
const reviewLoading = reviewQuery.loading

/**
 * 拉「待我审核」。
 *
 * 保留这个名字与签名：`submitArchiveReview` / `onGoReview` / `onMounted` 都还在用它，
 * 内部换成查询层（去重 + 只认最后一次响应 + 失败原文）。
 */
async function loadReview(): Promise<void> {
  await reviewQuery.refresh()
}

/* ---------------------------------------------------------------------------
 * Phase 161：其余页签的数据在子面板里（各自 `defineExpose({ reload })`），
 * 用「动作型查询」登记：主题 → 标脏 → 在屏才刷 → TTL。
 * 这样切页签 / 收到事件 / 从 keep-alive 回来共用同一套判定，不再各写一遍。
 * ------------------------------------------------------------------------- */

const projectBoardRef = ref<{ reload: () => void } | null>(null)
const collegeProjectRef = ref<{ reload: () => void } | null>(null)
const maintenanceConfigRef = ref<{ reload: () => void } | null>(null)
const myMaintenanceRef = ref<{ reload: () => void } | null>(null)

function reloadProjects(): void {
  // 学院端 / 教研室端只会挂载其中一个，两个都调是幂等的空调用
  projectBoardRef.value?.reload()
  collegeProjectRef.value?.reload()
}

const projectsAction = defineRealtimeAction(uniqueQueryKey('task-center:projects'), {
  // 维护配置不因审档/授权变化而重拉；项目档案仍要看档案与通知
  topics: ['task-center', 'archives', 'notifications'],
  ttlMs: FRESH_TTL_MS,
  run: reloadProjects,
})
const configAction = defineRealtimeAction(uniqueQueryKey('task-center:maintenance-config'), {
  // 配置面板只依赖维护链变化
  topics: ['task-center'],
  ttlMs: FRESH_TTL_MS,
  run: () => maintenanceConfigRef.value?.reload(),
})
const myMaintenanceAction = defineRealtimeAction(uniqueQueryKey('task-center:my-maintenance'), {
  // 我的维护项会因档案/任务/通知变化；审核授权不影响列表
  topics: ['task-center', 'archives', 'notifications'],
  ttlMs: FRESH_TTL_MS,
  run: () => myMaintenanceRef.value?.reload(),
})

/** 页签 → 句柄。四个句柄结构一致（activate / deactivate / ensureFresh / dispose）。 */
interface TabHandle {
  activate: () => void
  deactivate: () => void
  ensureFresh: () => Promise<void>
  dispose: () => void
}

function handleOfTab(name: string): TabHandle | null {
  if (name === 'review') return reviewQuery
  if (name === 'projects') return projectsAction
  if (name === 'my-maintenance') return myMaintenanceAction
  if (name === 'maintenance-config') return configAction
  return null
}

const ALL_TAB_HANDLES: TabHandle[] = [
  reviewQuery,
  projectsAction,
  configAction,
  myMaintenanceAction,
]

/** 只有当前页签的查询是「在屏」的：事件到达时它立即刷，其它三个只标脏。 */
function activateTab(name: string): void {
  const target = handleOfTab(name)
  for (const handle of ALL_TAB_HANDLES) {
    if (handle === target) handle.activate()
    else handle.deactivate()
  }
}

/**
 * 切到某页签：**先灭灯** → 按需拉数据（脏了 / 超 TTL / 从没加载过才发请求）→ 再重算红点。
 *
 * 一次点击可能同时触发 `@tab-change` 与 `onGoReview`，两条路径都走这里；
 * 查询层的「在飞请求复用」保证只会打一次 `fetchMyTasks`。
 *
 * ⚠️ 第一处 `refreshDots()` 是 **Phase 158 的口径**，不能只留给 `review`：
 * 「进入某页签 = 该页签的红点立刻灭」，靠的是 `refreshDots()` 读 `tab.value`
 * 判断「谁正被查看」然后 `markSeen`。若放到 `await ensureFresh()` 之后，
 * 数据新鲜（TTL 内、不重拉）时 `apply` 不跑 ⇒ 红点要等下一个事件才灭 —— 用户看到
 * 「点进去红点还在」。数据回来后那一次是给**其它**页签补算的。
 */
async function refreshTab(name: string): Promise<void> {
  activateTab(name)
  refreshDots()
  await handleOfTab(name)?.ensureFresh()
  refreshDots()
}

/* ---------------------------------------------------------------------------
 * 深链：`/task-center?tab=review` / `?tab=my-maintenance`
 *
 * 旧实现只在 setup 里读**一次** `route.query.tab` —— 从工作台指标卡再点一次
 * 「待我审核」（同路由、只变 query）时组件不重建，页签就不动。
 * ------------------------------------------------------------------------- */

/** 当前账号可用的页签（与模板里的 `v-if` 同源判断）。 */
const availableTabs = computed<string[]>(() => {
  const names: string[] = []
  // 2026-11-20 用户裁决：教研室主任既没有「项目档案」，也没有「维护档案配置」
  if (canProjectView.value && !isDepartment.value) names.push('projects')
  if (canCurrentYear.value) names.push('current-year')
  // 2026-12-03 用户口径：「院系管理员的维护档案配置功能去掉」——
  // 这个页签只保留给超管（系统兜底），学院管理员不再有入口。
  if (isSuper.value && canProjectView.value) names.push('maintenance-config')
  if (canSelfMaintain.value) names.push('my-maintenance')
  if (canArchiveReview.value) names.push('review')
  return names
})

watch(
  () => route.query.tab,
  (value) => {
    const next = typeof value === 'string' ? value : ''
    if (!next || next === tab.value) return
    if (!availableTabs.value.includes(next)) return
    tab.value = next
    void refreshTab(next)
  },
)

/** 切页签（用户点击）→ 同步地址栏 + 按需拉数据 + 重算红点。 */
function onTabChange(name: string | number): void {
  const next = String(name ?? '')
  if (!next) return
  tab.value = next
  // 地址栏跟上：刷新 / 复制链接 / 后退都能回到同一个页签
  if (route.query.tab !== next) {
    void router.replace({ path: route.path, query: { ...route.query, tab: next } })
  }
  void refreshTab(next)
}

/** 项目进度里点「去审核」→ 切到待我审核并按需刷新（与 tab-change 共用去重）。 */
function onGoReview(): void {
  tab.value = 'review'
  if (route.query.tab !== 'review') {
    void router.replace({ path: route.path, query: { ...route.query, tab: 'review' } })
  }
  void refreshTab('review')
}

/* ---------------------------------------------------------------------------
 * Phase 158：子面板回传的数据快照
 *
 * 三个面板（我维护的档案 / 维护档案配置 / 两个项目面板）各自 `emit('dot-state', …)`，
 * 本页只做记账与点灯 —— 子面板不知道「父级哪个页签正被查看」。
 * ------------------------------------------------------------------------- */

/** 教研「项目档案」：ProjectArchiveBoard 报上来的两份快照。 */
function onBoardDotState(payload: {
  newArchiveMax?: number
  pendingConfigIds?: number[]
  focus?: 'mine' | 'college'
}): void {
  if (typeof payload.newArchiveMax === 'number') mineMaxArchiveId.value = payload.newArchiveMax
  if (payload.pendingConfigIds) boardPendingConfigIds.value = [...payload.pendingConfigIds]
  if (payload.focus) boardFocus.value = payload.focus
  arrived.board = true
  refreshDots()
}

/** 学院「项目档案」：CollegeProjectPanel（项目进度）报上来的快照。 */
function onCollegeDotState(payload: {
  maxArchiveId: number
  pendingConfigIds: number[]
}): void {
  collegeSummary.maxArchiveId = payload.maxArchiveId
  collegeSummary.pendingConfigIds = [...payload.pendingConfigIds]
  arrived.college = true
  refreshDots()
}

/** 「我维护的档案」：MyMaintenancePanel 报上来的档案 id。 */
function onMyMaintenanceDotState(payload: { archiveIds: number[] }): void {
  myMaintenanceIds.value = payload.archiveIds
  arrived.myMaintenance = true
  refreshDots()
}

/** 「维护档案配置」：MaintenanceConfigPanel 报上来的档案 id。 */
function onConfigDotState(payload: { archiveIds: number[] }): void {
  configArchiveIds.value = payload.archiveIds
  arrived.maintenanceConfig = true
  refreshDots()
}

// 注：切页签的 `onTabChange` 已在上面（Phase 161：同步地址栏 + 按需刷新 + 重算红点），
// 旧的「只 refreshDots、不重拉数据」版本已删除 —— 那正是「点页签还是旧数据」的根因。

// --------------------------------------------------------------- 项目档案审核

const archiveReviewVisible = ref(false)
const archiveReviewTarget = ref<ArchiveRow | null>(null)
const archiveReviewAction = ref<'approve' | 'reject'>('approve')
const archiveRejectReason = ref('')
const submitting = ref(false)
/** 审核弹窗材料清单（Phase 154 §4.3：唯一数据源 `review-materials`）。 */
const reviewMaterials = ref<ReviewMaterialRow[]>([])
const reviewMaterialsLoading = ref(false)

const archiveCompareVisible = ref(false)
const archiveCompareLoading = ref(false)

/**
 * Phase 90 §2.5.2（`docs/phase90-archive-delete-list-parity-review-diff.md`）：
 * 审核比对改为 **一张表一块 · 原件 ↔ 修改件并排**。
 *
 * - **配对键 = `archive_form_instance.id`**：右栏（`listArchiveReviewFormInstances`，
 *   后端已按 §2.5.1 `only_changed` 收窄为**只含本次改过的表**）与左栏（**后端下发的
 *   `original_revision_id`** —— 该表本轮修改之前的**内容快照**）。
 * - ⚠️ **2026-10-16 回归修复**：左栏原按 `archive_version`（**文件版本**）配对，而那只在
 *   「免审直通」或**审核通过之后**才产生 ⇒ 审核人打开时必然配不到，**改过的材料也被显示成
 *   「无原件（新增）」**。现改取 `archive_revision` 内容快照并**按需渲染成 PDF**（与当前内容预览
 *   同一套渲染积木）。详见 `docs/phase134-history-version-pdf.md` §0.1。
 * - **未改的表整块不渲染** —— 数据源已在后端收窄，前端**不再兜一层过滤**。
 * - **原件按块懒渲染**（打开时只自动渲**第一块**，其余点「查看原件」再渲；首次约 5s，带 loading）。
 * - 「第 N 张」切换条随之删除（每块自带原件，切换条失去意义）。
 */
interface ReviewCompareBlock {
  /** 配对键 = `archive_form_instance.id`（两侧同键）。 */
  instanceId: number
  instance: FormInstance
  content: Record<string, unknown>
  /**
   * Phase 202 §12.4：**材料身份**（由 `form_instance_id` / `entry_id` 与 `reviewMaterials`
   * **精确配对**得到，不按数组顺序猜）。
   *
   * 维护档案的材料 = `maintenance_item`（实例回链 `entry_id`）；项目 / 手工档案
   * 材料就是表单实例本身（按 `form_instance_id` 命中）。配不上时为 `null`。
   */
  materialId: number | null
  /** 材料编号（`review_materials.entry_no`）。 */
  entryNo: string | null
  /** 材料展示名（后端下发的 `material_display_name`）。 */
  materialName: string | null
  ownerName: string | null
  ownerRole: string | null
  /** 内容版本号（材料最后一条 revision）。 */
  revisionNo: number | null
  changeType: ReviewMaterialRow['change_type'] | null
  /**
   * 原件 = **本轮修改之前的内容快照**（`archive_revision.id`，后端下发）。
   * `null` = 无原件（本轮新增 / 首次提交 / 判不出本轮起点）→ 左栏显示「无原件（新增）」。
   */
  originalRevisionId: number | null
  /** 原件的 blob URL（渲染出来的 PDF；**关窗时必须 revoke**）。 */
  originalUrl: string
  /** 原件 blob 本体（「下载原件核对」直接复用它，不二次请求）。 */
  originalBlob: Blob | null
  /** 原件 PDF 未就绪时的原因（转换中 / 失败），用于给出可操作提示。 */
  originalPending: string
  originalLoading: boolean
}

const reviewCompareBlocks = ref<ReviewCompareBlock[]>([])

/**
 * 审核类型中文名（Phase 101 收尾补全）：五态都要有名字，别再漏成「项目档案归档」。
 *
 * `ARCHIVE_SUBMIT` = 项目档案常规归档提交；`ARCHIVE_AMEND` / `ARCHIVE_AMEND_DRAFT`
 * 是归档后修改链的两态（提交审核 / 修改中草稿）。
 */
function archiveReviewLabel(item: ArchiveRow | null): string {
  if (item?.review_kind === 'ARCHIVE_DELETE') return '删除申请'
  if (item?.review_kind === 'ARCHIVE_EDIT') return '信息修改'
  if (item?.review_kind === 'ARCHIVE_AMEND') return '归档后修改'
  if (item?.review_kind === 'ARCHIVE_AMEND_DRAFT') return '归档后修改'
  return '归档提交'
}

function formatTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** 是否是「归档后修改」（需要变更摘要 + 只列变化材料）。 */
const isAmendReview = computed(
  () =>
    archiveReviewTarget.value?.review_kind === 'ARCHIVE_AMEND' ||
    archiveReviewTarget.value?.review_kind === 'ARCHIVE_AMEND_DRAFT',
)
const isDeleteReview = computed(
  () => archiveReviewTarget.value?.review_kind === 'ARCHIVE_DELETE',
)
/** 首次归档提交：显示「本次提交材料」全量（Phase 155：表格材料才有「查看」入口）。 */
const isSubmitReview = computed(
  () => !isAmendReview.value && !isDeleteReview.value,
)
/** 对比弹窗标题：按 `review_kind` 说人话（Phase 155）。 */
const compareDialogTitle = computed(() => {
  const kind = archiveReviewTarget.value?.review_kind
  if (kind === 'ARCHIVE_AMEND' || kind === 'ARCHIVE_AMEND_DRAFT') return '原件与本次修改'
  if (kind === 'ARCHIVE_EDIT') return '档案修改：本次填报内容'
  if (kind === 'ARCHIVE_SUBMIT' || (!kind && isSubmitReview.value)) return '本次提交的表格材料'
  return '档案材料'
})

/** 本次变更计数（只对「归档后修改」有意义）。 */
const reviewChangeCounts = computed(() => {
  const counts = { modified: 0, added: 0, deleted: 0 }
  for (const row of reviewMaterials.value) {
    if (row.change_type === 'MODIFIED') counts.modified += 1
    else if (row.change_type === 'ADDED') counts.added += 1
    else if (row.change_type === 'DELETED') counts.deleted += 1
  }
  return counts
})

/** 变更类型中文标签（材料行前置）。 */
function changeTypeLabel(type: ReviewMaterialRow['change_type']): string {
  if (type === 'ADDED') return '新增'
  if (type === 'MODIFIED') return '修改'
  if (type === 'DELETED') return '删除'
  return '未变'
}

/**
 * 材料展示名（Phase 202 §6）：**只读后端下发的 `material_display_name`**。
 *
 * ⚠️ 以前是 `row.title || row.form_name || row.file_name || 材料 #id` —— `title` 一空就
 * 回落到**表单名**，页面看起来像「在删一张表」，同一张表的两份材料长得一模一样
 * （审核人无法确认删的是谁的哪一份）。兜底层级已收进后端 `review_material_display_name`，
 * 前端不再各写一套。
 */
function materialDisplayName(row: ReviewMaterialRow): string {
  return row.material_display_name || `材料 #${row.material_id}`
}

/** 「原表」文案：表单编号 + 表单名（表单信息**只**出现在这里，不冒充材料名）。 */
function materialFormText(row: ReviewMaterialRow): string {
  if (row.material_type !== 'FORM') return '—'
  const no = (row.form_no ?? '').trim()
  const name = (row.form_name ?? '').trim()
  if (!no && !name) return '—'
  return [no, name].filter(Boolean).join(' ')
}

/** 「归属人」文案：姓名（角色标签由 `RoleTag` 在模板里另渲染，这里只兜姓名）。 */
function materialOwnerText(row: ReviewMaterialRow): string {
  return row.owner_name ?? '—'
}

/** 「内容版本」文案：`v3` / `—`。 */
function materialRevisionText(revisionNo: number | null): string {
  return revisionNo === null || revisionNo === undefined ? '—' : `v${revisionNo}`
}

type ReviewMaterialGroupKey = 'deleted' | 'added' | 'modified' | 'submit'

interface ReviewMaterialGroup {
  key: ReviewMaterialGroupKey
  title: string
  rows: ReviewMaterialRow[]
}

/**
 * 材料清单分组（Phase 202 §5.1 / §5.2）。
 *
 * - **归档后修改**：删除 / 新增 / 修改**分开成三块** —— 删除块排最前（审核人最需要先确认
 *   「删的是哪一份」），空块不渲染；
 * - 其它审核类型（归档提交 / 信息修改）：一批显示，沿用原「本次提交材料」标题。
 */
const reviewMaterialGroups = computed<ReviewMaterialGroup[]>(() => {
  if (!isAmendReview.value) {
    return [
      {
        key: 'submit',
        title: '',
        rows: reviewMaterials.value,
      },
    ]
  }
  const pick = (type: ReviewMaterialRow['change_type']) =>
    reviewMaterials.value.filter((row) => row.change_type === type)
  const deleted = pick('DELETED')
  const added = pick('ADDED')
  const modified = pick('MODIFIED')
  const groups: ReviewMaterialGroup[] = [
    { key: 'deleted', title: `本次删除材料（${deleted.length}）`, rows: deleted },
    { key: 'added', title: `本次新增材料（${added.length}）`, rows: added },
    { key: 'modified', title: `本次修改材料（${modified.length}）`, rows: modified },
  ]
  return groups.filter((group) => group.rows.length > 0)
})

/** 高亮一次（点击「删除 N 份」滚动定位后闪一下，Phase 202 §5.3）。 */
const highlightedGroup = ref<ReviewMaterialGroupKey | ''>('')

/**
 * 摘要计数可点击（Phase 202 §5.3）：滚动到对应材料块并高亮一次，**不打开新页面**。
 */
function focusReviewGroup(key: ReviewMaterialGroupKey): void {
  const el = document.getElementById(`review-material-group-${key}`)
  if (!el) return
  el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  highlightedGroup.value = key
  window.setTimeout(() => {
    if (highlightedGroup.value === key) highlightedGroup.value = ''
  }, 1600)
}

/**
 * 预览文件材料（Phase 155 → **Phase 156**）：走**后端转 PDF + `PdfViewer`**，在**页面内弹窗**打开。
 *
 * Phase 156 起不再由本页持有弹窗状态 —— 统一调 `openPdfPreview`（实例挂在 `MainLayout`），
 * 这样「审核弹窗里点预览」不会在本页再叠一层 el-dialog。
 * 同一时间只允许一个预览：`openPdfPreview` 内部会用新的那次作废上一笔（`requestSeq`）。
 */
async function onPreviewReviewFile(row: ReviewMaterialRow): Promise<void> {
  await pdfPreview.openPdfPreview({
    title: materialDisplayName(row),
    load: () => previewMaterialPdf(row.material_id),
    download: () => downloadMaterialFile(row.material_id, row.file_name),
    downloadLabel: '下载原件',
  })
}

async function onDownloadReviewFile(row: ReviewMaterialRow): Promise<void> {
  try {
    await downloadMaterialFile(row.material_id, row.file_name)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '下载材料文件失败')
  }
}

async function loadReviewMaterials(archiveId: number): Promise<void> {
  reviewMaterialsLoading.value = true
  try {
    reviewMaterials.value = await listArchiveReviewMaterials(archiveId)
  } catch {
    // 材料清单只是「看本次审什么」，失败不阻断审核动作（弹窗仍能通过 / 退回）
    reviewMaterials.value = []
  } finally {
    reviewMaterialsLoading.value = false
  }
}

/**
 * 审核弹窗里**直接内联**的填报内容（2026-11-20 用户口径）。
 *
 * 用户截图原话：「提交之后审核界面两个查看是重复的，可以直接文档的内容省略查看步骤」。
 * 原来材料行「查看填报内容」和区块标题「查看表格材料」打开的是**同一个**对比弹窗，
 * 而那个弹窗的右栏就是这段只读内容 —— 于是审核人要「点两次才看到内容」。
 * 现在内容直接铺在材料行下面，对比弹窗只留给**真的有原件可比**的场景（归档后修改）。
 *
 * 配对口径与对比弹窗**完全一致**（都走 `findReviewMaterialForInstance`），
 * 别再各写一套「按数组顺序猜」的匹配。
 */
const reviewFormInstances = ref<FormInstance[]>([])
const reviewFormInstancesLoading = ref(false)

async function loadReviewFormInstances(archiveId: number, onlyChanged: boolean): Promise<void> {
  reviewFormInstancesLoading.value = true
  try {
    reviewFormInstances.value = await listArchiveReviewFormInstances(archiveId, onlyChanged)
  } catch {
    // 内容加载失败不阻断审核：材料行会退回「查看填报内容」按钮
    reviewFormInstances.value = []
  } finally {
    reviewFormInstancesLoading.value = false
  }
}

/** 材料行 → 它的填报实例（内含只读渲染要的 `fields` / `content` / `form.form_type`）。 */
const reviewInlineForms = computed(() => {
  const map = new Map<number, FormInstance>()
  for (const instance of reviewFormInstances.value) {
    const material = findReviewMaterialForInstance(instance)
    if (material) map.set(material.material_id, instance)
  }
  return map
})

function inlineFormFor(row: ReviewMaterialRow): FormInstance | null {
  if (row.material_type !== 'FORM') return null
  return reviewInlineForms.value.get(row.material_id) ?? null
}

async function openArchiveReview(item: ArchiveRow): Promise<void> {
  archiveReviewTarget.value = item
  archiveReviewAction.value = 'approve'
  archiveRejectReason.value = ''
  reviewMaterials.value = []
  reviewFormInstances.value = []
  archiveReviewVisible.value = true
  await loadReviewMaterials(item.id)
  // 没有表格材料（纯文件 / 删除申请）就不必拉实例
  if (reviewMaterials.value.some((row) => row.material_type === 'FORM')) {
    await loadReviewFormInstances(item.id, item.review_kind !== 'ARCHIVE_SUBMIT')
  }
}

/**
 * Phase 169：删除审核弹窗的「查看档案」—— 在**新标签页**打开档案材料清单。
 *
 * 为什么必须是新标签页、不能 `router.push`：审核结论（通过 / 退回 + 退回原因）都活在
 * 本页弹窗的状态里，当前页一跳转就全丢；审核人只是**想看看材料再决定**，看完还要回来
 * 点通过 / 退回。所以这里只 `router.resolve` 出地址、交给浏览器开新页，本页不动。
 *
 * 目标地址复用档案中心的深链 `/archives?archive_id=<id>&tab=content`
 * （Phase 55 / 161：`tab=content` 直接落「材料清单」页签，管理端 / 教师端都认这个入口）。
 *
 * ⚠️ **不用 `window.open(href, '_blank', 'noopener,noreferrer')`**：带 `noopener` 时
 * `window.open()` 按规范**永远返回 `null`**（Chrome / Firefox / Safari 一致），
 * 于是「被拦截」与「打开成功」再也分不出来 —— 每次点都会误报「浏览器阻止了新标签页」。
 * 这里改为先拿窗口引用、再手动 `opener = null`（与 `noopener` 等价，且同源地址不需要
 * `noreferrer`），返回值才有意义：`null` 才是真被拦。
 */
function viewArchiveForReview(): void {
  const archiveId = archiveReviewTarget.value?.id
  if (!archiveId) return
  const href = router.resolve({
    path: '/archives',
    query: {
      archive_id: String(archiveId),
      tab: 'content',
    },
  }).href
  const opened = window.open(href, '_blank')
  if (!opened) {
    ElMessage.warning('浏览器阻止了新标签页，请允许弹窗后重试')
    return
  }
  // `noopener` 语义：新页拿不到本页的 `window.opener`，无法反向操纵审核弹窗
  opened.opener = null
}

/** Phase 134：**按块懒渲染**原件（= 该版本内容快照渲染出的 PDF）；已加载 / 加载中则跳过。 */
async function loadBlockOriginal(block: ReviewCompareBlock): Promise<void> {
  if (block.originalRevisionId === null || block.originalUrl || block.originalLoading) return
  block.originalLoading = true
  block.originalPending = ''
  try {
    const blob = await fetchRevisionPdfBlob(block.originalRevisionId)
    block.originalUrl = URL.createObjectURL(blob)
    block.originalBlob = blob
  } catch (err) {
    block.originalPending = '原件渲染失败，可点「查看原件」重试'
    notifyError(err instanceof Error ? err.message : '加载原件失败')
  } finally {
    block.originalLoading = false
  }
}

/**
 * 为一条表单实例找到**它对应的材料行**（Phase 202 §12.4：**精确配对，禁止按数组顺序猜**）。
 *
 * 两把键各自独立命中，先后无关：
 * 1. `instance.entry_id` → `material_id`（维护档案：材料 = `maintenance_item`，实例回链它）；
 * 2. `instance.id` → `form_instance_id`（项目 / 手工档案：材料就是表单实例本身）。
 *
 * 都配不上 → `null`（该块照常渲染内容，但**不编造**材料身份）。
 */
function findReviewMaterialForInstance(instance: FormInstance): ReviewMaterialRow | null {
  const entryId = instance.entry_id ?? null
  if (entryId !== null) {
    const byEntry = reviewMaterials.value.find((row) => row.material_id === entryId)
    if (byEntry) return byEntry
  }
  const instanceId = Number(instance.id)
  return (
    reviewMaterials.value.find((row) => row.form_instance_id === instanceId) ?? null
  )
}

/**
 * 对比块标题（Phase 202 §12.5 标准格式）：
 *
 * ```text
 * 材料：{entry_no 或 材料名}｜归属人：{姓名}｜原表：{编号 表名}｜内容版本：v{n}
 * ```
 *
 * `[删除]` 前缀在模板里用 danger 标签给，不混进这段文本。
 */
function compareBlockTitle(block: ReviewCompareBlock, idx: number): string {
  const formText = `${block.instance.form.form_no ?? '—'} ${block.instance.form.name ?? '—'}`
  // 材料身份缺失（老数据 / 极少数实例回链不到材料）：只报表单，不冒充材料
  if (block.materialId === null && !block.entryNo && !block.materialName) {
    return `表${idx + 1}｜${formText}`
  }
  const head = block.entryNo || block.materialName || `材料 #${block.materialId}`
  const owner = block.ownerName ?? '—'
  return `材料：${head}｜归属人：${owner}｜原表：${formText}｜内容版本：${materialRevisionText(block.revisionNo)}`
}

/** 对比右栏标题（Phase 202 §12.6）：删除材料说「删除前填报内容」，其余仍是「修改后（在线表格）」。 */
function compareRightPaneTitle(block: ReviewCompareBlock): string {
  return block.changeType === 'DELETED' ? '删除前填报内容' : '修改后（在线表格）'
}

async function openArchiveCompare(): Promise<void> {
  const item = archiveReviewTarget.value
  if (!item) return
  // 材料身份要和实例精确配对 —— 清单还没回来时先补齐（正常流程在打开审核弹窗时已加载）
  if (!reviewMaterials.value.length) await loadReviewMaterials(item.id)
  archiveCompareVisible.value = true
  archiveCompareLoading.value = true
  reviewCompareBlocks.value = []
  try {
    // 数据源：后端已按审核类型收窄（项目档案归档审核核对**全量**；归档后修改 / 档案修改
    // 只核对**本次改过的表**，Phase 90 §2.5.1）。左栏的**原件 revision 也由后端一并下发**
    // （`original_revision_id`）—— 前端**不再自己配对**（那正是 2026-10-16 回归的成因）。
    const onlyChanged = item.review_kind !== 'ARCHIVE_SUBMIT'
    let rows: FormInstance[] = []
    try {
      rows = await listArchiveReviewFormInstances(item.id, onlyChanged)
    } catch (err) {
      ElMessage.warning(err instanceof Error ? err.message : '暂无表格清单')
    }
    reviewCompareBlocks.value = rows.map((row) => {
      // Phase 202：材料身份**逐块精确取**（同一张表的多份材料各自命中自己的那一行）
      const material = findReviewMaterialForInstance(row)
      return {
        instanceId: Number(row.id),
        instance: row,
        content: (row.content ?? {}) as Record<string, unknown>,
        materialId: material ? material.material_id : null,
        entryNo: material?.entry_no ?? null,
        materialName: material?.material_display_name ?? null,
        ownerName: material?.owner_name ?? null,
        ownerRole: material?.owner_role ?? null,
        revisionNo: material?.revision_no ?? null,
        changeType: material?.change_type ?? null,
        originalRevisionId: row.original_revision_id ?? null,
        originalUrl: '',
        originalBlob: null,
        originalPending: '',
        originalLoading: false,
      }
    })
    // 只自动渲染**第一块**的原件（其余按块懒渲染）—— 打开即有一份可比对，又不至于预渲 N 份
    const first = reviewCompareBlocks.value[0]
    if (first) await loadBlockOriginal(first)
  } finally {
    archiveCompareLoading.value = false
  }
}

/** 对比区「原件」下载：**复用已经渲出来的那份 blob**（不二次请求、不另开端点）。 */
async function onDownloadOriginalVersion(block: ReviewCompareBlock): Promise<void> {
  if (!block.originalBlob) return
  try {
    saveBlob(block.originalBlob, `原件-${block.instance.form.form_no}.pdf`)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '下载原件失败')
  }
}

function closeArchiveCompare(): void {
  // ⚠️ blob URL 必须显式 revoke —— 否则每开一次比对就漏一块内存（整个会话累积）
  for (const block of reviewCompareBlocks.value) {
    if (block.originalUrl) URL.revokeObjectURL(block.originalUrl)
  }
  reviewCompareBlocks.value = []
}

async function submitArchiveReview(): Promise<void> {
  if (!archiveReviewTarget.value) return
  if (archiveReviewAction.value === 'reject' && !archiveRejectReason.value.trim()) {
    ElMessage.warning('退回必须填写退回原因')
    return
  }
  submitting.value = true
  try {
    await reviewArchiveRecord(archiveReviewTarget.value.id, {
      action: archiveReviewAction.value,
      reject_reason:
        archiveReviewAction.value === 'reject' ? archiveRejectReason.value.trim() : null,
    })
    ElMessage.success(archiveReviewAction.value === 'approve' ? '审核已通过' : '审核已退回')
    archiveReviewVisible.value = false
    await loadReview()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '审核失败')
  } finally {
    submitting.value = false
  }
}

// ------------------------------------------------------ 生命周期（Phase 161）
/**
 * Phase 161：订阅已由查询层在 `defineRealtimeQuery` 时建立（见上方），
 * 这里只剩「首屏加载 + 激活/卸载」三件事。
 *
 * 顺序要求：**先注册（setup）+ 再发首屏请求（onMounted）**。旧实现反过来
 * （`await loadReview()` 之后才 `onRealtime`），启动窗口里的事件全丢。
 */
onMounted(async () => {
  activateTab(tab.value)
  // 红点账本需要「待我审核」的 id 快照：不管当前在哪个页签都先取一次
  if (canArchiveReview.value) await loadReview()
  // Phase 158：红点只看「自上次查看后有没有新东西」，不依赖任何计数接口
  // 首次进入：先算一遍（此时各面板还没有数据 → 不会亮），数据回来后再由 `dot-state` 重算
  refreshDots()
})

/**
 * keep-alive 回来：**首次激活跳过**（首次挂载已经加载过），之后按「脏 / 超 TTL」决定。
 *
 * 没有这个钩子就是「切走再回来还是旧数据」—— 页面被缓存了，`onMounted` 不会重跑。
 * 30 秒内回来（点进详情又退回）直接用缓存，连 spinner 都不转。
 */
let firstActivation = true
onActivated(() => {
  if (firstActivation) {
    firstActivation = false
    return
  }
  void refreshTab(tab.value)
})

onBeforeUnmount(() => {
  for (const handle of ALL_TAB_HANDLES) handle.dispose()
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <el-tabs v-model="tab" @tab-change="onTabChange">
        <el-tab-pane v-if="canProjectView && !isDepartment" name="projects">
          <template #label>
            <!--
              Phase 158：**不再是数字**，只一个小圆点 ——「有自上次查看后新出现的东西」。
              教研 = 新项目档案 或 新的待配置项目；学院 = 新项目 或 新的待配置项目
              （学院看不到自己刚下发的项目，故不按「我发布的」判，见 `refreshDots`）。
            -->
            <span class="tab-label">
              <!--
                Phase 342（2026-12-05 用户口径）：「项目档案」→「**项目发布**」。
                只改**文案**，`name="projects"` 深链 / 能力位 / 兜底逻辑一律不动（`phase232` 有钉）。
              -->
              项目发布
              <TabDot :show="dots.project" />
            </span>
          </template>
          <!-- Phase 55：学院（院系管理员）走「项目下发 + 项目进度」；教研室仍用项目档案工作台 -->
          <CollegeProjectPanel
            v-if="isCollege"
            ref="collegeProjectRef"
            :review-archive-ids="reviewArchiveIds"
            @go-review="onGoReview"
            @dot-state="onCollegeDotState"
          />
          <ProjectArchiveBoard
            v-else
            ref="projectBoardRef"
            @dot-state="onBoardDotState"
          />
        </el-tab-pane>

        <!-- ------------------------------------------------- 当期档案（Phase 233） -->
        <!--
          2026-11-20 用户裁决：教研室主任 / 院系管理员 / 超管在「当期档案」里看到
          **当前学年全部档案的进展**，范围各不同（本室 / 本院 / 全部，由后端 `data_scope` 收口），
          并保留逐条与按教研室的「催办」（原来在维护档案配置里）。
        -->
        <el-tab-pane v-if="canCurrentYear" name="current-year">
          <template #label>
            <span class="tab-label">当期档案</span>
          </template>
          <CurrentYearArchivesPanel />
        </el-tab-pane>

        <!-- -------------------------------------------------- 待我审核（项目档案） -->
        <!--
          Phase 43：**维护档案配置** —— 学院（本院教研室/教师）与教研室（本室教师）
          各一个入口，配置日常维护项（不依赖学院项目）。教师端不出现（按角色 v-if）。
        -->
        <el-tab-pane v-if="isSuper && canProjectView" name="maintenance-config">
          <template #label>
            <!-- Phase 158：有新配置（更大的 archive_id）→ 小圆点；进入即灭 -->
            <span class="tab-label">
              维护档案配置
              <TabDot :show="dots.maintenanceConfig" />
            </span>
          </template>
          <MaintenanceConfigPanel ref="maintenanceConfigRef" @dot-state="onConfigDotState" />
        </el-tab-pane>

        <!-- ---------------------- Phase 53：维护档案（只管自己，不配下级） -->
        <el-tab-pane v-if="canSelfMaintain" name="my-maintenance">
          <template #label>
            <!-- Phase 158：新分配 / 新建的维护档案 → 小圆点；进入即灭 -->
            <span class="tab-label">
              维护档案
              <TabDot :show="dots.myMaintenance" />
            </span>
          </template>
          <MyMaintenancePanel ref="myMaintenanceRef" @dot-state="onMyMaintenanceDotState" />
        </el-tab-pane>
        <el-tab-pane v-if="canArchiveReview" name="review">
          <template #label>
            <!-- Phase 158：自上次查看后新进入审核队列 → 小圆点；进入即灭 -->
            <span class="tab-label">
              待我审核
              <TabDot :show="dots.review" />
            </span>
          </template>
          <!-- Phase 161：首次加载盖一层 loading；后台刷新（已有旧数据）不遮罩，只更新内容 -->
          <div v-loading="reviewLoading" class="review-list">
            <!-- Phase 348：审核表格搜索筛选（名称 / 编号 / 提交人）+ 列头排序 -->
            <div v-if="reviewArchives.length > 0" class="review-toolbar">
              <el-input
                v-model="reviewKeyword"
                clearable
                size="small"
                placeholder="搜索档案名称 / 编号 / 提交人"
                style="width: 280px"
              />
            </div>
            <el-empty
              v-if="reviewArchives.length === 0"
              description="当前没有待你审核的项目档案（维护档案免审直通，不进待审）"
              :image-size="60"
            />
            <el-table
              v-else
              :data="reviewPageRows"
              border
              size="small"
              max-height="420"
              @sort-change="onReviewSortChange"
            >
              <el-table-column label="类型" width="140">
                <template #default="{ row }">
                  <el-tag
                    size="small"
                    :type="
                      row.review_kind === 'ARCHIVE_DELETE'
                        ? 'danger'
                        : row.review_kind === 'ARCHIVE_EDIT'
                          ? 'warning'
                          : 'success'
                    "
                  >
                    {{ archiveReviewLabel(row as ArchiveRow) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="archive_no" label="档案编号" width="180" show-overflow-tooltip sortable="custom" />
              <el-table-column prop="name" label="档案名称" min-width="220" show-overflow-tooltip sortable="custom" />
              <el-table-column prop="submitter_name" label="提交人" width="160" sortable="custom">
                <template #default="{ row }">
                  <span class="person-cell">
                    <!-- 2026-10-05 修复：项目档案由负责人提交，提交人 ≠ 建档人（uploader） -->
                    {{ (row as ArchiveRow).submitter_name ?? (row as ArchiveRow).uploader_name ?? '—' }}
                    <RoleTag
                      :role="
                        (row as ArchiveRow).submitter_role ??
                        (row as ArchiveRow).uploader_role ??
                        null
                      "
                    />
                  </span>
                </template>
              </el-table-column>
              <el-table-column prop="updated_at" label="提交时间" width="170" sortable="custom">
                <template #default="{ row }">{{ formatTime((row as ArchiveRow).updated_at ?? null) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="100" fixed="right">
                <template #default="{ row }">
                  <el-button link type="success" @click="openArchiveReview(row as ArchiveRow)">审核</el-button>
                </template>
              </el-table-column>
            </el-table>
            <TablePager v-model:page="reviewPage" :total="filteredReviewArchives.length" />
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <!-- ------------------------------------------------------------ 档案审核 -->
    <!-- Phase 154 §4：审核弹窗**一屏完成** —— 头部信息 + 本次变更摘要 + 材料清单 + 审核结论。
         不再有独立的「档案文件」区块（它对文件材料 / 维护档案经常是空的，
         审核人根本看不到「本次审什么」）。 -->
    <!-- 宽度 1080px（2026-11-20）：填报内容内联后 900px 装不下 8 列的表，右侧「毕业生数」会被藏进横向滚动 -->
    <AppFormDialog v-model="archiveReviewVisible" title="审核" width="1080px">
      <div class="review-dialog">
        <!-- 头部：类型 / 档案 / 提交人 / 提交时间 -->
        <div class="review-head">
          <div class="review-head-line">
            <span class="review-head-label">审核</span>
            <el-tag
              :type="
                isDeleteReview
                  ? 'danger'
                  : archiveReviewTarget?.review_kind === 'ARCHIVE_EDIT'
                    ? 'warning'
                    : 'success'
              "
            >
              {{ archiveReviewLabel(archiveReviewTarget) }}
            </el-tag>
          </div>
          <div class="review-head-line">
            <span class="review-head-label">档案</span>
            <span>{{ archiveReviewTarget?.archive_no }} {{ archiveReviewTarget?.name }}</span>
          </div>
          <div class="review-head-line">
            <span class="review-head-label">提交人</span>
            <span class="person-cell">
              <!-- 与列表**同源**：真实提交人（`submitter_*`），不用建档人 `uploader_*` -->
              {{
                archiveReviewTarget?.submitter_name ??
                archiveReviewTarget?.uploader_name ??
                '—'
              }}
              <RoleTag
                :role="
                  archiveReviewTarget?.submitter_role ??
                  archiveReviewTarget?.uploader_role ??
                  null
                "
              />
            </span>
          </div>
          <div class="review-head-line">
            <span class="review-head-label">提交时间</span>
            <span>{{ formatTime(archiveReviewTarget?.updated_at ?? null) }}</span>
          </div>
        </div>

        <!-- 本次变更：仅「归档后修改」。计数可点击定位到对应材料块（Phase 202 §5.3）。 -->
        <section v-if="isAmendReview" class="review-block">
          <div class="review-block-title">本次变更</div>
          <div class="review-change-line">
            <span class="review-change-counts">
              修改
              <el-button
                link
                type="warning"
                :disabled="!reviewChangeCounts.modified"
                @click="focusReviewGroup('modified')"
              >
                {{ reviewChangeCounts.modified }} 份
              </el-button>
              · 新增
              <el-button
                link
                type="success"
                :disabled="!reviewChangeCounts.added"
                @click="focusReviewGroup('added')"
              >
                {{ reviewChangeCounts.added }} 份
              </el-button>
              · 删除
              <el-button
                link
                type="danger"
                :disabled="!reviewChangeCounts.deleted"
                @click="focusReviewGroup('deleted')"
              >
                {{ reviewChangeCounts.deleted }} 份
              </el-button>
            </span>
            <el-button link type="primary" @click="openArchiveCompare">
              查看原件与本次修改
            </el-button>
          </div>
        </section>

        <!--
          删除申请：只显示删除说明，不列材料（Phase 169：补「查看档案」出门）。
          审核人以前只能看到档案号 + 档案名就要点「通过」，等于闭眼删；
          真正的材料清单仍留在新标签页的档案详情里，这里只给入口，不再把清单塞回弹窗。
        -->
        <section v-if="isDeleteReview" class="review-block">
          <div class="review-block-title">删除申请</div>
          <div class="review-delete-note">
            申请删除：整个档案。<br />
            通过后进入删除流程（可在「含已删除」筛选中恢复）；退回则保持原样。
          </div>
          <div class="review-delete-actions">
            <el-button link type="primary" @click="viewArchiveForReview">查看档案</el-button>
            <span class="review-delete-hint">在新标签页查看档案内容和材料，审核弹窗会保留。</span>
          </div>
        </section>

        <!--
          材料清单（Phase 202）：删除 / 新增 / 修改**分块**，每行显示**材料身份**
          （材料名 · 材料编号 · 归属人 · 原表 · 内容版本）—— 表单名只作「原表」，不冒充材料名。

          2026-11-20 用户口径：「审核界面两个查看是重复的，可以直接文档的内容省略查看步骤」——
          区块标题旁的「查看表格材料 / 查看本次修改」已删除，填报内容**内联**在材料行下方。
        -->
        <section v-else class="review-block">
          <div class="review-block-title">
            <span>{{ isSubmitReview ? '本次提交材料' : '本次变更材料' }}</span>
          </div>
          <div v-loading="reviewMaterialsLoading || reviewFormInstancesLoading" class="review-materials">
            <div
              v-for="group in reviewMaterialGroups"
              :id="`review-material-group-${group.key}`"
              :key="group.key"
              class="review-material-group"
              :class="{ 'is-highlight': highlightedGroup === group.key }"
            >
              <div v-if="group.title" class="review-material-group-title">{{ group.title }}</div>
              <div
                v-for="row in group.rows"
                :key="row.material_id"
                class="review-material-row"
                :class="{ 'is-deleted': row.change_type === 'DELETED' }"
              >
                <div class="review-material-line">
                <div class="review-material-main">
                  <div class="review-material-head">
                    <el-tag size="small" :type="row.material_type === 'FILE' ? 'info' : 'success'">
                      {{ row.material_type === 'FILE' ? '文件材料' : '在线表格' }}
                    </el-tag>
                    <el-tag
                      v-if="isAmendReview && row.change_type !== 'UNCHANGED'"
                      size="small"
                      class="review-change-tag"
                      :type="row.change_type === 'DELETED' ? 'danger' : 'warning'"
                      effect="dark"
                    >
                      {{ changeTypeLabel(row.change_type) }}
                    </el-tag>
                    <span class="review-material-name">{{ materialDisplayName(row) }}</span>
                  </div>
                  <div class="review-material-ident">
                    <span class="review-material-ident-item">
                      材料编号：{{ row.entry_no ?? '—' }}
                    </span>
                    <span class="review-material-ident-item">
                      归属人：{{ materialOwnerText(row) }}
                      <RoleTag :role="row.owner_role" />
                    </span>
                    <span
                      v-if="row.material_type === 'FORM'"
                      class="review-material-ident-item"
                    >
                      原表：{{ materialFormText(row) }}
                    </span>
                    <span v-else class="review-material-ident-item">
                      文件：{{ row.file_name ?? '—' }}（{{
                        row.file_size === null ? '—' : formatAttachmentSize(row.file_size)
                      }}）
                    </span>
                    <span class="review-material-ident-item">
                      {{ row.change_type === 'DELETED' ? '删除前内容版本' : '内容版本' }}：{{
                        materialRevisionText(row.revision_no)
                      }}
                    </span>
                  </div>
                </div>
                <span class="review-material-acts">
                  <template v-if="row.material_type !== 'FORM'">
                    <el-tooltip
                      :disabled="row.preview_available"
                      content="该类型不支持在线预览，请下载"
                      placement="top"
                    >
                      <span>
                        <el-button
                          link
                          type="primary"
                          size="small"
                          :disabled="!row.preview_available"
                          @click="onPreviewReviewFile(row)"
                        >
                          预览
                        </el-button>
                      </span>
                    </el-tooltip>
                    <el-button
                      link
                      type="primary"
                      size="small"
                      @click="onDownloadReviewFile(row)"
                    >
                      下载
                    </el-button>
                  </template>
                </span>
                </div>
                <!--
                  表格材料：填报内容直接铺在这里（2026-11-20 用户口径「省略查看步骤」）。
                  取不到实例（如删除材料没有当前实例）时，才退回「查看填报内容」按钮。
                -->
                <div v-if="row.material_type === 'FORM'" class="review-material-form">
                  <div
                    v-if="inlineFormFor(row)"
                    class="review-material-form-body"
                  >
                    <FormRenderer
                      :fields="inlineFormFor(row)!.fields"
                      :form-type="inlineFormFor(row)!.form.form_type"
                      :model-value="inlineFormFor(row)!.content"
                      :editable="false"
                    />
                  </div>
                  <el-button
                    v-else
                    link
                    type="primary"
                    size="small"
                    @click="openArchiveCompare"
                  >
                    {{ row.change_type === 'DELETED' ? '查看删除前填报内容' : '查看填报内容' }}
                  </el-button>
                </div>
              </div>
            </div>
            <el-empty
              v-if="!reviewMaterialsLoading && reviewMaterials.length === 0"
              :description="isAmendReview ? '本轮没有变化的材料' : '本次没有材料'"
            />
          </div>
        </section>

        <!-- 审核结论（固定底部） -->
        <section class="review-block review-conclusion">
          <div class="review-block-title">审核结论</div>
          <el-radio-group v-model="archiveReviewAction">
            <el-radio value="approve">通过</el-radio>
            <el-radio value="reject">退回</el-radio>
          </el-radio-group>
          <el-input
            v-if="archiveReviewAction === 'reject'"
            v-model="archiveRejectReason"
            type="textarea"
            :rows="3"
            class="review-reject-reason"
            placeholder="必填，例如：材料不是最终版本 / 表18-1 第 7 列未填写"
          />
          <el-alert
            v-else-if="isDeleteReview"
            type="warning"
            :closable="false"
            title="这是删除申请：通过后档案会被删除（可在「含已删除」筛选中恢复）；退回则档案保持原样。"
          />
        </section>
      </div>
      <template #footer>
        <el-button @click="archiveReviewVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitArchiveReview">确认</el-button>
      </template>
    </AppFormDialog>

    <!--
      审核端原件 / 修改件比对（Phase 90 §2.5.2）：**一张表一块**，左右并排。
      右栏只含后端 `only_changed` 收窄后的「本次改过的表」，未改的整块不渲染。
    -->
    <el-dialog
      v-model="archiveCompareVisible"
      :title="compareDialogTitle"
      width="96%"
      @closed="closeArchiveCompare"
    >
      <div v-loading="archiveCompareLoading" class="archive-compare-blocks">
        <section
          v-for="(block, idx) in reviewCompareBlocks"
          :key="block.instanceId"
          class="archive-compare-block"
        >
          <div class="archive-compare-block-head">
            <span class="archive-compare-block-title">
              <el-tag
                v-if="block.changeType === 'DELETED'"
                size="small"
                type="danger"
                effect="dark"
              >
                删除
              </el-tag>
              {{ compareBlockTitle(block, idx) }}
            </span>
            <el-tag
              v-if="block.originalRevisionId === null"
              size="small"
              type="warning"
              effect="plain"
            >
              新增（无原件）
            </el-tag>
          </div>
          <div class="archive-compare-grid">
            <section class="archive-compare-pane">
              <!-- Phase 134：原件 = **本轮修改之前的内容快照**，按需渲染成 PDF（不再取文件版本） -->
              <div class="archive-compare-title">原件（本轮修改前）</div>
              <template v-if="block.originalRevisionId !== null">
                <PdfViewer v-if="block.originalUrl" :src="block.originalUrl" height="60vh" />
                <div v-else class="archive-original-empty">
                  <el-empty
                    :description="
                      block.originalLoading
                        ? '原件渲染中…（首次需转换）'
                        : block.originalPending || '原件尚未加载'
                    "
                    :image-size="60"
                  />
                  <div class="archive-original-actions">
                    <el-button
                      type="primary"
                      plain
                      :loading="block.originalLoading"
                      @click="loadBlockOriginal(block)"
                    >
                      查看原件
                    </el-button>
                    <el-button
                      plain
                      :disabled="!block.originalBlob"
                      @click="onDownloadOriginalVersion(block)"
                    >
                      下载原件核对
                    </el-button>
                  </div>
                </div>
              </template>
              <div v-else class="archive-original-empty">
                <el-empty description="无原件（新增）" :image-size="60" />
              </div>
            </section>
            <section class="archive-compare-pane">
              <!-- Phase 202 §12.6：删除材料的右栏是「删除前填报内容」，不再是「修改后」 -->
              <div class="archive-compare-title">{{ compareRightPaneTitle(block) }}</div>
              <FormRenderer
                :fields="block.instance.fields"
                :form-type="block.instance.form.form_type"
                :model-value="block.content"
                :editable="false"
              />
            </section>
          </div>
        </section>
        <el-empty
          v-if="!archiveCompareLoading && !reviewCompareBlocks.length"
          :description="
            archiveReviewTarget?.review_kind === 'ARCHIVE_EDIT'
              ? '没有可比对的新版本表格内容'
              : isAmendReview
                ? '本次修改里没有表格材料'
                : '本次提交里没有表格材料'
          "
          :image-size="60"
        />
      </div>
      <template #footer>
        <el-button @click="archiveCompareVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- Phase 156：预览弹窗已上移到 `MainLayout`（全站唯一实例）—— 本页不再挂。 -->
  </div>
</template>

<style scoped>
/* Phase 161：审核列表的加载占位（v-loading 需要一块有高度的区域） */
.review-list {
  min-height: 120px;
}

/* Phase 157：页签标签内联（文案 + 可选红点），不用裸文本节点 */
.tab-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.person-cell {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.archive-compare-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.archive-compare-pane {
  min-width: 0;
}

.original-image {
  display: block;
  max-width: 100%;
  max-height: 68vh;
  margin: 0 auto;
  object-fit: contain;
}

/* Phase 90 §2.5.2：一张表一块（原件 ↔ 修改件并排）。 */
.archive-compare-blocks {
  min-height: 120px;
}

.archive-compare-block + .archive-compare-block {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.archive-compare-block-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.archive-compare-block-title {
  font-weight: 600;
}

.archive-compare-title {
  margin-bottom: 8px;
  font-weight: 600;
}

.archive-original-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.archive-original-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

/* Phase 154 §4：审核弹窗新结构（头部信息 / 本次变更 / 材料清单 / 审核结论）。 */
.review-dialog {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.review-head {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.review-head-line {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.review-head-label {
  width: 56px;
  flex: none;
  color: var(--el-text-color-secondary);
}

.review-block-title {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
  padding-left: 8px;
  border-left: 3px solid var(--el-color-primary);
  font-weight: 600;
}

.review-change-line {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13px;
}

/* Phase 202 §5.3：三个计数各自可点（0 份为 disabled），点击滚动定位到对应材料块 */
.review-change-counts {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.review-materials {
  max-height: 320px;
  overflow-y: auto;
}

/* Phase 202 §5.1：材料清单按「删除 / 新增 / 修改」分块 */
.review-material-group + .review-material-group {
  margin-top: 10px;
}

.review-material-group-title {
  margin: 6px 0 2px;
  padding-left: 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-regular);
}

/* Phase 202 §5.3：点摘要计数滚动定位后高亮一次（1.6s 后自动褪去） */
.review-material-group.is-highlight {
  border-radius: 4px;
  background: var(--el-color-primary-light-9);
  transition: background-color 0.3s ease;
}

.review-material-row {
  padding: 8px 4px;
  border-bottom: 1px dashed var(--el-border-color-lighter);
  font-size: 13px;
}

/* 材料身份那一行（原 flex 布局搬到这一层，好让内联内容独占整行宽度） */
.review-material-line {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

/* 内联填报内容：弹窗只有 900px，长表给一块自带滚动的底板，别把审核按钮顶出屏幕 */
.review-material-form {
  margin: 6px 0 2px;
}

.review-material-form-body {
  max-height: 320px;
  overflow: auto;
  padding: 8px 10px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  background: var(--el-fill-color-lighter);
}

.review-material-row:last-child {
  border-bottom: none;
}

/* 删除材料整行淡红底：一眼看出「这一份是要删的」 */
.review-material-row.is-deleted {
  border-radius: 4px;
  background: var(--el-color-danger-light-9);
}

.review-material-main {
  flex: 1;
  min-width: 0;
}

.review-material-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.review-material-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Phase 202 §5.1：材料编号 / 归属人 / 原表 / 内容版本**各自成项**，不挤成一串 */
.review-material-ident {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-top: 4px;
  color: var(--el-text-color-secondary);
}

.review-material-ident-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.review-material-acts {
  display: inline-flex;
  flex: none;
  gap: 4px;
}

.review-change-tag {
  flex: none;
}

.review-delete-note {
  font-size: 13px;
  line-height: 1.8;
}

/* Phase 169：「查看档案」入口 + 一句「弹窗会保留」的说明 */
.review-delete-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 4px;
}

.review-delete-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.review-conclusion {
  padding-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.review-reject-reason {
  margin-top: 10px;
}

/* Phase 348：待我审核表格的搜索条 */
.review-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}

</style>
