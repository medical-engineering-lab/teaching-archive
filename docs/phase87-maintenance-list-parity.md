# Phase 87：维护档案列表对齐（立项人 · 去要求列 · 操作归位 · 历史预览 · 孤儿补建）

> 落档日期：2026-10-07 | 来源：用户 3 图 + 口头拍板（立项人 = **发起人**）
> 状态：**已拍板，待实施** | **无数据库迁移**（本轮仅补字段/接口与前端列）

## 0. 一句话

教师 / 学院 / 教研三端的「我维护的档案」列表统一：**去掉「要求」列、新增「立项人」列**；
列表操作**只留「材料/提交记录 + 查看 + 撤销」**（「修改配置」回配置页签）；
**修历史记录不能预览**；**修孤儿维护项**（`archive_id` 为空时自动补建再进详情）。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 历史记录**不改**（不做"只保留 5 个"） | ✅ 不动保留策略 |
| 2 | **历史记录不能预览** | ✅ 修（§2.4） |
| 3 | 「撤销」保留在操作列 | ✅ 保留在列表操作列（不挪抽屉） |
| 4 | 「修改配置」 | ✅ **保留**，但**只在「维护档案配置」页签**；从"我维护的档案"列表**去掉**该入口 |
| 5 | 去掉「**要求**」列（必填/选填） | ✅ 三端都去 |
| 6 | 新增「**立项人**」列 | ✅ 三端都加；立项人 = **发起人**（见 §2.1） |
| 7 | 学院也这么改 / 教师也加立项人 | ✅ 见 §2 覆盖范围 |
| 8 | （上一轮）新生成维护档案**用不了** | ✅ 一并修（§2.5 **孤儿项**） |

## 2. 逐项规格

### 2.1 「立项人」= 发起人（三端统一）

**定义**：这条维护项/项目**是谁立项的**，与「负责人」不同。取值：

| 来源 | 立项人 |
|---|---|
| 学院下发（`source_type=COLLEGE_DIRECT` / 项目由学院发布） | `task_batch.created_by`（院系管理员） |
| 教研室配置（`source_type=DEPARTMENT_CONFIG`） | 维护配置的创建人（教研管理员） |
| 本人新建（管理员「新增维护档案」/ 教师自建） | 创建者本人 |

**后端**：`schemas/maintenance.py` 的 `MaintenanceItemRead` 补
```python
initiator_id: int | None = None
initiator_name: str | None = None
initiator_role: str | None = None     # 供前端角色标签
```
- 落点：`maintenance_chain_service._item_read(...)`（与现有 `labels` 批量查名一起取，**避免 N+1**）
- 项目档案取 `task_batch.created_by`；维护档案取维护项创建者（若 `maintenance_item` 无创建者字段，则回落 `maintenance_assignment` 的创建者 / `source_type` 对应的组织负责人）

**前端**：三端列表加列「立项人」+「要求」列移除
| 端 | 文件 |
|---|---|
| 教师 | `components/TeacherArchiveTabs.vue`（列：项目名 / 表名 / 类型 / 负责人 / 我的角色 / **立项人** / 材料·提交记录 / 截止 / 状态 / 说明 / 操作） |
| 学院 | `components/MyMaintenancePanel.vue`（同一个面板组件，学院/教研共用） |
| 教研 | 同上（共用，确认角色分支不影响） |

**去掉「要求」列**：三端同处删除（`required` 的展示列；后端字段**保留**，只是不显示）。

### 2.2 操作列归位
> ⚠️ **2026-10-13 用户裁决推翻本节**：「操作」列**整列下线** → 改成**点行进详情抽屉**；
> 「材料 / 提交记录 · 查看」不再是按钮（「材料 / 提交记录」降为**列名**）；
> 「撤销 / 作废整个档案 / 删除记录」在**自服务端补进档案详情抽屉**。
> 索引：`gate-red-realign-2026-10-13.md`。


| 端 | 操作列（改后） |
|---|---|
| 教师 | **材料/提交记录 · 查看**（不变） |
| 学院 / 教研 | **材料/提交记录 · 查看 · 撤销** |

- **「填报」直连去掉**（改用「材料/提交记录」→ 详情抽屉 → 材料清单 → + 新增材料 → 修改 → 填报页，与教师端同一套）
- **「修改配置」从本列表去掉** → 只在「**维护档案配置**」页签提供
- **「撤销」保留在操作列**（管理员撤销自己维护项）
- ⚠️ 2026-10-13 推翻：**自服务列表的操作列已整列下线**，本条不再成立 —— 「撤销」按用户裁决**补进档案详情抽屉**；管理员「维护档案配置」页的操作列不受影响（其「撤销 / 删除」仍在）。


### 2.3 与教师端同一套入口（严禁复制）

