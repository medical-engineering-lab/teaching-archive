<script setup lang="ts">
/**
 * 档案详情**页壳**（Phase 66 建立 → Phase 67 收敛为「顶部只有一个主操作」）。
 *
 * ```text
 * ┌ 编号 + 名称 ───────────────────────────────────────────────┐
 * │ 档案类型 · 状态 · 编号                        [主操作]      │
 * ├ 有表：概览 │ 材料清单 │ 附件(只读) │ 历史记录 │ 流转记录     │
 * │ 无表：概览 │ 材料清单 │ 历史记录 │ 流转记录                 │
 * └────────────────────────────────────────────────────────────┘
 * ```
 *
 * Phase 67 边界（`docs/phase67-archive-detail-ia-v2.md`）：
 * - **没有**「更多 ▾」：顶部只渲染 `ArchivePrimaryAction` 一个按钮；
 * - **没有**授权块（前端入口下线，后端 `GET|PUT /archives/{id}/grants` 保留）；
 * - ⚠️ **2026-10-19（Phase 168）又一轮裁决**：档案级操作（下载 / 删除/申请删除 /
 *   恢复 / 永久删除）**全部回到卡片的操作区**，抽屉里不再有任何附加动作 ——
 *   本节 2026-10-13 的「补进本抽屉」结论**已被推翻**，附加动作能力整体删除；
 *   抽屉只保留主操作（提交 / 审核 / 查看），点卡片空白进详情、点按钮不进详情；
 * - 动作显隐**只读后端 `detail.can_*`**（`can_edit_metadata` / `can_submit_project` /
 *   `can_review_archive`），前端不再拼权限码；主操作由 `resolvePrimaryAction` 解析；
 * - 其余入口各自归位：编辑信息 → 概览右上角；编辑内容 → 材料清单；
 *   编辑表格 / 申请修改 → **材料清单**（Phase 105 §三「归档文件」页签退役后，文件版本 /
 *   申请修改能力整体下沉到材料清单的展开行与头部；不再有独立的归档文件页签）。
 *
 * **Phase 234（2026-11-20 用户裁决）**：抽屉新增 `assignmentMode` —— **档案中心**是
 * 「分配人员」的工作台，不是填报台。传了本标记后，**不是本人负责**的档案一律只读：
 * 顶部无提交 / 审核 / 重新打开，概览无「编辑信息」，材料清单无新增 / 修改 / 删除 / 改名 /
 * 申请修改，只剩「看材料 / 预览 / 下载 PDF」。教师端与项目中心不传，行为不变。
 * 判定按**负责人**而非角色 —— 负责人即填报人，按角色收口会把院系管理员自己的档也锁死。
 *
 * **Phase 237（2026-11-20 用户裁决）**：**教研室主任**的档案弹出页**不出现「审核」** ——
 * 「教研室主任档案弹出页去掉审核按钮，审核工作只在的我的审核中完成」。
 * 主操作退化为「查看审核进度」；审核一律在项目中心「待我审核」的行内按钮完成
 * （那里有 Phase 231 的内联填报内容）。学院 / 超管 / 教师不受影响。
 *
 * 懒加载（Phase 66 §4.2 不变）：各页签组件**自取数据**，`el-tab-pane` 用 `lazy`。
 * 维护档案**默认页签 = 材料清单**（Phase 76：无配置表时退化「附件」），故 Phase 65 的「打开详情即幂等 `ensure`」行为不变。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getArchive,
  requestArchiveAmend,
  reviewArchive,
  submitArchive,
  submitArchiveAmend,
  discardArchiveAmend,
  discardDraftArchive,
  submitMaintenanceArchive,
  updateArchive,
  reopenArchive,
  claimArchive,
  type ArchiveDetail,
} from '@/api/archives'
import { markMemberReady, unconfirmProjectMember } from '@/api/maintenance'
import { stripLedgerPrefix } from '@/utils/archiveName'
import { notifyError } from '@/utils/notify'
import {
  ARCHIVE_TAB_LABELS,
  resolveArchiveTabKeys,
  resolveDefaultTab,
  resolvePrimaryAction,
  type ArchiveAction,
  type ArchiveActionCode,
  type ArchiveEntrySummary,
  type ArchiveTabKey,
} from '@/utils/archiveActions'
import { openArchiveEntryForm } from '@/utils/archiveNavigation'
import {
  archiveStatusTagEffect,
  archiveStatusTagWithAmend,
  archiveStatusTextWithAmend,
  isVoidStatus,
} from '@/utils/archiveStatus'
import { useAuthStore } from '@/stores/auth'
import ArchivePrimaryAction from '@/components/ArchivePrimaryAction.vue'
import ArchiveOverviewTab from '@/components/ArchiveOverviewTab.vue'
import ArchiveContentTab from '@/components/ArchiveContentTab.vue'
import ArchiveHistoryTab from '@/components/ArchiveHistoryTab.vue'
import ArchiveTimelineTab from '@/components/ArchiveTimelineTab.vue'
import UserSelect from '@/components/UserSelect.vue'
import RichTextEditor from '@/components/RichTextEditor.vue'
import AppFormDialog from '@/components/AppFormDialog.vue'

const props = withDefaults(defineProps<{
  visible: boolean
  archiveId: number | null

  /**
   * Phase 70：打开详情时希望先落到哪个页签（可选）。
   * 用于「年度记录」弹窗里的「管理附件 / 查看历史记录」跳转 —— 落到对应页签而不是默认页签。
   * 取值若不属于该档案类型的页签集合，自动退化为默认页签。
   */
  initialTab?: ArchiveTabKey
  /**
   * 打开填报页后回到哪个页面。默认档案中心；项目中心应传
   * `/task-center?tab=my-maintenance`，否则保存/删除后会跳到档案中心。
   */
  returnPath?: string
  /**
   * Phase 209：只有“手动上传建档”入口允许未提交关闭即物理删除。
   * “我维护的档案”等项目档案入口传 false，只关闭详情，不触发放弃草稿。
   */
  allowDiscardDraft?: boolean
  /**
   * Phase 234（2026-11-20 用户裁决）：**档案例中心的「分配视图」**。
   *
   * 用户原话：
   * > 档案中心中的档案标题不能点开填写内容，这个只是分配人员，不能编辑档案
   *
   * 口径：**分配视图下，不是本人负责的档案一律只读** —— 标题仍可点开
   * （看概览 / 材料 / 历史 / 流转，能预览和下载 PDF），但顶部没有提交 / 审核 / 重新打开，
   * 概览没有「编辑信息」，材料清单没有新增 / 修改 / 删除 / 改名。
   *
   * 为什么是「按负责人」而不是「按角色」：**负责人即填报人**（维护档案与项目档案同此口径），
   * 院系管理员发布的院系级档案负责人就是他自己 —— 按角色收口会把他自己的档也锁死；
   * 按负责人收口则天然满足「别人分到的档我只看不动」，教师端也因此零改动。
   *
   * 教师端 / 项目中心（填报主战场）**不传**本标记 → 行为与 Phase 233 完全一致。
   */
  assignmentMode?: boolean
}>(), {
  // Vue 会把缺省的 Boolean prop 强转为 false；手动上传入口必须显式默认 true。
  allowDiscardDraft: true,
  assignmentMode: false,
})

