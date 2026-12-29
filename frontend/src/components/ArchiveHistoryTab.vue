<script setup lang="ts">
/**
 * 档案详情「历史版本」页签（Phase 66 起）。
 *
 * Phase 93 §4：**按档案类型分流数据源** ——
 * ```text
 * MAINTENANCE  archive_revision（**材料维度**）→ 预览 = 按该版本内容渲染 PDF
 * PROJECT      archive_revision（**档案级**，maintenance_item_id=NULL）→ 同上
 *              （聚合内容 `{ "<instance_id>": {…} }` 按实例分段后合并成一份 PDF）
 * ```
 * 按钮**置灰条件必须与数据源一致**（`has_content`），失败一律 `notifyError` 透出后端文案。
 *
 * **Phase 134**：预览从「拉该版本内容 → 字段级两列渲染（弹窗）」改为
 * 「`GET /archive-forms/revisions/{id}/pdf/render` → Blob → 新标签内联打开」——
 * 与「当前内容预览」（Phase 129）**同一条读路径、同一种交互**：表格型内容不再被 JSON
 * 化成一坨（老渲染器只认扁平 `{key: value}`，`{"rows":[…]}` 整段塞进一格）。
 * 字段级预览弹窗随之**整块退役**（核对差异请用材料组的「内容版本对比」，Phase 201 起为
 * 两份内容快照的 PDF 并排，不再是字段差异表）。
 * ⚠️ 项目档案的**文件版本**（`archive_version`）归**材料清单**展开行的「归档文件」块
 * （Phase 105 §三「归档文件」页签退役；`ArchiveOutcomeTab.vue` **已删除**），
 * 与**内容版本**是两条并存的链，**不在本页签内合并**。
 *
 * 展示的是**内容快照**（`archive_revision`）：保存 / 提交 / 回退 / 附件变更各生成一条，
 * **历史全部保留**，「回退」是**新增**一条版本而不是覆盖。
 * 与档案的**文件 / PDF 版本**（材料清单的「归档文件」块）是两个维度，不合并。
 *
 * Phase 75 §2.5（`docs/phase75-maintenance-detail-v2.md`）：
 * - **按材料分组**展示版本（材料名 + `v1/v2/v3…`），不再是全档案一条平铺列表；
 * - **新增「删除记录」**：删掉一条**非当前版本**的 revision
 *   （`DELETE /archive-entries/{entry_id}/revisions/{revision_id}`，连同该版本的归档 PDF / 文件一起删，
 *   **不可恢复**）；**当前版本不出现删除按钮** —— 要删它请先回退到别的版本；
 * - **删除权限 = 材料删除口径**：读**逐材料**能力位 `can_delete`
 *   （未归档 → 本人 / 管理员；已归档 → 教研 / 学院 / 超管）。前端不重算规则；
 * - **数据来源**：材料清单 `GET /archives/{id}/entries`（拿材料名 + 能力位）
 *   + 逐材料 `GET /archive-entries/{entry_id}/revisions`（前端分组）—— 后端**无需**新增端点；
 * - 版本**对比**改为**材料内**对比（跨材料字段不同，对比无意义）。
 *
 * **Phase 89（`docs/phase89-history-show-recent-5.md`）**：每组**默认只显示最近 5 条**
 * （组头「共 N 个版本」；`N > 5` 时组尾「查看更多（N-5）」→ 展开该组全部 → 可「收起」）。
 * 展开后仍能看到全部历史，不因折叠而删除版本；
 * 展开状态**按分组 key** 记录，切材料 / 换档案不串，每次重新加载回到 5 条。
 *
 * **Phase 201（`docs/phase201-history-content-version-pdf-compare.md`）**：材料内对比
 * **只认内容版本** —— 每组底部「内容版本对比：\[A\] ↔ \[B\] \[对比\]」，选中两个
 * `archive_revision` 后各自渲染 PDF 并排（`RevisionPdfCompareDialog`）。
 * Phase 197 的**文件版本**对比 / 「管理文件版本」（预览 / 下载 / 删除 / 转换重试）**整块下线**：
 * `archive_version` 那条链不再出现在本页签，也不再接收文件版本的两个 prop
 * （文件版本元数据列表 / 删除档位）。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  deleteEntryRevision,
  deleteArchiveRevision,
  listArchiveEntries,
  listArchiveRevisions,
  listEntryRevisions,
  restoreEntryRevision,
  restoreArchiveRevision,
  type ArchiveEntry,
  type ArchiveEntryRevision,
  type ArchiveRevisionRow,
} from '@/api/archiveEntries'
import { fetchRevisionPdfBlob } from '@/api/forms'
import { entryRevisionTypeLabel } from '@/utils/entryContent'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { notifyError } from '@/utils/notify'
import RevisionPdfCompareDialog from '@/components/RevisionPdfCompareDialog.vue'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import { useClientTableSort } from '@/composables/useTableSort'

/** Phase 156：预览统一走全局弹窗（`MainLayout` 挂的唯一实例）。 */
const pdfPreview = usePdfPreview()

