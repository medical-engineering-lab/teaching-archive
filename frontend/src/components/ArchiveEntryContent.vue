<script setup lang="ts">
/**
 * 维护档案「材料面板」（Phase 64 建立 → Phase 66 收敛 → **Phase 72 材料化**）。
 *
 * 只被档案详情抽屉的「材料清单」页签复用（经 `ArchiveContentTab`，维护档案的**默认页签**）。
 * Phase 73 补丁 2（2026-10-07）起，教师端列表的「材料 / 提交记录」**不再弹独立对话框**，
 * 直接开这个抽屉并落到本页签 —— 原弹窗外壳 `ArchiveEntryPanel.vue` 已下线，
 * 材料列表逻辑全站只有这一份。
 *
 * ```text
 * 教学活动（一个逻辑档案）
 *   └─ 材料列表    材料名(可点击改名) · 协作人状态 · 编号 · 提交人 · 提交时间
 *                 内容版本 · 截止 · 操作   [+ 新增材料]
 *                 操作列 = 修改 · 预览 · 下载 · 删除（四个）
 *                 ⚠️ Phase 197：「文件版本」列与弹窗**已下线** —— 文件版本对比 /
 *                 逐版本下载 / 删除 / 转换重试统一在「历史记录」页签按材料组承载。
 * ```
 *
 * **Phase 154 第 2 批（2026-10-18）**：**附件挂载整体下线**，产品模型只剩两类材料 ——
 * 在线表格材料（只有表格字段）+ 文件材料（一份材料 = 一个文件）。
 * 因此本组件删掉了「附件」按钮、材料附件弹窗、附件预览 / 下载 / 上传 / 删除，
 * 以及 `can_manage_attachments` 的全部 UI；**文件材料的正文**改走
 * `GET /archive-entries/{id}/material-file`（预览 / 下载），在线表格材料仍走填报页。
 * 操作列由五个（修改 · 预览 · 下载 · 附件 · 删除）收敛为**四个**。
 *
 * **Phase 108（2026-10-13）**：**取消展开行** —— 原展开区四块各归其位：内容拆成
 * 「内容版本 / 截止」列与两个 tooltip，「已删除」标签移到材料名列；附件改由「材料附件」弹窗
 * 承载；归档文件改由「文件版本」弹窗承载；历史块**删除**（「历史记录」页签已覆盖，含回退）。
 * 详见 `docs/phase108-flat-material-list.md`。
 *
 * **Phase 197（2026-10-23）**：**「文件版本」列与弹窗整块下线**（本页签不再有任何
 * 文件版本入口）。材料清单只留「内容版本」；文件版本的 A/B 双栏 PDF 对比改由
 * 「历史记录」页签的材料组打开（`ArchiveVersionCompareDialog`），映射走
 * `utils/archiveVersions.ts` 的 `versionsForEntry()`（**只认 `entry_pdf_version_id` /
 * `form_instance_id`，绝不借整档 PDF**）。「逐版本下载」在对比弹窗两侧，
 * 「预览 / 下载 / 删除 / 转换重试」在历史页签的「文件版本」管理入口。
 * 详见 `docs/phase197-history-file-version-compare.md`。
 *
 * **Phase 78（2026-10-07）**：
 *
 * - 「预览」改**真内联**：复用 Phase 11 的预览票据通道
 *   （`createVersionPreviewTicket` → `/files/{id}/content?ticket=…`，后端 inline），
 *   浏览器新标签直接显示、**不落盘**；「下载」仍直连 `downloadArchiveVersion`；
 * - 「修改」入口不变（`row.can_edit`）—— 归档后**管理员**（教研 `maintenance:configure` /
 *   学院 `maintenance:override` / 超管）也能编辑：首次保存即置「修改中」
 *   （`ARCHIVE_AMEND_DRAFT`），提交走 `POST /archives/{id}/amend-submit` → 学院审核
 *   → 通过才生效（口径 (B)：**直接修改、改完的版本走审核**，见 `docs/phase78-*.md`）。
 *
 * **Phase 75（2026-10-07）**：操作列**收敛为四个**，明确覆盖 Phase 74 的九个 ——
 *
 * - **修改 = 改内容**（进 `FormFillView` 改该材料的在线表格，即 Phase 74「填报」的能力）；
 * - **改名另放**：材料名的**列可点击**（hover 出编辑图标）→ 复用改名弹窗
 *   `PATCH /archive-entries/{id}` —— 不再占操作列一格；
 * - **预览**（原「查看」）：有归档 PDF **真内联预览**（复用预览票据通道，不落盘，
 *   Phase 78 §2.2），无 PDF 只读预览当前内容；
 * - **下载** 不变（`downloadArchiveVersion`，无 PDF 置灰 + tooltip）；
 * - **删除** 不变（`DELETE /archive-entries/{id}`，能力位 `can_delete`）；
 * - **下线**（各自去向）：填报（并入「修改」）· 查看（并入「预览」）·
 *   提交（**升为整档动作** → 详情顶部主操作，见 §2.2）· 附件 / 历史（改由**页签**承载，
 *   行内入口不再重复）· 作废（本轮不做）。
 *
 * **Phase 74（2026-10-07）**：本面板**只剩材料表格**（还有表格下方一行只读提示）——
 *
 * - **删掉材料摘要区**（`.entry-meta` / `.entry-actions` / `.entry-outcome` / `.entry-links` 四块）：
 *   材料信息改用**展开行**承载（状态 / 当前版本 / 提交次数 / 当前 PDF / 附件数 / 截止）；
 *   ⚠️ **Phase 108 取消展开行** —— 改为平表列 + 两个弹窗，见上。
 * - 操作列收敛为**九个**，只按**行内能力位**显隐：
 *   `填报 · 修改 · 查看 · 下载 · 提交 · 附件 · 历史 · 作废 · 删除`；
 * - **「提交」**（原摘要区「提交」）：弹确认「提交后该维护档案进入归档流程，
 *   教师本人将无法再修改」；无内容版本时**置灰** + tooltip（后端 400 兜底不离场）；
 * - **「删除」重新上线**（Phase 73 补丁 1 曾下线）：后端能力位 `can_delete` 早已随材料条目下发
 *   （未归档 → 本人 / 管理员；已归档 → 仅教研 / 学院 / 超管），本次只是补渲染入口；
 * - 摘要区的「编辑内容 / 保存 / 下载当前 PDF / 打印 / 管理附件 / 查看历史记录」**全部下线** ——
 *   填报与保存在 `FormFillView`（Phase 73 已把「提交」移进去），附件 / 历史走行内入口；
 * - ⚠️ **`emitSummary()` 必须保留**：详情顶部主操作条依赖上抛的 `entry-change`（§8 风险 1）。
 *
 * **Phase 73 补丁 1/2（2026-10-07）**（沿革，语义仍成立）：
 *
 * - 「查看」= **看**：有归档 PDF → **内联预览**（预览票据，浏览器直接显示）；**无 PDF → 进只读内容预览**（不再置灰报错）；
 * - 「下载」= **存**：**只认归档 PDF**，无 PDF 置灰 + tooltip；下载**直连**
 *   `GET /archive-versions/{id}/download`（`downloadArchiveVersion`）——
 *   **Phase 78 §2.2 起**「看」走预览票据、「存」走直连下载，两条路分工明确；
 * - 「提交」已移进填报页（`FormFillView`）—— 填报与提交在同一页闭环，空材料提交由
 *   填报页按钮置灰兜住（tooltip「请先保存内容，再提交」）。
 *
 * **Phase 72 边界**（`docs/phase72-maintenance-material-model.md` §7.1）：
 * - **删掉年度分组**：无学年 radio / 「共 N 个年度」提示 —— 不同年 = 不同档案；
 * - **保存 ≠ 提交**：保存只落 `archive_revision(save)`（不出 PDF）；提交落 `submit` 版本
 *   + 生成一份归档 PDF，**可多次提交**；
 * - 提交弹窗材料名**可留空**（后端自动生成 `表名-工号-时间`，留空时前端只给格式预览）；
 * - 操作按钮**只认后端能力位**（`can_edit` / `can_submit` / `can_cancel` / `can_reopen`）；
 *   只读文案读 `readonly_reason`（前端不推断）。
 *
 * Phase 67/66 沿用：编辑在 `FormFillView`（本组件只是入口）。
 * **Phase 154 第 2 批**：附件挂载整体下线 —— 材料只有「在线表格材料 / 文件材料（一个文件）」两类；
 * 文件材料的正文由本行的「预览 / 下载」直接读 `material-file` / `material-preview` 端点；
 * 已有文件不再提供「重新上传」入口（Phase 161 用户裁决）。
 *
 * **Phase 156（2026-10-18）**：**预览统一为页面内弹窗** —— 三条分支（存量归档 PDF / 在线表格 /
 * 文件材料）都调 `usePdfPreview().openPdfPreview(...)`，弹窗实例只挂在 `MainLayout`；
 * 文件材料操作列只保留空材料的「上传文件」；已有文件不再提供更换入口。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowDown, Edit } from '@element-plus/icons-vue'
import {
  addArchiveEntry,
  deleteArchiveEntry,
  downloadArchiveVersion,
  downloadMaterialFile,
  ensureArchiveEntries,
  getArchiveEntry,
  listArchiveEntries,
  previewMaterialPdf,
  replaceMaterialFile,
  updateArchiveEntryInfo,
  uploadArchiveEntry,
  type ArchiveEntry,
  type ArchiveEntryDetail,
} from '@/api/archiveEntries'
import { createVersionPreviewTicket } from '@/api/files'
import { downloadFormPdfRendered, fetchFormPdfBlob } from '@/api/forms'
import { ensureArchiveForItem, listProjectMembers, type ProjectMember } from '@/api/maintenance'
import { readonlyHint } from '@/utils/formReadonlyReason'
import { attachmentUploadError } from '@/utils/attachment'
import { acceptForPolicy, getUploadPolicy } from '@/utils/uploadPolicy'
import { isAmendDraft } from '@/utils/archiveStatus'
import type { ArchiveEntrySummary } from '@/utils/archiveActions'
import { useAuthStore } from '@/stores/auth'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { notifyError, notifyWarning } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'

/** Phase 156：预览统一走全局弹窗（`MainLayout` 挂的唯一实例）。 */
const pdfPreview = usePdfPreview()