const emit = defineEmits<{
  'update:visible': [value: boolean]
  /** 详情里的写操作改动了列表数据（提交 / 审核 / 编辑信息）→ 父级刷新列表。 */
  changed: []
}>()

const authStore = useAuthStore()
const router = useRouter()

const loading = ref(false)
const detail = ref<ArchiveDetail | null>(null)
const activeTab = ref<ArchiveTabKey>('overview')
/** 当前材料摘要（由「材料清单」页签上抛）——附件 / 历史等页签按它取「当前材料」。 */
const entrySummary = ref<ArchiveEntrySummary | null>(null)
/** 页签数据的统一刷新信号（实时刷新 / 任一子页签写操作后递增）。 */
const dataToken = ref(0)

const isSuper = computed(() => authStore.profile.isSuper === true)
/**
 * Phase 99 §4：**档案级**「提交这份档案是否进审核」（后端 `ArchiveDetail.requires_review`）。
 *
 * 取代父级传的 `archiveHasReviewer`（那是**当前登录人**的审核链）—— 查看别人的档案时，
 * 「我的审核人」与「这份档案的审核人」不是一回事。提交时后端仍会终判。
 */
const archiveRequiresReview = computed(() => detail.value?.requires_review === true)
/**
 * Phase 96 §0-5：是否**教研**（`maintenance:configure` 且非超管）。
 * 判别键沿用 Phase 95 §35.2 的结论（COLLEGE_ADMIN 持 override 不持 configure；
 * DEPT_ADMIN 两个都持）—— 只用于**提交文案**分档，不参与按钮显隐。
 */
const isDeptAdmin = computed(
  () => !isSuper.value && authStore.hasPermission('maintenance:configure'),
)
/**
 * Phase 237：**教研室主任**（`DEPARTMENT_ADMIN` 且非超管）。
 *
 * 只用于「档案弹出页不给审核」这一条裁决 —— 不是新的权限口径
 * （按钮显隐仍只读后端 `can_*`，这里是在后端给的能力之上**再收一层产品约束**）。
 * 角色互斥（教研室 / 学院 / 超管 / 教师不叠加），所以不必再排除 `COLLEGE_ADMIN`。
 */
const isDeptDirector = computed(
  () => !isSuper.value && authStore.roles.includes('DEPARTMENT_ADMIN'),
)
const isMaintenance = computed(() => detail.value?.archive_type === 'MAINTENANCE')
const isManagement = computed(
  () =>
    isSuper.value ||
    authStore.roles.includes('COLLEGE_ADMIN') ||
    authStore.roles.includes('DEPARTMENT_ADMIN'),
)

/**
 * Phase 234：**只读查看态**（分配视图 + 不是本人负责的档案）。
 *
 * 判定放在抽屉内部（而不是父级传一个 `readonly`）：父级打开详情时只有列表行数据，
 * 「负责人是不是我」要等 `GET /archives/{id}` 回来才知道。详情未就绪时先按可写渲染，
 * 拿到 detail 后再收紧 —— 中间不闪错（按钮只多不少一次）。
 */
const readOnly = computed(() => {
  if (!props.assignmentMode) return false
  const current = detail.value
  if (!current) return false
  const me = authStore.profile.id
  return me === null || current.responsible_user_id !== me
})

/**
 * Phase 234：只读态**仍可执行**的动作码 —— 只有「切到材料清单看内容」与「看审核进度」，
 * 其余（提交项目 / 提交维护档案 / 提交修改 / 审核 / 确认 / 取消确认）一律不渲染。
 */
const READONLY_ACTION_CODES: ArchiveActionCode[] = ['view_content', 'view_timeline']

/**
 * Phase 237：教研室主任在档案弹出页的**替代主操作**（替代「审核」）。
 * 单独声明成一个 `ArchiveAction`，别在 computed 里写字面量 —— 字面量会被推成 `string`，
 * `vue-tsc` 会在 `ArchivePrimaryAction` 的 `:action` 上直接报 TS2322。
 */
const VIEW_TIMELINE_ACTION: ArchiveAction = {
  code: 'view_timeline',
  label: '查看审核进度',
  type: 'primary',
}

/**
 * 页签集合。
 *
 * Phase 106 §二：`resolveArchiveTabKeys` **按 `has_form` 分两套** ——
 * 无表档案 4 个（**无「附件」页签**），有表档案 5 个（附件页签只读）。
 */
const tabs = computed<ArchiveTabKey[]>(() =>
  resolveArchiveTabKeys(detail.value?.archive_type, { hasForm: detail.value?.has_form }),
)

/** 详情页标题：编号 + 名称。名称去掉自动生成的「台账-」前缀（2026-11-19 用户反馈）。 */
const title = computed(() =>
  detail.value
    ? `${detail.value.archive_no} ${stripLedgerPrefix(detail.value.name)}`
    : '档案详情',
)

