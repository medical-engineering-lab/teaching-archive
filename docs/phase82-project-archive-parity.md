# Phase 82：项目档案「对齐维护档案」

> ⚠️ 「协作人可读别人的表」旧口径已被 Phase 100 推翻，见 [phase100-collaborator-scope-and-bundle-download.md](phase100-collaborator-scope-and-bundle-download.md)。

> 落档日期：2026-10-07 | 来源：用户 3 图 + 口头需求 | 状态：**§1.1 三处拍板已由用户确认（2026-10-07）**；实施进度见 §8
> 无数据库迁移；既有能力位/接口优先复用。

## 0. 一句话

项目档案向维护档案看齐：**成员可编辑**（协作人限自己那份）、**成员进度搬到概览**、**顶部不放「编辑表格」**、
**表格清单操作列 = 修改/预览/删除/下载**、**新增「历史记录」页签**、**附件页按成员**。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 项目档案目前只有超管能进去编辑 | ✅ **成员可编辑**：OWNER 全部；CONTRIBUTOR **仅自己 `assigned_scope` 覆盖的表** |
| 2 | 「项目成员进度」提交后就看不到 | ✅ **移到「概览」**，列**负责人 + 协作人**（带状态列，见 1.1） |
| 3 | 不在顶部加「编辑表格」 | ✅ 详情顶部/归档文件头部**不放**；编辑入口下沉到「表格清单」行内 |
| 4 | 「表格清单」操作加 修改/预览/删除/下载 | ✅ 四操作（删除语义见 1.1） |
| 5 | 项目档案也加同样的「历史记录」 | ✅ `PROJECT_TABS` 加 `history`，**复用** `ArchiveHistoryTab.vue`（按成员分组） |
| 6 | 附件页改成维护档案那样 | ✅ 按**成员**列 + **先选成员再上传** + 预览 + 删除 |

### 1.1 本方案拍板的 3 处 —— **已确认（2026-10-07）**

> 用户口头确认：「按已确认处理」。以下三条为**定稿口径**，实施时不得再改；如需调整请先改本节。

1. **② 概览的「项目成员」= 人名 + 角色标签 + 状态**（已确认/待确认）—— 负责人提交前要看状态，只有人名不够。
2. **④ 的「删除」** = 删**该表格的版本**：**未归档**（`archive.status='draft'`）→ OWNER / 管理员可删；
   **已归档** → 仅教研 / 学院 / 超管，且**必须走 amend**（"修改中"状态下删）。
3. **⑤ 历史记录分组维度 = 按成员**（与 ⑥ 附件页同维度，口径一致）；无成员的旧档案退化为一组「未指定成员」。

## 2. 逐项规格

### 2.1 成员可编辑（后端 + 前端）

**现状**
- 后端 `form_service._assert_instance_visible`：项目档案只放行 **OWNER / `maintenance:configure|override` / 超管** → CONTRIBUTOR 被拒
- 前端 `ArchiveDetailDrawer` 的 `canEditArchivedForm = isSuper || maintenance:configure || maintenance:override`

**改**
- 后端：`_assert_instance_visible` 的 PROJECT 分支补 **CONTRIBUTOR 放行**，但**写权按 `ArchiveMember.assigned_scope`** 判：
  只有该实例的 `form_id` 在其 `assigned_scope` 里才允许写，否则**只读**（读权不限）
- 前端：`canEditArchivedForm` 改为读**后端能力位**（新增/复用 `can_edit_form`），不在前端拼角色
- 归档态仍走 §2.4 的 amend 两段式（不能直改已归档）

### 2.2 「项目成员」搬到概览

- **从填报页移除**「项目成员进度（负责人可见）」区块（`FormFillView.vue` 里 `projectMembers` 相关模板）
- **加到概览**（`ArchiveOverviewTab.vue`）新卡片「项目成员」：
  | 成员 | 角色 | 状态 |
  |---|---|---|
  | 张三 | 负责人(OWNER) | 待确认 |
  | 李四 | 协作人(CONTRIBUTOR) | 已确认 |
- 数据源：复用 `GET /maintenance/projects/{archive_id}/members`（现有 `listProjectMembers`）；
  **所有可见者都能看**（不再限"负责人可见"）；状态列按 `member.status`（pending/draft/ready/returned）

