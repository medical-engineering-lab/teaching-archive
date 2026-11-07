# DR-002 · `material_delete_mode` **可以**读 `archive.responsible_user_id`，但只允许用在一处

- **结论**：`material_delete_mode()` **可以**读 `archive.responsible_user_id`，且**只允许**用在
  「**项目档案的负责人不得删除协作人的材料**」这一处判定上。
- **适用范围**：
  - **适用**：**仅**上述那一处（`archive_entry_service.material_delete_mode` 内的负责人判定 if 块）。
  - **不适用**：
    - **不得**据此扩大成「负责人拥有别的删除特权」—— 负责人删**自己**的材料仍是普通归属人语义
      （草稿档案 `draft_direct`、已归档 `deny`），不是管理员语义；
    - **不适用**于**文件版本删除** —— 那条走 `version_delete_mode()`，是**独立口径**，不得复用本判定。
- **依据**：
  1. `docs/phase99-material-draft-delete-and-instance-repair.md` **§0.1 第 23 行** ——
     「项目负责人（`archive.responsible_user_id == principal.user_id`）→ 协作人材料：
     **可预览、可下载；不可编辑、不可删除（`deny`）**」；
  2. `docs/phase100-collaborator-scope-and-bundle-download.md:30` —— 同款
     （项目档案·**负责人**：可预览 / 可下载协作人材料；**不可编辑 / 不可删除**）。
- **推翻**：旧守卫 `test_material_delete_mode_never_reads_responsible_user_id` 中的
  `assert "responsible_user_id" not in src`（连同 `assert 'getattr(item, "user_id", 0)' in src` 那条形态断言）。
  **它把「删除权限 ≠ 负责人权限」这个业务规则，写成了「代码不得出现该字段名」** ——
  保护对象从**行为**漂移成了**代码形态**；而该字段正是上述两条产品规则**在代码里唯一的表达方式**，
  于是守卫因一条**合法**产品规则而误报红。
  2026-10-13 换成行为测试（见下）；旧断言原文保留在本节与测试用例的 ⚠️ 注记里。
- **理由**：删掉这个读点，phase99 §0.1 第 23 行那条规则就**表达不出来**（无法区分
  「负责人看自己的材料」与「负责人看协作人的材料」）。而守卫真正要保护的
  「删除权限 ≠ 负责人权限」—— 用**行为测试**能更准地钉住，不需要形态断言。
- **副作用清单**：

  | 用户动作 | 系统实际改动 |
  |---|---|
  | 负责人点「删除」自己那份材料 | 删除该材料（及其附件 / 版本链；与普通归属人同口径） |
  | 负责人点「删除」协作人的材料 | **无**（`deny`：不删任何数据、不改任何状态） |

- **守卫测试**：`backend/tests/test_phase99_delete_scope_and_review_state.py::test_material_delete_mode_owner_pair_is_item_based`
  （配套行为用例：`::test_owner_cannot_delete_collaborator_material`、
  `::test_owner_cannot_delete_via_responsible_user_id`）
- **不变式**：`material_delete_mode` 对 `responsible_user_id` 的读取**只产生「拒绝」** ——
  **永远不能成为放行删除的依据**。
