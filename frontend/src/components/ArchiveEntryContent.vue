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
 *                 内容版本 · 截止 · 操作   头部右上：[下载空白表模板]
 *                 操作列 = 修改 · 预览 · 上传文件 · 下载 · 删除
 *                 ⚠️ Phase 240：「+ 新增材料 ▾」入口**已下线** —— 材料由系统按任务铺，
 *                 文件上传只走行内「上传文件」（仅空文件材料可见）。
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
import { Edit } from '@element-plus/icons-vue'
import {
  deleteArchiveEntry,
  downloadArchiveVersion,
  downloadMaterialFile,
  ensureArchiveEntries,
  getArchiveEntry,
  listArchiveEntries,
  previewMaterialPdf,
  replaceMaterialFile,
  updateArchiveEntryInfo,
  type ArchiveEntry,
  type ArchiveEntryDetail,
} from '@/api/archiveEntries'
import { createVersionPreviewTicket } from '@/api/files'
import { aggregateDepartments, copyPreviousYearArchive } from '@/api/archives'
import { downloadCategoryTemplate } from '@/api/business'
import { saveBlob } from '@/utils/download'
import {
  downloadFormPdfRendered,
  fetchFormPdfBlob,
  getFormInstance,
  type FormInstance,
} from '@/api/forms'
import { ensureArchiveForItem, listProjectMembers, type ProjectMember } from '@/api/maintenance'
import { readonlyHint } from '@/utils/formReadonlyReason'
import { attachmentUploadError } from '@/utils/attachment'
import { getUploadPolicy } from '@/utils/uploadPolicy'
import { isAmendDraft } from '@/utils/archiveStatus'
import type { ArchiveEntrySummary } from '@/utils/archiveActions'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { notifyError, notifyWarning } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import MaterialContentTable from '@/components/MaterialContentTable.vue'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import { useClientTableSort } from '@/composables/useTableSort'

/** Phase 156：预览统一走全局弹窗（`MainLayout` 挂的唯一实例）。 */
const pdfPreview = usePdfPreview()