const props = withDefaults(
  defineProps<{
    archiveId: number | null
    entryId?: number | null
    /** 外部刷新信号：值变化即重载（详情抽屉的实时刷新走这里）。 */
    refreshToken?: number
    /**
     * Phase 88 §2.4：该档案**是否配置了在线表格**（后端 `ArchiveDetail.has_form`）。
     *
     * `false`（仅附件档案）→ 右上主按钮文案变「**上传文件**」，点击走**上传**流程
     * （服务端「上传即建材料」，`POST /archives/{id}/entries/upload`）；
     * `true` / `undefined`（详情未就绪、调用方未传）→ 沿用「+ 新增材料」弹窗。
     */
    hasForm?: boolean
    /**
     * Phase 92 §J：档案类型（`ArchiveDetail.archive_type`）—— **仅项目档案**在材料清单下方
     * 额外渲染「成员确认状态」（纯展示，无操作按钮）；维护档案不渲染。
     */
    archiveType?: string | null
    /**
     * Phase 105 §四.6：档案状态（`ArchiveDetail.status`）—— 已提交 / 已归档 / 已作废后
     * 不再渲染「未确认」（成员确认阶段已过）。
     */
    archiveStatus?: string | null
    /**
     * Phase 130 §A5：档案 `review_kind`（`ArchiveDetail.review_kind`）—— 处于
     * `ARCHIVE_AMEND_DRAFT`（归档后「修改中」）时，材料清单顶部提示
     * 「本档案有未提交的修改」（提醒本轮新增材料**可自由删除**、放弃修改即撤）。
     * 由抽屉 `detail.review_kind` 逐层透传（与 `archiveStatus` 同一通道，不新增请求）。
     */
    reviewKind?: string | null
    /**
     * ⚠️ **Phase 197**：材料清单的「文件版本」列与弹窗**已下线** —— 原 `versions` prop
     * 随之移除；文件版本对比 / 逐版本下载改由「历史记录」页签按材料组打开
     * （`ArchiveVersionCompareDialog`，映射走 `utils/archiveVersions.ts`）。
     */
    /** Phase 105 §三：归档后「申请修改」入口显隐（原在归档文件页签）。 */
    canRequestAmend?: boolean
    /** Phase 105 §三：档案负责人（代传时材料归属他；`responsible_name` 用于提示文案）。 */
    responsibleUserId?: number | null
    responsibleName?: string | null
    /**
     * Phase 106 §六.4 / **Phase 108**：管理端口径（抽屉 `isManagement`）—— 材料行内「历史」块
     * 已在 Phase 108 删除，本 prop 保留供调用方沿用（历史口径统一在「历史记录」页签：
     * 管理端不显示 `save`，教师显示自己的 save）。
     */
    management?: boolean
    /**
     * Phase 107：**整档提交时未填写的材料 id**（`ArchiveDetail.submit_maintenance_missing_entry_ids`）——
     * 非空时，材料行的「未填写」标记**只**打给命中的那几条（否则回落本地规则）。
     */
    missingEntryIds?: number[]
  }>(),
  // ⚠️ **必须显式给 `undefined` 默认值**：Vue 对 `Boolean` 类型 prop 的「缺省即 `false`」
  // 规则会把**未传**当成 `false`（= 仅附件档案）→ 未传该能力的调用方会莫名看到「上传文件」。
  // 显式默认值把「未传（undefined）」与「明确 false」区分开（Phase 88 §2.4）。
  {
    hasForm: undefined,
    archiveType: null,
    archiveStatus: null,
    reviewKind: null,
    canRequestAmend: false,
    responsibleUserId: null,
    responsibleName: null,
    management: false,
    missingEntryIds: () => [],
  },
)

const emit = defineEmits<{
  /** 当前材料摘要（含 `can_*`）——详情顶部操作条据此算主操作；无材料时为 null。 */
  'entry-change': [summary: ArchiveEntrySummary | null]
  /**
   * 进在线表格编辑内容：只把 `form_instance_id` 抛出去，**不做路由跳转** ——
   * 跳转由外层负责（详情抽屉 / 管理端弹窗共用 `utils/archiveNavigation.ts`）。
   */
  'edit-content': [formInstanceId: number]
  /**
   * Phase 73 补丁：「查看」在**无归档 PDF** 时的只读内容预览 —— 同样只把
   * `form_instance_id` 抛出去（外层以只读态打开填报页），路由跳转仍由外层负责。
   */
  'view-content': [formInstanceId: number]
  /**
   * Phase 92 §7：新增材料 / 上传文件**成功后**上抛（沿用附件 / 历史页签的刷新信号），
   * 经 `ArchiveContentTab` 透传到详情抽屉 `onChildChanged` —— 抽屉刷新详情
   * （新增材料可能让 `has_form` 翻转，主按钮文案要跟着变）。
   */
  changed: []
  /** Phase 105 §三：头部「申请修改」→ 抽屉开修改申请弹窗（弹窗归抽屉所有，不复制）。 */
  'request-amend': []
}>()

const loading = ref(false)
const entries = ref<ArchiveEntry[]>([])
const activeEntryId = ref<number | null>(null)
/** 当前选中材料的详情（顶部主操作条与只读提示要用；**列表行自有数据更全**）。 */
const detail = ref<ArchiveEntryDetail | null>(null)

/**
 * Phase 92 §J：**项目档案**的成员确认状态（**纯展示**）—— 数据源复用 `listProjectMembers`
 * （**不新增接口**）；仅 `archiveType === 'PROJECT'` 拉取与渲染，维护档案恒空。
 */
const projectMembers = ref<ProjectMember[]>([])
const isProjectArchive = computed(() => props.archiveType === 'PROJECT')

const addVisible = ref(false)
const addForm = ref({ title: '' })
/** Phase 88：仅附件档案「上传文件」的上传中状态。 */
const uploadingMaterial = ref(false)

/** 修改信息弹窗（Phase 73 §3.2）：只改材料名，不生成 revision。 */
const renameVisible = ref(false)
const renameForm = ref({ title: '' })
const renameTargetId = ref<number | null>(null)
const renaming = ref(false)

/**
 * Phase 65/72：能力**全部来自后端** `can_*` 字段，前端不判角色 / 权限码。
 * Phase 74：摘要区删掉后，行内按钮一律读**行**（`row.can_*`）；这里只留「当前选中材料」
 * 仍需用到的两个 —— `can_edit` / `readonly_reason`（渲染表格下方那行只读提示）。
 */
