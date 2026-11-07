# Phase 64：维护档案整改（一个逻辑档案 + 多个年度记录 + 内容版本）

> ⚠️ 本文件的「维护档案口径」部分已被 Phase 73 替换（`database.md:426`），§2.1 旧决策又被 Phase 78 变更；现行口径见 [当前口径.md](当前口径.md)。

> 触发：用户 2026-10-06 给出的《维护档案整改方案》。
> 状态：设计定稿 → 代码实施中。**不部署**（用户铁律：先开发、别着急部署）。
> 一句话核心：**维护档案不再审核；一个长期档案包含多个年度记录；每次修改都形成可回退的内容版本。**

## 1. 产品口径（先定死）

### 1.1 权限与审核彻底分开

```
有编辑权限 → 直接修改 → 写审计日志 → 自动生成版本
```

维护档案**不存在**：提交审核 / 审核中 / 已退回 / 修改申请 / 学院复核 / `review_grant` / `review_kind`。

> 现场事实：Phase 34 起维护档案**已免审直通**（`maintenance_chain_service.submit_item` 直接
> 置 `archive.status = archived`，不调 `submit_archive`）。本 Phase 去掉的是它**残留的审核字段读写**
> （`review_kind` 清空、`reviewed_at` 写入）以及**旧 1:1 建档模型**。

项目档案（`archive_type=PROJECT`）**保持现状**，只在维护档案路径上做隔离，不改项目审核。

### 1.2 一个档案包含多个年度记录

```
archive（逻辑档案：教学活动，series_key 稳定）
  ├── maintenance_item 2026 学年记录
  ├── maintenance_item 2027 学年记录
  └── maintenance_item 2028 学年记录
        每一条 → 多个 archive_revision（内容与附件版本快照）
```

**不是**「教学活动 2026 = 档案 A、教学活动 2027 = 档案 B」。

本次为**破坏式改造**（开发阶段，优先把模型做对），不做旧模型双写兼容。
开发库推荐按 §7 方案 A 重置；保留数据走方案 B 脚本。

## 2. 数据库整改（迁移 `0051_maintenance_archive_rework`）

`down_revision = "0050_rich_text_fields"`。

### 2.1 `archive` 新增两列

| 列 | 类型 | 说明 |
|---|---|---|
| `series_key` | varchar(255) NULL | 维护档案的稳定分组键，同键共用同一个 `archive` |
| `lifecycle_status` | varchar(20) NOT NULL default `'active'` | `active` 长期维护中 / `closed` 已结束维护 |

`series_key` 口径（纯函数 `archive_entry_service.build_series_key`）：

```
MAINT:college={college_id}:department={department_id}:owner={user_id}:category={category_id}:form={form_id or 0}
```

同一负责人 + 同一栏目 + 同一张表 → 2026/2027/2028 **共用同一个 archive**。
`form_id = 0` 表示「仅附件」档案（无表）。

索引：部分唯一 `uq_archive_series_key(series_key) WHERE series_key IS NOT NULL AND deleted_at IS NULL`；
普通索引 `ix_archive_lifecycle(lifecycle_status, archive_type)`。

维护档案**不再读写** `review_kind` / `prev_status` / `review_submitter_id` / `edit_pdf_dirty`，
也**不再用 `archive.maintenance_item_id` 作判据**（列保留，项目档案不动）。
维护档案的 `archive.status` 恒为 `archived`（建档即登记，历史「已归档」口径不变），
长期生命周期由 `lifecycle_status` 表达。

### 2.2 `maintenance_item` 状态口径

维护档案的年度记录状态：

```
draft      可编辑（新建/退回编辑）
finalized  已确认（教师点「确认」）
locked     截止或管理员锁定
cancelled  已取消
```

`ck_maintenance_item_status` 扩展为**并集**（`pending/ready/submitted/reviewing/rejected/completed/archived/cancelled/draft/finalized/locked`）。

> **为什么是并集而不是替换**：`maintenance_item` 同时被**项目档案的协作人**使用
> （`ready`「标记完成」、`submitted`/`archived` 同步项目档案状态）。整表替换会直接打断项目链路，
> 违反「不允许破坏项目档案现有审核流程」。因此：**维护档案代码只写新值**，
> 旧值仅为项目/历史数据保留。

维护档案侧新增/停用字段：

- 停用（列保留，维护档案代码不读写）：`reviewed_at`、`reject_reason`；
- `archive_id` 从「懒建回填」升级为**建档即写入**的主关联（item → archive）；
- 新增普通索引 `ix_maintenance_item_archive_year(archive_id, year, term)`。

**唯一性**：(archive_id, year, term) 在维护档案内唯一，由服务层 `get_or_create_archive_entry` 保证，
**不加 DB 唯一索引**——项目档案同样使用本表，`(archive_id, year, term)` 对协作人多条记录会误伤。

