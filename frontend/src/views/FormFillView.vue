<script setup lang="ts">
/**
 * 在线填报页（Phase 19/21；Phase 22 打磨：未保存保护 / Ctrl+S）。
 *
 * 教师从任务项「在线填报」进入；审核人可经同一页面只读查看。
 * 保存草稿（宽松校验）→ 提交审核（严格校验 + 复用任务项提交闭环，提交 ≠ 完成）。
 *
 * **Phase 129（DR-008）**：归档件改为「**按当前内容渲染的视图**」——
 * 「预览 / 下载」由后端**即时渲染**（Redis 缓存 + 并发闸），**提交与审核都不再产生
 * PDF 文件**；本页只提供预览 / 下载，不再有「生成归档 PDF」按钮。
 * 存量固定快照成果**默认与当前内容一起列出**（Phase 254：原来的「查看历史成果」开关已去掉）。
 *
 * **Phase 154 §2.2**：附件区块整体下线 —— 本页只填报表格字段。
 *
 * 防丢保护：内容变更后（dirty）离开页面/关闭标签页前拦截确认；
 * Ctrl+S / Cmd+S 快捷保存。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import FormRenderer from '@/components/FormRenderer.vue'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import {
  downloadFormPdf,
  downloadFormPdfRendered,
  fetchFormPdfBlob,
  getFormInstance,
  importPdfRows,
  importWordRows,
  listFormPdfs,
  saveFormDraft,
  type FormInstance,
  type FormPdfViewRecord,
  type WordImportResult,
} from '@/api/forms'
import { submitTaskItem } from '@/api/admin'
// Phase 73 补丁：维护档案的「提交」直接打材料维度接口（entry_id 由实例下发）
import {
  deleteArchiveEntry,
  getArchiveEntry,
  type ArchiveEntryDetail,
} from '@/api/archiveEntries'
import { fetchMyReviewers } from '@/api/business'
import { formatAttachmentSize } from '@/utils/attachment'
import { TERM_OPTIONS } from '@/utils/taskStatus'
import { readonlyHint } from '@/utils/formReadonlyReason'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { defineRealtimeQuery, uniqueQueryKey } from '@/utils/realtimeQueries'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
/** Phase 156：预览统一走全局弹窗（`MainLayout` 挂的唯一实例）。 */
const pdfPreview = usePdfPreview()
const loading = ref(false)
const saving = ref(false)
// Phase 129：归档件按**当前内容**即时渲染 → 预览 / 下载各自 loading + 防连点
const previewing = ref(false)
/** Phase 254：历史成果**默认一起显示**（原来的「查看历史成果」开关已去掉）。 */
const includeHistory = ref(true)
const instance = ref<FormInstance | null>(null)
const formRendererRef = ref<{ flushRichFields?: () => void } | null>(null)
const content = ref<Record<string, unknown>>({})
const error = ref('')
const pdfs = ref<FormPdfViewRecord[]>([])

/*
 * Phase 154 §2.2：**附件区块已整体下线**。
 *
 * 产品模型只有两类材料：
 *   - 在线表格材料：只有表格字段（不再有「任务附件」）；
 *   - 文件材料：一份材料 = 一个文件（在材料清单里上传 / 预览 / 下载，不在填报页）。
 *
 * 因此这里不再有 `attachmentSections` / `attachmentFields` / 上传删除附件的方法，
 * 也不再订阅 `listFormAttachments`。原表 attachment 字段已退役（`FormRenderer` 不再渲染），
 * 后端对应的附件接口已一并下线；文件改走材料清单的「上传文件建材料」。
 */

const instanceId = computed(() => Number(route.params.instanceId))
/**
 * 手工选表建档（迁移 0027）：实例自带 archive_id，代表「档案提交」通道；
 * 任务通道实例为 null。query.archive_id 仅作为旧链接的兼容兜底。
 */