### 2.3 顶部不放「编辑表格」

- 删除 `ArchiveOutcomeTab` 头部的「编辑表格」按钮（image3 那个绿色按钮）
- 保留「预览最新版本 / 下载 / 打印」（只读动作）
- 编辑能力全部下沉到 §2.4 的表格清单行

### 2.4 「表格清单」操作列 = 修改 / 预览 / 删除 / 下载

- 位置：`ArchiveOutcomeTab.vue` 的「表格清单」表（现只有「预览此版」，约 `:272`）
- 四操作：
  | 操作 | 行为 |
  |---|---|
  | **修改** | 进填报页改该表 —— 复用 `utils/archiveNavigation.openArchiveEntryForm(router, { archiveId, formInstanceId })`（**与 §2.1 共用同一个跳转函数，不写两套**） |
  | 预览 | 预览该版本（现有"预览此版"；走 `preview-ticket`，不落盘） |
  | 下载 | `downloadArchiveVersion(versionId, fileName)`（现有） |
  | 删除 | 删该版本 —— 权限见 §1.1；新增端点 **`DELETE /archives/{archive_id}/versions/{version_id}`**（或复用现有版本删除能力，实施时先 grep 确认是否已有） |
- 显隐按后端能力位（`can_edit_form` / `can_delete_version`），前端不拼角色

### 2.5 项目档案加「历史记录」页签

- `frontend/src/utils/archiveActions.ts`：`PROJECT_TABS` 加 `'history'`（建议顺序 `overview, attachments, outcome, history, timeline`）
- `ARCHIVE_TAB_LABELS.history` 现为「历史记录」✅ 可直接复用
- **复用** `ArchiveHistoryTab.vue`：它现在按**材料**分组 → 加**按档案类型分流**：`PROJECT` 用**成员**分组（`member_id / member_name`），`MAINTENANCE` 维持按材料
- 版本来源：项目档案的版本是 `archive_version`（文件/PDF），与维护档案的 `archive_revision`（内容版本）**是两套** → 分组表头用「成员」，行内字段用现有的版本字段（版本号/文件名/上传人/时间/转换状态）

### 2.6 附件页按成员（对齐维护档案）

- `ArchiveAttachmentsTab.vue`：`PROJECT` 分支
  - 列表加「**所属成员**」列（`member_name` + 角色标签）
  - **先选成员再上传**（上传必须挂到某成员 → `archive_member_attachment.member_id`）
  - 预览（走 preview-ticket）+ 删除（软删）
  - 权限：本人只能看/传/删自己的；OWNER / 管理员可看全部（现有 `listProjectMembers` + 成员附件接口已具备）
- 后端：附件列表响应补 `member_id` / `member_name`（若已返回则复用）
- `MAINTENANCE` 分支保持"按材料"不变

## 3. 接口 / 能力位变更

| 项 | 变更 |
|---|---|
| `_assert_instance_visible`（PROJECT） | 放行 CONTRIBUTOR 读；写按 `assigned_scope` |
| `ArchiveDetail` 能力位 | 新增 `can_edit_form`（能否进填报页改）；`can_delete_version` |
| `GET /maintenance/projects/{id}/members` | 概览「项目成员」复用（**不再限负责人**） |
| `DELETE /archives/{id}/versions/{vid}` | 新增（若已有则复用）——先 grep 确认 |
| 附件列表 | 补 `member_id / member_name`（项目档案） |
| 数据库 | **无迁移** |

## 4. 测试清单

- 后端：CONTRIBUTOR 能读全部实例、**只能写自己 `assigned_scope` 的表**（非范围内的写 → 403）；OWNER 全部可写
- 后端：归档态写 → 强制进 `ARCHIVE_AMEND_DRAFT`（不能直改）
- 后端：删版本权限矩阵（未归档 × OWNER/管理员 → 通过；已归档 × 教研/学院 → 通过但走 amend；无关人 → 403）
- 前端：`PROJECT_TABS` 含 `history`；历史页按**成员**分组；附件页有「所属成员」列且**先选成员才能上传**
- 前端：详情顶部/归档文件头部**无**「编辑表格」；表格清单四操作按能力位显隐
- 前端：概览有「项目成员」卡片（人名+角色+状态），填报页**不再有**成员进度块

