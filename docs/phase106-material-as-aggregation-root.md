# Phase 106 — 材料作为唯一聚合根

> ⚠️ **本文件已登记为「已被超越」**（索引 [`README.md`](README.md) §四 · 推翻型）：§1 的
> 「材料清单展开行 = 四块」已被 **Phase 108** 推翻，替代文档 `docs/phase108-flat-material-list.md`；
> 其「改动清单」里 `MyMaintenancePanel.vue` 的「我的附件」弹窗，2026-10-13 又随
> 「操作列整列下线」**整块退役**（内容由「档案详情 → 附件」页签承担）。

> 一句话：**附件、归档文件、历史都收进材料清单；附件页签不再承担上传与删除。**
> 无表档案不再有附件页签；有表档案的附件页签保留为只读「全部附件」。

本轮**不改表结构、不加迁移、不写 SQL、不回填旧数据、不部署**。旧 `archive_member_attachment`
行**保留只读**（并在材料行内可见），新上传一律落 `archive_form_attachment`。

> ⚠️ **本文件 §1 表格里的「材料清单展开行 = 四块」已被 Phase 108 推翻**（2026-10-13）：
> 材料清单**取消展开行** —— 内容拆成列 + tooltip，附件 / 归档文件各进一个弹窗，
> 行内历史块删除（由「历史记录」页签承载）。详见 `docs/phase108-flat-material-list.md`。
> 本文件其余口径（页签矩阵按 `has_form` 分两套、附件页签只读、成员附件并入材料且只读、
> 上传落点只在材料）**仍然有效** —— 只是「材料行内」的两个入口现在位于**弹窗**中。

---

## 1. 结论先行

| 维度 | 改动前 | 改动后 |
|---|---|---|
| 页签矩阵 | 全档案类型统一 5 个（含附件），`has_form` 不影响页签集合 | **按 `has_form` 分两套**：无表 4 个（无附件页签）；有表 5 个（附件页签只读） |
| 附件页签职责 | 上传 / 删除 / 预览 / 下载 三种通道 | **只读**：预览 / 下载 + 档案文件版本只读区块；**无任何上传 / 删除** |
| 材料清单展开行 | 一维平铺 8 项 | **四块**：内容 / 附件 / 归档文件 / 历史 ⚠️ **Phase 108 已取消展开行** |
| 上传落点 | 材料清单 + 附件页签（3 处）+ 我的附件弹窗 | **只在材料行内**（材料行「上传附件」/ 材料清单「上传文件」） |
| 成员附件（`archive_member_attachment`） | 独立通道，可上传可删 | **读写都并到材料**：新上传落材料的 `archive_form_attachment`；旧行按「成员 → 其材料」映射进材料行**只读** |
| `archive.status` / `maintenance_item.status` | 5 态 / `draft·finalized·cancelled` | **不变**（§五 要求全部已由 Phase 105 满足） |
| 历史 | 项目 / 维护均按材料（Phase 105 已改） | 不变；额外在材料行内提供「历史」块 |

### 1.1 与既有口径的关系（哪些是推翻、哪些是沿用）

| 来源 | 口径 | 本轮处置 |
|---|---|---|
| Phase 105 §三 | 全档案类型统一 5 页签 | **推翻**（改为按 `has_form` 分两套） |
| Phase 88 §2.1 | 附件页签「上传即建材料」仍可用 | **推翻**（附件页签不再上传） |
| Phase 90 §2.3 | 有表项目档案在附件页签走成员维度上传 | **推翻**（上传移入材料行；页面保留只读） |
| Phase 92 §3.4 | 有表项目档案隐去档案级聚合块 | **沿用**（只读成员表即是它的「全部附件」） |
| Phase 75 §2.4 | 维护档案附件页走「按材料」端点 | **沿用**（读侧不变，只删写入口） |
| Phase 105 §五.4 | 空材料复用 | **沿用**并扩展到成员附件落点 |
| Phase 103 / 105 §四 | 材料状态只显示「已作废」 | **沿用** |

---

## 2. 页签矩阵

