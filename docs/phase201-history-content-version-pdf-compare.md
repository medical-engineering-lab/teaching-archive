# Phase 201：历史记录内容版本对比改为双 PDF 预览，文件版本管理下线

> 状态：已实施（前端批次 C），四道前端门禁全绿。
> 面向对象：WorkBuddy。
> 本方案**覆盖 Phase 197 中“文件版本对比 + 管理文件版本”的口径**。
> 用户最终要求：历史记录里的对比必须对比**内容版本**，并把选中的两个内容版本各自渲染成 PDF 后并排展示。
> 本轮仅改前端，零后端接口、零数据库迁移。

## 一、最终产品口径

历史记录页：

- 每个材料组继续展示内容版本表：`v1 / v2 / v3 ...`；
- 版本来源是 `archive_revision` 内容快照；
- 对比入口名为「内容版本对比」；
- A/B 下拉只能选择该材料组里的内容版本；
- 点击对比后，调用现有内容版本 PDF 渲染接口，各取 A/B 版本的 PDF；
- 弹窗左右并排显示两份 PDF；
- 不再显示字段差异表；
- 不再显示「管理文件版本」；
- 不再比较 `archive_version` 文件版本；
- 不再提供文件版本的预览 / 下载 / 删除 / 转换重试 UI。

## 二、必须撤掉的 Phase 197 内容

从历史记录页彻底移除：

```text
文件版本对比
管理文件版本
文件版本管理弹窗
文件版本 A/B 下拉
文件版本预览
文件版本下载
文件版本删除
文件版本转换重试
```

同时清理：

- `ArchiveVersionCompareDialog.vue`
- `utils/archiveVersions.ts`
- `phase197HistoryFileVersionCompare.spec.ts`
- `ArchiveHistoryTab.vue` 中：
  - `versions` prop
  - `versionsForEntry`
  - `fileVersionsOf`
  - `compareBlockedReason`
  - `manageVisible` / `manageEntryId` / `manageVersions`
  - `onPreviewFileVersion`
  - `onDownloadFileVersion`
  - `onDeleteVersion`
  - `onRetryConversion`
  - 文件版本弹窗模板
- `ArchiveDetailDrawer.vue` / `ArchiveContentTab.vue` 中仅为历史文件版本对比透传的 `versions` prop。

如果其它页面仍使用这些工具/接口，保留其原调用；不得为了删除本页入口而误删公共 API。

## 三、保留的功能

历史记录页继续保留：

- 内容版本表；
- 内容版本预览；
- 内容版本回退；
- 内容版本删除（非当前版本）；
- 只显示最近 5 条 + 查看更多；
- 项目档案“整档提交与回退记录”；
- 维护档案材料分组；
- 权限与只读能力位。

仅替换：

```text
旧：材料内对比 → 字段差异表
现：内容版本对比 → A/B 两个版本 PDF 并排
```

## 四、数据源和接口

### 4.1 内容版本

材料组：

```text
GET /archive-entries/{entry_id}/revisions
→ ArchiveEntryRevision[]
```

项目档案整档版本：

```text
GET /archives/{archive_id}/archive-revisions
→ ArchiveRevisionRow[]
```

每行至少包含：

```ts
interface CompareRevision {
  revision_id: number
  revision_no: number
  change_type: 'save' | 'submit' | 'restore' | 'attachment'
  created_at: string
}
```

### 4.2 PDF 渲染

已存在接口：

```text
GET /archive-forms/revisions/{revision_id}/pdf/render
```

前端现有函数：

```ts
fetchRevisionPdfBlob(revisionId: number): Promise<Blob>
```

要求：

- A/B 各自调用一次；
- `Blob` 转 `URL.createObjectURL`；
- `PdfViewer` 双侧显示；
- 弹窗关闭 / 卸载时 `URL.revokeObjectURL`；
- 不新增后端接口；
- 不使用 `archive_version` 文件版本票据。

## 五、组件设计

新增共享组件：