const props = defineProps<{
  archiveId: number | null
  /**
   * Phase 93 §4：档案类型 → 决定**历史数据源**（两者都是 `archive_revision`，粒度不同）。
   * `PROJECT` 走**档案级**版本（`maintenance_item_id = NULL`，聚合内容）；
   * 其余（含 `null` / 未传）沿用维护档案口径（**材料维度**内容快照）。
   */
  archiveType?: string | null
  /** 档案编号。 */
  archiveNo?: string | null
  /** 外部刷新信号。 */
  refreshToken?: number
  /** 管理端历史：只显示最终提交 / 审核通过 / 回退 / 附件变更，不显示草稿保存。 */
  management?: boolean
}>()

const emit = defineEmits<{ changed: [] }>()

interface MaterialGroup {
  entry_id: number
  title: string
  canRestore: boolean
  canDelete: boolean
  revisions: ArchiveEntryRevision[]
}

const loading = ref(false)
const restoring = ref(false)
/**
 * 正在渲染 PDF 的版本（Phase 134）—— 行级 loading + **防连点**。
 *
 * key：材料版本 `entry-revision:<revision_id>`；档案级版本 `archive-revision:<revision_id>`。
 * 首次渲染约 5s（含 soffice 转换），不防连点会叠出一串 soffice。
 */
const previewingKeys = ref<string[]>([])
/** 材料清单（材料名 + 逐材料能力位）。 */
const materials = ref<ArchiveEntry[]>([])
/** 全部材料的版本（平铺；渲染时按材料分组）。 */
const revisions = ref<ArchiveEntryRevision[]>([])
/** 展开的材料（默认全展开）。 */
const openNames = ref<Array<string | number>>([])

/**
 * 每个材料组的 A/B 选择（`entry_id → { a, b }`）—— 内容版本对比用（Phase 201）。
 *
 * ⚠️ 必须声明在 `load()` **之前**：`load()` 由 `immediate` 的 watch 在 setup 期就调用，
 * 声明在后面会撞 TDZ（`Cannot access 'comparePicks' before initialization`）。
 * 默认 A = 最新内容版本、B = 第二新；`load()` 里重建，不残留已删除的版本 id。
 */
const comparePicks = ref<Record<number, { a: number | null; b: number | null }>>({})

/* -------------------- Phase 89：只显示最近 5 条 + 查看更多 -------------------- */

/**
 * 每组**默认只展示最近 5 条**版本。
 *
 * ⚠️ 只做**展示折叠** —— 不物理删版本、不改接口、不改分组口径（Phase 89 §1 决策 3）。
 */
const RECENT_LIMIT = 5