const canEdit = computed(() => Boolean(detail.value?.can_edit))
/** 档案级能力（来自 `ensure`）：Phase 74 §3.2 起**负责人本人**也能新增材料。 */
const canAddEntry = ref(false)
/**
 * Phase 130 §B1（甲）：隐藏的文件输入（`el-upload`）—— 由 `+ 新增材料 ▾` 下拉的
 * 「上传文件建材料」项**程序化触发**；上传逻辑仍复用既有的 `onUploadMaterial`，不新写上传链。
 */
const materialUploadRef = ref<{ $el?: HTMLElement } | null>(null)
/** Phase 88 §2.4：仅附件档案（`has_form === false`）—— 「上传文件」是它的唯一建材料入口。 */
const attachmentOnly = computed(() => props.hasForm === false)

/**
 * Phase 105 §三：**代负责人上传**（原「归档文件」页签能力，随页签退役搬来）。
 *
 * 管理员（`maintenance:configure|override`）在**别人的**档案上点「上传文件」时，
 * 材料归该档案负责人、操作痕迹留自己；后端只接受管理员代传，非管理员传他人 403。
 */
const authStore = useAuthStore()
const canDelegateUpload = computed(
  () =>
    authStore.hasPermission('maintenance:configure') ||
    authStore.hasPermission('maintenance:override'),
)
const uploadOwnerUserId = computed(() => {
  const ownerId = props.responsibleUserId ?? null
  if (!canDelegateUpload.value || ownerId === null) return null
  if (ownerId === authStore.profile.id) return null
  return ownerId
})
const uploadOwnerName = computed(() =>
  uploadOwnerUserId.value === null ? null : (props.responsibleName ?? null),
)
/**
 * Phase 100 §6：材料列表**按提交人分组** —— 负责人第一组、协作人按姓名排序、
 * 同提交人材料连续、组内按材料 id 升序。
 *
 * 维护档案没有 `archive_member`（`projectMembers` 为空）→ 原样返回后端顺序
 * （学年 / 学期 / id），不引入前端排序抖动。
 */
const displayEntries = computed<ArchiveEntry[]>(() => {
  const list = entries.value
  if (!isProjectArchive.value || !list.length) return list
  const ownerId = projectMembers.value.find((m) => m.role === 'OWNER')?.user_id ?? null
  const nameOf = (uid: number) =>
    projectMembers.value.find((m) => m.user_id === uid)?.name ?? `#${uid}`
  const rank = (uid: number) => (ownerId !== null && uid === ownerId ? 0 : 1)
  return [...list].sort((a, b) => {
    const ra = rank(a.user_id)
    const rb = rank(b.user_id)
    if (ra !== rb) return ra - rb
    if (a.user_id !== b.user_id) {
      // 同组（负责人 / 协作人）内按姓名排；同一提交人的材料因此天然连续
      return nameOf(a.user_id).localeCompare(nameOf(b.user_id), 'zh-Hans-CN')
    }
    return a.entry_id - b.entry_id
  })
})

/**
 * 空表提示语（Phase 88 §2.4 的口径 → **Phase 130 §B1** 起两种档案形态**统一** ——
 * 入口已合并为 `+ 新增材料 ▾` 下拉，不再分「上传文件 / + 新增材料」两个按钮）。
 */
const emptyDescription = computed(() => {
  if (!canAddEntry.value) return '尚无材料（由系统按任务自动生成）'
  return '尚无材料，点「+ 新增材料」开始'
})

/* ---------------------------------------------------------------------------
 * Phase 105 §三：归档文件页签退役 —— 文件 / PDF 版本按材料在**同一行**展示
 * ------------------------------------------------------------------------- */

/** 档案是否已**归档 / 已作废**（§四.6：此后不再显示「未确认」）。 */
const archiveFinalized = computed(() =>
  ['archived', 'void'].includes(String(props.archiveStatus ?? '')),
)

/**
 * Phase 130 §A5：档案是否处于「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）——
 * 材料清单顶部据此显示「本档案有未提交的修改」提示条。判据 = 后端下发的 `review_kind`，
 * 前端不另判角色 / 状态（与列表 / 抽屉 / 概览同一来源）。
 */
const amendPending = computed(() => isAmendDraft(props.reviewKind))

/**
 * 协作人状态标签是否展示。
 *
 * Phase 105 §四.5：**负责人不显示「未确认」**（`member_role === 'OWNER'` —— 负责人不需要
 * 对自己确认）；§四.6：**档案已归档 / 已作废后**不再显示「未确认」（确认阶段已过）。
 * 「已确认」在任何情况下都照常显示。
 */
function showMemberTag(row: ArchiveEntry): boolean {
  if (!row.member_status) return false
  if (row.member_status === 'ready') return true
  if (row.member_role === 'OWNER') return false
  if (archiveFinalized.value) return false
  return true
}

/* ---------------------------------------------------------------------------
 * Phase 154 第 2 批：**附件挂载已下线**
 *
 * 原「材料附件」弹窗（列表 / 上传 / 删除）、附件预览、附件打包下载全部删除；
 * `can_manage_attachments` 也不再有任何 UI 消费点。
 * 文件材料的正文只有**一个文件**，读取走 `GET /archive-entries/{id}/material-file`
 * （`previewMaterialFile` / `downloadMaterialFile`）；在线表格材料仍进填报页看内容。
 * `archive_form_attachment` 表**保留** —— 它是文件材料的单文件存储 + 历史快照来源。
 * ------------------------------------------------------------------------- */

/* ------------------- 材料链上传策略（「上传文件建材料」仍需要） ------------------- */

/** 材料链上传策略（后端下发）；取不到 = null → accept 不设、预检不判扩展名（从宽）。 */
const materialPolicy = ref<Awaited<ReturnType<typeof getUploadPolicy>>>(null)
/** `accept` 软提示：有下发清单才设；否则 undefined（不过滤）。 */
const materialAcceptHint = computed(() => acceptForPolicy(materialPolicy.value))

/** 预取材料链上传策略（挂载即取一次；失败从宽）。 */
function prefetchMaterialPolicy(): void {
  void getUploadPolicy('material').then((p) => {
    materialPolicy.value = p
  })
}

/* --------------------- 历史（Phase 108：行内块删除，「历史记录」页签承载） --------------------- */

/** 当前材料只读提示（后端 `readonly_reason` 下发，前端只渲染）。 */
const readonlyHintText = computed(() => readonlyHint(detail.value?.readonly_reason ?? null))

watch(
  [() => props.archiveId, () => props.refreshToken, () => props.archiveType],
  ([archiveId]) => {
    if (archiveId) {
      void loadEntries()
      void loadProjectMembers()
    }
  },
  // 详情页内嵌时 archiveId 在详情加载后才就绪 → 首次赋值也要加载
  { immediate: true },
)

// 材料链上传策略：挂载即预取一次（与 archiveId 无关；失败从宽）。
prefetchMaterialPolicy()

/** 上抛当前材料摘要（供顶部操作条算主操作）。 */
function emitSummary(): void {
  const current = detail.value
  if (!current) {
    emit('entry-change', null)
    return
  }
  emit('entry-change', {
    entry_id: current.entry_id,
    year: current.year,
    term: current.term,
    title: current.title,
    form_instance_id: current.form_instance_id,
    status: current.status,
    can_edit: current.can_edit,
    can_submit: current.can_submit,
    can_finalize: current.can_finalize,
    can_cancel: current.can_cancel,
    can_reopen: current.can_reopen,
    can_restore: current.can_restore,
  })
}

/**
 * Phase 92 §J：拉项目成员确认状态（**仅项目档案**）。失败按空处理，不阻断材料列表。
 */
async function loadProjectMembers(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId || props.archiveType !== 'PROJECT') {
    projectMembers.value = []
    return
  }
  try {
    projectMembers.value = await listProjectMembers(archiveId)
  } catch {
    projectMembers.value = []
  }
}

