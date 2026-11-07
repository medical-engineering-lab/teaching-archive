# Phase 122 · 附件页签「两条路合一」+ 后端行级过滤 + 显示重做

> ⚠️ **已被 Phase 154 取代**（2026-10-18）：`ArchiveAttachmentsTab.vue` 整档附件页签、`GET /archives/{id}/attachments` 聚合端点、
> `list_archive_attachments` / `list_archive_entry_attachments` **均已下线** —— 材料模型收敛成两类材料后，
> 文件入口只剩「材料清单」一处（文件材料的 `GET /archive-entries/{id}/material-file`）。
> 见 [phase154-material-model-convergence.md](phase154-material-model-convergence.md)。本文保留作为历史记录。

> 状态：**已实施 · 已部署 · 验收通过**（2026-10-15）
> 触发：用户实测「**材料下挂了附件，附件页签却显示暂无附件**」（线上档案 #755 的附件）。
> 范围：后端 `archive_entry_service` / `archive_service` 一处过滤 + 两处文案；
> 前端 `ArchiveAttachmentsTab.vue` 数据源与显示重做 + `ArchiveDetailDrawer.vue` 接一个跳转事件。
> 提交：`b3cef21`（be）/ `2099648`（fe）/ `891cbe1`（docs）。

---

## §1 根因（开工前已定案，本批实证复核）

同一张表（`archive_form_attachment`）**两个实现**，聚合维度不同：

| 档案类型 | 端点 | 服务函数 | 聚合维度 |
|---|---|---|---|
| 项目档案 | `GET /archives/{id}/attachments` | `archive_service.list_archive_attachments` | 按 **`instance_id`** |
| 维护档案 | `GET /archives/{id}/entry-attachments` | `archive_entry_service.list_archive_entry_attachments` | 按 **`maintenance_item_id ∪ instance_id`** |

两条都查 `archive_form_attachment`（不是 `archive_file`）。

**线上只读实测**：13 条附件 —— `instance_id` 有值 4 ／ `maintenance_item_id` 有值 10（1 条两者都有）
⇒ **9 条只有 `maintenance_item_id`、没有 `instance_id`** → 「按 instance 聚合」那条**必然漏掉**
⇒ 材料 #755 的附件正是其中之一。

后端自己写出了正确意图（`archive_entry_service.py` 的报错文案）：
「只有维护档案【或项目档案】支持按材料附件」—— 而它上方的 docstring「仅维护档案…」是**过时的**；
前端照那句 docstring 写了分支，把项目档案排除了。

**复核结论（本批实测，与任务书一致）**：
`supports_material_chain` 早已认 `MAINTENANCE ∪ PROJECT`（Phase 88 §2.3），
故后端那句 docstring 与端点 `description` **都是过时口径**，本批一并改准。

---

## §2 后端 · 行级过滤（防越权，**本项最关键**）

`archive_entry_service.list_archive_entry_attachments` 原实现：

- `items` = 该档案**全部** `MaintenanceItem`（无过滤）；
- 只拿 `items[0]` 做**一次粗判**，再用 `is_archive_member()` **全量放行**；
- 然后返回**全部**材料的附件。

⇒ 项目档案的协作人一进附件页签，就能看到**别人材料**的附件 = **越权**
（这很可能就是当年「项目档案不走这条」的真实原因）。

### 改法

```python
items = [i for i in all_items if can_read_entry(principal, i, archive)]
if all_items and not items:
    raise forbidden("超出数据范围，无法查看该档案附件", ErrorCode.DATA_SCOPE_DENIED)
```

- **逐条**判 `can_read_entry(principal, item, archive)` —— 复用既有判据，**不新造真源**；
- 附件查询条件（`item_ids` / `instance_ids`）一律由**过滤后**的集合派生；
- **维护档案口径不变**（它不建 `archive_member`、单负责人，逐条判与旧口径等价）。

### 这推翻了哪条旧口径（必须留档）

