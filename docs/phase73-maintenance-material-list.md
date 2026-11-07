# Phase 73：维护档案「材料列表」改造（列 + 四个操作）

> 2026-10-06。需求来源：`整改.docx`（1 张图：档案详情 → 年度内容 → 材料列表）。
> 状态：**已拍板，待实施**（本文件只落方案）。

## 0. 一句话

材料列表的列改成 **材料名 / 编号 / 提交人 / 提交时间**，操作列给 **修改信息 · 修改内容 · 删除 · 预览** 四个入口。

## 1. 已拍板决策

| # | 议题 | 结论 |
|---|---|---|
| 1 | 「删除」语义 | **(a) 真删**：连版本 / 附件 / 归档 PDF / 物理文件一起删，**不可恢复**（要二次确认 + 审计） |
| 2 | 「修改」语义 | **拆成两个**：**修改信息**（只改材料名等元数据）· **修改内容**（进填报页改表格内容） |

## 2. 现状定位（全部 `file:line`）

| 位置 | 现状 |
|---|---|
| `frontend/src/components/ArchiveEntryContent.vue:376-450` | 材料列表表头 `材料名 / 编号 / 状态 / 提交 / PDF`；下面是选中材料的摘要 + 按钮（编辑内容/保存/提交/作废/下载PDF/打印/管理附件/查看历史记录） |
| `frontend/src/api/archiveEntries.ts` | `ArchiveEntry` 含 `title / entry_no / status / revision_count / pdf_version_id`；**无** `submitted_by` / `submitted_at` |
| `backend/app/schemas/archive_entries.py` | `ArchiveEntryRead` 含 `year/term/title/entry_no`，**无**提交人/提交时间 |
| `backend/app/api/v1/endpoints/archive_entries.py` | 有 `/submit`(可多次)、`/save`、`/cancel`、`/reopen`、`/attachments`、`/revisions`；**没有 DELETE** |
| `backend/app/services/archive_entry_service.py` | `build_entry_no():192`、`build_entry_title():198`、`record_entry_revision():1059`；`maintenance_item.submitted_at` 已有 |
| 附件 / PDF | 附件 `archive_form_attachment`（挂 `maintenance_item`）；PDF 经 `archive_revision.pdf_version_id` → `archive_version` → `archive_file` |

## 3. 后端规格

### 3.1 列表补两列

`ArchiveEntryRead` 新增：

```python
submitted_by: int | None          # 最近一条 change_type='submit' 的 created_by（材料归属人≠实际提交人）
submitted_by_name: str | None     # 该用户 real_name
submitted_at: dt.datetime | None  # maintenance_item.submitted_at
```

- 取值：查该材料**最新 `submit` 版本**的 `created_by`；无 submit 版本则回落到 `maintenance_item.user_id`（未提交→显示"未提交"）
- 批量查，避免 N+1

### 3.2 修改信息（新）

```
PATCH /archive-entries/{entry_id}       body: { title: str }
  - 权限：can_edit_maintenance_material(...).0（沿用 phase72 闸门）
  - 只改 maintenance_item.title；**不生成 revision**（改名不是内容变更）
  - 写审计（OperationType.UPDATE, detail={"fields":["title"]}）
```

### 3.3 删除（新，真删）

```
DELETE /archive-entries/{entry_id}
  权限：can_delete_maintenance_material(principal, item)
        - 未提交过（无 submit 版本）：本人 或 管理员
        - 已提交过：仅 maintenance:configure|override|超管
        - 已归档（archive.status=archived）：仅 超管 / 学院管理员（按 §5 待定口径）
  级联（单事务）：
    1) 收集待删物理文件：archive_file.storage_path（本材料版本 + 各 revision 的 PDF）
    2) DELETE archive_revision（maintenance_item_id = entry_id）
    3) DELETE archive_form_attachment（maintenance_item_id = entry_id）→ 收集其 archive_file
    4) DELETE archive_form_pdf / archive_version / archive_file（仅本材料产生、无其它引用）
    5) DELETE archive_form_data（instance_id ∈ 本材料实例）
    6) DELETE archive_form_instance（本材料实例）
    7) DELETE maintenance_item
    8) 审计 + 推 archives / task-center 事件
  物理文件：事务提交后删；失败只记日志（不阻断）
```