/* ------------------- 归档后「申请修改」入口（Phase 105 迁移） ------------------- */
/** Phase 45/46：是否处于「修改中」（后端 `review_kind`，刷新后仍在）。 */
const inAmendDraft = computed(() => detail.value?.review_kind === 'ARCHIVE_AMEND_DRAFT')
/**
 * 项目档案「申请修改」显隐。
 *
 * Phase 105 §三：入口由**归档文件页签**（已退役）迁到**材料清单头部**
 * （`ArchiveContentTab` → `ArchiveEntryContent` 的 `request-amend` 事件回到本文件开弹窗）。
 * 判定口径不变（已归档 + 未在修改中 + 非超管 + `archive:amend`）。
 */
const canRequestAmend = computed(
  () =>
    detail.value?.status === 'archived' &&
    !inAmendDraft.value &&
    !isSuper.value &&
    // Phase 234：分配视图的只读态不提供「申请修改」（那是编辑类写入）。
    !readOnly.value &&
    authStore.hasPermission('archive:amend'),
)

/** 顶部**唯一**主操作（Phase 67）。 */
const primaryAction = computed(() => {
  const current = detail.value
  if (!current) return null
  const action = resolvePrimaryAction({
      can_confirm_member: detail.value?.can_confirm_member === true,
      confirm_blocked_reason: detail.value?.confirm_blocked_reason ?? null,
      member_id: detail.value?.member_id ?? null,
      can_unconfirm_member: detail.value?.can_unconfirm_member === true,
      unconfirm_blocked_reason: detail.value?.unconfirm_blocked_reason ?? null,
    hasReviewer: archiveRequiresReview.value,
    deptAdmin: isDeptAdmin.value,
    detail: current,
    entry: isMaintenance.value ? entrySummary.value : null,
  })
  if (!action) return null
  // Phase 234：只读态只放行「纯看」的动作码（切页签 / 看进度）。
  // 提交 / 审核 / 确认 / 提交修改 一律不渲染 —— 档案中心不是填报的地方。
  if (readOnly.value && !READONLY_ACTION_CODES.includes(action.code)) return null
  // Phase 237（2026-11-20 用户裁决）：**教研室主任的档案页不出现「审核」**。
  // 用户原话：「教研室主任档案弹出页去掉审核按钮，审核工作只在的我的审核中完成」。
  // 详情抽屉只负责看；审核统一走项目中心「待我审核」的行内「审核」按钮（含内联填报内容）。
  // 主操作退化成「查看审核进度」，别让右上角空着（空着会让人以为按钮丢了）。
  if (isDeptDirector.value && action.code === 'review') {
    return VIEW_TIMELINE_ACTION
  }
  return action
})

/* ------------------------------ 加载 ------------------------------ */
async function open(archiveId: number): Promise<void> {
  loading.value = true
  try {
    detail.value = await getArchive(archiveId)
    entrySummary.value = null
    const wanted = props.initialTab
    const hasForm = detail.value.has_form
    activeTab.value =
      wanted && resolveArchiveTabKeys(detail.value.archive_type, { hasForm }).includes(wanted)
        ? wanted
        : resolveDefaultTab(detail.value.archive_type, { hasForm })
    dataToken.value += 1
  } catch (err) {
    detail.value = null
    notifyError(err instanceof Error ? err.message : '打开档案详情失败')
  } finally {
    loading.value = false
  }
}

/** 详情实时刷新 / 手动刷新：重拉档案并让当前页签数据跟着刷新。 */
async function refresh(): Promise<void> {
  const current = detail.value
  if (!current) return
  try {
    detail.value = await getArchive(current.id)
    dataToken.value += 1
  } catch {
    /* 详情刷新失败不打扰用户（下一次事件 / 手动刷新会补上） */
  }
}

watch(
  () => [props.visible, props.archiveId] as const,
  ([visible, archiveId]) => {
    if (visible && archiveId) void open(archiveId)
  },
  { immediate: true },
)

/* ------------------- 重新打开（已归档 → 草稿，2026-11-17） ------------------- */
const reopenBusy = ref(false)

/**
 * 把**已归档**档案退回草稿，便于整份重填。
 *
 * 与「申请修改」的区别：不生成新版本、不走审核；退回后重新变回可编辑草稿，
 * 改完须重新提交 → 审核 → 归档。按钮显隐**只读**后端能力位 `can_reopen`
 * （与 `reopen_archive()` 服务层闸门同源），前端不拼角色 / 权限码。
 */
async function onReopenArchive(): Promise<void> {
  const current = detail.value
  if (!current) return
  let reason = ''
  try {
    const result = await ElMessageBox.prompt(
      '档案将退回「草稿」状态，可直接编辑。改完后需要重新提交、重新审核并归档；原归档版本与 PDF 会保留。',
      '重新打开已归档档案',
      {
        type: 'warning',
        confirmButtonText: '退回草稿',
        cancelButtonText: '取消',
        inputPlaceholder: '退回原因（可选，写入操作日志）',
        inputValue: '',
        closeOnClickModal: false,
      },
    )
    reason = (result.value || '').trim()
  } catch {
    return
  }
  reopenBusy.value = true
  try {
    await reopenArchive(current.id, reason || undefined)
    // 写接口返回体不带能力位（约定：写后重拉详情），退回草稿后按钮 / 页签全按新状态重算。
    detail.value = await getArchive(current.id)
    dataToken.value += 1
    ElMessage.success('已退回草稿，可以继续编辑')
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '重新打开失败')
  } finally {
    reopenBusy.value = false
  }
}

/* --------------------- 认领到本室（院系级未分配 → 本室，2026-11-17） --------------------- */
const claimBusy = ref(false)

/**
 * 把「院系级未分配」档案认领到本教研室。
 *
 * 背景：档案按组织分级隔离 —— 院系保存院系的档案，教研室保存教研室的档案，彼此独立。
 * 新建时若直接挂在学院层级（`department_id === college_id`），会进「公共池」
 * （`assign_status = 'unassigned'`），本院所有教研室主任**只读可见**；认领后
 * `department_id` 改成本室、`assign_status` 转 `assigned`，此后只有本室可见可写。
 *
 * 按钮显隐**只读**后端能力位 `can_claim`（与 `can_claim_archive()` 同源），不拼角色。
 */