`is_archive_member` 的 docstring 写着「**项目成员应当能读到本项目档案的全部材料**」——
那是 Phase 88 时代为「材料链路并入项目档案」做的**档案级**放行。本批在**附件页签**这条路径上
把它收窄为**行级**判读权，与 Phase 100 §3「协作人不得看别人的表」同一口径。

- 收窄范围：**只有** `list_archive_entry_attachments` 这一处；
- `is_archive_member` 本身**不动**（其余 3 处调用点语义不变）；
- 守卫：`backend/tests/test_phase122_attachment_scope.py::test_row_level_filter_source_contract`
  （源码级）+ `::test_contributor_sees_only_own_material_attachments`（行为级）。

> **反向对照实验（本批实测）**：把实现临时还原为旧写法后重跑，上述两条**必红**，
> 且 `test_contributor_sees_only_own_material_attachments` 的失败信息直接暴露越权面 ——
> 附件查询 SQL 编译成 `... instance_id IN (7010, 7020)`，**含别人材料**的 instance。

---

## §3 前端 · 数据源合一 + 显示重做

### §3.1 数据源（1 行）

`ArchiveAttachmentsTab.vue` 的 `load()` 原按档案类型分叉，现**统一**：

```ts
// Phase 122 §1：附件是【材料】的属性 → 一律按材料聚合（与 Phase 106「材料是唯一聚合根」一致）。
rows.value = await listArchiveEntryAttachments(archiveId)
```

档案级 `GET /archives/{id}/attachments` **不再**被本页签调用。

### §3.2 「来源」显示名（单一真源在后端）

原 `field_label` 直接 `labels.get(key, key)` → `__task_attachment__` 这类**系统 key**
会原样露到界面（材料附件弹窗此前就是这样）。本批抽共享映射：

- `form_attachment_service.GENERAL_ATTACHMENT_LABEL = "材料附件"`（紧邻既有 `GENERAL_ATTACHMENT_KEY`）；
- `archive_entry_service._attachment_field_label(labels, field_key)` —— 两处消费
  （档案级按材料清单 + 单材料附件清单）共用。

前端「来源」列只读 `field_label`，**零特判**。

⚠️ 与 `archive_service.list_archive_attachments` 里那句 `"任务附件"` **措辞不一致** ——
那条本批未动（见 §6 边界），登记为**待统一**。

### §3.3 显示重做（一张平表）

| 项 | 旧 | 新 |
|---|---|---|
| 列 | 文件 │ 所属材料（仅维护档案）│ 来源（带学年学期）│ 大小 │ 上传人 │ 上传时间 │ 操作 | 附件 │ **所属材料（两类都渲染）** │ 来源（材料附件／原表字段名）│ 大小 │ 上传人 │ 上传时间 │ 操作 |
| 提示语 | `el-alert` + 表头一大段 hint（**语义重复**） | **只留一条** `el-alert` |
| 空状态 | 「暂无附件」三个字 | 「暂无附件。去「材料清单」上传」+ **「前往材料清单」按钮**（emit `switch-tab`） |
| 旧成员通道 | `v-if="projectMemberChannel"`（按档案类型）→ 0 条也画空表 | `v-if="projectRows.length > 0"`（**有数据才画**） |

- 「所属材料」列**去掉** `v-if="isMaintenance"` —— 两类档案同一张表、列不随类型变；
- 旧成员通道**按条件展示**：`projectRows.length === 0` 时整块不渲染，
  **代码保留**（将来有旧数据还能显示）；请求**仍照发** —— 「有没有存量旧数据」只能靠这次查询回答。
- 跳转事件由 `ArchiveDetailDrawer.vue` 的 `onAttachmentsSwitchTab` 接住（`activeTab.value = key`），
  与既有 `runPrimaryAction` 里 `activeTab.value = 'content'` 同一手法（零新增机制）。

---

## §4 测试

### 后端（新增 `backend/tests/test_phase122_attachment_scope.py`，**6 例**）

