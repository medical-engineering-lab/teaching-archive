# Phase 78：维护档案归档后可见性 · 教研可改（走审核）· 预览内联

> ⚠️ §2.1 的 PROJECT 侧旧口径已被 Phase 109 推翻（项目项与维护项统一按 `archive_status` 分桶），见 [phase109-project-archive-bucket-and-item-status-sync.md](phase109-project-archive-bucket-and-item-status-sync.md)。

> 落档日期：2026-10-07 ｜ 来源：用户 3 图 + 口头拍板 + 代码核查
> 状态：**已拍板，待实施** ｜ **无数据库迁移**
> **本方案含 1 处「口径变更」**（§2.1 推翻 phase64 旧决策）—— 已在 §2.1 单列，实施时**必须连带改掉旧注释**。

## 0. 一句话

维护档案**提交后从「我维护中的档案」移到「已归档」**（只出现一处）；**归档后教研/学院可点「修改」**，
像未提交时一样进填报页改内容，但**保存即进「修改中」、提交走审核**；**「预览」改真内联**（复用既有票据通道，不落盘）。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 「预览」点下去就是下载 | ✅ **(b) 改真内联预览**（**复用既有 `preview-ticket`**，见 §2.2） |
| 2 | 维护档案提交了，在「已归档」看不见 | ✅ 按 `archive.status` **分流**：`draft` → 我维护中；`archived` → 已归档；**(a) 只出现一处**（**口径反转**，见 §2.1） |
| 3 | 已归档的维护档案，教研/学院能编辑 | ✅ 开放（**先实证** `can_edit` 现状，再改，见 §2.3） |
| 4 | 材料操作列加「修改」，像没提交那样，但走审核 | ✅ 加「修改」（`can_edit`）；归档态下**保存即进「修改中」→ 提交走审核**（复用 amend 两段式，见 §2.4） |

## 2. 逐项规格

### 2.1 维护档案按档案状态分流（只出现一处）

#### 口径变更（这是**推翻旧决策**，不是修 bug）

现状 `archivedRows` 过滤 `isProjectItem(item) && item.status === 'archived'`，且 `TeacherArchiveTabs.vue` 里留着一句注释：
> 「已归档：维护档案改为在『我维护中的档案』按逻辑档案展示，这里只留项目档案。」

**那是 phase64 时代的决策** —— 当时维护档案的 `archive.status` **恒为 `archived`（登记态）**，拿它当「已归档」没有意义。
**phase73 / 75 / 76 之后**，`archive.status` 有了真实含义（`draft` = 未归档 / `archived` = 已归档），
维护档案也有了「提交即归档」的终态 → 「提交后进『已归档』、并从『我维护中』移走」是新语义下的**一致做法**。

→ **确认按 (a) 反转**，**必须同步改掉那句旧注释**（否则下一个人又会当 bug 改回去）。

#### 改

**现状**
- `TeacherArchiveTabs.vue` 的 `pendingRows`：**所有 MAINTENANCE 材料**都进「我维护中的档案」（不看 `archive.status`）
- `archivedRows`：过滤 `isProjectItem(item) && item.status === 'archived'` → **只收项目档案**，维护档案永不出现
→ 所以 MAINT-220 提交后仍停在「我维护中」，已归档里看不到。

**改**
1. **后端** `/maintenance/mine` 的 item 响应补 **`archive_status`**
   （`maintenance_item` 关联 `archive.status`；现 `MaintenanceItemRead` / `_item_read` **确无此字段** → 需新增，
   并在 `list_my_items` 里**批量**取一次 archive 状态，别 N+1）
2. **前端**分流改为：
   - 「我维护中的档案」：`MAINTENANCE && archive_status === 'draft'`
   - 「已归档」：`(PROJECT && status === 'archived') ∪ (MAINTENANCE && archive_status === 'archived')`
   - 「已提交」：项目档案 `submitted` / `reviewing` 不变（维护档案不进已提交）
3. 行内「材料 / 提交记录」入口两处都保留（都进详情抽屉的材料清单）
4. 归档后主操作对教师是「查看内容」（已实现），对教研/学院按 §2.3 给「修改」
5. **改掉 `archivedRows` 上方那句 phase64 旧注释**（改成与新口径一致的说法，并注明「Phase 78 口径变更」）