```text
has_form=false（无表档案：项目 / 维护）
  概览 │ 材料清单 │ 历史记录 │ 流转记录           ← 无「附件」页签
  材料清单顶部：仅「上传文件」（= 建/复用无表材料 + 挂附件 + attachment revision）

has_form=true（有表档案：项目 / 维护）
  概览 │ 材料清单 │ 附件(只读) │ 历史记录 │ 流转记录
  材料清单顶部：「+ 新增材料」+「上传文件」；材料行内「上传附件」
  附件页签 = 只读「全部附件」：预览 / 下载，无上传 / 删除

「归档文件」页签：继续退役（不恢复）
```

**默认页签**：无表档案 → `content`（材料清单是它唯一的主视图）；有表维护档案 → `content`；
有表项目档案 → `overview`（与 Phase 105 相同）。

**实现**：`frontend/src/utils/archiveActions.ts`

- `resolveArchiveTabKeys(archiveType, { hasForm })` **恢复入参生效**：
  `hasForm === false` → `MATERIAL_TABS_WITHOUT_FORM`（4 个）；否则 `MATERIAL_TABS`（5 个）。
  未传 `hasForm`（详情未就绪）→ 保守给 5 个（避免加载中抖动）。
- `resolveDefaultTab` 无表一律 `content`（维护 / 项目同口径）。

> ⚠️ 删掉 `attachments` 是安全的：全仓无任何调用方以 `initialTab='attachments'` 打开抽屉
> （只搜到 `'content'` / `'overview'`）。

---

## 3. 材料清单

### 3.1 行（不变）

| 列 | 来源 |
|---|---|
| 材料名（可点击改名） | `title` / `can_rename` |
| 协作人状态 | `member_status` + `member_role`（`showMemberTag`） |
| 编号 | `entry_no` |
| 提交人 / 归属人 | `submitted_by_name`（未提交回落归属人） |
| 提交时间 | `submitted_at` |
| 操作 | 修改 · 预览 · 下载 · 删除 |

**操作列移除「版本对比」**（§三.3 要求它归入展开行的「归档文件」块）。

### 3.2 展开行 —— 四块

```text
① 内容     当前版本 vN · 提交次数 N · 最后保存人 / 时间
② 附件     附件列表（文件名 · 来源 · 大小 · 上传人 · 时间）+ 上传附件 + 预览 / 下载 / 删除
③ 归档文件 当前 PDF · 文件版本 vN（共 M 个）· 预览 / 下载 / 版本对比 / 转换失败重试 · 版本删除
④ 历史     save / attachment / submit / restore 列表 + 回退
```

**取数（懒加载既有端点，不新增接口）**：行展开时按 `entry_id` 拉

| 块 | 端点 | 说明 |
|---|---|---|
| ① | 行数据本身 | `current_revision_no` / `submit_count` / `current_revision_by_name` / `current_revision_at` |
| ② | `GET /archive-entries/{entry_id}/attachments` | 上传 `POST /archive-entries/{entry_id}/attachments`；删除 `DELETE /archive-attachments/{attachment_id}`；预览 `GET /archive-attachments/{id}/preview-pdf`；下载 `GET /archive-attachments/{id}/download` |
| ③ | 抽屉已有的 `detail.versions`（零请求） | 有表按 `form_instance_id` 匹配；无表按 `revision.pdf_version_id` 匹配；预览走 `createVersionPreviewTicket`；下载走 `downloadArchiveVersion`；对比走票据 A/B |
| ④ | `GET /archive-entries/{entry_id}/revisions` | 回退 `POST /archive-entries/{entry_id}/revisions/{revision_id}/restore` |

**历史块的过滤**：与「历史记录」页签**同一口径** —— 管理端（`isManagement`）不显示
`change_type === 'save'`；教师显示自己的 save。该 `management` 判定由抽屉下发给
`ArchiveContentTab` → `ArchiveEntryContent`。

**数据映射（§三）**