实跑：`pytest tests/test_phase122_attachment_scope.py -v` → **6 passed**（0.06s）。

| # | 用例 | 钉住什么 |
|---|---|---|
| a | `test_material_only_attachment_is_listed` | 只有 `maintenance_item_id`（`instance_id` 为空）的附件**必须可见** —— 钉住线上那 9 条 |
| b | `test_contributor_sees_only_own_material_attachments` | ⚠️ **越权回归**：协作人只拿得到自己材料的附件 |
| b-2 | `test_contributor_with_no_own_material_gets_forbidden` | 无可读材料 → **403**（不再「粗判通过就放行」） |
| f | `test_project_archive_with_material_returns_attachments` | 项目档案可用（不再要求 `is_maintenance`） |
| §4 | `test_task_attachment_label_is_material_attachment` | `__task_attachment__` → 「材料附件」 |
| 守卫 | `test_row_level_filter_source_contract` | 逐条过滤在场；首条粗判 + 成员全量放行**不得回潮** |

> **反向对照实验（实测）**：把实现临时还原为旧写法后重跑 →
> `b` 与 `守卫` **必红**（`b` 的失败信息里能直接看到越权面），还原后 6 例全绿。

### 前端（`ArchiveAttachmentsTab.spec.ts` 13 → 16 例）

新增：① 两类档案都走「按材料」端点；② 来源列 = 材料附件／原表字段名；
③ 所属材料列对两类档案都渲染；④ 只读提示**只留一条**；⑤ 成员通道 **0 条不渲染**；
⑥ 空状态指引 + 「前往材料清单」emit `switch-tab`。

---

## §5 影响面清单（开工前实测，贴进提交信息）

### 前端：提到 `ArchiveAttachmentsTab.vue` 的 spec（6 个）

`ArchiveAttachmentsTab.spec.ts` / `phase92ManualUpload.spec.ts` /
`phase88AttachmentOnlyMaterial.spec.ts` / `phase98MaterialIntegrity.spec.ts` /
`ArchiveDetailDrawer.spec.ts`（mock 掉该组件）/ `TeacherArchiveTabs.spec.ts`（仅注释提及）。

**实测真正受影响 = 3 个文件 / 6 条**（其余断言与本次改动正交）：

| 文件 | 红 | 性质 |
|---|---|---|
| `ArchiveAttachmentsTab.spec.ts` | 4 | 数据源分叉 / 旧提示文案 / 换档案重载 / 按钮计数（平表化后主表也有按钮） |
| `phase92ManualUpload.spec.ts` | 1 | 旧提示文案「材料级附件在下方」 |
| `phase88AttachmentOnlyMaterial.spec.ts` | 1 | 成员块由「按类型渲染」改「按数据渲染」 |

> 全部属【用例过时】（本批**有意推翻**的旧行为），断言改成新真实值，**不删不注释**；
> `phase98MaterialIntegrity.spec.ts` 只断言「不得出现 `.entry-select`」→ 正交，未动。

### 后端：两个函数的**全部**调用方

| 服务函数 | 调用方 | 本批 |
|---|---|---|
| `list_archive_entry_attachments` | 端点 `archives.py` `GET /archives/{archive_id}/entry-attachments`；测试 `test_phase75`（2 处）、`test_phase106`（1 处） | **改**（行级过滤 + docstring）；既有测试全部仍绿 |
| `list_archive_attachments` | 端点 `archives.py` `GET /archives/{archive_id}/attachments`；**前端仍有 2 个消费方** —— `ArchiveDetailDialog.vue:58`、`TaskCenterView.vue:200` | **不动**（见 §7） |

---

## §6 边界（本批**不动**）

- ❌ 不删 `archive_member_attachment` 通道代码（0 条 ≠ 可删，将来可能有旧数据）；
- ❌ 不动「文件版本」「历史记录」两套版本（已单独确认不能合）；
- ❌ 不动材料行「附件」按钮（唯一写入口）、不动上传逻辑；
- ❌ 不动 `archive_file` / `archive_version`（那 118 条 pdf 是转换产物，与本页签无关）；
- ❌ 不动那 6 个原表 `attachment` 字段定义；
- ❌ 不动 `archive_service.list_archive_attachments` 本体（本批只改它的**相邻 docstring/description**其中一处属 `archives.py`）。

