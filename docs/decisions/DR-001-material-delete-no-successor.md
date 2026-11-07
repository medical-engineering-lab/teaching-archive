# DR-001 · 删材料且无接棒人 → **400 阻断**，不静默撤销配置

> ⚠️ **本结论已被 [DR-015](DR-015-material-delete-cancels-orphan-assignment.md) 取代**
> （2026-10-23，Phase 203 / Phase 204 §B 用户裁决）：无接棒 → **取消配置 + 材料照常删除**。
> 原文**不删**（演变记录），下面是 2026-10-13 时的口径与理由。

- **结论**：删除挂着维护配置（`assignment_id`）的材料时，若**找不到接棒材料** → **抛 400 阻断**，
  **不删材料、不改任何数据**。文案：
  `该材料是维护配置的唯一承载，找不到接棒材料，不能删除；请先让当事人新建一份同表材料`。
- **适用范围**：
  - **适用**：`_hard_delete_material`（`archive_entry_service.py`）的全部入口 ——
    `delete_maintenance_material` 的 `direct` 分支；`purge_amend_cancelled_materials`
    （审核通过批删，**逐条跳过**该条并记 warning）。
  - **不适用**：**管理员注销账号 / 人员离职时的责任清理** —— 那是另一条链、另一套语义，
    需要单独定规则；**不要**套用本 DR（本 DR 只管「用户主动删材料」这一条路径）。
- **依据**：
  1. `docs/phase98-assignment-item-integrity-hotfix.md` §1.3 ——「**返回 400**，文案：`该材料是维护配置的唯一承载…`」；
  2. `docs/phase99-material-draft-delete-and-instance-repair.md` §10 ——「找不到接棒材料时**文案不变**（400）」；
  3. `backend/tests/test_phase99_assignment_transfer_hotfix.py` 文件头 —— 同口径（「找不到接棒 → 400」）；
  4. **调用链本来就是按 400 写的**：`purge_amend_cancelled_materials` 里 `except BusinessError` +
     `logger.warning("amend_purge_material_skipped")`（就绪注释：「无接棒材料（400）等业务校验失败 → 跳过该条」）；
     `_hard_delete_material` 的 docstring 也写着「找不到接棒 → 400（不删）」。
- **推翻**：两样东西，都**就地标注、不删**：
  1. **实现**：原 `if successor is None:` 分支把 `assignment.status = "cancelled"`、连写两次 `flush`、
     记审计后 `return None`（= **静默撤销配置**）。
     ⚠️ **出处待确认** —— 全仓 `docs/` **没有任何需求记录**支持该行为；唯一旁证是同分支内一句**英文**注释
     `# Do not rebind a configuration to a different owner's form.`（与全仓中文注释风格不符，且无文档出处）。
     2026-10-13 已改回 400；该端函数 docstring 的**原文保留**并标注「待确认出处」，
     作为「实现单方面改过」的现场证据。
  2. **审计动作** `assignment_cancelled_material_deleted` —— 随该分支一并消失（全仓现 **0** 处引用）。
- **理由**：按 §0.1 的**三档判据**，本副作用落在 **A 档（责任消失）** ——
  配置的责任载体没了、义务被取消 → **必须显式**；此处取最硬的一种：**拒绝（400）**。
  （另注：它也不是「用户点的那件事的直接产物」—— 点的是「删材料」，动的是**另一个实体**的配置。）
- **副作用清单**：

  | 用户动作 | 系统实际改动 |
  |---|---|
  | 删材料（**无**接棒人） | **无**（400 阻断：不删材料、不动作废、不写审计） |
  | 删材料（**有**接棒人） | 配置转移给接棒材料（`assignment_id` + `year`/`term`/`deadline`）+ 一条审计 + **前端 toast 告知** —— 见下「裁决补记」（**B 档**） |

- **守卫测试**（⚠️ 以下锚点已被 DR-015 取代，保留原文作演变证据）：`backend/tests/test_phase99_assignment_transfer_hotfix.py::test_transfer_without_successor_keeps_400_message`
  （配套：`::test_concurrent_loser_gets_400_when_candidate_taken` —— 已被 DR-015 取代）
- **不变式**：**删材料绝不会顺带把一条维护配置静默作废** —— 配置要么**接棒**给别的材料，要么**整体拒绝**这次删除。

---

## 裁决补记（2026-10-13 v3 §1.1）：接棒**成功** → **B 档：告知，不二次确认**

本 DR 原先只裁了一半（「**无**接棒 → 400」）；「**有**接棒、成功转移」那一半同日已裁：

- **不再静默**：`delete_maintenance_material` 的返回体新增 `transferred_to`
 （**仅接棒真发生**时非空：`{"item_id": int, "title": str | None}`），
  前端据此 toast 一句「关联维护配置已转至〈材料名〉」。
- **不加二次确认**：按 §0.1 三档，这是 **B 档**（责任**延续**、只换承载者），**告知**即够 ——
  与 A 档（责任**消失** → 拒绝 / 二次确认）区分开。
- **审计不补**：接棒本就会写 `action=assignment_successor_transfer`
  （在 `_transfer_assignment_to_successor` 内），无需再加。
- **守卫测试**：`backend/tests/test_delete_material_transfer_notice.py`
  （① 真发生 → 字段带 `item_id` + `title`；② 未发生 → 字段为 `None`，**防误报**）。
- **不变式补充**：**「删材料」永远不会静默改「谁负责」** ——
  要么拒绝（A 档），要么**明说转给了谁**（B 档）。
