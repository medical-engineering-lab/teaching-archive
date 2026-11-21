> **Phase 191 状态：** 本文涉及的旧删除/代操作/草稿物理丢弃契约已被 Phase 191 取代。

# DR-009 · 归档后「修改中」的**本轮新增材料** = 视为修改：可直接删 + 放弃修改即撤销

> **结论已于 2026-10-16 由用户裁决**（四句话需求 + 两处已定案的 bug）。本文档是**落档**
> （把裁决写成一条可检索的规则），不是「提出方案」；现场与门禁实值见
> [`../phase130-amend-new-material.md`](../phase130-amend-new-material.md)。
>
> **为什么非落档不可**：本裁决**部分取代** Phase 102 起的口径 ——「归档后修改中的材料删除，
> 一律按 [`material_delete_mode`](../当前口径.md) 走审核（除超管 / 本院学院直删）」，
> 并给「放弃修改」**补上了它一直被声称拥有、其实没有的那一半**（回滚内容 + 撤新增）。
> 不落档，后人看到「已归档档案上的新材料被判 `draft_direct`」只会当成绕过审核的 bug 改回去。

## 结论

1. **「本轮新增材料」在归档后「修改中」期间 = 视为修改**，享受与「改内容」同等的两条待遇：
   - **可直接删**（不经审核）—— 需求①「本次新增的材料能自由删」；
   - **放弃修改即撤销**（硬删、不保留）—— 需求④「取消修改 → 新增的不保留」。
2. **判据是「材料属于哪一轮」**，不是「材料新旧」：
   - `maintenance_item.amend_round_id`（**Phase 130 §A1 新列**，`BIGINT NULL`，
     指向 `review_record.id`，**刻意不带 FK**）—— 语义 =「这份材料是在哪一轮『归档后修改』里新建的」；
   - **`amend_round_id IS NULL` = 老材料**（存量全部为 NULL，行为逐字不变）—— 需求②「老材料不能自由删」；
   - 「当前轮」由 `current_amend_round_id(session, archive)` 取：**仅在
     `review_kind=ARCHIVE_AMEND_DRAFT` 时**返回最近一条 `review_record(action='amend_draft').id`，
     否则 `None`（**严格判据**，见「不变式 2」）。
3. **「建材料 = 视为修改」**：已归档档案上「+ 新增材料」与「上传建材料」两条入口
   **都进入「修改中」**并把该材料登记到本轮（`_mark_new_material_amend_round`）——
   与 `form_service.save_draft` 的 `archived_amend`（Phase 54）**同一条规则**。需求③。
4. **删除矩阵只加一条「前置放行」，不改任何一档**（见「不适用」）：
   在 `material_delete_mode` 的 `ARCHIVED → REVIEW` **之前**插入
   「命中本轮 → `draft_direct`」，老材料（NULL）恒不命中 ⇒ Phase 97 矩阵逐档不变。
5. **「放弃修改」补全为三步**（`_settle_amend_products(settle=False)`）：
   - ① 还原本轮「待删」材料 / 待删文件版本（**Phase 102 原有**，不动）；
   - ② **撤掉本轮新增材料**（硬删）—— `discard_amend_new_materials`（Phase 130 §A4）；
   - ③ **回滚本轮改过内容**到本轮开始前 —— `rollback_amend_entry_contents`（Phase 130 §A4b）。
6. **「审核退回」不做 ②③**（只做 ①）：退回时 `review_kind=ARCHIVE_AMEND` ⇒ 取不到本轮锚点
   ⇒ 材料留待申请人继续改（保守，且这是退回的语义）。

## 适用范围

- **新列 / 迁移**：`maintenance_item.amend_round_id`（`backend/migrations/versions/0058_material_amend_round.py`）
  与模型 `app/models/maintenance.py` 的 `MaintenanceItem`。
- **轮次判据**：`archive_entry_service.current_amend_round_id` / `_mark_new_material_amend_round`。
- **删除判据**：`archive_entry_service.material_delete_mode`（+ 透传它的
  `can_delete_maintenance_material` / `_delete_capability` / `delete_mode_for_entry` /
  `delete_maintenance_material` / `_entry_reads`）。
