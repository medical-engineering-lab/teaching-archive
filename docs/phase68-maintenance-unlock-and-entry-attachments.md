# Phase 68：维护档案去掉「锁定」+ 非表格文件统一走年度附件

> 上游：`docs/phase64-maintenance-archive-rework.md`（维护档案模型）、
> `docs/phase65-teacher-permission-rework.md`（能力字段化）、
> `docs/phase67-archive-detail-ia-v2.md`（维护档案 5 页签、顶部单主操作）。
> 用户方案原文：本文件 §1 的引述；差异见 §6。

---

## 1. 目标口径（用户方案定稿）

```text
长期档案：教学活动
  ├── 2026 年度内容  →  在线表格内容 + 附件
  ├── 2027 年度内容
  └── 2028 年度内容
```

- **没有锁定**：年度记录只有 `draft / finalized / cancelled`；确认只是状态标记，随时可继续编辑；
  截止日期只表示「正常 / 即将到期 / 已逾期」，**不控制可编辑性**。
- **文件三分类**：在线表格 → `archive_form_instance/data`；普通文件 → **年度附件**；
  系统生成的 PDF → `archive_version`。非表格文件**不得**进 `archive_version`。
- 维护档案页签：`概览 | 年度内容 | 附件 | 历史记录 | 流转记录`（Phase 67 已达成，无「成果」页）。

---

## 2. 现状实测（本机侦察，2026-10-06）

| # | 现状 | 位置 |
|---|---|---|
| 1 | 状态并集含 `locked`；维护档案合法状态 4 个 | `models/maintenance.py:59`（CHECK 并集）、`:62` `MAINTENANCE_ITEM_STATUSES` |
| 2 | `STATUS_LOCKED` 常量 + `_EDITABLE=(draft,)` | `services/archive_entry_service.py:55`、`:68` |
| 3 | 保存**已经**会在非 draft 时回落 draft，但入口被 `can_edit_entry` 卡在 draft | 同上 `:1134-1137`、`:1151-1153` |
| 4 | `can_manage_attachments` **要求 `form_instance_id` 非空** | 同上 `:948-950` |
| 5 | 附件清单在无实例时**直接返回 `[]`** | 同上 `:1493-1494` |
| 6 | 删附件按 `attachment.instance_id` **反查**年度记录 | 同上 `:1537-1543` |
| 7 | 回退时附件清单对齐也以 `form_instance_id` 为闸门 | 同上 `:1389-1390` |
| 8 | `archive_form_attachment.instance_id` 是 **NOT NULL**，且**没有** `maintenance_item_id` / `archive_id` / `file_type` / `sha256` | `models/form.py:263-290` |
| 9 | 附件**下载/预览**接口按 `attachment_id` 走 `_load_for_rights(instance_id=...)` | `endpoints/forms.py:420`（preview-pdf）、`:440`（download）；`form_attachment_service.py:335/355/77` |
| 10 | 附件上传必须传 `instance_id`；端点对**无实例的年度记录直接 400** | `endpoints/forms.py:354`、`endpoints/archive_entries.py:340-343` |
| 11 | 附件聚合按 `instance_id → entry` 映射，**当档案下无实例时提前 `return []`** | `archive_service.py:1255-1272` |
| 12 | 截止**真的会拦提交**（`_assert_within_deadline` 抛 403） | `maintenance_chain_service.py:96-108`，调用点 `:2183` |
| 13 | 管理端三件套 `extend / makeup / reopen`；`makeup` 设 `late_allowed=True`，但 **`_assert_within_deadline` 并不读 `late_allowed`** → 存量空操作 bug | `:2517-2518`、`:2551-2552` |
| 14 | 到期定时任务**不只是锁定**：还给「从未填报 / 仅附件」的维护项**自动建档**（Phase 37 修的真 bug），并写 `item.status="locked"` + 一条「到期自动锁定」revision + `archive.status=ARCHIVED` | `:2686-2778`，`item.status="locked"` 在 `:2771`；Celery 注册 `workers/tasks.py:158`、`core/celery_app.py:35` |
| 15 | 维护项「填报」入口把 `finalized/locked` 一并视为不可填报 | `:2081-2089` |
| 16 | 建档时的状态归一守卫含 `locked` 白名单 | `:2289`、`:2327` |
| 17 | `POST /archives/{archive_id}/versions`（手工上传成 `archive_version`）**无维护档案守卫** | `endpoints/versions.py:50` |
| 18 | 迁移单头仍是 `0051_maintenance_archive_rework` → 新迁移编号 **0052** | `alembic heads` |
| 19 | 前端状态联合类型 / 文案含 `locked`（「已锁定」） | `api/archiveEntries.ts:18`、`utils/maintenanceStatus.ts:22/36/50/72`、`FormFillView.vue:589/686`、`ArchiveEntryContent.vue:215` |
| 20 | 前端主操作：维护档案「已确认 / 已锁定 / 已取消」**统一退化为「查看内容」** | `utils/archiveActions.ts:121` |

