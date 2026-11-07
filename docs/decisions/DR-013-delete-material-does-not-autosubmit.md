# DR-013 · 删材料只登记待删，不自动送审

- **状态**：**现行有效**（2026-10-17 用户裁决）
- **性质**：**反转型** —— 推翻 Phase 102 §3.2「登记待删后**立即**提交 `ARCHIVE_AMEND`」
- **适用范围**：维护档案处于「已归档 · 修改中」（`ARCHIVE_AMEND_DRAFT`）时，点材料行
  「提交删除申请」（`material_delete_mode` 判为 `review`）的这一条路径
- **不适用**：
  - `direct` / `draft_direct` → 仍**当场真删**（`_hard_delete_material`，未改）；
  - 审核通过后的真删（`purge_amend_cancelled_materials`）与退回还原
    （`restore_amend_pending_materials`）—— 两者都**未改**；
  - `archive_service.submit_amend` 本身 —— **未改**，它仍是送审的唯一真源，
    只是**不再被「删材料」这个动作间接触发**。

## 1. 问题：删一个材料 = 整档被送审

旧实现（Phase 102 §3.2）在 `archive_entry_service.delete_maintenance_material` 的
`review` 分支里，`_cancel_material_for_amend(...)` 之后**紧接着**调
`_submit_material_delete_amend(...)` → `archive_service.submit_amend(...)`：

| 场景 | 旧结果 |
|---|---|
| 有审核人 | 材料刚挂上「待删」，档案**立刻**进 `submitted`（`review_kind=ARCHIVE_AMEND`）——用户这一轮**其他还没改完的东西**被一起送审 |
| 无审核人 | 免审直通，**当场真删** ——用户没有「整轮确认」的机会，点一下就没 |

线上证据（archive **690**，2026-10-17 09:47:49）：`review_record(amend_draft)`、
材料 **793** 置 `cancelled`、`review_record(amend_submit)` 三条记录的**时间戳完全相等**
（`.156404`）—— 一次点击、同一事务里把「登记待删」和「整档送审」都做完了。

**连带 bug（本次一并修）**：审核弹窗「本轮改动」**什么都看不到**。
`form_service._instances_changed_since` 用严格 `updated_at > start`，而起点
`review_record(amend_draft).created_at` 与首次保存写出的 `archive_form_data.updated_at`
在**同一事务、同一微秒**（同为 archive 690）—— 严格大于把这一轮**唯一改动的那张表**
排除掉，筛选结果为 0 行。

## 2. 裁决（2026-10-17，用户）

1. 「提交删除申请」**只登记待删**：材料置 `cancelled` + `prev_status` 留痕，
   档案**保持「修改中」**（仍是 `ARCHIVE_AMEND_DRAFT`）；
2. 真正送审**统一**由详情页右上角**「提交修改并审核」**一次性完成 ——
   本轮所有改动（含本条待删材料）一起走；
3. **免审档同理**：也要点一次「提交修改并审核」才真删（不再有「删一下就没了」的入口）；
4. 连带修：审核弹窗的「本轮改动」边界改为**包含**起点，并在筛完为空时**退回全量**。

## 3. 改动清单

| 层 | 位置 | 改法 |
|---|---|---|
| 后端 | `archive_entry_service.delete_maintenance_material` | `review` 分支删掉 `_submit_material_delete_amend` 调用；返回体 `pending=True` / `submitted=False` |
| 后端 | `archive_entry_service._submit_material_delete_amend` | **整函数删除**（唯一调用点已没了，留着就是第二个送审入口） |
| 后端 | `form_service._instances_changed_since` | `ArchiveFormData.updated_at > start` → `>= start` |
| 后端 | `form_service.list_archive_review_instances` | 筛完为空 → `rows = filtered or all_rows`（宁可多显示，不可让审核人看不到） |
| 前端 | `ArchiveEntryContent.vue::onDeleteRow` | 提示拆 `submitted`（旧后端兼容）/ `pending`（引导去点「提交修改并审核」）/ `cancelled` 三分支 |
| 前端 | `ArchiveEntryContent.vue` 确认框 | 文案改为「将登记为**待删**（材料作废留档）……点右上角「提交修改并审核」后才会送审」 |

## 4. 副作用清单

| 用户动作 | 系统实际改动 |
|---|---|
| 「已归档·修改中」点「提交删除申请」（**有**审核人） | ① 材料 `status='cancelled'`、`prev_status` 记原状态；② 档案仍是 `ARCHIVE_AMEND_DRAFT`；③ **不产生** `amend_submit`、**不产生**待审任务 |
| 同上（**无**审核人） | ①②③ 同上；④ **不再**当场真删 —— 必须再点「提交修改并审核」才由 `purge_amend_cancelled_materials` 真删 |
| 点「提交修改并审核」 | 本轮所有改动（含待删材料）一起走 `submit_amend`：有审核人 → `submitted`；无 → 免审生效 + 真删待删材料 |
| 审核通过 | `purge_amend_cancelled_materials` 真删本轮待删（**未改**） |
| 审核退回 / 放弃修改 | `restore_amend_pending_materials` 按 `prev_status` 还原（**未改**） |
| 「删除材料」按钮文案 / 显隐 | 未改（`review` 仍显示「提交删除申请」，能力位仍读 `row.delete_mode`） |

## 5. 守卫测试

后端（`backend/tests/`）：

- `backend/tests/test_phase102_delete_amend_workflow.py::test_material_review_delete_only_registers_pending`
  —— review 分支只登记、不送审；函数 `_submit_material_delete_amend` 已不存在
- `backend/tests/test_phase102_delete_amend_workflow.py::test_material_review_delete_no_reviewer_still_waits_for_submit`
  —— 无审核人**也不**当场真删
- `backend/tests/test_phase102_delete_amend_workflow.py::test_submit_material_delete_amend_removed`
  —— 自动送审入口整体移除，送审只剩 `archive_service.submit_amend` 一个真源
- `backend/tests/test_phase90_delete_and_review_scope.py::test_instances_changed_since_uses_inclusive_bound`
  —— 边界必须**包含**起点
- `backend/tests/test_phase90_delete_and_review_scope.py::test_review_instances_falls_back_to_all_when_nothing_changed`
  —— 筛完为空 → 退回全量（审核人不会「什么都看不到」）

前端（`frontend/src/`）：

- `frontend/src/components/ArchiveEntryContent.spec.ts::Phase 146（DR-013）：review 模式只登记待删 → 提示去点「提交修改并审核」`
  —— 确认框与成功提示都指向「提交修改并审核」，不再说「删除申请已提交」

同时反向钉住的旧用例（**保留、不删**，只把断言改成新口径）：

- `backend/tests/test_phase95_material_permission.py::test_dept_admin_delete_registers_pending`
- `backend/tests/test_phase97_material_delete_review.py::test_dept_delete_registers_pending`

## 6. 不变式

1. **送审只有一个入口**：`archive_service.submit_amend`，且只由「提交修改并审核」触发；
   任何「顺手送审」的副作用都算回归。
2. `review` 模式的返回体 **`pending` 恒 True / `submitted` 恒 False**（键名保留，不破坏前端契约）。
3. 真删仍只在两处发生：`direct` / `draft_direct` 当场删；审核通过（或免审提交生效）由
   `purge_amend_cancelled_materials` 删。
4. 审核弹窗**不允许**因时间边界问题显示 0 张表 —— 筛空即退回全量。
