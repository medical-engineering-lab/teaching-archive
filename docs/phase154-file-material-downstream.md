> **状态说明（2026-10-18 15:55）**：本文是计划稿。§1.2「仍会断」的各项已在 WorkBuddy 的在途改动中基本实现；**当前真实状态以 `docs/phase154-material-model-convergence.md` 为准**，不要拿本文判断现状。

# Phase 154 补充交办：文件材料下游闭环

> 2026-10-18 · 追加在 Phase 154（去附件 + 审核中冻结）在途改动之上
> 基线：HEAD `aded8a2`；工作树已有 Phase 154 未提交改动（后端 / 前端 / 测试共 30+ 文件，含未跟踪的 `backend/tests/test_phase154_review_freeze.py`）。
> **不要回滚这些在途改动。** 本单是在其之上补漏。
> 所有定位按**符号名**，不用行号（行号已漂）。

---

## 0. 目标

材料模型收敛为两类：

```
材料
├── 在线表格材料：只有表格字段（不再有任何附件入口）
└── 文件材料：一份材料 = 一个文件（form_id IS NULL + 一条 active archive_form_attachment）
```

本单补齐「上传 → 确认 → 提交 → 审核 → 替换 / 删除」全链路，重点是：

1. 任务下发 `ATTACHMENT_ONLY`（显示「仅文件」）的成员完成 / 负责人提交；
2. 文件材料无法替换的功能缺口；
3. 审核弹窗对「归档提交 / 归档后修改 / 删除申请」的适配。

`archive_form_attachment` 表**保留**：它是文件材料的单文件存储 + 历史版本快照来源。
`archive_member_attachment` 表保留只读，不再新写。

---

## 1. 现状核对（写单时）

### 1.1 已完成（在途）

- 审核中冻结：`archive_entry_service.archive_in_review()` + `READONLY_ARCHIVE_REVIEWING`，覆盖保存 / 提交材料 / 作废 / 撤销取消 / 新增材料 / 归档写入。
- 材料侧去附件：`form_attachment_service` 只剩校验与存储前缀；`archive_entries.py` 的附件列表 / 上传 / 删除端点已删；`FormFillView` 附件区已删。
- 文件材料正文统一走 `GET /archive-entries/{entry_id}/material-file?inline=true|false`。
- `upload_archive_entry_with_file` 是「上传即建一条 `form_id IS NULL` 材料」的唯一入口。
- `ArchiveAttachmentsTab.vue` 已删除；`ArchiveEntryContent.vue` / `TaskCenterView.vue` 已不再调用旧的附件 API（但 spec 里仍有 mock，见 §6）。
- 审核弹窗的独立「附件」区块已删除。

### 1.2 仍会断的

| 项 | 位置 | 后果 |
|---|---|---|
| `ATTACHMENT_ONLY` 成员无法确认 | `maintenance_chain_service.mark_member_ready` + `_member_attachment_counts` | 协作人点「确认」恒 400，负责人无法提交 |
| 成员「附件数」恒 0 | `list_project_members` 的 `attachment_count` | 看板「附件」列永远 0 |
| 确认后删文件仍可提交 | `archive_service.submit_archive` 的 PROJECT 闸只查 `member.status` | 绕过完成校验 |
| 文件材料无法替换 | 无替换端点；`_ensure_not_last_material` 禁删最后一份 | 只有一份文件时永远换不了文件 |
| 审核弹窗看不到本次材料 | `TaskCenterView.vue` 仍用「核对 + 档案文件」 | 归档后修改时审核人不知道在审什么 |
| 「仅附件」旧文案 | 项目下发 / 项目看板 / 材料清单提示 / 我维护的档案 | 与「两类材料」模型不一致 |

---

## 2. P0：任务下发 `ATTACHMENT_ONLY` 下游

### 2.1 断点（已逐条核对）

1. `configure_project` 给每个成员建的是 `form_id IS NULL` 的可见性材料（`_ensure_project_member_visibility_item`），且 `member.assigned_scope = []`。
2. `mark_member_ready` 的 items 查询是：

   ```python
   MaintenanceItem.form_id.in_([f.form_id for f in member.assigned_scope] or [0])
   ```

   取不到这些无表项，于是 `items` 为空，走 `if not items:` 分支。
3. 该分支调 `_member_attachment_counts()`，它只统计 **`archive_member_attachment`**；
   而 Phase 106 起上传写的是 `archive_form_attachment`（挂在材料上）→ **恒 0**。