> 注：#13 是本次侦察**新发现**——`makeup` 补交在当前代码里对可编辑性毫无作用（`late_allowed` 只写不读），
> 等于一个点了没效果的按钮。这与用户方案「删除 makeup」的判断一致，属确认而非新增。

---

## 3. 状态机（去掉 `locked`）

```text
draft      填写中
finalized  已确认
cancelled  已取消
```

| 动作 | 允许来源 | 动作后状态 | 权限 |
|---|---|---|---|
| 保存 | `draft` / `finalized` | `draft`（自动回落）+ 新 revision | 有写权（负责人 / 管理维度） |
| 确认完成 | `draft` | `finalized` | 有写权 |
| 回退历史版本 | `draft` / `finalized` | `draft` + 新 revision | 有写权 |
| 上传 / 删除附件 | `draft` / `finalized` | 不变（附件动作不回退状态） | 有写权 |
| 作废年度 | 负责人：`draft`；管理员：`draft` / `finalized` | `cancelled` | 见 `can_cancel_entry` |
| **撤销取消** | `cancelled` | `draft` | 仅管理员 |

删除的分支：`locked`、`finalized → draft`（“重新开放”语义消失，教师自己能编辑）、
`截止后禁止保存/确认`。

**能力字段最终形态**（6 个，签名不变）：

```text
can_edit                 status ∈ {draft, finalized} 且有写权
can_finalize             status == draft 且有写权且有 ≥1 版本        ← 新增 status 限制
can_cancel               同 can_cancel_entry（负责人仅 draft）
can_reopen               status == cancelled 且是管理员              ← 语义收敛为「撤销取消」
can_restore              status ∈ {draft, finalized} 且有写权且有 ≥1 版本
can_manage_attachments   有写权且 status != cancelled                ← 去掉 form_instance_id 闸门
```

---

## 4. 数据模型（**放宽现有表**，不建新表）

`archive_form_attachment` 加一列、改一个约束：

```text
+ maintenance_item_id  BIGINT NULL  REFERENCES maintenance_item(id) ON DELETE CASCADE
~ instance_id          NOT NULL  →  NULL（可空）
+ CHECK (instance_id IS NOT NULL OR maintenance_item_id IS NOT NULL)   -- 二者必居其一
+ INDEX ix_form_attachment_entry (maintenance_item_id, deleted_at)
```

一行数据三种形态：

| 形态 | instance_id | maintenance_item_id |
|---|---|---|
| 项目 / 任务表单字段附件（不变） | 有 | NULL |
| 维护档案年度附件（该年度有在线表） | 有 | 有 |
| 维护档案年度附件（**该年度只有附件**） | **NULL** | 有 |

**为什么不用新表（与用户方案的差异，见 §6 第 1 条）**：`archive_form_attachment.id` 不变 →
下载 / 预览 / 软删 / 聚合 / 前端附件页 / `archive_revision.attachment_manifest_json`（存的就是
`attachment_id`）**全链路零改动**；迁移只做 `ADD COLUMN` + `DROP NOT NULL` + 回填 + 加约束，
**零行搬迁、id 不变**。在「无 git、无本机 PG、迁移不可回滚」的前提下，这是唯一低风险解。
新建表则要复制一整套存储 / 下载 / 预览 / 聚合逻辑、另开下载预览接口、改前端调用，
且 `file_type` / `sha256` 在存量数据上无从回填。

**不新增 `archive_id` 列**：可由 `maintenance_item.archive_id` 或 `archive_form_instance.archive_id`
推导，落库会漂移。

