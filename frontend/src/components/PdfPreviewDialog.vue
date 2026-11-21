<script setup lang="ts">
/**
 * **全站唯一的 PDF 预览弹窗**（Phase 156）—— 所有「普通预览」都走这里。
 *
 * 由来：Phase 155 只把**文件材料**改成了弹窗，表格 / 历史版本 / 归档文件仍
 * `window.open` 开新标签 —— 用户看到两套交互（一个是弹窗、一个是新页），
 * 而新页还会**丢上下文**（审核对照被拆散、关标签前不知道看的是哪份）。
 *
 * 本组件只**渲染**，不自己取数：谁打开它、错误怎么来，全部由
 * `composables/usePdfPreview.ts` 决定（那里有 `requestSeq` 竞态守卫与 blob 回收）。
 * 这样「一个弹窗组件 + 一个 composable」就是全部实现，页面不再各写一套状态。
 *
 * ```text
 * usePdfPreview().openPdfPreview({ title, load, download })   ← 调用方只写这一句
 *        │  取数（Blob → object URL；string → 直接用）· 竞态 · 回收
 *        ▼
 * PdfPreviewDialog（本组件）  ← MainLayout 里挂**一次**
 * ```
 *
 * `src` 两种形态都支持：
 * - `blob:` —— `load()` 返回 Blob，composable 建的对象 URL；
 * - `http(s)` / 相对路径 —— 预览票据 `ticket.content_url`（后端 inline、票据鉴权），
 *   `PdfViewer` 会用 `withCredentials` 直接分段加载，**不经过 axios**。
 */
import PdfViewer from '@/components/PdfViewer.vue'

withDefaults(
  defineProps<{
    /** 是否打开（由 `usePdfPreview` 的 `visible` 驱动，不用 `v-model`）。 */
    visible?: boolean
    /** 弹窗标题（材料名 / 表格名 / `v3 2026-10-01` 这类可辨识的名字）。 */
    title?: string
    /** 已就绪的地址：`blob:` 或预览票据 URL；空 = 还在生成 / 出错。 */
    src?: string
    /** 正在取数（首次转换约 5 秒）。 */
    loading?: boolean
    /** 失败原因 —— 必须是**后端原文**（见 `docs/phase155-material-preview.md` §6.1.1）。 */
    errorText?: string
    /** 「下载」按钮文案；不传则不渲染该按钮（例如历史版本没有可下载的原件）。 */
    downloadLabel?: string
    /** 下载进行中。 */
    downloading?: boolean
    /** `PdfViewer` 的 `label`（多栏对照时才需要）。 */
    label?: string
  }>(),
  {
    visible: false,
    title: '预览',
    src: '',
    loading: false,
    errorText: '',
    downloadLabel: '',
    downloading: false,
    label: '',
  },
)

const emit = defineEmits<{
  (e: 'update:visible', value: boolean): void
  /** 关闭动画结束 —— 由调用方在这里做「回收 blob / 作废在飞请求」。 */
  (e: 'closed'): void
  (e: 'download'): void
}>()

function close(): void {
  emit('update:visible', false)
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="title || '预览'"
    width="76%"
    top="5vh"
    append-to-body
    destroy-on-close
    class="pdf-preview-dialog"
    @update:model-value="emit('update:visible', $event)"
    @closed="emit('closed')"
  >
    <div
      class="pdf-preview-body"
      v-loading="loading"
      element-loading-text="正在生成预览…（首次需转换，约 5–60 秒）"
    >
      <PdfViewer v-if="src" :src="src" height="70vh" :label="label" />
      <el-result v-else-if="errorText" icon="warning" title="无法在线预览" :sub-title="errorText">
        <template v-if="downloadLabel" #extra>
          <el-button type="primary" :loading="downloading" @click="emit('download')">
            {{ downloadLabel }}
          </el-button>
        </template>
      </el-result>
      <div v-else class="pdf-preview-placeholder">正在生成预览…（首次需转换，约 5–60 秒）</div>
    </div>
    <template #footer>
      <el-button v-if="downloadLabel" :loading="downloading" @click="emit('download')">
        {{ downloadLabel }}
      </el-button>
      <el-button @click="close">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.pdf-preview-body {
  min-height: 200px;
}

.pdf-preview-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 200px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