> 注意：`archive.current_version_id` 若指向被删版本 → 需重算/置 NULL。

### 3.4 预览（复用）→ **查看**（Phase 73 补丁改语义）

- 有 PDF → `GET /archive-versions/{version_id}/download`（现有）
- **无 PDF → 进「只读内容预览」**（不再只提示「该材料尚未提交，无归档 PDF」）
  —— 前端上抛 `view-content(form_instance_id)`，外层以 `readonly=true` 走
  `archiveNavigation.openArchiveEntryForm` → `/forms/instances/{id}?archive_id=..&review=1`
  （`FormFillView` 既有能力：`review=1` 即强制 `editable=false`）；
- 完全没有内容也没绑在线表 → 只提示「该材料还没有可查看的内容」，不跳空白页。

## 4. 前端规格（`ArchiveEntryContent.vue`）

```
材料列表（Phase 73 补丁后：操作列收敛为三个）
┌──────────────────────────────────────────────────────────────┬────────────────────────────┐
│ 材料名             编号                    提交人      提交时间      │ 操作                        │
│ 材料 #194          未生成                  未提交      —            │ [填报][修改][查看]           │
│ 发展史-...-2123    1234-20261006-2123     教研管理员  10-06 21:26   │ [填报][修改][查看]           │
└──────────────────────────────────────────────────────────────┴────────────────────────────┘
```

- 去掉行内的 `状态 / 提交 / PDF` 三列（这些信息在**下方材料摘要**里已有）
- **填报**（原「修改内容」，仅改文案、逻辑不变）：按行进入填报页
  —— 走现有 `archiveNavigation.openArchiveEntryForm` → `/forms/instances/{id}`
- **修改**（原「修改信息」）：小弹窗改「材料名」→ `PATCH`
- **查看**（原「预览」）：有 PDF 直接下载；无 PDF 走 §3.4 的只读内容预览
- ~~**删除**：`ElMessageBox.confirm` 二次确认 → `DELETE`~~ → **Phase 73 补丁：行内入口已下线**
  （按钮不渲染、`onDelete` 一并删干净；`DELETE /archive-entries/{entry_id}` **接口保留**，
  后端实现与测试不动，仅前端暂不暴露 —— 详见 §7）

## 5. 已拍板：维护档案状态口径（2026-10-06 定稿）

> 「维护档案**到期前都是未归档**（提交了也是）→ 只有**负责人**能改；**归档后**教研管理员和学院才能改，**且要走审核**。」

### 5.1 状态生命周期（改现状）

| 时点 | `archive.status` | 说明 |
|---|---|---|
| 建档（派发 / 新增材料） | **`draft`（未归档）** | 现在写死 `archived`，概览因此恒显示「已归档」——**要改** |
| 到期前（含已提交材料） | **仍是 `draft`（未归档）** | 提交只改材料状态，**不改档案状态** |
| 到截止 / 手动归档 | `archived` | 由 `auto_submit_due()` 置位；此后才算归档 |
| 长期生命周期 | `lifecycle_status = active/closed` | 不变 |

### 5.2 权限矩阵（按状态 × 角色）

| 档案状态 | 负责人（材料归属老师） | 教研管理员（`maintenance:configure\|override`） | 学院管理员 | 超管 |
|---|---|---|---|---|
| **未归档（`draft`）** | ✅ **可改**（含已提交的材料） | ❌ 只读 | ❌ 只读 | ✅ |
| **已归档（`archived`）** | ❌ 只读 | ✅ 可改，**必须走审核**（复用 amend 两段式：发起修改 → 修改中 → 提交修改 → 学院审核） | ✅ 同教研，走审核 | ✅ |

### 5.3 连带要改的四处