**不新增 `file_type` / `sha256` 列**：本轮无消费方（前端按扩展名渲染，校验走白名单 + 大小）。
若后续要做秒传 / 去重，再单开一轮加列（加可空列是安全操作）。

---

## 5. 迁移 `0052_maintenance_unlock_attach`

严格按此顺序（**先归一再改约束**，否则 CHECK 会拦住归一）：

| # | 步骤 | 关键点 |
|---|---|---|
| 1 | `archive_form_attachment.instance_id` → `DROP NOT NULL` | 先松约束，才能插无实例行 |
| 2 | `ADD COLUMN maintenance_item_id` + FK + 索引 `ix_form_attachment_entry` | — |
| 3 | **回填**存量维护档案附件：<br>`UPDATE archive_form_attachment a SET maintenance_item_id = m.id FROM archive_form_instance i JOIN maintenance_item m ON m.form_instance_id = i.id WHERE a.instance_id = i.id AND a.maintenance_item_id IS NULL` | JOIN 条件天然只命中**维护档案**实例；项目 / 任务实例的 `archive_form_instance.task_item_id` 路径不会匹配 → 项目侧一行不动 |
| 4 | 加 `CHECK (instance_id IS NOT NULL OR maintenance_item_id IS NOT NULL)` | 命名 `ck_form_attachment_owner` |
| 5 | 存量 `locked` 归一：<br>有内容（该 item 存在 `archive_revision` **或**存在未软删附件）→ `finalized`；<br>其余 → `draft` | 分两条 UPDATE，`draft` 那条不带条件收尾 |
| 6 | 重建 `maintenance_item.status` 的 CHECK：并集去掉 `'locked'` | **必须在第 5 步之后**；并集保留项目链旧值 |
| 7 | `archive_revision.attachment_manifest_json` | **不动**（option B 下 `attachment_id` 不变，manifest 天然有效） |
| 8 | `maintenance_item.late_allowed` | **保留列**，只删业务引用（见 §6 第 5 条） |
| 9 | downgrade | 反向：CHECK 加回 `'locked'`、删新约束、`instance_id` 回 NOT NULL（若有无实例行则先报错提示）、删列 |

`0051` 那个「`sa.text()` 里的冒号被当成绑定参数、静默产出坏 `series_key`」的坑（见
`docs/phase64-maintenance-archive-rework.md` §2.6）在本迁移里**不会出现**（无文本拼接），
但仍按老规矩做**离线渲染校验**。

---

## 6. 与用户方案的差异表

| # | 用户方案 | 本落档 | 理由 |
|---|---|---|---|
| 1 | 新建 `archive_entry_attachment` 表并迁移存量 | **放宽 `archive_form_attachment`** | id 不变 → 下载/预览/软删/聚合/前端/manifest 全链路零改动；迁移可降为「加列 + 松约束 + 回填」。新建表要复制一套存储与预览逻辑（`forms.py:420/440` 与 `form_attachment_service` 全按 `instance_id` 定位），在无 git / 无本机 PG 下不可接受 |
| 2 | 能力字段改名为 `can_uncancel`，删 `can_reopen` | **保留 `can_reopen` 名称，语义收敛为「撤销取消」** | 前端 `ArchiveEntryContent.vue:435` 已有 `status === 'cancelled' ? '撤销取消' : '重新开放'`，去掉 finalized 分支后**自动**只剩「撤销取消」；改名要连带改前端 + spec + `maintenance_chain_service` 的 `reopen` 文案，纯增风险 |
| 3 | 新表字段含 `file_type` / `sha256` | **不加这两列** | 本轮无消费方；存量行无从回填；加可空列随时可补 |
| 4 | 新表字段含 `archive_id`（必填） | **不加** | 可由 `maintenance_item.archive_id` / `archive_form_instance.archive_id` 推导，落库会漂移 |
| 5 | 删 `late_allowed`、删 `makeup`、删 `reopen locked` | 删**业务语义**（`makeup` 分支 + `_OVERRIDE_ACTIONS` 两员 + 截止拦截 + `locked` 分支），**保留 `late_allowed` 列** | 删列要多一次 DDL 且要重建 `ix_maintenance_item_deadline(deadline, late_allowed)`；留一列死列无副作用，风险更小 |
| 6 | §6.7「更新 `archive_revision.attachment_manifest_json`」 | **不需要** | option B 下附件 id 不变，manifest 里存的 `attachment_id` 依然有效 |
| 7 | 未提「确认是否受截止限制」 | **确认也不再受截止限制** | 与「截止不控制可编辑性」同源；确认只是状态标记 |
| 8 | 未提 `archive.status` 在到期任务里的处置 | **保留 `archive.status = ARCHIVED` 的一致性写入** | `models/archive.py:130` 明确「维护档案的 `status` 恒为 `archived`（建档即登记）」；去掉锁定不等于改这条不变式 |
| 9 | 未提「到期是否还落一条快照 revision」 | **去掉** | 那条 revision 是「锁定」的伴生动作（`note="到期自动锁定"`），且会触发 PDF 渲染；到期只提醒就不该写库 |
| 10 | 未提教师端手动上传链路 | **不受影响** | 手工上传档案 `series_key` 为空 → `is_manual_upload()==True` → 不是维护档案；新增的 400 守卫按 `is_maintenance_archive()` 判定，碰不到它 |