**验收**：维护档案提交（`archive.status=archived`）后 → **从「我维护中」消失、出现在「已归档」**，且**只出现一处**。

### 2.2 「预览」改真内联（**复用既有 `preview-ticket`**）

**现状**：材料「预览」`ArchiveEntryContent.vue` 的 `onPreview(row)` 走 `downloadArchiveVersion(row.pdf_version_id, …)`
（`GET /archive-versions/{id}/download`，取 blob 后落盘）→ 看起来就是下载。同文件**头注释**还写着「不走预览票据接口」。

**改（复用既有票据通道，不新增响应头参数）**
- **既有通道**（本仓库早已存在，Phase 11 契约）：
  `api/files.ts` 的 `createVersionPreviewTicket(versionId)` → `POST /archive-versions/{version_id}/preview-ticket`
  （后端 `versions.py` → `preview_service.issue_preview_ticket`）→ 返回
  `PreviewTicket { ticket, content_url, file_type, pending, message }`；
  其中 `content_url = /files/{id}/content?ticket=…`（**免 Authorization**，后端 **inline** 输出）。
- **`onPreview(row)`**：
  ```ts
  const ticket = await createVersionPreviewTicket(row.pdf_version_id)
  if (ticket.pending || !ticket.content_url) {
    ElMessage.warning(ticket.message ?? '该版本尚未转换完成，请稍后重试')
    return
  }
  window.open(ticket.content_url)   // 浏览器内新标签直接显示 PDF，不落盘
  ```
- **口径统一**：与 `ArchiveOutcomeTab.onPreviewVersion` / `TaskCenterView.previewOriginalVersion` **完全一致**（同一条票道路径）。
- **「下载」保持** `downloadArchiveVersion`（落盘），不动。
- 图片类沿用既有 `utils/preview` 的 `isImagePreview(ticket.file_type)`（新标签同样可显示）。

**不做**：`GET /archive-versions/{id}/download` **不加** `?disposition=inline`（已有票据通道，无需重复造）。

**同步改注释**：删/改 `ArchiveEntryContent.vue` 头注释里「**不走预览票据接口**」那句 —— 否则注释与实现自相矛盾
（正是我们一路在清的「过期注释 / 同源句」）。

### 2.3 归档后教研/学院可编辑（**先实证**）

**口径已定**（phase73 §5 / phase75 §2.2）：`archive.status='archived'` 时**仅教研管理员 / 学院 / 超管可改，且走审核**。

**第 0 步（实施前必做）**：**先实证**，别猜。
```
教研管理员账号 → GET /archive-entries/{已归档材料的 entry_id}
看 can_edit / readonly_reason 的实际值
```
- `can_edit=false` → **后端判定没落地**（改 `can_edit_maintenance_material`：归档 + 教研/学院/超管 → true）
- `can_edit=true` → **前端没渲染**（`ArchiveEntryContent.vue` 操作列在归档态把「修改」藏了）

> ⚠️ **别只看布尔**：`readonly_reason` 也要一起看（取值有 `archive_status` / `maintenance_archived` / `maintenance_cancelled` …）。
> 归档态若因 **deadline** 或**归档原因**返回 `false`，改法就不是「补一个分支」而是「改判据优先级」——
> 这决定 §2.4 是改前端还是改后端。

#### 实证结论（2026-10-07 **已做**：静态读穿判定链；本机无 PostgreSQL 故未跑真机 curl）

判定链：`_entry_reads` → `can_edit = can_edit_entry(item) and writable and state_editable`，
其中 `state_editable ← can_edit_maintenance_material(principal, item, archive=archive)`（`archive_entry_service.py`）：

| 情形 | 结果 |
|---|---|
| 超管（`is_super`） | `True` |
| 「修改中」（`ARCHIVE_AMEND_DRAFT`）且本人是申请人 | `True` |
| **其余（含教研 `maintenance:configure` / 学院 `maintenance:override`）** | **`(False, 'maintenance_archived')`** |

前端 `ArchiveEntryContent.vue` 操作列「修改」是 `v-if="row.can_edit"` → **按钮根本不会渲染**。