- **建材料两入口**：`archive_entry_service.add_archive_entry`、
  `archive_entry_service.upload_archive_entry_with_file`（**仅新建分支**）。
- **放弃修改**：`archive_service.discard_amend_draft` → `_settle_amend_products(settle=False)`
  → `archive_entry_service.discard_amend_new_materials` /
  `archive_entry_service.rollback_amend_entry_contents`。
- **前端**：`components/ArchiveEntryContent.vue`（`+ 新增材料 ▾` 下拉两入口 + 「修改中」提示条）、
  `views/FormFillView.vue`（附件区块两条通道都带「任务附件」）、
  `utils/archiveStatus.ts`（`isAmendDraft` / `archiveStatusTextWithAmend` / `archiveStatusTagWithAmend`）、
  `components/ArchiveDetailDrawer.vue` / `components/ArchiveOverviewTab.vue` / `views/ArchivesView.vue`
  （状态 tag 读 `review_kind`）。

## 不适用

- **Phase 97 删除矩阵本身**：`material_delete_mode` 的既有各档（超管 / 本院学院直删、教研审核、
  负责人约束、`member_confirmed`）**一个字不改**。本 DR 只在矩阵**之前**加一条前置放行。
  越界后果：改动矩阵任一档 = 影响老材料删除权，**另开 DR**。
- **`archive_revision.content_json` 的内容口径**：本 DR **不碰**（回滚是**写回**旧版本内容，
  不是改写快照逻辑）；Phase 129（[DR-008](DR-008-archive-artifact-rendered-view.md)）的归档件渲染口径不受影响。
- **存量数据**：`amend_round_id` 存量**全为 NULL** ⇒ 老材料行为逐字不变；**无回填、无清理**。
- **`review_kind != ARCHIVE_AMEND_DRAFT` 的一切时刻**：提交审核（`ARCHIVE_AMEND`）后，
  「最近一条 `amend_draft`」属于**上一轮** —— 拿它当当前轮会让**已经进过归档产物**的材料
  被误判成「本轮新增」而放行直删。`current_amend_round_id` 的严格判据就是为此。
- **「放弃修改」的权限**：仍由 `can_discard_amend()`（修改中 + 本人是申请人）把关，本 DR 不改。
- **发起「申请修改」的显隐**：仍由 Phase 105 / 81 的口径决定，本 DR 不改。

## 依据（逐条可复核）

1. **用户四句话（2026-10-16 裁决）**：① 本次新增的材料能自由删；② 原本就有的老材料不能自由删；
   ③ 新增材料 = 视为修改；④ 取消修改 → 新增的不保留。
2. **两处根因（已实测）**：
   - 「建材料」此前**不进修改中** —— `_ensure_amend_draft_started` 只被「保存内容 / 删除」触发，
     新建材料不属于任何一轮 ⇒ ①②③④全都做不到（§A2 修）；
   - 「放弃修改」此前**只还原本轮待删**，文档却写着「恢复修改前内容」
     （`docs/phase102-maintenance-delete-and-amend-workflow.md` §4.2 / §4.3 / §6 三处）——
     **口径没兑现**（§A4b 补）；实测 `archive_revision.change_type='restore'` **0 条** = 从未回滚过。
3. **`material_delete_mode` 是纯函数（不查库）** —— 新增入参 `current_amend_round_id`
   由调用方算好传入（照 `member_confirmed` 的现成先例）；`_entry_reads` 与
   `delete_maintenance_material` **必须同源传参**，否则会出现
   「按钮显示直接删、后端却登记待删」的分叉。
4. **回滚复用既有三步**（不新造机制）：`_write_entry_data` + `_apply_attachment_manifest` +
   `record_entry_revision(change_type=CHANGE_RESTORE)` —— 与用户手动「回退」
   （`restore_entry_revision`）**同源**；作用域起点复用
   `form_service._archive_review_scope_start`（三级回落：amend_draft 锚点 → archived_at →
   最新 archive_version），不新造真源。

## 部分取代 / 推翻