---

## 7. 后端改造清单

### 7.1 `models/maintenance.py`
- `_ITEM_STATUSES`（`:59`）：并集去掉 `'locked'`。
- `MAINTENANCE_ITEM_STATUSES`（`:62`）：改为 `("draft", "finalized", "cancelled")`。
- 注释更新：Phase 68 起维护档案无锁定。

### 7.2 `services/archive_entry_service.py`
- 删 `STATUS_LOCKED`（`:55`）及 `__all__` 里的引用（`:1650`）。
- `_STATUS_ALIASES`（`:59`）**新增 `"locked": STATUS_FINALIZED`**：迁移已清库，这是双保险，
  万一漏网也不炸（读时归一，不写库）。
- `_EDITABLE`（`:68`）→ `(STATUS_DRAFT, STATUS_FINALIZED)`。
- `_entry_reads`（`:942-950`）：按 §3 表格改 6 个能力字段；`can_manage_attachments`
  **去掉** `item.form_instance_id is not None`；`can_finalize` 补 `status == draft`。
- `save_archive_entry`（`:1134-1137`）：错误文案去掉「请先重新开放」→ 改为「已作废的年度记录不可编辑」。
  回落 draft 的逻辑（`:1151-1153`）已存在，无需改。
- `reopen_archive_entry`（`:1209-1215`）：docstring 改「撤销取消（仅管理员）：`cancelled → draft`」；
  来源收窄为 `(STATUS_CANCELLED,)`。
- `can_cancel_entry`（`:1238-1249`）/ `cancel_archive_entry`（`:1260-1276`）：去掉 `STATUS_LOCKED`；
  报错文案去掉「锁定」。
- `restore_entry_revision`（`:1432-1435`）：删 `if status == STATUS_LOCKED` 分支。
- `_apply_attachment_manifest`（`:1389-1416`）：闸门从 `form_instance_id is None` 改为
  **按 `maintenance_item_id == item.id` OR `instance_id == item.form_instance_id`** 取行。
- `list_entry_attachments`（`:1487-1527`）：删无实例早返回；查询条件改
  `or_(instance_id == item.form_instance_id, maintenance_item_id == item.id)`；
  `instance_id` 返回值可为 `None`。
- `delete_archive_attachment`（`:1530-1594`）：反查年度记录改为
  **优先 `maintenance_item_id`**，回落 `form_instance_id`。
- **新增** `upload_entry_attachment(session, *, principal, item, archive, field_key, file_name, data)`：
  复用 `form_attachment_service.validate_upload` + 同一 StorageDriver 前缀 `form-attachments/`
  + `ATTACHMENT_OBJECT_PREFIX`，建行时同时写 `instance_id`（有则写）与 `maintenance_item_id`，
  再调 `attach_entry_attachment` 落 revision + 审计 + `emit_archive_changed`。
  端点**统一走它**，把「实例路径」和「无实例路径」合成一条，顺带消灭现存的
  「同一次上传写两条 revision」隐患（`endpoints/archive_entries.py:349-351` 的注释警告）。

### 7.3 `services/form_attachment_service.py`
- `upload()`（`:116-214`）：维护档案实例分支里**补写 `attachment.maintenance_item_id = entry.id`**，
  让走实例路径的上传与 §4 的三种形态一致。