---

## §7 退役候选登记（本批**不删**）

任务书推测「若 `list_archive_attachments` 因前端合一而**没有调用方** → 登记退役候选」。

**实测前提不成立**：前端仍有 **2 个**消费方 ——
`ArchiveDetailDialog.vue:58`（档案详情弹窗附件表）、`TaskCenterView.vue:200`（审核弹窗附件表）。
它们不在「附件页签」范围，本批按边界**不动**。

→ **`list_archive_attachments` 与端点 `GET /archives/{archive_id}/attachments` 均保留**，
登记为「**暂不退役**：仍有 2 个前端消费方；且该端点对项目档案仍是**无行级过滤**的
档案级聚合 —— 若将来要统一，需连同这 2 个消费方一并评审」。

---

## §8 门禁实值

| 项 | 基线 | 本批 |
|---|---|---|
| 前端 `tsc` | exit 0 | exit 0 |
| 前端 `eslint` | 0 error / 3 warning（`ArchiveOverviewTab.vue` 存量） | 0 error / 3 warning（未变） |
| 前端 `vitest` | 82 files / **761** passed | 82 files / **764** passed（+3） |
| 前端 `vite build` | ✓ 2453 modules | ✓ 2453 modules / 20.53s · 入口 `index-Dl-PLr-U.js` · 本批分块 `ArchiveDetailDrawer-yPzbxRul.js` |
| 后端 `ruff check app tests scripts` | All checks passed | All checks passed |
| 后端 `pytest`（全量） | 9 failed（全 `WinError 1225`，本机无 PG）/ **2076** passed / 10 skipped | 9 failed（全 `WinError 1225`，同上）/ **2082 passed**（+6）/ 10 skipped |
| 后端 `coverage_delta` | 冻结基线 2026-10-13：`60.91%` | **`65.57%`（+4.66pt）**；11 个变化文件**全为正增长、无一标 ⚠**；结论「总覆盖未下降」（exit 0） |

> pytest 的 9 条失败**全部**是本机无 PostgreSQL 的 `ConnectionRefusedError [WinError 1225]`
> （`test_archives` / `test_logs`×3 / `test_organization`×2 / `test_tasks` / `test_users_roles` …），
> 与基线**同一集合**，非本次改动引入。
> coverage 增量里 `task_service` / `maintenance_chain_service` 的大幅上涨来自更早阶段的补测
> （基线冻结于 2026-10-13），本批自身贡献为 `archive_entry_service` +10、`form_attachment_service` +7。

行尾 / BOM：改动的 **10 个文件**（8 改 + 2 新增）逐字节复核，`CRLF` 与既有行尾一致、无 BOM、无 lone-CR：

| 文件 | 行尾 | 说明 |
|---|---|---|
| `backend/app/api/v1/endpoints/archives.py` | CRLF | 与 HEAD 一致（HEAD 918 CRLF → 改后 920，**净增 2 行**） |
| `backend/app/services/form_attachment_service.py` | CRLF | 与 HEAD 一致（HEAD 506 → 508，净增 2 行） |
| 其余 8 个（`archive_entry_service.py` / 新测试 / 4 个前端文件 / 本文档 等） | LF | 原本即 LF |

无 MIXED、无 lone-CR、无 BOM（逐文件 `raw.startswith(b"\xef\xbb\xbf") == False`）。

---

## §9 偏差与遗留

1. **任务书对前端「现状」的描述基于更早的版本** —— 实际开工时组件**已有**「所属材料 / 来源」列、
   已是单条 `el-alert`、旧成员通道已按**档案类型**（而非数据）判断。本批按任务书**目标形态**
   （统一平表 / 提示合并 / 按数据渲染）实施，落点随之调整。