## 5. 门禁

```bash
cd frontend && npx vue-tsc --noEmit && npx eslint . && npx vitest run && npx vite build
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>   # 13 条基线、零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q            # 允许 9 条 WinError 1225
```

## 6. 端到端验收

1. **协作人**登入 → 能打开项目档案详情、能进**自己那份表**的填报页（改完能存）；**别人那份表**进去只读
2. 概览页显示「项目成员」（负责人+协作人+状态），**提交后依然可见**（不再依赖填报页）
3. 详情顶部/归档文件头部**没有**「编辑表格」
4. 「表格清单」每行有 **修改 / 预览 / 删除 / 下载**：修改进填报页；预览**不落盘**；下载落盘；删除按 §1.1 权限
5. 项目档案页签 = 概览 / 附件 / 归档文件 / **历史记录** / 流转记录；历史按**成员**分组，可回退/预览
6. 附件页显示「所属成员」，**先选成员再上传**，可预览/删除；协作人只看得到自己的
7. 回归：维护档案的 材料清单/历史（按材料）/附件（按材料）**不受影响**

## 7. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | `ArchiveHistoryTab` 现在是"按材料"，加"按成员"分流要**保证维护档案用例保持绿**（别一刀切改分组键） |
| 风险 2 | 项目档案的"版本"是 `archive_version`（文件），维护档案是 `archive_revision`（内容）→ **两套数据源**，`ArchiveHistoryTab` 里不能混用，按类型分流取数 |
| 风险 3 | 放开 CONTRIBUTOR 读之后，**附件/版本列表要同口径过滤**（否则协作人能通过接口看到别人的附件） |
| 不做 | 不改项目档案的审核链；不给协作人"最终提交"权（仍只 OWNER） |

## 8. 实施记录（2026-10-07，分步落地）

> **口径**：本轮分「可回滚单元」推进。**已完成 §2.1（成员读写权）+ §2.4 的删除端点（后端）**；
> 前端 ③④（历史页签 / 概览成员卡 / 表格清单四操作 / 附件按成员）**尚未动**，见 §8.3。

### 8.1 已完成（后端，符号名定位）

| # | 改动 | 落点（符号名） |
|---|---|---|
| ① | 项目档案实例**读写分权**：任何成员可读；写 = OWNER 全可 / CONTRIBUTOR 限 `assigned_scope` 的 `form_id`（范围外 403） | `form_service._assert_instance_visible`（PROJECT 分支）；新增 `project_member_can_write_instance` / `_project_member_row` / `_project_scope_form_ids` |
| ① | 实例详情可编辑性 + 只读原因码 `project_scope_denied` | `form_service.project_instance_edit_gate`；`form_service._instance_read`（新增 PROJECT 分支）；`schemas/forms.py` 注释 + `frontend/src/utils/formReadonlyReason.ts` 映射 |
| ① | 档案级 + 逐行能力位 | `ArchiveDetail.can_edit_form` / `can_delete_version`、`VersionBrief.can_edit_form`（`schemas/archives.py`）；装配在 `archive_service.get_archive`（`form_service.project_version_capabilities` / `project_can_edit_any_form`） |
| ② | 删版本端点（**软删**）+ 权限矩阵 | 新端点 `DELETE /archives/{archive_id}/versions/{version_id}`（`api/v1/endpoints/versions.py`）；服务 `archive_service.delete_version`；判据 `archive_entry_service.can_delete_project_version`（§1.1 拍板：未归档 → 负责人/管理员；已归档/作废 → 教研/学院/超管 **且须在「修改中」**）；**强制写审计** `operation_log` |

**与方案的 3 处偏差（均已测试守护）**

1. **逐行能力位落在 `VersionBrief` 上，而非档案级唯一值。** 协作人只对 `assigned_scope` 内的表可改，
   档案级一个布尔无法表达「同一档案里这张能改、那张只读」→ `versions[].can_edit_form` 逐行下发；
   `ArchiveDetail.can_edit_form` 仍保留（= 能否改**至少一张**），语义写在字段注释里。