async function loadEntries(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) return
  loading.value = true
  try {
    // Phase 65：本区自己负责**幂等补建**（打开详情即出现材料），同时取回档案级能力；
    // `ensure` 失败（例如没有编辑权）时**静默**退化为只读列表 —— 绝不让详情页打不开。
    const ensured = await ensureArchiveEntries(archiveId).catch(() => null)
    canAddEntry.value = Boolean(ensured?.capabilities?.can_add_entry)
    entries.value = ensured ? ensured.entries : await listArchiveEntries(archiveId)
    // Phase 105：协作人对别人的材料只有元数据（`can_preview=false`）——
    // 自动选中 / 行点击绝不能请求它的详情，否则会稳定触发 403。
    const selectable = entries.value.filter((entry) => entry.can_preview !== false)
    const target =
      (props.entryId && selectable.some((e) => e.entry_id === props.entryId)
        ? props.entryId
        : null) ??
      selectable.find((e) => e.status === 'draft')?.entry_id ??
      selectable[selectable.length - 1]?.entry_id ??
      null
    if (target) await selectEntry(target)
    else {
      activeEntryId.value = null
      detail.value = null
      emitSummary()
    }
  } catch (err) {
    entries.value = []
    emitSummary()
    notifyError(err instanceof Error ? err.message : '加载材料失败')
  } finally {
    loading.value = false
  }
}

async function selectEntry(entryId: number): Promise<void> {
  activeEntryId.value = entryId
  loading.value = true
  try {
    // Phase 74：附件数改由**列表行** `attachment_count` 承载（展开行显示），
    // 本处不再多打一次附件清单请求（原摘要区的「附件 N」已下线）。
    detail.value = await getArchiveEntry(entryId)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载材料详情失败')
  } finally {
    loading.value = false
    emitSummary()
  }
}

/** 材料行点击选中（表格 `highlight-current-row`）。 */
function onRowClick(row: ArchiveEntry): void {
  // Phase 105：协作人点别人材料时不发详情请求，避免「无权限访问该资源」。
  if (row.can_preview === false) return
  if (row.entry_id !== activeEntryId.value) void selectEntry(row.entry_id)
}

/**
 * 材料显示名：后端 `title` 优先，其次正式编号（`entry_no`），最后才回落 `材料 #id`。
 *
 * Phase 170：草稿阶段 `title` 为空时以前直接显示 `材料 #1154`（数据库自增主键），
 * 编号一直变大、观感差；补一层 `entry_no`（如 `1234567890-20261019-2009`），
 * 只有标题与编号**都**为空才回落 id。与 `downloadFileName()` 同一优先级口径。
 */
function materialName(entry: ArchiveEntry): string {
  return entry.title?.trim() || entry.entry_no?.trim() || `材料 #${entry.entry_id}`
}

/**
 * Phase 91 §2.4.2：协作人状态标签（**全枚举**映射，不新增枚举值）；
 * 无成员（维护档案）时模板侧直接显示「—」，不走这里。
 */
function memberStatusText(status: string): string {
  switch (status) {
    case 'ready':
      return '已确认'
    case 'pending':
      return '未确认'
    case 'draft':
      return '填写中'
    case 'returned':
      return '已退回'
    default:
      return status
  }
}

/** Phase 91 §2.4.2：协作人状态标签颜色（与上面文案一一对应）。 */
function memberStatusTagType(status: string): 'success' | 'info' | 'warning' | 'danger' {
  switch (status) {
    case 'ready':
      return 'success'
    case 'returned':
      return 'danger'
    case 'draft':
      return 'warning'
    default:
      return 'info'
  }
}

/**
 * Phase 103 → **Phase 105 §四.2/§四.3 收口**：材料状态**只显示异常态**。
 *
 * 维护档案的材料状态是**内部口径**（`draft / finalized / cancelled`），常态（草稿 / 已确认）
 * 对用户没有信息量 —— 上一轮曾派生「未提交 / 已提交」，但用户明确要求**不再展示**这两档，
 * 只保留异常态「已删除」。数据库字段 `maintenance_item.status` **保留**，后端内部继续使用。
 *
 * 返回 `null` = 不渲染状态标签（常态）。
 */
function entryAbnormalStatus(entry: ArchiveEntry): 'cancelled' | null {
  return entry.status === 'cancelled' ? 'cancelled' : null
}

/**
 * Phase 107 §三/§四：材料行的「**未填写**」标记。
 *
 * 规则（数据源就是行数据，**不新增请求**）：
 *
 * - **表格材料**（`form_id` 非空）且**从未保存过内容**（`revision_count === 0`）→ 标记；
 * - 附件型材料（`form_id` 为空）**不标**（它的「是否有内容」看附件，不看版本）；
 * - 若详情下发了非空 `missing_entry_ids`（= 后端 `maintenance_submit_precheck` 的
 *   `missing_revision_ids`），**只**标命中的那几条 —— 保证与「整档提交」的阻塞判据同源；
 * - 常态显示（含 `archived` / `void` 档案）：回溯旧档案时也要能看出哪条从未填过。
 */
function isEntryUnfilled(entry: ArchiveEntry): boolean {
  if (entry.form_id == null) return false
  if ((entry.revision_count ?? 0) > 0) return false
  const missing = props.missingEntryIds ?? []
  if (missing.length) return missing.includes(entry.entry_id)
  return true
}

/* Phase 75 §2.2：「提交」已**升为整档动作**（详情顶部主操作 → 
   `POST /archives/{id}/submit-maintenance`），行内不再单独提交单条材料。 */

/* Phase 75 §2.3：行内「作废 / 撤销取消」本轮下线（材料状态仍由后端维护，
   如需作废走管理员入口）。 */

/**
 * 行内「删除」是否渲染（Phase 97 §4.1：**只读后端能力位**，前端不拼角色 / 权限码）。
 *
 * - `direct` / `review` → 渲染；
 * - `deny` → **不渲染**；
 * - 未下发（旧响应）→ 回落旧布尔位 `can_delete`（两者等值，见方案 §3.1）。
 */
/**
 * Phase 129：**行级**「正在生成」标记 —— 归档件按当前内容即时渲染（首次约 5s），
 * 用于按钮 loading 与**防连点**（同一行进行中时忽略重复点击）。
 */
const pdfBusyEntryId = ref<number | null>(null)

/**
 * Phase 100 §3：**行级**预览 / 下载能力位（后端 `_entry_reads` 下发，前端只读）。
 *
 * 未下发（旧响应 / 维护档案）→ 按 `true` 兜底，保持既有行为。
 */
function canPreviewRow(row: ArchiveEntry): boolean {
  return row.can_preview !== false
}

/** Phase 100 §3：行级下载能力位（协作人看其他成员材料时为 false）。 */
function canDownloadRow(row: ArchiveEntry): boolean {
  return row.can_download !== false
}

function canDeleteRow(row: ArchiveEntry): boolean {
  if (row.delete_mode === 'direct' || row.delete_mode === 'draft_direct' || row.delete_mode === 'review') return true
  if (row.delete_mode === 'deny') return false
  return Boolean(row.can_delete)
}

/**
 * 删除材料（Phase 97 §3.3/§3.4 / §4.1：`direct` **直接真删**、`review` **登记待删**）
 * —— 按钮显隐与确认文案都读**行内** `row.delete_mode`，前端不判角色。
 *
 * Phase 102 §3（**2026-10-17 已反转，见下**）：review 模式按钮 = **「提交删除申请」** ——
 * 当时后端登记待删后会**立即提交**档案级 `ARCHIVE_AMEND`，成功提示「删除申请已提交，等待审核」。
 *
 * 2026-10-17 反转（DR-013）：review 模式**只登记待删**，不再自动送审。档案保持
 * 「修改中」，本轮所有改动（含本条待删）由详情页右上角「提交修改并审核」一次性送审；
 * 免审档同样要再点一次提交才会真删。提示按 `submitted` / `pending` / `cancelled` 三分支。
 *
 * ⚠️ 摘要区已删，所以删除**只能基于行数据**，不要依赖「当前选中材料」。
 */
