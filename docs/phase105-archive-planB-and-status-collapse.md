# Phase 105：项目档案「方案 B」+ 材料状态与外泄口径收口

> ⚠️ **§三 的「并入展开行」已被 Phase 108 推翻**（2026-10-13）：材料清单**取消展开行** ——
> 内容拆成列 + tooltip，附件 / 归档文件各进一个弹窗，行内历史块删除（由「历史记录」页签承载）。
> 详见 `docs/phase108-flat-material-list.md`。本文件其余口径（页签矩阵、状态收口、
> 「上传文件即建材料」）**仍然有效**。
>
> 核心三句：
> 1. **归档文件页签退役** —— 归档文件 / PDF / 版本能力并入**材料清单**（~~展开行~~ →
>    **Phase 108 起为「文件版本」列 + 弹窗**），全站只剩一处材料列表；
> 2. **材料状态只显示异常态** —— 常态（草稿/已确认）不再用「未提交/已提交」表达，只保留「已作废」；
> 3. **无表档案统一「上传文件即建材料」**，且**优先复用已有空材料**，不再产生「空材料 + 新上传材料」双行。

## 0. 拍板（用户 2026-10-09 确认）

| # | 问题 | 拍板 |
|---|---|---|
| 1 | 无表档案的页签集合 | **两边都加回，统一 5 页签**（概览 / 材料清单 / 附件 / 历史 / 流转） |
| 2 | outcome 删除后有表项目档案的「上传文件」入口 | **两个按钮都常驻材料清单**（`+ 新增材料` 建绑表材料 / `上传文件` 建或复用无表材料） |
| 3 | 项目档案历史 | **改为材料维度**；Phase 93 产生的档案级 `archive_revision` 作「旧档案级历史」**只读保留**，不回填、不删 |
| 4 | `ArchiveOutcomeTab.vue` | **删除组件与其 spec**；3 份源码审查 spec 的断言改挂 `ArchiveEntryContent` |
> ⚠️ 2026-10-13 用户裁决推翻本表的第 3 行：档案级历史**不再只读** —— 已改「**整档提交与回退记录**」，
> 并给出**回退 / 删除**（Phase 108 §6.3）。


## 1. 页签（§三）

```
MAINTENANCE / PROJECT / 历史档案  →  概览 · 材料清单 · 附件 · 历史记录 · 流转记录
默认页签：维护档案 → 材料清单；项目档案 → 有表「概览」/ 无表「材料清单」
```

`outcome` 从 `ArchiveTabKey` 联合类型与 `ARCHIVE_TAB_LABELS` 中**整体移除**（vue-tsc 兜住漏改）。

## 2. 材料清单承载归档文件能力（§三.3/.5/.6）

~~展开行 = 状态（仅异常态）· 当前版本 · 提交次数 · 当前 PDF · **归档文件版本** · 附件 · 截止；~~
~~操作列 = 修改 · 预览 · 下载 · **版本对比** · 删除（全部只读后端能力位）。~~

**Phase 108 起为平表**：列 = 材料名（+「未填写」/「已作废」标签）· 协作人状态 · 编号 ·
提交人/归属人 · 提交时间（tooltip 提交次数）· **内容版本** · **文件版本**（点击开弹窗）· 截止 ·
操作（修改 · 预览 · 下载 · **附件** · 删除）；两个弹窗 = **材料附件**、**文件版本**（版本对比搬进其内，
操作列不再有「版本对比」；行内历史块删除）。

**材料 ↔ 文件版本映射（复用 `detail.versions`，不新增接口）**

| 材料 | 关联键 |
|---|---|
| 有表材料 | `versions[].form_instance_id === row.form_instance_id` |
| 无表材料 | `versions[].id === row.pdf_version_id`（每次上传/提交一份附件清单 PDF） |

版本对比 = 从 `ArchiveOutcomeTab` **整体搬入**的 A/B 并排 `el-dialog`（两个 `el-select` + 两个
`PdfViewer`，走 `createVersionPreviewTicket`），能力位与文案不变。

