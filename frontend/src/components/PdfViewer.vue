<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import * as pdfjsLib from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.js?url'
import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'

pdfjsLib.GlobalWorkerOptions.workerSrc = workerUrl

const props = withDefaults(
  defineProps<{
    src: string
    height?: string
    label?: string
  }>(),
  { height: '520px', label: '' },
)

const loading = ref(true)
const pdfError = ref(false)
const numPages = ref(0)
const currentPage = ref(1)
const scale = ref(1)
const containerRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const overlayRef = ref<HTMLCanvasElement | null>(null)
const doc = shallowRef<PDFDocumentProxy | null>(null)
const renderTask = shallowRef<{ cancel: () => void } | null>(null)

const dpr = window.devicePixelRatio || 1

// 搜索状态
const query = ref('')
const matches = ref<number[]>([])
const matchIndex = ref(0)
const extracting = ref(false)
const pageTexts = ref<string[]>([])
const pageItems = ref<
  Array<Array<{ str: string; transform: number[]; width: number; height: number }>>
>([])

function detachRender(): void {
  if (renderTask.value) {
    try {
      renderTask.value.cancel()
    } catch {
      /* 已结束的任务 cancel 会抛错，忽略 */
    }
    renderTask.value = null
  }
}

function fitWidth(): void {
  if (!doc.value || !containerRef.value || !currentPage.value) return
  doc.value.getPage(currentPage.value).then((page) => {
    const base = page.getViewport({ scale: 1 })
    const w = Math.max(240, containerRef.value!.clientWidth - 24)
    scale.value = Math.max(0.2, w / base.width)
    containerRef.value?.scrollTo({ top: 0, left: 0 })
    void renderPage()
  })
}

function fitPage(): void {
  if (!doc.value || !containerRef.value || !currentPage.value) return
  doc.value.getPage(currentPage.value).then((page) => {
    const base = page.getViewport({ scale: 1 })
    const w = Math.max(240, containerRef.value!.clientWidth - 24)
    const h = Math.max(240, containerRef.value!.clientHeight - 24)
    scale.value = Math.max(0.2, Math.min(w / base.width, h / base.height))
    containerRef.value?.scrollTo({ top: 0, left: 0 })
    void renderPage()
  })
}

async function drawHighlights(page: PDFPageProxy, viewport: { transform: number[] }): Promise<void> {
  const overlay = overlayRef.value
  if (!overlay) return
  const octx = overlay.getContext('2d')
  if (!octx) return
  octx.setTransform(dpr, 0, 0, dpr, 0, 0)
  octx.clearRect(0, 0, overlay.width, overlay.height)
  if (!query.value) return
  const q = query.value.toLowerCase()
  const items = pageItems.value[currentPage.value - 1]
  if (!items) return
  octx.fillStyle = 'rgba(255, 213, 79, 0.45)'
  for (const item of items) {
    if (!item.str.toLowerCase().includes(q)) continue
    const tx = pdfjsLib.Util.transform(viewport.transform, item.transform)
    const x = tx[4]
    const y = tx[5]
    const w = item.width * scale.value
    const h = Math.hypot(tx[2], tx[3])
    octx.fillRect(x, y - h, w, h)
  }
}

async function renderPage(): Promise<void> {
  if (!doc.value) return
  const page = await doc.value.getPage(currentPage.value)
  const viewport = page.getViewport({ scale: scale.value })
  const canvas = canvasRef.value
  const overlay = overlayRef.value
  if (!canvas || !overlay) return

  detachRender()
  canvas.width = Math.floor(viewport.width * dpr)
  canvas.height = Math.floor(viewport.height * dpr)
  canvas.style.width = `${Math.floor(viewport.width)}px`
  canvas.style.height = `${Math.floor(viewport.height)}px`
  overlay.width = canvas.width
  overlay.height = canvas.height
  overlay.style.width = canvas.style.width
  overlay.style.height = canvas.style.height

  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  const task = page.render({ canvasContext: ctx, viewport })
  renderTask.value = task as unknown as { cancel: () => void }
  try {
    await task.promise
  } catch (err) {
    if ((err as { name?: string })?.name === 'RenderingCancelledException') return
    throw err
  }
  await drawHighlights(page, viewport as { transform: number[] })
}

async function loadDoc(): Promise<void> {
  pdfError.value = false
  loading.value = true
  detachRender()
  doc.value = null
  numPages.value = 0
  currentPage.value = 1
  pageTexts.value = []
  pageItems.value = []
  matches.value = []
  matchIndex.value = 0
  query.value = ''
  if (!props.src) {
    loading.value = false
    return
  }
  try {
    const loadingTask = pdfjsLib.getDocument({
      url: props.src,
      // Blob URL 已经由调用方通过 Axios 完成鉴权，不应再要求 PDF.js
      // 对 blob: 地址附带 HTTP 凭据；部分浏览器会因此直接拒绝加载。
      withCredentials: props.src.startsWith('http://') || props.src.startsWith('https://'),
      cMapUrl: '/pdf/cmaps/',
      cMapPacked: true,
      standardFontDataUrl: '/pdf/standard_fonts/',
    })
    const pdf = await loadingTask.promise
    doc.value = pdf
    numPages.value = pdf.numPages
    currentPage.value = 1
    fitWidth()
  } catch {
    // 非 PDF（图片/文本）PDF.js 解析失败 → 回退 iframe 原生渲染
    pdfError.value = true
  } finally {
    loading.value = false
  }
}

function zoomIn(): void {
  scale.value = Math.min(4, scale.value * 1.2)
  void renderPage()
}