| 被取代的口径 | 出处 | 处置 |
|---|---|---|
| 「归档后修改中删材料 → 一律按 `material_delete_mode` 走审核（超管 / 本院学院除外）」 | Phase 97 §3.1（[DR-002](DR-002-material-delete-owner-scope.md) 邻域）、`docs/phase102-maintenance-delete-and-amend-workflow.md` | **部分取代**：**本轮新增**（`amend_round_id` 非空且 = 当前轮）前置放行 `draft_direct`；**矩阵其余各档逐字不变**。测试：`Phase 191 已废止该锚点`（+ 反向 `backend/tests/test_phase130_amend_new_material.py::test_a2_without_round_param_falls_back_to_review`） |
| 「放弃修改 = 还原本轮待删（=『恢复修改前内容』）」 | `docs/phase102-maintenance-delete-and-amend-workflow.md` §4.2 / §4.3 / §6 | **补全**：口径本来就声称「恢复修改前内容」，实现只做了「待删还原」——本批**补上**「撤本轮新增」+「回滚本轮改过内容」。原文档正文**就地加指针、不改写**。测试：`backend/tests/test_phase130_amend_new_material.py::test_d4_discard_rolls_back_amended_content`（+ `::test_d4b_untouched_material_not_rolled_back` / `::test_d5_reject_does_not_roll_back`） |
| 「Phase 121：档案通道的填报页**不渲染**『任务附件』（材料清单才是唯一文件入口）」 | `docs/phase121-*.md`（若存在）/ `frontend/src/phase121AttachmentEntrySplit.spec.ts` | **已被 Phase 154 完全取代**（不再只是「部分取代」）：材料模型收敛为**两类**（在线表格材料 / 文件材料），填报页**不再有**「任务附件」section，档案通道与任务通道的填报页都只剩材料清单一条文件入口。测试：`frontend/src/phase121AttachmentEntrySplit.spec.ts::任务通道（`archive_id` 为空）同样没有附件区` ｜ `frontend/src/phase121AttachmentEntrySplit.spec.ts::FormFillView 不再有附件区块的任何实现` ｜ `frontend/src/phase121AttachmentEntrySplit.spec.ts::填报页不再从 API 层引附件函数` |
| 「Phase 121 / 88：两个建材料入口**按档案形态分叉**（『上传文件』只在仅附件档案出现）」 | `docs/phase88-material-instance-link.md` §2.4、`frontend/src/phase88AttachmentOnlyMaterial.spec.ts` | **部分取代**：两个入口**合并**为一个 `+ 新增材料 ▾` 下拉，两种档案形态都常驻（有表档案里也需要「上传文件建材料」——后端对已归档也放行，见 [DR-007](DR-007-admin-add-material-on-archived-archive.md)）。测试：`frontend/src/phase88AttachmentOnlyMaterial.spec.ts::下拉**两项都在**` |
| 「填报页的『任务附件』section 在**两条通道**都渲染」 | 本 DR 上文 + 副作用清单 | **已被 Phase 154 取代**：材料模型收敛后填报页不再存在「任务附件」这一节（见上一行）；「两条通道都保留」这句只对**同一份材料清单**成立。测试：`backend/tests/test_phase154_removed_attachment_routes.py::test_no_attachment_routes_anywhere` ｜ `frontend/src/phase130AmendNewMaterial.spec.ts::填报页不再出现「任务附件」与附件上传入口` |

> 本 DR **不推翻**其他任何 DR（DR-001 … DR-008 全部不受影响；DR-002 / DR-007 是与本 DR 最近的邻居）。
>
> **Phase 154 补记（2026-10-18）**：本 DR 的裁决（本轮新增可直删 / 放弃修改即撤销）**不受影响**；
> 但上文「任务附件」口径已被材料模型收敛取代 —— 填报页不再有「任务附件」section，
> 归档档案的文件入口统一为 `archive_form_attachment`（一份材料 = 一个文件）。
> 见 [`../phase154-file-material-downstream.md`](../phase154-file-material-downstream.md)。
> 守卫：`backend/tests/test_phase154_removed_attachment_routes.py::test_no_attachment_routes_anywhere`。

## 理由（为什么这个裁决是自洽的）

- **「新增」与「改动」在语义上同源**：本轮新增的材料**还没进过归档产物**，它与「改了一段内容」
  一样，都是「本轮相对归档态新增的东西」——所以它既能被自由撤销（④），也能被自由删除（①）。
  把它当老材料（要审核才能删）才是反常：用户刚刚点出来的东西，凭什么要等审核才能删掉。