const props = withDefaults(
  defineProps<{
    archiveId: number | null
    entryId?: number | null
    /** 档案归属（Phase 273）：`departmentId === collegeId` ⇒ 院系级档案，才谈得上"汇总教研室"。 */
    collegeId?: number | null
    departmentId?: number | null
    /** 外部刷新信号：值变化即重载（详情抽屉的实时刷新走这里）。 */
    refreshToken?: number
    /**
     * Phase 88 §2.4：该档案**是否配置了在线表格**（后端 `ArchiveDetail.has_form`）。
     *
     * ⚠️ **Phase 240 起本组件不再消费它**：`+ 新增材料 ▾` 入口（唯一按它分流文案 /
     * 分支的地方）已下线，上传只剩行内「上传文件」。声明保留，避免父组件传值时
     * 退化成透传的 DOM 属性。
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
    /**
     * Phase 105 §三：档案负责人（曾用于管理员代传时把材料归给他）。
     * **Phase 240 起本组件不再消费**：代传入口（`+ 新增材料 → 上传文件建材料`）已下线，
     * 声明保留以免父组件传值退化成 DOM 属性。
     */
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
    /**
     * Phase 222：档案所属栏目的编码（`ArchiveDetail.category_code`，如 `T02`）+
     * 该条目有没有 word 空白表模板（`ArchiveDetail.has_template`）。
     *
     * 两个都齐才渲染「下载空白表模板」：文件上传类档案没有在线表格，老师**必须**先拿到
     * 模板才能填；表格类也能下载留档对照。模板文件由后端从权威 85 表 docx 抽取。
     */
    categoryCode?: string | null
    hasTemplate?: boolean
    /**
     * Phase 234：**只读查看**（档案中心的分配视图 + 不是本人负责的档案）。
     *
     * 与后端的 `can_*` 能力位**叠加**使用（不是替代）：本标记为真时，即使后端给了
     * `row.can_edit / can_rename / delete_mode` 也不渲染写操作 ——
     * 保留「预览 / 下载 / 下载空白表模板」三条纯看路径。
     */
    readonly?: boolean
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
    categoryCode: null,
    hasTemplate: false,
    readonly: false,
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
   * Phase 92 §7：材料写入**成功**后上抛（上传正文文件 / 改名 / 删除都发），
   * 经 `ArchiveContentTab` 透传到详情抽屉 `onChildChanged` —— 抽屉刷新详情
   * 与档案能力位（Phase 240 起不再有「新增材料」，但 `changed` 通道继续用）。
   */
  changed: []
  /** Phase 105 §三：头部「申请修改」→ 抽屉开修改申请弹窗（弹窗归抽屉所有，不复制）。 */
  'request-amend': []
}>()

const loading = ref(false)
const entries = ref<ArchiveEntry[]>([])
const activeEntryId = ref<number | null>(null)

/**
 * Phase 256：**当前选中材料**的填报实例（含 fields / content）——
 * 材料清单下方那张「填入的信息 + 佐证材料」表就靠它，不用进填报页也不用等 PDF 渲染。
 */
const activeInstance = ref<FormInstance | null>(null)
const activeInstanceLoading = ref(false)

/** 当前选中材料（模板里取名字用）。 */
const activeEntry = computed(() => entries.value.find((e) => e.entry_id === activeEntryId.value) ?? null)

/** 有表材料才有实例；文件材料（form_instance_id 为空）不拉。 */
async function loadActiveInstance(entryId: number | null): Promise<void> {
  activeInstance.value = null
  if (entryId === null) return
  const entry = entries.value.find((e) => e.entry_id === entryId)
  const instanceId = entry?.form_instance_id
  if (!instanceId) return
  activeInstanceLoading.value = true
  try {
    activeInstance.value = await getFormInstance(Number(instanceId))
  } catch {
    // 取不到内容不该把材料清单搞挂：退回"暂无内容"提示
    activeInstance.value = null
  } finally {
    activeInstanceLoading.value = false
  }
}
/** 当前选中材料的详情（顶部主操作条与只读提示要用；**列表行自有数据更全**）。 */
const detail = ref<ArchiveEntryDetail | null>(null)

/**
 * Phase 92 §J：**项目档案**的成员确认状态（**纯展示**）—— 数据源复用 `listProjectMembers`
 * （**不新增接口**）；仅 `archiveType === 'PROJECT'` 拉取与渲染，维护档案恒空。
 */
const projectMembers = ref<ProjectMember[]>([])
const isProjectArchive = computed(() => props.archiveType === 'PROJECT')

/** Phase 222：「下载空白表模板」的下载中状态（blob 走接口，慢一点给个 loading）。 */
const downloadingTemplate = ref(false)

/**
 * Phase 222：下载本条目所属栏目的 **word 空白表模板**。
 *
 * 为什么在材料清单里给这个入口：文件上传类档案（`has_form=false`）没有在线表格，
 * 「模板 → 老师填写 → 上传」是它**唯一**的填报路径；把入口只放在管理端的表格配置页
 * 等于老师拿不到模板。走 blob 是因为接口要 Bearer 令牌，`<a href>` 直链带不上。
 */
async function onDownloadTemplate(): Promise<void> {
  const code = props.categoryCode
  if (!code) return
  downloadingTemplate.value = true
  try {
    const { blob, fileName } = await downloadCategoryTemplate(code, `${code}.docx`)
    saveBlob(blob, fileName)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '模板下载失败')
  } finally {
    downloadingTemplate.value = false
  }
}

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
/**
 * Phase 234：只读态（档案中心的分配视图 + 不是本人负责的档案）。
 *
 * 只在**能写**的地方叠加这一个条件，不去改后端能力位本身 ——
 * 「预览 / 下载 / 下载空白表模板」一律保持原样，写操作（修改 / 上传 / 删除 / 改名）
 * 全部由它关掉。
 *
 * Phase 240：`+ 新增材料 ▾` 入口下线后，档案级能力位 `can_add_entry` 与
 * `hasForm` / `responsibleUserId` / `responsibleName` 在本组件**已无消费点**；
 * props 声明保留 —— 父组件仍在传，删掉声明会让它们退化成透传的 DOM 属性。
 */
