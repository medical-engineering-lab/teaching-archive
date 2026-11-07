<script setup lang="ts">
/**
 * Phase 201：**内容版本 A/B 双栏 PDF 对比**（共享组件）。
 *
 * 与已退役的 `ArchiveVersionCompareDialog`（Phase 197）**不是一条链**：
 *
 * | | 本组件（内容版本） | 旧组件（文件版本） |
 * | --- | --- | --- |
 * | 数据 | `archive_revision`（内容快照） | `archive_version`（归档文件） |
 * | id | `revision_id` | `version_id` |
 * | 取 PDF | `fetchRevisionPdfBlob(revision_id)` → Blob | `createVersionPreviewTicket(version_id)` |
 *
 * 职责边界：
 * - 只接收调用方**精确传入**的版本列表（`revisions`），A/B 只能在该列表内选；
 * - 组件内**不**读材料清单全局状态、**不**跨材料 / 跨档案混入版本；
 * - 少于 2 条不发请求、不打开（由调用方的置灰兜住，这里再兜一层）；
 * - A/B 相同时**不发起对比**，只提示「请选择两个不同版本」。
 *
 * Blob 生命周期：每次换选、关闭弹窗、组件卸载都显式 `revokeObjectURL` ——
 * 一份 PDF 可能几 MB，不 revoke 会在整个会话里累积。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { fetchRevisionPdfBlob } from '@/api/forms'
import { entryRevisionTypeLabel } from '@/utils/entryContent'
import { notifyError } from '@/utils/notify'
import PdfViewer from '@/components/PdfViewer.vue'

/** 对比所需的**最小**版本字段集（`ArchiveEntryRevision` / `ArchiveRevisionRow` 都满足）。 */
interface CompareRevision {
  revision_id: number
  revision_no: number
  change_type?: string | null
  created_at?: string | null
}

const props = withDefaults(
  defineProps<{
    /** 显隐（`v-model`）。 */
    modelValue: boolean
    /** 弹窗标题（通常是材料名）。 */
    title?: string
    /** 调用方精确传入的**同一份材料 / 同一个档案**的内容版本（顺序不限）。 */
    revisions?: CompareRevision[]
    /** 打开时左栏默认选中（不传 = 最新内容版本）。 */
    initialAId?: number | null
    /** 打开时右栏默认选中（不传 = 第二新的内容版本）。 */
    initialBId?: number | null
  }>(),
  {
    title: '内容版本对比',
    revisions: () => [],
    initialAId: null,
    initialBId: null,
  },
)

const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

/** 版本号**倒序**（不依赖后端下发顺序；默认 A/B 依赖这个顺序）。 */
const rows = computed<CompareRevision[]>(() =>
  [...(props.revisions ?? [])].sort((left, right) => right.revision_no - left.revision_no),
)

const aId = ref<number | null>(null)
const bId = ref<number | null>(null)
const aUrl = ref('')
const bUrl = ref('')
const aLoading = ref(false)
const bLoading = ref(false)
const aError = ref('')
const bError = ref('')

/** A/B 选了同一条 —— 不发请求，只提示（方案 §5.7 / §十三.6）。 */
const sameSelection = computed(
  () => aId.value !== null && aId.value === bId.value,
)

function revoke(url: string): void {
  if (url) URL.revokeObjectURL(url)
}

function clearSide(side: 'A' | 'B'): void {
  if (side === 'A') {
    revoke(aUrl.value)
    aUrl.value = ''
    aError.value = ''
  } else {
    revoke(bUrl.value)
    bUrl.value = ''
    bError.value = ''
  }
}

function clearAll(): void {
  clearSide('A')
  clearSide('B')
  aLoading.value = false
  bLoading.value = false
}

function idOf(side: 'A' | 'B'): number | null {
  return side === 'A' ? aId.value : bId.value
}

function urlOf(side: 'A' | 'B'): string {
  return side === 'A' ? aUrl.value : bUrl.value
}

function loadingOf(side: 'A' | 'B'): boolean {
  return side === 'A' ? aLoading.value : bLoading.value
}

function errorOf(side: 'A' | 'B'): string {
  return side === 'A' ? aError.value : bError.value
}

/** 该侧没加载出来的提示（渲染失败 / 未选择）。 */
function placeholderOf(side: 'A' | 'B'): string {
  if (sameSelection.value) return '请选择两个不同版本'
  return errorOf(side) || '请选择版本'
}

function setLoading(side: 'A' | 'B', value: boolean): void {
  if (side === 'A') aLoading.value = value
  else bLoading.value = value
}

/** 某侧当前选中的版本行（下拉 label 用）。 */
function revisionOf(id: number | null): CompareRevision | null {
  if (id === null) return null
  return rows.value.find((row) => row.revision_id === id) ?? null
}

function optionLabel(row: CompareRevision): string {
  const kind = row.change_type ? entryRevisionTypeLabel(row.change_type) : ''
  const time = row.created_at ? ` · ${row.created_at}` : ''
  return `v${row.revision_no}${kind ? ` · ${kind}` : ''}${time}`
}

/**
 * 拉某一侧的 PDF。
 *
 * **换选竞态**：连续切换时先发的请求可能后回来 —— 落 URL 前再确认一次
 * 「当前选择还是不是这条」，否则把垃圾 URL 一个都不留地 revoke 掉（不污染另一侧）。
 */
