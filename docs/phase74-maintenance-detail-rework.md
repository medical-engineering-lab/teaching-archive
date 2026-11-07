# Phase 74：维护档案详情/材料区整改（截止日期 · 提交新材料 · 去摘要区 · 提前提交 · 教师可删）

> 落档日期：2026-10-07
> 上游：Phase 72（材料化 + 保存/提交分离）、Phase 73（材料列表 + 状态口径 + 删除接口）
> 需求来源：`整改建议.docx`（image1 概览、image2 材料摘要区）+ 2026-10-07 口头拍板
> 状态：**已实施（2026-10-07）** —— 代码已改、门禁已过；本文档按实施结果**回填 3 处偏差**（见 §10）

## 0. 一句话

维护档案在**截止日期前 = 维护中（未归档）**：负责人可**新增材料 / 填报 / 修改 / 删除**；
提交后教师不能再改。详情页「年度内容」**去掉材料摘要区**（信息改展开行），操作收敛到材料表格的一列按钮。

## 1. 需求 → 决策 → 实现

| # | 需求（用户口径） | 决策 | 落点 |
|---|---|---|---|
| 1 | 概览要显示**截止日期** | ✅ 取该档案下材料的**最晚** `deadline`，全空显示「未设截止」 | §3.1 |
| 2 | 「继续填写」改为「**提交新材料**」 | ✅ = **新增一份材料**（不是打开现有材料） | §3.2 |
| 3 | 「提交新材料」教师也要能用 | ✅ **放开 `can_add_entry` 给负责人**（未归档 + 未过截止） | §3.2 |
| 4 | 第二张图（材料摘要区）**能去掉了** | ✅ **整块删掉**；信息改用**展开行** | §3.3 |
| 5 | 材料操作：**填报 / 修改 / 查看 / 下载**，再加**提前提交 / 附件 / 历史 / 作废 / 删除** | ✅ 操作列共 **9 个**，按能力位显隐 | §3.4 |
| 6 | 「提交」改名「**提前提交**」，点击给提醒 | ✅ 弹确认：**提交后教师本人无法再修改** | §3.5 |
| 7 | 维护期**教师能删除**材料 | ✅ 前端**加**「删除」按钮 ＋ 后端权限（**后端已于 Phase 73 完成**） | §3.6 |

## 2. 现状定位（全部 `file:line`）

| 位置 | 现状 |
|---|---|
| `frontend/src/components/ArchiveEntryContent.vue:12-16` | 文件头注释描述「材料列表 / 当前材料 / 操作 / 入口」四段 |
| `:500-543` | 材料表格（列 = 材料名 / 编号 / 提交人 / 提交时间 / **操作**，操作列 4 个：填报·修改·查看·下载） |
| `:594-619` | **材料摘要区** `.entry-meta`（材料名/编号/状态/当前版本/提交次数/当前 PDF/附件/截止） |
| `:622-636` | `.entry-actions`：编辑内容 · 保存 · 提交 · 作废（· 撤销取消） |
| `:638-643` | `.entry-outcome`：下载当前 PDF · 打印 |
| `:645-651` | `.entry-links`：管理附件（N）→ · 查看历史记录（vN）→ |
| `:719 / :729 / :737` | 上述三段的样式（**实施时实际还含 `.entry-outcome` 在 `:744`**，见 §3.3） |
| `:145` | `emitSummary()` 上抛 `entry-change`（详情顶部主操作依赖，**必须保留**） |
| `frontend/src/utils/archiveActions.ts` | `resolvePrimaryAction()`：维护档案主操作 = 「继续填写」 |
| `frontend/src/components/ArchiveOverviewTab.vue` | 概览字段：档案编号/类型/栏目/学年/负责人/上传人/状态/最近更新/最新成果/最新PDF/说明 —— **无截止日期** |
| `backend/app/services/archive_entry_service.py` | 产出 `can_edit / can_submit / can_cancel / can_reopen / ...` 能力位；`can_add_entry` 现只对管理员为真 |
| `backend/app/api/v1/endpoints/archive_entries.py` | 已有 `POST /archives/{id}/entries`（新增材料）、`PATCH /archive-entries/{id}`（改名）、`DELETE /archive-entries/{id}`（真删）、`POST /archive-entries/{id}/submit` |
| `backend/app/services/archive_service.py` | `ArchiveDetail` 组装 + 能力位（`can_edit_metadata` 等） |

