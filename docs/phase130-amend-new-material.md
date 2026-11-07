# Phase 130 · 归档后修改：**本轮新增材料** = 视为修改（可直接删 / 放弃即撤）

- 状态：**已实施 · 门禁全绿 · 未部署**
- 触发：**2026-10-16 用户裁决**（四句话需求）+ 三处**已实测**的根因
- 规则落档：[decisions/DR-009](decisions/DR-009-amend-new-material.md)（**本文 = 现场**，DR = **规则**）
- 迁移：`0058_material_amend_round`（`Revises: 0057_review_amend_discard`）
- 铁律：先文档后代码；改源码走**文本级精确锚点** + `count == 1`；改完换进程复核行尾；**不部署**

---

## 0. 一句话

归档后「修改中」的**本轮新增材料**（这一轮修改里新建的那些）**= 视为修改**：
**可以直接删**（不经审核）、**放弃修改就撤掉**（硬删、不保留）。
同时把「**建材料**」也拉进「修改中」，并给「**放弃修改**」补上它一直被声称拥有、其实没有的那一半
（**回滚本轮改过的内容**）。老材料（`amend_round_id IS NULL`）**行为逐字不变**。

---

## 1. 用户裁决（四句话）与落点

| # | 用户原话 | 落点 |
|---|---|---|
| ① | 本次新增的材料 → **能自由删** | §A3「矩阵**之前**的一条前置放行」→ `draft_direct` |
| ② | 原本就有的老材料 → **不能自由删** | `amend_round_id IS NULL` **恒不命中** ⇒ Phase 97 矩阵逐档不变 |
| ③ | 新增材料 = **视为修改** | §A2「建材料」进「修改中」+ 材料登记本轮 |
| ④ | 取消修改 → 新增的**不保留** | §A4 放弃修改**硬删**本轮新增 |
| ⑤（补） | 「放弃修改」不回滚内容（bug） | §A4b 回滚本轮**改过内容**到本轮开始前 |

---

## 2. 三处根因（**已实测**，不是推断）

| # | 现象 | 位置 / 实测证据 |
|---|---|---|
| ① | **「建材料」不进「修改中」** | `_ensure_amend_draft_started`（`archive_entry_service.py:2233`）只被「保存表格内容 / 删除材料」触发；`add_archive_entry` / `upload_archive_entry_with_file` **都没调** → 新建材料**不属于任何一轮** ⇒ ①②③④**一条都做不到** |
| ② | **「放弃修改」不回滚内容** | `docs/phase102-maintenance-delete-and-amend-workflow.md` §4.2 / §4.3 / §6 三处白纸黑字写「**恢复修改前内容**」；实现只做了「还原本轮**待删**材料 / 待删文件版本」 |
| ③ | **「放弃修改」≈ 只把按钮变回去** | 实测 `archive_revision.change_type='restore'` **0 条** —— 历史上**从未**回滚过内容；`_settle_amend_products(settle=False)` 之外没有第二段 |

> **为什么 ②③ 一直没被发现**：Phase 102 的测试**恰好只覆盖了做了的那半**（待删还原）。
> 口径写着、测试绿着、行为缺着 —— 最坏的一种组合（见 DR-009「理由」段）。

---

## 3. 改了什么（按 § 标签）

### §A1 · 迁移 0058：新列 `amend_round_id`

`maintenance_item.amend_round_id BIGINT NULL` —— 语义 =「**这份材料是在哪一轮『归档后修改』里新建的**」，
值指向 `review_record.id`（本轮 `action='amend_draft'` 的锚点），**刻意不带 FK**
（与 `archive.prev_status` 同款的弱引用惯例：锚点记录被清理时**不得挡住材料行**）。

**存量回填：全部 NULL** ⇒ 老材料行为逐字不变；**无回填、无清理**。
落点：`backend/migrations/versions/0058_material_amend_round.py` + `app/models/maintenance.py`。

### §A2 · 「建材料 = 视为修改」（把建材料拉进「修改中」）

新增 `_mark_new_material_amend_round`（`archive_entry_service.py:2294`）—— **`amend_round_id` 的唯一写入入口**
（DR-009 不变式 1，源码守卫 `test_i_amend_round_single_writer_invariant`）：