async function loadSide(side: 'A' | 'B', revisionId: number | null): Promise<void> {
  clearSide(side)
  setLoading(side, false)
  if (revisionId === null || sameSelection.value) return
  setLoading(side, true)
  try {
    const blob = await fetchRevisionPdfBlob(revisionId)
    const objectUrl = URL.createObjectURL(blob)
    if (idOf(side) !== revisionId) {
      URL.revokeObjectURL(objectUrl)
      return
    }
    if (side === 'A') aUrl.value = objectUrl
    else bUrl.value = objectUrl
  } catch (err) {
    if (idOf(side) !== revisionId) return
    const message = err instanceof Error ? err.message : '该版本渲染失败'
    if (side === 'A') aError.value = message
    else bError.value = message
    notifyError(message)
  } finally {
    if (idOf(side) === revisionId) setLoading(side, false)
  }
}

function reload(): void {
  void loadSide('A', aId.value)
  void loadSide('B', bId.value)
}

function onPick(side: 'A' | 'B', value: number | null): void {
  if (side === 'A') aId.value = value
  else bId.value = value
  // 选成同一条 → 两侧一起清空（只提示，不发起对比）
  if (sameSelection.value) {
    clearAll()
    return
  }
  // 从「选成同一条」恢复：两侧都被清空过 → 一起补拉（否则另一侧会一直空白）
  if (!aUrl.value && !bUrl.value && !aError.value && !bError.value) {
    reload()
    return
  }
  void loadSide(side, value)
}

/** 默认 A/B：给定值命中则用，否则「最新 / 第二新」。 */
function defaultPair(): { a: number | null; b: number | null } {
  const list = rows.value
  if (list.length === 0) return { a: null, b: null }
  const hasA = list.some((row) => row.revision_id === props.initialAId)
  const hasB = list.some((row) => row.revision_id === props.initialBId)
  const a = (hasA ? props.initialAId : list[0]?.revision_id) ?? null
  const b =
    (hasB ? props.initialBId : list.find((row) => row.revision_id !== a)?.revision_id) ?? null
  return { a, b }
}

/**
 * 打开时算默认 A/B 并并行拉两侧；关闭时清空（下次打开不残留旧 PDF）。
 *
 * `immediate: true` —— 挂载时已经 `modelValue = true` 也要初始化。
 */
watch(
  () => props.modelValue,
  (open) => {
    if (!open) {
      clearAll()
      return
    }
    // 少于 2 个内容版本：不发起任何 PDF 请求，只说明原因（方案 §5.6）
    if (rows.value.length < 2) {
      clearAll()
      return
    }
    const pair = defaultPair()
    aId.value = pair.a
    bId.value = pair.b
    clearAll()
    reload()
  },
  { immediate: true },
)

/** 版本列表换了（换材料 / 重新加载）→ 重新算 A/B，避免选中已不存在的版本。 */
watch(
  () => props.revisions,
  () => {
    if (!props.modelValue || rows.value.length < 2) return
    const pair = defaultPair()
    aId.value = pair.a
    bId.value = pair.b
    clearAll()
    reload()
  },
)

onBeforeUnmount(clearAll)
</script>

<template>
  <!-- `v-if` 只为「未打开时不出现在 DOM」（也避免未打开就挂两个 PdfViewer）。 -->
  <el-dialog
    v-if="modelValue"
    v-model="visible"
    :title="title"
    width="94%"
    class="revision-compare-dialog"
    :close-on-click-modal="false"
  >
    <div class="revision-compare-body">
      <el-alert
        v-if="sameSelection"
        type="warning"
        :closable="false"
        show-icon
        title="请选择两个不同版本"
        class="revision-compare-alert"
      />
      <div v-if="rows.length < 2" class="revision-compare-thin">
        <el-empty description="仅 1 个内容版本，暂无可对比版本" :image-size="60" />
      </div>
      <div v-else class="revision-compare-grid">
        <section v-for="side in (['A', 'B'] as const)" :key="side" class="revision-compare-col">
          <div class="revision-compare-head">
            <span class="revision-compare-tag">{{ side }}</span>
            <el-select
              :model-value="idOf(side)"
              size="small"
              class="revision-compare-select"
              placeholder="选择内容版本"
              @update:model-value="(value: number) => onPick(side, value)"
            >
              <el-option
                v-for="row in rows"
                :key="row.revision_id"
                :label="optionLabel(row)"
                :value="row.revision_id"
              />
            </el-select>
            <span v-if="revisionOf(idOf(side))" class="revision-compare-meta">
              {{ optionLabel(revisionOf(idOf(side))!) }}
            </span>
          </div>
          <div v-loading="loadingOf(side)" class="revision-compare-pane">
            <PdfViewer v-if="urlOf(side)" :src="urlOf(side)" :label="side" height="66vh" />
            <el-empty v-else :description="placeholderOf(side)" :image-size="60" />
          </div>
        </section>
      </div>
    </div>
    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.revision-compare-alert {
  margin-bottom: 8px;
}

.revision-compare-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.revision-compare-col {
  min-width: 0;
}

.revision-compare-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.revision-compare-tag {
  flex: none;
  font-weight: 600;
}

.revision-compare-select {
  width: 260px;
}

.revision-compare-meta {
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.revision-compare-pane {
  min-height: 160px;
}

.revision-compare-thin {
  padding: 8px 0;
}
</style>
