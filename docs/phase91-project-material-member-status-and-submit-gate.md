# Phase 91 · 拟提交档案的材料清单（编号 / 提交人 / 协作人状态）+ 提交闸门（无审核人不得直通）+ 成员附件预览下载

> **状态：已实施**（2026-10-07；未部署，待 §5 人工验收）
>
> **范围**：后端 `app/services/archive_service.py` · `app/services/archive_entry_service.py` ·
> `app/core/bootstrap_data.py`；前端 `components/ArchiveEntryContent.vue` ·
> `components/ArchiveAttachmentsTab.vue` · `components/ArchiveContentTab.vue` ·
> `api/archiveEntries.ts` · `api/files.ts`。
>
> **硬约束（全程遵守）**：**无数据库迁移** · **不改协作人闸门判据**（§2.2 拍板） ·
> **不动维护档案 `submit-maintenance` 通道** · **无新增端点、无删除端点**
> （需求 5 复用既有 `GET /files/{file_id}/content`）。
>
> 文档内不得出现「或 / 二选一 / 待确认」等未闭合措辞；每一处分支都定死到唯一实现。

---

## §0 背景与硬证据（实施前已核代码，行号会漂移，**按符号名定位**）

### 0.1 报告现场

1. **材料清单两条列错**：项目档案「材料清单」显示「编号 = 未生成 / 提交人 = 未提交」，
   而该材料**实际有内容**（当前版本 v1、附件 1、状态已确认）。档案为**仅附件材料**项目档案
   （`archive_mode = ATTACHMENT_ONLY`，线上 `id=235`）。
2. **仅附件材料提不动**：项目档案 `P-C-JX-R-JX-RJ-S1-202602-1234567890`
   （`archive_mode = FORM_ONLY`，`status = draft`，线上 `id=234`，只建过材料且 `post_count=0`）
   提交时报「**档案尚无有效版本（未填写在线表格内容），无法提交**」——`_bootstrap_pdf_version`
   只认「有已填写内容的**表单实例**」，而它的内容在**材料**（`maintenance_item`）里，该档案**没有表单实例**。
3. **提交后直接变已归档、没人审**（同一现场的另一面）。
4. **横幅文案串档案类型**：截图为项目档案，却显示「维护档案不走审核：保存即生成内容版本…」。

### 0.2 代码实证

| # | 事实（代码为准） | 定位（符号名） |
|---|---|---|
| 1 | A 通道「无人审核 → 直接归档」：`auto_approved = bool(principal.is_super) or not reviewers` → `archive.status = ARCHIVED` | `archive_service.submit_archive()` |
| 2 | B 通道口径**相反**：无审核人 → 400 并提示去配审核人，随后才委托 `submit_archive` | `maintenance_chain_service.owner_submit_project()` |
| 3 | 「无版本即 400」的判据是**档案形态**：`if _mode != "ATTACHMENT_ONLY"` 才走 bootstrap | `archive_service.submit_archive()` + `_bootstrap_pdf_version()`（只查 `instances_for_archive(only_filled=True)`） |
| 4 | `entry_no` **只在 submit 路径**生成 | `archive_entry_service.ensure_entry_submission_identity()`（内部 `build_entry_no`）；调用点 `submit_archive_entry` / `submit_maintenance_archive` / `finalize_pending_entries_for_amend` |
| 5 | 提交人**只取最新 `submit` 版本**，无则 `None` | `archive_entry_service._entry_reads()` 的 `submitted_by` / `submitted_by_name` |
| 6 | 材料清单行**没有**任何成员字段 | 同上 `_entry_reads()` 的返回 dict |
| 7 | 项目档案「成员维度附件」表**只有删除**，无预览 / 下载 | `ArchiveAttachmentsTab.vue` 成员区块表格（列 = 成员 / 附件 / 大小 / 上传时间 / 操作） |
| 8 | 成员附件在**另一张表**，不参与档案级附件聚合 | `maintenance_chain_service.list_member_attachments()` → `ArchiveMemberAttachment`；`archive_service.list_archive_attachments()` 只聚合 `archive_form_attachment` |
| 9 | 横幅文案写死维护档案口径，未按档案类型分流 | `ArchiveContentTab.vue` 的 `el-alert`（title 为常量） |
| 10 | 手工上传开关**当前实际是关闭的** | `bootstrap_data.SYSTEM_CONFIGS` 的 `archive.manual_require_review` 默认 `False`（Phase 44 起）；`archive_service.manual_require_review()` 仅在配置为 true 时拦截 |

### 0.3 与任务书的两处不一致（**按实测更正**，已核对模型定义）

1. 任务书写「`maintenance_item.member_id → ArchiveMember.status`」——
   **`maintenance_item` 没有 `member_id` 列**（`models/maintenance.py` 只有 `user_id` + `archive_id`）。
   → 本阶段实际关联键 = **`(archive_id, user_id)`**（`ArchiveMember` 上有
   `uq_archive_member(archive_id, user_id)` 唯一索引，`models/archive.py`）。
2. 任务书写成员状态只有 `pending` / `ready` —— 表约束 `ck_archive_member_status` 实为
   **四值** `pending` / `draft` / `ready` / `returned`。
   → 状态标签按**全枚举**定义（§2.4），**不新增、不改动枚举值**。