- 只在档案**已归档**（`archived` / `void`）时做；未归档 → no-op（`amend_round_id` 保持 `NULL`）；
- 复用 `_ensure_amend_draft_started`（**幂等**：`review_kind` 非空即不重复写锚点）——
  与 `form_service.save_draft` 的 `archived_amend` 判据（Phase 54）**同一条规则**；
- `item.amend_round_id = await current_amend_round_id(...)` 取**当时的**本轮 id。

**两个调用点**（源码守卫 `test_i_two_material_entrypoints_both_mark_round`）：
`add_archive_entry`（`archive_entry_service.py:1499`）与
`upload_archive_entry_with_file`（**仅新建分支**，`:5880`）。

### §A3 · 删除判据：矩阵**之前**的一条前置放行

新增轮次判据 `current_amend_round_id(session, archive)`（`:2267`）—— **严格判据**：
**仅** `review_kind=ARCHIVE_AMEND_DRAFT` 时返回「最近一条 `review_record(action='amend_draft').id`」，
否则 `None`（提交审核后 / 本轮已结束 → 「最近一条」属于**上一轮**，拿它当当前轮会让
**已经进过归档产物**的材料被误判成本轮新增而放行直删）。

`material_delete_mode`（`:375`）新增**可选入参** `current_amend_round_id`
（本函数是**纯函数、不查库** —— 由调用方算好传入，照 `member_confirmed` 的现成先例），
并在 `ARCHIVED → REVIEW` **之前**插一条：

```python
if (current_amend_round_id is not None and item is not None
        and getattr(item, "amend_round_id", None) is not None
        and int(item.amend_round_id) == int(current_amend_round_id)):
    return MATERIAL_DELETE_DRAFT_DIRECT
```

⇒ **矩阵各档一个字不改**（超管 / 本院学院直删、教研审核、负责人约束、`member_confirmed` 全保持），
老材料 `NULL` 恒不命中。**透传链**（**同源传参**，DR-009 不变式 3 —— 否则会出现
「按钮显示直接删、后端却登记待删」的分叉）：`can_delete_maintenance_material`（`:473`）、
`_delete_capability`（`:582`）、`delete_mode_for_entry`（`:609`）、
`delete_maintenance_material`（`:2130`）、`_entry_reads`（`:3306`）。

### §A4 · 放弃修改 → 撤本轮新增（硬删）

新增 `discard_amend_new_materials`（`:2553`）—— 认 `amend_round_id == 当前轮锚点`，
逐条 `_hard_delete_material`（审计 `amend_discard_new_material`）。

- **硬删而非软删**：本轮新增**从没进过归档产物**，软删（`cancelled`）只会在材料清单多出「已作废」行，
  比「回到本轮之前的样子」更乱；
- 与 `restore_amend_pending_materials`（还原**待删**）是**两条独立的链**（认的标签不同：
  那条认 `prev_status`，这条认 `amend_round_id`）；
- **必须在清 `review_kind` 之前调用** —— 否则取不到本轮锚点，一条都不撤；
- 单条失败**不回滚整体**（与 `purge_amend_cancelled_materials` 同口径）。

### §A4b · 放弃修改 → 回滚本轮**改过内容**（兑现 Phase 102 口径）

新增 `rollback_amend_entry_contents`（`:2631`），**复用既有三步、不新造机制**：

1. `form_service._archive_review_scope_start` 取**本轮起点**（三级回落：amend_draft 锚点 → `archived_at`
   → 最新 `archive_version`，既有作用域判据，不新造真源）；
2. 对每份「本轮之前就存在、且本轮改过」的材料，取其**本轮开始前**的最后一条
   `archive_revision`（`created_at < scope_start`，按 `revision_no` 倒序取 1）；
3. `_write_entry_data` 写回 `content_json` → `_apply_attachment_manifest` 回滚附件软删状态 →
   `record_entry_revision(change_type='restore', note="放弃修改：恢复 vN", generate_pdf=False)`
   —— 与用户手动「回退」（`restore_entry_revision`）**三步同源**（不再重复走那道材料级权限闸，
   本动作的权限已由 `can_discard_amend` 在入口把关）。

**两条链的挂点**：`archive_service._settle_amend_products(settle=False)`
（`archive_service.py:3048-3082`）在原有「待删还原」之后**串上** §A4 + §A4b，
`sync_detail` 新增两个计数键：`entries_discarded` / `entries_content_rolled_back`。