→ 命中 §2.3 的 `false` 分支：**不是「前端把按钮藏了」，是后端判定未落地**。**§2.4 要改后端**
（`can_edit_maintenance_material`：归档 + `can_administer_maintenance` → 可编辑）。
真机复核（部署环境跑一眼即可确认静态结论）：
```
GET /archive-entries/{已归档材料的 entry_id}   （教研账号，带 Authorization）
→ 看 can_edit 与 readonly_reason
```

### 2.4 材料操作列加「修改」+ 归档态走审核

**前端** `ArchiveEntryContent.vue` 操作列加「**修改**」（`row.can_edit` 为真时显示）→ 进填报页改内容
（与未提交时**同一入口、同一页面**，体验一致）。

#### 流程口径（已拍板 **(B)**：直接修改，改完的版本走审核）

既有流程是「先点『申请修改』→ 进『修改中』→ 才可编辑」（`ArchiveDetailDrawer` 的 `amendVisible` 弹窗 + `request_amend`）。
**本次采用 (B)**：

- **省掉「申请」这一步**：归档后有权者（OWNER / 教研 / 学院 / 超管）点「修改」**直接进填报页编辑**；
- **首次保存**才置 `review_kind = ARCHIVE_AMEND_DRAFT`（"修改中"）—— 权限校验落在**保存**上，不落在「申请」上；
- 主操作临时切为「**提交修改**」→ `POST /archives/{archive_id}/amend-submit` → 学院审核 → **通过才生效**。
- 既有的「申请修改」入口（`request_amend`）在归档态**不再是必经步骤**：实施时前端入口收敛为「修改」，
  后端 `request_amend` 端点**保留**（兼容既有数据 / 旧客户端），不做删除。

**后端分流**

| `archive.status` | 保存（`PUT /archive-entries/{entry_id}`） | 提交 |
|---|---|---|
| `draft`（未归档） | 直接改（现状） | `POST /archive-entries/{entry_id}/submit`（现状） |
| `archived`（已归档） | **首次保存即置 `review_kind=ARCHIVE_AMEND_DRAFT`**（"修改中"）—— 复用 `form_service` 已有的 `archived_amend` 分支 | **`POST /archives/{archive_id}/amend-submit`**（既有 amend 第二段）→ 审核 → 通过才生效 |

- **不新建审核机制**：复用 phase37 / 45 的 `ARCHIVE_AMEND_DRAFT → ARCHIVE_AMEND → 学院审核` 两段式。
- 只有 **OWNER / 教研 / 学院 / 超管** 能进「修改中」（其余 403，文案「档案已归档，需先发起修改」）。
- 前端在「修改中」时顶部提示「修改中：提交后需学院审核」，并把主操作临时切为「提交修改」。

**验收**：教研对已归档材料点「修改」→ 能进填报页改 → 保存 → 档案变「修改中」→ 提交 → 进审核 → 通过后归档内容更新（原版本保留）。

## 3. 接口 / 能力位变更

| 项 | 变更 |
|---|---|
| `/maintenance/mine` item | 补 `archive_status`（前端分流依据） |
| 表单实例视图（`FormInstanceRead`） | 补 `archive_status`（填报页据此把「保存并提交」换成「走提交修改」提示） |
| `POST /archives/{archive_id}/amend-submit` | **路由放行维护管理员**（`maintenance:configure` / `maintenance:override`），服务层终判不变（见 §8.2-1） |
| `POST /archive-entries/{entry_id}/submit` | **归档 + 非超管 → 403**（改动必须走审核，见 §8.2-2）；超管沿用免审口径 |
| **预览** | **复用** `POST /archive-versions/{id}/preview-ticket`（**既有**）；`GET /archive-versions/{id}/download` **不变**（**不加** `?disposition=inline`） |
| `can_edit` 能力位 | 归档 + 教研 / 学院 / 超管 → `true`（配合 §2.3 实证结果） |
| `PUT /archive-entries/{entry_id}` | 已归档时置 `ARCHIVE_AMEND_DRAFT`（复用现有分支） |
| 数据库 | **无迁移** |

## 4. 测试清单

- 分流：`archive_status=draft` 的维护材料 → 只在「我维护中」；`archived` → **只在「已归档」**（断言两边数量）
- 预览：`onPreview` **走 `createVersionPreviewTicket`**（断言调用）→ `pending` 时告警、否则 `window.open(content_url)`；
  `onDownload` 仍走 `downloadArchiveVersion`（回归）