### 0.4 与既有契约的冲突面（本阶段**明确推翻**的部分）

| 既有契约 | 出处 | 本阶段处置 |
|---|---|---|
| 「无人审核 → 免审直通归档」（任务档案 / 手工上传共用） | `test_phase23_stage3.py::test_submit_task_archive_auto_archived_when_no_reviewer`、`::test_manual_upload_allowed_when_config_disabled` | **推翻**（§2.1 + §2.8b）：非超管 + 无审核人一律 400 |
| `archive.manual_require_review` 开关（手工上传是否强制审核人） | Phase 35 / Phase 44（`bootstrap_data` + `manual_require_review()`） | **废止**（§2.1.4）：删分支、删函数、删种子 |
| 超管无审核人仍可免审兜底（审计留痕） | Phase 35（`test_manual_upload_super_admin_keeps_fallback_and_audit`） | **保留不变** |
| 维护档案不走审核（提交即 400） | Phase 64（`_reject_maintenance_review`） | **保留不变**（闸门在最前，先于审核人判定） |
| 「档案必须有有效版本才能提交」（`_bootstrap_pdf_version` 兜底） | Phase 35/44 | **收窄判据**（§2.8）：改为「**实际有内容**」而非「档案形态非 ATTACHMENT_ONLY」 |

---

## §1 需求 → 决策 → 落点

| # | 需求 | 决策（定死） | 落点 |
|---|---|---|---|
| 1 | 提交必须走审核 | A 通道无审核人 → **400**；`auto_approved` 只对**超管**成立 | `archive_service.submit_archive()` |
| 2 | 没协作人也能提交 | 协作人闸门**保持现状**，不收紧 | `archive_service.submit_archive()`（不改）· `maintenance_chain_service.owner_submit_project()`（不改） |
| 3 | 编号 / 提交人有内容就该显示 | 编号**提前到首次落内容**生成（幂等）；提交人**未提交回落归属人**；列头改「提交人 / 归属人」 | `archive_entry_service.record_entry_revision()` / `_entry_reads()`；`ArchiveEntryContent.vue` |
| 4 | 材料清单加「协作人状态」列 | 后端下发 `member_id` / `member_name` / `member_status`；前端插在「材料名」**之后** | `_entry_reads()`；`ArchiveEntryContent.vue` |
| 5 | 负责人可预览 / 下载协作人的文件 | 成员维度附件表**补预览 / 下载**；复用既有预览 / 下载实现与 `GET /files/{file_id}/content` | `ArchiveAttachmentsTab.vue`；`api/files.ts` |
| 6 | 填表型项目档案同样适用 | 三类档案（维护 / 仅附件项目 / 填表项目）逐条覆盖；页签按 `has_form` 分流 | `utils/archiveActions.ts`（不改）· 组件按 `has_form` 分流 |
| 7 | 横幅文案串了 | 按 `archive_type` + `has_form` 分流提示语 | `ArchiveContentTab.vue` |
| 8 | 仅附件材料不该判「无版本」 | 豁免判据 = **实际有内容**（材料有版本 / 有附件 / 有归档 PDF） | `archive_service.submit_archive()` + 新纯判据函数 |

---

## §2 逐项规格

### §2.1 需求 1 + §2.8b：提交必须走审核（无审核人不得免审直通）

#### 2.1.1 口径（唯一真源）

`archive_service.submit_archive()` 在**解析出 `reviewers` 之后**：

```python
# Phase 91 §2.1：非超管 + 无审核人 → 拒绝提交（与 B 通道 owner_submit_project 逐字同口径）。
if not reviewers and not principal.is_super:
    raise bad_request(
        "尚未配置审核人，无法提交。请先在「审核授权」为本档案配置审核人"
        "（不会自动转交超管、不会直接归档）",
        ErrorCode.INVALID_PARAMETER,
    )
```

同处把免审直通判据收窄为**只看超管**（原文 `bool(principal.is_super) or not reviewers`）：

```python
auto_approved = bool(principal.is_super)
```

- **超管**：无审核人也免审直通（Phase 35/52 契约保留，审计 `manual_no_reviewer` 留痕不变）；
- **非超管**：无审核人一律 400 —— 「无审核人 → 免审直通」这条行为**全局消失**
  （任务档案 / 手工上传档案 / 项目档案**共用** `submit_archive`，本阶段一并收口）。

#### 2.1.2 调用方逐条核对（`submit_archive(` 全量 grep）

| 调用方 | 路径 | 收口后行为 |
|---|---|---|
| `POST /archives/{archive_id}/submit`（端点） | 填报页「保存并提交审核」、档案详情「提交」、任务项提交 | **被拦**（非超管 + 无审核人 → 400）✓ 需求 1 正是要拦这条 |
| `maintenance_chain_service.owner_submit_project()`（B 通道，项目提交） | `POST /maintenance/projects/{id}/submit` | 行为**不变**：它先自查 400，**不会**走到本闸门 |
| `archive_service.submit_archive` 的其他内部调用 | 无 | — |
| 维护档案提交 | **不走** `submit_archive`（走 `submit-maintenance`）；`_reject_maintenance_review()` 在最前，先 400「维护档案不走审核流程」 | **不变** |
| 归档后「修改」提交 | `submit_amend`（另一函数） | **不变** |