```text
frontend/src/components/RevisionPdfCompareDialog.vue
```

建议 props：

```ts
interface Props {
  modelValue: boolean
  title?: string
  revisions: CompareRevision[]
  initialAId?: number | null
  initialBId?: number | null
}
```

职责：

1. A/B 下拉候选 = 传入的同一组内容版本；
2. 默认 A = 最新内容版本；
3. 默认 B = 第二新的内容版本；
4. 选择变化后调用 `fetchRevisionPdfBlob()`；
5. 左右并排显示 PDF；
6. 少于 2 个版本不打开；
7. A 与 B 相同时提示“请选择两个不同版本”；
8. 关闭时释放 Blob URL；
9. 不读取材料清单全局状态；
10. 不跨材料 / 不跨档案混入版本。

### 5.1 为什么不复用 `ArchiveVersionCompareDialog`

它是文件版本组件：

- props 是 `ArchiveVersionRow[]`；
- 数据源是 `createVersionPreviewTicket(versionId)`；
- 版本 id 是 `archive_version.id`。

本需求是：

- props 是 `archive_revision` 内容版本；
- 数据源是 `fetchRevisionPdfBlob(revision_id)`；
- 版本 id 是 `revision_id`。

两条链不能混用。

### 5.2 组件内部状态

```text
aId
bId
aBlobUrl
bBlobUrl
loadingA
loadingB
```

每次切换 A/B：

- 清空旧 URL；
- 重新拉对应 revision PDF；
- 失败时该侧显示错误占位；
- 不关闭弹窗。

## 六、历史记录页交互

### 6.1 材料组

每个材料组底部放：

```text
内容版本对比：[版本 A] ↔ [版本 B] [对比]
```

或保留按钮形式：

```text
[内容版本对比（共 N 个内容版本）]
```

两种实现只能选一种。

推荐：

```text
内容版本对比：[v3] ↔ [v2] [对比]
```

理由：最接近原“材料内对比”操作位置，用户不需要重新学习入口。

要求：

- A/B 下拉只列出 `group.revisions`；
- 1 个版本时下拉和按钮 disabled；
- 显示“仅 1 个内容版本，暂无可对比版本”；
- 不显示“管理文件版本”。

### 6.2 档案级整档版本

项目档案顶部已有“整档提交与回退记录”表。

建议同样提供：

```text
内容版本对比：[v2] ↔ [v1] [对比]
```

只为有 ≥2 条内容的档案级 revision 显示。

如果不想扩大范围，可先只做材料组；但组件仍按通用 revision 设计，后续可复用。

### 6.3 对比结果

原字段差异表：

```text
字段 / 版本 A / 版本 B
```

整块删除。

改为弹窗：

```text
[版本对比]
┌──────────── PDF A ────────────┬──────────── PDF B ────────────┐
│                              │                              │
│       v3 渲染 PDF            │       v2 渲染 PDF            │
│                              │                              │
└──────────────────────────────┴──────────────────────────────┘
```

## 七、默认选择规则

A：

```text
group.revisions[0]（已按 revision_no 倒序）
```

B：

```text
group.revisions[1]
```

如果后端顺序不保证，前端显式：

```ts
[...revisions].sort((a, b) => b.revision_no - a.revision_no)
```

不依赖接口顺序。

## 八、删除清单

### 组件

删除：

```text
frontend/src/components/ArchiveVersionCompareDialog.vue
frontend/src/utils/archiveVersions.ts
frontend/src/phase197HistoryFileVersionCompare.spec.ts
```

新增：

```text
frontend/src/components/RevisionPdfCompareDialog.vue
frontend/src/phase201HistoryContentVersionPdfCompare.spec.ts
```

### ArchiveHistoryTab

删除：

- 文件版本相关 import；
- 文件版本管理弹窗；
- 文件版本预览/下载/删除/重试；
- `versionsForEntry` 调用；
- “管理文件版本”按钮；
- “文件版本对比”文案。