- **判据必须落在「轮」上，不能落在「有没有 version」上**：老材料本轮若被改过也有新 version，
  但它**进过归档产物** ⇒ 不能自由删。`amend_round_id` 恰好表达「没进过」这一件事。
- **矩阵不动是硬约束**：删除是权限敏感域（DR-001 / DR-002 就在这里），改矩阵 = 影响全库老材料；
  一条**前置放行**能表达「本轮新增」而零副作用。
- **文档口径必须兑现或明写不兑现**：「恢复修改前内容」写在三处、实现却没有，是最坏的一种
  ——后人会照文档写测试然后发现测试是空的（Phase 102 的测试恰好只覆盖了做了的那半）。

## 副作用清单

| 用户动作 | 系统实际改动 |
|---|---|
| 已归档档案点「+ 新增材料」（有表） | 选下拉项「新建空白材料（绑表）」→ 建材料 + **档案进「修改中」** + 材料登记本轮（`amend_round_id`） |
| 已归档档案点「+ 新增材料 ▾」（无表档案） | 下拉**只有**「上传文件建材料」一项（无表可绑）→ 上传建材料 + 同样进「修改中」+ 登记本轮 |
| 已归档档案点「上传文件建材料」（有表档案） | **恢复可用**（Phase 121 曾砍掉；与后端唯一真源对齐） |
| 修改中删「本轮新增」材料 | **直接删**（`draft_direct`，不登记待删、不进审核） |
| 修改中删「老材料」 | **不变**：超管 / 本院学院直删；教研登记待删、进审核（Phase 97 矩阵） |
| 修改中点「放弃修改」 | ① 还原本轮待删；② **硬删本轮新增**；③ **本轮改过内容回滚到本轮开始前** + 落一条 `restore` 版本 |
| 审核退回（非放弃） | **只**还原本轮待删（①）；新增**留着**、内容**不回滚**（申请人接着改） |
| 材料清单顶部 | 修改中显示「本档案有未提交的修改」提示条（读 `review_kind`） |
| 档案状态展示（抽屉 / 列表 / 概览） | 修改中显示「已归档 · 修改中」（`warning` 色），不再只显示「已归档」 |
| 填报页附件区块（两条通道） | **都**渲染「任务附件」section（Phase 121 只在任务通道渲染） |
| 数据库 | 一张表加一列 `maintenance_item.amend_round_id`（可空、无 FK）；**不做回填** |
| 存量老材料 | `amend_round_id` 恒 NULL ⇒ 删除权 / 放弃修改待遇**逐字不变** |

## 守卫测试（可跑、可证伪）

- **断言 a｜本轮新增 → `draft_direct`**：
  - `Phase 191 已废止该锚点`
  - 反向 a2｜**不传**轮次 → 回落 `review`：`backend/tests/test_phase130_amend_new_material.py::test_a2_without_round_param_falls_back_to_review`
- **断言 b｜老材料（NULL）行为不变**（需求②防误伤）：
  - `backend/tests/test_phase130_amend_new_material.py::test_b_legacy_material_still_review`
  - `Phase 191 已废止该锚点`
- **断言 c｜轮次判据只在「修改中」有效**（严格判据，防上一轮误命中）：
  - `backend/tests/test_phase130_amend_new_material.py::test_c_round_id_none_unless_in_amend_draft`
  - `backend/tests/test_phase130_amend_new_material.py::test_c2_next_round_means_review_again`
- **断言 d｜放弃修改撤新增（硬删 + 审计）；退回不撤；三链并存**：
  - `backend/tests/test_phase130_amend_new_material.py::test_d_discard_removes_new_materials`
  - `backend/tests/test_phase130_amend_new_material.py::test_d2_reject_does_not_discard`
  - `backend/tests/test_phase130_amend_new_material.py::test_d3_discard_chain_keeps_restore_and_adds_discard`
- **断言 d｜放弃修改回滚内容（正 / 反 / 退回不回滚）**：
  - `backend/tests/test_phase130_amend_new_material.py::test_d4_discard_rolls_back_amended_content`
  - `backend/tests/test_phase130_amend_new_material.py::test_d4b_untouched_material_not_rolled_back`
  - `backend/tests/test_phase130_amend_new_material.py::test_d5_reject_does_not_roll_back`