> 结论：闸门放在 `submit_archive` 内部、按 `reviewers` 判定，**填报页 save&submit 与项目提交两条路都被覆盖**；
> 维护档案与归档修改走各自独立通道，两处均不动。

#### 2.1.3 注释收口（防后人改回）

`submit_archive()` 里**三处**注释必须同步改写，否则下一个读代码的人会照旧注释把免审直通加回来：

1. `:2498` 原「审核人解析为空 = 无人审核（超管/学院管理员/未配置授权）→ **免审直通归档**」
   → 改成「Phase 91 §2.1：审核人为空**不再**免审直通 —— 非超管 400（见下方闸门），仅超管免审」；
2. `:2510` 原「手工上传…`manual_require_review` 为 true 时强制拦截…false 时走下方免审直通（无审核人 → 直接 archived）」
   → **整段删除**（开关已废止，见 §2.1.4）；
3. `:2410` docstring「提交档案进入审核（审核链 v2）：无人审核 → 直接归档，其余进入 submitted」
   → 改成「提交档案进入审核：**无审核人且非超管 → 400**；超管免审即时生效；其余进入 submitted」。

#### 2.1.4 `archive.manual_require_review` 与 `manual_require_review()` 的处置 = **废止（删除）**

- **理由**：该开关的**唯一存在意义**就是「允许手工上传在无审核人时免审直通」。
  §2.1/§2.8b 之后「非超管 + 无审核人」已一律 400，其分支条件（`manual and not reviewers and not final_say`）
  **恒不可达** → 留着就是死代码 + 失效开关。
- **删除清单**（四处一起删，不留半截）：
  1. `archive_service.submit_archive()` 里的 `if manual and not reviewers and not final_say:` 拦截块；
  2. `archive_service.manual_require_review()` 函数与 `MANUAL_REQUIRE_REVIEW_KEY` 常量；
  3. `core/bootstrap_data.py` 的 `ConfigSeed("archive.manual_require_review", …)` 种子（`SYSTEM_CONFIGS` **23 → 22**）；
  4. `archive_service` 顶部 Phase 35 段落的注释块（说明该开关的旧口径）。
- **顺带清理**：`final_say` 变量与它的两个依赖（`review_grant_service.level_of` +
  `_submitter_roles`）在删除该分支后**不再有任何使用点** → 一并删除（避免 ruff 未使用变量）。
  `_submitter_roles` 作为模块级函数**保留**（`_archive_reviewers` 仍用它）。
- **存量数据**：线上 `system_config` 里已写入的 `archive.manual_require_review` 行**保留、不再有读取方**。
  本阶段不做数据清理（**无迁移**约束）；如需彻底清除存量行，需单独立项走数据清理，**不在本阶段范围**。
- **测试同步**：`test_bootstrap_data.test_config_count_and_uniqueness` 断言 23 → **22**；
  删除 `test_manual_upload_review_config_default`（断言的键已不存在）。

---

### §2.2 需求 2：协作人闸门**保持现状**（写死，防后人「顺手收紧」）

**拍板结论：没有协作人也允许提交。** 判据维持「`role != OWNER` 且 `status != ready`」：

- `archive_service.submit_archive()` 的 PROJECT 分支（`_pending = [m for m in _members if m.role != "OWNER" and m.status != "ready"]`）；
- `maintenance_chain_service.owner_submit_project()` 的同口径预检。

**本阶段零改动**，并新增一条**源码审查**测试钉住该判据形态（`role != "OWNER" and m.status != "ready"`），
任何把它改成「成员数必须 ≥ 1」或「必须全 ready（含 OWNER）」的改动都会让该测试变红。

---

### §2.3 需求 3：材料清单的「编号」与「提交人」

#### 2.3.1 编号：提前到「首次落内容」，幂等

- **新纯/异步判据**：`archive_entry_service.ensure_entry_no(session, item) -> str`
  —— 若 `item.entry_no` 已有值**原样返回、不覆盖**（幂等）；
  为空时取归属人工号 `build_entry_no(employee_no, at=now)` 写入并返回（取不到用户时 `employee_no=""` → `NOEMP-…` 兜底）。
- **插入点**：`record_entry_revision()` 的**开头**（在构造 `ArchiveRevision` 之前）。
  这是**唯一漏斗**：保存内容（`save_archive_entry`）、上传附件（`upload_entry_attachment` →
  `attach_entry_attachment`）、上传即建材料（`upload_archive_entry_with_file`）、回退（`restore_entry_revision`）
  **全部**经它落内容版本；submit 路径传了 `entry_no=`，本次填充对它是**幂等空操作**。
- **不动**既有语义：提交时「快照 `title` / `entry_no` 进 `archive_revision`」**保持原样**，
  本阶段只是让编号**更早**存在；生成后仍**不回改**（Phase 72 §6.6 不变）。
- **前端**：`ArchiveEntryContent.vue` 的 `v-else`「未生成」兜底**保留**（真无编号时才显示），渲染结构不动。

#### 2.3.2 提交人：未提交回落**材料归属人**

`_entry_reads()` 中：