- `can_edit`：归档 × (OWNER / 教研 / 学院 / 超管 / 无关人) 矩阵
- 归档后编辑：教研保存 → `review_kind=ARCHIVE_AMEND_DRAFT`；提交 → `ARCHIVE_AMEND`；审核通过 → 内容生效且旧版本保留
- 回归：项目档案「已归档」列表、审核链、phase77 各项、`ArchiveOutcomeTab` 既有预览用例不变

## 5. 门禁

```bash
# 前端（cwd=frontend；直调 node 二进制 —— `npm run …` 被沙箱拦）
node node_modules/vue-tsc/bin/vue-tsc.js --noEmit
node node_modules/eslint/bin/eslint.js .
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build

# 后端（cwd=backend）
./.venv/Scripts/ruff.exe check app tests
./.venv/Scripts/mypy.exe app                 # 16 条已知基线、改动文件零新增
./.venv/Scripts/pytest.exe -q                # 允许 9 条 ConnectionRefused（本机无 PostgreSQL）
```

## 6. 端到端验收

1. 维护档案提交 → **从「我维护中」移到「已归档」**（只出现一处），已归档里能看到它
2. 材料「预览」→ 浏览器内**直接显示 PDF**（不落盘）；「下载」才落盘
3. 教师点已归档维护档案 → **只读**（无「修改」）
4. **教研/学院**点已归档维护档案 → 有「修改」→ 能改内容 → 保存变「修改中」→ 提交 → **进审核**
5. 审核通过 → 归档内容更新（**旧版本仍在历史记录**）；审核退回 → 回到「修改中」可继续改
6. 回归：项目档案的已归档列表 / 审核、phase77 / phase80（表单单选 / 锁定 / 默认截止）不受影响

## 7. 风险 / 待确认

| 项 | 说明 |
|---|---|
| ~~待确认 1~~ | **已拍板**：§2.4「提交修改」用 **`POST /archives/{archive_id}/amend-submit`**（既有 amend 第二段）。与 phase75「整档提前提交 `submit-maintenance`」**语义不同**（amend = 改**已归档**；submit-maintenance = **首次**整档提交），**不混** |
| 待确认 2 | ~~§2.3 的**实证结果**决定改前端还是后端~~ → **已实证**：归档 + 教研 ⇒ `can_edit=false`（`readonly_reason=maintenance_archived`）→ **改后端**（详见 §2.3 实证结论） |
| ~~待确认 4~~ | **已拍板 (B)**：**省掉「申请修改」这一步 —— 直接点「修改」→ 首次保存即置「修改中」→ 提交走审核**（详见 §2.4 流程口径） |
| ~~待确认 3~~ | **已拍板**：§2.2 **复用既有 `preview-ticket`**，不新增 `?disposition=inline` |
| 风险 1 | 「我维护中」少了已归档后，教师可能找不到自己提交过的档案 → **已归档页签必须在教师端可见且带入口**（本期保留"材料 / 提交记录"入口即可） |
| 风险 2 | 归档后编辑走 amend 时，**`maintenance_item.status` 与 `archive.review_kind` 双状态**要保持一致（改完必落一条 submit revision，避免"内容改了但没版本"） |
| 风险 3 | §2.1 是**口径反转**：`archivedRows` 的旧注释**必须改**，否则后人会把新行为当 bug 改回去 |

## 8. 实施记录（2026-10-07 已完成，**未部署**）

### 8.1 落地清单

