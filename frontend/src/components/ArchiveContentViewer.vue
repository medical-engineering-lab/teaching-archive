<script setup lang="ts">
/**
 * 档案内容只读预览（Phase 329，2026-12-05 用户口径 → Phase 338 增预览/下载/打印）。
 *
 * 用户原话：
 *
 * > 点击查看内容直接预览档案内容，不要其他功能
 *
 * > 在弹出界面提供预览，下载，打印等功能
 *
 * ```text
 * 为什么不复用 ArchiveDetailDrawer：那个抽屉带页签、提交审核、上传文件、删除、分配…
 * 检查场景只需要"看"＋"把这份东西带走"。
 * 这里只有：档案名 + 逐条材料的填报内容（只读渲染）+ 每条材料的预览 / 下载 / 打印 + 关闭。
 * ```
 *
 * 三条动作的取数口径（别混）：
 * - **在线表格材料** → 归档件 PDF：预览 `fetchFormPdfBlob(实例)`、下载 `downloadFormPdfRendered(实例)`
 *   （`/pdf/download`，即时按当前内容渲染）、打印同一个 Blob 走 `printPdfBlob`；
 * - **文件材料** → 原件：预览/打印都走后端 `material-preview`（Word/Excel 先转 PDF），
 *   下载仍是**原件**；两者文件名、扩展名不同，别互相顶替。
 */
import { ref, watch } from 'vue'

import {
  downloadMaterialFile,
  listArchiveEntries,
  previewMaterialPdf,
  type ArchiveEntry,
} from '@/api/archiveEntries'
import {
  downloadFormPdfRendered,
  fetchFormPdfBlob,
  getFormInstance,
  type FormInstance,
} from '@/api/forms'
import FormRenderer from '@/components/FormRenderer.vue'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { notifyError } from '@/utils/notify'
import { printPdfBlob } from '@/utils/printPdf'

const props = defineProps<{
  visible: boolean
  archiveId: number | null
  archiveName?: string | null
  /**
   * Phase 347（2026-12-09 用户口径「把查看和打分合并，看完就可以打分」）：
   * 预览弹窗底部常驻一条评价栏，翻完内容顺手定级，不必再回列表点「打分」。
   */
  canScore?: boolean
  /** 当前结论（没评过传 null）—— 用来回填选中项与「上次谁评的」。 */
  score?: {
    level: string
    level_label: string
    comment: string | null
    inspector_name: string | null
    checked_at: string
  } | null
  /** 保存 / 撤销进行中（父组件控制，避免连点）。 */
  scoreSaving?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:visible', value: boolean): void
  (e: 'score', payload: { level: string; comment: string | null }): void
  (e: 'revoke'): void
}>()


/** 四档与后端 `CHECK_LEVEL_LABELS` 同源（这里只放名称，颜色交给页面）。 */
const LEVEL_OPTIONS = [
  { level: 'A', label: 'A 完整规范' },
  { level: 'B', label: 'B 较完整' },
  { level: 'C', label: 'C 不完整' },
  { level: 'D', label: 'D 无' },
]

const draftLevel = ref<string>('')
const draftComment = ref<string>('')

interface MaterialView {
  entry: ArchiveEntry
  form: FormInstance | null
}

const loading = ref(false)
const materials = ref<MaterialView[]>([])

// Phase 330（用户口径「提供预览和下载功能」）：文件材料复用全站 PDF 预览器（带「下载原件」）
const pdfPreview = usePdfPreview()

function materialFileName(entry: ArchiveEntry): string {
  return entry.title || `材料-${entry.entry_id}`
}

/** 预览文件材料（后端把原件转 PDF 后交给 PdfViewer；非 PDF 也能看）。 */
async function previewFileMaterial(entry: ArchiveEntry): Promise<void> {
  await pdfPreview.openPdfPreview({
    title: materialFileName(entry),
    load: () => previewMaterialPdf(entry.entry_id),
    download: () => downloadMaterialFile(entry.entry_id, materialFileName(entry)),
    downloadLabel: '下载原件',
  })
}

/** 直接下载原件。 */
async function downloadFileMaterial(entry: ArchiveEntry): Promise<void> {
  try {
    await downloadMaterialFile(entry.entry_id, materialFileName(entry))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '下载失败')
  }
}

/** 在飞的按钮（同一时刻只允许一个动作，避免连点重复渲染 PDF）。 */
const busyKey = ref<string | null>(null)

function actionKey(entry: ArchiveEntry, action: string): string {
  return `${action}-${entry.entry_id}`
}

async function withBusy(entry: ArchiveEntry, action: string, task: () => Promise<void>): Promise<void> {
  const key = actionKey(entry, action)
  if (busyKey.value) return
  busyKey.value = key
  try {
    await task()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '操作失败')
  } finally {
    busyKey.value = null
  }
}

function isBusy(entry: ArchiveEntry, action: string): boolean {
  return busyKey.value !== null && busyKey.value === actionKey(entry, action)
}