const archiveEditId = computed(() => {
  if (instance.value?.archive_id) return instance.value.archive_id
  const value = route.query.archive_id
  return typeof value === 'string' && value ? Number(value) : undefined
})
const readonlyView = computed(() => route.query.review === '1')
/** 保存 / 删除材料后回到哪个页面；默认档案中心。 */
const returnPath = computed(() => {
  const value = route.query.return_path
  return typeof value === 'string' && value.startsWith('/') ? value : '/archives'
})
/**
 * 2026-10-05 建立，**Phase 73 补丁更新**：维护档案**不走审核**（没有「提交审核」），
 * 但**可以提交归档** —— 填报页现在给 [保存] + [提交] 两个按钮：
 * 「保存」只落内容版本（不出 PDF），「提交」打 `POST /archive-entries/{entry_id}/submit`
 * 生成归档 PDF（可多次提交）。
 *
 * 旧的「维护档案不能手动提交、只保存、到期由定时任务自动归档」口径**已废**。
 */
const isMaintenanceArchive = computed(() => instance.value?.archive_type === 'MAINTENANCE')
const materialDetail = ref<ArchiveEntryDetail | null>(null)
const deletingMaterial = ref(false)
const materialDeleteMode = computed(() => materialDetail.value?.delete_mode)
const canDeleteMaterial = computed(() => {
  const mode = materialDeleteMode.value
  if (mode === 'direct' || mode === 'draft_direct' || mode === 'review') return true
  if (mode === 'deny') return false
  return Boolean(materialDetail.value?.can_delete)
})

/**
 * Phase 92 §H：**一条材料 = 一张表** —— 「同一张表多开副本」的入口
 * （按钮 / 预设表弹窗 / 副本平铺 / siblings 拉取）已整体下线；
 * Phase 240 起材料清单的「+ 新增材料」也下线了 —— 一条材料就是一条，材料由系统铺。
 */
const superDirectSubmit = computed(() => authStore.profile.isSuper)
/**
 * 未保存离开提示只留给管理端（超管 / 学院 / 教研）。
 * 教师填报是正常工作过程，不再弹离开确认。
 */
const isManagement = computed(
  () =>
    authStore.profile.isSuper === true ||
    authStore.roles.includes('COLLEGE_ADMIN') ||
    authStore.roles.includes('DEPARTMENT_ADMIN'),
)

/** 审核链 v2：我提交任务项时是否存在审核人（决定按钮/文案：有→审核，无→免审直通）。 */
const hasReviewer = ref(false)

/**
 * Phase 161：`review-grants` 点名到人 —— 超管刚配 / 撤了这位教师的审核人，
 * 填报页的按钮文案（「提交审核」还是「提交」）必须跟着变，否则教师点下去才发现
 * 「免审直通」其实是送审（或反过来）。
 *
 * 本页**不在** keep-alive 白名单里（草稿状态必须每次干净重建），所以不存在
 * 「切回来还是旧文案」的问题；但停在填报页别处操作时授权变了，仍要跟着刷。
 */
const reviewersQuery = defineRealtimeQuery<boolean>(uniqueQueryKey('form-fill:my-reviewers'), {
  topics: ['review-grants'],
  ttlMs: 30_000,
  load: async () => (await fetchMyReviewers('TASK_ITEM')).has_reviewer,
  apply: (value) => {
    hasReviewer.value = value
  },
  onError: () => {
    hasReviewer.value = false
  },
})

async function loadMyReviewers(): Promise<void> {
  await reviewersQuery.refresh({ force: true })
}
/**
 * 任务通道提交按钮文案：有审核人提交审核；无审核人免审直通；超管保存并完成。
 * 档案型填报页不再使用本计算属性，统一「保存并返回」。
 */
const submitActionLabel = computed(() => {
  if (superDirectSubmit.value) return '保存并完成'
  return hasReviewer.value ? '提交审核' : '提交'
})