/**
 * 已展开的组（值 = 分组 key：材料组 `entry:<材料 id>`；项目档案档案级版本列表 `archive-revisions`）。
 *
 * **按分组 key 记录** → 切材料 / 换档案不串；`load()` 里清空 → 每次打开回到「只显示 5 条」
 * （Phase 89 §5：不做状态持久化）。
 */
const expandedKeys = ref<string[]>([])

function groupKeyOf(entryId: number): string {
  return `entry:${entryId}`
}

function isExpanded(key: string): boolean {
  return expandedKeys.value.includes(key)
}

function toggleExpanded(key: string): void {
  expandedKeys.value = isExpanded(key)
    ? expandedKeys.value.filter((item) => item !== key)
    : [...expandedKeys.value, key]
}

/** 某材料组**当前应展示**的版本（未展开 = 最近 5 条；组内已按版本号倒序）。 */
function visibleRevisions(group: MaterialGroup): ArchiveEntryRevision[] {
  return isExpanded(groupKeyOf(group.entry_id))
    ? group.revisions
    : group.revisions.slice(0, RECENT_LIMIT)
}

/** 2026-12-22：展开后的材料版本表同样分页（每组各自一页）。 */
const revisionGroupPages = reactive<Record<number, number>>({})
function pagedRevisions(group: MaterialGroup): ArchiveEntryRevision[] {
  const rows = visibleRevisions(group)
  const page = clampPage(revisionGroupPages[group.entry_id] ?? 1, rows.length, legacyPageSize.value)
  return slicePage(rows, page, legacyPageSize.value)
}

/** 某材料组被折叠掉的条数（`0` = 不显示「查看更多」）。 */
function hiddenCount(group: MaterialGroup): number {
  return Math.max(group.revisions.length - RECENT_LIMIT, 0)
}

/* --------------------- Phase 93 §4：项目档案（档案级内容版本） --------------------- */

/**
 * 项目档案的「历史记录」= **档案级内容版本**（`maintenance_item_id IS NULL` 的
 * `archive_revision`），与维护档案**同一套语义、同一个渲染**；预览不再走 preview-ticket。
 *
 * 数据源：`GET /archives/{id}/archive-revisions`（回退 / 删除能力位随行）+ 材料清单。
 */
const isProject = computed(() => props.archiveType === 'PROJECT')
const archiveRevisions = ref<ArchiveRevisionRow[]>([])
const canRestoreArchive = ref(false)
const canDeleteArchive = ref(false)
/** 项目档案的版本列表同样**只显示最近 5 条**（展开 key 固定为 `archive-revisions`）。 */
const ARCHIVE_REVISIONS_KEY = 'archive-revisions'
const visibleArchiveRevisions = computed<ArchiveRevisionRow[]>(() => {
  const rows = props.management
    ? archiveRevisions.value.filter((row) => row.change_type !== 'save')
    : archiveRevisions.value
  return isExpanded(ARCHIVE_REVISIONS_KEY) ? rows : rows.slice(0, RECENT_LIMIT)
})

/* 整档记录分页（Phase 264）：每页 20 行，与全站同一套 TablePager。
   Phase 348：列头排序作用于全量 visibleArchiveRevisions，再分页切片。 */
const { onSortChange: onArchiveRevisionSortChange, sortedRows: sortedArchiveRevisions } =
  useClientTableSort<ArchiveRevisionRow>(visibleArchiveRevisions)
const legacyPage = ref(1)
const { pageSize: legacyPageSize } = useTablePageSize()
const pagedArchiveRevisions = computed(() =>
  slicePage(sortedArchiveRevisions.value, legacyPage.value, legacyPageSize.value),
)
watch(
  () => visibleArchiveRevisions.value.length,
  (total) => {
    legacyPage.value = clampPage(legacyPage.value, total, legacyPageSize.value)
  },
)

