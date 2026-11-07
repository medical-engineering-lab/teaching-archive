/**
 * 统一的 PDF 预览控制器（Phase 156 建立 → **Phase 161 改为全站单例**）。
 *
 * 全站**只有这一份**预览逻辑：`MainLayout` 挂一个 `<PdfPreviewDialog>` + 一份本 composable
 * 的返回值，各页面只调 `openPdfPreview(...)`。页面里不再出现 `window.open`（反向守卫有测试钉）。
 *
 * ```text
 * openPdfPreview({
 *   title: '结题报告.docx',
 *   load: () => previewMaterialPdf(entryId),   // 返回 Blob（走后端渲染 / 转换）
 *   download: () => downloadMaterialFile(entryId, name),   // 可选
 * })
 * ```
 *
 * `load()` 两种返回：
 * - **Blob** → `URL.createObjectURL` 建地址（Word/Excel 这类**必须**先在后端转 PDF，
 *   浏览器不能内联渲染 Office 文件，`window.open(blob)` 只会触发下载、文件名还是 UUID）；
 * - **string** → 直接用（预览票据 `ticket.content_url`，后端 inline、票据自带鉴权）。
 *   注意：**不要**把票据地址换成 `fetch` 取 Blob —— `PdfViewer` 用 Range 分段加载，
 *   `No 'Access-Control-Allow-Origin'` 之类的问题都靠同源 + 票据解决的。
 *
 * ---
 *
 * ## Phase 161：为什么必须是**模块级单例**
 *
 * Phase 156 把逻辑收进 composable 了，但状态仍然定义在 `usePdfPreview()` **函数体内** ——
 * 每个调用方（`MainLayout` / `TaskCenterView` / `ArchiveEntryContent` / `ArchiveHistoryTab` /
 * `FormFillView`）各拿到一套独立的 `visible` / `src` / `requestSeq`。
 * 而全站**只有一个** `<PdfPreviewDialog>`，它绑定的是 `MainLayout` 那一套；
 * 页面调 `openPdfPreview` 改的是**自己**那一套 ⇒ 弹窗永远不动 —— 这就是
 * 「点预览没有任何反应」的根因（不是后端、不是转 PDF 慢，是状态根本不在一个盒子里）。
 *
 * 所以：状态、`requestSeq`、`downloadFn`、`ownedBlobUrl` 全部提到**模块级**，
 * `usePdfPreview()` 只返回同一个 `reactive` 单例（谁调都是同一份）。
 *
 * ## 三条铁律（Phase 155 §3 P3 的教训，这里继续成立）
 * 1. **只认最后一次请求**（`requestSeq`）：加载中关闭 / 连续打开另一份时，迟到响应一律丢弃；
 * 2. **blob 谁建谁回收**：关闭、被新请求取代、`dispose()` 三处都要 `revokeObjectURL`；
 * 3. **错误原样上屏**：`err.message` 是后端原文（`messageForCode` 已换中文），不做二次改写。
 *
 * ## 为什么这里**没有** `onBeforeUnmount`
 *
 * 早先 composable 内部挂了 `onBeforeUnmount` 回收 blob。单例之后那条钩子变成灾难：
 * 它绑在**第一个调用 usePdfPreview 的组件**上 —— 那个组件（某个页面）一卸载就把**全局**
 * 预览状态清空，正在看的预览被别的页面顺手关掉。
 * 现在改成显式 `dispose()`，只由 `MainLayout`（真正持有弹窗的那一层）在卸载时调一次。
 */
import { reactive, ref } from 'vue'
import { notifyError } from '@/utils/notify'

/** `load()` 的返回：Blob（现场生成）或已经是可访问的地址。 */
export type PdfPreviewSource = Blob | string

export interface PdfPreviewOpenOptions {
  /** 弹窗标题（材料名 / 表格名 / 版本号）。 */
  title?: string
  /** 取数：Blob → 建 object URL；string → 直接当 `src`。 */
  load: () => Promise<PdfPreviewSource>
  /** 「下载」按钮：不传则不渲染该按钮。 */
  download?: () => Promise<void>
  /** 「下载」按钮文案，默认「下载」。 */
  downloadLabel?: string
}

const DEFAULT_DOWNLOAD_LABEL = '下载'

/* --------------------------------------------------------------------------- *
 * 模块级状态（全站唯一一份）
 * --------------------------------------------------------------------------- */

const visible = ref(false)
const title = ref('')
const src = ref('')
const loading = ref(false)
const errorText = ref('')
const downloading = ref(false)
/** 有 `download` 才显示按钮；文案随 open 变化。 */
const downloadLabel = ref('')

/**
 * 请求序号 —— 只认**最后一次**发起的那笔。
 *
 * 递增时机：`openPdfPreview` 每次 `++`（新开即作废上一笔）、`close()`、`onDialogClosed()`、
 * `dispose()`。⚠️ `dispose()` 里**必须**也递增：否则弹窗刚被拆掉时在飞的请求回来还会写状态。
 */
let requestSeq = 0

/**
 * 当前这轮打开的下载函数。
 *
 * ⚠️ 必须与**这次 open** 绑定：不能从模板直接读 `options.download` ——
 * 用户连开两份时，旧弹窗若还残留会被后一次覆盖（`requestSeq` 保证取数不串，下载同理）。
 */
let downloadFn: (() => Promise<void>) | null = null

/** 当前 src 是否是我们自己建的对象 URL（只有这种才 revoke）。 */
let ownedBlobUrl = ''