async function onDeleteRow(row: ArchiveEntry): Promise<void> {
  const reviewMode = (row.delete_mode ?? (row.can_delete ? 'direct' : 'deny')) === 'review'
  try {
    await ElMessageBox.confirm(
      reviewMode
        ? '确认删除该材料？删除后将显示为「已删除」，档案保持「修改中」；点右上角「提交修改并审核」后才会送审，审核通过才真正删除。'
        : '确认删除该材料？删除后**不可恢复**（内容版本、附件、归档 PDF 与表格实例一并删除）。',
      '删除材料',
      {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  try {
    const result = await deleteArchiveEntry(row.entry_id)
    if (result.submitted) {
      // 兼容旧后端（Phase 102 §3.2）：登记即送审
      ElMessage.success('删除已提交，等待审核')
    } else if (result.pending) {
      // 2026-10-17 新口径（DR-013）：只登记待删，送审由「提交修改并审核」统一触发
      ElMessage.success('已标记删除，点右上角「提交修改并审核」后才会送审')
    } else if (result.cancelled) {
      ElMessage.success('已标记删除，审核通过后才会真正删除')
    } else {
      ElMessage.success(
        `已删除材料（含 ${result.deleted_revisions} 个内容版本、${result.deleted_attachments} 个附件）`,
      )
    }
    // v3 §1.1（B 档：告知，不二次确认）：接棒真发生 → 明确告知转给了哪份材料
    if (result.transferred_to) {
      ElMessage.info(
        `关联维护配置已转至「${result.transferred_to.title || '另一份材料'}」`,
      )
    }
    const archiveId = props.archiveId
    if (archiveId) entries.value = await listArchiveEntries(archiveId)
    // 若删掉的正是当前选中材料 → 重新落到第一条（没有材料则清空选中）
    const next = entries.value[0]?.entry_id ?? null
    if (activeEntryId.value === row.entry_id || !entries.value.some(
      (e) => e.entry_id === activeEntryId.value,
    )) {
      if (next) await selectEntry(next)
      else {
        activeEntryId.value = null
        detail.value = null
        emitSummary()
      }
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

async function refreshCurrent(): Promise<void> {
  const archiveId = props.archiveId
  if (archiveId) entries.value = await listArchiveEntries(archiveId)
  if (activeEntryId.value) await selectEntry(activeEntryId.value)
}

function openAdd(): void {
  addForm.value = { title: '' }
  addVisible.value = true
}

/**
 * Phase 130 §B1（甲）：`+ 新增材料 ▾` 下拉的**分发器**。
 *
 * - `form`  → 有表档案的「新建空白材料（绑表）」（`openAdd()`，走既有的新建弹窗）；
 * - `upload`→ 两种档案共有的「上传文件建材料」（复用 `onUploadMaterial()`，**程序化触发**
 *   隐藏的原生 file input —— 见 `clickMaterialUploadInput()`）。
 *
 * ⚠️ 无表档案只渲染 `upload` 项（模板 `v-if="!attachmentOnly"`），因此 `form` 分支
 * 只会在有表档案触发，与后端 `add_archive_entry` 对无表档案 400 的口径一致。
 */
function onAddMaterialCommand(command: string): void {
  if (command === 'form') {
    openAdd()
    return
  }
  if (command === 'upload') clickMaterialUploadInput()
}

/**
 * 程序化点开 `materialUploadRef`（`el-upload`）里的**原生文件输入** —— `el-upload`
 * 默认由包裹内容触发，这里包了个空的 `.upload-hidden-trigger`，点击它等同点 `input`。
 * 找不到 DOM 时静默返回（不抛异常，避免下拉在极端情况下炸掉整页）。
 */
function clickMaterialUploadInput(): void {
  const input = materialUploadRef.value?.$el?.querySelector<HTMLInputElement>(
    'input[type="file"]',
  )
  input?.click()
}

/** Phase 154 §3：正在替换正文文件的行（防连点 + 按钮 loading）。 */
const replacingEntryId = ref<number | null>(null)

/**
 * 是否为**文件材料**（`form_id IS NULL`）：只有它有「替换 / 上传文件」入口。
 *
 * 在线表格材料的内容在填报页，**不显示任何文件入口**（Phase 154 §3.2）。
 */
function isFileMaterial(row: ArchiveEntry): boolean {
  // 正常文件材料两者都为空。历史手工建档曾出现 form_id 为空但 form_instance_id 有值，
  // 它本质上仍是在线表格材料，不能再显示「上传文件」。
  return row.form_id === null && row.form_instance_id === null
}

/** 程序化打开隐藏的原生 file input（替换正文文件用）。 */
function triggerReplaceFile(row: ArchiveEntry): void {
  const input = document.createElement('input')
  input.type = 'file'
  input.onchange = () => {
    const file = input.files?.[0]
    if (file) void onReplaceFile(row, file)
  }
  input.click()
}


/**
 * **替换文件材料的正文文件**（Phase 154 §3）。
 *
 * 原地换文件：不新建材料、不改 `entry_id`；旧文件由后端软删。
 * 材料还没有文件时同一入口也成立（按钮文案渲染为「上传文件」）。
 */
async function onReplaceFile(row: ArchiveEntry, file: File): Promise<void> {
  const precheck = attachmentUploadError(
    file.name,
    file.size,
    materialPolicy.value?.allowed_extensions,
  )
  if (precheck) {
    ElMessage.warning(precheck)
    return
  }
  replacingEntryId.value = row.entry_id
  try {
    const result = await replaceMaterialFile(row.entry_id, file)
    ElMessage.success(
      result.revision_no ? `已替换文件（生成 v${result.revision_no}）` : '已替换文件',
    )
    await refreshCurrent()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '替换文件失败')
  } finally {
    replacingEntryId.value = null
  }
}

/**
 * Phase 88 §2.1/§2.4：**上传文件即建材料**（无表档案，原「归档文件」页签的能力）。
 *
 * 服务端一次完成「建材料 + 挂附件」；**Phase 105 §五.4** 起：若同档案同归属人已有
 * **空材料**则**复用它**（消灭「空材料 + 新上传材料」双行），第二条起才新建。
 * 上传后刷新列表并选中该材料。
 *
 * **Phase 105 §三**：代负责人上传（管理员）随之从归档文件页签搬到这里 ——
 * 透传 `owner_user_id`（= 档案负责人），归属仍记负责人，操作痕迹留上传人。
 */
async function onUploadMaterial(payload: { raw?: File }): Promise<void> {
  const archiveId = props.archiveId
  const file = payload?.raw
  if (!archiveId || !file) return
  // 前端预检：空文件与 20MB（稳定常量）恒判；扩展名只在下发清单拿到时判（单一真源）。
  // `POST /archives/{id}/entries/upload` 同属材料附件链。
  const precheck = attachmentUploadError(
    file.name,
    file.size,
    materialPolicy.value?.allowed_extensions,
  )
  if (precheck) {
    ElMessage.warning(precheck)
    return
  }
  uploadingMaterial.value = true
  try {
    const created = await uploadArchiveEntry(archiveId, file, null, uploadOwnerUserId.value)
    ElMessage.success(
      uploadOwnerName.value ? `已上传，记为「${uploadOwnerName.value}」的材料` : '已上传，生成一条材料',
    )
    entries.value = await listArchiveEntries(archiveId)
    await selectEntry(created.entry_id)
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '上传失败')
  } finally {
    uploadingMaterial.value = false
  }
}

async function submitAdd(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) return
  try {
    const created = await addArchiveEntry(archiveId, {
      title: addForm.value.title.trim() || null,
    })
    ElMessage.success('已新增材料')
    addVisible.value = false
    entries.value = await listArchiveEntries(archiveId)
    await selectEntry(created.entry_id)
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '新增材料失败')
  }
}

/* Phase 75 §2.2：`defineExpose({ openAdd })` 已撤销 —— 顶部主操作改为「提交」
   （整档提交），不再复用本面板的新增弹窗；「+ 新增材料」仍是面板内直接调用。 */

/* ----------- Phase 74：行内九操作（全部按**行内能力位**显隐） ----------- */

/**
 * 修改：打开改名弹窗（只改材料名）。
 *
 * Phase 81：入口读 **`can_rename`**（不是 `can_edit`）—— 归档后改名属「编辑类写入」，
 * 必须先进「修改中」；而 `can_edit` 在归档态对管理员仍为 `true`（那是给**填报页进修改
 * 流程**用的），由它派生改名入口会变成「名字能点但 403」。
 */
function openRename(row: ArchiveEntry): void {
  renameTargetId.value = row.entry_id
  renameForm.value = { title: materialName(row) }
  renameVisible.value = true
}

/**
 * Phase 75 §2.3：**点材料名改名**（hover 出编辑图标）。
 *
 * 改名只改 `title`，不生成 revision、不出 PDF —— 复用 Phase 73 的改名弹窗；
 * Phase 81：无 `can_rename` 能力的行不响应（只展示名字）。
 */
function onMaterialNameClick(row: ArchiveEntry): void {
  if (!row.can_rename) return
  openRename(row)
}

async function confirmRename(): Promise<void> {
  const entryId = renameTargetId.value
  const title = renameForm.value.title.trim()
  if (!entryId || !title) return
  renaming.value = true
  try {
    await updateArchiveEntryInfo(entryId, { title })
    ElMessage.success('已修改材料名')
    renameVisible.value = false
    await refreshCurrent()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '修改材料名失败')
  } finally {
    renaming.value = false
  }
}

/**
 * **修改**（Phase 75 §2.3，原「填报」）：按**行**进入填报页改**内容**
 * （只编辑本材料自己那份实例）。
 *
 * 改名不在这里 —— 改名走**材料名列点击**（`openRename`）。
 */
async function onEditContentRow(row: ArchiveEntry): Promise<void> {
  if (row.entry_id !== activeEntryId.value) {
    void selectEntry(row.entry_id)
  }
  let instanceId = row.form_instance_id
  if (!instanceId) {
    if (!row.form_id) {
      ElMessage.warning('该材料未绑定表格，无法编辑内容')
      return
    }
    try {
      const ensured = await ensureArchiveForItem(row.entry_id)
      instanceId = ensured.form_instance_id
      if (!instanceId) {
        ElMessage.warning('该材料尚未生成表格实例，请刷新后重试')
        return
      }
      row.form_instance_id = Number(instanceId)
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '生成表格实例失败')
      return
    }
  }
  emit('edit-content', Number(instanceId))
}