const hiddenArchiveRevisionCount = computed(() =>
  Math.max(archiveRevisions.value.length - RECENT_LIMIT, 0),
)
/** 拉项目档案的档案级内容版本（版本号倒序，历史全留）+ 材料清单。 */
async function loadArchiveRevisions(archiveId: number): Promise<void> {
  const [result, mats] = await Promise.all([
    listArchiveRevisions(archiveId),
    listArchiveEntries(archiveId),
  ])
  archiveRevisions.value = result.items
  canRestoreArchive.value = result.can_restore
  canDeleteArchive.value = result.can_delete
  materials.value = mats
}

/** 行级渲染键（两类版本各一套命名空间，互不影响）。 */
function previewKey(row: { revision_id: number }, scope: 'entry' | 'archive'): string {
  return `${scope}-revision:${row.revision_id}`
}

/** 该行是否正在渲染 PDF（行级 loading）。 */
function isPreviewing(key: string): boolean {
  return previewingKeys.value.includes(key)
}

/**
 * 预览某个历史版本：**按该版本的内容快照实时渲染 PDF**（Phase 134 → Phase 156）。
 *
 * - 渲染中再点**直接返回**（防连点 —— 首次约 5s，叠点会叠出一串 soffice）；
 * - 无内容快照（`has_content === false`）**不发请求**（按钮本就置灰，这里再兜一层）；
 * - Phase 156：结果交给全局弹窗（`openPdfPreview`），不再 `window.open` 开新标签；
 *   渲染进度由弹窗的 loading 表达，行级 `previewingKeys` 只管防连点。
 */