- `_load_for_rights`（`:77`）→ 增加「附件无实例」通路：`attachments/{id}/download` 与
  `/preview-pdf` 在 `instance_id IS NULL` 时改用 `archive_entry_service.can_read_entry` 授权
  （否则**仅附件型年度的附件下载不了**）。`attachment_for_download`（`:335`）、`preview_pdf`（`:355`）
  随之改签名（按 attachment 而不是 instance）。

### 7.4 `services/archive_service.py`
- `list_archive_attachments`（`:1240-1325`）：聚合口径扩为
  「该档案下 inststance 的附件 **∪** 该档案下年度记录的 `maintenance_item_id` 附件」；
  `entry_by_instance` 映射补 `entry_by_item`；`year/term/entry_id` 在有 `maintenance_item_id` 时
  直接取年度记录（更稳）。注意 `:1271 if not instance_ids: return []` 的前提被打破。

### 7.5 `services/maintenance_chain_service.py`
- **删** `_assert_within_deadline`（`:96-108`）及其唯一调用点 `submit_item`（`:2183`）；
  连带删它 docstring 里的「请联系管理员延期、补交或重新开放」。
- `submit_item`（`:2181-2182`）：`status in ("locked","cancelled")` → `("cancelled",)`；
  docstring 第 2 条「截止后锁定」删掉。
- `start_fill_item`（`:2081-2089`）：阻止列表去掉 `finalized` / `locked`（保留
  `submitted/reviewing/completed/archived/cancelled`）；即 `finalized` 允许继续填报。
- 建档归一守卫（`:2289`、`:2327`）：白名单改 `("draft", "finalized", "cancelled")`。
- `_OVERRIDE_ACTIONS`（`:2517-2518`）→ `("extend",)`；删 `makeup` 分支（`:2551-2552`）
  与 `reopen`；`_apply_override` 相关帮助函数（`:2600-2645`）同步收窄，
  **不再写 `late_allowed`**（列保留）。
- `auto_archive_due`（`:2686-2778`）：**保留**建档能力与 `archive.status/archived_at` 写入；
  **删除** `item.status = "locked"`（`:2771`）与那条 `note="到期自动锁定"` 的 revision；
  日志事件名 `maintenance_auto_lock` → `maintenance_due_archive_synced`；
  返回键 `archived` → `created_or_linked`。docstring 重写为「到期建档 + 逾期标记（不锁内容）」。
  ⚠️ `tests/test_project_assignment_fix.py:216-219` 断言函数体含 `select(MaintenanceItem)` /
  `_create_plain_archive_for_item(` / `_create_archive_for_item(` —— 这三样都保留，用例不用改。
- `:5619 revived_item.late_allowed = False`：随 makeup 一并删。
- `__all__`（`:5935`）：`auto_archive_due` 保留（改名会影响 Celery 注册与既有测试）。

### 7.6 端点
- `endpoints/archive_entries.py:340-343`：删「没有在线表格实例，无法挂载附件」的 400；
  改为调 §7.2 新增的 `upload_entry_attachment`。
- `endpoints/versions.py:50`（`POST /archives/{archive_id}/versions`）：加维护档案守卫 →
  `is_maintenance_archive(archive)` 时 400「维护档案的文件一律进年度附件；`archive_version`
  只由系统生成的 PDF 产生」。
- **端点总数不变（仍 212）**：复用既有 `GET|POST /archive-entries/{id}/attachments`、
  `DELETE /archive-attachments/{id}`、`GET /archive-forms/attachments/{id}/{download,preview-pdf}`。

### 7.7 迁移与脚本
- 新增 `migrations/versions/0052_maintenance_unlock_attach.py`（按 §5）。
- `scripts/backfill_archive_revisions.py`：确认它不依赖 `locked`（`:1` 处命中是注释/判据），必要时同步。

---

## 8. 前端改造清单