const isReadonly = computed(() => props.readonly === true)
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

/* 材料列表分页（Phase 264）：每页 20 行，与全站同一套 TablePager。
   Phase 348：列头排序 + 关键字筛选作用于 displayEntries（全量），再分页切片。 */
const listKeyword = ref('')
const { onSortChange: onEntrySortChange, sortedRows: sortedDisplayEntries } =
  useClientTableSort<ArchiveEntry>(displayEntries, {
    sortKeyOf: (prop) => {
      if (prop === 'material_name') return (row) => materialName(row)
      if (prop === 'submitted_by_name') return (row) => row.submitted_by_name ?? row.user_name ?? ''
      if (prop === 'current_revision_no') return (row) => row.current_revision_no
      return undefined
    },
  })
const filteredDisplayEntries = computed(() => {
  const kw = listKeyword.value.trim().toLowerCase()
  const base = sortedDisplayEntries.value
  if (!kw) return base
  return base.filter((row) =>
    [materialName(row), row.entry_no, row.submitted_by_name, row.user_name]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(kw)),
  )
})
const listPage = ref(1)
const { pageSize: listPageSize } = useTablePageSize()
const pageEntries = computed(() =>
  slicePage(filteredDisplayEntries.value, listPage.value, listPageSize.value),
)
watch(listKeyword, () => {
  listPage.value = 1
})
watch(
  () => filteredDisplayEntries.value.length,
  (total) => {
    listPage.value = clampPage(listPage.value, total, listPageSize.value)
  },
)


/**
 * 空表提示语。
 *
 * Phase 88 §2.4 → Phase 130 §B1 曾统一成「点『+ 新增材料』开始」；**Phase 240** 该入口
 * 下线（材料由系统按任务 / 栏目自动铺，上传走行内「上传文件」），空态不再引导建材料 ——
 * 出现零材料通常意味着档案没铺到栏目，指向「回任务里检查」更有用。
 */
const emptyDescription = '尚无材料（由系统按任务自动生成）'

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

/* ------------------- 材料链上传策略（行内「上传文件」仍需要） ------------------- */

/** 材料链上传策略（后端下发）；取不到 = null → 预检不判扩展名（从宽）。 */
const materialPolicy = ref<Awaited<ReturnType<typeof getUploadPolicy>>>(null)

/** 2026-12-23：表29「佐证材料」行专用策略（只收 zip / rar / 7z），按 purpose=evidence 取。 */
const evidencePolicy = ref<Awaited<ReturnType<typeof getUploadPolicy>>>(null)

/** 预取材料链上传策略（挂载即取一次；失败从宽）。 */
function prefetchMaterialPolicy(): void {
  void getUploadPolicy('material').then((p) => {
    materialPolicy.value = p
  })
  void getUploadPolicy('material', 'evidence').then((p) => {
    evidencePolicy.value = p
  })
}

/**
 * 2026-12-23：该行是否表29 的「佐证材料」行（后端 `entry_purpose='evidence'` 下发）。
 * 佐证行：上传入口只收压缩包（zip/rar/7z），且上传后可下载。
 */
function isEvidenceRow(row: ArchiveEntry): boolean {
  return row.entry_purpose === 'evidence'
}