async function previewRevision(
  row: { revision_id: number; revision_no?: number; has_content?: boolean },
  scope: 'entry' | 'archive',
): Promise<void> {
  if (row.has_content === false) return
  const key = previewKey(row, scope)
  if (isPreviewing(key)) return
  previewingKeys.value = [...previewingKeys.value, key]
  try {
    // 必须 `await`：`previewingKeys` 的复位在 finally 里，若 `void` 掉，防连点在取数期间形同虚设
    // （首次渲染约 5s，连点会叠出一串 soffice）
    await pdfPreview.openPdfPreview({
      title: row.revision_no ? `v${row.revision_no} 内容快照` : '历史版本',
      load: () => fetchRevisionPdfBlob(row.revision_id),
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '预览失败')
  } finally {
    previewingKeys.value = previewingKeys.value.filter((item) => item !== key)
  }
}

/** 预览某条**档案级**版本：内容来源 = 该版本的聚合内容快照。 */
async function onPreviewArchiveRevision(row: ArchiveRevisionRow): Promise<void> {
  await previewRevision(row, 'archive')
}

/** 按材料分组（只保留**有版本**的材料；组内版本号倒序）。 */
const groups = computed<MaterialGroup[]>(() => {
  const byEntry = new Map<number, ArchiveEntryRevision[]>()
  for (const rev of revisions.value) {
    const list = byEntry.get(rev.entry_id)
    if (list) list.push(rev)
    else byEntry.set(rev.entry_id, [rev])
  }
  const out: MaterialGroup[] = []
  for (const material of materials.value) {
    const list = (byEntry.get(material.entry_id) ?? [])
      .slice()
      .sort((x, y) => y.revision_no - x.revision_no)
    if (list.length === 0) continue
    out.push({
      entry_id: material.entry_id,
      title: material.title || `材料 #${material.entry_id}`,
      canRestore: material.can_restore,
      canDelete: material.can_delete,
      revisions: list,
    })
  }
  return out
})

async function load(): Promise<void> {
  // 重新加载 ⇒ 丢弃在途预览的 loading 态（否则 key 留着会一直转圈）
  previewingKeys.value = []
  const archiveId = props.archiveId
  if (!archiveId) {
    materials.value = []
    revisions.value = []
    archiveRevisions.value = []
    comparePicks.value = {}
    return
  }
  loading.value = true
  // Phase 89 §5：每次重新加载（打开详情 / 换档案）都回到「只显示最近 5 条」。
  expandedKeys.value = []
  try {
    // Phase 93 §4：项目档案的历史 = **档案级内容版本**（与维护档案同一套语义）。
    if (isProject.value) {
      await loadArchiveRevisions(archiveId)
    }
    const mats = await listArchiveEntries(archiveId)
    materials.value = mats
    // **与材料清单同一判据**（Phase 100 §3 行级能力位 `can_preview`，口径同
    // `ArchiveEntryContent.vue` 的 `selectable` / `onRowClick` 守卫）：协作人对**别人**的材料
    // 只有元数据，它的 `/revisions` 必被后端拒（`40302 DATA_SCOPE_DENIED`）——
    // 故只对**可预览**的材料拉版本，从源头不发无谓请求，也不再撞 403。
    // 列表展示语义不变：没有版本的材料本来就不进 `groups`（与旧行为一致）。
    const readable = mats.filter((material) => material.can_preview !== false)
    // **逐条兜底**：一条失败**只影响那一条**，绝不因任意一条 403 / 脏数据把**整页清空**
    // ——「一条失败 → 整页空白」是比弹红字更糟的失败模式；将来后端权限变严同样靠这条防回归。
    const lists = await Promise.all(
      readable.map(async (material) => ({
        entry_id: material.entry_id,
        revs: await listEntryRevisions(material.entry_id).catch(
          () => [] as ArchiveEntryRevision[],
        ),
      })),
    )
    revisions.value = lists.flatMap((item) => item.revs)
    // 默认展开**有版本**的材料。
    openNames.value = groups.value.map((group) => group.entry_id)
    // Phase 201：各组 A/B 回到「最新 / 第二新」（不残留上一轮已删的版本 id）
    resetComparePicks()
  } catch (err) {
    materials.value = []
    revisions.value = []
    archiveRevisions.value = []
    comparePicks.value = {}
    notifyError(err instanceof Error ? err.message : '加载历史版本失败')
  } finally {
    loading.value = false
  }
}

watch([() => props.archiveId, () => props.refreshToken], () => void load(), { immediate: true })

/** 预览某条**材料**版本：内容来源 = 该材料该版本的内容快照。 */
async function onPreview(row: ArchiveEntryRevision): Promise<void> {
  await previewRevision(row, 'entry')
}

async function onRestore(row: ArchiveEntryRevision): Promise<void> {
  if (restoring.value) return
  try {
    await ElMessageBox.confirm(
      `将回退到 v${row.revision_no} 的内容（**新增**一条版本，历史全部保留）。确认？`,
      '回退到该版本',
      { type: 'warning', confirmButtonText: '回退', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  restoring.value = true
  try {
    const result = await restoreEntryRevision(row.entry_id, row.revision_id)
    ElMessage.success(`已回退到 v${row.revision_no}，生成 v${result.revision_no}`)
    await load()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '回退失败')
  } finally {
    restoring.value = false
  }
}

async function onRestoreArchive(row: ArchiveRevisionRow): Promise<void> {
  if (restoring.value) return
  try {
    await ElMessageBox.confirm(`将整档内容回退到 v${row.revision_no}，生成修改草稿，原历史保留。`, '回退整档版本', { type: 'warning' })
  } catch {
    return
  }
  restoring.value = true
  try {
    await restoreArchiveRevision(row.archive_id, row.revision_id)
    ElMessage.success('已回退，请提交本次修改')
    await load()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '回退失败')
  } finally {
    restoring.value = false
  }
}

async function onDeleteArchiveRevision(row: ArchiveRevisionRow): Promise<void> {
  try {
    await ElMessageBox.confirm(`删除整档历史 v${row.revision_no}，此操作不可恢复。归档文件保留。`, '删除历史记录', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteArchiveRevision(row.archive_id, row.revision_id)
    ElMessage.success('历史记录已删除')
    await load()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

/** Phase 75 §2.5：删除一条**非当前版本**的历史记录（连同其归档 PDF，不可恢复）。 */
async function onDeleteRevision(row: ArchiveEntryRevision): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `将删除 v${row.revision_no} 这条历史记录及其归档 PDF，**不可恢复**（其它版本不受影响）。确认？`,
      '删除历史记录',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteEntryRevision(row.entry_id, row.revision_id)
    ElMessage.success(`已删除 v${row.revision_no}`)
    await load()
    emit('changed')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

/* ---------- Phase 201：内容版本对比（A/B 两份 archive_revision 各自渲染 PDF） ---------- */

/**
 * 材料展示名（弹窗标题用）。**按 `entry_id` 精确匹配材料行**，不按标题 / 负责人猜材料。
 */
function titleOf(entryId: number): string {
  const entry = materials.value.find((item) => item.entry_id === entryId)
  return entry?.title?.trim() || `材料 #${entryId}`
}

interface ComparePick {
  a: number | null
  b: number | null
}

function defaultPick(revisions: ArchiveEntryRevision[]): ComparePick {
  return { a: revisions[0]?.revision_id ?? null, b: revisions[1]?.revision_id ?? null }
}

/** 用当前分组重算全部默认 A/B（`load()` 与空档案清空时调用）。 */
function resetComparePicks(): void {
  const next: Record<number, ComparePick> = {}
  for (const group of groups.value) next[group.entry_id] = defaultPick(group.revisions)
  comparePicks.value = next
}

function pickOf(entryId: number): ComparePick {
  return comparePicks.value[entryId] ?? { a: null, b: null }
}

function onPickRevision(entryId: number, side: 'A' | 'B', value: number | null): void {
  const current = pickOf(entryId)
  comparePicks.value = {
    ...comparePicks.value,
    [entryId]: side === 'A' ? { ...current, a: value } : { ...current, b: value },
  }
}

/** A/B 选中同一条 → 不允许发起对比（方案 §十三.6）。 */
function isSamePick(entryId: number): boolean {
  const pick = pickOf(entryId)
  return pick.a !== null && pick.a === pick.b
}

const compareVisible = ref(false)
const compareTitle = ref('')
const compareRevisions = ref<ArchiveEntryRevision[]>([])
const compareInitialA = ref<number | null>(null)
const compareInitialB = ref<number | null>(null)

/**
 * 打开「内容版本对比」。
 *
 * 数据源 = **该材料组自己的**内容版本（`group.revisions`），不跨材料、不跨档案；
 * A/B 用的是材料组里选中的两条，任一为空 / 相同则不发起（弹窗内还有一层兜底）。
 */
function openRevisionCompare(group: MaterialGroup): void {
  if (group.revisions.length < 2) return
  const pick = pickOf(group.entry_id)
  if (pick.a === null || pick.b === null || pick.a === pick.b) {
    ElMessage.warning('请选择两个不同版本')
    return
  }
  compareTitle.value = `内容版本对比 · ${titleOf(group.entry_id)}`
  compareRevisions.value = group.revisions
  compareInitialA.value = pick.a
  compareInitialB.value = pick.b
  compareVisible.value = true
}

</script>

<template>
  <div v-loading="loading" class="history-tab">
    <div class="head">
      <span class="hint">{{ isProject ? '整档版本' : '材料版本' }}</span>
    </div>

    <!--
      整档快照与材料快照分别展示，回退使用各自对应的接口。
    -->
    <template v-if="isProject && archiveRevisions.length > 0">
      <div class="legacy-title">整档提交与回退记录</div>
      <el-table
        v-loading="loading"
        :data="pagedArchiveRevisions"
        border
        size="small"
        @sort-change="onArchiveRevisionSortChange"
      >
        <el-table-column prop="revision_no" label="版本" width="100" sortable="custom">
          <template #default="{ row }">
            v{{ row.revision_no }}
            <el-tag v-if="row.is_current" size="small" type="success" effect="plain">当前</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="change_type" label="类型" width="90" sortable="custom">
          <template #default="{ row }">{{ entryRevisionTypeLabel(row.change_type) }}</template>
        </el-table-column>
        <el-table-column prop="created_by_name" label="操作人" width="130" sortable="custom">
          <template #default="{ row }">{{ row.created_by_name ?? '—' }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="180" sortable="custom" />
        <el-table-column label="备注" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.note ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="270" fixed="right">
          <template #default="{ row }">
            <!--
              只读：置灰条件与数据源一致（无内容快照 → 不可预览）；
              Phase 134：预览 = 按该版本内容**实时渲染 PDF** 内联打开（渲染中行级 loading + 防连点）
            -->
            <el-button
              link
              type="primary"
              :disabled="!row.has_content"
              :loading="isPreviewing(previewKey(row, 'archive'))"
              @click="onPreviewArchiveRevision(row)"
            >
              预览
            </el-button>
            <el-button v-if="canRestoreArchive && row.has_content && !row.is_current" link type="warning" :loading="restoring" @click="onRestoreArchive(row)">回退</el-button>
            <el-button v-if="canDeleteArchive && !row.is_current" link type="danger" @click="onDeleteArchiveRevision(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div>尚无旧档案级历史</div>
        </template>
      </el-table>
      <TablePager v-model:page="legacyPage" :total="visibleArchiveRevisions.length" />

      <!-- Phase 89 §3 组尾：N > 5 时「查看更多（N-5）」→ 展开全部 → 「收起」 -->
      <div v-if="hiddenArchiveRevisionCount > 0" class="group-more">
        <el-button link type="primary" size="small" @click="toggleExpanded(ARCHIVE_REVISIONS_KEY)">
          {{ isExpanded(ARCHIVE_REVISIONS_KEY) ? '收起' : `查看更多（${hiddenArchiveRevisionCount}）` }}
        </el-button>
      </div>
    </template>

    <el-empty
      v-if="groups.length === 0 && !(isProject && archiveRevisions.length > 0)"
      description="尚无内容版本"
      :image-size="60"
    />

    <el-collapse v-if="groups.length > 0" v-model="openNames">
      <el-collapse-item v-for="group in groups" :key="group.entry_id" :name="group.entry_id">
        <template #title>
          <span class="group-title">{{ group.title }}</span>
          <el-tag class="group-count" size="small" effect="plain">
            共 {{ group.revisions.length }} 个内容版本
          </el-tag>
        </template>

        <el-table :data="pagedRevisions(group)" border size="small">
          <el-table-column label="版本" width="100">
            <template #default="{ row }">
              v{{ row.revision_no }}
              <el-tag v-if="row.is_current" size="small" type="success" effect="plain">当前</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="90">
            <template #default="{ row }">{{ entryRevisionTypeLabel(row.change_type) }}</template>
          </el-table-column>
          <el-table-column label="操作人" width="120">
            <template #default="{ row }">{{ row.created_by_name ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="created_at" label="时间" width="180" />
          <el-table-column label="备注" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">{{ row.note ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="270" fixed="right">
            <template #default="{ row }">
              <!--
                Phase 87 §2.4：置灰条件与数据源一致（无内容快照 → 不可预览）；
                Phase 134：预览 = 按该版本内容**实时渲染 PDF** 内联打开（渲染中行级 loading + 防连点）
              -->
              <el-button
                link
                type="primary"
                :disabled="!row.has_content"
                :loading="isPreviewing(previewKey(row, 'entry'))"
                @click="onPreview(row)"
              >
                预览
              </el-button>
              <el-button
                link
                type="warning"
                :disabled="!group.canRestore || row.is_current"
                :loading="restoring"
                @click="onRestore(row)"
              >
                回退
              </el-button>
              <el-button
                v-if="group.canDelete && !row.is_current"
                link
                type="danger"
                @click="onDeleteRevision(row)"
              >
                删除
              </el-button>
            </template>
          </el-table-column>
          <template #empty>尚无内容版本</template>
        </el-table>
        <TablePager
          v-if="isExpanded(groupKeyOf(group.entry_id))"
          :page="clampPage(revisionGroupPages[group.entry_id] ?? 1, group.revisions.length, legacyPageSize)"
          :total="group.revisions.length"
          @update:page="revisionGroupPages[group.entry_id] = $event"
        />

        <!-- Phase 89 §3 组尾：N > 5 时「查看更多（N-5）」→ 展开该组全部 → 「收起」；
             展开后仍是**全部历史**，没有任何版本被删 -->
        <div v-if="hiddenCount(group) > 0" class="group-more">
          <el-button
            link
            type="primary"
            size="small"
            @click="toggleExpanded(groupKeyOf(group.entry_id))"
          >
            {{ isExpanded(groupKeyOf(group.entry_id))
              ? '收起'
              : `查看更多（${hiddenCount(group)}）` }}
          </el-button>
        </div>

        <!--
          Phase 201：**内容版本对比** —— A/B 各选一条该材料组的内容版本（`archive_revision`），
          选中后各自渲染 PDF 并排。「管理文件版本」与字段差异表均已下线。
          只有 1 个内容版本 → 按钮禁用 + 说明（方案 §6.1）。
        -->
        <div class="content-version-bar">
          <span class="content-version-hint">内容版本对比：</span>
          <template v-if="group.revisions.length >= 2">
            <el-select
              :model-value="pickOf(group.entry_id).a"
              size="small"
              class="content-version-select"
              placeholder="版本 A"
              @update:model-value="(value: number) => onPickRevision(group.entry_id, 'A', value)"
            >
              <el-option
                v-for="rev in group.revisions"
                :key="rev.revision_id"
                :label="`v${rev.revision_no}`"
                :value="rev.revision_id"
              />
            </el-select>
            <span class="content-version-arrow">↔</span>
            <el-select
              :model-value="pickOf(group.entry_id).b"
              size="small"
              class="content-version-select"
              placeholder="版本 B"
              @update:model-value="(value: number) => onPickRevision(group.entry_id, 'B', value)"
            >
              <el-option
                v-for="rev in group.revisions"
                :key="rev.revision_id"
                :label="`v${rev.revision_no}`"
                :value="rev.revision_id"
              />
            </el-select>
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="isSamePick(group.entry_id)"
              @click="openRevisionCompare(group)"
            >
              对比
            </el-button>
            <span v-if="isSamePick(group.entry_id)" class="content-version-reason">
              请选择两个不同版本
            </span>
          </template>
          <template v-else>
            <el-button size="small" disabled>对比</el-button>
            <span class="content-version-reason">仅 1 个内容版本，暂无可对比版本</span>
          </template>
        </div>
      </el-collapse-item>
    </el-collapse>

    <!-- Phase 201：内容版本 A/B 双栏 PDF 对比（数据源 = `archive_revision`，不是 `archive_version`） -->
    <RevisionPdfCompareDialog
      v-model="compareVisible"
      :title="compareTitle"
      :revisions="compareRevisions"
      :initial-a-id="compareInitialA"
      :initial-b-id="compareInitialB"
    />

  </div>
</template>

<style scoped>
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.group-title {
  font-weight: 600;
}

/* Phase 105 §七.6：旧档案级历史（只读）区块标题 */
.legacy-title {
  margin: 4px 0 8px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}

.group-count {
  margin-left: 8px;
}

/* Phase 89：组尾「查看更多 / 收起」 */
.group-more {
  margin-top: 6px;
  text-align: center;
}

/* Phase 201：材料组的「内容版本对比」条（A/B 下拉 + 对比按钮） */
.content-version-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.content-version-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.content-version-select {
  width: 110px;
}

.content-version-arrow {
  color: var(--el-text-color-secondary);
}

.content-version-reason {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 93 §5：存量老档案历史为空时的起始时间提示 */
.empty-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.preview-image {
  max-width: 100%;
}
</style>