### 2.3 新表 `archive_revision`

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint | PK |
| archive_id | bigint | FK -> archive.id，CASCADE，必填 |
| maintenance_item_id | bigint | FK -> maintenance_item.id，CASCADE，可空（档案级 revision） |
| revision_no | integer | 年度记录内自增，从 1 开始 |
| change_type | varchar(20) | `save` / `restore` / `attachment`（CHECK） |
| content_json | jsonb | **完整内容快照**（不是差异） |
| attachment_manifest_json | jsonb | 附件清单快照 |
| pdf_version_id | bigint | FK -> archive_version.id，SET NULL |
| created_by | bigint | FK -> sys_user.id，SET NULL |
| created_at | timestamptz | 必填 |
| note | text | 可空 |

索引 / 约束：

- 部分唯一 `uq_revision_item_no(maintenance_item_id, revision_no) WHERE maintenance_item_id IS NOT NULL`；
- `ix_revision_item(revision_no DESC)` 辅助、`ix_revision_archive(archive_id, created_at)`、`ix_revision_pdf`。

`attachment_manifest_json` 结构：

```json
[
  {"attachment_id": 10, "field_key": "extra_pages", "file_name": "教案.pdf",
   "sha256": "...", "deleted": false}
]
```

铁律：

- `content_json` 存**完整快照**，不存差异；
- 回退**不覆盖**历史 revision，也**不删除**后续 revision；
- 回退**必须新增**一条 revision：`v1 → v2 → v3 → 恢复 v1 → v4（内容 == v1）`，历史仍是 `v1/v2/v3/v4`。

### 2.4 `archive_form_attachment` 改软删除

新增：`deleted_at`（timestamptz NULL）、`deleted_by`（bigint NULL，FK sys_user SET NULL）、
`revision_id`（bigint NULL，FK archive_revision SET NULL）。

删除附件 = **不物理删文件** + 置 `deleted_at/deleted_by` + 新增一条 revision + 审计「删除附件」。
替换附件 = 上传新附件 + 软删旧附件 + 新建 revision。
（否则历史回退恢复不了附件。）

### 2.5 迁移内容清单

1. 建表 `archive_revision`（+ 索引）；
2. `archive` 加 `series_key` / `lifecycle_status`（+ CHECK + 索引）；
3. 回填：对现存 `archive_type='MAINTENANCE'` **且能经 `archive.maintenance_item_id → maintenance_item.id`
   连上年度记录**的档案（存量链路的真实判据）按 §2.1 口径生成 `series_key`、置 `lifecycle_status='active'`；
   **同一 series 只给 id 最小的一条**（否则 `uq_archive_series_key` 建不起来），其余重复行的合并见 §7 方案 B；
4. `archive_form_attachment` 加 `deleted_at/deleted_by/revision_id`（+ FK）；
5. `maintenance_item` 重建 `ck_maintenance_item_status` 为并集；对**可判定为维护档案**的行做状态归一：
   `pending/draft/rejected → draft`、`submitted/reviewing/completed/archived/ready → finalized`、`cancelled → cancelled`
   （判据：`archive_id` 指向 `archive_type='MAINTENANCE'` 的档案；项目档案行不动）。
6. **不回填 revision**：现存维护档案在下一次「保存」时自然产生 `v1`；
   打开档案详情时由 §3.1.1 的 `ensure` **懒补**（有内容 / 附件 / 历史 PDF 才补 `v1`，否则只建空年度记录）。
   需要一次性立刻生成 → 跑 `backend/scripts/backfill_archive_revisions.py`（dry-run / `--apply`）。

### 2.6 迁移的离线校验（无 PG 也可跑）与一个必须知道的坑

本机无 PostgreSQL 时，**仍可**校验迁移能否正确渲染成 PG DDL（Alembic offline 模式不连库）：

```bash
cd backend
python -m alembic upgrade 0050_rich_text_fields:0051_maintenance_archive_rework --sql
# 反向同理：python -m alembic downgrade 0051_maintenance_archive_rework:0050_rich_text_fields --sql
```

**坑（已修复，务必保留修复）**：SQLAlchemy 的 `sa.text()` 会把 `:name` 当**绑定参数**。
`series_key` 的分隔符 `:department=` / `:owner=` / `:category=` / `:form=` 前面是引号 `'`，
会被解析成绑定参数（渲染成 `'NULL='`）——**SQL 依然合法、不报错**，但回填出的键变成
`MAINT:college=1NULL=2NULL=3...`，与 `build_series_key()` 口径不一致，
后续按 `series_key` 查既有档案会查不到 → **同一档案被重复创建**，正是本次整改要防的事。
（`'MAINT:college='` 因冒号前是字母 `T` 侥幸逃过，所以症状是「只错一半」，极难肉眼发现。）