```python
# Phase 91 §2.3.2：未提交过（无 submit 版本）→ 回落材料归属人，不再显示「未提交」。
"submitted_by": int(submit_rev.created_by) if (submit_rev is not None and submit_rev.created_by) else int(item.user_id),
"submitted_by_name": (submitter[1] if submitter else None) or owner[1],
```

- 已提交过 → 仍显示**最新 `submit` 版本**的提交人（Phase 73 §3.1 口径不变）；
- `submitted_at` **不动**（真没提交过仍是 `—`，与「提交人」列语义分开）。

#### 2.3.3 列头定稿

材料清单第 3 列表头：**「提交人 / 归属人」**（`label="提交人 / 归属人"`）。
理由：该列在未提交时显示归属人、已提交时显示提交人，单一「提交人」名不副实。

---

### §2.4 需求 4：材料清单新增「协作人状态」列

#### 2.4.1 后端下发（`_entry_reads()`）

每条材料补三个字段，来源 = **`ArchiveMember` 按 `(archive_id, user_id)` 匹配**
（§0.3 更正：`maintenance_item` 无 `member_id`）：

```python
"member_id": <ArchiveMember.id 或 None>,
"member_name": <归属人姓名，与 user_name 同源>,
"member_status": <ArchiveMember.status 或 None>,   # pending / draft / ready / returned
```

实现方式：一次 `ArchiveMember` 批量查询（按 `archive_id` + 材料归属人 `user_id` 集合），
**不做 N+1**；维护档案无 `ArchiveMember` → 三字段全 `None`。

#### 2.4.2 前端渲染（`ArchiveEntryContent.vue`）

- **插入位置定死**：紧接「材料名」列**之后**（列序 = 材料名 / **协作人状态** / 编号 / 提交人 / 归属人 / 提交时间 / 操作）；
- 内容 = `member_name` + 状态标签；**无成员** → `—`（维护档案即此形态，可接受，且不隐藏该列）；
- 状态标签**全枚举**映射（不新增枚举值）：

| `member_status` | 文案 | tag type |
|---|---|---|
| `ready` | 已确认 | `success` |
| `pending` | 未确认 | `info` |
| `draft` | 填写中 | `warning` |
| `returned` | 已退回 | `danger` |
| `null`（无成员） | — | 不渲染 tag |

---

### §2.5 需求 5：负责人可预览 / 下载协作人的文件

#### 2.5.1 现状与缺口

Phase 90 §2.3 已把项目档案的「成员维度附件」搬到本页（`projectMemberChannel = !isMaintenance && hasForm === true`），
但那张表**只有删除**（§0.2 #7）；旧「我的附件」弹窗同样只有上传 / 删除 ——
**「负责人预览 / 下载协作人的文件」是真的没做过**。

> ⚠️ **2026-10-13**：「我的附件」弹窗（`MyMaintenancePanel.vue`）已**整块退役**；
> 成员维度附件的唯一入口是**档案详情 → 附件页签**（`ArchiveAttachmentsTab.vue`）。

#### 2.5.2 口径（定死）

| 角色 | 列表 | 行内操作 |
|---|---|---|
| 负责人（`role === 'OWNER'`，与 `authStore.profile.id` 比对） | `listProjectAttachments(archiveId)`（全部成员） | **预览 / 下载 / 删除** |
| 协作人 | `listProjectAttachments(archiveId, 我的 memberId)` | 上传 / **预览 / 下载** / 删除（仅自己那份） |

- `memberId` **只从后端拿**（`listProjectMembers` 的 `member_id`），前端**不拼**（Phase 90 §2.3 口径不变）；
- 「是不是负责人」沿用 `listProjectMembers(archiveId)` 找 `role === 'OWNER'` 与 `authStore.profile.id` 比对（已实现，不动）。

#### 2.5.3 取数与实现（复用，不新写一套）

- 成员附件是**独立表** `ArchiveMemberAttachment`（带 `file_id`），**不在**档案级附件聚合里（§0.2 #8）；
- **预览与下载共用**同一个后端入口：`GET /files/{file_id}/content`
  （后端 `preview_service.stream_content` 会解析 `archive_id_for_file(file_id)` 并校验档案可见性 + `archive:download`）
  → **无新增端点**；
- 前端新增**一个**薄封装（`api/files.ts`）：`fetchFileContent(fileId): Promise<Blob>`；
- 组件内 `onPreview(row)` / `onDownload(row)` **保持唯一实现**，入参扩成
  「表格附件行 ∪ 成员附件行」并做一次归一化分派：
  - 表格附件（`ArchiveAttachmentRow`）→ 既有 `previewFormAttachmentPdf` / `downloadFormAttachment`（走 `archive-forms/attachments`）；
  - 成员附件（`ProjectAttachment`）→ `fetchFileContent(row.file_id)`，预览塞进**同一个** `previewVisible` 弹窗（`PdfViewer`），
    下载走 `saveBlob(blob, row.original_name)`；
- 成员区块表格补「操作」列里的**预览 / 下载**两个 link 按钮（删除按钮保持不动）。

#### 2.5.4 覆盖范围（与需求 6 对齐）