// ------------------------ 未保存保护 / 快捷保存 -------------------------- //
const initialSnapshot = ref('')
const lastSavedAt = ref('')

/** dirty = 当前内容与最近一次加载/保存的快照不一致。 */
const isDirty = computed(
  () => instance.value?.editable === true && JSON.stringify(content.value) !== initialSnapshot.value,
)

function markContentBaseline(): void {
  initialSnapshot.value = JSON.stringify(content.value)
}

function markSaved(): void {
  markContentBaseline()
  lastSavedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

/** 仅管理端需要离开保护；教师填报不弹未保存确认。 */
const shouldGuardUnsavedExit = computed(() => isManagement.value && isDirty.value)

function handleKeydown(event: KeyboardEvent): void {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault()
    if (instance.value?.editable) void onSaveDraft()
  }
}

function handleBeforeUnload(event: BeforeUnloadEvent): void {
  formRendererRef.value?.flushRichFields?.()
  if (shouldGuardUnsavedExit.value) {
    event.preventDefault()
    event.returnValue = ''
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('beforeunload', handleBeforeUnload)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('beforeunload', handleBeforeUnload)
  // Phase 161：本页虽不在 keep-alive 里，查询仍要显式释放 —— 否则注册表会一直攥着
  // 这个已卸载组件的 ref 与闭包（事件来了往死组件里写数据）。
  reviewersQuery.dispose()
})

/** 保存并返回的定向跳转不走退出确认，仅当次路由跳转生效。 */
let skipExitGuard = false

onBeforeRouteLeave(async () => {
  await flushRichFields()
  if (skipExitGuard || !shouldGuardUnsavedExit.value) return true
  try {
    await ElMessageBox.confirm(
      '当前填写内容尚未保存，离开前要怎么处理？',
      '有未保存的修改',
      {
        type: 'warning',
        distinguishCancelAndClose: true,
        confirmButtonText: '保存并返回',
        cancelButtonText: '放弃修改',
      },
    )
  } catch (action) {
    if (action === 'cancel') return true
    return false
  }
  try {
    await performSaveDraft()
    skipExitGuard = true
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
    return false
  }
})

const termLabel = computed(() => {
  const term = instance.value?.term ?? 0
  return TERM_OPTIONS.find((opt) => opt.value === term)?.label ?? '全学年'
})

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const data = await getFormInstance(instanceId.value)
    if (readonlyView.value) data.editable = false
    instance.value = data
    content.value = (data.content ?? {}) as Record<string, unknown>
    // 打开页面只建立“已加载”基线，不显示“已保存于当前时间”。
    markContentBaseline()
    await reloadPdfs()
    await loadMaterialDetail()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '加载填报内容失败'
  } finally {
    loading.value = false
  }
}

/* ------------------------- 上传 Word / PDF 导入（2026-12-21 / 2026-12-22） ------------------------- */
const wordInputRef = ref<HTMLInputElement | null>(null)
const pdfInputRef = ref<HTMLInputElement | null>(null)
const importingWord = ref(false)
const importingPdf = ref(false)
const wordImportVisible = ref(false)
const wordImportResult = ref<WordImportResult | null>(null)
const importSource = ref<'word' | 'pdf'>('word')
const importDialogTitle = computed(() =>
  importSource.value === 'pdf' ? '从 PDF 导入' : '从 Word 导入',
)
const importSourceLabel = computed(() => (importSource.value === 'pdf' ? 'PDF' : 'Word'))

/** 行表（重复表 / 学期表）才支持整表导入。 */
const isRowTableForm = computed(() => {
  const type = instance.value?.form.form_type
  return type === 'repeating' || type === 'semester_table'
})
/** 仅可编辑的行表显示「上传 Word / PDF 导入」。 */
const canImportWord = computed(
  () => !readonlyView.value && instance.value?.editable === true && isRowTableForm.value,
)
const currentRowCount = computed(() => {
  const rows = content.value.rows
  return Array.isArray(rows) ? rows.length : 0
})