4. 结果：
   - 协作人点「确认」→ 400「附件模式请先上传附件再标记完成」；
   - 负责人提交 → `owner_submit_project` 同一计数 → 400「以下成员尚未上传附件」；
   - `list_project_members.attachment_count` 恒 0。
5. 另有一条绕过：
   - 前端实际提交走 **A 通道** `/archives/{id}/submit`（`ArchiveDetailDrawer` 的「提交项目」），`submit_archive` 的 PROJECT 闸只查 `member.status === 'ready'`；
   - 成员「上传 → 确认 → 删文件材料」后 `member.status` 仍是 `ready`，负责人仍能提交成功；
   - `owner_submit_project` / `submitProject` 这个 B 通道**已无组件调用**（只有 spec 里的 mock），所以「附件数硬校验」实际上没有生效。

### 2.2 修法：统一一个计数函数，A / B 通道共用

新增（建议放 `maintenance_chain_service.py`，A 通道可 import）：

```python
_member_file_material_counts(session, *, archive_id, member_ids) -> dict[int, int]
```

口径：

- 按 `maintenance_item`：`archive_id = ...`、`user_id = 成员.user_id`、`form_id IS NULL`、`status != 'cancelled'`；
- 且该材料存在 active 文件：`archive_form_attachment.maintenance_item_id = item.id AND deleted_at IS NULL`；
- 返回 `{member_id: count}`。

落点：

1. `mark_member_ready`：
   - items 查询改为「`form_id IN assigned_scope` **OR** `form_id IS NULL`」（限本档案、本人）；
   - 无表项存在且该成员有 ≥1 份有效文件 → 允许确认；
   - 无文件 → 400，文案「请先上传文件材料再确认」；
   - 确认时把这些无表项一并置 `ready`。
2. `owner_submit_project`：`ATTACHMENT_ONLY` 分支改用 `_member_file_material_counts`（每个非 OWNER 成员 ≥1）。
3. `list_project_members.attachment_count`：改用同一函数（前端列名从「附件」改「文件」）。
4. `submit_archive` 的 PROJECT 分支：`ATTACHMENT_ONLY` 时**实时**校验每个非 OWNER 成员 ≥1 份有效文件材料，不只看 `member.status`。这是堵「确认后删文件」的关键。
5. 下线旧成员附件链路：
   - 服务函数 `list_member_attachments` / `upload_member_attachment` / `delete_member_attachment` / `_member_attachment_counts`；
   - 端点 `GET /maintenance/projects/{id}/attachments`、`POST /maintenance/projects/{id}/members/{member_id}/attachments`、`DELETE /maintenance/projects/attachments/{id}`；
   - 前端封装 `listProjectAttachments` / `uploadProjectAttachment` / `deleteProjectAttachment`。
6. `delete_maintenance_material`（文件材料被删 / 作废）后，建议把该成员 `ready → pending`，仅当这是本人最后一份有效文件材料；即使不做，第 4 条也能兜住，但 UI 状态会不一致。

### 2.3 验收

- 成员上传 1 份文件 → 点「确认」→ 成功，材料状态 `ready`；
- 成员没有文件 → 「确认」400；
- 全部成员有文件 → 负责人提交：
  - 有审核人 → `submitted`，进审核；
  - 无审核人 → `archived`，免审直通（DR-010 修订口径）；
- 任一成员 0 份 → 400 且点名；
- 「上传 → 确认 → 删除文件 → 负责人提交」→ **400**。

---

## 3. P0：文件材料替换

### 3.1 现状

- 只有「上传即建材料」（`upload_archive_entry_with_file`），没有「替换某个材料里的文件」；
- 想换文件只能删材料再传，但 `_ensure_not_last_material` 禁止删最后一份 → **只有一份文件材料时，永远换不了文件**。

### 3.2 建议端点

`POST /archive-entries/{entry_id}/file`（multipart，字段 `file`，可选 `title`）

- 仅 `form_id IS NULL`；
- 权限复用 `can_write_entry` + 审核中 / 归档写闸；
- 软删该材料下现有 active 的 `archive_form_attachment`，新增一条 active（复用 `register_entry_attachment` 的落盘 / 审计 / revision）；
- **不新建材料、不改 `entry_id`**；材料名默认不动，传 `title` 才改；
- 返回 `{entry_id, attachment_id, file_name, file_size, revision_no}`。

前端材料行：

- 在线表格材料 → 只有「填报 / 查看 / 历史 / 删除」，**不显示任何文件入口**；
- 文件材料 → 有文件显示「预览 / 替换 / 下载」，无文件显示「上传文件」。

