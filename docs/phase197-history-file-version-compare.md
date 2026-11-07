# Phase 197：材料清单移除文件版本列，历史记录改用文件版本对比

> 状态：方案，待实施。
> 面向对象：WorkBuddy。
> 本轮只调整前端信息架构与版本比较入口；不新增后端接口、不改数据库、不改变归档产物生成逻辑。

## 一、用户需求

### 1.1 材料清单

材料清单目前有“文件版本”列，例如：

```text
v12（共 4 个版本）
```

点击后打开“文件版本”弹窗，弹窗内有：

- 文件版本列表；
- 预览 / 下载 / 删除；
- 版本对比（A/B 双栏 PDF 预览）。

用户要求：**材料清单不再显示“文件版本”这一列。**

### 1.2 历史记录

历史记录页按材料展示内容版本：

```text
材料 #374  共 3 个版本
v3 / v2 / v1
材料内对比：版本 A ↔ 版本 B [对比]
```

当前对比结果是一个字段差异表：

- 字段；
- 版本 A；
- 版本 B；
- 有变化的行高亮。

用户认为这套字段差异表不如材料清单里的“文件版本对比”好用。要求：

> 把历史记录里的“材料内对比”替换为文件版本的 A/B 双栏 PDF 对比。

## 二、现状：两套“对比”不是同一类数据

### 2.1 材料清单的文件版本对比

数据源：

```text
ArchiveDetail.versions
→ ArchiveVersionRow
→ archive_version / 归档 PDF / 文件版本
```

打开方式：

```text
材料清单「文件版本」列
→ 文件版本弹窗
→ 版本对比
→ createVersionPreviewTicket(versionId)
→ PdfViewer 双栏渲染
```

特点：

- 比较的是**实际 PDF 文件**；
- A/B 各选一个文件版本；
- 左右并排显示 PDF；
- 有转换未完成时提示“稍后重试”；
- 不可跨材料比较，只比较当前材料对应的文件版本。

### 2.2 历史记录当前的材料内对比

数据源：

```text
GET /archive-entries/{entry_id}/revisions
→ ArchiveEntryRevision
→ GET /archive-entries/{entry_id}/revisions/{revision_id}
→ content_json
→ entryDiffRows()
→ 字段差异表
```

特点：

- 比较的是 `archive_revision` 的**内容快照**；
- 保存、提交、回退、附件变更都可能形成一条 revision；
- 对比结果是字段级文本表，不是 PDF；
- 文件版本数量通常少于内容版本数量，因为只有提交产生归档 PDF。

结论：这不是把现有文本差异换一种样式，而是**把对比入口改为另一条数据链**。必须明确 UI 文案，避免用户误以为 `v1/v2/v3` 内容版本和文件版本一一对应。

## 三、整改目标

1. 材料清单不再显示“文件版本”列；
2. 材料清单不再提供“文件版本”弹窗入口；
3. 历史记录每组材料下不再显示旧“材料内对比”下拉框和字段差异表；
4. 历史记录每组材料下改为“文件版本对比”按钮；
5. 点击后复用现有 A/B 双栏 PDF 预览组件；
6. 默认 A = 当前文件版本，B = 上一个文件版本；
7. 文件版本不足 2 个时按钮置灰并给出原因；
8. 不跨材料串版本，不把整档 PDF 当成材料文件版本；
9. 不改预览、回退、删除内容版本的既有功能；
10. 不新增后端接口、不改数据库。

## 四、前端信息架构

### 4.1 材料清单改造

从 `ArchiveEntryContent.vue` 的材料表删除：

```text
文件版本 列
```

同时删除或停用该列对应的：

- `openVersionDialog(row)` 入口；
- 文件版本弹窗的调用入口；
- “版本对比”在文件版本弹窗中的入口；
- 与材料清单列相关的 `versionSummary()` 展示。

保留：

- 材料名；
- 协作人状态；
- 编号；
- 提交人 / 归属人；
- 提交时间；
- 内容版本；
- 截止；
- 预览 / 下载 / 修改 / 删除等现有操作；
- 当前材料的普通预览与下载。

注意：文件版本弹窗中的逐版本预览 / 下载 / 删除不再从材料清单进入。若后续仍有管理需求，应在历史记录页另行设计，不在本方案中偷偷塞回材料清单。