修法：把分隔符里的冒号转义为 `\:`；`::text` 这类**双冒号**是类型转换、SQLAlchemy 本就识别，不必转义。
回归守卫见 `backend/tests/test_phase64_migration_series_key.py`（断言渲染后**零绑定参数**且分隔符逐字保留）。

## 3. 后端整改

### 3.1 新服务 `app/services/archive_entry_service.py`

| 方法 | 职责 |
|---|---|
| `build_series_key(...)` | 纯函数，§2.1 口径 |
| `get_or_create_archive_series(...)` | 按 series_key 复用 2026/2027 的**同一个 archive**；不存在才建 |
| `ensure_archive_entry(...)` | 在 archive 下按 (year, term) 取/建年度记录（幂等） |
| `list_archive_entries(archive_id)` | 年度记录列表（含状态、revision 数、当前 revision、附件数） |
| `get_entry_detail(entry_id)` | 单条年度记录详情 |
| `save_archive_entry(entry_id, content)` | **每次保存新增一条 revision** + 重新生成 PDF |
| `finalize_archive_entry(entry_id)` | `draft → finalized` |
| `cancel_archive_entry(entry_id)` | 作废年度记录 → `cancelled`；**不删内容、不删版本、不删附件**（可再「重新开放」救回） |
| `reopen_archive_entry(entry_id)` | `finalized/locked/cancelled → draft`（**仅管理员**）；对 `cancelled` 即「撤销取消」 |
| `list_entry_revisions(entry_id)` | 版本列表 |
| `get_entry_revision(entry_id, revision_id)` | 版本详情（含内容/附件清单/PDF） |
| `restore_entry_revision(entry_id, revision_id)` | 读旧 revision → **新增** revision（`change_type=restore`）+ 重新生成 PDF |
| `list_entry_attachments(entry_id)` | 年度附件清单 |
| `upload_entry_attachment(...)` | 上传 + 新增 revision（`change_type=attachment`） |
| `delete_archive_attachment(attachment_id)` | **软删除** + 新增 revision + 审计 |
| `ensure_archive_entry_for_archive(archive_id, year=None, term=None)` | **幂等补建**当前年度记录：取或建 → 补 `form_instance` → 补初始 revision（见 §3.1.1） |

权限（维护档案只控操作能力，资源范围后端强制）：

```
可写 = 年度记录负责人本人
     | maintenance:self:edit（且在本教研室/本学院范围）
     | maintenance:override / maintenance:configure
     | 超管
可读 = 可写 | 本教研室/本学院范围 + archive:view
cancel = 负责人本人（**仅 draft**，作废自己填错的年度）
       | maintenance:override / maintenance:configure（本范围，draft/finalized/locked）/ 超管
reopen = maintenance:override / maintenance:configure / 超管（含把 cancelled 撤销回 draft）
ensure = 档案负责人 | 档案上传人 | maintenance:configure | maintenance:override | 超管
       （**以上皆非 → 不报错**，只读返回已有年度记录）
```

作废口径（§9.1 补充）：作废**只改状态**（`draft/finalized/locked → cancelled`），
**不新增 revision**（内容版本只记「内容」，状态流转进审计日志），
内容 / 历史版本 / 附件全部保留；`locked` 需管理员直接作废（不必先 reopen）。
`finalized` 只有管理员能作废（已确认的年度属管理动作，与 §9.1「删整档」同一逻辑）。

**不新增权限码**：`archive:revision:restore` / `archive:attachment:manage` 在本期**确实不需要**
（由 `maintenance:self:edit` 覆盖），遵循方案「只在确实需要时增加」，避免权限码继续膨胀。

#### 3.1.1 `ensure`：打开档案详情时幂等补建年度记录

`POST /archives/{archive_id}/entries/ensure` 是**唯一的自动生成入口**
（**绝不在 `GET` 里偷偷写库**）。步骤：

| 步骤 | 行为 |
|---|---|
| 1 | 加载 archive；**非维护档案 → 400**（项目档案完全不受影响） |
| 2 | 无创建权限（既非负责人/上传人，也无 `maintenance:configure`/`override`/超管）→ **不报错**，返回已有年度记录（`created=false`），只读用户可正常浏览旧档 |
| 3 | `year = archive.year`、`term = 0`；按 `(archive_id, year, term)` 查年度记录 |
| 4 | 命中 → 复用（**幂等**，重复调用不产生重复数据）；未命中 → 认领存量 `archive.maintenance_item_id`（仅当它 `archive_id` 为空**且** year/term 匹配），否则新建一条 `draft` |
| 5 | **补 `form_instance`**（修掉年度记录 `form_instance_id = null` 的空壳缺口）：`form_id` 取自 `series_key` 的 `:form=N`（N>0）→ 年度记录 `form_id` → 该 archive 既有实例；先按 `(archive_id, form_id, year, term, member_user_id)` **查重**，命中则复用，未命中用 `form_service.open_manual_instance(...)` 建 |
| 6 | **补初始 revision**（§5 口径）：该年度记录尚无 revision **且**「有内容 / 有附件 / 有历史 PDF」时建 `v1`（`change_type=save`、`note='初始版本（自动生成）'`、`pdf_version_id` 取档案现存 `current_version_id`）——**不重新渲染 PDF**（批量渲染既慢又易失败）；**无内容无附件无 PDF → 只建空年度记录（`draft`），不建 revision** |
| 7 | 写审计日志（**仅实际创建时**） |