/** 能力位（Phase 100 行级；检查场景通常都为 true，显式 false 才隐藏）。 */
function canPreview(entry: ArchiveEntry): boolean {
  return entry.can_preview !== false && entry.preview_blocked_reason == null
}

function canDownload(entry: ArchiveEntry): boolean {
  return entry.can_download !== false
}

/** 在线表格材料：预览归档件 PDF（按当前内容即时渲染，不读历史版本上的 PDF 字段）。 */
async function previewTableMaterial(item: MaterialView): Promise<void> {
  const instanceId = Number(item.entry.form_instance_id)
  if (!instanceId) return
  const name = materialFileName(item.entry)
  await pdfPreview.openPdfPreview({
    title: name,
    load: () => fetchFormPdfBlob(instanceId),
    download: () => downloadFormPdfRendered(instanceId, `${name}.pdf`),
    downloadLabel: '下载归档件',
  })
}

/** 在线表格材料：下载归档件 PDF（`/pdf/download` 走当前内容即时渲染）。 */
async function downloadTableMaterial(item: MaterialView): Promise<void> {
  const instanceId = Number(item.entry.form_instance_id)
  if (!instanceId) return
  await withBusy(item.entry, 'download', () =>
    downloadFormPdfRendered(instanceId, `${materialFileName(item.entry)}.pdf`),
  )
}

/** 打印：表格材料打归档件 PDF，文件材料打「原件转出的 PDF」。 */
async function printMaterial(item: MaterialView): Promise<void> {
  const name = materialFileName(item.entry)
  await withBusy(item.entry, 'print', async () => {
    const instanceId = Number(item.entry.form_instance_id)
    const blob = instanceId
      ? await fetchFormPdfBlob(instanceId)
      : await previewMaterialPdf(item.entry.entry_id)
    printPdfBlob(blob, name)
  })
}

const STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  finalized: '已提交',
  cancelled: '已作废',
}

async function load(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) return
  loading.value = true
  materials.value = []
  try {
    const entries = await listArchiveEntries(archiveId)
    const views: MaterialView[] = []
    for (const entry of entries) {
      let form: FormInstance | null = null
      if (entry.form_instance_id) {
        try {
          form = await getFormInstance(Number(entry.form_instance_id))
        } catch {
          form = null
        }
      }
      views.push({ entry, form })
    }
    materials.value = views
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载档案内容失败')
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.visible, props.archiveId],
  ([visible]) => {
    if (visible) {
      // Phase 347：每次打开都按「当前结论」回填评价栏 —— 换了一份档案绝不能沿用上一份的选择
      draftLevel.value = props.score?.level ?? ''
      draftComment.value = props.score?.comment ?? ''
      void load()
    }
  },
)

// 父组件在弹窗外保存成功后会回传新结论，这里跟着同步（避免显示旧的选择）
watch(
  () => props.score,
  (value) => {
    draftLevel.value = value?.level ?? ''
    draftComment.value = value?.comment ?? ''
  },
)

function submitScore(): void {
  if (!draftLevel.value) return
  emit('score', { level: draftLevel.value, comment: draftComment.value.trim() || null })
}

