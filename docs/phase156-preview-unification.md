# Phase 156 · 预览统一为一个弹窗 + 文件材料操作列简化

> 状态：**已实施**（2026-10-18）
> 基线：`9d6f747`（Phase 155 已部署）
> 前置：Phase 155（`docs/phase155-material-preview.md`）、Phase 154（`docs/phase154-material-model-convergence.md`）
> 纯前端改动：后端 `material-preview` / `material-file` / `replace_material_file` **一行未动**

---

## 0. 一句话

所有「普通预览」从**两套交互**收敛为**一个弹窗**：`MainLayout` 挂一个 `<PdfPreviewDialog>`，
各页面只写 `usePdfPreview().openPdfPreview({ title, load, download })`；
文件材料操作列不再被独立的「替换」占一格，换文件收进 `⋯ → 重新上传文件`。

---

## 1. 改之前：同一个动作两套交互

| 材料 / 入口 | 打开方式 | 用户感受 |
|---|---|---|
| 文件材料（Word / Excel / 图片…） | 页面内**弹窗**（Phase 155 的 `MaterialPreviewDialog`） | 不丢上下文，关掉就回来 |
| 在线表格材料 | `window.open` **新标签页** | 离开页面、回来不知看到哪 |
| 历史版本（内容快照） | `window.open` **新标签页** | 同上，且标签关不掉就一直在 |
| 归档文件版本 | `window.open` **新标签页** | 同上 |

同一个「预览」按钮，点了之后一个在弹窗里、一个开新页 —— 这是要收敛的核心问题。
新标签页还会**丢上下文**：审核对照被拆散，用户关标签前不知道看的是哪份。

---

## 2. 改之后：一个组件 + 一个 composable

```text
usePdfPreview().openPdfPreview({ title, load, download? })
        │  ① 取数（Blob → createObjectURL；string → 直接用）
        │  ② requestSeq 竞态守卫：加载中关闭 / 切到另一份 → 迟到响应一律丢弃
        │  ③ 关闭 / 卸载 → revokeObjectURL（自己建的才回收）
        ▼
<PdfPreviewDialog>   ← 只在 MainLayout 挂一次（页面切换不重建）
        │  PdfViewer 70vh + loading + el-result 错误态
        ▼
     footer：[下载原件]? [关闭]
```

| 文件 | 角色 |
|---|---|
| `src/components/PdfPreviewDialog.vue` | **只渲染**，不取数、不持显隐状态（`emit('update:visible')` / `emit('closed')`） |
| `src/composables/usePdfPreview.ts` | **全部逻辑**：取数、blob 回收、`requestSeq` 竞态、loading / 错误文案 |
| `src/layouts/MainLayout.vue` | 挂**唯一**实例；用 `toRefs` 把字段平铺成顶层 ref 再绑定 |

### 2.1 为什么挂在 `MainLayout`

- 页面切换**不销毁**弹窗 → 同一时间只有一份 blob、一个 `PdfViewer`；
- 审核弹窗（`TaskCenterView`）里点预览，不会在本页再叠一层 `el-dialog`；
- 以后新增「预览」入口时，不用再想「弹窗该挂哪里」。

### 2.2 绑定的坑（务必保留这条注释）

```vue
<!-- MainLayout.vue -->
<PdfPreviewDialog :visible="pdfPreviewVisible" ... />
```

`const { visible: pdfPreviewVisible } = toRefs(pdfPreview)` 之后模板才会**自动解包**。

**不要**写成下面两种（Phase 156 首版就踩了）：

```vue
<PdfPreviewDialog v-bind="pdfPreview" />          <!-- 传进去的对象里是 ref，不逐字段解包 -->
<PdfPreviewDialog :visible="pdfPreview.visible" /> <!-- 嵌在普通对象里的 ref，模板不解包 -->
```

两种写法 attr 收到的是 `RefImpl` 对象 → `Invalid prop: type check failed for prop "visible".
Expected Boolean, got Object`，且弹窗**永远停在**「正在生成预览…」。

> 小结：**Vue 只解包 setup 返回值顶层的 ref**。`<script setup>` 里要 `toRefs` 平铺，
> 选项式 `setup()` 里要 `return { ...preview }`。

---

## 3. API 层：只取数，不决定打开方式

| 改前 | 改后 | 说明 |
|---|---|---|
| `previewFormPdf(instanceId)`（内部 `window.open` + `setTimeout(revoke)`） | `fetchFormPdfBlob(instanceId): Promise<Blob>` | 只返回 Blob |
| `previewRevisionPdf(revisionId)` | `fetchRevisionPdfBlob(revisionId): Promise<Blob>` | 只返回 Blob |
| `api/archives.ts` 内联一份同端点实现 | `export { fetchRevisionPdfBlob } from './forms'` | 同一端点两处各写一份会悄悄漂移 |

`previewMaterialPdf`（Phase 155 的文件材料通道）**未改动**。

> 原则：**API 层不该知道「弹窗还是新页」**。打开方式是 UI 决策，写在 UI 层。

---

## 4. 四个调用点