「申请修改」（归档后 amend 入口，原本只在归档文件页签）→ **移到材料清单头部**，仍 `emit` 给抽屉
（弹窗归抽屉所有，不复制）。
⚠️ **该入口实际未上线**：Phase 83 已把提交统一到填报页，`phase91b` 明确「不补」；
`ArchiveEntryContent.vue` 的 `canRequestAmend` / `request-amend` 仅作调用方兼容保留，
**模板不渲染按钮**（Phase 108 复核确认；对应用例是**存量红**）。

## 3. 材料状态（§四）

- 后端 `maintenance_item.status` 保留 `draft / finalized / cancelled`（字段不动）；
- 前端展开行的「状态」**只在 `cancelled` 时渲染「已作废」**；`draft / finalized` 一律不渲染标签；
- 协作状态保留 `未确认 / 已确认 / 已退回`，但：
  - **负责人不显示「未确认」**（行归属人是 OWNER —— 后端 `_entry_reads` 补 `member_role`）；
  - **档案已提交 / 已归档 / 已作废后**不再渲染「未确认」（成员确认阶段已过）。

## 4. 无表上传（§五）

- 判据只看 `has_form === false`（既有 `attachmentOnly`，不加第二套）；
- `+ 新增材料` 仅在 `has_form !== false` 时出现（无表没有可绑的表，后端 `_resolve_archive_form_id`
  会 400）；`上传文件` 在 `can_add_entry` 时恒常驻；
- 后端 `upload_archive_entry_with_file`：先找**同档案 + 同归属人 + `form_id IS NULL` +
  `status != cancelled` + 无 revision + 无未软删附件**的最早一条 → **复用**；找不到才新建；
- 复用与新建都以 `attachment` revision 落地 → 刷新材料清单与历史。

⚠️ 本节**推翻 Phase 88 §2.1** 的「每次调用 = 一条新的独立材料，不要合并」。理由：用户实测
「空材料 + 新上传材料」双行是噪音；**仅第一条空材料被复用**，第二次起仍新建，「每次提交」语义不丢。

## 5. 已退回（§六）

- `archive_entry_service.save_archive_entry` 不再把 `rejected` 材料回落 `draft`
  （只保留 `finalized → draft` 的既有语义）；`archive.status` 的 `rejected` 保护在
  `form_service.save_draft` 里**已存在**（L1706-1712），本次不动；
- 新增回归测试：`rejected` 材料经保存 / 上传附件后仍 `rejected`。

## 6. 历史（§七）

- 项目档案改走**材料维度** `archive_revision`（与维护档案同一套渲染与分组）；
- Phase 93 写入的**档案级** `archive_revision`（`maintenance_item_id IS NULL`）作为
  **「旧档案级历史（只读）」**单独一块展示，**不回填、不迁移、不删除**；
  ⚠️ 2026-10-13 推翻：本块已改名「**整档提交与回退记录**」并给出**回退 / 删除**（Phase 108 §6.3）。

- 新写入不再产生档案级 revision（§七.6「先改新写入和展示」）；
- `management=true` 继续过滤 `save`（已实现，不动）。

## 7. 状态文案（§八）

- 删 `utils/archiveStatus.ts` 的 `maintenanceStatusText()`（`draft → 进行中` 别名），
  3 处调用（`ArchiveDetailDrawer` / `ArchivesView` / `ArchiveOverviewTab`）改 `archiveStatusText`；
- `utils/maintenanceStatus.ts`：`draft: '填报中'` → `'草稿'`；
- `archive.status` 仍只有 5 个值；项目派生「进行中」只留在 `utils/projectStatus.ts`（不动）。

## 8. 暂不动

有表维护档案的「先选材料再上传」；有表项目档案的成员附件通道；旧历史数据不回填；
`archive.status` / `maintenance_item.status` 字段不删。

## 9. 门禁

ruff / mypy（不新增）/ pytest（不减）/ vue-tsc / eslint / vitest / vite build。
**无迁移、无 SQL、不部署。**