function pickWordFile(): void {
  wordInputRef.value?.click()
}

function pickPdfFile(): void {
  pdfInputRef.value?.click()
}

/**
 * 选文件 → 后端解析（只解析不写库）→ 弹确认框。
 * 后端返回的 rows 由 `applyWordImport` 并入 `content.rows`，之后仍走「保存」流程。
 */
async function onWordFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  const id = instance.value?.id
  if (!file || !id) return
  if (!file.name.toLowerCase().endsWith('.docx')) {
    ElMessage.warning('.doc 请先在 Word 中「另存为」.docx 再上传')
    return
  }
  importSource.value = 'word'
  importingWord.value = true
  try {
    wordImportResult.value = await importWordRows(id, file)
    wordImportVisible.value = true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : 'Word 解析失败')
  } finally {
    importingWord.value = false
  }
}

/** 选 PDF → 后端解析（只解析不写库）→ 弹确认框；与 Word 共用确认与合并逻辑。 */
async function onPdfFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  const id = instance.value?.id
  if (!file || !id) return
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    ElMessage.warning('请选择 .pdf 文件')
    return
  }
  importSource.value = 'pdf'
  importingPdf.value = true
  try {
    wordImportResult.value = await importPdfRows(id, file)
    wordImportVisible.value = true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : 'PDF 解析失败')
  } finally {
    importingPdf.value = false
  }
}

/** 把解析结果并入表格：`replace` 覆盖现有行，`append` 追加到末尾。 */
function applyWordImport(mode: 'append' | 'replace'): void {
  const result = wordImportResult.value
  if (!result) return
  const existing = Array.isArray(content.value.rows)
    ? (content.value.rows as Record<string, unknown>[])
    : []
  const nextRows = mode === 'append' ? [...existing, ...result.rows] : [...result.rows]
  content.value = { ...content.value, rows: nextRows }
  wordImportVisible.value = false
  wordImportResult.value = null
  ElMessage.success(`已导入 ${result.total} 行，请点击保存`)
}

/** 读取当前材料详情，供后端能力位判删除入口。 */
async function loadMaterialDetail(): Promise<void> {
  const entryId = instance.value?.entry_id
  if (!entryId) {
    materialDetail.value = null
    return
  }
  try {
    materialDetail.value = await getArchiveEntry(entryId)
  } catch {
    materialDetail.value = null
  }
}