| 位置 | 数据来源 | 下载按钮 |
|---|---|---|
| `ArchiveEntryContent.previewRow` ① 存量 PDF | 预览票据 `content_url`（字符串直链） | 下载归档 PDF |
| `ArchiveEntryContent.previewRow` ② 在线表格 | `fetchFormPdfBlob(instanceId)` | `downloadFormPdfRendered` |
| `ArchiveEntryContent.previewRow` ③ 文件材料 | `previewMaterialPdf(entryId)` | 「下载原件」→ `downloadMaterialFile` |
| `ArchiveEntryContent.onPreviewFileVersion` | 预览票据 `content_url` | 视 `versionDialogEntry` |
| `ArchiveHistoryTab.previewRevision` | `fetchRevisionPdfBlob(revisionId)` | 无 |
| `TaskCenterView.onPreviewReviewFile` | `previewMaterialPdf(material_id)` | 「下载原件」 |
| `FormFillView.onPreviewPdf` | `fetchFormPdfBlob(instanceId)` | `downloadFormPdfRendered` |

### 4.1 必须 `await`，不要 `void`

```ts
// ✅
await pdfPreview.openPdfPreview({ ... })

// ❌ —— 行级防连点（previewingKeys / pdfBusyEntryId / previewing）在取数前就复位
void pdfPreview.openPdfPreview({ ... })
```

首次渲染约 5s（含 soffice），`MAX_CONCURRENT_SOFFICE=1` —— 连点会排出一串转换。
`openPdfPreview` 返回 Promise，**await 它**防连点才真正覆盖取数期间。

### 4.2 存量 PDF 用票据直链，不包 Blob

`PdfViewer` 里的 PDF.js 走 Range 分段加载（206/416），票据本来就是为这条路设计的。
包成 Blob 会把整份 PDF 一次读进内存。所以 `load: async () => ticket.content_url as string`。

---

## 5. 文件材料操作列：`⋯` 收口

| 行状态 | 操作列 |
|---|---|
| 在线表格材料 | 修改 · 预览 · 下载 · 删除 |
| 文件材料（`attachment_count > 0`） | 修改 · 预览 · 下载 · 删除 · **⋯**（内含「重新上传文件」） |
| 文件材料（`attachment_count === 0`） | 修改 · 预览 · **上传文件** · 下载 · 删除 |
| `can_edit` / `can_delete` 为 false | 按能力位裁剪 |

### 5.1 为什么不能直接删掉「替换」

两条硬约束：

1. **空材料**没有别的上传入口 → 删了就没法上传第一份文件；
2. **最后一份材料不允许删除**（后端 `_ensure_not_last_material`）→ 用户永远换不了文件。

所以是「降低视觉权重」，**不是删能力**：`⋯` 下的「重新上传文件」调的还是
同一个 `replaceMaterialFile`（原地换文件、不新建材料、`entry_id` 不变）。

---

## 6. 测试

| 文件 | 状态 | 覆盖 |
|---|---|---|
| `src/phase156PreviewUnification.spec.ts` | **新增**（20 条） | 弹窗只挂一次 / API 只取数 / 四个调用点都 await / `⋯` 收口 / 全仓无 `window.open` |
| `src/phase155MaterialPreview.spec.ts` | 重写（39 条） | 弹窗宿主改为 `usePdfPreview` + `PdfPreviewDialog`；错误路径 / 竞态 / blob 回收保留 |
| `src/components/ArchiveEntryContent.spec.ts` | 更新 | 操作列新结构（含 `⋯`）；预览改 `openPdfPreview`；新增 `⋯ → replace` 用例 |
| `src/components/ArchiveHistoryTab.spec.ts` | 更新 | `fetchRevisionPdfBlob` + 惰性 `load`；防连点 |
| `src/phase78ArchivedAmend.spec.ts` | 更新 | `window.open` 断言改为「交给统一弹窗」 |
| `src/phase87MaintenanceListParity.spec.ts` | 更新 | `fetchRevisionPdfBlob` |
| `src/phase106MaterialAggregation.spec.ts` | 更新 | 文件材料换文件走 `⋯`，能力不变 |
| `src/phase121AttachmentEntrySplit.spec.ts` | 更新 | `fetchFormPdfBlob` |
| `src/phase101ReviewDialogDetail.spec.ts` | 更新 | 审核弹窗改 `openPdfPreview` |

**反向守卫**：`.vue` / `.ts` 去掉注释后不许再出现 `window.open`；
文件材料行 `not.toContain('替换')`；页面组件不许自己挂 `<PdfPreviewDialog>`。

---

## 7. 刻意保留的

- **审核双栏对比**（`TaskCenterView.openArchiveCompare`）**不动** —— 那是「两份并排比」，
  不是「看一份」，合并进单栏弹窗反而丢掉对照能力。
- `responseType: 'blob'` 不变（下载 / 预览都要 Blob）。
- 后端三处端点不动。

---

## 8. 手动验收清单

1. 文件材料点「预览」→ 弹窗，`PdfViewer` 70vh，首次约 5s 有 loading 文案。
2. 在线表格材料点「预览」→ **同一个**弹窗（不再开新标签）。
3. 历史记录里点版本「预览」→ 同一个弹窗。
4. 材料「文件版本」弹窗里点某版本「预览」→ 同一个弹窗。
5. 审核弹窗里点文件材料「预览」→ 同一个弹窗（不再在本页叠一层）。
6. 审核的「对比」仍打开双栏对照。
7. 空文件材料行有「上传文件」；已有文件行**没有**独立「替换」，`⋯` 里有「重新上传文件」。
8. 关闭弹窗后：没有残留标签页、没有残留 blob URL（DevTools Memory 里 `blob:` 计数不增长）。