| 文件 | 改动 |
|---|---|
| `api/archiveEntries.ts` | `ArchiveEntryStatus` 去掉 `'locked'`（`:18`）；`can_reopen` 注释语义改「撤销取消」 |
| `api/maintenance.ts` | `MaintenanceItemStatus` 去掉 `'locked'`（`:60`）；`_OVERRIDE_ACTIONS` 类型去掉 `makeup`/`reopen`（`:751`）；`archive_version` 上传相关调用的守卫提示 |
| `utils/maintenanceStatus.ts` | 删 `locked` 标签 / 颜色（`:22/36`）；`EDITABLE_MAINTENANCE_STATUSES` → `['draft','finalized']`（`:50` 附近）；模块 docstring 状态机改三段（`:8`、`:72`） |
| `utils/archiveActions.ts` | 维护档案主操作：`finalized` 从「查看内容」改为**「继续填写 / 编辑内容」**（`:121`）；`can_reopen` 分支只对 `cancelled` |
| `components/ArchiveEntryContent.vue` | 「确认」文案改为「确认后仍可继续编辑，仅作状态标记」（`:215`）；「重新开放」按钮文案/提示（`:234/244/247`）收敛为「撤销取消」；作废提示（`:262`）去掉「重新开放」措辞；按钮 `v-if` 组合按 §3 调整 |
| `views/FormFillView.vue` | `:589`「已锁定」标签、`:686`「该年度记录已确认 / 锁定，不可再编辑…」→ 改为「已确认（可继续编辑）」 |
| `components/TeacherArchiveTabs.vue` | 管理端「补交 / 重新开放」入口下掉（`:220` 附近），只留「延期」 |
| `components/ArchiveAttachmentsTab.vue` | 附件页文案里的字面 Markdown 星号 `**当前年度**`（`:155`）改成正常强调；无实例年度也能上传（`can_manage_attachments` 放宽后自然生效） |
| `components/ArchiveOutcomeTab.vue` | 维护档案本就不展示该页签（Phase 67 口径），无需改 |

---

## 9. 测试清单

### 后端（新增 `tests/test_phase68_maintenance_unlock.py`）
- **状态**：`draft` 可编辑；`finalized` 可编辑且保存后回 `draft` + 新 revision；
  `cancelled` 不可编辑；`cancelled` 仅管理员可撤销取消；`locked` 不再出现在
  `MAINTENANCE_ITEM_STATUSES` / `_EDITABLE`；`_STATUS_ALIASES["locked"] == "finalized"`；
  `can_finalize` 在 `finalized` 下为 `False`。
- **截止**：`submit_item` 在 `deadline < today` 时**仍能确认**；`_assert_within_deadline`
  已不存在；`_OVERRIDE_ACTIONS == ("extend",)`。
- **附件**：有表年度可上传；**无表年度也可上传**（`instance_id IS NULL` + `maintenance_item_id` 有值）；
  附件软删 + 回退恢复；附件进 revision manifest；上传只写**一条** revision（回归用例，防双写）。
- **容量/权限**：`can_manage_attachments` 无实例时为 `True`（有写权）；无写权恒 `False`。
- **`archive_version`**：维护档案 `POST /archives/{id}/versions` → 400；手工上传档案（`series_key` 空）不受影响。
- **项目档案回归**：项目附件逻辑不变、项目文件版本逻辑不变、项目审核不变、`is_manual_upload` 口径不变。
- **迁移离线守卫**（新增 `tests/test_phase68_migration_structure.py`，沿用 Phase 64 的**记录式假 `op`** 手法）：
  可逆、与 ORM 模型一致、CHECK 并集去 `locked`、新约束名与索引名、
  `0052` 的**升级顺序**（归一在改 CHECK 之前）。
- **到期任务**：`auto_archive_due` 函数体不再含 `item.status = "locked"`；
  仍含建档调用（保住 `test_project_assignment_fix.py` 三条断言）。

### 前端
- `maintenanceStatus.spec.ts`：删 `locked` 断言，补 `finalized` 可编辑。
- `archiveActions.spec.ts`：维护档案 `finalized` → 「继续填写」；`cancelled` → 「撤销取消」。
- `ArchiveEntryContent.spec.ts`：确认文案、撤销取消按钮、`can_manage_attachments` 无实例场景。
- `ArchiveAttachmentsTab.spec.ts`：无实例年度可上传。
- `ArchiveDetailDrawer.spec.ts`：维护 5 页签不变（回归）。

---

## 10. 验收

### 10.1 本机可做（无 PG）
- `ruff check app tests` 全绿；`mypy app` 19 条存量零新增；`pytest -q` 基线
  `769 passed / 9 failed / 10 skipped`（+ 本轮新用例）；`alembic heads` 单头 `0052`。