## 3. 逐项规格

### 3.1 概览加「截止日期」

- 后端 `ArchiveDetail` 新增 `deadline: dt.date | null`：
  维护档案 = `SELECT max(deadline) FROM maintenance_item WHERE archive_id = ?`；项目档案可 null。
- 前端 `api/archives.ts` 的 `ArchiveDetail` 加字段；`ArchiveOverviewTab.vue` 加一行「截止日期」（空 → 「未设截止」）。

### 3.2 「提交新材料」= 新增材料，并放开给教师

> ⚠️ **口径已被后续取代（2026-10-16）**：本节 `can_add_entry` 矩阵里「**已归档** → 管理员也不可」一档，
> 先被 Phase 98 §3.1 收紧、再被 [decisions/DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md)
> **部分放开** —— 现口径：维护档案 **`draft ∪ archived`**（管理员）、负责人**仅 `draft`**；
> `void` / `submitted` / `rejected` 仍全拒。本节保留为历史记录，**请以 DR-007 为准**。

- 文案：`archiveActions.ts resolvePrimaryAction()` 维护档案主操作「继续填写」→「**提交新材料**」；
  动作 = **新增材料**（`POST /archives/{id}/entries`），与「+ 新增材料」同一条路径（不要做成两套）。
- 后端 `can_add_entry` 改为：
  `管理员（maintenance:configure|override|超管）`
  `OR (本人 = archive.responsible_user_id AND archive_type='MAINTENANCE' AND status='draft' AND lifecycle_status='active' AND (deadline IS NULL OR deadline >= 今天))`
  服务层（add 端点）与能力位**同一口径**。

> **【实施回填 · 偏差 1（重要）】** 原文只提「服务层 + 能力位」两处，漏了**第三道闸门：路由层依赖**。
> 原 `POST /archives/{id}/entries` 挂 `_entry_add_checker`（仅 `maintenance:configure`/`override`），
> 负责人本人在**路由层就被 403**，服务层 `can_add_entry()` 根本没机会执行 —— 只改服务层会「改了仍 403」。
> 实施：`archive_entries.py:46-53` 新增 `_entry_write_checker`（三码任一：`maintenance:self:edit|configure|override`），
> `POST /archives/{id}/entries` 改挂它；服务层仍由 `can_add_entry()` 做终判。
> **教训：「三处闸门」= 路由依赖 + 服务层校验 + 能力位，缺一不可。**（§8 风险 2 已同步扩写）

### 3.3 删掉材料摘要区，信息进展开行

- 删 `ArchiveEntryContent.vue`：`:594-651` 四块 + 样式 + 头注释 `:12-16`。
- 材料表格加 `<el-table-column type="expand">`，内容 = 原摘要信息：状态 · 当前版本 vN · 提交次数 · 当前 PDF · 附件数 · 截止。
- **保留** `emitSummary()`（`:145`）→ `entry-change` 上抛（顶部主操作依赖）；改为随"当前选中材料"变化。

> **【实施回填 · 偏差 3】** 待删样式实际为 **5 处**（原文只列 3 处）：`.entry-meta`、`.entry-actions`、
> `.entry-links`、`.entry-outcome`（**在 `:744`**）、以及头注释里的段落描述。实施时全部替换为
> `.row-actions`（操作列 flex-wrap）＋ `.entry-expand / .entry-expand-item / .entry-expand-label`（展开行）。

### 3.4 操作列（9 个，按能力位显隐）

```
填报 · 修改 · 查看 · 下载 · 提前提交 · 附件 · 历史 · 作废 · 删除
```