### 4.2 历史记录改造

每个材料折叠组当前结构：

```text
材料标题 + 共 N 个版本
版本表格（内容 revision）
查看更多
材料内对比：[版本 A] ↔ [版本 B] [对比]
差异表
```

改为：

```text
材料标题 + 共 N 个内容版本
版本表格（内容 revision；预览 / 回退 / 删除保持不变）
查看更多
文件版本对比：[版本 v12] ↔ [版本 v8] [打开对比]
```

要求：

- 使用“文件版本”标签，不写“材料内对比”；
- 不再请求 `getEntryRevision()` 做字段对比；
- 不再调用 `entryDiffRows()`；
- 不再加载字段中文名映射；
- 旧差异表和相关状态整体删除；
- 版本不足 2 个时显示“仅 1 个文件版本，暂无可对比版本”，按钮 disabled；
- 没有文件版本时显示“暂无文件版本（提交后生成）”。

### 4.3 文件版本数量与内容版本数量

历史记录组头仍显示内容版本数（现有语义不变）。

文件版本对比按钮单独显示文件版本数量，例如：

```text
文件版本对比（共 4 个文件版本）
```

不得把内容版本 `v3` 当成文件版本 `v12`。

## 五、组件设计

### 5.1 新增共享组件

建议新增：

```text
frontend/src/components/ArchiveVersionCompareDialog.vue
```

职责：

- 接收文件版本列表；
- A/B 下拉选择；
- 默认 A/B；
- 调用 `createVersionPreviewTicket()`；
- 处理 pending / 转换失败；
- 用 `PdfViewer` 双栏渲染；
- 暴露 `update:modelValue` 关闭。

建议 props：

```ts
interface Props {
  modelValue: boolean
  title?: string
  versions: ArchiveVersionRow[]
}
```

建议 emits：

```ts
update:modelValue
```

约束：

- 组件内不得自行拼权限；
- 组件内不得读取材料清单全局选中的材料；
- 版本列表必须由调用方精确传入；
- A/B 只能在同一份 `versions` 列表中选择。

### 5.2 文件版本映射 helper

从 `ArchiveEntryContent.vue` 抽出纯函数：

```text
frontend/src/utils/archiveVersions.ts
```

建议函数：

```ts
export function versionsForEntry(
  entry: ArchiveEntry,
  allVersions: ArchiveVersionRow[],
): ArchiveVersionRow[]
```

规则必须与现有 `versionsOf()` 一致：

1. `entry.form_instance_id != null` → 过滤相同 `form_instance_id` 的文件版本；
2. 文件材料无实例 → 只返回 `entry.entry_pdf_version_id` 或兼容字段指向的单个文件版本；
3. 不回落其他材料 / 整档当前版本；
4. 过滤后按 `version_no` 倒序。

该函数是“材料 → 文件版本”的唯一真源，材料清单删除后仍由历史记录复用。

### 5.3 ArchiveHistoryTab 新 props

父组件 `ArchiveDetailDrawer.vue` 已有：

```text
detail.versions
```

新增透传：

```vue
<ArchiveHistoryTab
  :versions="detail.versions ?? []"
  ...
/>
```

`ArchiveHistoryTab.vue` 新增：

```ts
versions?: ArchiveVersionRow[]
```

加载时已有 `materials`：

```text
listArchiveEntries(archiveId)
```

通过 `group.entry_id` 在 `materials` 中找到对应 `ArchiveEntry`，再调用：

```ts
versionsForEntry(entry, props.versions ?? [])
```

要求：**不得按标题、负责人或版本号猜材料**，必须按 `entry_id` 精确匹配。

## 六、交互细节

### 6.1 打开对比

点击材料组下的“文件版本对比”：

1. 查找该材料；
2. 取文件版本列表；
3. 若少于 2 个，按钮 disabled；
4. 默认 A = `is_current` 的文件版本；
5. 默认 B = 时间上最近的非当前版本；
6. 打开共享对比弹窗；
7. 并行加载 A/B 的预览票据。

### 6.2 转换未完成

若任一版本 `pending` 或没有 `content_url`：