async function onClaimArchive(): Promise<void> {
  const current = detail.value
  if (!current) return
  try {
    await ElMessageBox.confirm(
      `认领后本档案归入「${authStore.profile.departmentName || '本教研室'}」，其他教研室将不再看到它；` +
        '此操作不可自行撤回，如需退回公共池请联系学院管理员。',
      '认领到本教研室',
      {
        type: 'warning',
        confirmButtonText: '确认认领',
        cancelButtonText: '取消',
        closeOnClickModal: false,
      },
    )
  } catch {
    return
  }
  claimBusy.value = true
  try {
    await claimArchive(current.id)
    // 写接口返回体不带能力位（约定：写后重拉详情），认领后归属 / 按钮 / 页签全按新状态重算。
    detail.value = await getArchive(current.id)
    dataToken.value += 1
    ElMessage.success('已认领到本教研室')
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '认领失败')
  } finally {
    claimBusy.value = false
  }
}

/* --------------------------- 主操作分发 --------------------------- */
/**
 * Phase 75 §2.2：主操作「提交」= **整档提交**
 * （`POST /archives/{id}/submit-maintenance`）。
 *
 * 弹确认（沿用「提交后该维护档案进入归档流程，教师本人将无法再修改」），确认后逐条材料
 * 生成 `submit` 版本 + 归档 PDF，档案进归档；**幂等**（已归档时后端直接返回当前详情）。
 */
const archiveSubmitting = ref(false)

async function onSubmitMaintenance(): Promise<void> {
  if (archiveSubmitting.value) return
  const current = detail.value
  if (!current) return
  try {
    await ElMessageBox.confirm(
      '提交后该维护档案进入归档流程，教师本人将无法再修改（如需变更请联系教研室管理员）。确认提交？',
      '提交',
      { type: 'warning', confirmButtonText: '确认提交', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  if (archiveSubmitting.value) return
  archiveSubmitting.value = true
  try {
    await submitMaintenanceArchive(current.id)
    ElMessage.success('已提交，档案进入归档流程')
    await refresh()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '提交失败')
  } finally {
    archiveSubmitting.value = false
  }
}

/**
 * 当前这次路由跳转是「去填报页」——它不是关抽屉，不该触发
 * `canClose()` 的草稿放弃确认；否则用户点「修改」会先被问「是否放弃」。
 */
let allowFormNavigation = false

/** 打开在线表格（材料清单「编辑内容 / 填报」与「查看」只读预览共用同一条通道）。 */
async function openEditContent(formInstanceId?: number | null): Promise<void> {
  const current = detail.value
  if (!current) return
  // Phase 234：只读态把「修改」一律降级成只读预览 —— 分配视图不许改内容，
  // 但材料仍然要能点开看（`FormFillView` 既有 `review=1` 只读能力）。
  if (readOnly.value) {
    const target = formInstanceId ?? entrySummary.value?.form_instance_id ?? null
    if (target !== null) await openViewContent(target)
    return
  }
  allowFormNavigation = true
  try {
    const failure = await openArchiveEntryForm(router, {
      archiveId: current.id,
      formInstanceId: formInstanceId ?? entrySummary.value?.form_instance_id ?? null,
      returnTab: activeTab.value,
      returnPath: props.returnPath ?? '/archives',
    })
    // 导航成功才关抽屉；被路由守卫取消（failure 非空）则保持原样。
    if (!failure) emit('update:visible', false)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '打开在线表格失败')
  } finally {
    allowFormNavigation = false
  }
}

/**
 * Phase 73 补丁：材料列表「查看」在**无归档 PDF** 时的只读内容预览。
 *
 * 复用同一条路由通道，只多带 `readonly` → 填报页带 `review=1` 进只读态
 * （`FormFillView` 既有能力），不再「无 PDF 就置灰报错」。
 */
async function openViewContent(formInstanceId: number): Promise<void> {
  const current = detail.value
  if (!current) return
  allowFormNavigation = true
  try {
    const failure = await openArchiveEntryForm(router, {
      archiveId: current.id,
      formInstanceId,
      readonly: true,
      returnTab: activeTab.value,
      returnPath: props.returnPath ?? '/archives',
    })
    if (!failure) emit('update:visible', false)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '打开只读预览失败')
  } finally {
    allowFormNavigation = false
  }
}

async function runPrimaryAction(code: ArchiveActionCode): Promise<void> {
  // Phase 234：只读态只放行纯看动作（按钮本就不渲染，这里是第二道闸）。
  if (readOnly.value && !READONLY_ACTION_CODES.includes(code)) return
  switch (code) {
    case 'submit_maintenance':
      await onSubmitMaintenance()
      break
    case 'view_content':
      // Phase 105 §三：页签集合恒定含「材料清单」，直接落它。
      activeTab.value = 'content'
      break
    case 'submit_archive':
      await onSubmitArchive()
      break
    case 'submit_amend':
      // Phase 102 §4.3：详情页「提交修改（并审核）」—— 两段式第二段
      await onSubmitAmendFromDetail()
      break
    case 'review':
      openReview()
      break
    case 'view_timeline':
      activeTab.value = 'timeline'
      break
      case 'unconfirm_project_member': {
        const umid =
          detail.value?.unconfirm_member_id ?? detail.value?.member_id ?? null
        if (umid === null) break
        let ok = false
        try {
          await ElMessageBox.confirm(
            '取消确认后，你已提交的材料将退回「未确认」，可继续修改；负责人需等你重新确认后才能提交。确认取消？',
            '取消确认',
            { type: 'warning', confirmButtonText: '确认提交', cancelButtonText: '取消' },
          )
          ok = true
        } catch {
          ok = false
        }
        if (!ok) break
        await unconfirmProjectMember(detail.value!.id, umid)
        ElMessage.success('已取消确认，可继续修改')
        await refresh()
        break
      }
      case 'confirm_project_member': {
        const mid = detail.value?.member_id ?? null
        if (mid === null) break
        await markMemberReady(detail.value!.id, mid)
        ElMessage.success('已确认，等负责人提交')
        await refresh()
        break
      }
  }
}