保留：

- `fetchRevisionPdfBlob`；
- 内容版本预览；
- `getEntryRevision` 如仍有其它用途；
- 内容版本回退 / 删除。

### ArchiveDetailDrawer / ArchiveContentTab

删除仅为历史文件版本透传的 `versions` prop。

## 九、测试矩阵

### 组件

1. 默认 A/B 为最新两个内容版本；
2. A/B 下拉只包含传入 revisions；
3. 切换 A：
   - 调用一次 `fetchRevisionPdfBlob(A revision_id)`；
   - 左栏显示对应 PDF URL；
4. 切换 B：
   - 调用一次 `fetchRevisionPdfBlob(B revision_id)`；
   - 右栏显示对应 PDF URL；
5. A/B 相同 → 禁止打开或提示；
6. Blob URL 在关闭时 revoke；
7. 渲染失败 → 该侧显示错误占位；
8. 不调用 `createVersionPreviewTicket`。

### 历史记录页

1. 有 ≥2 个内容版本 → 显示“内容版本对比”；
2. 只有 1 个内容版本 → disabled + 原因；
3. 不显示“管理文件版本”；
4. 不渲染文件版本弹窗；
5. 字段差异表不存在；
6. 内容版本预览 / 回退 / 删除回归不变；
7. 项目档案“整档提交与回退记录”不变；
8. 不出现 `ArchiveVersionRow` / `versionsForEntry` / `createVersionPreviewTicket` 的文件版本对比调用。

### 回归

更新：

- `frontend/src/components/ArchiveHistoryTab.spec.ts`
- `frontend/src/phase87MaintenanceListParity.spec.ts`
- `frontend/src/phase89HistoryRecent5.spec.ts`
- 删除 / 重写 `phase197HistoryFileVersionCompare.spec.ts`
- 新增 `phase201HistoryContentVersionPdfCompare.spec.ts`

## 十、前端门禁

必须通过：

```text
npm run typecheck
npm run lint
npm run test
npm run build
```

预期：

- 0 TypeScript error；
- eslint 0 error（既有 warning 不新增）；
- 全量 vitest 全绿；
- vite build 通过。

## 十一、部署

- 仅前端；
- 无后端改动；
- 无数据库迁移；
- 部署前备份当前 `tams-frontend:latest` 为回滚标签；
- 构建 frontend 静态镜像；
- 只重建 frontend + restart nginx；
- 验收后检查前端资源哈希一致。

## 十二、验收标准

在历史记录页打开一个有多个内容版本的材料：

1. 页面显示“内容版本对比”入口；
2. A/B 下拉显示内容版本 `v3 / v2 / v1`；
3. 选择 `v3` 和 `v2`；
4. 点击对比；
5. 弹窗左侧显示 v3 的 PDF，右侧显示 v2 的 PDF；
6. 不显示字段差异表；
7. 页面不存在“管理文件版本”；
8. 不加载文件版本 list，不调用文件版本预览票据。

## 十三、明确禁止

1. 不允许再把 `archive_version` 文件版本当成内容版本对比；
2. 不允许保留“管理文件版本”入口；
3. 不允许把内容版本对比退回成字段文本差异表；
4. 不允许用整档 PDF 代替某条内容版本；
5. 不允许跨材料选择版本；
6. 不允许 A/B 选择相同版本后仍发起对比；
7. 不允许只改文案而不改数据源；
8. 不允许只改前端入口而让旧的 `ArchiveVersionCompareDialog` 继续被引用。

## 十四、一句话交付标准

**历史记录的材料内对比只认内容版本，选中两个 `archive_revision` 后分别渲染 PDF 并双栏展示；文件版本对比和“管理文件版本”全部下线。**

## 十五、实施记录（批次 C，前端）

### 15.1 新增

```text
frontend/src/components/RevisionPdfCompareDialog.vue
frontend/src/phase201HistoryContentVersionPdfCompare.spec.ts（12 条）
```