自动生成时机（四处，全部落到本 core）：新建维护档案建档后 / 新建维护任务建年度记录后 /
**打开旧档案详情时（前端调 `ensure`，失败静默）** / 新学年生成维护任务时。
四种时机**一律不创建新 archive**（年度记录挂到既有逻辑档案）。

`add_archive_entry()` **同样复用本 core**，因此手动「新增年度」也会补 `form_instance`（不再是空壳）。

### 3.2 `maintenance_chain_service.py`

- `_create_archive_for_item` / `_create_plain_archive_for_item` → 改为
  `archive_entry_service.get_or_create_archive_series(...)`：**不再一 item 一 archive**；
  不写 `maintenance_item_id`、不写 `review_kind`；
- `create_self_assignments` / `create_assignments` / `create_project`（仅维护侧）：
  建档即写 `item.archive_id`，状态置 `draft`；
- `submit_item` → 语义收敛为「确认」：`draft → finalized`，生成 revision + PDF（不再写 `reviewed_at`）；
- `auto_archive_due` → 到期把年度记录置 `locked`（不再置 `archived`）；
- `list_my_items` → **按逻辑档案聚合**返回（`entries: [{year,term,item_id,status,...}]`），供前端「一行 = 一个档案」；
- 维护档案路径**不再引用** `ReviewRecord` / `review_kind` / `review_submitter_id`。

### 3.3 `archive_service.py`

- `list_archive_attachments()` 改按 `archive → maintenance_item → archive_form_instance → archive_form_attachment`
  聚合，返回带 `year / term / entry_id / revision_id / field_label / uploaded_by_name`；
  过滤 `deleted_at IS NULL`（软删不展示）；
- `archive_source()` 判据由 `maintenance_item_id` 改为 **`series_key` 优先**：`series_key` 非空 →
  维护生成；`maintenance_item_id` / `task_item_id` 存量数据仍算维护生成；`project_id` → 项目生成；否则手工上传；
- 新增 `_is_maintenance_series()` —— **审核隔离的唯一判据** = `series_key` 非空（新模型）或
  `maintenance_item_id` 非空（存量）。**刻意不含**：`archive_type == MAINTENANCE`（该列默认值就是它，
  会误伤手工上传）与旧任务链路 `task_item_id`（历史任务档案的审核行为本次**不动**）；
- `is_manual_upload()`：`series_key` 非空一律返回 False（否则新模型的维护档案会被误判成手工上传）；
- `submit_archive` / `review_archive` / `request_amend` / `submit_amend` / `_review_amend`
  **入口守卫**：`_is_maintenance_series(archive)` → 400「维护档案不走审核流程」；
- `delete_or_request()`：维护档案**不走删除审核** —— 非超管 → 400（不给转 `review_kind=delete`），
  超管 → 直接软删（安全网，管理动作不属审核链）。详见 §9.1；
- `ensure_can_edit_archive()`：`series_key` 非空时**直接放行** —— 维护档案长期 `archived`
  （`lifecycle_status=active`），不再要求「先发起修改申请」；编辑能力改由年度记录状态与
  `archive_entry_service` 判定；
- 项目档案相关逻辑（`_sync_project_items_status` / `_reject_project_members`）**不动**。

### 3.4 `form_pdf_service.py`

新增 `generate_pdf_for_revision(...)`：

```
读取 revision.content_json
  → render_docx_bytes(content=...)   （已支持直接传内容字典，不查 archive_form_data）
  → 落盘 + ArchiveFile
  → 写 archive_version（source_ref 带 revision_id / form_instance_id）
  → 回填 archive.current_version_id + revision.pdf_version_id
```

导出 `render_content_pdf(...)` 供 service 调用。**回退也必须重新生成 PDF**（不能只切 `current_version_id`）。

### 3.5 `form_service.py` / `form_attachment_service.py`

- `form_service.save_draft`：内容校验通过后，若实例命中**维护档案年度记录**
  （`archive_entry_service.entry_for_instance`）→ 直接委托 `save_archive_entry` 生成 revision，
  返回体加 `revision_no`（前端提示「已保存，生成 vN」）；**不再**写
  `archive.edit_pdf_dirty` / `review_kind` / `archive.status`（维护档案）；