- `alembic upgrade 0051:0052 --sql`（**offline 渲染 PG DDL**）+ downgrade 渲染，
  逐条核对 §5 顺序与约束名。
- 前端 `vue-tsc --noEmit` / `eslint .` / `vitest run`（基线 303 passed / 47 files）/
  `vite build`（**直接跑 JS API，不预清 dist**）。

### 10.2 必须真机（有 PostgreSQL）
1. `alembic upgrade head`：**先备份**，跑前 `SELECT count(*) FROM maintenance_item WHERE status='locked'`，
   迁移后该数应为 0；`archive_form_attachment` 里 `maintenance_item_id IS NOT NULL` 的行数与
   「维护档案实例附件」预期一致；项目档案附件行一行未动。
2. `alembic downgrade -1` 往返（若存在无实例附件行，downgrade 须给出明确报错而不是静默失败）。
3. 教师端：打开一个**仅附件型**维护档案 → 年度内容 → 上传附件 → 成功；下载 / 预览成功。
4. 教师端：把一个年度「确认完成」→ 再点「继续填写」→ 能进表单 → 保存 → 状态回「填写中」+ 新版本。
5. 逾期维护项：仍可保存 / 确认，界面只显示「已逾期」。
6. 管理端：三件套只剩「延期」；「作废年度」后出现「撤销取消」。
7. `POST /archives/{id}/versions` 打维护档案 → 400；打手工上传档案 → 正常。

---

## 10.3 本机验收结果（2026-10-06 实测）

| 项 | 命令 | 结果 |
|---|---|---|
| 后端 lint | `ruff check app tests migrations scripts` | **全绿** |
| 后端类型 | `mypy app` | **19 条存量、零新增**（基线 19；改完后一度 21，两条新错来自 `instance_id` 放宽为可空，已用 `_require_instance_id()` 收窄修掉） |
| 后端单测 | `pytest -q -p no:warnings` | **801 passed / 9 failed / 10 skipped**（基线 769；+12 迁移结构 +20 状态机 = +32）。9 条失败全部是无本机 PG 的 `ConnectionRefusedError [WinError 1225]`（`test_archives` 搜索、`test_logs`×4、`test_organization`×2、`test_tasks`、`test_users_roles`），属环境红不是回归 |
| 迁移头 | `alembic heads` | 单头 `0052_maintenance_unlock_attach` |
| 迁移离线渲染 | `alembic upgrade 0051:0052 --sql` / `downgrade 0052:0051 --sql` | 双向 DDL 均正确（松约束 → 加列 → 回填 → 加 CHECK → 归一 locked → 重建 status CHECK） |
| 前端类型 | `vue-tsc --noEmit` | 通过 |
| 前端 lint | `eslint .` | 通过 |
| 前端单测 | `vitest run` | **308 passed / 47 files**（基线 303；+5：maintenanceStatus 1、archiveActions 1、ArchiveEntryContent 3） |
| 前端构建 | `vite build`（JS API） | 通过，`built in 28.94s` |

**新增测试文件**

- `backend/tests/test_phase68_migration_structure.py`（12 条）：记录式假 `op` 校验迁移 0052 的
  DDL 顺序、约束名、索引名、外键 round-trip、`locked` 归一 SQL、downgrade 守卫。
- `backend/tests/test_phase68_maintenance_unlock.py`（20 条）：`locked` 常量与状态集合已除名、
  存量 `locked` 读时归一为 `finalized`、`draft`/`finalized` 可编辑而 `cancelled` 不可、
  已确认保存后回退 `draft` + 新增 revision、撤销取消只对 `cancelled` 生效且限管理员、
  无实例年度上传附件（写 `maintenance_item_id`、不写 `instance_id`）、有实例年度两者都写、
  附件定位锚在年度记录、截止不参与可编辑性判定、到期任务不锁。

**同步更新的旧口径测试**（不是回归，是口径变更）

- `tests/test_phase64_backfill_script.py`：三态集合去 `locked`。
- `tests/test_phase64_maintenance_archive.py`：可编辑矩阵改为 `draft/finalized` 可编辑；
  `can_cancel` 矩阵去掉 `locked`；`_build_attachment_manifest` 不再对无实例提前返回，
  故一处 `_FakeSession` 需多喂一次空结果集。