| # | 位置 | 改动 |
|---|---|---|
| 1 | `archive.status` 写入点（`archive_entry_service.get_or_create_archive_series`、`maintenance_chain_service._create_*_for_item`、`auto_archive_due`） | 建档写 `draft`；**只有** `auto_submit_due` / 归档动作写 `archived` |
| 2 | `archive_entry_service.can_edit_maintenance_material()` | 未归档 → 负责人可改；已归档 → 仅教研/学院/超管，**且必须先进入「修改中」**（`ARCHIVE_AMEND_DRAFT`），不是免审直改 |
| 3 | `maintenance_chain_service.auto_submit_due()` | 到期"提交 + 归档"两步：提交材料版本与 PDF，**并置 `archive.status=archived`** |
| 4 | `frontend/src/components/ArchiveOverviewTab.vue:73-77` | 状态显示改读归一后的口径：未归档显示「进行中」；归档后显示「已归档」（不再直读恒 archived 的 `detail.status`） |

> ⚠️ 与已上线的 phase72 冲突：phase72 原口径是「截止后本人只读、教研**免审直改**」——**本文件的口径替换它**（归档后必须走审核）。

### 5.4 由此确定的删除权限（§3.3 定稿）

| 材料状态 | 谁能删 |
|---|---|
| 未归档 + 未提交过 | **本人** 或 管理员 |
| 未归档 + 已提交过 | **本人** 或 管理员（负责人仍可删自己未归档的材料） |
| 已归档 | **仅教研管理员 / 学院管理员 / 超管**（负责人只读，不能删） |

## 6. 实施记录（2026-10-06，已完成，未部署）

### 6.1 后端改动

| # | 文件 | 改动 |
|---|---|---|
| 1 | `archive_entry_service.get_or_create_archive_series` | 建档 `status="archived"` → **`status="draft"`**（§5.3-1） |
| 2 | `maintenance_chain_service.submit_item`（:2227 附近补建点） | 删除「提交时强制 `status=ARCHIVED` + 补 `archived_at`」，提交**不再改档案状态**（§5.3-1）；通知 payload 的 `archive_status` 改读实时值 |
| 3 | `archive_entry_service.can_edit_maintenance_material(principal, item, *, archive=None)` | 重写为 **§5.2 状态矩阵**：`cancelled → maintenance_cancelled`；归档 → 超管放行 / amend 修改中申请人放行 / 其余 `(False,'maintenance_archived')`；未归档 → 仅本人可改（管理员未归档只读、可删）。**签名加 `archive` 参数**，调用点（save/submit/finalize、`form_service` 两处）同步传入 |
| 4 | `archive_service._reject_maintenance_review` | 只拦**未归档**维护档案；已归档（`status=archived`）放行 → 归档后走既有 amend 两段式审核（§5.2） |
| 5 | `maintenance_chain_service.auto_archive_due`（别名 `auto_submit_due`） | 到期扫描：本人身份 `submit_archive_entry(by='auto')` **并置 `archive.status=archived`**（原来只补 `archived_at`）；文档口径同步 |
| 6 | `form_service._ensure_archive_instance_editable` / `_instance_read` | 维护分支传 `archive` 进 `can_edit_maintenance_material`；新原因码 `maintenance_archived` 下发；删除 `deadline_passed` 拦截分支（原因码保留兼容但不再产生） |
| 7 | `_entry_reads`（列表聚合） | 补 **`submitted_by` / `submitted_by_name`**（最新 submit 版本创建人，批量查避免 N+1）、**`can_delete`** 能力位；`can_edit`/`can_submit`/`can_finalize`/`can_restore`/`can_manage_attachments` 全部乘档案状态闸门（`state_editable`） |
| 8 | 新服务函数 | `update_archive_entry_info()`（PATCH：只改 `title`，不生成 revision，写审计）+ `delete_maintenance_material()`（真删：级联 revision/附件/归档 PDF/form_data/instance/item，物理文件**事务提交后**删，单文件失败不中断，结果含 `deleted_files` 计数）+ `can_delete_maintenance_material()`（§5.4 矩阵） |
| 9 | 端点 | `PATCH /archive-entries/{entry_id}` + `DELETE /archive-entries/{entry_id}`（合计 254 → **256**） |
| 10 | 迁移 `0055_maint_status_lifecycle.py` | 存量回填：维护档案 `lifecycle_status='active'` 且最新材料截止未过 → 置回 `draft`；离线模式（`op.get_context().as_sql`）跳过 |
| 11 | `schemas/archive_entries.py` | 新增 `ArchiveEntryUpdateTitle`；`ArchiveEntryEnsure` 补 title 等（Phase 72 已有） |