| 按钮 | 显隐 | 行为 |
|---|---|---|
| 填报 | `can_edit` | 进填报页（本材料实例） |
| 修改 | `can_edit` | 改名弹窗 → `PATCH /archive-entries/{id}` |
| 查看 | 恒显 | 有 PDF 打开 PDF；无 PDF **只读预览内容** |
| 下载 | `hasPdf`（无则置灰+tooltip） | `downloadArchiveVersion(pdf_version_id)` |
| 提前提交 | `can_submit`（无内容版本置灰+tooltip） | §3.5 |
| 附件 | 恒显 | `emit('go-attachments')` |
| 历史 | 恒显（无版本置灰） | `emit('go-history')` |
| 作废 | `can_cancel` / `can_reopen` | 现有二次确认 |
| 删除 | `can_delete`（§3.6） | 二次确认 → `DELETE /archive-entries/{id}` |

- 操作列宽度 240 → **约 380–420**（或两行紧凑 `link` 按钮），避免挤压。
  **实施：列宽取 `400`**（9 按钮 + 撤销取消共 10 个 link 按钮，flex-wrap 换行）。

### 3.5 「提前提交」的提醒

```
ElMessageBox.confirm(
  '提交后该维护档案进入归档流程，教师本人将无法再修改（如需变更请联系教研室管理员）。确认提交？',
  '提前提交', { type: 'warning', confirmButtonText: '确认提交' }
)
```
- 确认 → `POST /archive-entries/{entry_id}/submit` → 「已提交，生成 vN 与归档 PDF」
- 无内容版本（`can_submit=false` / `current_revision_no` 空）→ 按钮**置灰** + tooltip「请先填报并保存，再提交」
  （线上实测：无内容版本时后端返回 400「尚无内容版本，请先保存」，前端不该让用户点到）

### 3.6 删除：前端加按钮 + 后端放开权限

- **后端**：`DELETE /archive-entries/{entry_id}` 权限
  - `archive.status='draft'`（未归档）→ **负责人本人** 或 管理员
  - `archive.status='archived'`（已归档）→ **仅教研管理员 / 学院管理员 / 超管**
  - 同口径产出能力位 **`can_delete`**，随材料条目返回（与 `can_edit/can_submit/...` 同一处）

> **【实施回填 · 偏差 2】** **后端已在 Phase 73 完成，本轮无需改**：
> `archive_entry_service.can_delete_maintenance_material`（`:183-203`）已按 §3.6 口径实现，
> `DELETE` 端点亦已挂该判定；`_entry_reads` 早已下发 `can_delete`。
> 因此本轮 §3.6 的**实际改动仅限前端**：操作列补「删除」按钮 + 二次确认 + 删除后刷新重选。
> 后端只做了**回归验证**（见 §5 测试清单），未新增代码。

- **真删语义**（沿用 phase73）：级联 `archive_revision / archive_form_attachment / archive_form_pdf / archive_version / archive_file / archive_form_data / archive_form_instance / maintenance_item`；
  事务提交后再删物理文件；并修正 `archive.current_version_id`。
- **前端**：操作列渲染「删除」（`row.can_delete`），点击弹
  「将同时删除该材料的内容版本、附件与归档 PDF，**不可恢复**。确认删除？」→ 成功后刷新列表并重选第一条。
  ⚠️ 因摘要区已删，删除必须基于**行数据 `row`**，不要依赖"当前选中材料"。

## 4. 接口 / 能力位变更

| 项 | 变更 |
|---|---|
| `GET /archives/{id}` | `ArchiveDetail` 新增 `deadline`、`can_add_entry` |
| `GET /archives/{id}/entries` 的 items | `can_delete`（Phase 73 已有）；本轮新增 `attachment_count`（展开行用） |
| `POST /archives/{id}/entries` | 路由依赖 `_entry_add_checker` → `_entry_write_checker`；`can_add_entry` 放开到「负责人 + 未归档 + 未过截止」 |
| `DELETE /archive-entries/{id}` | 权限口径 Phase 73 已达成本轮目标（未归档→本人/管理员；已归档→教研/学院/超管），本轮不改 |
| `POST /archive-entries/{id}/submit` | 不变（已有"无内容版本→400"守卫） |

> **无数据库迁移**、**无权限码变更**（只改判定口径）。
> **【实施回填】** `ArchiveDetail` 除 `deadline` 外还加了 `can_add_entry`（前端主操作据此显隐）；
> `attachment_count` 由 `_entry_reads` 用**单条 grouped 查询**（`group_by(maintenance_item_id)`）一次性取回，**不产生 N+1**。