- `tests/test_phase64_migration_structure.py`：0051 的 `WHEN` 映射与运行时 `_STATUS_ALIASES`
  由「严格相等」改为「子集」（后者因 `locked → finalized` 成为超集）。
- `tests/test_phase65_teacher_permission.py`：`finalized` 负责人**仍可**编辑 / 回退 / 管附件；
  管理员在 `finalized` 上不再有「重新开放」。
- `tests/test_project_assignment_fix.py`：到期任务断言改为「保留建档、不写 `locked`、不落 revision」。
- `scripts/backfill_archive_revisions.py`：`_STATUS_NORMALIZE` 补 `locked → finalized`，
  `_NEW_STATUSES` 去 `locked`（与运行时同规则）。

**踩坑（可复用）**

1. `instance_id` 放宽为可空后，`form_attachment_service` 两处把 `attachment.instance_id`
   直接传给 `_load_for_rights(instance_id: int)` 触发 mypy。收窄方式：新增
   `_require_instance_id(attachment)` 取不到就 `bad_request`，既让类型收窄又不让脏数据
   漏成 `session.get(None)`。
2. 一次性补丁脚本若写成「全部命中才落盘」，中途失败会**一条都不写**，容易误判成改过了。
   改完必须**换进程复核**（`python -c "open(p).read().count(...)"`），且核对字符串要注意
   源码里用的是双引号还是单引号（本次就因用了单引号误判回填脚本没改）。
3. `BusinessError.code` 是 **int**（如 `40001`）不是枚举实例，测试断言必须 `==` 而不是 `is`。

---

## 11. 风险与已知缺口

| 风险 | 处置 |
|---|---|
| 无 git、无本机 PG：迁移写坏不可回滚 | 迁移只做「加列 / 松约束 / 回填 / 加约束」；`downgrade` 必须可跑；先备份 |
| 回填 SQL 误伤项目档案附件 | JOIN 走 `maintenance_item.form_instance_id`，项目实例走 `task_item_id`，天然不命中；真机用计数核对 |
| 存量 `locked` 归一的「有内容」判据 | 判据 = 存在 `archive_revision` **或**存在未软删附件；两者皆无 = 空年度 → `draft` |
| 到期任务改造后体检类测试失败 | `test_project_assignment_fix.py` 的三条断言依赖的调用都保留 |
| **「作废档案 / 恢复正常」列表入口仍未补**（Phase 67 遗留） | 属 Phase 67 缺口，本轮不动，继续登记 |
| 教师端 E2E 仍无（无 `@playwright/test`、无 `frontend/e2e/`） | 继续登记 |
| 管理端「补交 / 重新开放」**前端原本就没有按钮**（只有 `api/maintenance.ts` 的类型声明） | 本轮只收窄 `MaintenanceItemOverride.action` 为 `'extend'`，无 UI 改动；`late_allowed` 列保留但已无业务读写 |
| 存量 `locked` 的展示：前端 `maintenanceStatusLabel` 仍保留 `locked: '已锁定'` 兜底 | 迁移 0052 归一后永不命中；保留是为了归一前个别接口回原始值时不显示裸字符串 |
| `can_uncancel` 未按方案改名 | 沿用 `can_reopen`（前端已有 `status === 'cancelled' ? '撤销取消' : '重新开放'`），改写名要连改前端 + spec + 服务层文案，收益不抵风险 |

---

## 12. 执行顺序（用户方案 §八）

1. 先改文档（本文件）+ 同步 `database.md`（新列/约束）、`api.md`（守卫与语义）、`frontend.md`；
2. `maintenance_item` 状态约束 + 迁移 `0052`（含存量归一）+ 离线渲染校验；
3. `archive_form_attachment` 加列 / 松约束 / 回填；
4. `archive_entry_service` 状态流转与能力字段 + 新的年度附件上传服务；
5. 附件上传 / 删除 / 回退三处改造 + `archive_service` 聚合；
6. `maintenance_chain_service` 删截止拦截 + 三件套收窄 + 到期任务改造；
7. `versions.py` 加维护档案守卫；
8. 前端年度内容 / 附件页 / 状态文案 / 管理端入口；
9. 补测试 + 跑全量门禁；
10. 真机 PG 验收；
11. **最后再部署**（本轮不部署）。