- 维护档案实例的**可编辑性不再看「档案是否已归档」**（它长期 `archived`）：
  - `_ensure_archive_instance_editable()`：`series_key` 非空 → 直接返回；
  - `_assert_instance_visible()`：`series_key` 非空 → 读写权交 `archive_entry_service`
    （负责人 / `override` / `configure` / 超管，**后端强制组织数据范围**）；
- `form_attachment_service`：维护档案实例的附件**上传/删除**委托 `archive_entry_service`
  （软删 + revision），权限与状态按年度记录判定；列表 / 必传计数一律过滤 `deleted_at IS NULL`；
- `archive_entry_service._apply_attachment_manifest()`：**回退时把附件软删状态对齐到目标版本清单**
  （目标版本里活的复活、回退之后才上传的软删），保证「回退后的附件清单」与该 revision 一致。

## 4. API 整改

新端点文件 `app/api/v1/endpoints/archive_entries.py`（无 prefix，`tags=["archive-entries"]`），
在 `api/v1/router.py` 注册。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives/{archive_id}/entries` | 年度记录列表 | `archive:view` |
| POST | `/archives/{archive_id}/entries` | 新增年度记录（**不新建 archive**） | `maintenance:configure` / `maintenance:override` / 超管 |
| POST | `/archives/{archive_id}/entries/ensure` | **幂等补建**当前年度记录（补 `form_instance` + 初始 revision；无创建权只读返回、不报错） | `archive:view`（服务层判创建权） |
| GET | `/archive-entries/{entry_id}` | 年度记录详情 | `archive:view` |
| PUT | `/archive-entries/{entry_id}` | **直接保存**（不进审核，生成新 revision） | 可写 |
| POST | `/archive-entries/{entry_id}/finalize` | 确认（`draft → finalized`） | 可写 |
| POST | `/archive-entries/{entry_id}/cancel` | 作废（`draft/finalized/locked → cancelled`；负责人仅限 `draft`） | 可写（状态细分在服务层） |
| POST | `/archive-entries/{entry_id}/reopen` | 重新开放（含「撤销取消」，**仅管理员**） | `maintenance:override` / `maintenance:configure` |
| GET | `/archive-entries/{entry_id}/revisions` | 历史版本列表 | `archive:view` |
| GET | `/archive-entries/{entry_id}/revisions/{revision_id}` | 单个历史版本（含 content / 附件快照） | `archive:view` |
| POST | `/archive-entries/{entry_id}/revisions/{revision_id}/restore` | 回退（**新增** revision，不删历史） | 可写 |
| GET | `/archive-entries/{entry_id}/attachments` | 年度附件 | `archive:view` |
| POST | `/archive-entries/{entry_id}/attachments` | 上传附件（multipart，生成 revision） | 可写 |
| DELETE | `/archive-attachments/{attachment_id}` | **软删除**附件（生成 revision） | 可写 |

兼容：`POST /maintenance/items/{id}/submit` 保留，语义改为 finalize。

## 5. 前端整改（已实现）

1. **档案中心按逻辑档案展示**（`TeacherArchiveTabs.vue`）：前端按**真实 `archive_id`** 聚合
   （同一 archive 的多条年度记录合并为一行），**不是**按名称的假分组 —— 后端返回的确实是同一个
   `archive_id`；行内「学年学期」列对维护档案改为年度入口 `2026 · 2027（2 个年度）`，
   点击打开年度记录面板。管理端全量列表（`ArchivesView.vue`）本就是**档案级**（一行一个 archive），
   维护档案行新增「年度记录」按钮打开同一面板。
   - 教师端页签变化：维护档案不再走审核 → 「已提交」页签只保留**项目档案**；
     维护档案统一在「我维护中的档案」按逻辑档案展示（存量 `pending/archived` 行也能落位，
     靠 `normalizeMaintenanceStatus` 归一）。
2. **年度记录面板**（新增 `components/ArchiveEntryPanel.vue`）：`[2026] [2027] + 新增年度`；
   展示状态 / 当前版本 vN / 截止时间；操作 = 保存（生成新版本）/ 确认 /
   **作废（只改状态，不删版本与附件）** /（管理员）重新开放（对已作废显示「撤销取消」）；
   附件列表 + 上传 + **软删除**（删除即生成一条 attachment 版本）；
   **新增年度不创建新 archive**（`POST /archives/{id}/entries`）。
3. **历史版本**：`v1 张三 2026-10-01 保存` 列表 + 预览（只读字段表）/ 对比（选两版逐字段 diff，
   变化行高亮）/ 恢复此版本（新增 revision）/ 下载当时 PDF（`GET /archive-versions/{id}/download`）。
   预览复用只读字段展示，**不重写** `RichTextField.vue`。
4. **填报页直接保存**（`FormFillView.vue`）：维护档案下**只有「保存」**（无「提交审核」「修改申请」，
   原提交区整块被 `<template v-if="!isMaintenanceArchive">` 包住）；保存后用返回的 `revision_no`
   提示「已保存，生成 vN」；不可编辑文案改为「该年度记录已确认 / 锁定，请联系管理员重新开放」。
5. **状态文案**（`utils/maintenanceStatus.ts`）：新增 `finalized=已确认` / `locked=已锁定`
   （`draft` 由「草稿」改为「填报中」，`cancelled` 为「已取消」），并新增
   `normalizeMaintenanceStatus()`（与后端 `normalize_status` 同规则：存量 `pending/rejected → draft`、
   `submitted/archived → finalized`），前端分桶前先归一，避免存量归档行掉页签。
6. **API 层**：新增 `api/archiveEntries.ts`（14 端点 + 版本文件下载）；`MaintenanceItem` 加
   `entries` / `current_entry_id`（`MaintenanceEntryBrief`）；`saveFormDraft` 返回加 `revision_no`。
7. **档案详情页内嵌年度记录**（`ArchivesView.vue` + 新增 `components/ArchiveEntryContent.vue`）：
   详情抽屉在「基本信息」之后、「表格清单」之前插入「年度记录」区，**不再要求先关详情、再去列表点按钮**。
   - **组件拆分**：原 `ArchiveEntryPanel.vue` 的年度记录能力整体抽到 `ArchiveEntryContent.vue`
     （年度标签 + 状态 / 版本 / 附件 / PDF 摘要 + 保存 / 确认 / 作废 / 重新开放 + 附件 + 历史版本预览 / 对比 / 回退），
     `ArchiveEntryPanel.vue` 退化为**弹窗外壳**（`el-dialog` + 内嵌 `<ArchiveEntryContent>`），
     **不复制第二套年度记录逻辑**；
   - **打开详情即自动补齐**：`openDetail()` 先 `detail = getArchive(id)`，维护档案再
     `await ensureArchiveEntries(id)`（**失败静默**，只显示已有年度记录，绝不让详情页打不开）
     → `archiveEntries = listArchiveEntries(id)`；`refreshOpenDetail()` 同步刷新；
   - **只切换不跳页**：点年度标签只切换当前年度（同一详情页内），不弹新页面；
   - 列表行的「年度记录」按钮保留（打开同一个面板外壳），维护档案行仍是一行 = 一个逻辑档案。

前端测试：`components/ArchiveEntryPanel.spec.ts`（8，含作废权限矩阵与「已作废无作废入口」）、
`components/ArchiveEntryContent.spec.ts`（新增：年度切换 / 状态与版本摘要 / 自动加载）、
`components/TeacherArchiveTabs.spec.ts`（+1 聚合用例）、
`utils/maintenanceStatus.spec.ts`（6，含新状态与归一）。

## 6. 测试与验收

后端必测（`tests/test_phase64_maintenance_archive.py`）：

- 同一负责人 + 同表 + 不同年份**只创建一条 archive**；
- 2026、2027 属于**同一个 archive**；
- 维护档案保存**不调用审核**（不接受 `review_kind` 写入）；
- 每次保存生成 revision；回退**新增** revision（历史保留）；
- 附件软删除与恢复（回退后附件清单与 revision 一致）；
- 作废年度记录**只改状态**（不新增 revision、不删内容 / 版本 / 附件）：负责人仅限 `draft`、
  管理员可作废 `finalized/locked`，管理员 `reopen` 可**撤销取消**；作废后不可编辑；
- PDF 从 revision 生成（内容与 revision 一致）；
- 项目档案审核**不受影响**；
- **`ensure` 幂等**：旧维护档案无年度记录时调用 → 自动补建一条；**连续调用两次不重复生成**；
- **`ensure` 补全**：有表时自动写 `form_instance_id`（按 `(archive_id, form_id, year, term, member)` **查重复用**，
  不重复建实例）；有历史内容 / PDF 时自动补 `v1` revision（**不重新渲染 PDF**）；
- **`ensure` 权限**：负责人 / 上传人 / `maintenance:configure` / `override` / 超管可触发；
  无创建权用户调用**不报错**且**不创建**（只读返回已有年度记录）；**项目档案不受影响**（400）。

**迁移与脚本的离线门禁（本机无 PostgreSQL 时唯一可用的手段，已落地）**

| 文件 | 条数 | 守什么 |
|---|---|---|
| `tests/test_phase64_migration_series_key.py` | 6 | `series_key` 回填表达式：源码带 `\:` 转义、渲染后**零绑定参数**、分隔符逐字保留、与 `build_series_key()` 同口径 |
| `tests/test_phase64_migration_structure.py` | 13 | 用记录式假 `op` 跑 `upgrade/downgrade`：**可逆**（建的必删）、与 **ORM 模型一致**（索引名/列/部分唯一谓词）、状态约束是**并集**且映射与运行时 `_STATUS_ALIASES` 一致 |
| `tests/test_phase64_backfill_script.py` | 22 | 回填脚本与运行时**口径不漂移**：状态映射、新状态集合、维护档案判据（**不吃 `archive_type` 默认值**）、`series_key` 现算结果 |

另一条离线手段见 §2.6：`alembic upgrade <rev>:<rev> --sql` 直接渲染 PG DDL（不连库）。

**仍需真机（有 PostgreSQL）完成的**：

1. `alembic upgrade head` 后 `alembic downgrade 0050_rich_text_fields` 再 `upgrade head` **往返一次**；
2. `scripts/backfill_archive_revisions.py` 连跑两遍 `--apply`（第二遍统计应全为 0，验幂等）；
3. 走下面「最终验收场景」。

前端必测：**打开维护档案详情即出现年度记录**（`ensure` 自动补建、失败静默不影响详情打开）、
列表只出现一行「教学活动」、年度切换（不跳页）、无审核按钮、历史版本可预览 / 恢复 / 下载当时 PDF、
附件增删替。

**最终验收场景**

```
创建「教学活动」→ 创建 2026 年度记录 → 填写并保存
→ 创建 2027 年度记录 → 列表仍只有一个「教学活动」
→ 修改 2027 → 上传附件 → 删除附件 → 查看历史 → 恢复 2026 v1 → PDF 与恢复内容一致
```

## 7. 数据迁移

**方案 A（推荐，开发库）**：导出必要测试档案 → 清空维护链路测试数据 → `alembic upgrade head` → 重跑种子 → 重建 2026/2027 测试档案。

**方案 B（保留数据）**：`backend/scripts/backfill_archive_revisions.py`
（**默认 dry-run**，加 `--apply` 才写库；容器内 `PYTHONPATH=/app` 运行；幂等、可重复执行）。做四件事：

1. **补 `series_key` / `lifecycle_status`**：命中「维护档案判据」且 `series_key IS NULL` 的行，
   按 §2.1 口径（学院 + 教研室 + 负责人 + 栏目 + 表）生成 `series_key`，`lifecycle_status` 置 `active`。
   **判据 = `series_key` 非空 或 `maintenance_item_id` 非空**，与 `archive_service._is_maintenance_series()`
   一致；**刻意不用 `archive_type`**（该列默认值就是 `MAINTENANCE`，会把手工上传档案误判为维护档案）。
2. **同系列合并（只软删）**：同一 `series_key` 命中多条 archive 时，保留 **id 最小**的一条作主档，
   把其余行的 `maintenance_item.archive_id` 改指主档（**不物理删**），再把这些多余 archive **软删**
   —— `uq_archive_series_key` 是部分唯一（`WHERE deleted_at IS NULL`），软删后主档才能拿到键；
3. **状态归一**：主档下的 `maintenance_item`：`pending/draft/rejected → draft`、
   `submitted/reviewing/completed/archived/ready → finalized`、`cancelled` 不动（同 §2.5 第 5 条）；
4. **补初始 revision**：年度记录已有 revision → 跳过（幂等）；否则用该年度 `archive_form_data.content`
   生成 `v1`（`change_type=save`，`note="历史数据回填"`）+ 附件清单快照。
   **不生成 PDF**（`pdf_version_id` 留空，批量渲染既慢又易失败；该年度的既有归档 PDF 由历史
   `archive_version` 承担），后续任何人再次「保存」时自然产生带 PDF 的 `v2`。

脚本**只写** `series_key` / `lifecycle_status` / `maintenance_item.status` / `archive_revision` /
`archive.deleted_at` 五类字段；**不碰**项目档案（`archive_type='PROJECT'`）与已软删的行。
**不要同时保留两套关系。**

## 8. Agent 禁止事项（照抄方案 §九）

1. 不允许只在前端按名称分组；2. 不允许继续使用审核字段处理维护档案；
3. 不允许为 2026、2027 创建两个 archive；4. 不允许直接覆盖表单最新内容；
5. 不允许物理删除附件；6. 不允许回退时删除后续 revision；
7. 不允许破坏项目档案现有审核流程；8. 不允许重写 `RichTextField`；
9. 不允许用 `review_grant` 决定维护档案能否编辑；10. 不允许先做 UI、后补数据模型。

## 9. 与方案的差异（需用户知悉）

| 项 | 方案 | 本实施 | 理由 |
|---|---|---|---|
| `maintenance_item.status` | 替换为 4 值 | **并集**（旧值保留） | 同表被项目协作人使用，替换会打断项目链路 |
| `archive_revision` 唯一约束 | `unique(maintenance_item_id, revision_no)` | 部分唯一（`maintenance_item_id IS NOT NULL`） | 允许档案级 revision（无年度记录） |
| 新增权限码 | 建议 2 个 | **不新增** | 现有 `maintenance:self:edit` 已覆盖，避免权限码膨胀 |
| (archive_id, year, term) 唯一 | 未提 | 服务层保证，不加 DB 唯一索引 | 项目档案同表，DB 唯一会误伤协作人多条记录 |
| 审核隔离判据 | `archive_type == MAINTENANCE` | `_is_maintenance_series()`：`series_key` / `maintenance_item_id` | 该列默认值就是 MAINTENANCE，会误伤手工上传；旧任务链路档案审核行为不动 |
| 端点条数 | 11 | **14**（多 `GET /archive-entries/{id}/revisions/{revision_id}`、`POST /archive-entries/{id}/cancel` 与 `POST /archives/{id}/entries/ensure`） | 历史版本页要预览**单个**版本快照；误建年度需可作废清理；旧档打开详情需幂等补建年度记录（且**不在 `GET` 里写库**） |
| 自动生成的补全范围 | 只提「自动补建年度记录」 | `ensure` 同时补 `form_instance`（按 `(archive_id, form_id, year, term, member)` **查重复用**）与初始 revision（`v1`，**不重新渲染 PDF**） | 修复 `add_archive_entry` 造成的**空壳年度记录**（有记录但 `form_instance_id` 为空 → 无法在线填表）；PDF 批量渲染既慢又易失败 |
| 附件「有效」判据 | 未提 | 列表 / 必传计数一律过滤 `deleted_at IS NULL` | 软删附件不算「已填」，否则确认校验会被已删附件蒙混 |
| 回退的附件语义 | 未提 | 回退时按目标版本清单**对齐软删状态** | 保证「回退后的附件清单 = 该 revision 的清单」 |
| 「作废年度」入口 | 未提 | 补 `POST /archive-entries/{id}/cancel`；**只改状态、不写 revision** | `cancelled` 在状态机中就位却无业务入口，误建年度无法清理；状态流转属审计不属内容版本 |
| `reopen` 的允许来源 | `finalized/locked` | 增加 `cancelled`（撤销取消） | 作废是低频管理动作，误操作必须能被管理员救回 |
| 存量回填脚本 | §7 提到 | 落地 `backend/scripts/backfill_archive_revisions.py`（默认 dry-run，`--apply` 写库） | 保留数据的迁移方案 B 需可执行、幂等、可复核 |

### 9.1 维护档案的「删除」与「作废」口径（本次定稿）

**（一）删整条逻辑档案** —— 维护档案**同样不走删除审核**（`delete_or_request` 非超管分支原本会置
`status=submitted` + `review_kind=delete`，与「维护档案不走审核」直接冲突），口径如下：

| 调用人 | 行为 |
|---|---|
| 超管 | **直接软删**整条逻辑档案（原安全网行为不变，不走审核） |
| 非超管（含负责人） | **400**「维护档案不走删除审核；请在档案中心维护具体年度记录，或联系管理员停用该维护档案」 |

理由：维护档案是**长期档案**（一条档案挂多年年度记录），删整条档案属于跨年度、不可逆的管理动作，
不应由年度记录负责人通过「审核申请」触发。

**（二）作废某个年度记录** —— `POST /archive-entries/{entry_id}/cancel`（本次补齐的业务入口，
`cancelled` 状态此前已在模型 / 状态机中就位但无入口）：

| 调用人 | 可作废状态 | 说明 |
|---|---|---|
| 年度记录负责人（本人 + `maintenance:self:edit`） | 仅 `draft` | 作废自己误建 / 填错的年度（如误建 2030） |
| `maintenance:override` / `maintenance:configure`（本范围）/ 超管 | `draft` / `finalized` / `locked` | 管理动作：已确认年度也需管理员才能作废 |

作废 = **只置 `status='cancelled'`** + 审计日志（`OperationType.UPDATE` + `detail.action='cancel'`，
与 `reopen` 同口径；**不新增 `OperationType` 枚举值**，避免波及前端操作类型映射与统计）；
**不新增 revision** —— 内容版本只记「内容」，状态流转进审计日志；**不删内容 / 历史版本 / 附件，不删 archive**。
已作废年度要复活 → 管理员走 `reopen`（`cancelled → draft`，见 §3.1）。
作废后该年度在列表中显示「已取消」，仍可只读查看全部历史版本。
`locked` 由管理员直接作废（不必先 reopen）；对整档删除链**无影响**（作废 ≠ 删档）。