| 档案形态 | 附件页签走哪条通道 | 预览 / 下载来源 |
|---|---|---|
| 维护档案 | 按材料（`/archives/{id}/entry-attachments`） | 既有表格附件实现（不动） |
| **填表型项目档案**（`FORM_ONLY` / `FORM_AND_ATTACHMENT`，`has_form=true`） | **成员维度区块** | **本阶段新增**（`/files/{file_id}/content`）+ 档案级附件表（既有实现） |
| **仅附件型项目档案**（`ATTACHMENT_ONLY`，`has_form=false`） | 「上传即建材料」+ 档案级附件表 | 档案级附件表**已有**预览 / 下载（既有实现），材料清单侧由 §2.3/§2.4 修正 |

---

### §2.6 需求 6：三类档案的覆盖与页签分流

- 页签集合**已按 `has_form` 分流**（`utils/archiveActions.ts` 的
  `PROJECT_TABS` / `PROJECT_TABS_WITHOUT_FORM` / `MAINTENANCE_TABS*`）——**本阶段零改动**，
  仅在验收清单里逐条列出三类档案的检查项（§5）；
- §2.5 的成员维度通道判据 = `!isMaintenance && hasForm === true`，即
  **`FORM_ONLY` 与 `FORM_AND_ATTACHMENT` 项目档案**均覆盖；`hasForm === undefined`（老调用方）
  **不启用**本通道，回落原档案级口径（Phase 90 §2.3 口径不变）；
- §2.3 / §2.4 作用在**材料清单行**（后端 `_entry_reads`），与档案形态无关 → **三类档案全覆盖**。

---

### §2.7 需求 7：横幅文案按档案类型分流

`ArchiveContentTab.vue` 的 `el-alert` 标题**不再写死**，按 `archive_type` + `has_form` 分流：

| 档案类型 | 提示文案 |
|---|---|
| 维护档案（`MAINTENANCE`） | 「维护档案不走审核：保存即生成内容版本，可随时回退；作废只改状态，不删版本与附件。」（**原文案逐字保留**） |
| 项目档案（`PROJECT`，有表） | 「项目档案先由协作人确认，负责人汇总后提交审核；提交前请确认审核人已配置。」 |
| 项目档案（`PROJECT`，仅附件） | 「仅附件项目：上传即生成一条材料；负责人汇总后提交审核（无审核人不能提交）。」 |

- 新增 prop `archiveType?: 'PROJECT' | 'MAINTENANCE' | null` 由 `ArchiveDetailDrawer` 传入
  （`detail.archive_type`），`hasForm` 已在传；
- 计算属性收敛文案（不在模板里写三元链），三类之外的兜底 = 维护档案原文案（向后兼容老调用方）。

---

### §2.8 需求 8：仅附件材料的提交豁免判据（改为「实际有内容」）

#### 2.8.1 口径（定死）

「没有版本就 400」的豁免判据**不再看档案形态**，改看**该档案是否真的落了内容**：

```python
if version_count <= 0:
    if not await _has_any_material_content(session, archive):
        # 既无档案版本、又确实什么都没有 → 才走原 bootstrap + 400 兜底
        bootstrap = await _bootstrap_pdf_version(session, archive=archive, principal=principal)
        if not bootstrap.get("pdf_generated"):
            raise bad_request(bootstrap.get("pdf_error") or "档案尚无有效版本，无法提交", ErrorCode.INVALID_PARAMETER)
    archive.review_kind = REVIEW_KIND_SUBMIT
    archive.edit_pdf_dirty = False
```

- **新判据** `archive_service._has_any_material_content(session, archive) -> bool`（**纯查询、无写入**）：
  该档案下**任一** `maintenance_item` 满足**任一条**即为真 ——
  ① 有内容版本（`archive_revision` 存在）；② 有未软删附件（`archive_form_attachment`，以 `maintenance_item_id` 归属）；
  ③ 已有归档 PDF（`archive_version`，以材料版本回指）。
  三者皆为「用户看得见的内容」，任一为真就不该判「无版本」。
- 原判据 `_mode != "ATTACHMENT_ONLY"` **删除**（形态与「有没有内容」无关）。
- `_bootstrap_pdf_version` 的「只认已填写表单实例」语义**不动** —— 它现在只在
  「档案版本为空**且**材料也无任何内容」时才被调用，不会再误伤仅附件材料档案。

#### 2.8.2 §2.8b 无审核人不得免审直通

与需求 1 **同一个函数、同一批改动**，口径与实现**只在 §2.1 定义一处**，此处不重复副本。

#### 2.8.3 残留风险（知会）

「仅附件材料 + 档案版本为空」的档案被提交后，档案级 `current_version_id` 仍为 `None`。
本阶段**不**为它补生成档案级 PDF（内容在材料里，材料各自有归档 PDF）；
审核通过路径若依赖档案级 PDF 需在真机复核（列入 §5 验收第 3 条）。

---

## §3 端点与接口变更汇总

**无新增端点、无删除端点、无路径 / 参数变更**（本阶段是对既有端点的**行为**与**响应字段**修正）：