/* ------------------------------ 编辑信息 ------------------------------ */
/** 概览右上角「编辑信息」：只改**档案元数据**，不碰内容 / 表格 / 附件 / PDF。 */
const editVisible = ref(false)
const editSaving = ref(false)
const editForm = reactive({
  name: '',
  archive_no: '',
  year: new Date().getFullYear(),
  responsible_user_id: undefined as number | undefined,
  description: '',
})

/**
 * Phase 75 §2.1：无改权限（普通教师）→ 编辑弹窗降级为**只读查看**。
 *
 * ⚠️ 2026-10-17 裁决 B2 起，教师（含本人负责的档）`can_edit_metadata` 恒 False，
 * 概览页连「编辑信息」入口都不再渲染（`ArchiveOverviewTab` 的 2026-10-13 口径），
 * 所以这里的只读分支实际只剩「曾拿到权限、随后被收回」的边角场景 —— 逻辑保留不动。
 */
const editReadonly = computed(() => readOnly.value || !detail.value?.can_edit_metadata)
const editDialogTitle = computed(() =>
  editReadonly.value ? '查看档案信息' : '编辑档案信息',
)

function openEditInfo(): void {
  const current = detail.value
  if (!current) return
  editForm.name = current.name
  editForm.archive_no = current.archive_no
  editForm.year = current.year
  editForm.responsible_user_id = current.responsible_user_id ?? undefined
  editForm.description = current.description ?? ''
  editVisible.value = true
}

async function submitArchiveEdit(): Promise<void> {
  if (editReadonly.value) return
  const current = detail.value
  if (!current || !editForm.name.trim() || !editForm.archive_no.trim()) {
    ElMessage.warning('名称和编号不能为空')
    return
  }
  editSaving.value = true
  try {
    // 2026-10-17 裁决：编辑信息**只保存** —— 不再顺手 `submitArchive`，也不再把
    // 状态偷偷写成 `draft`；送审统一走「提交项目 / 提交修改并审核」。
    await updateArchive(current.id, {
      name: editForm.name,
      archive_no: editForm.archive_no,
      year: editForm.year,
      responsible_user_id: editForm.responsible_user_id,
      description: editForm.description,
    })
    ElMessage.success('已保存')
    editVisible.value = false
    await refresh()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    editSaving.value = false
  }
}

/* ------------------------------ 编辑表格 ------------------------------ */
/**
 * Phase 105 §三：原「归档文件」页签的「编辑表格 / 选表」入口（`formEditPickerVisible` /
 * `formEditTargets` / `openOriginalFormEdit` / `openFormInstanceForEdit`）**整体删除** ——
 * 页签退役后「行内按 `form_instance_id` 直开」已由材料清单的「修改」承担
 * （`ArchiveEntryContent` → `edit-content` → 本文件 `openEditContent`）。
 */

/* ------------------------------ 提交 / 审核 ------------------------------ */
async function onSubmitArchive(): Promise<void> {
  if (archiveSubmitting.value) return
  const current = detail.value
  if (!current) return
  try {
    await ElMessageBox.confirm(
      archiveRequiresReview.value
        ? '提交后档案进入审核流程，审核通过才会归档。确认提交？'
        : '当前未配置审核人，提交后将直接归档入库。确认提交？',
      archiveRequiresReview.value ? '提交审核' : '提交并归档',
      { type: 'warning' },
    )
  } catch {
    return
  }
  if (archiveSubmitting.value) return
  archiveSubmitting.value = true
  try {
    await submitArchive(current.id)
    ElMessage.success(archiveRequiresReview.value ? '已提交审核' : '当前无审核人，已直接归档入库')
    await refresh()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '提交失败')
  } finally {
    archiveSubmitting.value = false
  }
}

const reviewVisible = ref(false)
const reviewing = ref(false)
const reviewForm = reactive<{ action: 'approve' | 'reject'; reject_reason: string }>({
  action: 'approve',
  reject_reason: '',
})

function openReview(): void {
  reviewForm.action = 'approve'
  reviewForm.reject_reason = ''
  reviewVisible.value = true
}

async function submitReview(): Promise<void> {
  const current = detail.value
  if (!current) return
  if (reviewForm.action === 'reject' && !reviewForm.reject_reason.trim()) {
    ElMessage.warning('退回必须填写原因')
    return
  }
  reviewing.value = true
  try {
    await reviewArchive(current.id, {
      action: reviewForm.action,
      reject_reason: reviewForm.action === 'reject' ? reviewForm.reject_reason.trim() : null,
    })
    ElMessage.success(reviewForm.action === 'approve' ? '已通过并归档' : '已退回草稿')
    reviewVisible.value = false
    await refresh()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '审核失败')
  } finally {
    reviewing.value = false
  }
}

/* ------------------------------ 申请修改 ------------------------------ */
const amendVisible = ref(false)
const amendSubmitting = ref(false)
const amendForm = reactive<{ reason: string; versionNote: string; file: File | null }>({
  reason: '',
  versionNote: '',
  file: null,
})

function openAmendDialog(): void {
  amendForm.reason = ''
  amendForm.versionNote = ''
  amendForm.file = null
  amendVisible.value = true
}

/** el-upload 只做选择（auto-upload=false），文件由提交时随申请表一起上送。 */
function onAmendFileChange(uploadFile: { raw?: File }): void {
  amendForm.file = uploadFile.raw ?? null
}

async function submitAmend(): Promise<void> {
  const current = detail.value
  if (!current) return
  if (!amendForm.reason.trim()) {
    ElMessage.warning('请填写修改原因')
    return
  }
  amendSubmitting.value = true
  try {
    await requestArchiveAmend(current.id, {
      reason: amendForm.reason.trim(),
      versionNote: amendForm.versionNote.trim() || null,
      file: amendForm.file,
    })
    ElMessage.success('已进入修改中：可继续编辑 / 上传新版本，完成后点「提交审核」')
    amendVisible.value = false
    await refresh()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '提交失败，请稍后重试')
  } finally {
    amendSubmitting.value = false
  }
}

/* --------------------------- 子页签联动 --------------------------- */
/** 子页签写操作（附件 / 回退）后：刷新详情并让各页签跟着刷新。 */
async function onChildChanged(): Promise<void> {
  await refresh()
  emit('changed')
}

