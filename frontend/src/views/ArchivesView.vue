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
  purgeArchive,
  exportArchives,
  assignArchive,
  batchAssignArchives,
  batchUnassignArchives,
  type ArchiveQuery,
  type ArchiveRow,
  type ArchiveBatchAssignFailure,
  ARCHIVE_SOURCES,
} from '@/api/archives'
import { listForms, type FormDef } from '@/api/forms'
import { listAcademicYears, type AcademicYear } from '@/api/admin'
import { fetchCategoryTree, type CategoryNode } from '@/api/business'
import { listColleges, listRooms, type OrgNode } from '@/api/organization'
import { saveBlob, fileNameFromHeader } from '@/utils/download'
import { stripLedgerPrefix } from '@/utils/archiveName'
// Phase 246：当前学年判据（is_current → 9 月兜底）与工作台指标卡共用一份
import { fallbackAcademicYear as academicYearFallback, pickCurrentStartYear } from '@/utils/currentAcademicYear'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import {
  // Phase 130 §A5：带「修改中」标注的版本 —— 列表状态列显式显示「已归档 · 修改中」。
  archiveStatusTagWithAmend as statusTag,
  archiveStatusTextWithAmend as statusText,
  // Phase 340：全站统一配色 —— 已撤销用白底 + 删除线
  archiveStatusTagEffect,
  isVoidStatus,
} from '@/utils/archiveStatus'
import { batchDownloadArchives } from '@/api/files'
import { useAuthStore } from '@/stores/auth'
// Phase 29 第 2 轮：教师版档案中心（三页签：待维护 / 已提交 / 已归档）
import TeacherArchiveTabs from '@/components/TeacherArchiveTabs.vue'
// Phase 66：详情页拆成独立页壳（顶部 [主操作][更多] + 页签），本视图退回成**纯列表页**
import ArchiveDetailDrawer from '@/components/ArchiveDetailDrawer.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import TablePager from '@/components/TablePager.vue'
import { useTablePageSize } from '@/utils/tablePager'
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
 * Phase 29 第 2 轮建立教师版档案中心；**Phase 244 重设计**成单面板「我的档案」
 * （四张状态卡 + 学年下拉 + 按学年分组列表，四页签与「手动上传」按钮一并下线）。
 * 其余角色（超管 / 学院 / 教研室）仍是全量档案中心。
 */
const isTeacher = computed(() => authStore.roles.includes('TEACHER'))
const router = useRouter()
const route = useRoute()

/**
 * 「上传档案」弹窗：**本文件根级唯一的那一个**。
 *
 * Phase 35 时两个入口共用它：菜单 `/archives?manual=1` 与教师端「手动上传」按钮。
 * Phase 228 摘掉工具栏按钮（材料上传统一在「档案 → 材料清单」按条目做，全局按钮会建出游离档案）；
 * Phase 244 又摘掉教师端按钮 —— 于是**只剩深链**这一个入口。弹窗与 `openUpload()` 仍保留：
 * 老书签 / 通知里的 `?manual=1` 打开后不能是一片空白。
 */

const rows = ref<ArchiveRow[]>([])
const total = ref(0)
const page = ref(1)
// Phase 343：分页器与每页条数全站统一（`TablePager` + `useTablePageSize`）
const { pageSize } = useTablePageSize()
const categories = ref<CategoryNode[]>([])
const colleges = ref<OrgNode[]>([])
const allRooms = ref<OrgNode[]>([])

/**
 * Phase 216（用户 2026-11-18 反馈）：主栏下拉要能筛出**院系档案**。
 *
 * 用户原话：「下拉列表中应该包括院系档案，档案类型是一样的」——贴的是档案中心筛选栏
 * 「教研室」下拉只剩三个教研室（计算机应用 / 信息系统 / 学生部门）的截图。
 *
 * 背景：院系级档案挂在学院层级（`archive.department_id === college_id`，
 * 与 `ArchiveDetailDrawer` 的「院系级公共池」标记同一判据），而 `/rooms` 只返回 ROOM，
 * 所以这 5 份在「教研室」下拉里**没有入口** —— 只有不选任何教研室时才混在列表里，
 * 想单独看就得翻页找。它们与台账档案同类型、同状态机，理应能被同一个下拉收敛。
 *
 * 映射方式：后端 `department_id` 是**等值**匹配（`archive_repository.py:196`
 * `Archive.department_id == department_id`），因此直接把学院 id 当选项值传过去，
 * 命中数恰好是「该院系的院系级档案」，不会把下属教研室的档案带出来。
 * 候选来源 `colleges`（`/colleges` 已按数据范围收窄：学院管理员只有本院，超管全部）。
 */
const collegeArchiveOptions = computed(() => colleges.value)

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