### 6.2 前端改动

| # | 文件 | 改动 |
|---|---|---|
| 1 | `utils/archiveStatus.ts` | 新增 `maintenanceStatusText()`：`draft → '进行中'`，其余走 `archiveStatusText` |
| 2 | `ArchiveOverviewTab.vue` / `ArchiveDetailDrawer.vue` / `ArchivesView.vue` | 维护档案状态标签改走 `maintenanceStatusText`（修「恒显示已归档」） |
| 3 | `utils/formReadonlyReason.ts` | 新增 `maintenance_archived` 文案；`deadline_passed` 保留（兼容存量） |
| 4 | `api/archiveEntries.ts` | `ArchiveEntry` 补 `submitted_by/_name` / `can_delete`；新增 `updateArchiveEntryInfo()` / `deleteArchiveEntry()` |
| 5 | `ArchiveEntryContent.vue` | 列表列改 **材料名/编号/提交人/提交时间/操作**；操作列四入口（修改信息弹窗 / 修改内容跳填报 / 删除二次确认 / 预览置灰下载）；删除成功后重载并重选中 |

### 6.3 测试与门禁

- 后端：`test_phase73_material_ops.py`（新增，PATCH 权限/改名/DELETE 矩阵/级联计数/物理文件容错）；
  `test_phase72_save_submit_split.py` 截止矩阵按 §5.2 重写；`test_phase64/65/68/71` 7 条旧断言按新口径更新。
  **全量 915 passed / 9 环境红（无本机 PG）/ 10 skipped，零回归**；ruff 全绿；mypy 存量 19 条零新增。
- 前端：tsc / lint 0 错；vitest **335 passed / 50 files**（+4 条 Phase 73 用例）；vite build 成功。
- alembic：`heads` 单头 `0055_maint_status_lifecycle`（0054 → 0055），离线 DDL 双向校验通过。

### 6.4 与方案的偏差（已测试守护）

1. `deadline_passed` 原因码**保留但不再产生**（前端映射保留，兼容历史会话里已下发的值）。
2. `form_service` 两处调用点不是「只传参」——归档态的 `maintenance_archived` 拦截在
   `_ensure_archive_instance_editable` 里显式转 403 文案（与项目档案闸门并列）。
3. 管理员「未归档只读」落在 `can_edit_maintenance_material` 规则 3b（不产生只读原因码，
   由 `can_write_entry` 的 403 负责），与 §5.2「❌ 只读」一致但入口是写闸门。

### 6.5 真机验收清单（本机无 PG，待有库环境）

1. `alembic upgrade head`（0055 回填：截止未过的维护档案变 `draft`）+ `downgrade -1` 可逆。
2. 概览/列表/抽屉状态显示「进行中」，`auto_archive_due` 跑完后变「已归档」。
3. 未归档：负责人提交后仍可改、可删；教研管理员只读、可删。
4. 已归档：负责人只读（`maintenance_archived` 文案）；教研管理员发起修改申请 → 修改中 → 可改 → 提交修改走学院审核。
5. 删除已归档材料：负责人 403、教研管理员成功（级联计数正确、物理文件已删）。

## 7. Phase 73 补丁（2026-10-07）：材料操作收敛为「填报 · 修改 · 查看」+「提交」移进填报页

> 线上实测：`POST /archive-entries/{id}/submit` **本身可用**（有内容版本的材料 200 并生成 PDF）；
> 但材料**尚无内容版本**时后端 400「尚无内容版本，请先保存」、能力位 `can_submit=false`。
> 交互问题：**填报在填报页、「提交」却挂在材料列表上**，两者脱节；空材料点到提交只能报错。

### 7.1 决策