function onEntryChange(summary: ArchiveEntrySummary | null): void {
  entrySummary.value = summary
}

/* ---------------- 归档后修改：提交 / 废弃（Phase 102 §4.3 / §5） ---------------- */
/**
 * 详情页主按钮「提交修改（并审核）」—— 两段式**第二段**（申报在填报页只保存）。
 *
 * 前置显隐 = `has_pending_amend && can_submit_amend`（修改中 + 本人是申请人，
 * `resolvePrimaryAction` 已按它渲染）；有审核人 → `ARCHIVE_AMEND` 送审，
 * 无审核人 / 学院 / 超管 → 免审直接生效（后端 `submit_amend` 终判）。
 * Phase 137（`DR-011`）起**关闭确认框不再承载提交**（只走主按钮），故 `confirmed` 分支
 * 只剩 `confirmed=false` 这一条实际入口；参数保留仅为不动主按钮调用形态。
 */
async function onSubmitAmendFromDetail(confirmed = false): Promise<boolean> {
  if (amendSubmitting.value) return false
  const current = detail.value
  if (!current) return false
  if (!confirmed) {
    try {
      await ElMessageBox.confirm(
        current.requires_review
          ? '提交后将进入学院审核流程，审核通过前改动不生效。确认提交？'
          : '当前未配置审核人，提交后改动直接生效（免审直通）。确认提交？',
        current.requires_review ? '提交修改并审核' : '提交修改',
        { type: 'warning', confirmButtonText: '确认提交', cancelButtonText: '取消' },
      )
    } catch {
      return false
    }
  }
  if (amendSubmitting.value) return false
  amendSubmitting.value = true
  try {
    const result = await submitArchiveAmend(current.id)
    ElMessage.success(result.approved ? '已提交（免审），已生效' : '已提交，等待学院审核')
    await refresh()
    emit('changed')
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '提交失败')
    return false
  } finally {
    amendSubmitting.value = false
  }
}

/**
 * **废弃**本轮修改（Phase 102 §4.2/§5）：恢复修改前内容 + 清除 review 状态。
 * 返回是否成功（退出三选项据此决定要不要放行关闭）。
 */
async function onDiscardAmend(): Promise<boolean> {
  const current = detail.value
  if (!current) return false
  try {
    await discardArchiveAmend(current.id)
    ElMessage.success('已废弃本次修改，内容已恢复到修改前')
    await refresh()
    emit('changed')
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '废弃失败')
    return false
  }
}

/* -------- 关闭 / 离开判定（Phase 96 §3.4 / Phase 102 §5 / Phase 138 / Phase 139） -------- */
/**
 * **统一判定「能不能关 / 能不能走」——全组件唯一的确认点。**
 *
 * 三个出口共用它，因此确认框**只会弹一次**：
 * - `el-dialog` 的 `before-close`（X / Esc / 遮罩）→ `onBeforeClose(done)`（见下）；
 * - `onBeforeRouteLeave`（浏览器后退 / 点菜单）→ 返回 `false` 即**取消导航**；
 * - `beforeunload`（F5 / 关标签页）**不走它** —— 浏览器不允许卸载时跑异步请求，
 *   那里只做原生提示（`handleBeforeUnload`），见 `DR-011` §11「已知差异」。
 *
 * 顺序（逐条照搬原 `onBeforeClose`，只是把 `done()` 换成 `return true`）：
 * 1. 提交 / 废弃进行中 → `false`（与现状同口径：拦下，不放行）；
 * 2. 「修改中」→ Phase 137 / `DR-011` 的两按钮确认框（文案 / 按钮**一字不改**）：
 *    **Phase 139** 起，确认框上的 ✕ / Esc = **取消**（=「继续修改」）⇒ `false`（**连导航一起
 *    取消**）；**只有**「废弃本次修改」按钮才 `return await onDiscardAmend()`（成功才放行）；
 * 3. 手工未提交草稿 → 提示“档案尚未提交”，确认后物理丢弃，取消则留在详情；
 * 4. 其余情况 → 直接放行。
 *
 * 返回 `true` = 放行（关抽屉 / 允许导航 / 允许卸载）；`false` = 留在原地。
 */
async function canClose(): Promise<boolean> {
  // 0) **抽屉没开 ⇒ 没有「正在被放弃的内容」可保护**。
  //    `detail` 关抽屉后**不清空**（留着让关闭动画不闪空），所以「上次开过的手工草稿」
  //    会残留在 `detail` 里 —— 若只按 `detail` 判，关掉抽屉后点菜单会**再弹一次**丢弃确认，
  //    而且那次丢弃必然失败（档案已删）→ 导航被永久卡住。故这里必须按 `props.visible` 判。
  if (!props.visible) return true
  // 1) 提交 / 废弃进行中：拦下（不弹窗、不放行）
  if (amendSubmitting.value || archiveSubmitting.value) return false
  // 2) 「修改中」：确认框只承载「留 / 弃」（Phase 137 / DR-011）
  if (detail.value?.has_pending_amend && detail.value?.can_submit_amend) {
    try {
      await ElMessageBox.confirm(
        '本轮修改还未提交。关闭将放弃本轮修改，内容会回滚到修改前。',
        '有未提交的修改',
        {
          type: 'warning',
          closeOnClickModal: false,
          confirmButtonText: '废弃本次修改',
          cancelButtonText: '继续修改',
        },
      )
    } catch {
      // **Phase 139（`DR-011` §12）**：确认框的 ✕ / Esc = **取消**（=「继续修改」）——
      // 不区分 cancel / close：不废弃、不关、**且取消导航**（返回 false）。
      // 回滚不可撤销，故「废弃本次修改」按钮是**唯一**入口。
      return false
    }
    // 走到这里 = 点了「废弃本次修改」按钮：
    // **提交不在此列** —— Phase 137 起提交只走右上角主按钮，关闭流程只承载「留 / 弃」。
    return await onDiscardAmend()
  }
  // 3) 手工上传建档、从未提交的草稿：离开前提示，确认后物理丢弃并关闭。
  //    `can_discard_draft` 由后端判定，只对“手工建档 + 当前草稿 + 无 submit 版本”为真。
  const current = detail.value
  if (props.allowDiscardDraft !== false && current?.can_discard_draft === true) {
    try {
      await ElMessageBox.confirm(
        '这份档案还没有提交。离开后它不会被保存，也不会留下任何记录。确定要离开吗？',
        '档案尚未提交',
        {
          type: 'warning',
          closeOnClickModal: false,
          confirmButtonText: '放弃并离开',
          cancelButtonText: '继续填写',
        },
      )
    } catch {
      return false
    }
    try {
      await discardDraftArchive(current.id)
      ElMessage.success('已放弃该草稿')
      emit('changed')
      return true
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '放弃草稿失败')
      return false
    }
  }
  return true
}