**「审核退回」只做①**（不撤新增、不回滚）：退回时 `review_kind=ARCHIVE_AMEND` ⇒ 取不到本轮锚点
⇒ §A4 / §A4b **天然跳过**（保守，且这是退回的语义：材料留待申请人接着改）。

### §A5 · 前端把「修改中」**显式化**（不再是一种隐藏状态）

`archive.review_kind === 'ARCHIVE_AMEND_DRAFT'` 此前**只在详情抽屉里驱动一个按钮**，
tag / 列表 / 概览卡片**都不显示** —— 全库其实已有若干档案处于「**隐藏的修改中**」。
§A2 让更多档案进来后，不显式化就是**静默状态变更**（违背《当前口径》§0.1），故统一标注：

- `utils/archiveStatus.ts` 新增 `isAmendDraft` / `archiveStatusTextWithAmend` / `archiveStatusTagWithAmend`
  （文案 `已归档 · 修改中`；色 `warning` —— 与「审核中」同色系，**不冒充纯成功态**）；
- `review_kind` 由后端下发，经 `ArchiveDetailDrawer` → `ArchiveContentTab` → `ArchiveEntryContent`
  **逐层 prop 透传**（前端不另查）；
- 消费点：详情抽屉 tag / 列表状态列（`ArchivesView.vue`）/ 概览卡片（`ArchiveOverviewTab.vue`）；
- 材料清单顶部加提示条「**本档案有未提交的修改**」（`v-if="amendPending"`，读 `reviewKind`）。

### §B1 · 材料清单：**一个入口、两种建材料方式**

Phase 88 §2.4 起是「按档案形态切换**主按钮文案**」（`hasForm===false` → 「上传文件」），
Phase 121 又按形态把两个入口**分叉**。本批**合并**为一个 `+ 新增材料 ▾` 下拉：

| 下拉项 | 可见条件 | 走哪条链 |
|---|---|---|
| 新建空白材料（绑表） | **仅**有表档案（`v-if="!attachmentOnly"`） | `openAdd()` → `POST /archives/{id}/entries` |
| 上传文件建材料 | **恒在**（有表档案里也保留） | `onUploadMaterial` → `entries/upload` |

⇒ **能力不丢**：`hasForm===false` 的档案也能「上传文件建材料」；有表档案同样保留上传入口
（后端对已归档也放行，见 DR-007 / DR-009）。上传链**没有被新写** —— 只是触发方式换成下拉项。
（新增 `onAddMaterialCommand(command)` 分发器 + `clickMaterialUploadInput()`；下拉懒渲染，
故单测直接调分发器。）

### §B2 · 填报页：两条通道**都**带「任务附件」

Phase 121 让档案通道返回 `fields`（把系统附加的「**任务附件**」整块剔除），于是填报页在档案通道下
**没有任务附件入口**。但两条通道**共用**同一个 `attachments` 列表与同一条上传 / 下载链
（`listFormAttachments(instanceId)` / `onUploadAttachment`），「材料清单」与「任务附件」是**互补**入口、
不是互斥 ⇒ 本批恢复：`attachmentSections` 恒以「任务附件」打头。

⚠️ **原表 `attachment` 字段必须保留**（附页 / 教学任务书原件 / 成果鉴定书…那 6 个）——
它们是**原表结构**，不是冗余。

### §C · 必须新增的断言（正反成对）

**后端**（`backend/tests/test_phase130_amend_new_material.py`，18 例；`test_phase130_migration_structure.py`，4 例）：