/** Phase 99：填报页内删除当前材料（能力位仍由后端下发，前端只读）。 */
async function onDeleteMaterial(): Promise<void> {
  const entryId = instance.value?.entry_id
  if (!entryId || !canDeleteMaterial.value) return
  const reviewMode = materialDeleteMode.value === 'review'
  try {
    await ElMessageBox.confirm(
      reviewMode
        ? '确认删除这份材料？该删除进入档案级审核，审核通过后才真正删除；审核退回则恢复到删除前状态。'
        : '确认删除这份材料？删除后不可恢复，内容版本、附件、表格实例和归档 PDF 会一并清理。',
      '删除材料',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  deletingMaterial.value = true
  try {
    const result = await deleteArchiveEntry(entryId)
    if (result.cancelled || result.pending) {
      ElMessage.success('已登记待删，审核通过后才会真正删除')
    } else {
      ElMessage.success('材料已删除')
    }
    // v3 §1.1（B 档：告知，不二次确认）：接棒真发生 → 告知转给了哪份材料
    if (result.transferred_to) {
      ElMessage.info(
        `关联维护配置已转至「${result.transferred_to.title || '另一份材料'}」`,
      )
    }
    backToDetailOrTaskCenter()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除材料失败')
  } finally {
    deletingMaterial.value = false
  }
}

async function reloadPdfs(): Promise<void> {
  try {
    pdfs.value = await listFormPdfs(instanceId.value, includeHistory.value)
  } catch {
    pdfs.value = []
  }
}

/* 归档 PDF 表分页（Phase 264）：超过 20 条（含历史成果）才出现。 */
const pdfsPage = ref(1)
const { pageSize: pdfPageSize } = useTablePageSize()
const pagePdfs = computed(() => slicePage(pdfs.value, pdfsPage.value, pdfPageSize.value))
watch(
  () => pdfs.value.length,
  (total) => {
    pdfsPage.value = clampPage(pdfsPage.value, total, pdfPageSize.value)
  },
)

/** 当前内容视图项（虚拟）—— 下载文件名取它。 */
const currentPdfFileName = computed(
  () => pdfs.value.find((row) => row.virtual)?.file_name || '归档件.pdf',
)

/**
 * 预览归档件（Phase 129 → **Phase 156**）：后端**按当前内容即时渲染**（首次约 5s，
 * 命中缓存毫秒返回），结果在**页面内弹窗**打开，不再新开标签。
 *
 * `previewing` 只防连点（重复点会叠出多条 soffice 渲染），渲染进度由弹窗 loading 表达。
 */
async function onPreviewPdf(): Promise<void> {
  if (previewing.value) return
  previewing.value = true
  try {
    // `await`：`previewing` 在 finally 复位，若 `void` 掉则取数期间防连点失效
    await pdfPreview.openPdfPreview({
      title: currentPdfFileName.value,
      load: () => fetchFormPdfBlob(instanceId.value),
      download: () => downloadFormPdfRendered(instanceId.value, currentPdfFileName.value),
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '预览归档 PDF 失败')
  } finally {
    previewing.value = false
  }
}

/** 行内下载：虚拟视图项走即时渲染；存量成果走原直链。 */
async function onDownloadPdf(record: FormPdfViewRecord): Promise<void> {
  try {
    if (record.virtual) {
      await downloadFormPdfRendered(instanceId.value, record.file_name)
    } else {
      await downloadFormPdf(record)
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '下载失败')
  }
}

function formatPdfTime(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

/**
 * 内容是否为空（Phase 23 A2）。
 *
 * 原判据取 `instance.content`（打开页面时的快照）——FormRenderer 每次编辑都会 emit 全新对象，
 * 快照永远停在首次值（首次填报为 null），导致"填了也说没填"，必须刷新页面才能提交。
 * 现在一律以当前编辑值 `content` 为准，并按表单结构分别判定（行表 / 矩阵 / 平铺）。
 */
function isContentEmpty(value: Record<string, unknown> | null): boolean {
  if (!value || Object.keys(value).length === 0) return true
  const rows = value.rows
  if (Array.isArray(rows)) return rows.length === 0
  const cells = value.cells
  if (cells && typeof cells === 'object') {
    return Object.values(cells as Record<string, unknown>).every(
      (v) => v === null || v === undefined || v === '',
    )
  }
  return Object.values(value).every((v) => {
    if (Array.isArray(v)) return v.length === 0
    return v === null || v === undefined || v === ''
  })
}

/**
 * 落盘保存（**失败即抛**）。
 *
 * `onSaveDraft` / `onSaveAndReturn` 共用本段；保存失败必须中断后续返回。
 */
async function performSaveDraft(): Promise<void> {
  if (!instance.value) return
  const result = await saveFormDraft(instance.value.id, content.value, archiveEditId.value)
  // 回写：保存后快照同步，避免"先存草稿再提交"被旧快照误拦
  instance.value.content = { ...content.value }
  markSaved()
  // Phase 64：维护档案「保存」= **新增一个内容版本**，提示带上版本号。
  if (isMaintenanceArchive.value && result?.revision_no) {
    ElMessage.success(`已保存，生成 v${result.revision_no}`)
  } else if (isMaintenanceArchive.value) {
    ElMessage.success('已保存')
  } else {
    ElMessage.success('已保存草稿')
  }
}

/** 强制把富文本编辑器当前值同步进 content，再做 dirty 判断。 */
async function flushRichFields(): Promise<void> {
  formRendererRef.value?.flushRichFields?.()
  await nextTick()
}

async function onSaveDraft(): Promise<void> {
  if (!instance.value) return
  await flushRichFields()
  saving.value = true
  try {
    await performSaveDraft()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

/**
 * 档案型填报页统一动作：保存后返回档案详情。
 *
 * 有未保存改动 → 先 `performSaveDraft()` 落草稿（**失败即中断**，不跳转）；
 * 无改动 → 直接回详情。提交、审核、废弃均在档案详情页完成。
 */
async function onSaveAndReturn(): Promise<void> {
  await flushRichFields()
  if (isDirty.value) {
    saving.value = true
    try {
      await performSaveDraft()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '保存失败')
      return
    } finally {
      saving.value = false
    }
  }
  skipExitGuard = true
  backToDetailOrTaskCenter()
}

async function onSubmit(): Promise<void> {
  if (!instance.value) return
  await flushRichFields()
  // Phase 154 §2.2：附件区块已下线 → 提交前置只看表格内容（文件材料在材料清单里上传）。
  if (isContentEmpty(content.value)) {
    ElMessage.warning('请先填写内容再提交')
    return
  }
  try {
    if (superDirectSubmit.value) {
      await ElMessageBox.confirm(
        '确认保存修改并直接完成？超级管理员提交不进入审核流程。',
        '保存并完成',
        { type: 'warning' },
      )
    } else if (hasReviewer.value) {
      await ElMessageBox.confirm(
        '提交后将进入审核流程，内容锁定，审核通过前不可修改。确认提交？',
        '提交审核',
        { type: 'warning' },
      )
    } else {
      await ElMessageBox.confirm(
        '当前未配置审核授权，提交后直接完成并走成果归档（免审直通）。确认提交？',
        '提交',
        { type: 'warning' },
      )
    }
  } catch {
    return
  }
  saving.value = true
  try {
    await saveFormDraft(instance.value.id, content.value)
    instance.value.content = { ...content.value }
    markSaved()
    const taskItemId = instance.value.task_item_id
    if (!taskItemId) {
      notifyError('该在线表格未关联任务项，无法提交；请联系管理员')
      return
    }
    await submitTaskItem(taskItemId)
    ElMessage.success(
      superDirectSubmit.value
        ? '已保存并直接完成'
        : hasReviewer.value
          ? '已提交，等待审核（提交 ≠ 完成，审核通过才计入完成率）'
          : '当前无审核人，已直接提交并完成（提交 ≠ 完成）',
    )
    await router.push('/task-center')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '提交失败')
  } finally {
    saving.value = false
  }
}
function backToDetailOrTaskCenter(): void {
  const archiveId = archiveEditId.value
  if (!archiveId) {
    void router.push('/task-center')
    return
  }
  const [path, search = ''] = returnPath.value.split('?')
  const params = new URLSearchParams(search)
  params.set('archive_id', String(archiveId))
  const returnTab = route.query.return_tab
  if (typeof returnTab === 'string' && returnTab) {
    // /archives 的 tab 是档案详情页签；其它宿主（项目中心）的 tab 是页面页签，
    // 详情页签另用 detail_tab，避免把 my-maintenance 覆盖掉。
    params.set(path === '/archives' ? 'tab' : 'detail_tab', returnTab)
  }
  void router.push({ path, query: Object.fromEntries(params.entries()) })
}

onMounted(() => {
  // Phase 161：查询在 setup 已注册（review-grants 订阅已就位），这里才发首屏请求
  reviewersQuery.activate()
  void load()
  void loadMyReviewers()
})

watch(instanceId, () => {
  void load()
})
</script>

<template>
  <div class="tams-page tams-simsun" v-loading="loading">
    <el-alert v-if="error" type="error" :title="error" show-icon :closable="false" />

    <el-card v-if="instance" shadow="never" class="tams-card">
      <template #header>
        <div class="head-row">
          <span>
            表{{ instance.form.form_no }} {{ instance.form.name }}
            <el-tag size="small" type="info" style="margin-left: 8px">
              {{ instance.year }}学年 · {{ termLabel }}
            </el-tag>
            <el-tag size="small" :type="instance.editable ? 'success' : 'info'" style="margin-left: 4px">
              {{ readonlyView ? '查看填报' : instance.editable ? '可编辑' : '只读' }}
            </el-tag>
          </span>
          <el-button link size="small" @click="backToDetailOrTaskCenter">
            {{ archiveEditId ? '返回详情' : '返回任务中心' }}
          </el-button>
        </div>
      </template>

      <!-- 2026-12-21：重复表整表导入 —— 上传 .docx / .pdf，后端按表头匹配字段 label 解析行数据 -->
      <div v-if="canImportWord" class="word-import-bar">
        <el-button
          size="small"
          plain
          type="primary"
          :loading="importingWord"
          @click="pickWordFile"
        >
          上传 Word 导入
        </el-button>
        <el-button
          size="small"
          plain
          type="primary"
          :loading="importingPdf"
          @click="pickPdfFile"
        >
          上传 PDF 导入
        </el-button>
        <input
          ref="wordInputRef"
          type="file"
          accept=".docx"
          class="word-import-input"
          @change="onWordFileChange"
        />
        <input
          ref="pdfInputRef"
          type="file"
          accept=".pdf,application/pdf"
          class="word-import-input"
          @change="onPdfFileChange"
        />
      </div>

      <FormRenderer
        ref="formRendererRef"
        v-model="content"
        :fields="instance.fields"
        :form-type="instance.form.form_type"
        :editable="instance.editable"
        :instance-id="instanceId"
      />

    </el-card>

    <!-- 2026-10-05（需求）：操作按钮统一放在**所有表的最下方**，一次提交把新添的表一起提交 -->
    <div v-if="!readonlyView && instance" class="actions">
      <el-button
        v-if="canDeleteMaterial"
        link
        type="danger"
        :loading="deletingMaterial"
        :disabled="deletingMaterial"
        @click="onDeleteMaterial"
      >
        删除这份材料
      </el-button>
      <!-- 状态类提示（已保存 / 未保存 / 只读原因）留在左侧；按钮一律靠右（Phase 254） -->
      <span v-if="lastSavedAt" class="hint">已保存于 {{ lastSavedAt }}</span>
      <span v-if="isDirty" class="dirty-mark">● 有未保存的修改（Ctrl+S 保存）</span>
      <span v-if="!instance.editable" class="hint">
        <!-- Phase 71：只读原因由后端下发（readonly_reason），前端只渲染不推断 -->
        {{ readonlyHint(instance.readonly_reason) ?? '当前状态不允许编辑。' }}
      </span>
      <span class="actions-spacer" />
      <template v-if="archiveEditId">
        <!-- Phase 254：灰色解释句已删（用户口径「灰色的解释性文字都去掉」）——
             口径不变：填报页只落草稿，提交 / 审核 / 废弃都在详情页做。 -->
        <el-button
          type="primary"
          :disabled="!instance.editable || saving"
          :loading="saving"
          @click="onSaveAndReturn"
        >
          保存并返回
        </el-button>
      </template>
      <template v-else>
        <el-button
          :disabled="!instance.editable || saving"
          :loading="saving"
          @click="onSaveDraft"
        >
          保存草稿
        </el-button>
        <el-button
          v-if="instance.can_submit !== false"
          type="primary"
          :disabled="!instance.editable"
          :loading="saving"
          @click="onSubmit"
        >
          {{ submitActionLabel }}
        </el-button>
      </template>
    </div>

    <!-- Phase 154 §2.2：**「附件」区块已删除** —— 材料二分为「在线表格材料 / 文件材料」，
         填报页只保留表格字段；文件材料在材料清单里传一个文件，不在这里挂附件。 -->

    <el-card v-if="instance" shadow="never" class="tams-card">
      <template #header>
        <div class="head-row">
          <span>归档 PDF</span>
        </div>
      </template>
      <el-table v-if="pdfs.length > 0" :data="pagePdfs" size="small">
        <el-table-column label="来源" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.virtual" type="success" size="small">当前内容</el-tag>
            <el-tag v-else type="info" size="small">历史成果</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="PDF 编号" width="180">
          <template #default="{ row }">{{ row.pdf_no || '—' }}</template>
        </el-table-column>
        <el-table-column prop="file_name" label="文件名" min-width="240" show-overflow-tooltip />
        <el-table-column label="大小" width="100">
          <template #default="{ row }">
            {{ row.file_size ? formatAttachmentSize(row.file_size) : '—' }}
          </template>
        </el-table-column>
        <el-table-column label="生成时间" width="180">
          <template #default="{ row }">
            {{ row.generated_at ? formatPdfTime(row.generated_at) : '—' }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="130" fixed="right">
          <template #default="{ row }">
            <!-- Phase 254：预览从卡片头挪进「操作」列。只有「当前内容」那行能预览
                 （它= 按当前内容即时渲染）；历史成果是固定快照，后端只提供下载。 -->
            <el-button
              v-if="row.virtual"
              link
              type="primary"
              :loading="previewing"
              :disabled="previewing"
              @click="onPreviewPdf"
            >
              预览
            </el-button>
            <el-button link type="primary" @click="onDownloadPdf(row)">下载</el-button>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="pdfsPage" :total="pdfs.length" />
    </el-card>

    <!-- 2026-12-21 / 2026-12-22：Word / PDF 导入确认框（表单类弹窗：禁止点遮罩关闭） -->
    <el-dialog
      v-model="wordImportVisible"
      :title="importDialogTitle"
      width="520px"
      :close-on-click-modal="false"
      append-to-body
    >
      <template v-if="wordImportResult">
        <p class="word-import-line">
          解析到 <strong>{{ wordImportResult.total }}</strong> 行数据；当前表格已有
          {{ currentRowCount }} 行。
        </p>
        <p class="word-import-line">
          匹配列：{{ wordImportResult.columns.map((col) => col.label).join('、') }}
        </p>
        <p v-if="wordImportResult.unmatched_headers.length" class="word-import-warn">
          {{ importSourceLabel }} 中未匹配的列：{{ wordImportResult.unmatched_headers.join('、') }}
        </p>
        <p v-if="wordImportResult.missing_fields.length" class="word-import-warn">
          表单中 {{ importSourceLabel }} 未提供的字段：{{
            wordImportResult.missing_fields.map((item) => item.label).join('、')
          }}
        </p>
      </template>
      <template #footer>
        <el-button @click="wordImportVisible = false">取消</el-button>
        <el-button @click="applyWordImport('append')">追加到末尾</el-button>
        <el-button type="primary" @click="applyWordImport('replace')">替换现有内容</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.actions {
  margin-top: 16px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

/* Phase 254：按钮靠右 —— 左侧留状态提示，中间留白把动作推到右边缘 */
.actions-spacer {
  flex: 1 1 auto;
}

.dirty-mark {
  font-size: 12px;
  color: #e6a23c;
}

.hint {
  font-size: 12px;
  color: #909399;
}

/* 2026-12-21：Word 导入 —— 按钮放在表格上方右侧，input 隐藏由按钮触发 */
.word-import-bar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}

.word-import-input {
  display: none;
}

.word-import-line {
  margin: 0 0 8px;
  font-size: 13px;
}

.word-import-warn {
  margin: 0 0 8px;
  font-size: 12px;
  color: #e6a23c;
}
</style>