> 不建议用「放开最后一份可删 + 自动补空材料」来绕，路径更长、状态更乱。

---

## 4. P1：审核弹窗重设计（`TaskCenterView.vue` 的 `AppFormDialog`）

目标：一屏完成，三类审核各看各的，**不再有独立的「档案文件」空区块**。

当前结构是「核对 → 档案文件 → 审核结论」，其中 `ArchiveFileVersions` 对文件材料 / 维护档案经常是空的，审核人看不到本次材料 —— 这正是用户反馈「审核啥都看不见」的原因。

### 4.1 目标结构

```
审核：<类型标签>
档案 / 提交人 / 提交时间
────────────────────────
本次变更（仅 ARCHIVE_AMEND / ARCHIVE_EDIT 显示）
  修改 N 份 · 新增 M 份 · 删除 K 份
  [查看原件与本次修改]
────────────────────────
材料（中间区，max-height 内滚动）
  在线表格材料：名称 | v2 → v3 | [查看填报内容]
  文件材料：    名称 | 1.3 MB | [预览] [下载]
  删除申请：    只显示删除说明，不显示材料表
────────────────────────
审核结论（固定底部）
  ○ 通过   ○ 退回
  退回原因（仅退回时显示）
                    [取消] [确认]
```

### 4.2 三种审核

| `review_kind` | 显示 | 不显示 |
|---|---|---|
| `ARCHIVE_SUBMIT`（归档提交） | 本次提交材料清单；「查看本次提交的材料」 | 原件对比、变更摘要 |
| `ARCHIVE_AMEND` / `ARCHIVE_AMEND_DRAFT`（归档后修改） | 变更摘要 + 只列修改 / 新增 / 删除的材料 + 「查看原件与本次修改」 | 全量材料列表 |
| `ARCHIVE_EDIT`（档案信息修改） | 变更字段（既有审计 `detail.fields`） | 表格对比 |
| `ARCHIVE_DELETE`（删除申请） | 删除原因 + 风险提示 | 材料表、对比按钮 |

### 4.3 数据源

- 材料列表：`GET /archives/{id}/entries`（`listArchiveEntries`），按 `form_id` 分两类渲染；
- 文件材料预览 / 下载：`GET /archive-entries/{entry_id}/material-file?inline=true|false`；
- 表格对比：沿用现有 `openArchiveCompare()` / `reviewCompareBlocks` / `listArchiveReviewFormInstances`；
- 删除 `ArchiveFileVersions` 区块与相关 import；不再调用 `listArchiveAttachments`。
- 底部按钮固定（`AppFormDialog` footer 已有），中间材料区滚动。
- 审核中**不得**出现任何编辑 / 上传 / 删除入口（只读）。

---

## 5. P1：用户可见文案与过时注释

### 5.1 用户可见（必须改）

| 文件 | 现状 | 改成 |
|---|---|---|
| `ArchiveContentTab.vue` `tipTitle`（`hasForm === false`） | 「仅附件项目：上传即生成一条材料；负责人汇总后提交审核（无审核人不能提交）。」 | 「仅文件项目：每位成员交一份文件材料；负责人汇总提交（无审核人时直接归档）。」 |
| `ArchiveContentTab.vue` `tipTitle`（有表） | 「……提交前请确认审核人已配置。」 | 「……有审核人时进入审核，无审核人时直接归档。」 |
| `CollegeProjectPanel.vue` 单选 | 「仅附件」 | 「仅文件」（**值仍发 `ATTACHMENT_ONLY`，枚举不改**） |
| `ProjectArchiveBoard.vue` 提示 | 「无表格：项目档案只通过附件完成（成员各自上传，负责人汇总提交）。」 | 「无表格：每位成员各交一份文件材料，负责人汇总提交。」 |
| `ProjectArchiveBoard.vue` 两处列头 | 「附件」 | 「文件」 |
| `MyMaintenancePanel.vue`（3 处） | 「仅附件」 | 「仅文件」（纯文案） |

### 5.2 注释 / docstring（顺手改准，不影响运行）

- `archive_service.archive_review_state`：仍写「教师/教研室仍 400」「B 通道一律 400」——与 2026-10-17 DR-010 修订相反，改为「解析为空即免审直通」。
- `frontend/src/api/maintenance.ts::submitProject` 注释「无审核人时后端拒绝」→ 改为「无审核人时直接归档」；该函数若无调用方，直接删除。
- `ArchiveEntryContent.vue` 顶部注释里「材料附件弹窗 / 五个操作」等描述随 §3 一起改。
- `TaskCenterView.vue` 样式注释「摘要 / 核对 / 附件 / 档案文件 / 结论」→ 同步新结构。