| 材料形态 | 关联键 |
|---|---|
| 有表材料 | `archive_version.source_ref.form_instance_id` ↔ `material.form_instance_id` |
| 无表材料 | `attachment.maintenance_item_id` / `entry_id` ↔ `archive_form_attachment`；`archive_revision.pdf_version_id` ↔ 归档 PDF |

---

## 4. 上传与附件归属

| 档案形态 | 入口 | 后端落点 |
|---|---|---|
| 无表档案（项目 / 维护） | 材料清单顶部**仅**「上传文件」 | `upload_archive_entry_with_file`：复用空材料 → 否则新建无表材料 → 挂附件 + `attachment` revision |
| 有表维护档案 | 材料行内「上传附件」 | `upload_entry_attachment` → `archive_form_attachment.maintenance_item_id = 该材料` |
| 有表项目档案 | 材料行内「上传附件」 | 同上；**该材料即该成员的材料**（`maintenance_item.user_id == member.user_id`） |
| 有表项目档案、**无材料行** | 材料清单顶部「上传文件」 | `upload_archive_entry_with_file` 自动建一条无表材料（`form_id IS NULL`） |
| 成员附件 API（`POST /projects/{id}/members/{mid}/attachments`） | **UI 已无入口** | 内部改为**落材料**：找/建该成员材料 → `upload_entry_attachment`；**不再新写** `archive_member_attachment` |
| 旧 `archive_member_attachment` 行 | 材料行附件列表内**只读** | 按「成员 → 其材料」映射合并，标 `legacy`；不给删除 |

**空材料复用**（沿用 Phase 105）：同档案 + 同归属人 + `form_id IS NULL` + 未作废 +
无内容版本 + 无未软删附件 → 复用最早一条；第二次上传起才新建。

---

## 5. 状态与文案（§五）—— 本轮只做核对与回归

| 要求 | 现状 | 处置 |
|---|---|---|
| `archive.status` 仍 5 个 | `utils/archiveStatus.ts` 正是 5 个 | 无改动 |
| 维护档案 draft 显示「草稿」 | Phase 105 已删「进行中」别名 | 无改动 |
| `maintenance_item.status` 底层保留 | 字段与取值集均保留 | 无改动 |
| 材料界面不显示「未提交 / 已提交」 | `entryAbnormalStatus()` 只显示 `cancelled → 已作废` | 无改动 |
| 协作状态只对协作人 / 负责人不显示未确认 / 归档后不显示未确认 | `showMemberTag()` 已实现 | 无改动 |
| `rejected` 保存后仍 `rejected` | `form_service.save_draft` 已排除 `REJECTED` | **补回归测试**（含上传路径） |

---

## 6. 历史（§六）

| 要求 | 现状 | 处置 |
|---|---|---|
| 项目 / 维护都按材料组织历史 | Phase 105 已把 PROJECT 切到材料维度 | 无改动 |
| 填写阶段 save / attachment / restore 立即生成 | 已有 | 无改动 |
| 提交阶段 submit、审核结果关联材料提交历史 | 已有 | 无改动 |
| 管理端只显示 submit / 审核 / 附件 / 回退 | `ArchiveHistoryTab.vue` 已有 `management` 过滤 | **扩展到材料行「历史」块** |
| 教师填写阶段显示自己的 save | 已有 | 无改动 |
| 旧档案级 `archive_revision` 保留只读、不回填 | 已有「旧档案级历史（只读）」区块 | 无改动 |
| 不新增第二套档案历史表 | 无迁移 | 无改动 |
> ⚠️ 2026-10-13 推翻本表最后一行：该块**不再只读** —— 已改「整档提交与回退记录」，给出**回退 / 删除**
> （Phase 108 §6.3）。


---

## 7. 改动文件

**前端**

