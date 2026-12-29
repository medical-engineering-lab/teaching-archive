<script setup lang="ts">
/**
 * 首页工作台（Phase 16.7 → 25/26/27 三端 → **Phase 159 版式重做**）。
 *
 * ```text
 * ┌────────────────────────────────────────────────────────────┐
 * │ ① 指标条：4–5 张紧凑卡（92px），整卡可点                    │
 * ├──────────────────────────────────┬─────────────────────────┤
 * │ ② 待我处理（2/3）                 │ ③ 未读通知（1/3）        │
 * │    最多 5 条                      │    最多 5 条             │
 * ├──────────────────────────────────┴─────────────────────────┤
 * │ ④ 最近动态（整行一张卡，Tab 切换，最多 5 条）                │
 * │    ⚠️ 2026-11-18 起**教师端不渲染这一块**（用户裁决）        │
 * └────────────────────────────────────────────────────────────┘
 * ```
 *
 * **Phase 159 解决的三件事**（用户 2026-10-18 反馈「先 0 后跳、卡片空、分批冒」）：
 *
 * 1. **不出 0**：`ready` 为假时整页渲染**同尺寸骨架**，不渲染任何数字。
 *    早先 `cards` 在数据未到时是 `[]`，接口回来才长出来 → 数字 0 → 3/8/1 闪跳。
 * 2. **不分批冒**：`loadAll()` 用 `Promise.allSettled` 把当前角色需要的**全部**接口
 *    拉完再 `ready = true`，一次淡入；刷新时**保留旧数据**只转右上角小圈，
 *    失败保留旧数据 + 一行「刷新失败，点击重试」（不白屏、不整页转圈）。
 * 3. **不做大空白**：指标卡固定 92px、列表卡最多 5 条 40px 行，空态是一行灰字
 *    （不是 `el-empty` 的三行高插画）。
 *
 * 数据源（**不加后端接口**，全部沿用既有 API）：
 * ```text
 * 教师  GET /dashboard/workbench + /maintenance/summary + /maintenance/mine
 * 教研  GET /dashboard/workbench + /maintenance/assignments + /my-tasks
 * 学院  GET /dashboard/workbench + /maintenance/overview + /maintenance/batches
 * ```
 *
 * ⚠️ `maintenance:self:view` 不是「是教师」的判据（学院管理员也可能持有）——
 * 教师判定统一用 `roles.includes('TEACHER')`，与 MainLayout / 档案中心一致。
 */
import { computed, onActivated, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchMyTasks, fetchWorkbench, type Workbench, type WorkbenchNotificationRow } from '@/api/business'
import {
  fetchArchiveStatusSummary,
  searchArchives,
  type ArchiveRow,
  type ArchiveStatusSummary,
} from '@/api/archives'
import {
  fetchMaintenanceOverview,
  getMyMaintenanceSummary,
  listAssignments,
  listMyMaintenanceItems,
  listTaskBatches,
  type MaintenanceAssignmentRow,
  type MaintenanceItem,
  type MaintenanceOverview,
  type MaintenanceSummary,
  type TaskBatch,
} from '@/api/maintenance'
import { listForms } from '@/api/forms'
import { fetchUsersPage } from '@/api/organization'
import type { NotificationRow } from '@/api/notifications'
import { markAllNotificationsRead, markNotificationRead } from '@/api/notifications'
import { termLabel } from '@/utils/maintenanceStatus'
// Phase 245：「我的档案」的合并与分桶是**工作台与档案中心共用的一份口径**，
// 两边各写一套必然漂（曾出现「工作台已归档 1 / 档案中心 17」）
import {
  buildMyArchiveRows,
  countArchiveBuckets,
  rowsInBucket,
  type MyArchiveRow,
} from '@/utils/myArchives'
import { fetchAllPages } from '@/utils/fetchAllPages'
import { resolveCurrentAcademicYear } from '@/utils/currentAcademicYear'
import { useAuthStore } from '@/stores/auth'
import { emitNotificationsChanged, onNotificationsChanged } from '@/utils/notificationBus'
// Phase 161：工作台整体作为一个 query（主题 → 标脏 → 在屏才刷 → TTL），不再自己 onRealtime
import { defineRealtimeQuery, uniqueQueryKey } from '@/utils/realtimeQueries'
import { notifyError } from '@/utils/notify'
import MetricCard from '@/components/dashboard/MetricCard.vue'
import ActionQueue, { type ActionRow } from '@/components/dashboard/ActionQueue.vue'
import NotificationMiniCard from '@/components/dashboard/NotificationMiniCard.vue'
import RecentActivityCard, { type ActivityGroup } from '@/components/dashboard/RecentActivityCard.vue'
defineOptions({ name: 'DashboardView' })