function close(): void {
  emit('update:visible', false)
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="archiveName || '档案内容'"
    width="920px"
    top="6vh"
    class="content-viewer"
    :close-on-click-modal="false"
    @update:model-value="emit('update:visible', $event)"
  >
    <div v-loading="loading" class="viewer-body">
      <p v-if="!loading && !materials.length" class="viewer-empty">该档案下还没有材料</p>

      <section v-for="(item, index) in materials" :key="item.entry.entry_id" class="viewer-material">
        <header class="viewer-material-head">
          <span class="viewer-material-index">{{ index + 1 }}</span>
          <span class="viewer-material-title">{{ item.entry.title || '未命名材料' }}</span>
          <el-tag size="small" effect="plain">
            {{ STATUS_LABELS[item.entry.status] ?? item.entry.status }}
          </el-tag>
          <span class="viewer-material-owner">{{ item.entry.user_name ?? '—' }}</span>

          <!-- Phase 338：预览 / 下载 / 打印（在线表格材料打归档件，文件材料打原件转出的 PDF） -->
          <div class="viewer-material-actions">
            <template v-if="item.entry.form_instance_id">
              <el-button link type="primary" size="small" @click="previewTableMaterial(item)">
                预览
              </el-button>
              <el-button
                v-if="canDownload(item.entry)"
                link
                type="primary"
                size="small"
                :loading="isBusy(item.entry, 'download')"
                @click="downloadTableMaterial(item)"
              >
                下载
              </el-button>
              <el-button
                link
                type="primary"
                size="small"
                :loading="isBusy(item.entry, 'print')"
                @click="printMaterial(item)"
              >
                打印
              </el-button>
            </template>
            <template v-else-if="item.entry.attachment_count">
              <el-button
                v-if="canPreview(item.entry)"
                link
                type="primary"
                size="small"
                @click="previewFileMaterial(item.entry)"
              >
                预览
              </el-button>
              <el-button
                v-if="canDownload(item.entry)"
                link
                type="primary"
                size="small"
                @click="downloadFileMaterial(item.entry)"
              >
                下载原件
              </el-button>
              <el-button
                link
                type="primary"
                size="small"
                :loading="isBusy(item.entry, 'print')"
                @click="printMaterial(item)"
              >
                打印
              </el-button>
            </template>
          </div>
        </header>

        <!-- 表格材料：直接铺只读表单 -->
        <div v-if="item.form" class="viewer-material-form">
          <FormRenderer
            :fields="item.form.fields"
            :form-type="item.form.form.form_type"
            :model-value="item.form.content"
            :editable="false"
          />
        </div>
        <!-- 文件材料：只说明有多少文件；预览 / 下载 / 打印在标题行 -->
        <div v-else-if="!item.entry.form_id" class="viewer-material-file">
          <template v-if="item.entry.attachment_count">
            <span class="viewer-file-label">文件材料（{{ item.entry.attachment_count }} 个文件）</span>
          </template>
          <template v-else>文件材料（暂未上传文件）</template>
        </div>
        <p v-else class="viewer-material-file">该材料还没有填报内容</p>
      </section>

      <!-- Phase 347：评价栏（sticky 贴底）—— 翻完内容直接定级，不用退出再点「打分」。
           只保留 A/B/C/D 四档 + 检查意见，**去掉分数输入**（用户口径 2026-12-09） -->
      <div v-if="canScore" class="viewer-score">
        <div class="viewer-score-row">
          <span class="viewer-score-label">评价结果</span>
          <el-radio-group v-model="draftLevel" size="small">
            <el-radio-button
              v-for="item in LEVEL_OPTIONS"
              :key="`lv-${item.level}`"
              :value="item.level"
            >
              {{ item.label }}
            </el-radio-button>
          </el-radio-group>
          <span v-if="score" class="viewer-score-meta">
            上次：{{ score.inspector_name ?? '—' }} 评 {{ score.level }} {{ score.level_label }}
          </span>
        </div>
        <!-- Phase 347b（2026-12-09 用户口径）：意见框前面也要有个标题，
             不能只靠 placeholder —— 框里一旦有字，标题就没了，看不出这行是干什么的 -->
        <div class="viewer-score-row viewer-comment-row">
          <span class="viewer-score-label">检查意见</span>
          <el-input
            v-model="draftComment"
            size="small"
            maxlength="2000"
            placeholder="可选：例如缺 3 份教案签字、附件无目录"
          />
        </div>
      </div>
    </div>

    <template #footer>
      <!-- Phase 347c（2026-12-09 用户口径）：「保存评级」移到「关闭」左侧。
           顺带把「撤销评级」也挪过来 —— 动作按钮集中到页脚是常规布局，
           也不能只把保存挪走、把撤销一个人留在评价条里。 -->
      <el-button
        v-if="canScore && score"
        :disabled="scoreSaving"
        @click="emit('revoke')"
      >
        撤销评级
      </el-button>
      <el-button
        v-if="canScore"
        type="primary"
        :loading="scoreSaving"
        :disabled="!draftLevel"
        @click="submitScore"
      >
        保存评级
      </el-button>
      <el-button @click="close">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.viewer-body {
  max-height: 68vh;
  overflow: auto;
  padding-right: 4px;
}

.viewer-empty {
  margin: 24px 0;
  text-align: center;
  color: var(--el-text-color-secondary);
}

.viewer-material {
  margin-bottom: 18px;
  padding-bottom: 12px;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.viewer-material:last-child {
  border-bottom: none;
}

.viewer-material-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.viewer-material-index {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--el-fill-color);
  color: var(--el-text-color-regular);
  font-size: 12px;
  line-height: 20px;
  text-align: center;
}

.viewer-material-title {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 44%;
}

.viewer-material-owner {
  margin-left: auto;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 338：预览 / 下载 / 打印 —— 贴在标题行右端，不再散在内容区里 */
.viewer-material-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: none;
  padding-left: 8px;
  border-left: 1px solid var(--el-border-color-lighter);
}

.viewer-material-form {
  padding: 4px 2px;
}

.viewer-material-file {
  margin: 4px 0 0 28px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  display: flex;
  align-items: center;
  gap: 10px;
}

.viewer-file-label {
  color: var(--el-text-color-regular);
}

/* Phase 347：评价栏贴底常驻 —— 内容再长也不用滚回去找按钮 */
.viewer-score {
  position: sticky;
  bottom: 0;
  z-index: 2;
  margin: 4px -4px 0;
  padding: 10px 8px 8px;
  background: var(--el-bg-color);
  border-top: 1px solid var(--el-border-color);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.viewer-score-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.viewer-score-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-regular);
  /* 与「评价结果」同宽：两行标题左对齐，眼睛扫下来是一条竖线 */
  flex: none;
  min-width: 56px;
}

/* 意见行：标题 + 撑满剩余宽度的输入框 */
.viewer-comment-row {
  flex-wrap: nowrap;
}

.viewer-comment-row :deep(.el-input) {
  flex: 1;
  min-width: 0;
}

.viewer-score-meta {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-left: auto;
}


</style>