---

## 6. 测试清单

### 6.1 后端

扩展 `backend/tests/test_phase154_review_freeze.py`：

- 审核中上传文件材料 / 替换文件 / 删除材料 / 作废 → 全部 403；退回后可恢复。

新增 `backend/tests/test_phase154_attachment_only_project.py`：

1. 成员有 1 份文件材料 → `mark_member_ready` 成功，无表 item → `ready`；
2. 成员无文件 → 400；
3. 全部成员有文件 → 负责人提交：有审核人 → `submitted`；无审核人 → `archived`；
4. 任一成员 0 份 → 400 且点名；
5. 「上传 → 确认 → 删除文件 → 负责人提交」→ **必须 400**（A 通道）；
6. `list_project_members.attachment_count` = 文件材料数（不是旧表）；
7. 替换文件：旧附件软删、active 仍为 1、写一条 revision；
8. 只有一份文件材料时替换成功（不被「最后一份」规则拦）。

新增 `backend/tests/test_phase154_removed_attachment_routes.py`：

- 断言旧附件路由不再注册：
  - `/archives/{id}/attachments`
  - `/archive-entries/{id}/attachments`
  - `/maintenance/projects/**/attachments`
  - `/archive-forms/attachments/**`

### 6.2 前端

- 新增 `phase154TaskDispatchFile.spec.ts`：
  - 单选显示「仅文件」但提交体仍 `ATTACHMENT_ONLY`；
  - 看板列头「文件」；提示文案。
- 新增 `phase154ReviewDialog.spec.ts`：
  - 三类审核各渲染正确；
  - **不出现**「附件」「暂无档案文件」；
  - 归档修改显示变更摘要 + 对比按钮；
  - 删除申请只显示说明。
- 改 `ArchiveEntryContent.spec.ts`：
  - 文件材料行显示「预览 / 替换 / 下载」；
  - 在线表格材料**无**文件入口。
- 删 `ArchiveAttachmentsTab.spec.ts`；更新所有 mock 了已删 API 的 spec：
  `phase101ReviewDialogDetail` / `phase105PlanBAndStatusCollapse` / `phase106MaterialAggregation` / `phase107SubmitPrecheckHint` / `phase109ProjectArchiveBucket` / `phase88AttachmentOnlyMaterial` / `phase137` / `phase138` / `phase139` 等。
- 旧断言一律**反向钉**（不删断言）：
  - `not.toContain('listArchiveAttachments')`
  - `not.toContain('暂无附件')`
  - `not.toContain('previewFormAttachmentPdf')`

---

## 7. 数据清理（生产，先 dry-run）

1. `archive_form_attachment` 有效行 7 条；其中 **item 1116 是文件材料却挂了 3 个附件**（1 Word + 2 截图），违反「一份文件材料 = 一个文件」。
   - 建议：保留 Word 作为正文，2 张截图软删（`deleted_at`），**不物理删文件**、不改历史 `attachment_manifest_json`。
   - 具体保留哪份**先出清单给用户确认**，不要直接 apply。
2. `archive_member_attachment` 生产 0 行 → 无迁移。
3. Phase 153 的 4 条状态漂移 / 81 条孤儿配置脚本已就绪，与本单分开跑，仍按「dry-run → 清单确认 → apply」。

---

## 8. 门禁与边界

- 后端：`ruff` → `mypy`（记录基线，不新增）→ `pytest backend/tests -q`；
  9 条 `ConnectionRefused` 是无本机 PG 的既有基线，如实报数。
- 前端：`tsc` → `lint` → `vitest` → `vite build`（前台裸跑，不加重定向）。
- 文档：改了口径就同步 `docs/当前口径.md` / DR / `docs/README.md` 索引，并跑 DR 锚点校验。
- **不要**：
  - 改 `ATTACHMENT_ONLY` 枚举值；
  - 删 `archive_form_attachment` 表；
  - 改历史 `attachment_manifest_json`；
  - 删 archive / 文件；
  - 顺手改教师端无关界面；
  - `git add -A`。

---

## 9. 提交建议

拆两笔提交：

1. **运行修复**：§2 + §3 + 后端 / 前端测试；
2. **审核弹窗 + 文案 / 文档**：§4 + §5 + 文档。

每笔独立门禁、独立报实值。生产部署等用户明确说「部署」。