const authStore = useAuthStore()
const router = useRouter()

/** 教师端：走「我的档案」口径（数据表）。 */
const isMine = computed(() => authStore.hasPermission('maintenance:self:view'))
/**
 * Phase 29 第 2 轮：教师版渲染判定统一按角色，避免学院管理员持有
 * `maintenance:self:view` 时被误判成教师。
 */
const isTeacher = computed(() => authStore.roles.includes('TEACHER'))
/** 学院端：先于 isMine 判断，不会误伤教师与教研室。 */
const isCollege = computed(() => authStore.roles.includes('COLLEGE_ADMIN'))
/** 教研 / 学院管理员才拥有「我维护的档案」页签；教师仍走档案中心。 */
const canUseMyMaintenanceCenter = computed(
  () =>
    authStore.hasPermission('maintenance:self:view') &&
    (authStore.roles.includes('DEPARTMENT_ADMIN') ||
      authStore.roles.includes('COLLEGE_ADMIN')),
)

/* ------------------------------------------------------------ 加载状态（Phase 159） */

/** 首次数据是否全部到位。`false` → 整页骨架，**不渲染 0**。 */
const ready = ref(false)
/** 是否正在刷新（有旧数据时只显示右上角小圈，不清空页面）。 */
const refreshing = ref(false)
/** 刷新失败的中文提示（保留旧数据，一行可重试）。 */
const refreshError = ref('')

const data = ref<Workbench | null>(null)
const summary = ref<MaintenanceSummary | null>(null)
const mineItems = ref<MaintenanceItem[]>([])
/** 教师：我负责的项目档案（Phase 245 起与档案中心同一个查询条件）。 */
const myArchives = ref<ArchiveRow[]>([])
/** 管理角色：档案状态汇总（Phase 246，与档案中心列表同一套筛选条件）。 */
const archiveSummary = ref<ArchiveStatusSummary | null>(null)
/** 汇总用的学年（与档案中心默认视图同一个值）。 */
const summaryYear = ref<number | null>(null)
const overview = ref<MaintenanceOverview | null>(null)
const recentBatches = ref<TaskBatch[]>([])
const recentConfigs = ref<MaintenanceAssignmentRow[]>([])
const reviewRows = ref<{ title: string; kind: string; time: string | null; id: number | null }[]>([])
const configUserNames = ref(new Map<number, string>())
const configFormNames = ref(new Map<number, string>())

/* ------------------------------------------------------------ 数据加载 */

/** 工作台聚合（指标 + 最近提交 + 最近归档 + 通知）：**所有角色都要**。 */
async function loadWorkbench(): Promise<void> {
  data.value = await fetchWorkbench()
}

/**
 * 教师：**与档案中心同源的两条查询**。
 *
 * ```text
 * 档案侧  responsible_user_id = 我 ∧ archive_type = PROJECT（分页拉全）
 * 材料侧  listMyMaintenanceItems（分页拉全）
 * ⇒ buildMyArchiveRows() 合并 ⇒ countArchiveBuckets() 出四个数字
 * ```
 *
 * ⚠️ 不要改回 `getMyMaintenanceSummary()`：那是**只数材料**的口径，2027 学年这位教师
 * 名下 23 份项目档案只有 7 条材料，于是工作台会把 16 份「待填报档案」和 16 份「已归档」
 * 全部漏掉（实测工作台「已归档 1」vs 档案中心「已归档 17」）。
 */
async function loadMyArchives(): Promise<void> {
  const [archives, items] = await Promise.all([
    fetchAllPages((page, pageSize) =>
      searchArchives({
        responsible_user_id: authStore.profile.id ?? undefined,
        archive_type: 'PROJECT',
        page,
        page_size: pageSize,
      }),
    ),
    fetchAllPages((page, pageSize) => listMyMaintenanceItems({ page, page_size: pageSize })),
  ])
  myArchives.value = archives
  mineItems.value = items
}