/**
 * 查看（Phase 73 补丁 → **Phase 78 §2.2**）：**有归档 PDF → 内联预览；无 PDF → 只读预览当前内容**。
 *
 * 不再「无 PDF 就置灰报错」—— 保存过内容的材料即使没提交过，也该看得见自己填了什么；
 * 完全没内容的材料才提示。与「填报」的区别：这条路不带 `can_edit` 判断，纯只读
 * （写权限由后端按数据范围把关，前端不做第二套推断）。
 *
 * ⚠️ 与「下载」的分工（Phase 78 修正，此前注释与实现自相矛盾）：
 * **预览走票据**（`createVersionPreviewTicket` → `/files/{id}/content`，inline，不落盘），
 * **下载直连** `GET /archive-versions/{id}/download`（落盘）。
 *
 * Phase 156：三条分支都改由 `previewRow` 调全局 `openPdfPreview`，**不再开新标签**；
 * 这里的行级 loading 只防「同一行连点重复发起渲染」（首次转换很贵），
 * 真正的取数状态由弹窗自己的 `loading` 表达。
 */
async function onPreview(row: ArchiveEntry): Promise<void> {
  if (pdfBusyEntryId.value === row.entry_id) return
  pdfBusyEntryId.value = row.entry_id
  try {
    await previewRow(row)
  } finally {
    pdfBusyEntryId.value = null
  }
}

/**
 * 行的「预览」—— **按后端下发的 `preview_kind` 分流**（Phase 192），三条目标走同一个弹窗：
 *
 * ```text
 * entry_pdf       → 材料自己的归档 PDF（entry_pdf_version_id）→ 预览票据 → 弹窗内 PdfViewer
 * form_instance   → 在线表格按当前内容渲染（form_instance_id）→ Blob → 弹窗
 * material_file   → 文件材料唯一正文（entry_id）→ 后端转 PDF → 弹窗
 * none            → **不发起任何预览请求**，notifyWarning(preview_blocked_reason)
 * ```
 *
 * Phase 192 串档修复：**不再读 `row.pdf_version_id` 选预览目标** —— 它对项目档
 * 负责人行会回落整档 PDF（`archive.current_version_id`），新建材料一预览就看到
 * 其它材料内容（bug 285 根因）。该字段现仅供「下载」兼容；整档 PDF 的预览入口
 * 在档案层，不在材料行。
 *
 * ⚠️ 部署窗口兼容（后端先、前端后）：后端未升级时行上没有 `preview_kind`，
 * 走 `previewRowLegacy` 旧三分支回落，行为与升级前一致；后端升级后该分支永不命中。
 */
async function previewRow(row: ArchiveEntry): Promise<void> {
  if (row.preview_kind === 'entry_pdf' && row.entry_pdf_version_id != null) {
    const versionId = row.entry_pdf_version_id
    try {
      // Phase 78 §2.2：**真内联预览** —— 预览票据通道（票据 → `/files/{id}/content`，
      // 后端 inline 输出，不落盘）。Phase 192：目标改读 `entry_pdf_version_id`（材料自己的 PDF）。
      const ticket = await createVersionPreviewTicket(versionId)
      if (ticket.pending || !ticket.content_url) {
        ElMessage.warning(ticket.message ?? '该版本尚未转换完成，请稍后重试')
        return
      }
      await pdfPreview.openPdfPreview({
        title: downloadFileName(row),
        load: async () => ticket.content_url as string,
        download: () => downloadArchiveVersion(versionId, `${downloadFileName(row)}.pdf`),
      })
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '打开归档 PDF 失败')
    }
    return
  }
  if (row.preview_kind === 'form_instance' && row.form_instance_id != null) {
    // Phase 129：有表材料按当前内容即时渲染（DR-008）。
    const instanceId = Number(row.form_instance_id)
    await pdfPreview.openPdfPreview({
      title: downloadFileName(row),
      load: () => fetchFormPdfBlob(instanceId),
      download: () => downloadFormPdfRendered(instanceId, `${downloadFileName(row)}.pdf`),
    })
    return
  }
  if (row.preview_kind === 'material_file' && row.attachment_count > 0) {
    await pdfPreview.openPdfPreview({
      title: downloadFileName(row),
      load: () => previewMaterialPdf(row.entry_id),
      download: () => downloadMaterialFile(row.entry_id, downloadFileName(row)),
      downloadLabel: '下载原件',
    })
    return
  }
  if (row.preview_kind === 'none') {
    // 原因由后端下发（「该材料尚未填写内容」/「该材料还没有上传文件」），前端不第二套推断。
    notifyWarning(row.preview_blocked_reason ?? '该材料还没有可预览的内容')
    return
  }
  // preview_kind 缺失 = 后端还在旧版（部署窗口）→ 旧三分支回落。
  await previewRowLegacy(row)
}

/**
 * Phase 192 前的旧预览判定（自身 `pdf_version_id` → 实例 → 文件材料），
 * 仅作**部署窗口**回落（后端先上线后此路不再命中）；新代码不得调用。
 */
async function previewRowLegacy(row: ArchiveEntry): Promise<void> {
  if (row.pdf_version_id) {
    try {
      const ticket = await createVersionPreviewTicket(row.pdf_version_id)
      if (ticket.pending || !ticket.content_url) {
        ElMessage.warning(ticket.message ?? '该版本尚未转换完成，请稍后重试')
        return
      }
      const versionId = row.pdf_version_id
      await pdfPreview.openPdfPreview({
        title: downloadFileName(row),
        load: async () => ticket.content_url as string,
        download: () => downloadArchiveVersion(versionId, `${downloadFileName(row)}.pdf`),
      })
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '打开归档 PDF 失败')
    }
    return
  }
  const instanceId = row.form_instance_id
  if (!instanceId) {
    if (row.attachment_count > 0) {
      await pdfPreview.openPdfPreview({
        title: downloadFileName(row),
        load: () => previewMaterialPdf(row.entry_id),
        download: () => downloadMaterialFile(row.entry_id, downloadFileName(row)),
        downloadLabel: '下载原件',
      })
      return
    }
    const reason = row.form_id ? '该材料还没填写内容' : '该材料还没有上传文件'
    const nextStep = row.form_id
      ? row.can_edit
        ? '点「修改」填写并保存后即可预览'
        : '待材料归属人填写保存后即可预览'
      : '点「+ 新增材料 → 上传文件建材料」上传后即可预览'
    notifyWarning(`${reason}。${nextStep}。`)
    return
  }
  await pdfPreview.openPdfPreview({
    title: downloadFileName(row),
    load: () => fetchFormPdfBlob(Number(instanceId)),
    download: () => downloadFormPdfRendered(Number(instanceId), `${downloadFileName(row)}.pdf`),
  })
}

/** 下载文件名：材料名优先，其次正式编号（`entry_no`），最后才回落 `材料 #id`。 */
function downloadFileName(entry: ArchiveEntry): string {
  return entry.title?.trim() || entry.entry_no?.trim() || `材料 #${entry.entry_id}`
}