function zoomOut(): void {
  scale.value = Math.max(0.2, scale.value / 1.2)
  void renderPage()
}

function prevPage(): void {
  if (currentPage.value > 1) {
    currentPage.value -= 1
    void renderPage()
  }
}

function nextPage(): void {
  if (currentPage.value < numPages.value) {
    currentPage.value += 1
    void renderPage()
  }
}

function onPageInput(): void {
  if (currentPage.value < 1) currentPage.value = 1
  if (currentPage.value > numPages.value) currentPage.value = numPages.value
  void renderPage()
}

async function ensureTexts(): Promise<void> {
  if (!doc.value || extracting.value) return
  if (pageTexts.value.length === doc.value.numPages) return
  extracting.value = true
  try {
    const texts: string[] = []
    const itemsArr: Array<Array<{ str: string; transform: number[]; width: number; height: number }>> = []
    for (let p = 1; p <= doc.value.numPages; p++) {
      const page = await doc.value.getPage(p)
      const tc = await page.getTextContent()
      const items = (tc.items as Array<{ str?: string; transform: number[]; width?: number; height?: number }>).map(
        (it) => ({
          str: it.str ?? '',
          transform: it.transform,
          width: it.width ?? 0,
          height: it.height ?? 0,
        }),
      )
      texts.push(items.map((i) => i.str).join(' '))
      itemsArr.push(items)
    }
    pageTexts.value = texts
    pageItems.value = itemsArr
  } finally {
    extracting.value = false
  }
}

async function onSearch(): Promise<void> {
  if (!query.value) {
    matches.value = []
    matchIndex.value = 0
    await renderPage()
    return
  }
  await ensureTexts()
  const q = query.value.toLowerCase()
  const ms: number[] = []
  pageTexts.value.forEach((t, idx) => {
    if (t.toLowerCase().includes(q)) ms.push(idx + 1)
  })
  matches.value = ms
  matchIndex.value = 0
  if (ms.length) {
    currentPage.value = ms[0]
  }
  await renderPage()
}

function gotoMatch(dir: number): void {
  if (!matches.value.length) return
  let i = matchIndex.value + dir
  if (i < 0) i = matches.value.length - 1
  if (i >= matches.value.length) i = 0
  matchIndex.value = i
  currentPage.value = matches.value[i]
  void renderPage()
}

function onResize(): void {
  void renderPage()
}

onMounted(() => {
  void loadDoc()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  detachRender()
  doc.value?.destroy()
  doc.value = null
})

watch(
  () => props.src,
  () => {
    void loadDoc()
  },
)
</script>

<template>
  <div class="pdf-viewer" :style="{ height }">
    <div class="pdf-toolbar">
      <el-button-group>
        <el-button size="small" @click="zoomOut">－</el-button>
        <el-button size="small" @click="zoomIn">＋</el-button>
      </el-button-group>
      <span class="tb-text">{{ Math.round(scale * 100) }}%</span>
      <el-button size="small" @click="fitWidth">适应宽度</el-button>
      <el-button size="small" @click="fitPage">适应页面</el-button>
      <el-divider direction="vertical" />
      <el-button size="small" :disabled="currentPage <= 1" @click="prevPage">上一页</el-button>
      <span class="tb-text">第 {{ currentPage }} / {{ numPages }} 页</span>
      <el-input
        size="small"
        v-model.number="currentPage"
        style="width: 72px"
        @change="onPageInput"
      />
      <el-button size="small" :disabled="currentPage >= numPages" @click="nextPage">下一页</el-button>
      <el-divider direction="vertical" />
      <el-input
        size="small"
        v-model="query"
        placeholder="搜索文本"
        style="width: 150px"
        @keyup.enter="onSearch"
      />
      <el-button size="small" @click="onSearch">搜索</el-button>
      <el-button size="small" :disabled="!matches.length" @click="gotoMatch(-1)">上一个</el-button>
      <el-button size="small" :disabled="!matches.length" @click="gotoMatch(1)">下一个</el-button>
      <span v-if="matches.length" class="tb-text">
        第 {{ matchIndex + 1 }} / {{ matches.length }} 个匹配
      </span>
      <span v-if="label" class="tb-label">{{ label }}</span>
    </div>

    <div ref="containerRef" class="pdf-body" v-loading="loading">
      <template v-if="!pdfError">
        <div class="pdf-canvas-wrap">
          <canvas ref="canvasRef" class="pdf-canvas" />
          <canvas ref="overlayRef" class="pdf-overlay" />
        </div>
      </template>
      <iframe v-else :src="src" class="pdf-fallback" title="预览" />
    </div>
  </div>
</template>

<style scoped>
.pdf-viewer {
  display: flex;
  flex-direction: column;
  border: 1px solid #ebeef5;
}

.pdf-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px 8px;
  border-bottom: 1px solid #ebeef5;
  background: #fafafa;
}

.tb-text {
  font-size: 13px;
  color: #606266;
}

.tb-label {
  margin-left: auto;
  font-size: 13px;
  font-weight: 600;
  color: #303133;
}

.pdf-body {
  flex: 1;
  overflow: auto;
  padding: 12px;
  background: #525659;
}

.pdf-canvas-wrap {
  position: relative;
  display: inline-block;
  margin: 0 auto;
}

.pdf-canvas {
  display: block;
  box-shadow: 0 0 6px rgba(0, 0, 0, 0.4);
}

.pdf-overlay {
  position: absolute;
  left: 0;
  top: 0;
  pointer-events: none;
}

.pdf-fallback {
  width: 100%;
  height: 100%;
  border: 0;
  background: #fff;
}
</style>