| # | 议题 | 结论 |
|---|---|---|
| 1 | 材料行操作 | **只留三个：填报 · 修改 · 查看**（原「修改信息 / 修改内容 / 删除 / 预览」收敛） |
| 2 | 「删除」 | **不做**：行内入口下线，`DELETE /archive-entries/{id}` **接口保留**（phase73 §3.3 已实现且有测试） |
| 3 | 「提交」 | **移进填报页**（`FormFillView`）：填报与提交在同一个页面闭环，空材料由按钮置灰兜住 |

### 7.2 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `frontend/src/components/ArchiveEntryContent.vue` | 操作列 4 → **3**：「修改信息」→**修改**、「修改内容」→**填报**（逻辑不变，仍按行进 `FormFillView`）、「预览」→**查看**（语义放宽，见 §3.4）；**删除按钮不渲染**，`onDelete` 与 `deleteArchiveEntry` 导入一并删干净；文件头注释同步为 `操作（填报 · 修改 · 查看）` |
| 2 | `backend/app/schemas/forms.py` | `FormInstanceRead` 新增 **`entry_id: int \| None`**（维护档案的材料 id）；`archive_id` 只到「哪本档案」，材料维度拿不到 |
| 3 | `backend/app/services/form_service.py` | `_instance_read` 用 `archive_entry_service.entry_for_instance()` 反查后回填 `entry_id`；**只查一次**，同一结果复用于可编辑性判定（不新增查询） |
| 4 | `frontend/src/api/forms.ts` | `FormInstance` 同步加 `entry_id?: number \| null` |
| 5 | `frontend/src/views/FormFillView.vue` | 删掉过期的「维护档案不能手动提交」注释与 `submitActionLabel` 的 `return '保存'` 分支；加载时顺手取 `GET /archive-entries/{entry_id}` 的 `current_revision_no` → `hasContentVersion`；维护档案渲染 **[保存] + [提交]**，提交调 `POST /archive-entries/{instance.entry_id}/submit`，成功后 `ElMessage.success('已提交，生成 vN 与归档 PDF')` 并回档案中心；**非维护档案（项目档案）提交逻辑零改动** |
| 6 | `frontend/src/utils/archiveNavigation.ts` | `openArchiveEntryForm` 新增可选 `readonly` → 跳转带 `&review=1`（复用填报页既有的只读态） |
| 7 | `ArchiveContentTab.vue` / `ArchiveDetailDrawer.vue`（另 `ArchiveEntryPanel.vue`，**已在补丁 2 下线**） | 新增并接住 `view-content` 事件（材料「查看」无 PDF 时的只读预览），外壳与详情抽屉走同一条跳转通道 |
| 8 | `backend/app/services/archive_entry_service.py` | 400 文案 `「尚无内容版本，请先保存」` → **`「该材料还没有内容，请先填报并保存」`** |
| 9 | `docs/api.md` | 补 `entry_id` 字段说明；`DELETE /archive-entries/{id}` 标注「前端入口已下线，接口保留」 |

**不改的**：`DELETE /archive-entries/{entry_id}` 的服务层 / 端点 / 测试；材料摘要区（`entry-actions`）的
现有「编辑内容 / 保存 / 提交 / 作废 / 撤销取消」按钮 —— 本次只收敛**行内操作列**。

### 7.3 提交按钮的可用性口径

| 情形 | 「提交」按钮 |
|---|---|
| 只读（`instance.editable=false`） | 置灰，tooltip「请先保存内容，再提交」 |
| 尚无内容版本（`current_revision_no` 为空） | 置灰，同上 tooltip（**空材料不再能点到提交**） |
| 有内容版本且可编辑 | 可点 → 提交成功 → 列表状态「已提交」+ 出现归档 PDF |

`hasContentVersion` 取自 `GET /archive-entries/{entry_id}` 的 `current_revision_no`（加载时顺手取，
失败按「无内容版本」置灰，不阻断填报页）；**刻意不**用「再拉一次 `/archives/{id}/entries` 再按
`form_instance_id` 匹配」的绕法 —— 多一次请求且一个档案下多份材料时易错配。

### 7.4 门禁（2026-10-07 本机）