- **断言 e｜建材料 = 视为修改（进修改中 + 落锚点，幂等）**：
  - `backend/tests/test_phase130_amend_new_material.py::test_e_new_material_enters_amend_and_records_round`
- **断言 f｜未归档档案不触发**（反向）：
  - `backend/tests/test_phase130_amend_new_material.py::test_f_draft_archive_does_not_touch_amend`
- **断言 i｜源码守卫（判据位置 / 单写入口 / 两入口都登记 / 列已声明）**：
  - `Phase 191 已废止该锚点`
  - `backend/tests/test_phase130_amend_new_material.py::test_i_amend_round_single_writer_invariant`
  - `backend/tests/test_phase130_amend_new_material.py::test_i_two_material_entrypoints_both_mark_round`
  - `backend/tests/test_phase130_amend_new_material.py::test_i_amend_round_id_column_declared`
- **迁移结构（离线假 `op`）**：
  - `backend/tests/test_phase130_migration_structure.py::test_revision_chain_points_at_0057`
  - `backend/tests/test_phase130_migration_structure.py::test_upgrade_adds_only_the_new_column`
  - `backend/tests/test_phase130_migration_structure.py::test_downgrade_drops_exactly_that_column`
  - `backend/tests/test_phase130_migration_structure.py::test_column_matches_orm_and_has_no_fk`
- **前端（§A5 显式化 + §B1 两入口 + §B2 任务附件）**：
  - `frontend/src/phase130AmendNewMaterial.spec.ts::文案：修改中`
  - `frontend/src/phase130AmendNewMaterial.spec.ts::材料清单顶部给出`
  - `frontend/src/phase130AmendNewMaterial.spec.ts::下拉项 / 分发器 / 隐藏 file input 全部不再存在`（Phase 240 取代旧锚点 `::下拉两项都在` —— 该下拉已整体下线）
  - `frontend/src/phase130AmendNewMaterial.spec.ts::已从填报页删除`（Phase 154 取代旧锚点 `::attachmentSections 恒以「任务附件」打头`）
  - `frontend/src/phase88AttachmentOnlyMaterial.spec.ts::⑫a **仅附件档案**`（Phase 240 取代旧锚点 `::下拉**两项都在**`）
  - `frontend/src/phase121AttachmentEntrySplit.spec.ts::任务通道（`archive_id` 为空）同样没有附件区`（Phase 154 取代旧锚点 `::也**保留**「任务附件」`）
  - `frontend/src/phase98MaterialIntegrity.spec.ts::Phase 240：`+ 新增材料 ▾` 与档案级能力位`（Phase 240 取代旧锚点 `::两个入口都只读后端能力位`）

## 不变式

1. **`amend_round_id` 只有一个写入入口** = `archive_entry_service._mark_new_material_amend_round`。
   其他任何地方**不得**直接赋值（含脚本 / 迁移 / 回填）—— 否则「本轮新增」的定义会分叉。
   源码守卫：`backend/tests/test_phase130_amend_new_material.py::test_i_amend_round_single_writer_invariant`。
2. **「当前轮」只在 `review_kind=ARCHIVE_AMEND_DRAFT` 时成立**（`current_amend_round_id` 的严格判据）。
   放宽它 = 让「已经进过归档产物」的材料被误判成本轮新增而放行直删 / 被放弃修改误删。
3. **判「本轮新增」的轮次锚点必须在同一个请求内同源**：`_entry_reads` 下发的
   `delete_mode` 与 `delete_maintenance_material` 实际执行的档位**必须用同一个
   `current_amend_round_id` 结果**，否则「按钮能点但后端走审核」。
4. **「本轮新增」判据不得写进 Phase 97 矩阵本体**：它只能作为矩阵**之前**的一条前置放行；
   矩阵每加一档都要重新评估与本条的顺序。
5. **「放弃修改」必须三步齐全**（还原待删 / 撤新增 / 回滚内容），且**必须在清 `review_kind` 之前**执行
   —— 否则取不到本轮锚点，②③一条都不做。**「审核退回」只做①**（取不到锚点即天然跳过②③）。