| 断言 | 用例 |
|---|---|
| a｜本轮新增 → `draft_direct` | `test_a_new_material_deletable_directly`（+ 反向 `test_a2_without_round_param_falls_back_to_review`） |
| b｜老材料（NULL）行为不变 | `test_b_legacy_material_still_review` / `test_b2_college_and_super_unchanged` |
| c｜轮次判据只在「修改中」有效 | `test_c_round_id_none_unless_in_amend_draft` / `test_c2_next_round_means_review_again` |
| d｜放弃修改撤新增 / 退回不撤 / 三链并存 | `test_d_discard_removes_new_materials` / `test_d2_reject_does_not_discard` / `test_d3_discard_chain_keeps_restore_and_adds_discard` |
| d｜回滚内容（正 / 反 / 退回不回滚） | `test_d4_discard_rolls_back_amended_content` / `test_d4b_untouched_material_not_rolled_back` / `test_d5_reject_does_not_roll_back` |
| e｜建材料 = 视为修改（进修改中 + 落锚点） | `test_e_new_material_enters_amend_and_records_round` |
| f｜未归档档案不触发（反向） | `test_f_draft_archive_does_not_touch_amend` |
| i｜源码守卫（判据位置 / 单写入口 / 两入口都登记 / 列已声明） | `test_i_delete_judgement_present_and_ordered` / `test_i_amend_round_single_writer_invariant` / `test_i_two_material_entrypoints_both_mark_round` / `test_i_amend_round_id_column_declared` |
| 迁移结构（离线假 `op`） | `test_revision_chain_points_at_0057` / `test_upgrade_adds_only_the_new_column` / `test_downgrade_drops_exactly_that_column` / `test_column_matches_orm_and_has_no_fk` |

**前端**（`frontend/src/phase130AmendNewMaterial.spec.ts` 新 11 例 + 4 个既有 spec 改写）：

- §A5：文案 / 色值 / 抽屉 tag / 列表状态列 / 概览卡片 tag / 材料清单顶部提示条（读 `review_kind`）；
- §B1：`下拉两项都在`（**有表档案下两种建材料入口都存在** —— 反向钉，谁再砍谁红）/ 「新建空白材料」项仅无表隐藏 / 上传链没被新写；
- §B2：`attachmentSections 恒以「任务附件」打头` / 原表 `attachment` 字段仍保留；
- 旧 spec 翻转：`phase88AttachmentOnlyMaterial.spec.ts`（两入口都在）、
  `phase121AttachmentEntrySplit.spec.ts`（「任务附件」**两条通道都在**）、
  `phase98MaterialIntegrity.spec.ts`（读合并下拉）、`ArchiveEntryContent.spec.ts`（调分发器）。

---

## 4. 文件清单

**后端（写路径）**

| 文件 | 改动 |
|---|---|
| `migrations/versions/0058_material_amend_round.py` | 新迁移（加列 / 删列） |
| `app/models/maintenance.py` | `MaintenanceItem.amend_round_id` 列声明 |
| `app/services/archive_entry_service.py` | §A2 唯一写入口 + §A3 前置放行与 5 处同源透传 + §A4 `discard_amend_new_materials` + §A4b `rollback_amend_entry_contents` |
| `app/services/archive_service.py` | `_settle_amend_products(settle=False)` 串两条新链 + `sync_detail` 两键 |

**前端**

| 文件 | 改动 |
|---|---|
| `components/ArchiveEntryContent.vue` | §B1 合并下拉（`+ 新增材料 ▾`）+ §A5 提示条 + 分发器 |
| `components/ArchiveContentTab.vue` / `components/ArchiveDetailDrawer.vue` | `reviewKind` 逐层透传 |
| `components/ArchiveOverviewTab.vue` / `views/ArchivesView.vue` | §A5 状态 tag / 文案读 `review_kind` |
| `views/FormFillView.vue` | §B2 两条通道都带「任务附件」 |
| `utils/archiveStatus.ts` | §A5 三个新函数 |

**测试**：后端 2 新（22 例）+ 4 个既有文件扩桩（`test_phase78` / `test_phase81` / `test_phase102` / `test_phase126`）；
前端 1 新 + 4 个既有 spec 改写。

**文档**：`decisions/DR-009-amend-new-material.md`（新）、`decisions/README.md`、`docs/README.md`、
`docs/api.md`（§Phase 97 增量段加前置放行说明）、`docs/frontend.md`（Phase 88/92 两处加取代指针）、
`docs/当前口径.md`、`phase102-maintenance-delete-and-amend-workflow.md`、`phase88-material-instance-link.md`。

---

## 5. 口径增量（**已并入**，不是待办）

- `docs/当前口径.md` §1：加「**本轮新增材料可直接删**（DR-009）」前置放行说明；
- `docs/当前口径.md` §2.1：加「**建材料 = 视为修改**」；
- `docs/当前口径.md` **新增 §2.2**「『放弃修改』到底做什么（三步齐全表）」；
- `docs/api.md`：`material_delete_mode` 段加「Phase 130 前置放行」；
- `docs/phase102-…md` §4.2 / §4.3 / §6：三处「恢复修改前内容」**就地加指针**（原文不改写）；
- `docs/phase88-material-instance-link.md` §2.4：加 Phase 121 / Phase 130 §B1 取代指针。