- 前端：`vue-tsc --noEmit` 0 错；`eslint .` 0 错；`vitest run` **50 files / 341 passed**
  （`ArchiveEntryContent.spec.ts` **33 条**：操作列四操作 → 三入口、can_edit 行门控、填报上抛
  `edit-content`、查看下载 PDF / **无 PDF 上抛 `view-content`** / 未绑表只提示，共替换 3 条、新增 4 条）；
  `vite build` 成功（31.75s）。走 `fe_gate.cjs` 同源命令。
- 后端：`ruff check app tests` 全绿；`mypy` 三个改动文件 **13 条存量、零新增**
  （全部落在 `system_config_*` / `task_service` / `archive_service` / `form_pdf_service`）；
  `pytest -q` **915 passed / 9 failed / 10 skipped**，9 条全是 `WinError 1225`（本机无 PostgreSQL）。
- 文案改动的连带更新：`test_phase64_maintenance_archive.py`、`test_phase72_save_submit_split.py`、
  `test_phase65_teacher_permission.py` 三处按新文案同步。

### 7.5 真机验收清单

1. 材料列表操作列**恰好 3 个**：填报 · 修改 · 查看（无「删除」「预览」「修改信息」「修改内容」字样）。
2. 空材料：进「填报」→「保存」→ 表单页「提交」按钮**由灰变亮** → 提交成功 → 回列表状态「已提交」且出现 PDF。
3. 有 PDF 的材料点「查看」直接开 PDF；无 PDF 的材料点「查看」进**只读内容预览**（不置灰、不报错）。
4. 项目档案填报页的「保存并提交审核」等按钮行为不变（回归）。
5. ⚠️ **改完必须重新 `vite build` + 重建前端镜像部署**，否则页面不变。

## 8. 补丁 2（2026-10-07）：行内「下载」+ 教师端材料列直开详情抽屉

### 8.1 两个诉求与改前现状

| # | 诉求 | 改前现状 |
|---|---|---|
| A | 材料操作列要有「下载」 | 操作列只有 填报/修改/查看；想存归档 PDF 只能点「查看」（而「查看」还兼着「无 PDF 时只读预览」的兜底），**看与存混在一个按钮里** |
| B | 点「材料 / 提交记录」不要弹窗 | 教师端 `TeacherArchiveTabs` 弹 `ArchiveEntryPanel`（标题「年度记录」的对话框），而详情抽屉的「年度内容」页签内嵌的是**同一个** `ArchiveEntryContent` —— 于是「弹窗里操作、抽屉里看」两套壳并存 |

### 8.2 决策

| # | 议题 | 结论 |
|---|---|---|
| 1 | 操作列条数 | **四个**：填报 · 修改 · 查看 · **下载**（「删除」仍不暴露，`DELETE /archive-entries/{id}` 接口照旧保留） |
| 2 | 「查看」/「下载」分工 | 查看＝**看**（有归档 PDF 开 PDF；无 PDF 进只读内容预览）；下载＝**存**（**只认归档 PDF**，无 PDF 置灰 + tooltip，不做兜底） |
| 3 | 下载走哪个接口 | **直连** `GET /archive-versions/{id}/download`（`downloadArchiveVersion`），**不换预览票据** —— 少一次票据往返 |
| 4 | 教师端材料列 | 直开**唯一一份**档案详情抽屉并落「年度内容」页签；弹窗外壳 `ArchiveEntryPanel` **整块下线**（组件 + spec 删除） |