2. **删版本用「软删 + 当前版本不可删」而非物理删。** `archive_version.file_id` 是 `RESTRICT` 外键、
   且被 `archive.current_version_id` 指涉；物理删会连带破坏「最新成果」。故 `deleted_at` 软删
   （列表/详情/历史自动不再出现），当前版本删除返回 400「请先上传新版本」。
3. **路由层闸门复用既有权限码**（`archive:version:create` / `archive:update` / `archive:delete` 任一），
   避免新增权限种子（要跑 `scripts/init_db.py` 同步线上）。终判仍在服务层单一真源。

### 8.2 门禁（本机，2026-10-07）

- 后端：`ruff check app tests` **全绿**；`mypy app` **16 条存量 / 零新增**（`archive_service.py:2379/3061`
  等为历史债，与本次改动无关）；`pytest -q` → **1089 passed / 9 环境红 / 10 skipped**
  （9 条 = 无本机 PostgreSQL 的 `ConnectionRefusedError`，非回归）。
- 新增测试 `tests/test_phase82_project_archive_parity.py`（**20 条**）：写权纯函数矩阵、
  `_assert_instance_visible` 成员读/越界写 403、`project_instance_edit_gate` 原因码、
  `can_delete_project_version` 六宫格、**能力位装配回归**（Phase 76 教训：断言返回体真的含 key）。
- 前端：`vue-tsc` 0 错、`eslint` 0 错、`vitest run` **378 passed / 54 files**。
- **无数据库迁移**（本轮不产生新迁移，`alembic heads` 仍单头 `0055`）。

### 8.3 未实施（下一步的交办清单）

| 步骤 | 内容 | 关键落点 |
|---|---|---|
| ③ | `PROJECT_TABS` 加 `'history'`；`ArchiveHistoryTab` 按档案类型**分流分组键**（PROJECT 按成员 / MAINTENANCE 按材料，后者用例必须保持绿） | `utils/archiveActions.ts`、`components/ArchiveHistoryTab.vue`（需新增 `archiveType` prop；项目分支数据源 = `GET /archives/{id}/versions`，成员由 `listProjectMembers` **前端 join `uploader_id → user_id`**，无需后端加字段） |
| ④a | 概览加「项目成员」卡片；填报页移除成员进度块 | `components/ArchiveOverviewTab.vue`、`views/FormFillView.vue`（`projectMembers` 块 + `loadProjectMembers`） |
| ④b | 删归档文件头部「编辑表格」；「表格清单」行加 修改/预览/删除/下载 | `components/ArchiveOutcomeTab.vue`（按 `row.can_edit_form` / `detail.can_delete_version` 显隐）；`api/archives.ts` 补 `deleteArchiveVersion`；修改复用 `utils/archiveNavigation.openArchiveEntryForm` |
| ④c | 附件页项目分支：「所属成员」列 + **先选成员再上传** + 预览/删除 | `components/ArchiveAttachmentsTab.vue`（走 `api/maintenance.ts` 的 `listProjectMembers` / `listMemberAttachments` / `uploadMemberAttachment` / `deleteMemberAttachment`，后端**已具备**能力，无需改后端） |

**未覆盖面（本轮不在 phase82 范围，留待专项）**：外部诊断里的「学院管理员点『编辑表格』→ 403」
（`_assert_instance_visible` 的 PROJECT 分支对**非成员管理员**仍 403）。本轮只放开**项目成员**，
管理员旁路未动 —— 如要放开请单独立项并给出只读/可写口径。

### 8.4 真机验收清单（本机无 PG，需在有 PostgreSQL 的环境执行）

1. 协作人登入 → 打开项目档案详情可读全表格清单；点**别人那张表**进填报页 → **只读**且提示
   「这张表不在你的负责范围内」；点自己范围内的表 → 可编辑可保存。
2. 负责人（OWNER）→ 任何一张表都能进填报页改。
3. `GET /archives/{id}` 返回体确认含 `can_edit_form` / `can_delete_version`，且 `versions[]` 每行含 `can_edit_form`。
4. `DELETE /archives/{id}/versions/{vid}`：未归档下负责人删**非当前版本** → 200 且列表消失；
   删当前版本 → 400；归档后未进「修改中」 → 403；进「修改中」后管理员 → 200。
5. `operation_log` 里能查到 `DELETE` 记录（`target_type=archive`，detail 含 `version_id`）。