/** 某行「上传文件」用的上传策略（佐证行 → 压缩包策略；其余 → 材料链策略）。 */
function uploadPolicyFor(row: ArchiveEntry): Awaited<ReturnType<typeof getUploadPolicy>> {
  return isEvidenceRow(row) ? evidencePolicy.value : materialPolicy.value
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
    // Phase 65：本区自己负责**幂等补建**（打开详情即出现材料）；
    // `ensure` 失败（例如没有编辑权）时**静默**退化为只读列表 —— 绝不让详情页打不开。
    const ensured = await ensureArchiveEntries(archiveId).catch(() => null)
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
  // Phase 256：切换材料时同步换下方那张「填入的信息 + 佐证材料」表
  void loadActiveInstance(entryId)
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
    if (result.cleared) {
      // 2026-12-22：仅附件型档案只剩一份文件材料 → 清空已上传文件，材料行保留
      // Phase 161 契约禁止出现「重新上传文件」字样（已有文件不提供重新上传入口），此处改成「可上传文件」
      ElMessage.success('已清空该材料的上传内容，可上传文件')
    } else if (result.submitted) {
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
        activeInstance.value = null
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

/**
 * **还没上传过文件的**文件材料（上传类栏目刚铺出来就是这形态，见 Phase 246 §4）。
 *
 * 这种行只有「上传文件」和「删除」是有意义的：
 * - 「修改」进的是在线表格，它压根没有表 → 以前会弹「该材料未绑定表格，无法编辑内容」，
 *   把「你点错了按钮」说成「数据坏了」（用户 2026-12-02 截图反馈）；
 * - 「下载」拿不到任何文件（后端 `downloadMaterialFile` 会报「还没有上传文件」）。
 */
function isEmptyFileMaterial(row: ArchiveEntry): boolean {
  return isFileMaterial(row) && (row.attachment_count ?? 0) === 0
}

/** 程序化打开隐藏的原生 file input（替换正文文件用）。 */
function triggerReplaceFile(row: ArchiveEntry): void {
  const input = document.createElement('input')
  input.type = 'file'
  // 2026-12-23：佐证行按压缩包清单过滤（选择器软提示，最终仍由后端校验）。
  const accept = uploadPolicyFor(row)?.allowed_extensions
  if (accept?.length) input.accept = accept.join(',')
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
  const policy = uploadPolicyFor(row)
  const precheck = attachmentUploadError(
    file.name,
    file.size,
    policy?.allowed_extensions,
    policy?.max_bytes,
  )
  if (precheck) {
    ElMessage.warning(precheck)
    return
  }
  replacingEntryId.value = row.entry_id
  try {
    const result = await replaceMaterialFile(row.entry_id, file)
    // 2026-12-23：上传成功要有明确反馈（用户反馈「教案上传成功与否没有提示」）——
    // 带上文件名；原来只有一句「已替换文件」容易看漏。
    const action = row.attachment_count === 0 ? '上传成功' : '已替换文件'
    const suffix = result.revision_no ? `（生成 v${result.revision_no}）` : ''
    ElMessage.success(`${action}：${file.name}${suffix}`)
    await refreshCurrent()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '替换文件失败')
  } finally {
    replacingEntryId.value = null
  }
}

/**
 * Phase 240：**「+ 新增材料 ▾」入口整体下线**（用户裁决：与行内「上传文件」重复）。
 *
 * 随之删除的一整条链：`openAdd()` / `submitAdd()`（新建空白材料·绑表）、
 * `onUploadMaterial()`（上传文件建材料，`POST /archives/{id}/entries/upload`）、
 * 隐藏 `el-upload` 与程序化触发、以及管理员代传的 `owner_user_id` 推导。
 *
 * 保留的唯一上传路径 = **行内「上传文件」**（`triggerReplaceFile` → `onReplaceFile`，
 * `POST /archive-entries/{id}/material-file`）：只对**空**文件材料出现，原地挂正文、
 * 不新建材料，也不再有「重新上传」绕过审核的口子（Phase 161）。
 */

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
/* 复制上一年度档案（Phase 266）：整档一次，只补空材料。 */
const copyingPrevious = ref(false)

/**
 * 能不能点「复制上一年档案」。
 *
 * ⚠️ 判据用**材料行**的 `can_edit`，不是 `detail.can_edit` —— 档案详情接口里
 * 那个字段根本没下发（实测是 null），拿它当条件按钮永远不出现。
 * 材料可编辑 = 这个人能往这份档案里写东西，复制才有意义。
 */
const canCopyPrevious = computed(() => entries.value.some((entry) => entry.can_edit))

/** 第一份材料 —— 「复制上一年档案」「汇总教研室」都是整档动作，只在它的操作列出现一次。 */
const firstEntryId = computed(() => displayEntries.value[0]?.entry_id ?? null)

/**
 * 「汇总教研室档案」（Phase 273）：只有**院系级**档案（归属在学院节点，`department_id === college_id`）
 * 才有"把下面各教研室的材料汇总上来"这回事；教研室自己的档案不显示。
 */
const isCollegeLevelArchive = computed(
  () =>
    props.departmentId != null &&
    props.collegeId != null &&
    Number(props.departmentId) === Number(props.collegeId),
)
const canAggregate = computed(() => isCollegeLevelArchive.value && canCopyPrevious.value)
const aggregating = ref(false)

async function onAggregateDepartments(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) return
  try {
    await ElMessageBox.confirm(
      '将把本院各教研室「同一栏目、同一学年」已填好的内容与文件，追加到本档案里。' +
        '已有内容不会被覆盖，已经汇总过的教研室不会重复插入。',
      '汇总教研室档案',
      { type: 'info', confirmButtonText: '开始汇总' },
    )
  } catch {
    return
  }
  aggregating.value = true
  try {
    const result = await aggregateDepartments(archiveId)
    if (!result.merged_archives.length) {
      ElMessage.info(
        result.source_count
          ? '各教研室目前还没有可汇总的内容（或都已汇总过）'
          : '本院还没有其它教研室的同栏目档案',
      )
    } else {
      const parts = [`已汇总 ${result.merged_archives.length} 个教研室`]
      if (result.merged_rows) parts.push(`新增 ${result.merged_rows} 行内容`)
      if (result.merged_files) parts.push(`新增 ${result.merged_files} 个文件`)
      ElMessage.success(parts.join('，'))
    }
    await loadEntries()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '汇总失败')
  } finally {
    aggregating.value = false
  }
}