| 文件 | 改动 |
|---|---|
| `utils/archiveActions.ts` | `resolveArchiveTabKeys` 恢复 `hasForm` 生效；新增 `MATERIAL_TABS_WITHOUT_FORM` |
| `components/ArchiveAttachmentsTab.vue` | 删全部上传 / 删除（3 处上传 + 2 处删除 + 选择材料下拉）；只留预览 / 下载 / 只读区块 |
| `components/ArchiveEntryContent.vue` | 展开行改四块；新增行内附件列表（+上传/预览/下载/删除）与行内历史列表（+回退）；操作列移走「版本对比」；新增 `management` prop |
| `components/ArchiveContentTab.vue` | 透传 `management` |
| `components/ArchiveDetailDrawer.vue` | 透传 `management` |
| `components/MyMaintenancePanel.vue` | 「我的附件」弹窗改只读（移除上传 / 删除）⚠️ **2026-10-13 该弹窗已整块退役**（同批：查看 / 档案详情弹窗一并退役） |
| `api/archiveEntries.ts` | 附件行类型补 `legacy` / `member_attachment_id` |

**后端**

| 文件 | 改动 |
|---|---|
| `services/archive_entry_service.py` | `list_entry_attachments` 合并旧 `archive_member_attachment`（只读、标 `legacy`） |
| `services/maintenance_chain_service.py` | `upload_member_attachment` 改为落材料（找/建该成员材料） |

---

## 8. 测试

**后端**（`tests/test_phase106_material_aggregation.py`）

1. 无表档案：`list_entry_attachments` 返回材料附件；
2. 项目档案：材料行附件列表**合并**旧成员附件且标 `legacy=True`；材料附件 `legacy=False`；
3. `upload_member_attachment` 落 `archive_form_attachment`（不再写 `archive_member_attachment`）；
4. 该成员无材料时自动建无表材料（`form_id IS NULL`）；
5. `rejected` 档案上传附件后 `archive.status` 仍为 `rejected`；
6. 附件页签只读化后，`ArchiveAttachmentsTab` 源码不再出现写操作（源码审查）。

**前端**（`src/phase106MaterialAggregation.spec.ts` + 既有 spec 更新）

1. `resolveArchiveTabKeys`：无表 4 个（无 `attachments`）/ 有表 5 个 / 未传 5 个；
2. `resolveDefaultTab`：无表 → `content`；
3. 附件页签：无「上传附件」「删除」按钮，仍有「预览 / 下载」；
4. 材料行展开四块标题存在（内容 / 附件 / 归档文件 / 历史）；
5. 行内附件：懒加载调用 `listEntryAttachments(entry_id)`；上传调 `uploadEntryAttachment`；
   删除调 `deleteArchiveAttachment`；`legacy` 行不给删除；
6. 行内历史：管理端不显示 `save`；`can_restore` 才给「回退」；
7. 操作列不再有「版本对比」，展开行「归档文件」块内有；
8. `MyMaintenancePanel` 弹窗无上传 / 删除按钮（源码审查 + 组件断言）。

---

## 9. 门禁

```text
后端：ruff check app tests scripts / mypy app / pytest -q
前端：vue-tsc --noEmit / eslint . / vitest run / vite build
```

要求：**不新增 mypy 错误**、**不减少 pytest / vitest 通过数**、审核 / 修改 / 归档 /
附件 / 历史 / 下载 / PDF / 版本能力不回归。

---

## 10. 风险与边界

1. **`archive_member_attachment` 与 `archive_form_attachment` 是两个 id 序列** ——
   合并展示时 `attachment_id` 可能"撞号"。因此合并行**不下发** `attachment_id`
   （或下发 `None`），只给 `member_attachment_id` + `file_id`，前端据此**不渲染删除**。
2. **旧成员附件在附件页签与材料行两处可见**（有表项目档案）—— 这是「只读全部附件」
   的预期；新上传不再产生旧通道行，存量会自然冻结。
3. **懒加载**带来展开时 2 个请求（附件 + 历史）；已按 `entry_id` 缓存，重复展开不再请求。
4. `upload_member_attachment` 仍由 API 暴露（UI 无入口）；它落材料后**不再返回 `file_id`**，
   消费方只剩测试。
5. 本轮**未做**：旧成员附件回填进材料、`archive_member_attachment` 表清理、附件页签合并
   到材料清单（仍保留只读页签）。