/** `el-dialog` 的 `before-close`（X / Esc / 遮罩）：判定通过才 `done()`。 */
function onBeforeClose(done: () => void): void {
  void (async () => {
    if (await canClose()) done()
  })()
}

/* ---------------------- Phase 138：离开页面 / 路由也要拦（同一裁决） ---------------------- */
/**
 * **抽屉是组件状态，不是路由**（`detailArchiveId` + `detailVisible`，见 `ArchivesView::openDetail`）——
 * 浏览器后退 / 点菜单会让视图卸载、抽屉随组件销毁，`before-close` **一次都不会跑**
 * （它只覆盖「用户主动关抽屉」）。故补一层路由守卫：返回 `false` = **取消导航**。
 *
 * ⚠️ 这里**只返回 boolean**，不许在这里再弹第二遍确认 —— 弹窗只在 `canClose` 里（唯一一处）。
 */
onBeforeRouteLeave(() => (allowFormNavigation ? true : canClose()))

/**
 * F5 / 关标签页：未提交的归档后修改和手工未提交草稿都做原生离开提示。
 *
 * 浏览器卸载阶段不能可靠发送删除请求，因此手工草稿在 F5 / 关标签页时只能提示，
 * 不能在卸载期间自动删除；正常关闭抽屉、后退或切换菜单会走 `canClose()` 并完成丢弃。
 */
function handleBeforeUnload(event: BeforeUnloadEvent): void {
  // 抽屉没开 ⇒ 不拦（`detail` 是残留，见 `canClose` 第 0 条）
  if (!props.visible) return
  const current = detail.value
  if (
    (current?.has_pending_amend === true && current?.can_submit_amend === true) ||
    (props.allowDiscardDraft !== false && current?.can_discard_draft === true)
  ) {
    event.preventDefault()
    event.returnValue = ''
  }
}

onMounted(() => window.addEventListener('beforeunload', handleBeforeUnload))
onBeforeUnmount(() => window.removeEventListener('beforeunload', handleBeforeUnload))