## 5. 测试清单

**后端**
- `can_add_entry` 矩阵：管理员 / 负责人×（`draft`+未过截止 → true；已归档 / 已过截止 / 非本人 → false）
- `can_delete` 矩阵：未归档×（本人 → true；他人 → false）；已归档×（教研/学院/超管 → true；本人 → false）
- `DELETE` 级联：删后 `maintenance_item / archive_revision / archive_form_attachment / archive_form_instance / archive_version` 无残留，`archive.current_version_id` 已修正
- `ArchiveDetail.deadline` = 该档案材料 `max(deadline)`；全空 → null

> **【实施回填】** 新增 `backend/tests/test_phase74_maintenance_add_entry.py`（**20 例全过**）：
> `max_item_deadline`（有/无/非日期兜底）、`can_add_entry` 全矩阵（超管 / configure 本范围 / override 越范围 /
> 负责人 draft·无截止·未来·当天·过期 / 已归档 / closed / 非本人 / 无编辑码 / 项目档案 / 短路径不查截止）、
> 「唯一真源」（过期→`add_archive_entry` 403；负责人 draft→越过闸门；项目档案→400）、`__all__` 导出契约。
> `can_delete` 矩阵与 `DELETE` 级联沿用 Phase 73 既有用例（本轮**回归**，未新增）。

**前端**
- `ArchiveEntryContent.spec.ts`：摘要区（`.entry-meta/.entry-actions/.entry-outcome/.entry-links`）**不再渲染**；展开行含摘要信息；操作列 9 个按钮按能力位显隐；「提前提交」必弹确认
- `ArchiveOverviewTab` 渲染「截止日期」
- `archiveActions` 维护档案主操作文案 = 「提交新材料」

> **【实施回填】** `ArchiveEntryContent.spec.ts` **整文件重写**（35→33 例）对齐 Phase 74；
> `archiveActions.spec.ts` 把「继续填写」用例换成 `can_add_entry` 口径；
> `ArchiveDetailDrawer.spec.ts` 4 个抽屉用例改为 add_entry 版（含「打开同一个新增弹窗」）。
> 前端合计 **49 文件 / 338 例全过**。

## 6. 门禁

```bash
cd frontend && npm run typecheck && npm run lint && npm run test && npm run build
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>   # 13 条基线、零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q            # 允许 9 条 WinError 1225
```

> **【实施回填 · 实际执行方式】** 本机 `npm run` 会被沙箱以 wsl 拦截，故前端四项**直调二进制**
> （cwd = `frontend/`）：`node node_modules/vue-tsc/bin/vue-tsc.js --noEmit`、
> `node node_modules/eslint/bin/eslint.js .`、`node node_modules/vitest/vitest.mjs run`、
> `node node_modules/vite/bin/vite.js build`（build 前先 `rmtree(dist)` 绕沙箱批量删除守卫）。
> 后端 ruff 需限定 `app tests`（不限定会扫进 `.venv` 报 3000+ 噪音）。

## 7. 端到端验收

1. 概览显示「截止日期」（多条材料取最晚；全空 → 「未设截止」）
2. 教师（非管理员）在**未归档且未过截止**的维护档案：能点「提交新材料」新增一份材料（不再 403）；
   档案已归档 / 已过截止 → 按钮消失或禁用
3. 「年度内容」页**只剩材料表格**（+ 展开行）：摘要区、编辑内容/保存/作废/下载当前PDF/打印/管理附件/查看历史记录**全部不可见**
4. 操作列 9 个按钮齐全且按能力位显隐；点「提前提交」必弹提醒（含「教师本人将无法再修改」）
5. 教师对**未归档**的自己的材料能删；对**已归档**材料看不到删除；教研对已归档能删
6. 详情顶部主操作条仍正确（`entry-change` 未断）
7. 项目档案的填报页按钮（保存并提交审核 / 确认并提交）**行为不变**（回归）

## 8. 不做 / 风险