/** 回收自己建的 blob（票据直链不能 revoke）。 */
function releaseBlob(): void {
  if (ownedBlobUrl) {
    URL.revokeObjectURL(ownedBlobUrl)
    ownedBlobUrl = ''
  }
  src.value = ''
}

/** 清掉「这一次」的下载态（关闭 / 关闭动画结束 共用）。 */
function resetDownloadState(): void {
  downloadFn = null
  downloadLabel.value = ''
  downloading.value = false
}

/** 关闭（不等动画）：作废在飞请求，立即回收 blob。 */
function close(): void {
  requestSeq += 1
  visible.value = false
  loading.value = false
  errorText.value = ''
  resetDownloadState()
  releaseBlob()
}

function applyTitle(value: string | undefined): void {
  const text = (value ?? '').trim()
  title.value = text || '预览'
}

async function openPdfPreview(options: PdfPreviewOpenOptions): Promise<void> {
  // 新开一份 = 上一份彻底作废（包括它可能还在飞的请求与已建好的 blob）
  requestSeq += 1
  const seq = requestSeq

  releaseBlob()
  errorText.value = ''
  applyTitle(options.title)
  downloadFn = options.download ?? null
  downloadLabel.value = options.download
    ? (options.downloadLabel?.trim() || DEFAULT_DOWNLOAD_LABEL)
    : ''
  loading.value = true
  visible.value = true

  try {
    const result = await options.load()
    // 已被关闭 / 已被新一次 open 取代 → 丢弃，不建 URL（否则泄漏且用户看不到）
    if (seq !== requestSeq) return
    if (typeof result === 'string') {
      src.value = result
    } else {
      // `typeof result !== 'string'` 在测试里可能是 `{ data: Blob }` 形状的桩 → 兜一层
      const blob = result instanceof Blob ? result : new Blob([result])
      ownedBlobUrl = URL.createObjectURL(blob)
      src.value = ownedBlobUrl
    }
  } catch (err) {
    if (seq !== requestSeq) return
    errorText.value = err instanceof Error ? err.message : '预览生成失败，请下载原件'
  } finally {
    // 只有最新那笔才有资格关 loading，否则旧请求结束会把新请求的转圈关掉
    if (seq === requestSeq) loading.value = false
  }
}

async function runDownload(): Promise<void> {
  const fn = downloadFn
  if (!fn || downloading.value) return
  downloading.value = true
  try {
    await fn()
  } catch (err) {
    // Phase 167 §7：下载请求统一 `silent: true`（错误要原样解包，不能让拦截器先弹
    // 「请求失败」），所以**这里**必须把后端原文补上屏 —— 否则下载失败会一声不响。
    notifyError(err instanceof Error ? err.message : '下载失败', { force: true })
  } finally {
    downloading.value = false
  }
}

/** 关闭动画结束：再兜一次（迟到的响应在这里也一定被作废）。 */
function onDialogClosed(): void {
  requestSeq += 1
  visible.value = false
  loading.value = false
  errorText.value = ''
  resetDownloadState()
  releaseBlob()
}

/**
 * 页面壳卸载时的**唯一**清理入口（`MainLayout` 的 `onBeforeUnmount` 调）。
 *
 * 语义 = 旧的 `onBeforeUnmount` 内容（作废在飞请求 + 回收 blob），但**归属变了**：
 * 只由持有弹窗的那一层调，不会被某个页面的卸载顺手触发。
 * 其余状态一并复位，避免退出登录后重登还残留上一次的标题 / 错误文案。
 */
function dispose(): void {
  requestSeq += 1
  visible.value = false
  loading.value = false
  errorText.value = ''
  title.value = ''
  resetDownloadState()
  releaseBlob()
}

/**
 * 仅供测试：把单例状态复位到「从未打开过」。
 *
 * ⚠️ **不调用 `revokeObjectURL`**：测试里 `URL.revokeObjectURL` 是带计数的桩，
 * 复位顺手 revoke 会让「本次打开只建了 1 个 URL」这类断言莫名其妙多出一条回收记录。
 * 生产路径的回收走 `close` / `onDialogClosed` / `dispose`，这个钩子只在 vitest 里用。
 */
export function __resetPdfPreviewForTest(): void {
  requestSeq += 1
  visible.value = false
  title.value = ''
  src.value = ''
  loading.value = false
  errorText.value = ''
  downloading.value = false
  downloadLabel.value = ''
  downloadFn = null
  ownedBlobUrl = ''
}

/**
 * 全站唯一的控制器。
 *
 * `reactive()` 包一层而不是裸对象：调用方习惯 `toRefs(pdfPreview)` 平铺给模板，
 * 而 `toRefs()` 对**非响应式对象**只会逐键读取并打
 * `[Vue warn] toRefs() expects a reactive object but received a plain one`。
 * `reactive({ ...refs })` 内部对 ref 会自动解包（读是值、写回 `.value`），
 * 所以 `toRefs` 拿到的仍是真正的响应式源。
 */
const preview = reactive({
  visible,
  title,
  src,
  loading,
  errorText,
  downloading,
  downloadLabel,
  openPdfPreview,
  close,
  runDownload,
  onDialogClosed,
  dispose,
})

export type PdfPreviewController = typeof preview

/**
 * 取**同一个**全站单例（Phase 161）。
 *
 * 不要在这里 `return reactive({...})` 新建对象、也不要再定义任何 `ref` ——
 * 一旦「每个调用方一套」，页面点预览就又会没反应（Phase 161 修的正是这个）。
 */
export function usePdfPreview(): PdfPreviewController {
  return preview
}