/**
 * 下载（Phase 73 补丁 2 → **Phase 129** → **Phase 154**）：
 * - **存量**（`pdf_version_id` 非空）→ 直连 `GET /archive-versions/{id}/download`（固定快照）；
 * - **有表材料**（`form_instance_id` 非空）→ **按当前内容即时渲染**后落盘（DR-008）；
 * - **文件材料** → 下载它唯一的正文文件（`GET /archive-entries/{id}/material-file`）。
 */
async function onDownloadRow(row: ArchiveEntry): Promise<void> {
  const versionId = row.pdf_version_id
  try {
    if (versionId) {
      await downloadArchiveVersion(versionId, `${downloadFileName(row)}.pdf`)
    } else if (row.form_instance_id) {
      if (pdfBusyEntryId.value === row.entry_id) return
      pdfBusyEntryId.value = row.entry_id
      try {
        await downloadFormPdfRendered(
          Number(row.form_instance_id),
          `${downloadFileName(row)}.pdf`,
        )
      } finally {
        pdfBusyEntryId.value = null
      }
    } else {
      await downloadMaterialFile(row.entry_id, downloadFileName(row))
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '下载失败')
  }
}

/**
 * Phase 74 §7.3：「下载当前 PDF」「打印」随材料摘要区**一起下线** ——
 * 「下载」已收敛到行内按钮（只认该材料的归档 PDF）；打印请从「查看」打开的 PDF 里进行。
 */
</script>

<template>
  <div v-loading="loading" class="entry-content">
    <!-- Phase 130 §A5：档案「修改中」显式化 —— 材料清单顶部提示条（判据 = 后端 `review_kind`）。
         提醒用户：本轮新增的材料可自由删除；放弃修改会撤掉本轮新增与内容改动。 -->
    <el-alert
      v-if="amendPending"
      type="warning"
      :closable="false"
      show-icon
      class="amend-pending-alert"
      title="本档案有未提交的修改"
    />
    <!-- Phase 72：材料列表取代年度 radio（不再有学年分组 / 「共 N 个年度」提示） -->
    <div class="material-header">
      <span class="material-title">材料列表</span>
      <div class="material-actions">
        <!-- Phase 130 §B1（甲）：**合并成一个入口** `+ 新增材料 ▾` —— 两种建材料方式都在，
             消掉「两个并列按钮」的困惑，也不丢能力：
               · 「新建空白材料（绑表）」→ 既有的 `openAdd()`（**仅**有表档案；无表档案后端 400）；
               · 「上传文件建材料」→ 既有的 `onUploadMaterial()`（`POST /archives/{id}/entries/upload`）。
             ⚠️ Phase 121 曾把「上传文件」限死成 `&& attachmentOnly`（只在仅附件档案出现），
             于是**有表档案里没有「上传文件」**；Phase 130 §B1 恢复 —— 与后端唯一真源
             `upload_archive_entry_with_file`（Phase 126 §1.2 起对**已归档**也放行）对齐。
             隐藏的原生 file input 由下拉项「上传文件建材料」触发，上传链**仍是** `onUploadMaterial`。 -->
        <el-upload
          v-if="canAddEntry"
          ref="materialUploadRef"
          class="upload-entry-hidden"
          :auto-upload="false"
          :show-file-list="false"
          :accept="materialAcceptHint"
          :on-change="onUploadMaterial"
        >
          <span class="upload-hidden-trigger" />
        </el-upload>
        <el-dropdown v-if="canAddEntry" trigger="click" @command="onAddMaterialCommand">
          <el-button size="small" type="primary" plain :loading="uploadingMaterial">
            + 新增材料
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="!attachmentOnly" command="form">
                新建空白材料（绑表）
              </el-dropdown-item>
              <el-dropdown-item command="upload">上传文件建材料</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <el-table
      v-if="entries.length"
      :data="displayEntries"
      size="small"
      highlight-current-row
      class="material-table"
      @row-click="onRowClick"
    >
