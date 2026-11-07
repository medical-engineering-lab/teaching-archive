# DR-015 · 删材料且无接棒人 → **取消维护配置**，材料照常删除

- **结论**（2026-10-23，用户裁决，Phase 203 / Phase 204 §B）：
  删除挂着维护配置（`assignment_id`）的材料时，若**找不到接棒材料**：
  1. 该配置 `status = 'cancelled'`（**留档不删**）；
  2. 写审计 `assignment_cancelled_material_deleted`；
  3. **材料照常删除**（不再 400 阻断）。
- **推翻**：[DR-001](DR-001-material-delete-no-successor.md) 的「400 阻断」。
  DR-001 的结论、守卫测试锚点已就地标注**已被本条取代**（原文不删，作为演变证据）。
- **适用范围**：`_hard_delete_material` 的全部入口 ——
  `delete_maintenance_material` 的 `direct` 分支、`purge_amend_cancelled_materials`
  （审核通过批删）。**不适用**：管理员注销账号 / 人员离职时的责任清理（另一条链）。

## 为什么推翻 DR-001

DR-001 的判据把**「配置必须有承载者」优先于「档案能收口」**。现场后果：

| 现场 | DR-001 下 | DR-015 下 |
|---|---|---|
| 同人同表只剩一份材料（人已离职 / 不再维护） | 删不掉，档案永远清不空 | 删掉，配置随之取消（留档） |
| 归档后修改里作废的材料（审核通过批删） | 逐条被 400 挡下 → 审核仍返回成功，材料留在库里（263/308、284/372、285/374） | 真删，配置取消 |
| 管理员想收口一个错误配置 | 必须先去建一份假材料当接棒 | 直接删材料，配置取消 |

第二条尤其致命：**「挡下 + 静默 continue」= 假的成功**。审核人以为材料删了，
列表 / 整档 ZIP 里它还在 —— 这类「看起来成功、实际没做」比直接报错更难发现。

## 不变式

1. **「至少留一份」仍然生效**，判据只有一份：`_ensure_not_last_material()`
   （`archive_id = X AND status != 'cancelled'`，负责人 / 协作人 / `form_id` 都不参与）。
   本次**没有**新增第二份守卫，`maintenance_chain_service` 继续复用它。
2. **删材料绝不再「静默」改跨实体数据**：配置被取消必须留审计，
   detail 六项 `assignment_id` / `material_id` / `archive_id` / `owner_user_id` /
   `owner_name` / `form_id` + `reason = "material_deleted_without_successor"`。
   `owner_name` 查不到就为 `None`（附属信息，绝不因此阻断删除）。
3. **接棒分支的顺序不动**：找到 successor 时仍是「先释放唯一键 → 再占用」
   （Phase 99 §10 契约），唯一索引 `uq_maintenance_item_assignment` 依旧不可能被踩。
   并发败者（带锁查询返回 None）走取消分支，**不会**产生第二次转移。
4. **批删不再假成功**：`purge_amend_cancelled_materials` 新增 `blocked` 出参，
   被挡住的条目回传 `{entry_id, reason}`，审核响应写进
   `sync_detail["entries_purge_blocked"]`。

## 副作用清单

| 用户动作 | 系统实际改动 |
|---|---|
| 删材料（**有**接棒人） | 配置转给接棒材料 + 审计 `assignment_successor_transfer` + 前端 toast（DR-001 补记，**不变**） |
| 删材料（**无**接棒人） | 材料删除 + 配置 `cancelled` + 审计 `assignment_cancelled_material_deleted`（**新增**：本条） |
| 删最后一份有效材料 | 400 `该档案只剩一份材料，不能删除；如需清空，请删除整个档案`（文案统一，判据不变） |

- **存量修复**：
  - 卡住的待删材料（263/308、284/372、285/374）→
    `backend/scripts/repair_stuck_cancelled_materials.py`（默认 dry-run）；
  - 已软删除却停在 `submitted` 的档案（284）→
    `backend/scripts/repair_inconsistent_soft_deleted_archives.py`（Phase 204 §A）。

- **守卫测试**：
  - `backend/tests/test_phase204_material_delete_retention.py::test_cancel_writes_six_field_audit_with_owner_name`
  - `backend/tests/test_phase204_material_delete_retention.py::test_transfer_without_successor_returns_none_after_cancel`
  - `backend/tests/test_phase204_material_delete_retention.py::test_last_material_guard_is_archive_wide`
  - `backend/tests/test_phase204_material_delete_retention.py::test_review_response_carries_entries_purge_blocked`
  - `backend/tests/test_phase99_assignment_transfer_hotfix.py::test_transfer_without_successor_cancels_assignment`
  - `backend/tests/test_phase204_repair_stuck_cancelled.py::test_apply_plan_cascades_and_audits`
- **代码标注**：`archive_entry_service._cancel_assignment_for_deleted_material` 内的
  `# cross-entity: 删材料 → 作废维护配置（须显式确认，见 DR-015）`。