/** 教师：维护口径摘要 + 我维护中的档案（教研室主任仍用这条，口径没变）。 */
async function loadMine(): Promise<void> {
  if (!isMine.value) return
  if (isTeacher.value) {
    await loadMyArchives()
    return
  }
  const [sum, list] = await Promise.all([
    getMyMaintenanceSummary(),
    listMyMaintenanceItems({ page: 1, page_size: 10 }),
  ])
  summary.value = sum
  mineItems.value = list.items
}

/** 教师：合并行（与档案中心同一份数据、同一个函数）。 */
const myRows = computed<MyArchiveRow[]>(() =>
  buildMyArchiveRows(myArchives.value, mineItems.value),
)
/** 四张指标卡的数字（与档案中心四张状态卡同一个函数）。 */
const myBuckets = computed(() => countArchiveBuckets(myRows.value))

/** 教研：最近维护配置 + 待审核（任务项 / 档案）。 */
async function loadManage(): Promise<void> {
  const [assignments, mine, users, forms] = await Promise.all([
    listAssignments({ page: 1, page_size: 5 }),
    fetchMyTasks(),
    fetchUsersPage({ page: 1, page_size: 100 }),
    listForms(),
  ])
  recentConfigs.value = assignments.items
  configUserNames.value = new Map(users.items.map((u) => [u.id, u.real_name ?? u.username]))
  configFormNames.value = new Map(forms.map((f) => [f.id, f.name ?? `#${f.id}`]))

  const items = (mine.review_items ?? []).map((row) => ({
    title: row.title,
    kind: '任务项',
    time: row.submitted_at ?? null,
    id: row.id,
  }))
  const archives = (mine.review_archives ?? []).map((row) => ({
    title: `${row.archive_no} ${row.name}`,
    kind: '档案',
    time: row.updated_at ?? null,
    id: row.id,
  }))
  reviewRows.value = [...items, ...archives].slice(0, 5)
}

/**
 * 把后端返回的维护统计总览**归一成结构完整的一份**。
 *
 * Phase 160 热修：`MaintenanceOverview` 在 TS 里全是必填字段，但运行时什么都可能缺 ——
 * 后端少下发一个键、`data` 为 null、或者前端拿到的是老版本缓存结构。
 * 与其在每个 computed 里逐个补 `?.`（漏一个就白屏），不如在**入口处一次性补齐**，
 * 下游所有消费方都能按完整结构写。`departments` / `items` / `review` 是三个
 * 直接进渲染的数组/对象，缺了就必须补，不能赌。
 */
function normalizeOverview(raw: MaintenanceOverview | null): MaintenanceOverview | null {
  if (!raw || typeof raw !== 'object') return null
  return {
    ...raw,
    departments: Array.isArray(raw.departments) ? raw.departments : [],
    review: raw.review ?? { reviewing: 0, archived: 0 },
    items: raw.items ?? { total: 0, pending: 0, done: 0, completion_rate: 0 },
    projects: raw.projects ?? {},
    sources: raw.sources ?? {},
  }
}

/** 学院：维护统计总览 + 最近下发的项目。 */
async function loadCollege(): Promise<void> {
  const [ov, batches] = await Promise.all([
    fetchMaintenanceOverview(),
    listTaskBatches({ page: 1, page_size: 5 }),
  ])
  overview.value = normalizeOverview(ov)
  recentBatches.value = batches?.items ?? []
}

/** 当前角色需要的那几个接口（`first` = 是否首次加载，决定要不要容忍失败）。 */
/**
 * 管理角色（教研室 / 学院 / 超管）：档案状态汇总。
 *
 * ⚠️ 学年必须与档案中心默认视图**同一个值**（`resolveCurrentAcademicYear()`：is_current → 9 月兜底），
 * 否则卡片数的是全学年、列表只看当前学年，又变成两个口径。
 */
async function loadArchiveSummary(): Promise<void> {
  summaryYear.value = await resolveCurrentAcademicYear()
  archiveSummary.value = await fetchArchiveStatusSummary({ year: summaryYear.value })
}

async function loadRoleData(): Promise<void> {
  // 教师用「我的档案」合并口径（Phase 245），不看全院/全室汇总
  const summaryTask = isTeacher.value ? Promise.resolve() : loadArchiveSummary()
  if (isCollege.value) {
    await Promise.all([loadWorkbench(), loadCollege(), summaryTask])
    return
  }
  if (isMine.value) {
    await Promise.all([loadWorkbench(), loadMine(), summaryTask])
    return
  }
  await Promise.all([loadWorkbench(), loadManage(), summaryTask])
}