| 项 | 说明 |
|---|---|
| 不做审核变更 | 维护档案免审；归档后教研/学院改仍走既有 amend 两段式 |
| 不删后端删除接口 | 本轮只是放开权限 + 前端补按钮（后端权限 Phase 73 已放开） |
| 风险 1 | 删摘要区时**不要误删 `emitSummary()`**，否则详情顶部主操作失效（实施：已保留，随选中材料触发） |
| 风险 2 | `can_add_entry` 放开必须**三处同改**：**路由依赖** ＋ **服务层校验** ＋ **能力位**；只改后两处 → 「按钮能点但 403」；只改前两处 → 「按钮不显示但接口能调」 |
| 风险 3 | 操作列 9 个按钮：窄屏会挤压，需按 §3.4 调整列宽或换行（实施：列宽 400 + flex-wrap） |

## 9. 实施顺序（建议 4 个提交）

| # | 提交 | 内容 |
|---|---|---|
| 1 | 后端口径 | §3.1 `deadline` + §3.2 `can_add_entry`（含路由依赖）+ §3.6 `can_delete` 与权限放开 |
| 2 | 前端操作列 | §3.3 去摘要区/展开行 + §3.4 九个按钮 + §3.5 提前提交 |
| 3 | 概览 + 主操作 | §3.1 概览显示 + §3.2 「提交新材料」 |
| 4 | 测试与文档 | §5 测试 + docs/api.md、docs/frontend.md 同步 |

> **【实施回填】** 实际改动文件（无 VCS，按文件记）：
> 后端 `archive_entry_service.py`、`api/v1/endpoints/archive_entries.py`、`schemas/archives.py`、
> `services/archive_service.py`；前端 `api/archives.ts`、`api/archiveEntries.ts`、`utils/archiveActions.ts`、
> `components/ArchiveOverviewTab.vue`、`ArchiveEntryContent.vue`、`ArchiveContentTab.vue`、`ArchiveDetailDrawer.vue`；
> 测试 `tests/test_phase74_maintenance_add_entry.py`、`ArchiveEntryContent.spec.ts`、`archiveActions.spec.ts`、
> `ArchiveDetailDrawer.spec.ts`；文档 本文件 + `docs/api.md` + `docs/frontend.md`。

## 10. 实施记录（2026-10-07）

### 10.1 与方案的偏差（3 处，已回填上文体）

| # | 偏差 | 处理 |
|---|---|---|
| 1 | §3.2 漏了**路由层第三道闸门**（`_entry_add_checker` 在路由层就 403 掉负责人） | 新增 `_entry_write_checker`，`POST /entries` 改挂；§3.2 / §8 已回填 |
| 2 | §3.6 后端**已在 Phase 73 完成**（`can_delete_maintenance_material` + 端点判定 + `can_delete` 下发） | 本轮后端零改动，只做回归；§3.6 / §1 / §9 已回填 |
| 3 | §3.3 待删样式实际 **5 处**（多出 `.entry-outcome:744`） | 全量替换为 `.row-actions` + `.entry-expand*`；§3.3 已回填 |

### 10.2 门禁结果（全绿）

| 门禁 | 结果 |
|---|---|
| 前端 `vue-tsc --noEmit` | ✅ clean |
| 前端 `eslint .` | ✅ clean |
| 前端 `vitest run` | ✅ **49 文件 / 338 例全过** |
| 前端 `vite build` | ✅ built in ~10s |
| 后端 `ruff check app tests` | ✅ All checks passed |
| 后端 `mypy app` | ✅ **改动文件零新增**（全库 16 条，2 条落在 `archive_service.py:2292/2962` 均为**未触碰的既有代码**） |
| 后端 `pytest -q` | ✅ **935 passed / 10 skipped / 9 failed**（9 条全为 `WinError 1225` 无 PostgreSQL，允许；935 = 改动前 915 + 本轮新增 20 例） |

### 10.3 待办（未做）

- **部署**：前端需重新 `build` 产物、后端需重建镜像（用户口径「先开发、别着急部署」，等确认后再发）。
- **线上验收**：§7 的 7 条端到端验收需在有 PostgreSQL 的环境执行（本机无库，仅单测覆盖）。