/** 供列表页实时刷新调用：只重拉档案基础信息，并让**当前页签**的数据跟着刷新。 */
defineExpose({ refresh })
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="title"
    width="94vw"
    :close-on-click-modal="false"
    :close-on-press-escape="false"
    align-center
    append-to-body
    :before-close="onBeforeClose"
    @update:model-value="emit('update:visible', $event)"
  >
    <div v-loading="loading" class="detail-body">
      <template v-if="detail">
        <!--
          顶部：状态 + **唯一**主操作（没有「更多」）。
          2026-11-18（用户裁决「只显示档案标题和编号」）：**删掉类型标签与重复的编号**——
          抽屉标题已经是「编号 + 名称」，再挂一个 `<span class="head-no">` 就是同一串字印两遍；
          类型（项目/维护档案）在列表卡片上已经有了，抽屉里不必复述。
          状态标签与「未分配」保留（用户明确要求状态可见），其余属性移到「概览」页签。
        -->
        <div class="detail-head">
          <div class="head-tags">
            <el-tag
              size="small"
              :type="archiveStatusTagWithAmend(detail.status, detail.review_kind)"
              :effect="archiveStatusTagEffect(detail.status)"
              :class="{ 'detail-status-void': isVoidStatus(detail.status) }"
            >
              <!-- Phase 105 §八.2：维护档案的 draft 也显示「草稿」（删掉「进行中」别名）；
                   **Phase 130 §A5**：处于「修改中」（`ARCHIVE_AMEND_DRAFT`）时显式标注
                   「已归档 · 修改中」——此前该状态只在抽屉里驱动一个按钮，tag 上看不出来。 -->
              {{ archiveStatusTextWithAmend(detail.status, detail.review_kind) }}
            </el-tag>
            <!--
              2026-11-17：院系级公共池标记 —— 档案挂在学院层级（`department_id === college_id`）
              且 `assign_status = 'unassigned'`。本院教研室主任只读可见，可「认领到本室」。
            -->
            <el-tag v-if="detail.assign_status === 'unassigned'" size="small" type="warning">
              未分配
            </el-tag>
            <!--
              Phase 234：「分配视图 + 不是本人负责」→ 只读。挂一个标记让用户知道
              **为什么**按钮不见了（否则会被当成功能丢失），而不是只默默少一排按钮。
            -->
            <el-tag v-if="readOnly" size="small" type="info" class="readonly-tag">
              只读查看
            </el-tag>
          </div>
          <div class="head-actions">
            <!--
              Phase 168：顶部**只有**主操作 —— 档案级的下载 / 删除 / 恢复 / 永久删除
              已迁到列表卡片，抽屉不再渲染任何额外动作。
              2026-11-17：新增两个**次操作**，显隐全部只读后端能力位，前端不拼角色：
                · 「认领到本室」`can_claim`（院系级未分配 → 本室，本院教研室主任）
                · 「重新打开」`can_reopen`（已归档 → 草稿，超管 / 本院学院管理员）
            -->
            <el-button
              v-if="detail?.can_claim"
              size="small"
              type="primary"
              plain
              :loading="claimBusy"
              title="把院系级未分配档案拉到本教研室；认领后只有本室可见可写"
              @click="onClaimArchive"
            >
              认领到本室
            </el-button>
            <el-button
              v-if="detail?.can_reopen && !readOnly"
              size="small"
              :loading="reopenBusy"
              title="把已归档档案退回草稿直接编辑；改完需重新提交审核归档"
              @click="onReopenArchive"
            >
              重新打开
            </el-button>
            <ArchivePrimaryAction :action="primaryAction" :busy="amendSubmitting || archiveSubmitting" @action="runPrimaryAction" />
          </div>
        </div>

        <el-tabs v-model="activeTab" class="detail-tabs">
          <el-tab-pane
            v-for="key in tabs"
            :key="key"
            :label="ARCHIVE_TAB_LABELS[key]"
            :name="key"
            lazy
          >
            <ArchiveOverviewTab
              v-if="key === 'overview'"
              :detail="detail"
              :in-amend-draft="inAmendDraft"
              :can-edit-metadata="Boolean(detail.can_edit_metadata) && !readOnly"
              @edit-info="openEditInfo"
            />
            <ArchiveContentTab
              v-else-if="key === 'content'"
              :archive-id="detail.id"
              :refresh-token="dataToken"
              :has-form="detail.has_form"
              :archive-type="detail.archive_type"
              :archive-status="detail.status"
              :college-id="detail.college_id ?? null"
              :department-id="detail.department_id ?? null"
              :review-kind="detail.review_kind"
              :can-request-amend="canRequestAmend"
              :readonly="readOnly"
              :responsible-user-id="detail.responsible_user_id"
              :responsible-name="detail.responsible_name"
              :management="isManagement"
              :missing-entry-ids="detail.submit_maintenance_missing_entry_ids ?? []"
              :category-code="detail.category_code ?? null"
              :has-template="Boolean(detail.has_template)"
              @entry-change="onEntryChange"
              @edit-content="openEditContent"
              @view-content="openViewContent"
              @request-amend="openAmendDialog"
              @changed="onChildChanged"
            />
            <ArchiveHistoryTab
              v-else-if="key === 'history'"
              :archive-id="detail.id"
              :archive-type="detail.archive_type"
              :archive-no="detail.archive_no"
              :refresh-token="dataToken"
              :management="isManagement"
              @changed="onChildChanged"
            />
            <ArchiveTimelineTab
              v-else-if="key === 'timeline'"
              :archive-id="detail.id"
              :refresh-token="dataToken"
            />
          </el-tab-pane>
        </el-tabs>
      </template>
      <el-empty v-else-if="!loading" description="档案不存在或无权查看" />
    </div>

    <!-- 编辑信息（概览右上角入口；只改档案元数据） -->
    <AppFormDialog v-model="editVisible" :title="editDialogTitle" width="860px">
      <el-form label-width="90px" :disabled="editReadonly">
        <el-form-item label="档案名称">
          <el-input v-model="editForm.name" />
        </el-form-item>
        <el-form-item label="档案编号">
          <el-input v-model="editForm.archive_no" />
        </el-form-item>
        <el-form-item label="学年">
          <el-input-number v-model="editForm.year" :min="2000" :max="2100" />
        </el-form-item>
        <el-form-item label="负责人">
          <UserSelect v-model="editForm.responsible_user_id" org-first style="width: 100%" />
        </el-form-item>
        <el-form-item label="说明">
          <RichTextEditor v-model="editForm.description" height="320px" />
        </el-form-item>
      </el-form>
      <template #footer>
        <template v-if="editReadonly">
          <el-button type="primary" @click="editVisible = false">关闭</el-button>
        </template>
        <template v-else>
          <el-button @click="editVisible = false">取消</el-button>
          <el-button type="primary" :loading="editSaving" @click="submitArchiveEdit">
            保存
          </el-button>
        </template>
      </template>
    </AppFormDialog>

    <!-- 审核档案：通过并归档 / 退回（必填原因） -->
    <AppFormDialog v-model="reviewVisible" title="审核档案" width="480px">
      <el-form label-width="80px">
        <el-form-item label="审核结论">
          <el-radio-group v-model="reviewForm.action">
            <el-radio value="approve">通过并归档</el-radio>
            <el-radio value="reject">退回</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="reviewForm.action === 'reject'" label="退回原因">
          <el-input
            v-model="reviewForm.reject_reason"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            placeholder="请填写退回原因（必填）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reviewVisible = false">取消</el-button>
        <el-button type="primary" :loading="reviewing" @click="submitReview">确定</el-button>
      </template>
    </AppFormDialog>

    <!-- 归档档案修改申请（原因必填 + 可选新版本文件） -->
    <AppFormDialog v-model="amendVisible" title="申请修改归档档案" width="620px">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="已归档档案不能直接修改"
        description="提交后由学院审核；通过后生成新版本（原版本保留），退回则回到申请人。"
        style="margin-bottom: 14px"
      />
      <el-form label-width="90px">
        <el-form-item label="修改原因" required>
          <el-input
            v-model="amendForm.reason"
            type="textarea"
            :rows="3"
            maxlength="2000"
            show-word-limit
            placeholder="请说明需要修改的内容与原因"
          />
        </el-form-item>
        <el-form-item label="版本说明">
          <el-input
            v-model="amendForm.versionNote"
            maxlength="2000"
            placeholder="选填：本次修改的版本说明"
          />
        </el-form-item>
        <el-form-item label="新版本文件">
          <el-upload :auto-upload="false" :limit="1" :on-change="onAmendFileChange">
            <el-button>选择文件</el-button>
            <template #tip>
              <div class="el-upload__tip">选填；不传文件则只提交修改申请</div>
            </template>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="amendVisible = false">取消</el-button>
        <el-button type="primary" :loading="amendSubmitting" @click="submitAmend">
          提交申请
        </el-button>
      </template>
    </AppFormDialog>
  </el-dialog>
</template>

<style scoped>
.detail-body {
  min-height: 76vh;
  max-height: 76vh;
  overflow-y: auto;
}

.detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.head-tags {
  display: flex;
  align-items: center;
  gap: 6px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.detail-tabs {
  margin-top: 8px;
}

/* Phase 340：「已撤销」= 白底描边 + 删除线（与「草稿」的浅灰实心分开） */
.detail-status-void {
  text-decoration: line-through;
  opacity: 0.72;
}
</style>