/**
 * 一次拉齐 → 全部结束才 `ready`（消除「指标到了、列表还没到」的分批冒）。
 *
 * 用 `allSettled` 而不是 `all`：任一接口失败**不该**让整页空白 ——
 * 首次加载失败时 `ready` 仍置真（渲染已有部分 + 顶部一行错误），
 * 用户至少能看到页面结构、点得到重试。
 */
async function loadAll(options: { initial: boolean }): Promise<void> {
  refreshError.value = ''
  if (!options.initial) refreshing.value = true
  const results = await Promise.allSettled([loadRoleData()])
  const failed = results.filter((r) => r.status === 'rejected')
  if (failed.length) {
    const reason = (failed[0] as PromiseRejectedResult).reason
    const text = reason instanceof Error ? reason.message : '数据加载失败'
    // 有旧数据时只在角落提示；首次加载失败时页面结构照常渲染（数字全是 —）
    refreshError.value = text
  }
  refreshing.value = false
  ready.value = true
}

/* ------------------------------------------------------------ 实时 / 通知联动 */

onNotificationsChanged(() => {
  void homeQuery.refresh({ background: true })
})

/**
 * keep-alive 回来后按 TTL 决定要不要后台刷新。
 *
 * 30 秒内回来（点进详情、切出去又切回来）直接用缓存，**连 spinner 都不转**；
 * 超过 30 秒才静默重拉一轮 —— 期间旧数据一直留在屏幕上（不白屏）。
 */
const STALE_MS = 30_000
let lastLoadedAt = 0

/**
 * Phase 161：工作台整体收进一个 query。
 *
 * ```text
 * topics  archives       档案变了（工作台的「最近归档 / 待我处理」跟着变）
 *         review-grants  审核授权变了（「待我审核」的入口与计数跟着变）
 *         task-center    任务/项目变更
 *         notifications  通知送达（点名到人）
 * ```
 * 早先只订 `notifications` + `task-center`：别人归档了一份档案，工作台一直不动。
 *
 * `load` 复用 `loadAll()`（它已经是整体页：allSettled + ready + 错误条），
 * 视觉 / 空态 / TTL 都留在页面，这里只要「什么时候该重拉」。
 */
/**
 * 首屏要不要走「骨架屏」分支（`loadAll({ initial })` 的唯一区别）。
 *
 * Phase 161：首屏也走查询层的 `refresh()`，不再直接 `await loadAll()` ——
 * 否则「首屏在飞期间到达的事件」会被随后的 `markFresh()` 抹掉（真实 bug：
 * 页面开着不动，别人归档了档案，工作台一直不更新）。查询层现在用「标脏次数」
 * 快照判断结果是否已过期，发现过期会自己再排一轮。
 */
let firstLoad = true

const homeQuery = defineRealtimeQuery<void>(uniqueQueryKey('dashboard:home'), {
  topics: ['archives', 'review-grants', 'task-center', 'notifications'],
  ttlMs: STALE_MS,
  load: async () => {
    await loadAll({ initial: firstLoad })
    firstLoad = false
    lastLoadedAt = Date.now()
  },
})

/** 手动重试（顶部错误条 / 右上角）——与实时刷新走同一条查询，避免两套口径。 */
function retry(): void {
  void homeQuery.refresh({ background: true, force: true })
}

onMounted(async () => {
  homeQuery.activate()
  // 首屏：`refresh()` 负责 loading / 只认最后一次 / 与在飞事件竞态
  await homeQuery.refresh()
})

onActivated(() => {
  // 首次挂载时 onActivated 也会跑（keep-alive 的语义），用 ready 挡掉重复请求
  if (!ready.value) return
  if (!homeQuery.isStale() && Date.now() - lastLoadedAt < STALE_MS) return
  void homeQuery.refresh({ background: true })
})

onBeforeUnmount(() => {
  homeQuery.dispose()
})

function goto(path: string): void {
  void router.push(path)
}

/* ------------------------------------------------------------ 通知操作 */

const markingAll = ref(false)