2. **`archive_service.list_archive_attachments` 的 label 仍是「任务附件」** —— 与本批
   `GENERAL_ATTACHMENT_LABEL = "材料附件"` 不一致；属跨函数措辞统一，本批未动（§6 边界）。
3. **旧成员通道仍发请求**（3 个 API）—— 任务书只要求「0 条不渲染」，未要求省掉请求；
   「有没有存量旧数据」只能靠查询回答，故保留。
4. **`list_archive_attachments`（档案级）对项目档案仍无行级过滤** —— 本批只修
   `entry-attachments` 这条；`ArchiveDetailDialog` / `TaskCenterView` 两个消费方**未评审**，
   登记为遗留（§7）。
5. 服务器 `dist/assets` 累积债（上批 208 个，本地仅 44）仍在，须「备份 dist + 清理 + 解压」三步，
   本批未动。

---

## §10 部署验收 + 独立复核（2026-10-15）

### 部署

`make_deploy_package.py`（1556 文件 / 68.96 MB；含仓库根历史 `deploy-*.tar.gz`，属技能 §74.5 已知未修项）
→ `DEPLOY_PWD=*** _deploy_latest.py`：

| 步骤 | 结果 |
|---|---|
| 数据库备份 | `/root/tams-pre-upgrade-20261015_210108.dump`（811K） |
| `.env` 备份 | `ENV_OK` |
| 解压覆盖 | `EXTRACTED`（含 `frontend/dist/index.html`） |
| 镜像重建 | `docker compose up -d --build` 完成（frontend / beat 均 Started） |
| `alembic upgrade head` | exit 0；`alembic current` = **`0057_review_amend_discard (head)`** |
| `init_db` | 全 0 变更、`initial_admin: exists`（幂等） |
| 容器状态 | frontend/backend/worker/beat/nginx/postgres/redis **7 个全 Up**（postgres/redis 已 Up 2 weeks） |
| 验收 | `home=200` / `health=200`；`asset: disk=index-Dl-PLr-U.js served=index-Dl-PLr-U.js` → **`ASSET_MATCH`** ✅ |

### 独立复核（不复用部署脚本的验收逻辑，另行算 sha256）

| 检查 | 结果 |
|---|---|
| 入口 hash **四处一致** | `local(index.html)` = `disk` = `container(/usr/share/nginx/html)` = `served(curl 127.0.0.1)` = **`index-Dl-PLr-U.js`** ✅ |
| 分块 sha256 本地 == 磁盘 == 容器 == 线上 | `index-Dl-PLr-U.js` = `bcd53681d2fb4c12f37d90fda46be716da638ea830805e6786f13205afc65200`（1 139 874 B）<br>`ArchiveDetailDrawer-yPzbxRul.js` = `72552852e03e29f20d5a6c98ba3079cc4bce23a8400bc9dcc2e406a2d22aa279`（436 221 B）✅ |
| 后端容器内新逻辑在场 | `archive_entry_service.py:4983: items = [i for i in all_items if can_read_entry(principal, i, archive)]`<br>`:4937 def _attachment_field_label(...)`、`:5034/:5131` 两处消费、`form_attachment_service.py:40 GENERAL_ATTACHMENT_LABEL = "材料附件"` ✅ |
| 线上产物确为本批构建 | 容器内 chunk 含 `前往材料清单` ×1、**不含** `材料级附件在下方`（旧串已归 0） ✅ |
| 服务链路 | `tams-prod-frontend-1` 无 bind mount（dist 在镜像构建期 COPY）→ 故 `disk == served` 正是「镜像真重建」的证据；nginx 反代 `upstream tams_frontend { server frontend:80 }` ✅ |

> 复核脚本：`D:\work\_diag\p122_deploy_verify.py`（独立连接 + 独立 sha256 计算，与
> `_deploy_latest.py` 的内置 `ASSET_MATCH` 判据互为佐证）。