- 「材料/提交记录」统一走 `emit('open-archive-tab', archiveId, 'content')` → `ArchivesView.openDetailById` → **唯一那份** `ArchiveDetailDrawer`
- `MyMaintenancePanel` 若不在 `ArchivesView` 下（它挂在 `TaskCenterView`），**自带一个 `ArchiveDetailDrawer` 实例**即可，但**必须复用同一个组件**（不复制 UI 与逻辑）

### 2.4 历史记录不能预览（修）

> ⚠️ **Phase 93 已取代本节 PROJECT 分支的口径**（[phase93-project-archive-revision-history.md](phase93-project-archive-revision-history.md)）：
> 项目档案的「历史记录」改为**档案级 `archive_revision`**（内容版本，`maintenance_item_id = NULL`），
> 预览走**字段级渲染**（不走 `preview-ticket`）；**文件版本归「归档文件」页签**。
> 下文表格中的 `PROJECT → archive_version + preview-ticket` 为**历史口径**，仅存档参考。

**现状**：`ArchiveHistoryTab.vue` 的预览是按 `archive_revision`（**内容版本**）写的「拉该版本内容并渲染字段行」；
但 phase82 给**项目档案**也加了「历史记录」页签，其版本来源是 `archive_version`（**文件**）→ **项目档案点预览天然没数据/没反应**。

**修法**（按档案类型分流，与历史分组同构）：
| 档案类型 | 历史数据源 | 预览行为 |
|---|---|---|
| MAINTENANCE | `archive_revision`（内容） | 拉该 revision 内容 → 渲染字段行（现状） |
| PROJECT | `archive_version`（文件） | 走 **preview-ticket** 预览该版本文件（**不落盘**）；无 ticket 则下载 |

- 按钮**置灰条件**要与数据源一致（`has_content` / `has_file`），不能"看着能点、点了没反应"
- 失败必须 `notifyError` 透出后端文案（不要静默）

### 2.5 孤儿维护项（上一轮，一并修）

**实证**：`maintenance_item id=193` `archive_id=NULL`（孤儿共 1 条 / 总 25）→ 列表点「材料/提交记录」被前端拦（"该档案尚未生成，请稍后刷新"）→ **永远进不去 → 永远补不上 archive**（死锁）。

**修法**
1. **点击时按需补建**：前端在 `archive_id === null` 时调 `POST /maintenance/items/{item_id}/ensure-archive`（**新增，幂等**）→ 拿 `archive_id` → 再进详情；该行**不再置灰**
2. 后端复用**现有**建链（`get_or_create_archive_series` + `ensure_archive_entry`），回填 `item.archive_id` 与 **`item.form_instance_id`**
3. **源头**：派发/建项时即建档（或定时任务扫 `archive_id IS NULL` 补建）
4. 存量 1 条：点一次自动补 / 一次性脚本

> ⚠️ 幂等必须靠 **`series_key`** 去重（`college/department/owner/category/form`），否则会建出多条 archive（phase72 老坑）。

## 3. 接口 / 字段变更

| 项 | 变更 |
|---|---|
| `MaintenanceItemRead` | 补 `initiator_id / initiator_name / initiator_role` |
| `POST /maintenance/items/{id}/ensure-archive` | **新增**（幂等补建 archive + form_instance，返回 archive_id） |
| 前端 `api/maintenance.ts` | 补 `initiator*` 类型 + `ensureArchiveForItem()` |
| 数据库 | **无迁移** |

## 4. 测试清单

- 后端：`initiator_name` 三种来源各一例（学院下发 / 教研室配置 / 本人新建）
- 后端：`ensure-archive` **幂等**（连调两次只建一条 archive）；补建后 `form_instance_id` 非空
- 后端：历史预览——MAINTENANCE 走 revision、PROJECT 走 version（两类各一例）
- 前端：三端列表**无「要求」列**、**有「立项人」列**
- 前端：学院/教研操作列 = `材料/提交记录 · 查看 · 撤销`（**无「填报」「修改配置」**）
- 前端：孤儿行（`archive_id=null`）→ 点「材料/提交记录」触发 ensure → 进详情；不再弹"尚未生成"
- 回归：教师端列表行为不变；phase82 的历史分组用例保持绿

## 5. 门禁

```bash
cd frontend && npx vue-tsc --noEmit && npx eslint . && npx vitest run && npx vite build
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>   # 13 条基线、零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q            # 允许 9 条 WinError 1225
```
> 本机 `npm run` 被拦 → **直调 node 二进制**。

## 6. 端到端验收

1. 三端列表：**没有「要求」列**、**有「立项人」列**（显示发起人姓名 + 角色标签）
2. 学院/教研：操作列 = `材料/提交记录 · 查看 · 撤销`；点「材料/提交记录」→ 详情抽屉材料清单 → 能「+ 新增材料」→「修改」进填报页
3. 「修改配置」只在「维护档案配置」页签（列表里无）
4. 历史记录：维护档案版本**能预览内容**；项目档案版本**能预览文件**（不落盘）；置灰与数据源一致
5. 孤儿项（id=193）：点「材料/提交记录」→ **能进详情**（自动补建）+ 刷新后项目名/材料数正常
6. 回归：教师端「我维护中的档案 / 已提交 / 已归档」三页签行为不变