| 项 | 落地 |
|---|---|
| §2.1 分流 | **后端**：`MaintenanceItemRead` 增 `archive_status`；新增 `_archive_statuses()`（**一次批量查询**，无 N+1）；`_item_read(...archive_statuses=)`；`list_my_items` / `get_item` 都传。**前端**：`api/maintenance.ts` 的 `MaintenanceItem` 增同名字段；`TeacherArchiveTabs` 新增纯函数 `isArchivedRow()`（项目档案看材料 `status`，**维护档案看 `archive_status`**）、`pendingRows` 排除 `archive_status === 'archived'`、`archivedRows` 收两类、归档时间回落 `submitted_at`；**旧注释换成 Phase 78 口径变更说明** |
| §2.2 预览 | `ArchiveEntryContent.onPreview` 改走 `createVersionPreviewTicket(row.pdf_version_id)` → `window.open(ticket.content_url)`；`pending` 时告警。**头注释 3 处同步**（含删掉「不走预览票据接口」）。**不做** `?disposition=inline` |
| §2.3 编辑权 | `can_edit_maintenance_material` 归档分支新增 `can_administer_maintenance(principal, archive, item)` → `(True, None)`；docstring 同步为 a/b/c/d 四条 |
| §2.4 首次保存进「修改中」 | `save_archive_entry`：`archive.status == archived` 且 `review_kind` 为空 → 置 `ARCHIVE_AMEND_DRAFT` + `review_submitter_id = 本人`；已有「修改中」**不覆盖申请人** |
| §2.4 提交审核 | **前端**：`archiveActions.maintenancePrimary` 在 `review_kind === 'ARCHIVE_AMEND_DRAFT'` 时直接返回 `submit_amend`（「提交修改」）——复用既有 `onSubmitAmend → POST /archives/{id}/amend-submit` |
| §2.4 审核放行与生效 | `_reject_maintenance_review` 增加放行：`review_kind ∈ {ARCHIVE_AMEND_DRAFT, ARCHIVE_AMEND}`（否则 `review_archive` / `_review_amend` 在 `status=submitted` 时 400 挡死）；`_review_amend` 新增**维护档案分支**：审核通过调 `archive_entry_service.finalize_pending_entries_for_amend()`，对「最新版本不是 `submit`」的材料补一条 `submit` 版本 + 归档 PDF（**原版本保留**） |
| §8.2-4 能力位对齐 | `_entry_reads` 引入 `archived_submit_blocked` / `archived_side_write_blocked`，关掉归档态（非超管 / 非「修改中」申请人）的 `can_submit` / `can_finalize` / `can_restore` / `can_manage_attachments` —— 归档后**只留 `can_edit` 一条路** |
| 过期文案清理 | `save_archive_entry` / `update_maintenance_material_info` / `form_service._ensure_archive_instance_editable` 的「教研/学院管理员请先发起修改申请」→ 按身份分流的准确文案；`submit_archive_entry` 的归档闸**移到编辑权判定之后**（本人不再被误导向「点『提交修改』」） |

### 8.2 三处方案未覆盖、实施中补齐的设计决定（**请过一眼**）

1. **`amend-submit` 路由需要放行维护管理员**：原 `_amend_checker = require_permissions("archive:amend")`
   只授予**教研室管理员**（学院没有 `archive:amend` —— 学院的角色是**审核**）。但 §2.4 要求
   「教研/学院都能编辑并提交」，于是新增 `_amend_submit_checker`（`archive:amend` **或**
   `maintenance:configure` **或** `maintenance:override`）**只给 amend-submit 用**；
   终判仍在服务层（`review_kind == ARCHIVE_AMEND_DRAFT` + 申请人本人），不会越权。
   `request-amend` 端点**保持原样**。
2. **归档后的「材料级提交」必须被挡回**：`submit_archive_entry` 在归档态下会**直接生成 submit 版本**
   （等于绕开审核）。故在 `by != 'auto'` 分支加闸：归档 + **非超管** → 403
   「档案已归档，修改需提交学院审核：请在档案详情点『提交修改』」（超管沿用 Phase 52「自由修改、免审」口径）。
   配套：`FormInstanceRead` 新增 `archive_status`，填报页据此把「保存并提交」换成
   **「保存后请回到档案详情点『提交修改』」**提示（只留「保存」）。
   实施细节：闸放在**编辑权判定之后**、403 文案按身份分流 —— 管理员（可编辑）提示
   「请在档案详情点『提交修改』」，**负责人本人**（归档后只读）提示「如需变更请联系教研/学院管理员」，
   避免给本人提示一个他根本没有的按钮（同批清掉 `save_archive_entry` /
   `update_maintenance_material_info` / `form_service._ensure_archive_instance_editable`
   里「教研/学院管理员请先发起修改申请」这句**过期文案** —— (B) 之后已无「申请」这一步）。