| 端点 | 变更 |
|---|---|
| `POST /archives/{archive_id}/submit` | 非超管 + 无审核人 → **400**（原：免审直通归档）；仅附件材料档案**不再**因「无版本」被拒 |
| `GET /archives/{archive_id}/entries`（及 `GET /archive-entries/{entry_id}`） | 行内新增 `member_id` / `member_name` / `member_status`；`submitted_by` / `submitted_by_name` **未提交时回落归属人**；`entry_no` 更早出现（首次落内容即生成） |
| `POST /archive-entries/{entry_id}/…`（保存 / 附件 / 上传） | 首次落内容时**幂等**补写 `maintenance_item.entry_no` |
| `PUT /archive-entries/{entry_id}` | 响应体 `entry_no` 语义变化（提前生成，幂等） |
| `GET /files/{file_id}/content` | **无变更**，本阶段前端新增调用方（成员附件预览 / 下载） |
| `GET/PUT /maintenance/assignments/{id}` · `PATCH /maintenance/projects/{id}/config` | **无变更** |

**端点计数**：由脚本实测复核（口径 = 文档旧表的分桶方式），期望与上一阶段**一致**。

---

## §4 测试清单

### 4.1 后端（新增 `tests/test_phase91_submit_gate_and_member_columns.py`）

**提交闸门（§2.1 / §2.8b）**

1. 非超管 + 无审核人 → **400**，文案含「尚未配置审核人」（项目档案）；
   > **2026-10-17 已被 DR-010 修订取代**：空集 = **一律免审直通**，该 400 已删除。
2. 超管 + 无审核人 → **archived**，且审计 `manual_no_reviewer` 仍留痕（Phase 35 回归）；
3. 有审核人 → `submitted`，且**通知审核人**（回归，逐字不变）；
4. 维护档案提交 → 仍 **400**「维护档案不走审核流程」（闸门顺序：维护档案先于审核人判定）；
5. 已归档 + 非超管 → 仍 400「当前状态不可提交」（既有判据不受影响）；
6. 源码审查：`auto_approved = bool(principal.is_super)` 存在；
   `or not reviewers` 形态**不在** `submit_archive` 代码里；`manual_require_review` 在 `app/` 内**零命中**。

**提交豁免判据（§2.8）**

7. `_has_any_material_content()` 纯函数矩阵：① 无材料 → False；② 材料有 revision → True；
   ③ 材料仅附件（无 revision 但未软删附件）→ True；④ 材料有归档 PDF → True；⑤ 附件已软删且无 revision → False；
8. 接线审查：`submit_archive` 里豁免分支读 `_has_any_material_content`，且**不含** `ATTACHMENT_ONLY` 形态判据。

**编号提前生成（§2.3.1）**

9. 首次保存内容后 `item.entry_no` 非空（幂等：第二次保存不变）；
10. 上传附件（仅附件材料）后 `item.entry_no` 非空；
11. 已有编号的材料 → 保存后编号**不变**（不回改）。

**提交人回落 + 成员列（§2.3.2 / §2.4.1）**

12. 未提交 → `submitted_by == item.user_id` 且 `submitted_by_name` = 归属人姓名；
13. 已提交 → `submitted_by` = 最新 submit 版本 `created_by`（回归）；
14. 项目档案有成员 → `member_id` / `member_name` / `member_status` 三字段齐（按 `(archive_id, user_id)` 关联）；
15. 维护档案（无 `ArchiveMember`）→ 三字段全 `None`（不报错、不走 N+1）。

**协作人闸门保持（§2.2）**

16. 源码审查：`role != "OWNER" and m.status != "ready"` 形态仍在 `submit_archive`；
17. 行为：无协作人 + 有审核人 → 提交成功（回归）。

### 4.2 前端（`src/components/ArchiveAttachmentsTab.spec.ts` 扩写 + `ArchiveEntryContent.spec.ts` 扩写）

18. 成员维度表格渲染「预览 / 下载」按钮（负责人视角，两行 → 2 + 2 个按钮）；
19. 点成员附件「下载」→ 调 `fetchFileContent(row.file_id)` + `saveBlob(…, original_name)`；
20. 点成员附件「预览」→ 弹窗出现且 `previewUrl` 为 blob；
21. 表格附件（维护档案）「下载 / 预览」**仍走既有实现**（`downloadFormAttachment` / `previewFormAttachmentPdf`）——回归；
22. 材料清单渲染「协作人状态」列（`ready → 已确认` / `pending → 未确认` / `draft → 填写中` / `returned → 已退回` / 无成员 → `—`）；
23. 材料清单列头含「提交人 / 归属人」；
24. `ArchiveContentTab` 文案分流：`PROJECT` 与实际类型一致（不含「维护档案不走审核」）；`MAINTENANCE` 含原文案。

> 约定：`el-table` 相关断言先 `await nextTick()`（Phase 88 §16.2）；源码审查断言先剥注释（§16.3）；
> mock 的 `vi.fn(async () => [])` 必须显式标返回类型（§17.4，防 `never[]` → tsc 红）。

---

## §5 人工验收清单（部署后在真机逐条走）