async function onCopyPreviousYear(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) return
  try {
    await ElMessageBox.confirm(
      '将把上一年度同栏目档案里「还空着」的材料内容与文件复制到本档案。' +
        '已有内容或已有附件的材料会自动跳过，不会覆盖。',
      '复制上一年档案',
      { type: 'info', confirmButtonText: '开始复制' },
    )
  } catch {
    return
  }
  copyingPrevious.value = true
  try {
    const result = await copyPreviousYearArchive(archiveId)
    const parts = [`已从 ${result.source_year}-${result.source_year + 1} 学年复制 ${result.copied_items} 份材料`]
    if (result.copied_contents) parts.push(`填报内容 ${result.copied_contents} 份`)
    if (result.copied_attachments) parts.push(`文件 ${result.copied_attachments} 个`)
    if (result.skipped_items) parts.push(`跳过 ${result.skipped_items} 份（已有内容）`)
    ElMessage.success(parts.join('，'))
    await loadEntries()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '复制上一年档案失败')
  } finally {
    copyingPrevious.value = false
  }
}

function onMaterialNameClick(row: ArchiveEntry): void {
  // Phase 234：只读态点名字不再开改名弹窗（`can_rename` 图标也不会渲染）。
  if (isReadonly.value || !row.can_rename) return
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
      // 正常路径上「修改」按钮对文件材料已隐藏（见 `isEmptyFileMaterial`），
      // 走到这里只可能是历史/异常入口 —— 文案给出**下一步动作**，别说成数据坏了。
      ElMessage.warning(
        isFileMaterial(row)
          ? '这是文件材料（上传类栏目），请用同一行的「上传文件」'
          : '该材料还没有绑定表格，请联系管理员检查栏目配置',
      )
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
      : row.can_edit
        ? '点该行的「上传文件」上传后即可预览'
        : '待材料归属人上传文件后即可预览'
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
    <!-- Phase 234：只读态说明 —— 档案中心只负责「分配人员」，填报由负责人在项目中心 / 教师端做。
         明写一句，避免用户把「按钮不见了」当成故障。 -->
    <el-alert
      v-if="isReadonly"
      type="info"
      :closable="false"
      show-icon
      class="readonly-alert"
      title="只读查看：档案中心只负责分配人员，填报与修改请由负责人在项目中心完成"
    />
    <!-- Phase 256 建立 / **Phase 260 上移**：**当前选中材料**的「填入的信息 + 佐证材料」—— 一行一条记录、一列一个字段，
         佐证字段出文件名（点了内联预览）。材料清单一屏就能核对，不用进填报页等 PDF。
         Phase 92 §J 的「成员确认状态」已按用户口径**移到概览页签**（见 ArchiveOverviewTab）；
         Phase 260 用户口径「将当前材料移到上面」：整块从材料表格下方挪到「材料列表」标题之前。 -->
    <div v-if="activeEntryId !== null" class="material-content-block">
      <div class="material-content-title">
        当前材料：{{ activeEntry?.title ?? activeEntry?.entry_no ?? `#${activeEntryId}` }}
      </div>
      <MaterialContentTable v-if="activeInstance" :instance="activeInstance" />
      <p v-else-if="activeInstanceLoading" class="muted-inline">正在读取内容…</p>
      <p v-else class="muted-inline">
        该材料为文件材料或还没有填写内容，正文用上方的「预览 / 下载」。
      </p>
    </div>
    <!-- Phase 72：材料列表取代年度 radio（不再有学年分组 / 「共 N 个年度」提示） -->
    <div class="material-header">
      <span class="material-title">材料列表</span>
      <div class="material-actions">
        <!-- Phase 348：材料清单搜索（材料名 / 编号 / 提交人） -->
        <el-input
          v-model="listKeyword"
          clearable
          size="small"
          placeholder="搜索材料名 / 编号 / 提交人"
          style="width: 240px"
        />
        <!-- Phase 240：`+ 新增材料 ▾` 下拉（含隐藏的 `el-upload`）**整体下线** ——
             用户裁决「功能重复」：材料由系统按任务 / 栏目自动铺，文件上传走行内
             「上传文件」（只对空文件材料出现，原地挂正文、不新建材料）。
             `material-actions` 容器保留：只放「下载空白表模板」一个按钮时就地右对齐。 -->
        <!-- Phase 222：本条目所属栏目有 word 空白表模板 → 给下载入口。
             文件上传类档案没有在线表格，老师拿模板填好再走行内「上传文件」。 -->
        <el-button
          v-if="hasTemplate && categoryCode"
          size="small"
          plain
          :loading="downloadingTemplate"
          @click="onDownloadTemplate"
        >
          下载空白表模板
        </el-button>
      </div>
    </div>

    <el-table
      v-if="entries.length"
      :data="pageEntries"
      size="small"
      highlight-current-row
      class="material-table"
      @row-click="onRowClick"
      @sort-change="onEntrySortChange"
    >
<!-- Phase 75 §2.3：材料名**列可点击改名**（hover 出编辑图标）—— 改名不再占操作列。
           Phase 81：改名入口读 **`can_rename`**（与操作列的 `can_edit` 解耦）—— 归档后改名属
           「编辑类写入」，须先进「修改中」；无能力的行只展示名字（能力位由后端下发）。 -->
      <el-table-column prop="material_name" label="材料名" min-width="180" sortable="custom">
        <template #default="{ row }">
          <span class="material-name-cell">
            <span
              class="material-name"
              :class="{ 'is-editable': row.can_rename && !isReadonly }"
              @click.stop="onMaterialNameClick(row)"
            >
              {{ materialName(row) }}
              <el-icon v-if="row.can_rename && !isReadonly" class="material-name-icon"><Edit /></el-icon>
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
      <el-table-column prop="entry_no" label="编号" min-width="140" sortable="custom">
        <template #default="{ row }">
          <span v-if="row.entry_no">{{ row.entry_no }}</span>
          <span v-else class="muted-inline">未生成</span>
        </template>
      </el-table-column>
      <!-- Phase 91 §2.3.3：未提交时该列显示归属人（后端回落），列头明示两种语义。 -->
      <el-table-column prop="submitted_by_name" label="提交人 / 归属人" min-width="120" sortable="custom">
        <template #default="{ row }">
          <span v-if="row.submitted_by_name">{{ row.submitted_by_name }}</span>
          <span v-else class="muted-inline">未提交</span>
        </template>
      </el-table-column>
      <el-table-column prop="submitted_at" label="提交时间" width="150" sortable="custom">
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
      <el-table-column prop="current_revision_no" label="内容版本" width="130" sortable="custom">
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
      <el-table-column prop="deadline" label="截止" width="120" sortable="custom">
        <template #default="{ row }">
          <span v-if="row.deadline">{{ row.deadline }}</span>
          <span v-else class="muted-inline">未设截止</span>
        </template>
      </el-table-column>
      <!-- Phase 75 §2.3 / **Phase 108** / **Phase 154** / **Phase 156**：操作列 = 修改 · 预览 · 下载 · 删除（四个）——
           修改（进填报页改内容）· 预览（Phase 78 §2.2：有 PDF **内联预览**，无 PDF 只读预览）·
           下载 · 删除。**「附件」已随附件挂载整体下线**（文件材料的正文由「预览 / 下载」直接读取）；
           文件材料只有**空材料**多一个「上传文件」；已有文件不再提供替换入口（Phase 161：避免绕过审核）。 -->
      <!-- 2026-12-23：表29 佐证行出现「下载 + 更换压缩包」两个按钮 → 操作列放宽到 480 -->
      <el-table-column label="操作" width="480" align="center">
        <template #default="{ row }">
          <div class="row-actions">
            <!-- Phase 246：**文件材料不显示「修改」** —— 它没有在线表格，
                 点了只会弹「该材料未绑定表格」；内容走同一行的「上传文件」。
                 `isFileMaterial` 而非 `form_id === null`：历史手工建档（有实例无表）
                 仍是在线表格材料，必须保留「修改」。 -->
            <el-button
              v-if="row.can_edit && !isReadonly && !isFileMaterial(row)"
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
              v-if="isFileMaterial(row) && row.can_edit && row.attachment_count === 0 && !isReadonly"
              link
              type="primary"
              size="small"
              :loading="replacingEntryId === row.entry_id"
              :disabled="replacingEntryId === row.entry_id"
              @click.stop="triggerReplaceFile(row)"
            >
              上传文件
            </el-button>
            <!-- Phase 246：空文件材料没有可下载的东西（后端会报「还没有上传文件」），
                 先上传再说 —— 否则这又是一个点进去必报错的死按钮。 -->
            <el-button
              v-if="canDownloadRow(row) && !isEmptyFileMaterial(row)"
              link
              type="primary"
              size="small"
              :loading="pdfBusyEntryId === row.entry_id"
              :disabled="pdfBusyEntryId === row.entry_id"
              @click.stop="onDownloadRow(row)"
            >
              下载
            </el-button>
            <!-- 2026-12-23：表29「佐证材料」行（压缩包）—— 可上传状态下多一个「更换压缩包」，
                 可随时换新的佐证压缩包（旧文件软删、生成新版本）。其它行不显示。 -->
            <el-button
              v-if="isEvidenceRow(row) && isFileMaterial(row) && row.can_edit && row.attachment_count > 0 && !isReadonly"
              link
              type="primary"
              size="small"
              :loading="replacingEntryId === row.entry_id"
              :disabled="replacingEntryId === row.entry_id"
              @click.stop="triggerReplaceFile(row)"
            >
              更换压缩包
            </el-button>
            <!-- Phase 154：**「附件」按钮已下线**；文件材料的正文走本行的「预览 / 下载」 -->
            <!-- Phase 197：版本对比 / 逐版本下载 / 删除 / 转换重试**不在本页签**，
                 统一在「历史记录」页签的材料组入口。 -->
            <!-- Phase 97 §4.1：删除按钮**只读**行内 delete_mode（direct / review 渲染，deny 不渲染）；
                 Phase 195：review / direct 都显示「删除」 -->
            <!-- Phase 273（用户口径「删除功能之前增加一个汇总」）：整档动作，只在第一行出现 -->
            <el-button
              v-if="canAggregate && !isReadonly && row.entry_id === firstEntryId"
              link
              type="primary"
              size="small"
              :loading="aggregating"
              @click.stop="onAggregateDepartments"
            >
              汇总
            </el-button>
            <el-button
              v-if="canDeleteRow(row) && !isReadonly"
              link
              type="danger"
              size="small"
              @click.stop="onDeleteRow(row)"
            >
              删除
            </el-button>

            <!-- Phase 267（用户口径「复制上一年档案应该与预览、下载、删除在一行」）：
                 从「材料列表」标题行挪进操作列。它是**整档**动作，所以只在**第一行**出现 ——
                 每一行都挂一遍等于同一件事重复 N 遍。 -->
            <el-button
              v-if="canCopyPrevious && !isReadonly && row.entry_id === firstEntryId"
              link
              type="warning"
              size="small"
              :loading="copyingPrevious"
              @click.stop="onCopyPreviousYear"
            >
              复制上一年档案
            </el-button>

          </div>
        </template>
      </el-table-column>
    </el-table>
    <!-- ⚠️ 分页条必须放在 `v-if / v-else` 这一对**之后**：夹在中间会让 `v-else`
         找不到相邻的 `v-if`，整个 SFC 编译失败（Phase 264 踩过）。 -->
    <el-empty v-else :description="emptyDescription" />
    <TablePager
      v-if="entries.length"
      v-model:page="listPage"
      :total="filteredDisplayEntries.length"
    />

    <!-- 只读原因：后端 `readonly_reason` 下发，前端只渲染（Phase 71/72 口径）。
         Phase 74 §3.3：材料摘要区四块（`.entry-meta` / `.entry-actions` /
         `.entry-outcome` / `.entry-links`）已整块删除，只保留这**一行**提示 ——
         它对应「当前选中材料」（点行即选中），信息在展开行里不重复。 -->
    <div v-if="detail && readonlyHintText && !canEdit" class="readonly-hint">
      {{ readonlyHintText }}
    </div>


    <!-- Phase 154 第 2 批：附件预览弹窗与「材料附件」弹窗**整体删除** ——
         附件挂载下线后，文件材料的正文由本行的「预览 / 下载」直接读取
         （`GET /archive-entries/{id}/material-file`），不再有第二个入口。 -->

    <!-- Phase 240：「新增材料」弹窗（新建空白材料·绑表）随入口一起下线。 -->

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

/* Phase 105 §三/§五：头部动作区。
   Phase 240：`+ 新增材料 / 上传文件` 入口下线后，这里只剩「下载空白表模板」；
   容器保留是为了就地右对齐（`justify-content` 由 `.material-header` 控制）。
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

/* Phase 234：只读态说明条 —— 与「修改中」提示同一条视觉节奏。 */
.readonly-alert {
  margin-bottom: 8px;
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

/* Phase 256：当前材料的「填入的信息 + 佐证材料」表（成员确认状态已移到概览页签）。 */
.material-content-block {
  margin-top: 16px;
}

.material-content-title {
  font-weight: 600;
  margin-bottom: 8px;
}
</style>