`RevisionPdfCompareDialog.vue` 与方案 §五 一致：

- props：`modelValue / title / revisions / initialAId / initialBId`；
- `sortedRevisions` 显式按 `revision_no` 倒序，不依赖接口顺序；
- 默认 A = 最新、B = 第二新；外部传入 `initialAId/initialBId` 时优先；
- `loadSide(side, revisionId)`：先 `revokeUrl(旧)` 再 `fetchRevisionPdfBlob(revisionId)` → `URL.createObjectURL`，
  回填前用 `idOf(side) !== revisionId` 做竞态校验，丢弃过期响应；
- `onPick` 检测到 A/B 相同则 `clearAll()`，不发起任何请求，并提示“请选择两个不同版本”；
- `watch(modelValue)` / `watch(revisions)` 均先判 `rows.length < 2` 直接返回（少于 2 个版本不拉 PDF）；
- `onBeforeUnmount(clearAll)`，关闭 / 卸载均 `URL.revokeObjectURL`；
- 全程不引用 `createVersionPreviewTicket`、`ArchiveVersionRow`，不跨材料混版本。

### 15.2 改造

`frontend/src/components/ArchiveHistoryTab.vue`：

- 移除 `ArchiveVersionCompareDialog` / `ArchiveVersionRow` / 文件版本 API / `versionsForEntry` /
  `fileVersionsOf` / `compareBlockedReason` / `AppFormDialog` 及整个文件版本管理弹窗；
- 移除 `versions`、`deleteMode` 两个 prop；
- 新增 `comparePicks`（**必须声明在 `load()` 之前**：`watch(..., {immediate:true})` 会在 setup 阶段
  触发 `load()`，否则 `Cannot access 'comparePicks' before initialization`）；
- `defaultPick` / `resetComparePicks` / `pickOf` / `onPickRevision` / `isSamePick` / `openRevisionCompare`；
- 模板：`content-version-bar`（`[版本 A] ↔ [版本 B] [对比]`）替换原 `file-version-bar`，
  只列 `group.revisions`，`<2` 个版本时下拉与按钮 disabled 并显示“仅 1 个内容版本，暂无可对比版本”；
- `RevisionPdfCompareDialog` 替换 `ArchiveVersionCompareDialog`。

`frontend/src/components/ArchiveDetailDrawer.vue`：删除仅为历史文件版本透传的 `:versions` / `:delete-mode`。

### 15.3 删除

```text
frontend/src/components/ArchiveVersionCompareDialog.vue
frontend/src/utils/archiveVersions.ts
frontend/src/phase197HistoryFileVersionCompare.spec.ts
```

### 15.4 回归测试调整

- `ArchiveHistoryTab.spec.ts`：去掉 Phase 197 文件版本 mock，补 `PdfViewer` stub，
  两条文件版本用例改写为 Phase 201 内容版本用例，`HistoryVm` 增加
  `compareVisible / compareTitle / compareRevisions / comparePicks`；
- `phase105PlanBAndStatusCollapse.spec.ts`：Phase 197 `deleteMode` / 文件版本断言 → Phase 201 删除断言；
- `phase98MaterialIntegrity.spec.ts` / `phase99ArchiveReviewPrompt.spec.ts` /
  `phase87MaintenanceListParity.spec.ts`：随入口/文案变更同步。

### 15.5 门禁结果

| 门禁 | 命令 | 结果 |
| --- | --- | --- |
| 类型检查 | `node node_modules/vue-tsc/bin/vue-tsc.js --noEmit` | 0 error |
| Lint | `node node_modules/eslint/bin/eslint.js .` | 0 error（3 条既有 warning，未新增） |
| 单测 | `node node_modules/vitest/vitest.mjs run` | 125 文件 / 1460 条全绿 |
| 构建 | `node node_modules/vite/bin/vite.js build` | 通过 |

零后端改动、零数据库迁移。部署按 §十一 执行（仅前端镜像 + nginx 重启）。