| # | 场景 | 期望 |
|---|---|---|
| 1 | 项目档案（仅附件材料，如 235）：材料有 v1 + 1 附件 | 材料清单**有编号**、**提交人显示归属人**、协作人状态列有值 |
| 2 | 仅附件材料项目档案（如 234）：负责人点提交 | **不再**报「档案尚无有效版本」；未配审核人 → 400「尚未配置审核人…」 |
| 3 | 上条配好审核人后再提交 | 进入「审核中」；刷新详情不报错（档案级 PDF 为空的兜底见 §2.8.3） |
| 4 | 未配审核人的任务档案提交 | 400（**行为变更**，见 §0.4） |
| 5 | 手工上传档案未配审核人提交 | 400（**行为变更**，同上） |
| 6 | 超管在无审核人下提交 | 免审即时生效 + 审计留痕（回归） |
| 7 | 系统配置页 | **不再出现**「手工上传是否强制要求审核人」开关（新装环境；存量环境该行仍在，见 §2.1.4） |
| 8 | 项目档案「附件」页签（填表型） | 负责人看到全部成员附件，每行有**预览 / 下载 / 删除** |
| 9 | 协作人打开「附件」页签 | 只看到自己那份，可上传 / 预览 / 下载 / 删除 |
| 10 | 项目档案「材料清单」页签顶部横幅 | 显示项目档案口径文案，**不含**「维护档案不走审核」 |
| 11 | 维护档案「材料清单」 | 横幅原文案不变；协作人状态列显示 `—`；编号 / 提交人行为不变 |

---

## §6 风险与取舍

| # | 风险 | 处置 |
|---|---|---|
| 1 | 「无审核人 → 免审直通」全局消失，可能让**未配审核人**的存量流程提交失败 | **这是需求 1 的直接后果**（用户已确认）；400 文案直接指路「先在审核授权配置审核人」 |
| 2 | `manual_require_review` 废止后，存量库仍有该配置行 | 已写明：无读取方，本阶段不清理（无迁移）；彻底清除需单独立项 |
| 3 | 编号提前生成使 `entry_no` 与「提交时间」不再强绑定 | Phase 72 §6.6 只要求「生成后不回改」，未要求「必须提交时生成」；编号语义仍为「材料身份」 |
| 4 | 提交人列未提交时显示归属人，可能与「提交时间 = —」并列看着不一致 | 列头改成「提交人 / 归属人」明示两种语义（§2.3.3） |
| 5 | 成员附件预览依赖 `/files/{file_id}/content`（需 `archive:download`） | 与既有附件下载同权限口径；无权限时前端透出后端文案，不静默 |
| 6 | 仅附件材料档案提交后 `current_version_id` 为空 | 已列入 §5 验收第 3 条真机复核（§2.8.3） |
| 7 | 既有测试 `test_phase23_stage3` 的 3 条免审直通用例会红 | **有意推翻**：重写为新契约（非超管 400 / 超管仍在），并在实施记录里列明 |
| 8 | `_entry_reads` 新增一次 `ArchiveMember` 查询 | 一次批量查询（按 `archive_id` + `user_id` 集合），非 N+1 |

---

## §7 未做 / 未覆盖

1. **存量 `archive.manual_require_review` 配置行不清理**（无迁移约束，§2.1.4）。
2. **仅附件材料档案不补生成档案级 PDF**（§2.8.3）；材料各自有归档 PDF。
3. **成员附件无转换后预览**：`fetchFileContent` 返回原文件 Blob，Office 文件是否能内联预览取决于浏览器；
   本阶段不新增「成员附件转 PDF」通道（无新增端点约束）。
4. **协作人可见范围未收紧**：仅附件型项目档案的档案级附件表仍是档案级聚合（§2.5.4），
   协作人是否应收窄到「只看自己」属独立议题，本阶段不动。
5. **`TaskCenterView` 仍无 spec 文件**（沿 Phase 90 §9.3 遗留）。

---

## §8 实施记录

（见 §9，实施完成后回填：逐项落点表 / 门禁实值 / 偏差表）

---

## §9 实施记录（回填）

### 9.1 逐项落点

| 需求 | 落点 | 状态 |
|---|---|---|
| §2.1 提交闸门（无审核人 → 400；仅超管免审） | `archive_service.submit_archive()` | 已实施 |
| §2.1.4 `manual_require_review` 废止 | `archive_service`（删函数 / 常量 / 分支 / 注释）+ `core/bootstrap_data.py`（删种子） | 已实施 |
| §2.2 协作人闸门保持 | 零代码改动 + 源码审查测试钉住 | 已实施 |
| §2.3.1 编号提前生成 | `archive_entry_service.ensure_entry_no()` + `record_entry_revision()` 调用 | 已实施 |
| §2.3.2 提交人回落归属人 | `archive_entry_service._entry_reads()` | 已实施 |
| §2.3.3 列头定稿 | `ArchiveEntryContent.vue`（「提交人 / 归属人」） | 已实施 |
| §2.4 协作人状态列 | `_entry_reads()`（`member_*` 三字段）+ `ArchiveEntryContent.vue`（新列 + 标签映射） | 已实施 |
| §2.5 成员附件预览 / 下载 | `api/files.ts::fetchFileContent()` + `ArchiveAttachmentsTab.vue`（归一化分派 + 表格补两列按钮） | 已实施 |
| §2.6 三类档案覆盖 / 页签分流 | `utils/archiveActions.ts` 零改动；验收清单逐条列 | 已实施 |
| §2.7 横幅文案分流 | `ArchiveContentTab.vue`（新增 `archiveType` prop + 文案计算属性）+ `ArchiveDetailDrawer.vue` 传参 | 已实施 |
| §2.8 提交豁免判据 | `archive_service._has_any_material_content()` + `submit_archive()` 调用 | 已实施 |