// 2026-11-18：`category_id` 随「栏目」下拉一起下线（主筛选栏改为按教研室检索），
// 查询体不再收栏目条件 —— 别在这里把它加回来，栏目口径要看板 / 统计页各自现算。
const filters = reactive<ArchiveQuery>({ keyword: '', year: undefined })

/**
 * Phase 228（2026-11-20 用户口径）：**档案分学年，默认只看当前学年**。
 *
 * 用户原话：「档案分年，默认只显示当前一年的档案不显示所有档案」——之前 `year` 初值是
 * `undefined`，一进档案中心就是把 2025/2026/2027 全混在一起（实测 569 条），
 * 老师看到的是别人学年的活。
 *
 * 口径来源是 `academic_year.is_current`（配置中心里"当前学年"唯一种标记），
 * 读不到时才按日期兜底（9 月及以后算本年起，否则上一年），避免接口失败导致列表变空。
 */
const academicYears = ref<AcademicYear[]>([])
const currentYear = ref<number | null>(null)

/** 学年下拉选项：优先用学年表；表空则用「当前年 ±1」兜底，保证选项不为空。 */
const yearOptions = computed(() => {
  if (academicYears.value.length) {
    return academicYears.value.map((item) => ({
      value: item.start_year,
      label: item.label || `${item.start_year}-${item.start_year + 1}`,
    }))
  }
  const base = currentYear.value ?? new Date().getFullYear()
  return [base + 1, base, base - 1].map((value) => ({
    value,
    label: `${value}-${value + 1}`,
  }))
})

/**
 * 按日期兜底的当前学年起始年（学年 9 月开学）。
 *
 * Phase 246：判据搬到 `utils/currentAcademicYear.ts`，工作台指标卡调同一份 ——
 * 否则两页各算一遍，兜底规则一改就一边 2027 一边 2026。
 */
function fallbackAcademicYear(): number {
  return academicYearFallback()
}

/**
 * 取「当前学年」并把它设为列表默认筛选。
 *
 * 只做一次（挂载时）；用户后面手动切学年 / 清空看全部，都尊重用户选择，不再改回去。
 */
async function initAcademicYears(): Promise<void> {
  try {
    academicYears.value = await listAcademicYears()
  } catch {
    academicYears.value = []
  }
  // 判据同源：is_current（优先带 status===1）→ 9 月开学兜底
  currentYear.value = pickCurrentStartYear(academicYears.value) ?? fallbackAcademicYear()
  filters.year = currentYear.value
}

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
/**
 * 2026-11-17：**默认状态筛选 = 全部**（不传 `status`），所有角色一致。
 *
 * ```text
 * 数据范围      默认 status   列表看到的东西
 * -----------  ------------  --------------------------------------------
 * 任何角色      （不传）      该范围下的全部：草稿 / 审核中 / 已归档 + 院系级未分配
 * ```
 *
 * 两次踩过的坑，都在「默认收在已归档」上：
 *
 * 1. **教研室主任**问「本教研室有多少份档案」—— 原来的默认带着 `archived`，
 *    草稿与审核中全被藏掉，列表数字（本室 54）与他实际持有量（66）对不上，
 *    也没法从列表里发现「本室还有人没提交」，于是他会以为系统丢档案。
 * 2. **全库整体退回草稿之后**（演示重置 / 批量重新提交），`archived` 一条都匹配不上，
 *    管理员进档案中心看到的是空列表 —— 看着像功能坏了，其实是被默认筛选挡住。
 *
 * 想只看归档，状态筛选里选「已归档」即可；默认值只负责「不藏东西」。
 */
function defaultStatusFilter(): string {
  return ''
}

const advanced = reactive({
  college_id: undefined as number | undefined,
  department_id: undefined as number | undefined,
  responsible_user_id: undefined as number | undefined,
  status: defaultStatusFilter(),
  source: '',
  archive_type: '',
  include_deleted: false,
})

/**
 * 默认值与数据范围无关（恒为「全部」），所以不再需要跟着 `dataScope` 重算 ——
 * 原来那段 watch 在「按范围分流」时是为了兜住「先挂载、后拿 /auth/me」的顺序问题。
 */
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
 * 2026-11-18：`department` 一项**渲染在主筛选栏**（顶替下线的「栏目」，见 phase214），
 * 仍吃本注册表的角色判据 —— 判据只有一处，别在模板里另写 `canFilterDepartment`。
 */