3. **「通过才生效」的落地点**：维护档案的归档产物是**每份材料的 `submit` 版本 + PDF**，
   不是档案级 `archive_version` —— 所以 `_review_amend` 里 `pending_no` /
   `edit_pdf_dirty` 那套（手工上传 / 项目档案）对维护档案**不适用**，改为走
   `finalize_pending_entries_for_amend()`。
4. **能力位必须与后端行为一致（本轮补齐的第 4 处）**：§2.3 让归档 + 管理员
   `state_editable=True`，而 `_entry_reads` 里 `can_submit` / `can_finalize` / `can_restore` /
   `can_manage_attachments` 都由 `state_editable` 派生 → 会被**顺带打开**：其中「提交」已由
   §8.2-2 明确 403（否则出现「按钮能点但 403」），「回退 / 附件管理」则会**改内容且绕过审核**。
   故在 `_entry_reads` 引入两个判据，**归档态只开放 `can_edit` 这一条路**
   （改内容 → 首次保存进「修改中」→ `amend-submit` 审核）：
   - `archived_submit_blocked = archived and not is_super` → 关 `can_submit` / `can_finalize`；
   - `archived_side_write_blocked = archived and not (is_super or 「修改中」申请人)` →
     关 `can_restore` / `can_manage_attachments`（**超管与「修改中」申请人沿用 Phase 73 既有能力，不回归**）。

### 8.3 门禁

- 后端：`ruff` OK ｜ `mypy` 保持既有基线 **16 条**（`archive_entry_service.py` / `form_service.py` **零新增**）｜
  `pytest`：**1040 passed / 10 skipped / 9 failed** —— 9 条 FAILED **全部**是本机无 PostgreSQL 的
  `ConnectionRefusedError`（既有 sanctioned 基线）。
  新增 `tests/test_phase78_archived_amend.py` **27 例**（`archive_status` 装配 3 / 前端预览源码 1 /
  编辑权矩阵 6 / **能力位对齐 4** / 审核放行 1 / 首次保存进修改中 3 / 材料级提交挡回 2 /
  审核通过补版本 2 + 回归 3 + 路由放行 2）。
  并同步改写 `tests/test_phase72_save_submit_split.py` 里 **3 条按旧口径断言**的用例
  （归档管理员「必须先申请修改」→ 可直接改；「修改中」申请人材料级「提交放行」→ 403）。
- 前端：`vue-tsc` / `eslint` 干净 ｜ `vitest` **366 passed / 51 files**（含新增 `src/phase78ArchivedAmend.spec.ts` 9 例）｜ `vite build` 成功。

### 8.4 已知前提 / 待部署验证

1. **审核人必须配到位**：`review_archive` 要求审核人落在 `review_grant` 解析出的集合里
   （`ArchiveTargetType`）。维护档案此前从不走审核，若某学院**没配**档案审核人，
   提交修改后无人可审 → 建议部署后按 §6 验收 4 跑一遍真机确认。
2. **存量数据**：`archive_status` 是新下发字段，前端对 `undefined` 按「非已归档」处理
   （留在「我维护中」），不会让存量行凭空消失。
3. **`MyMaintenancePanel` 的「在线填报」入口**仍是后续统一项（与 phase77 §2.2 同一笔账）。
4. **归档态「编辑类写入」旁路（Phase 73 遗留）—— ✅ 已由 [Phase 81](phase81-archived-write-endpoint-guard.md) 收口**。
   当时列了 5 处，实际按「编辑类 / 删除类」分类后**只需收 4 处**：
   - **已加闸（Phase 81）**：`restore_entry_revision`（回退）/ `upload_entry_attachment` /
     `delete_archive_attachment` / `update_maintenance_material_info`（改名，另新增 `can_rename` 能力位）——
     归档态下**非超管、非「修改中」申请人**一律 403（文案按编辑权分流）。
   - **不收（1 处）**：`delete_entry_revision` 由 `can_delete_maintenance_material` 把关
     （前端 `can_delete`），**不经过** `can_edit_maintenance_material`、**未被 §2.3 波及**，
     属 Phase 73 §5.4「删除类」，与**同样更破坏性的「删材料」**同类。
     ⚠️ **本文档原文写它「只校验 `can_write_entry`」属笔误**，特此更正。