## 7. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | `MyMaintenancePanel` 与 `TeacherArchiveTabs` 是**两套组件** → 本轮只对齐**列与入口**，**不要合并组件**（范围会失控）；但「材料/提交记录」必须走**同一个** `ArchiveDetailDrawer` |
| 风险 2 | 「立项人」历史数据可能取不到（老项的创建者字段缺失）→ 回落显示 `—`，**不回填** |
| 风险 3 | 项目档案历史预览依赖 preview-ticket → 若该档案无文件版本，按钮应**置灰**而非报错 |
| 不做 | 不做"历史记录只保留 5 个"；不改审核链；不做立项人历史回填 |

## 8. 实施记录（2026-10-07）

**无数据库迁移**；端点 259 → **262**（Maintenance 51 → **52**）。

### 8.1 后端

| 改动 | 符号 |
|---|---|
| Schema 三字段 | `schemas/maintenance.py`：`MaintenanceItemRead` / `MaintenanceAssignmentRow` 各加 `initiator_id / initiator_name / initiator_role` |
| 立项人唯一真源 | `maintenance_chain_service.build_initiator_sources`（纯函数，项目档案 → `task_batch.created_by` 优先，回落 `maintenance_assignment.created_by`，都取不到则**该 key 不出现**） |
| 批量解析（无 N+1） | `_assignment_creators` / `_project_batch_creators` / `_initiator_profiles` / `_initiators_for_items` / `_initiators_for_assignments` |
| 装配点 | `_item_read(..., initiators=...)`、`list_my_items`、`get_item`、`list_assignments` |
| 建档 / 开实例抽共享单源 | `_ensure_item_archive_and_instance`（`start_fill_item` 与补建共用，防两条路径漂移） |
| 孤儿补建 | `ensure_archive_for_item`（幂等；`cancelled` → 400；仅附件只补 `archive_id`） |
| 端点 | `POST /maintenance/items/{item_id}/ensure-archive`（依赖 `_self_edit`） |

> 顺带修 ruff F401：`start_fill_item` 顶部的 `from app.models.form import ArchiveFormInstance`
> 在抽函数后不再被直接使用（内部已 import）→ 删除。

### 8.2 前端

| 改动 | 文件 / 符号 |
|---|---|
| 类型 + 接口 | `api/maintenance.ts`：`initiator_*`（两处）+ `ensureArchiveForItem()`（`POST /maintenance/items/{id}/ensure-archive`） |
| 教师端列 + 孤儿补建 | `TeacherArchiveTabs.vue`：加「立项人」列；`openMaterialTab` 改 `async`，`archive_id===null` 先 `ensureArchiveForItem` 再 emit |
| 学院 / 教研列表 | `MyMaintenancePanel.vue`：加「立项人」列、去「要求」列；操作列收成「材料 / 提交记录 · 查看 · 撤销」；**删** `startFillMaintenanceItem` / `updateSelfAssignment` / formPicker / 修改配置弹窗；新增 `openArchiveDetail` / `onMyAttachments` / `ensureRowArchive`；挂 `<ArchiveDetailDrawer>` |
| 项目页签补 history | `utils/archiveActions.ts`：`PROJECT_TABS = ['overview','attachments','outcome','history','timeline']` |
| 抽屉透类型 | `ArchiveDetailDrawer.vue`：`<ArchiveHistoryTab :archive-type="detail.archive_type" />` |
| 历史分流 | `ArchiveHistoryTab.vue`：`isProject` → `loadVersions` / `onPreviewVersion`（`createVersionPreviewTicket`）/ `onDownloadVersion`；置灰 `!row.file_id` / `!row.has_content` |

### 8.3 门禁（本机实测）

后端（cwd=`backend`）：`ruff check app tests` **全绿**；`mypy app` **16 条 / 6 文件**（存量基线，零新增）；
`pytest -q -p no:warnings` → **1124 passed / 10 skipped / 9 failed**（1111 → 1124 = **+13**，即本次新增 13 例；
9 条失败全是 `WinError 1225 ConnectionRefused`，
无本机 PostgreSQL 的环境红，非回归）。新增 `tests/test_phase87_maintenance_list_parity.py`（13 例）。

前端（cwd=项目根，直调 node 二进制跑 `fe_gate.cjs`）：`tsc` exit 0 / `lint` exit 0 /
`vitest` **57 文件 / 417 例全过**（新增 `phase87MaintenanceListParity.spec.ts` 14 例 +
`ArchiveHistoryTab.spec.ts` PROJECT 5 例）。

### 8.4 遗留

- §2.5 的「**源头**」（派发 / 建项时即建档）与「定时任务扫 `archive_id IS NULL`」**未做** ——
  本轮只做「点击时按需补建」这一条；存量孤儿（实证 1 条）点一次即自动补齐。
- 端到端验收（§6）需在有库环境执行。