const advancedFields = computed(() => [
  { key: 'college', label: '学院', visible: canFilterCollege.value },
  { key: 'department', label: '归属', visible: canFilterDepartment.value },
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
  // Phase 228：重置回到「默认口径」= 当前学年，而不是全部学年混在一起
  filters.year = currentYear.value ?? undefined
  Object.assign(advanced, {
    college_id: undefined,
    department_id: undefined,
    responsible_user_id: undefined,
    // 2026-11-17：与 `advanced` 的初始值同源，避免「重置」把教研室主任又按回已归档
    status: defaultStatusFilter(),
    source: '',
    archive_type: '',
    include_deleted: false,
  })
  // 复位后列表跟着回全量（与教研室下拉 @change 同一语义，否则只清表单不换列表）
  page.value = 1
  void load()
}

/**
 * 2026-11-18（用户反馈 phase214）：主栏「教研室」选完列表要**跟着切** ——
 * 之前只改值不拉数，得再点一次「查询」，演示连切教研室时很别扭。
 * 选中 / 清空都立即回第 1 页重拉；`await nextTick()` 等「组织变 → 清负责人」
 * 的级联 watch 先落地，否则查询体里可能还挂着上一个教研室的负责人（恒查空）。
 */
async function onRoomFilterChange(): Promise<void> {
  page.value = 1
  await nextTick()
  void load()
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
  // 2026-11-17：`advanced.status` 里的 `unassigned` 是**分配状态**伪值，落到
  // `assign_status` 参数上，且**不**再传 `status` —— 池里的档案可能处于任何归档状态。
  const poolOnly = advanced.status === 'unassigned'
  return {
    keyword: filters.keyword || undefined,
    year: filters.year || undefined,
    college_id: canFilterCollege.value ? advanced.college_id : undefined,
    department_id: canFilterDepartment.value ? advanced.department_id : undefined,
    responsible_user_id: advanced.responsible_user_id,
    assign_status: poolOnly ? 'unassigned' : undefined,
    status: poolOnly
      ? undefined
      : advanced.status === 'deleted' && !canSeeDeleted.value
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

/* ------------------- 院系级公共池提示条（2026-11-17） ------------------- */
/**
 * 院系级「未分配」档案（`assign_status=unassigned`）挂在学院层级，教研室主任
 * 在列表里能**只读**看到它们（`unassigned_pool` 子句），但界面上不带任何标记 ——
 * 混在 60 多行里分不出来，公共池等于不存在。
 *
 * 所以只对**教研室范围**多发一次 `page_size=1` 的轻量计数，列表上方给一条可点的提示：
 * 「本院有 N 份未分配档案 → 只看未分配」。N=0 时整条不渲染，不占版面。
 *
 * 2026-11-17 补充：教研室主任的默认筛选已从「已归档」放开到「全部」，池里的件
 * 默认就在列表里；提示条的作用从「让你看得见」变成「让你分得清 + 一键筛出来认领」。
 */
const poolCount = ref(0)

async function refreshPoolCount(): Promise<void> {
  if (authStore.dataScope !== 'DEPARTMENT') {
    poolCount.value = 0
    return
  }
  try {
    const payload = await searchArchives({ assign_status: 'unassigned', page: 1, page_size: 1 })
    poolCount.value = payload.total ?? 0
  } catch {
    // 提示条是锦上添花：接口失败就当没有，不打扰用户
    poolCount.value = 0
  }
}

/** 点提示条 → 状态筛选切到「未分配（待认领）」，与高级搜索里的选项是同一个值。 */
function showPoolOnly(): void {
  advanced.status = 'unassigned'
  page.value = 1
  void load({ keepLoading: true })
}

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
  // 认领 / 重新打开都会改变公共池规模，提示条跟着动
  void refreshPoolCount()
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
 * 教师端整页交给 `TeacherArchiveTabs.setTab` 接管（Phase 244 起没有页签了，
 * 它把旧页签名映射到状态卡：pending→待填报 / submitted→审核中 / archived→已归档 / assigned→应报），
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
  // Phase 228：先定「当前学年」再发首屏请求，否则会先闪一下全部学年的数据
  await initAcademicYears()
  // Phase 141 收口：管理端也清一次**自己建的**残留手工草稿 ——
  // 管理员代教师建档时 `uploader_id = 管理员`，教师端的清理（`uploader_id = 本人`）清不到它；
  // 又没有夜间兜底，所以管理端挂载时补一刀（失败静默，不打扰）。
  await load()
  // 2026-11-17：教研室主任额外探一次院系级公共池（默认已是「全部」，这次计数用于提示条与一键筛出）
  void refreshPoolCount()
  if (queryArchiveId) void openDetailById(queryArchiveId, queryTab)
  try {
    categories.value = await fetchCategoryTree()
    colleges.value = await listColleges()
    allRooms.value = await listRooms(undefined, undefined, 'TEACHING')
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
    rooms.value = await listRooms(collegeId, undefined, 'TEACHING')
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
      rooms.value = await listRooms(collegeId, undefined, 'TEACHING')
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
      allRooms.value = await listRooms(undefined, undefined, 'TEACHING')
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
 * 打开列表卡片的详情（Phase 152：卡片空白区 = 唯一入口；Phase 235 起**已停用**）。
 *
 * 保留函数与模板上的 `@open` 挂钩，但卡片传 `clickable=false` → 组件不派发 `open`，
 * 本页任何点击都不会走到这里。真正的详情入口只剩 `openDetailById()`
 * （`?archive_id=` 深链、通知、手动上传建档成功、教师端材料列跳页签）。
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

/**
 * 只有至少支持一种批量动作的行才显示复选框。
 *
 * Phase 227：`canAssignRow` 也算一种批量动作 —— 否则「草稿态、只能分配」的行
 * 复选框是灰的，用户没法勾选后一次性分给同一位老师（一学年 81 项逐条点太慢）。
 */
function selectableForBatch(row: ArchiveRow): boolean {
  return (
    Boolean(row.can_download) ||
    canAssignRow(row) ||
    canDeleteArchived(row) ||
    canPurgeDeleted(row)
  )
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
  // 2026-12-04（用户口径）：**去掉单次 50 份的限制**，勾多少删多少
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

/**
 * 卡片第二行：编号 + 负责人。
 *
 * 2026-11-18（用户裁决「只显示编号 档案名称」）：栏目 / 学年 / 来源全部下线 ——
 * 卡片正文只承担「这是什么档案」，其余属性点开详情抽屉「概览」页签看。
 *
 * **2026-11-19 修订（Phase 226，用户新流程）**：把「负责人」加回来，且只加这一项。
 * 理由：用户明确了「教研室主任在档案中心把档案**逐项分配给不同老师**」这条主线 ——
 * 主任必须在列表上一眼看出「哪几项还没人做、谁手上已经压了几项」，
 * 否则每分配一项都要点进详情确认，81 项要点 81 次。仍不做属性表横排复刻：
 * 不加学年 / 来源 / 截止，只加这一格。
 */
function archiveCardMeta(row: ArchiveRow): string[] {
  const owner = row.responsible_name ?? '未指定'
  return [`编号：${row.archive_no ?? '—'}`, `负责人：${owner}`]
}

/**
 * Phase 226：该行能不能「分配」。
 *
 * 与后端 `archive_service.reassign_responsible` 的闸门**同一份口径**（后端仍会终判）：
 * - 教师不分配（元数据属管理动作，教师对自己负责的档也只读）；
 * - 已软删 / 已作废 / 审核中不给分配（改负责人会让审核对象漂移）；
 * - 院系未分配池（`assign_status=unassigned`）先认领到本室再分配。
 */
function canAssignRow(row: ArchiveRow): boolean {
  if (isTeacher.value) return false
  if (!authStore.hasPermission('archive:update')) return false
  if (row.deleted_at) return false
  if (row.assign_status === 'unassigned') return false
  if (row.status === 'void' || row.status === 'submitted' || row.status === 'reviewing') return false
  return true
}

/**
 * 分配弹窗状态（单条 + 批量共用一套弹窗）。
 *
 * Phase 227：一学年 81 项，「整套材料换一个人」很常见，逐条点 81 次弹窗是纯损耗，
 * 所以加「勾选多条 → 一次分给同一位老师」。两条路走**同一个弹窗、同一个提交函数**，
 * 差别只在 `assignBatchRows` 是否为空 —— 避免两套表单各自长歪。
 */
const assignVisible = ref(false)
const assignSaving = ref(false)
const assignRow = ref<ArchiveRow | null>(null)
const assignBatchRows = ref<ArchiveRow[]>([])
const assignTargetId = ref<number | null>(null)
/** 批量分配里没分出去的条目（原因逐条回显在弹窗里，不吞掉）。 */
const assignFailures = ref<ArchiveBatchAssignFailure[]>([])

const assignIsBatch = computed(() => assignBatchRows.value.length > 0)

/** 选中的行里「当前真能分配」的那部分（审核中 / 已撤销 / 未认领的会被排除）。 */
const assignableSelection = computed(() => selection.value.filter(canAssignRow))

/** 教师不分派；其余看 `archive:update`（与 `canAssignRow` 第一道闸同口径）。 */
const canBatchAssign = computed(
  () => !isTeacher.value && authStore.hasPermission('archive:update'),
)

/**
 * Phase 268：**批量取消分配**（超管 / 院系管理员 / 教研室主任）。
 *
 * 与批量分配同一批角色（`archive:update` 且非教师）—— 能把人分进去，就该能把人撤出来。
 * 计数用 `unassignableSelection`：只数"当前有负责人"的行，本来就在未分配池的不算。
 */
const canBatchUnassign = computed(() => canBatchAssign.value)
const unassignableSelection = computed(() =>
  selection.value.filter((row) => Boolean(row.responsible_user_id)),
)
const batchUnassigning = ref(false)

async function onBatchUnassign(): Promise<void> {
  const rowsToClear = unassignableSelection.value
  if (!rowsToClear.length) {
    ElMessage.warning('请先勾选已分配负责人的档案')
    return
  }
  if (rowsToClear.length > 100) {
    ElMessage.warning('单次最多勾选 100 份档案')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将取消 ${rowsToClear.length} 份档案的负责人，退回「未分配」池（之后可重新分配）。\n` +
        '审核中、已撤销、已有填报内容的档案会被跳过，并逐条告诉你原因。',
      '批量取消分配',
      { type: 'warning', confirmButtonText: '确认取消分配' },
    )
  } catch {
    return
  }
  batchUnassigning.value = true
  try {
    const result = await batchUnassignArchives(rowsToClear.map((row) => row.id))
    const parts = [`已取消 ${result.unassigned.length} 份`]
    if (result.skipped.length) parts.push(`跳过 ${result.skipped.length} 份（本来就没分配）`)
    if (result.failed.length) parts.push(`失败 ${result.failed.length} 份`)
    ElMessage.success(parts.join('，'))
    if (result.failed.length) {
      // 逐条原因：不吞掉，用户才知道哪几份为什么没撤
      await ElMessageBox.alert(
        result.failed
          .map((item) => `${item.name ?? `#${item.archive_id}`}：${item.reason}`)
          .join('\n'),
        '部分档案未取消分配',
        { type: 'warning', confirmButtonText: '知道了' },
      )
    }
    selection.value = []
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '批量取消分配失败')
  } finally {
    batchUnassigning.value = false
  }
}

function resetAssignState(): void {
  assignRow.value = null
  assignBatchRows.value = []
  assignTargetId.value = null
  assignFailures.value = []
}

/**
 * 批量分配的候选人收窄范围：勾选的行**同属一个教研室**时按教研室收窄，
 * 只同一个学院时按学院收窄，跨院则不限（后端逐条 `_validate_responsible` 终判）。
 */
const assignScope = computed(() => {
  const rows = assignIsBatch.value
    ? assignBatchRows.value
    : assignRow.value
      ? [assignRow.value]
      : []
  const deptIds = new Set(rows.map((item) => item.department_id ?? null))
  const collegeIds = new Set(rows.map((item) => item.college_id ?? null))
  const departmentId = deptIds.size === 1 ? ([...deptIds][0] ?? null) : null
  const collegeId = collegeIds.size === 1 ? ([...collegeIds][0] ?? null) : null
  return {
    // Phase 314：**院系级档案**（department_id === college_id）不能按"教研室"过滤 ——
    // 院系节点下没有人，候选列表会一直「暂无可选人员」。
    // 这种情况只传 collegeId，由后端按操作人的数据范围收口（教研室管理员只能看到本室的人）。
    departmentId: departmentId != null && departmentId === collegeId ? null : departmentId,
    collegeId,
  }
})

/** 批量弹窗里那行「先看清楚要分哪些」的摘要（最多列 3 个名字，其余折成「等 N 项」）。 */
const assignBatchSummary = computed(() => {
  const names = assignBatchRows.value.map((item) => stripLedgerPrefix(item.name))
  if (!names.length) return ''
  const head = names.slice(0, 3).join('、')
  return names.length > 3 ? `${head} 等 ${names.length} 项` : head
})

function openAssign(row: ArchiveRow): void {
  if (!canAssignRow(row)) {
    ElMessage.warning('该档案当前不可分配（审核中 / 已撤销 / 未认领 / 无权限）')
    return
  }
  resetAssignState()
  assignRow.value = row
  assignTargetId.value = row.responsible_user_id ?? null
  assignVisible.value = true
}

/** 工具栏「批量分配」：把勾选里能分配的行一次性分给同一位老师。 */
function openBatchAssign(): void {
  const rows = assignableSelection.value
  if (!rows.length) {
    ElMessage.warning('请先勾选可分配的档案（审核中 / 已撤销 / 未认领的不参与分配）')
    return
  }
  resetAssignState()
  assignBatchRows.value = rows
  assignVisible.value = true
}

async function submitAssign(): Promise<void> {
  const target = assignTargetId.value
  if (!target) {
    ElMessage.warning('请选择负责人')
    return
  }
  assignSaving.value = true
  try {
    if (assignIsBatch.value) {
      await submitBatchAssign(target)
      return
    }
    const row = assignRow.value
    if (!row) return
    if (target === row.responsible_user_id) {
      assignVisible.value = false
      return
    }
    await assignArchive(row.id, target)
    ElMessage.success('已分配')
    assignVisible.value = false
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '分配失败')
  } finally {
    assignSaving.value = false
  }
}

/**
 * 批量分配提交：后端逐条尽力而为，这里按结果分三种收尾 ——
 * 全成 → 关窗；部分失败 → **不关窗**，把失败原因列在弹窗里（关掉就不知道哪几条没分）；
 * 全是「本来就是这个人」→ 提示后关窗（幂等，不是错误）。
 */
async function submitBatchAssign(target: number): Promise<void> {
  const rows = assignBatchRows.value
  const result = await batchAssignArchives(
    rows.map((item) => item.id),
    target,
  )
  const doneIds = new Set(result.assigned)
  if (result.assigned.length) {
    const tail = result.skipped.length ? `，另有 ${result.skipped.length} 项本来就是这位老师` : ''
    ElMessage.success(`已分配 ${result.assigned.length} 项${tail}`)
    // 分成功的行从勾选里摘掉，剩下的失败项还能接着改选
    selection.value = selection.value.filter((item) => !doneIds.has(item.id))
  } else if (!result.failed.length) {
    ElMessage.info('所选档案的负责人本来就是这位老师，无需重复分配')
  }
  assignFailures.value = result.failed
  if (result.failed.length) {
    assignBatchRows.value = rows.filter((item) => !doneIds.has(item.id))
    await load()
    return
  }
  assignVisible.value = false
  selection.value = []
  await load()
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
      canAssignRow(row) ||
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
 * Phase 235 起本页卡片 `clickable=false`，**整行都不进详情**（点空白区也没反应）。
 *
 * 只做分发，不改各动作的执行体（`onDownload` / `onDelete` / `onRestoreRow` /
 * `onPurgeRow` 原样复用，下载与删除内部走 `utils/archive*` 共用工具）。
 */
async function onRowAction(row: ArchiveRow, key: string): Promise<void> {
  if (key === 'download') {
    await onDownload(row)
    return
  }
  if (key === 'assign') {
    openAssign(row)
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
        <!--
          2026-11-18（phase214）：「栏目」树下拉换成「教研室」检索 ——
          卡片只留编号后（Phase 211），同栏目四份台账同名，唯一好用的收敛入口就是按教研室筛；
          栏目树没人用，直接让位。绑 `advanced.department_id`（负责人级联判据不换源），
          可见性走 `showField('department')`（超管 + 学院；教研室主任的组织是登录态固定的，Phase 189）。
          Phase 216：下拉补「院系档案」一组（值 = 学院 id）—— 院系级档案 `department_id === college_id`，
          `/rooms` 不返回 COLLEGE，不给这一组它们就无入口。两组都是 `advanced.department_id`，仍是**同一处绑定**。
          Phase 217：既然这一格同时能筛院系与教研室，字段名不能再叫「教研室」（用户 2026-11-18
          第二次反馈后改名「归属」）；placeholder 同步成「全部归属」，否则院系档案组挂在
          「全部教研室」下面自相矛盾。
        -->
        <el-form-item v-if="showField('department')" label="归属">
          <el-select
            v-model="advanced.department_id"
            clearable
            placeholder="全部归属"
            style="width: 180px"
            @change="onRoomFilterChange"
          >
            <!-- Phase 216：院系档案（archive.department_id === college_id）原本无筛选入口，补一组 -->
            <el-option-group v-if="collegeArchiveOptions.length" label="院系档案">
              <el-option
                v-for="item in collegeArchiveOptions"
                :key="`college-${item.id}`"
                :label="item.name"
                :value="item.id"
              />
            </el-option-group>
            <el-option-group label="教研室">
              <el-option v-for="item in allRooms" :key="item.id" :label="item.name" :value="item.id" />
            </el-option-group>
          </el-select>
        </el-form-item>
        <el-form-item label="学年">
          <!--
            Phase 228：默认当前学年（`academic_year.is_current`），清空 = 看全部学年。
            用下拉而不是数字框：档案是按学年起始年存的，让用户背 2026 代表 2026-2027 不现实。
          -->
          <el-select
            v-model="filters.year"
            clearable
            placeholder="全部学年"
            style="width: 150px"
          >
            <el-option
              v-for="item in yearOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load()">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
          <el-button v-if="showAdvanced" link type="primary" @click="advancedOpen = !advancedOpen">
            {{ advancedOpen ? '收起高级' : '高级搜索' }}
          </el-button>
          <el-button @click="onExport">导出</el-button>
          <!-- Phase 321：备份 / 还原已独立成左侧「备份与还原」页，工具栏不再放入口 -->
          <!--
            Phase 227（2026-11-19 用户口径）：勾选多条 → 一次分给同一位老师。
            计数用 `assignableSelection` 而不是 `selection`：勾了审核中的行不该算进「能分几项」。
          -->
          <el-button
            v-if="canBatchAssign"
            type="primary"
            plain
            :disabled="!assignableSelection.length"
            @click="openBatchAssign"
          >
            批量分配{{ assignableSelection.length ? `（${assignableSelection.length}）` : '' }}
          </el-button>
          <el-button :disabled="!selection.length" @click="onBatchDownload">
            批量下载{{ selection.length ? `（${selection.length}）` : '' }}
          </el-button>
          <!-- Phase 268（2026-12-03 用户口径）：批量取消分配 —— 把勾选的档案退回未分配池 -->
          <el-button
            v-if="canBatchUnassign"
            type="warning"
            plain
            :disabled="!unassignableSelection.length"
            :loading="batchUnassigning"
            @click="onBatchUnassign"
          >
            批量取消分配{{ unassignableSelection.length ? `（${unassignableSelection.length}）` : '' }}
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
          <!-- Phase 274（2026-12-03 用户口径）：「批量永久删除」整体下线 ——
               永久删除只剩行内单条（`onPurge`），批量清理不再从这里做。 -->
          <!--
            Phase 228（2026-11-20 用户口径）：**去掉「上传档案」按钮**。
            用户原话：「那个功能是在具体档案中实现的」—— 档案材料的上传入口在
            「档案详情 → 材料清单」里按条目做，工具栏再放一个全局「上传档案」
            会绕开条目/学年/栏目归属，建出游离档案。
            `openUpload()` 仍保留：教师菜单 `/archives?manual=1` 与
            `TeacherArchiveTabs` 的「上传」入口还在用它，这次只摘工具栏按钮。
          -->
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
          <!-- 2026-11-18：教研室下拉已上移到主筛选栏（顶替「栏目」）—— 这里不再放第二套组织下拉（phase214 / Phase 145 §0） -->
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
            <el-select v-model="advanced.status" clearable placeholder="全部" style="width: 140px">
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
              <!--
                2026-11-17：分配状态与归档状态**正交**。这个选项落到 `assign_status=unassigned`
                （院系级公共池），**不**同时传 `status` —— 池里的档案可能处于任何归档状态，
                教研室主任要看到的是「还没归属教研室」这一整个集合。
              -->
              <el-option label="未分配（待认领）" value="unassigned" />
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

      <!--
        2026-11-17：院系级公共池提示条 —— 只对教研室主任出现（`refreshPoolCount` 里判范围）。
        默认视图是「本室 · 已归档」，池里那几份够不到；这里给一个一键切筛选的入口。
      -->
      <el-alert
        v-if="poolCount > 0 && advanced.status !== 'unassigned'"
        class="pool-alert"
        type="warning"
        :closable="false"
        show-icon
        :title="`本院有 ${poolCount} 份「未分配」档案挂在学院层级，可认领到本教研室`"
      >
        <el-button link type="primary" @click="showPoolOnly">只看未分配</el-button>
      </el-alert>

      <!-- Phase 152：宽表 → 统一卡片行；批量选择留在左侧复选框，单条档案操作进详情 -->
      <!--
        Phase 235（2026-11-20 用户裁决）：**档案中心列表整行不可点开** ——
        「取消档案标题的连接」。卡片只是分配人员的载体：勾选、分配、下载、删除都走
        显式控件；不再有「点空白区进详情」这条隐式入口（`clickable=false` 会同时去掉
        `cursor:pointer`、hover 底色、`role=button`、`tabindex` 与 Enter/Space 响应）。
        `@open` 保留为空挂钩：`clickable=false` 时组件根本不派发 `open`，
        万一以后要放开，只改 `:clickable` 一处即可（详情能力仍由 `?archive_id=` 深链 /
        项目中心「我维护的档案」/ 教师端承载，本页不需要它）。
      -->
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
          :status-text="
            row.assign_status === 'unassigned' ? '未分配' : statusText(row.status, row.review_kind)
          "
          :status-tag="
            row.assign_status === 'unassigned' ? 'warning' : statusTag(row.status, row.review_kind)
          "
          :status-effect="row.assign_status === 'unassigned' ? 'light' : archiveStatusTagEffect(row.status)"
          :status-struck="row.assign_status !== 'unassigned' && isVoidStatus(row.status)"
          :meta-items="archiveCardMeta(row)"
          :clickable="false"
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
            <!-- Phase 226：逐项分配 —— 排在下载之前，因为它是本页最高频的日常动作 -->
            <el-button
              v-if="canAssignRow(row)"
              link
              size="small"
              type="primary"
              data-action="assign"
            >
              分配
            </el-button>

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

      <!-- Phase 343：翻页 / 换每页条数都要重查（服务端分页）；TablePager 保证一次切换只通知一次 -->
      <TablePager
        v-model:page="page"
        :total="total"
        @update:page="load()"
        @update:page-size="load()"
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

    <!--
      Phase 226 / 227：分配 —— 只换负责人。单条（行内「分配」）与批量（勾选后工具栏
      「批量分配」）**共用这一个弹窗**，差别只在 `assignBatchRows` 是否为空。
      候选人按档案所在教研室收窄（后端 `_validate_responsible` 同样只认本室），
      弹窗里直接显示「当前负责人 → 新负责人」，避免误操作。
    -->
    <AppFormDialog
      v-model="assignVisible"
      :title="assignIsBatch ? '批量分配负责人' : '分配负责人'"
      width="460px"
      @closed="resetAssignState"
    >
      <div v-if="assignIsBatch" class="assign-panel">
        <p class="assign-panel__name">已勾选 {{ assignBatchRows.length }} 项</p>
        <p class="assign-panel__current assign-panel__current--wrap">
          {{ assignBatchSummary }}
        </p>
        <p v-if="assignBatchRows.length < selection.length" class="assign-panel__current">
          另有 {{ selection.length - assignBatchRows.length }}
          项当前不可分配（审核中 / 已撤销 / 未认领），已排除
        </p>
        <el-form label-width="80px">
          <el-form-item label="分配给">
            <UserSelect
              v-model="assignTargetId"
              :department-id="assignScope.departmentId"
              :college-id="assignScope.collegeId"
              placeholder="搜索老师并选择（一次分给同一个人）"
              style="width: 100%"
            />
          </el-form-item>
        </el-form>
        <p class="assign-panel__hint">
          勾选项会一次性改到这位老师名下；审核中 / 已撤销 / 未认领的会自动跳过，
          跳过原因会列在下边。
        </p>
      </div>
      <div v-else-if="assignRow" class="assign-panel">
        <p class="assign-panel__name">{{ stripLedgerPrefix(assignRow.name) }}</p>
        <p class="assign-panel__current">
          当前负责人：{{ assignRow.responsible_name ?? '未指定' }}
        </p>
        <el-form label-width="80px">
          <el-form-item label="分配给">
            <UserSelect
              v-model="assignTargetId"
              :department-id="assignScope.departmentId"
              :college-id="assignScope.collegeId"
              placeholder="搜索本室老师并选择"
              style="width: 100%"
            />
          </el-form-item>
        </el-form>
        <p class="assign-panel__hint">
          分配只改负责人，不产生版本、不影响审核状态；对方登录后在「档案中心」即可看到这项任务。
        </p>
      </div>

      <!-- 批量没能分出去的条目：逐条给原因，关掉弹窗就看不到了，所以就地列表 -->
      <div v-if="assignFailures.length" class="assign-panel__fails">
        <p class="assign-panel__fails-title">
          以下 {{ assignFailures.length }} 项未分配
        </p>
        <ul>
          <li v-for="item in assignFailures" :key="item.archive_id">
            {{ item.name ? stripLedgerPrefix(item.name) : `#${item.archive_id}` }} —— {{ item.reason }}
          </li>
        </ul>
      </div>

      <template #footer>
        <el-button @click="assignVisible = false">取消</el-button>
        <el-button type="primary" :loading="assignSaving" @click="submitAssign()">
          {{ assignIsBatch ? `确认分配${assignBatchRows.length ? `（${assignBatchRows.length}）` : ''}` : '确认分配' }}
        </el-button>
      </template>
    </AppFormDialog>

    <!-- 详情 -->
  <!--
    Phase 66：详情页 = 独立页壳（顶部主操作 + 页签）；本视图只做列表。
    Phase 168：抽屉**不再接收任何档案级操作**（下载 / 删除 / 恢复 / 永久删除已回卡片）。
    Phase 234（2026-11-20 用户裁决）：**档案中心 = 分配人员的地方，不是填报台** ——
    管理视角（教研室主任 / 院系管理员 / 超管，`!isTeacher`）传 `assignment-mode`，
    抽屉内对**非本人负责**的档案一律只读（能看材料 / 预览 / 下载 PDF）。
    本人负责的档仍可写（负责人即填报人，院系管理员发布的院系级档案就属于这种）；
    教师视角**不传**，填报路径一字未改。
  -->
  <ArchiveDetailDrawer
    ref="drawerRef"
    v-model:visible="detailVisible"
    :archive-id="detailArchiveId"
    :initial-tab="detailInitialTab"
    :assignment-mode="!isTeacher"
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

/* 院系级公共池提示条：夹在筛选卡与列表之间，别把列表挤下去 */
.pool-alert {
  margin-top: 12px;
}

/* Phase 226：分配弹窗与学年任务弹窗的正文 */
.assign-panel__name {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.assign-panel__current {
  margin: 0 0 14px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* 批量分配：一行摘要把几个档案名挤在一起，允许换行、别撑破弹窗 */
.assign-panel__current--wrap {
  line-height: 1.6;
  word-break: break-all;
}

/* 批量分配失败清单：红字列表，明确「哪几条没分、为什么」 */
.assign-panel__fails {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 4px;
  background: var(--el-color-danger-light-9);
  border: 1px solid var(--el-color-danger-light-7);
}

.assign-panel__fails-title {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--el-color-danger);
}

.assign-panel__fails ul {
  margin: 0;
  padding-left: 18px;
  max-height: 140px;
  overflow-y: auto;
}

.assign-panel__fails li {
  font-size: 12px;
  line-height: 1.7;
  color: var(--el-text-color-regular);
}

.assign-panel__hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--el-text-color-secondary);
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