<!-- Phase 75 §2.3：材料名**列可点击改名**（hover 出编辑图标）—— 改名不再占操作列。
           Phase 81：改名入口读 **`can_rename`**（与操作列的 `can_edit` 解耦）—— 归档后改名属
           「编辑类写入」，须先进「修改中」；无能力的行只展示名字（能力位由后端下发）。 -->
      <el-table-column label="材料名" min-width="180">
        <template #default="{ row }">
          <span class="material-name-cell">
            <span
              class="material-name"
              :class="{ 'is-editable': row.can_rename }"
              @click.stop="onMaterialNameClick(row)"
            >
              {{ materialName(row) }}
              <el-icon v-if="row.can_rename" class="material-name-icon"><Edit /></el-icon>
            </span>
            <!-- Phase 107：表格材料从未保存过内容 → 「未填写」（整档提交会被它拦住）。
                 详情下发 `missing_entry_ids` 时**只**标命中的那几条（见 `isEntryUnfilled`）。 -->
            <el-tag
              v-if="isEntryUnfilled(row)"
              class="unfilled-tag"
              type="warning"
              size="small"
              disable-transitions
            >
              未填写
            </el-tag>
            <!-- Phase 195：材料状态只显示异常态「已删除」（原展开行①块），常态不渲染标签 -->
            <el-tag
              v-if="entryAbnormalStatus(row)"
              class="abnormal-tag"
              type="danger"
              size="small"
              disable-transitions
            >
              已删除
            </el-tag>
          </span>
        </template>
      </el-table-column>
      <!-- Phase 91 §2.4.2：协作人状态列（紧接材料名之后）—— 项目档案显示成员姓名 + 状态标签；
           维护档案无 ArchiveMember → 「—」（不隐藏该列，两类档案共用本组件）。
           Phase 105 §四.5/4.6：**负责人**与**已归档后**都不再显示「未确认」（见 `showMemberTag`）。 -->
      <el-table-column label="协作人状态" width="140">
        <template #default="{ row }">
          <span v-if="showMemberTag(row)" class="member-cell">
            {{ row.member_name }}
            <el-tag :type="memberStatusTagType(row.member_status)" size="small" disable-transitions>
              {{ memberStatusText(row.member_status) }}
            </el-tag>
          </span>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column label="编号" min-width="140">
        <template #default="{ row }">
          <span v-if="row.entry_no">{{ row.entry_no }}</span>
          <span v-else class="muted-inline">未生成</span>
        </template>
      </el-table-column>
      <!-- Phase 91 §2.3.3：未提交时该列显示归属人（后端回落），列头明示两种语义。 -->
      <el-table-column label="提交人 / 归属人" min-width="120">
        <template #default="{ row }">
          <span v-if="row.submitted_by_name">{{ row.submitted_by_name }}</span>
          <span v-else class="muted-inline">未提交</span>
        </template>
      </el-table-column>
      <el-table-column label="提交时间" width="150">
        <template #default="{ row }">
          <!-- Phase 108：原展开行①块的「提交次数」并入本列 tooltip -->
          <el-tooltip
            v-if="row.submitted_at"
            :content="`提交 ${row.submit_count ?? 0} 次`"
            placement="top"
          >
            <span>{{ row.submitted_at }}</span>
          </el-tooltip>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <!-- Phase 108：**内容版本**（`archive_revision`）—— 与**文件版本**（`archive_version`，
           Phase 197 起只在「历史记录」页签的对比 / 管理入口出现）**语义不同**，列名必须能区分。
           tooltip 附原①块的「最后保存」。 -->
      <el-table-column label="内容版本" width="130">
        <template #default="{ row }">
          <el-tooltip
            v-if="row.current_revision_no"
            :content="`最后保存：${row.current_revision_by_name ?? '—'} · ${row.current_revision_at ?? '—'}`"
            placement="top"
          >
            <span>v{{ row.current_revision_no }}</span>
          </el-tooltip>
          <span v-else class="muted-inline">尚无内容版本</span>
        </template>
      </el-table-column>
      <!-- Phase 108：截止（原展开行①块） -->
      <el-table-column label="截止" width="120">
        <template #default="{ row }">
          <span v-if="row.deadline">{{ row.deadline }}</span>
          <span v-else class="muted-inline">未设截止</span>
        </template>
      </el-table-column>
      <!-- Phase 75 §2.3 / **Phase 108** / **Phase 154** / **Phase 156**：操作列 = 修改 · 预览 · 下载 · 删除（四个）——
           修改（进填报页改内容）· 预览（Phase 78 §2.2：有 PDF **内联预览**，无 PDF 只读预览）·
           下载 · 删除。**「附件」已随附件挂载整体下线**（文件材料的正文由「预览 / 下载」直接读取）；
           文件材料只有**空材料**多一个「上传文件」；已有文件不再提供替换入口（Phase 161：避免绕过审核）。 -->
      <el-table-column label="操作" width="320" align="center">
        <template #default="{ row }">
          <div class="row-actions">
            <el-button
              v-if="row.can_edit"
              link
              type="primary"
              size="small"
              @click.stop="onEditContentRow(row)"
            >
              修改
            </el-button>
            <el-button
              v-if="canPreviewRow(row)"
              link
              type="primary"
              size="small"
              :loading="pdfBusyEntryId === row.entry_id"
              :disabled="pdfBusyEntryId === row.entry_id"
              @click.stop="onPreview(row)"
            >
              预览
            </el-button>
            <!-- Phase 161：只有空文件材料保留「上传文件」入口；已有文件不再提供
                 「重新上传文件」——该动作会绕过审核直接生效，用户裁决移除。 -->
            <el-button
              v-if="isFileMaterial(row) && row.can_edit && row.attachment_count === 0"
              link
              type="primary"
              size="small"
              :loading="replacingEntryId === row.entry_id"
              :disabled="replacingEntryId === row.entry_id"
              @click.stop="triggerReplaceFile(row)"
            >
              上传文件
            </el-button>
            <el-button
              v-if="canDownloadRow(row)"
              link
              type="primary"
              size="small"
              :loading="pdfBusyEntryId === row.entry_id"
              :disabled="pdfBusyEntryId === row.entry_id"
              @click.stop="onDownloadRow(row)"
            >
              下载
            </el-button>
            <!-- Phase 154：**「附件」按钮已下线**；文件材料的正文走本行的「预览 / 下载」 -->
            <!-- Phase 197：版本对比 / 逐版本下载 / 删除 / 转换重试**不在本页签**，
                 统一在「历史记录」页签的材料组入口。 -->
            <!-- Phase 97 §4.1：删除按钮**只读**行内 delete_mode（direct / review 渲染，deny 不渲染）；
                 Phase 195：review / direct 都显示「删除」 -->
            <el-button
              v-if="canDeleteRow(row)"
              link
              type="danger"
              size="small"
              @click.stop="onDeleteRow(row)"
            >
              删除
            </el-button>

          </div>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-else :description="emptyDescription" />

    <!-- 只读原因：后端 `readonly_reason` 下发，前端只渲染（Phase 71/72 口径）。
         Phase 74 §3.3：材料摘要区四块（`.entry-meta` / `.entry-actions` /
         `.entry-outcome` / `.entry-links`）已整块删除，只保留这**一行**提示 ——
         它对应「当前选中材料」（点行即选中），信息在展开行里不重复。 -->
    <div v-if="detail && readonlyHintText && !canEdit" class="readonly-hint">
      {{ readonlyHintText }}
    </div>

    <!-- Phase 92 §J：项目档案（**有表 / 无表都**）在材料清单下方显示「成员确认状态」——
         纯展示、无操作按钮；维护档案不渲染（`isProjectArchive` 为假）。
         Phase 105 §四.6：档案**已归档 / 已作废**后整块不渲染（确认阶段已过，不再显示「未确认」）。 -->
    <div
      v-if="isProjectArchive && projectMembers.length && !archiveFinalized"
      class="member-status-block"
    >
      <div class="member-status-title">成员确认状态</div>
      <el-table :data="projectMembers" size="small" class="member-status-table">
        <el-table-column label="成员" min-width="160">
          <template #default="{ row }">{{ row.name ?? `#${row.user_id}` }}</template>
        </el-table-column>
        <el-table-column label="角色" width="110">
          <template #default="{ row }">{{ row.role === 'OWNER' ? '负责人' : '协作人' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <!-- Phase 105 §四.5：负责人不需要「确认」，其状态列不给「未确认」 -->
            <el-tag
              size="small"
              :type="row.status === 'ready' ? 'success' : 'info'"
              disable-transitions
            >
              {{ row.status === 'ready' ? '已确认' : '未确认' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- Phase 154 第 2 批：附件预览弹窗与「材料附件」弹窗**整体删除** ——
         附件挂载下线后，文件材料的正文由本行的「预览 / 下载」直接读取
         （`GET /archive-entries/{id}/material-file`），不再有第二个入口。 -->

    <!-- 新增材料（**不会**创建新档案；Phase 72：每次新建，不再按年/学期幂等取旧） -->
    <AppFormDialog v-model="addVisible" title="新增材料" width="440px">
      <el-form label-width="90px">
        <el-form-item label="材料名">
          <el-input v-model="addForm.title" placeholder="可留空（提交时自动生成）" />
        </el-form-item>
      </el-form>
      <div class="add-hint">
        新增材料**不会**创建新档案，只往同一维护档案挂一份独立材料（各有自己的内容 / 版本 / PDF）；
        提交后自动带上该档案配置的在线表格（一个档案只配一张表）。
      </div>
      <template #footer>
        <el-button @click="addVisible = false">取消</el-button>
        <el-button type="primary" @click="submitAdd">确定</el-button>
      </template>
    </AppFormDialog>

    <!-- 修改信息（Phase 73 §3.2）：只改材料名，不生成 revision、不出 PDF -->
    <AppFormDialog v-model="renameVisible" title="修改信息" width="440px">
      <el-form label-width="90px">
        <el-form-item label="材料名">
          <el-input v-model="renameForm.title" maxlength="200" show-word-limit />
        </el-form-item>
      </el-form>
      <div class="add-hint">只修改材料名；材料编号由提交时生成，不会改变。</div>
      <template #footer>
        <el-button @click="renameVisible = false">取消</el-button>
        <el-button type="primary" :loading="renaming" @click="confirmRename">保存</el-button>
      </template>
    </AppFormDialog>

    <!-- Phase 156：预览弹窗**不再挂在这里** —— 全站唯一实例在 `MainLayout`，
         本组件只调 `usePdfPreview().openPdfPreview(...)`。 -->
  </div>
</template>

<style scoped>
.material-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.material-title {
  font-weight: 600;
}

/* Phase 105 §三/§五：头部动作区（+ 新增材料 / 上传文件）。
   ⚠️ 「申请修改」已不在本区 —— 该入口 Phase 83 下线、phase91b 明确「不补」；
   `canRequestAmend` / `request-amend` 仅作调用方兼容保留，模板不渲染按钮。 */
.material-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* Phase 130 §A5：「本档案有未提交的修改」提示条（材料清单顶部）。 */
.amend-pending-alert {
  margin-bottom: 8px;
}

/* Phase 130 §B1（甲）：**隐藏**的原生文件输入 —— 由 `+ 新增材料 ▾` 下拉的
   「上传文件建材料」项程序化 `.click()` 触发（不走 `display: none`，避免个别浏览器
   对隐藏 input 的程序化 click 失灵；移到布局流外 + 零尺寸即可）。 */
.upload-entry-hidden {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
}

.upload-hidden-trigger {
  display: block;
  width: 0;
  height: 0;
}


.material-table {
  margin-top: 8px;
  cursor: pointer;
}

/* Phase 75 §2.3：四个行内按钮 —— 允许换行，窄屏不挤压 */
.row-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 2px 6px;
}



/* Phase 75 §2.3：材料名**列可点击改名**（hover 出编辑图标） */
.material-name-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.material-name {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.material-name.is-editable {
  cursor: pointer;
}

.material-name.is-editable:hover {
  color: var(--el-color-primary);
}

.material-name-icon {
  font-size: 12px;
  opacity: 0.35;
}

.material-name.is-editable:hover .material-name-icon {
  opacity: 1;
}

/* Phase 195：材料名列的「已删除」标签（原展开行①块） */
.abnormal-tag {
  margin-left: 6px;
}


.readonly-hint {
  margin-top: 8px;
  font-size: 12px;
  color: var(--el-color-warning);
}

.muted {
  color: var(--el-text-color-secondary);
  margin-left: 6px;
}

.muted-inline {
  color: var(--el-text-color-secondary);
}

/* Phase 91 §2.4.2：协作人状态列 —— 姓名与状态标签同行排列。 */
.member-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.add-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 92 §J：项目档案「成员确认状态」（纯展示，材料清单下方）。 */
.member-status-block {
  margin-top: 16px;
}

.member-status-title {
  font-weight: 600;
  margin-bottom: 8px;
}

.member-status-table {
  margin-top: 4px;
}
</style>