> **端点计数**：Phase 130 **不新增端点**（只改服务层判据 + 加一列）—— §3 表**仍为 266**。

---

## 6. 门禁实值（收口前新鲜实跑）

| 项 | 实值 |
|---|---|
| `ruff check app` | **All checks passed!** |
| `mypy app` | **14 errors / 5 files（checked 134）** = 基线，**零新增**（其一 `archive_entry_service.py:3501` 落在**既有行**，不在本批 diff 区间） |
| `pytest`（全量） | **9 failed / 2178 passed / 10 skipped**（基线 9 failed / 2156 passed ⇒ **+22**）；9 条失败**全是 `ConnectionRefused`**（本机无 PostgreSQL，与基线同一失败集） |
| `coverage_delta` | covered **11846 → 13022（+1176）**、pct **60.91% → 65.58%**；**变化文件无负增长** |
| `vue-tsc --noEmit` | **0** |
| `eslint .` | **0 error / 3 warning**（= 基线，全在 `ArchiveOverviewTab.vue` 的**既有**未使用变量行，非本批 diff） |
| `vitest run` | **83 files · 786 passed** |
| `vite build` | ✓ **2453 modules · 12.86s**（入口 `index-BQPHHHhO.js`） |
| 行尾 / BOM | 本批**新增/改写**文件 **LF / 无 BOM**；三份**固有 CRLF+BOM** 文件（`docs/README.md` / `api.md` / `frontend.md`）**字节级补丁后行尾保持原状**（未归一成 LF） |

---

## 7. 明确**不动**的边界

- **Phase 97 删除矩阵本体**：各档**一个字不改**；本批只在矩阵**之前**加一条前置放行
  （矩阵每加一档都要重新评估与它的顺序 —— DR-009 不变式 4）；
- **`archive_revision.content_json` 的内容口径**：不碰（回滚是**写回旧版本内容**，不是改写快照逻辑）；
  Phase 129（DR-008）的归档件渲染口径不受影响；
- **存量数据**：`amend_round_id` 存量全 `NULL` ⇒ 老材料删除权 / 放弃修改待遇**逐字不变**；无回填、无清理；
- **「放弃修改」的权限**：仍由 `can_discard_amend()` 把关；
- **发起「申请修改」的显隐**：仍由 Phase 105 / 81 的口径决定；
- **前端工具栏 / 富文本**：与本批无关（Phase 127 / 131 的域）。

---

## 8. 登记项 / 未做

1. **未部署**（等授权）。部署注意：**Phase 129 / 130 / 131 是各不相同的产物**，各自成对发布。
2. **`amend_round_id` 无 FK** 是**有意**的（弱引用惯例）—— 若将来要加约束，须先评估
   `review_record` 清理策略（DR-009 不变式 1 的邻域）。
3. **同一份材料「既新增又被登记待删」**：两条链各自兜住，净效果 = **不保留**（已由
   `test_d_discard_removes_new_materials` 覆盖）；这是可接受的定义，不做额外的互斥判断。
4. **「修改中」的历史存量**：本批只把状态**显式化**，**不做**存量盘点 / 批量清理
   （那是运维动作，不在本批）。
5. **`docs/README.md` §三 索引未穷举**：`phase118b` / `phase122` / `phase123` 等**既有**文档
   本就不在该表内（Phase 130 的增量维护只补了自己的行 + 把计数改为**磁盘实值** 128 / DR 9）。
   索引穷举是**独立**的整理任务，见 §9。
6. **构建环境坑（本批实测）**：`frontend/dist` 被上一个进程留下**空目录锁**时，`vite build` 会卡在
   「rendering chunks」不动（本机实测 5 分钟无进展）；**换 `--outDir` 重跑即通**（本批 12.86s）。

---

## 9. 收口与提交

- **提交分 4 笔**（**逐路径** `git add`，**禁用 `git add -A`**）：① `feat(be)` 后端 + 迁移 + 两侧测试；
  ② `feat(fe)` 前端 + spec；③ `docs` 本文 + DR-009 + 索引 / 口径同步；④ `docs(memory)` 落点日志。
- **收口停下汇报、等确认，不擅自部署**。