async function onMarkAllRead(): Promise<void> {
  markingAll.value = true
  try {
    await markAllNotificationsRead()
    // 本地立即置已读（不等重新拉取），随后广播让铃铛 / 通知页同步归零
    if (data.value) {
      data.value = {
        ...data.value,
        notifications: data.value.notifications.map((n) => ({ ...n, is_read: true })),
      }
    }
    emitNotificationsChanged()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '操作失败')
  } finally {
    markingAll.value = false
  }
}

async function onReadOne(item: NotificationRow): Promise<void> {
  if (item.is_read) return
  try {
    await markNotificationRead(item.id)
    if (data.value) {
      data.value = {
        ...data.value,
        notifications: data.value.notifications.map((n) =>
          n.id === item.id ? { ...n, is_read: true } : n,
        ),
      }
    }
    emitNotificationsChanged()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '标记已读失败')
  }
}

/* ------------------------------------------------------------ 指标条 */

interface MetricView {
  key: string
  label: string
  value: string
  hint: string
  to?: string
}

/**
 * 管理角色的四张卡：**与档案中心列表同一个口径**（Phase 246）。
 *
 * ```text
 * 病象  教研室主任「已归档 5」/ 院系管理员「进行中项目 0」/ 超管「已归档 0」，
 *       而档案中心当学年分别是 10 / 320 条 / 320 条 —— 卡片点进去就是那个列表。
 * 修法  数字改由 `GET /archives/status-summary` 给（后端就是拿 `/archives` 的条件
 *       逐个状态各 count 一次），学年与档案中心默认视图同一个值。
 * ```
 */
const archiveCards = computed<MetricView[]>(() => {
  const s = archiveSummary.value
  return [
    {
      key: 'all',
      label: '全部档案',
      value: String(s?.total ?? 0),
      hint: summaryYear.value ? `${summaryYear.value}-${summaryYear.value + 1} 学年` : '看全部',
      to: '/archives',
    },
    {
      key: 'draft',
      label: '草稿',
      value: String(s?.draft ?? 0),
      hint: '看草稿',
      // `?tab=pending` 是档案中心既有的深链（ADMIN_TAB_STATUS: pending → status=draft）
      to: '/archives?tab=pending',
    },
    {
      key: 'submitted',
      label: '审核中',
      value: String(s?.submitted ?? 0),
      hint: '看进度',
      to: '/archives?tab=submitted',
    },
    {
      key: 'archived',
      label: '已归档',
      value: String(s?.archived ?? 0),
      hint: '看已归档',
      to: '/archives?tab=archived',
    },
  ]
})

const metrics = computed<MetricView[]>(() => {
  if (isTeacher.value) {
    /**
     * 教师：四张卡 = 档案中心那四张状态卡的**同名同数**（Phase 245）。
     *
     * 与档案中心同源：`buildMyArchiveRows()` + `countArchiveBuckets()`
     * （档案骨架 + 材料挂靠，见 `utils/myArchives.ts`）。
     */
    const b = myBuckets.value
    return [
      {
        key: 'all',
        label: '应报',
        value: String(b.all),
        hint: '看全部',
        to: '/archives',
      },
      {
        key: 'todo',
        label: '待填报',
        value: String(b.todo),
        hint: '去填报',
        to: '/archives?tab=pending',
      },
      {
        key: 'reviewing',
        label: '审核中',
        value: String(b.reviewing),
        hint: '看进度',
        to: '/archives?tab=submitted',
      },
      {
        key: 'archived',
        label: '已归档',
        value: String(b.archived),
        hint: '看已归档',
        to: '/archives?tab=archived',
      },
    ]
  }

  /**
   * 其余角色（教研室主任 / 院系管理员 / 超级管理员）：一律看档案中心的四个数。
   *
   * 2026-12-01 用户裁决：原来这三家各有一套（主任是材料口径 `maintenance/summary`、
   * 学院是「进行中项目 / 待落实教研室 / 待我审核 / 完成率」、超管更是恒 0 ——
   * 他名下 0 条维护材料，却把卡点进了 653 条的档案中心）。
   * 那些管理指标本来就在项目中心 / 统计里，工作台只回答一个问题：**档案进展怎么样**。
   */
  return archiveCards.value
})

/* ------------------------------------------------------------ 待我处理 */