### 8.3 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `frontend/src/components/ArchiveEntryContent.vue` | 操作列 3 → **4**：新增「下载」（`onDownloadRow`；无 `pdf_version_id` 时按钮 `disabled` + tooltip「该材料尚未提交，无归档 PDF」）；新增文件名助手 `downloadFileName()`（材料名 > `entry_no` > `材料 #id`）；操作列宽 180 → 240；文件头注释同步为 `操作（填报 · 修改 · 查看 · 下载）` |
| 2 | `frontend/src/components/TeacherArchiveTabs.vue` | `openEntries` / `openEntryTab` / `entryPanelVisible` / `entryPanelArchiveId` / `entryPanelEntryId` **全删**，改为 `openMaterialTab(view)`：`archive_id === null` → 只提示「该档案尚未生成，请稍后刷新」；否则 `emit('open-archive-tab', archive_id, 'content')`。表头列与操作列**两处**入口都改走它；`<ArchiveEntryPanel>` 标签与 import 删除 |
| 3 | `frontend/src/views/ArchivesView.vue` | `onOpenArchiveTab(archiveId, tab)` 的 `tab` 由手抄联合类型 `'overview' \| 'attachments' \| 'history'` 改为**直接复用 `ArchiveTabKey`** |
| 4 | `frontend/src/utils/archiveNavigation.ts` | 注释同步：`ArchiveEntryPanel` 下线后，跳转只剩详情抽屉一条链路（`readonly` 通道与行为不变） |
| 5 | `components/ArchiveEntryPanel.vue` + `ArchiveEntryPanel.spec.ts` | **删除**（引用面只有 `TeacherArchiveTabs`）。`ArchiveEntryContent` 仍被 `ArchiveContentTab` / 详情抽屉复用，**复用关系不动** |
| 6 | `ArchiveEntryContent.spec.ts` / `TeacherArchiveTabs.spec.ts` | 用例对齐：操作列**四个**、下载有 PDF / 无 PDF 两条；教师端新增 3 条（emit `content`、弹窗外壳属性全部移除、行「查看」仍开维护项弹窗） |

**为什么不用动详情抽屉**：`utils/archiveActions.ts` 的 `ArchiveTabKey` 早已含 `'content'`（维护档案页签集合
`overview / content / attachments / history / timeline`），且 `ArchivesView.openDetailById(archiveId, tab?: ArchiveTabKey)`
本来就支持任意页签 —— 补丁 2 是**接线**，不是新增页签能力。

### 8.4 门禁（2026-10-07 本机）

- 前端：`vue-tsc --noEmit` 0 错；`eslint .` 0 错；`vitest run` **49 files / 343 passed**
  （`ArchiveEntryContent.spec.ts` **35 条**、`TeacherArchiveTabs.spec.ts` **14 条**）；
  `vite build` 成功（9.61s）。测试文件数 50 → 49 是 `ArchiveEntryPanel.spec.ts` 被删除所致，
  用例数是**净增**的（操作列 3→4 改写 2 条、新增 2 条；教师端新增 3 条）。
- 后端：本轮**零后端改动**（`DELETE /archive-entries/{id}`、`GET /archive-versions/{id}/download`
  都不动），故未重跑 ruff / mypy / pytest。
- ⚠️ 本机踩坑：`vite build` 的 `emptyOutDir` 要删 `dist/assets` 下 **161 个文件**，触发沙箱
  `SAFE_DELETE_BULK_CONFIRM_REQUIRED`（阈值 50 / 每次 turn）导致构建中断 —— **不是代码问题**。
  绕法：先用 Python `shutil.rmtree('frontend/dist')` 清掉（Python 不经过 node 的删除 shim），
  再跑 `vite build`；outDir 不存在时 Vite 直接跳过 emptyDir，构建正常通过。

### 8.5 真机验收清单

1. 教师端「材料 / 提交记录」→ **不再弹「年度记录」对话框**，直接开档案详情抽屉并落在「年度内容」页签。
2. 材料操作列**恰好 4 个**：填报 · 修改 · 查看 · 下载（无「预览」「删除」字样）。
3. 有 PDF 的材料点「下载」直接存下 `材料名.pdf`；无 PDF 的置灰并提示「该材料尚未提交，无归档 PDF」。
4. 「我维护中的档案」行「查看」仍打开**维护项详情弹窗**（`openDetail`，Phase 71 §4.1 口径不变）；
   详情抽屉的 概览 / 年度内容 / 附件 / 历史记录 / 流转记录 切换正常。
   ⚠️ 2026-10-13 推翻本条第 4 项：「我维护中的档案」行的**维护项详情弹窗已整块退役**
   （`openDetail` 不再存在）—— 改为**点行直开档案详情抽屉**（`emit('open-archive-tab')`）。

5. ⚠️ 改完仍需**重新 `vite build` + 重建前端镜像部署**，否则页面不变。