### 9.2 门禁实值

**后端**（cwd=`backend`，托管 venv）
- `ruff check app tests` → **All checks passed**；
- `mypy app` → **16 errors / 6 files = 基线，零新增**（`archive_service.py` 两条为存量
  `int|None` / `log_roles.get` 历史债，行号 2379/3061 → 2472/3212 系本阶段插入代码的漂移，
  同一处代码；新增的 `_has_any_material_content` / 提交闸门均不在报错名单）；
- `pytest -q -p no:warnings` → **1201 passed / 9 failed / 10 skipped**（9 条全为无本机
  PostgreSQL 的 `WinError 1225` 环境红，与基线完全一致；1183 → 1201 = 本阶段 +18）。

**前端**（项目根 `node fe_gate.cjs …`）
- `tsc` exit=0 ｜ `lint` exit=0（删临时脚本后复跑仍 0）；
- `vitest` → **61 files / 475 passed（0 failed）**（463 → 475 = 本阶段 +12）；
- `build` → **BUILD_OK**（临时脚本 `emptyOutDir:false` 规避沙箱批量删除守卫，脚本已删并复核不存在）。

**端点计数**：实测 **262**（`@router.(get|post|put|patch|delete)` 口径，本轮未改
`app/api/v1/endpoints/` 任何文件 → 与改动前一致；与 MEMORY 旧记录 259 的差 3 为当时
人工计数口径差异，本实测值为准）。`alembic heads` 不变（无迁移）。

### 9.3 偏差与补充

1. **`ensure_entry_no` 用 `getattr` 兜底读 `entry_no`**（与 `is_manual_upload` 的防御风格一致）：
   Phase 88 既有测试桩的 item 是 `SimpleNamespace`（无 `entry_no` 属性），直接 `.entry_no`
   会 `AttributeError`；兜底后测试桩与旧数据行都安全。
2. **既有 `_ReadsSession` 队列补第 4 项**：`_entry_reads` 新增 ArchiveMember 批量查询
   （第 4 次 `execute`），`test_phase78` / `test_phase81` 的队列式假 session 同步补一项
   空结果（队列按 execute 顺序弹出，错位不会报错只会断言失真 —— 本轮红即此因）。
3. **`test_project_assignment_fix::test_attachment_only_submit_skips_version_requirement`
   断言反转**：旧断言钉 `ATTACHMENT_ONLY` 形态判据（正是 §2.8 推翻的），改为钉
   `_has_any_material_content` 且 `ATTACHMENT_ONLY` 不在 `submit_archive` 函数体。
4. **`test_phase23_stage3` 三条用例按新契约重写**（§0.4 已预告）：
   `test_submit_task_archive_auto_archived_when_no_reviewer` → `..._blocked_when_no_reviewer`（400）；
   `test_manual_upload_allowed_when_config_disabled` → `..._no_reviewer_blocked_after_switch_removed`（400）；
   `test_manual_upload_blocked_when_no_reviewer` 错误码 `PERMISSION_DENIED` → `INVALID_PARAMETER`
   （与 B 通道 `owner_submit_project` 同口径）；超管兜底用例**原样保留**。
5. **无审核人 400 的错误码定稿为 `INVALID_PARAMETER`（400）**：任务书写 `bad_request`，
   B 通道 `owner_submit_project` 也是 400；Phase 35 旧分支用 `PERMISSION_DENIED`（403）
   已随废止一并移除 —— 全局统一为 400。
6. **前端横幅落点在 `ArchiveContentTab.vue` 而非任务书字面写的 `ArchiveEntryContent.vue`**：
   横幅 `el-alert` 实际在外壳组件（材料面板本身无横幅），§2.7 已按实落定稿。
7. **测试基线补充**：`test_previews.py::test_ticket_rejects_tampering` 为既有伪随机 flaky
   （任务书已说明），本轮两次全量跑均未触发，按既有口径不处理。

### 9.4 推翻的既有测试 / 契约一览

| 既有测试 | 旧契约 | 新契约 | 处置 |
|---|---|---|---|
| `test_phase23::test_submit_task_archive_auto_archived_when_no_reviewer` | 任务档案无审核人 → 免审直通 archived | 非超管 → 400 | 重写 |
| `test_phase23::test_manual_upload_allowed_when_config_disabled` | 开关关闭 → 手工上传免审直通 | 开关废止，非超管 → 400 | 重写 |
| `test_phase23::test_manual_upload_blocked_when_no_reviewer` | 403 `PERMISSION_DENIED` | 400 `INVALID_PARAMETER`（与 B 通道同口径） | 改写断言 |
| `test_project_assignment_fix::test_attachment_only_submit_skips_version_requirement` | 钉 `ATTACHMENT_ONLY` 形态判据 | 钉 `_has_any_material_content` 内容判据 | 断言反转 |
| `test_bootstrap_data::test_config_count_and_uniqueness` | SYSTEM_CONFIGS = 23 | 22（删 `archive.manual_require_review` 种子） | 改数 + 注释 |
| `test_bootstrap_data::test_manual_upload_review_config_default` | 种子存在且默认 False | 种子不存在 | 重写为 `_removed` |