const actionRows = computed<ActionRow[]>(() => {
  if (isCollege.value) {
    // 学院：待审核 + 待落实教研室
    const review: ActionRow[] = reviewRows.value.map((row) => ({
      key: `r${row.kind}${row.title}`,
      title: row.title,
      meta: row.kind,
      status: '待审核',
      statusType: 'warning',
      action: '去审核',
      to: '/task-center?tab=review',
    }))
    const awaiting: ActionRow[] = (overview.value?.departments ?? [])
      .filter((d) => d.department_task_count === 0)
      .slice(0, 5)
      .map((d) => ({
        key: `d${d.department_id}`,
        title: d.department_name,
        meta: '尚未落实承接',
        status: '待落实',
        statusType: 'danger',
        action: '去统计分析',
        to: '/statistics',
      }))
    return [...review, ...awaiting].slice(0, 5)
  }

  if (isMine.value) {
    /**
     * 教师：待填报 Top 5 —— **与档案中心同一个列表**（Phase 245）。
     *
     * 改前取 `mineItems`（材料行）：标题是表名，而且只覆盖「有材料的」那几条，
     * 没材料但确实待填报的档案在工作台永远看不到。现在取合并行的 `todo` 桶，
     * 标题用档案名，点击直接落该档案的「材料清单」（与档案中心点行同一个深链）。
     */
    if (isTeacher.value) {
      return rowsInBucket(myRows.value, 'todo')
        .slice(0, 5)
        .map((row) => ({
          key: `a${row.key}`,
          title: row.name,
          meta: [row.typeLabel, row.meta[1]].filter(Boolean).join(' · '),
          status: row.overdue ? '逾期' : row.dueSoon ? '即将到期' : '待填报',
          statusType: row.overdue ? 'danger' : row.dueSoon ? 'warning' : 'info',
          deadline: null,
          overdue: row.overdue,
          action: '去填报',
          to: row.archiveId
            ? `/archives?archive_id=${row.archiveId}&tab=content`
            : '/archives?tab=pending',
        }))
    }
    // 教师之外的「我的维护」：待维护 Top 5（pending / draft / rejected 才算「要我动手」）
    return mineItems.value
      .filter((item) => ['pending', 'draft', 'rejected'].includes(item.status))
      .slice(0, 5)
      .map((item) => ({
        key: `m${item.id}`,
        title: item.form_name ?? item.entry_code ?? item.project_name ?? `维护项 ${item.id}`,
        meta: [item.entry_code, termLabel(item.year, item.term)].filter(Boolean).join(' · '),
        status: item.overdue ? '逾期' : item.due_soon ? '即将到期' : '待填报',
        statusType: item.overdue ? 'danger' : item.due_soon ? 'warning' : 'info',
        deadline: item.deadline ?? null,
        overdue: item.overdue,
        action: '去填报',
        to: canUseMyMaintenanceCenter.value
          ? item.archive_id
            ? `/task-center?tab=my-maintenance&archive_id=${item.archive_id}&detail_tab=content`
            : '/task-center?tab=my-maintenance'
          : '/archives',
      }))
  }

  // 教研：待审核 + 待配置项目 + 我维护的档案
  const review: ActionRow[] = reviewRows.value.map((row) => ({
    key: `r${row.kind}${row.title}`,
    title: row.title,
    meta: row.kind,
    status: '待审核',
    statusType: 'warning',
    action: '去审核',
    to: '/task-center?tab=review',
  }))
  return review.slice(0, 5)
})

const actionEmptyText = computed(() => {
  if (isCollege.value) return '当前没有待处理的项目'
  if (isMine.value) return '当前没有待维护的档案'
  return '当前没有待审核的记录'
})

/* ------------------------------------------------------------ 最近动态 */

/**
 * 2026-11-18：**教师端已不渲染「最近动态」**（用户裁决），原先按 `isTeacher` 改走
 * `mineItems` 的那一支成了不可达代码，一并删除 —— 所有角色统一用工作台聚合里的
 * `recent_submissions`（服务端已按数据范围过滤）。
 */
const recentSubmissions = computed(() =>
  (data.value?.recent_submissions ?? []).slice(0, 5).map((item) => ({
    key: `t${item.item_id}`,
    title: item.title,
    meta: item.category_name ?? `归档 ${item.year}`,
    time: item.submitted_at,
  })),
)

const recentArchives = computed(() =>
  (data.value?.recent_uploads ?? []).slice(0, 5).map((item) => ({
    key: `a${item.archive_id}`,
    title: item.name,
    meta: `${item.archive_no} · ${item.category_name ?? '未分类'}`,
    time: item.created_at,
  })),
)