- 该侧显示“该版本尚未转换完成，请稍后重试”；
- 不关闭整个弹窗；
- 允许重新选择其他版本；
- 不复用旧 `window.open`；
- 保持现有 `notifyError` 风格。

### 6.3 单文件材料

文件材料（`form_id == null`）通常只有一个当前文件，没有多文件版本：

- 不显示可用对比；
- 或显示 disabled 按钮并提示“仅文件材料当前只有一个可对比文件”；
- 不得回落到整档 PDF。

### 6.4 权限与可见性

- 文件版本列表仍来自 `ArchiveDetail.versions`，后端已完成可见性裁剪；
- 协作人看不到他人材料时，历史组本身也不应出现；
- 对比组件不新增权限判断；
- 前端只使用后端已下发的 versions。

## 七、后端

本轮**零后端改动**：

- `ArchiveDetail.versions` 已提供文件版本元数据；
- `createVersionPreviewTicket(versionId)` 已提供 PDF 预览；
- 历史内容版本接口保持不变；
- 无需迁移；
- 无需改动 `archive_revision` / `archive_version` 数据。

## 八、明确不移除的功能

1. 历史记录的内容版本列表、预览、回退、删除保持；
2. `GET /archive-entries/{id}/revisions` 保持；
3. `GET /archive-entries/{id}/revisions/{revision_id}` 保留给历史接口/未来用途，但历史页不再用它做文本对比；
4. 材料清单的内容版本列保持；
5. 材料预览与下载保持；
6. 文件版本本身的 PDF 生成、归档、转换保持；
7. 文件版本的删除 API 不删；
8. 归档结果、PDF、附件不变。

## 九、测试矩阵

### 材料清单

1. 不再渲染“文件版本”表头；
2. 不再渲染文件版本文案“共 N 个版本”作为材料列；
3. 点击材料行不会打开已退役的文件版本弹窗；
4. 材料预览 / 下载 / 内容版本 / 删除等既有按钮不变；
5. 打开材料清单不出现额外的版本预览请求。

### 历史记录

1. 每个有 ≥2 个文件版本的材料组显示“文件版本对比”；
2. 少于 2 个时按钮 disabled 且有原因；
3. 默认 A = 当前文件版本，B = 最近非当前文件版本；
4. 选择 A/B 后只加载对应材料的文件版本；
5. 不会出现其他材料或整档 PDF；
6. 转换未完成时显示明确提示；
7. 不再调用 `getEntryRevision(entryId, revisionId)` 做对比；
8. 不再渲染字段差异表 / `entryDiffRows`；
9. 内容版本预览、回退、删除不受影响；
10. 项目档案“整档提交与回退记录”不受影响；
11. 维护档案历史记录不受影响。

### 回归

需要同步更新这些旧断言：

- `frontend/src/components/ArchiveEntryContent.spec.ts`：删除文件版本列 / 弹窗断言；
- `frontend/src/phase87MaintenanceListParity.spec.ts`：原来禁止历史页出现 `createVersionPreviewTicket`，现在必须允许并断言改由历史页承担；
- 新增 `frontend/src/phase197HistoryFileVersionCompare.spec.ts`；
- 保持 `phase134` 的历史预览 PDF 测试不变。

## 十、实施顺序（WorkBuddy）

1. 先新建 `ArchiveVersionCompareDialog.vue`；
2. 抽出 `versionsForEntry()`，先写纯函数测试；
3. 修改 `ArchiveDetailDrawer.vue`，把 `detail.versions` 传入历史页；
4. 改 `ArchiveHistoryTab.vue`：删除旧字段对比，接入文件版本对比；
5. 改 `ArchiveEntryContent.vue`：移除“文件版本”列和弹窗入口；
6. 清理无用 imports / 状态 / 样式；
7. 更新 phase87、phase134、phase168 等相关断言；
8. 新增 Phase 197 定向 spec；
9. 跑 `vue-tsc`、`eslint`、定向 vitest、全量 vitest、`vite build`；
10. 只部署前端静态产物，后端与数据库不动。

## 十一、验收标准

一句话：**材料清单不再显示文件版本列；历史记录每组材料通过“文件版本对比”直接打开 A/B PDF 双栏预览，旧字段差异表完全下线。**