const recentConfigItems = computed(() =>
  recentConfigs.value.slice(0, 5).map((row) => ({
    key: `c${row.assignment_id}`,
    title: `${configUserNames.value.get(row.user_id) ?? `#${row.user_id}`} · ${
      row.form_id ? (configFormNames.value.get(row.form_id) ?? `#${row.form_id}`) : '仅文件'
    }`,
    meta: row.required ? '必填' : '非必填',
    time: row.deadline ?? null,
  })),
)

const recentProjectItems = computed(() =>
  recentBatches.value.slice(0, 5).map((batch) => ({
    key: `b${batch.id}`,
    title: batch.title || batch.batch_no,
    meta: `${termLabel(batch.year, batch.term)} · ${batch.department_task_count} 个教研室`,
    time: batch.deadline ?? null,
  })),
)

/**
 * 每个角色一套 Tab（**只有一张卡**，Phase 159 §1.4）：
 * 教师 2 个 / 教研 3 个 / 学院 2 个。
 */
const activityGroups = computed<ActivityGroup[]>(() => {
  if (isCollege.value) {
    return [
      {
        key: 'batches',
        label: '最近下发项目',
        items: recentProjectItems.value,
        emptyText: '本学院尚未下发项目',
        action: '去项目档案',
        to: '/task-center',
      },
      {
        key: 'archives',
        label: '最近归档',
        items: recentArchives.value,
        emptyText: '暂无归档记录',
        action: '去档案中心',
        to: '/archives',
      },
    ]
  }
  if (isMine.value) {
    return [
      {
        key: 'submissions',
        label: '最近提交',
        items: recentSubmissions.value,
        emptyText: '暂无提交记录',
        action: '去档案中心',
        to: '/archives',
      },
      {
        key: 'archives',
        label: '最近归档',
        items: recentArchives.value,
        emptyText: '暂无归档记录',
        action: '去档案中心',
        to: '/archives',
      },
    ]
  }
  return [
    {
      key: 'submissions',
      label: '最近提交',
      items: recentSubmissions.value,
      emptyText: '暂无提交记录',
    },
    {
      key: 'archives',
      label: '最近归档',
      items: recentArchives.value,
      emptyText: '暂无归档记录',
      action: '去档案中心',
      to: '/archives',
    },
    {
      key: 'configs',
      label: '最近生成配置',
      items: recentConfigItems.value,
      emptyText: '本教研室尚无维护配置',
      action: '去项目中心',
      to: '/task-center',
    },
  ]
})

/* ------------------------------------------------------------ 未读通知 */

/**
 * 工作台聚合里下发的通知**没有** `ref_type` / `ref_id` / `read_at`（后端 workbench 精简过），
 * 而 `NotificationMiniCard` 要求完整的 `NotificationRow`。
 * 这里补默认值：`ref_type: null` 意味着「点条目只标已读、不跳转」——**不要**猜路由。
 */
function toNotificationRow(item: WorkbenchNotificationRow): NotificationRow {
  // `type` 在 workbench 口径里是裸 string，通知模型是联合类型 —— 未知值由标签映射回落原文
  return { ...item, type: item.type as NotificationRow['type'], ref_type: null, ref_id: null, read_at: null }
}

const unreadAll = computed(() =>
  (data.value?.notifications ?? []).filter((n) => !n.is_read).map(toNotificationRow),
)
const unreadShown = computed(() => unreadAll.value.slice(0, 5))
</script>

<template>
  <div class="tams-page dashboard">
    <!-- 刷新失败：一行提示，点一下重试；旧数据仍在屏幕上 -->
    <div v-if="refreshError && ready" class="refresh-error">
      <span>{{ refreshError }}</span>
      <button type="button" class="link-btn" @click="retry">点击重试</button>
    </div>

    <!-- ======================================================== ① 指标条 -->
    <!-- 未就绪：同尺寸骨架（92px），**不渲染 0** -->
    <div v-if="!ready" class="metric-strip">
      <div v-for="i in 4" :key="i" class="metric-skeleton">
        <span class="skeleton-block" style="width: 52%; height: 10px" />
        <span class="skeleton-block" style="width: 34%; height: 22px; margin-top: 10px" />
        <span class="skeleton-block" style="width: 62%; height: 9px; margin-top: 10px" />
      </div>
    </div>
    <div v-else class="metric-strip" :class="{ 'is-refreshing': refreshing }">
      <MetricCard
        v-for="metric in metrics"
        :key="metric.key"
        :label="metric.label"
        :value="metric.value"
        :hint="metric.hint"
        :jump="Boolean(metric.to)"
        @open="metric.to && goto(metric.to)"
      />
    </div>

    <!-- ============================================ ② 待我处理 / ③ 未读通知 -->
    <div class="split-row">
      <section class="pane pane-main">
        <ActionQueue
          title="待我处理"
          :rows="ready ? actionRows : []"
          :loading="!ready"
          :empty-text="actionEmptyText"
          @navigate="goto"
        />
      </section>
      <section class="pane pane-side">
        <NotificationMiniCard
          :items="ready ? unreadShown : []"
          :total="ready ? unreadAll.length : 0"
          :loading="!ready"
          :marking="markingAll"
          @read="onReadOne"
          @read-all="onMarkAllRead"
          @navigate="goto"
        />
      </section>
    </div>

    <!-- ====================================================== ④ 最近动态 -->
    <!--
      2026-11-18（用户裁决「普通教师端不显示最近动态」）：**教师角色整块隐藏**。
      教师工作台上方已经有「待我处理 / 未读通知」，最近动态里翻出来的还是同一批维护项，
      等于把待办又列一遍。主任 / 学院 / 超管仍保留（他们要盯本室与全院的流转）。

      判据用 `isTeacher`（roles 含 TEACHER）而**不是** `isMine`：`maintenance:self:view`
      学院管理员与教研室管理员也有（Phase 27 / Phase 53 授予），用 `isMine` 会把他们一起藏掉。
    -->
    <section v-if="!isTeacher" class="pane pane-wide">
      <RecentActivityCard
        :groups="ready ? activityGroups : []"
        :loading="!ready"
        @navigate="goto"
      />
    </section>
  </div>
</template>

<style scoped>
.dashboard {
  /* 页面左右 20–24px（Phase 159 §3），上下沿用 tams-page 既有间距 */
  padding-left: 4px;
  padding-right: 4px;
}

.refresh-error {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 6px 12px;
  border: 1px solid #faecd8;
  border-radius: 6px;
  background: #fdf6ec;
  font-size: 13px;
  color: #b88230;
}

.link-btn {
  padding: 0;
  border: none;
  background: none;
  font-size: 13px;
  color: var(--el-color-primary, #409eff);
  cursor: pointer;
}

/* ---- 指标条：flex 等分，4 张 / 5 张都铺满右边缘 ---- */
.metric-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

/* 刷新中只做极轻的降透明（100ms），不遮罩、不转圈 —— 数据还在，用户要能读 */
.metric-strip.is-refreshing {
  opacity: 0.72;
  transition: opacity 100ms ease;
}

.metric-skeleton {
  flex: 1 1 160px;
  min-width: 0;
  height: 92px;
  box-sizing: border-box;
  padding: 14px 16px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fff;
}

/* ---- ② ③ 分栏：2/3 + 1/3，窄屏堆叠 ---- */
.split-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 12px;
  align-items: stretch;
}

.pane {
  box-sizing: border-box;
  padding: 14px 16px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fff;
}

.pane-main {
  flex: 2 1 420px;
  min-width: 0;
}

.pane-side {
  flex: 1 1 280px;
  min-width: 0;
}

.pane-wide {
  margin-top: 12px;
}

/* ---- 骨架块 ---- */
.skeleton-block {
  display: block;
  border-radius: 4px;
  background: linear-gradient(90deg, #f2f3f5 25%, #e9ebef 37%, #f2f3f5 63%);
  background-size: 400% 100%;
  animation: skeleton-shimmer 1.4s ease infinite;
}

@keyframes skeleton-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}

/* 就绪后整体淡入 120ms（一次性出现，不逐块冒） */
.dashboard > .metric-strip,
.dashboard > .split-row,
.dashboard > .pane-wide {
  animation: dashboard-fade-in 120ms ease;
}

@keyframes dashboard-fade-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .skeleton-block,
  .dashboard > .metric-strip,
  .dashboard > .split-row,
  .dashboard > .pane-wide {
    animation: none;
  }
}
</style>
