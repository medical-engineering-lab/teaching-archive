# Phase 58：教师端列表与「待我审核」修正（2026-10-05）

> 需求来源：截图反馈 5 条 —— 提交人不对 / 教师三个页签要显示项目名 / 提交键多余 /
> 表号列可去掉 / 「我维护的档案」已撤销行加删除记录。本轮**只改前端展示 + 一个自服务删除端点**，
> 未部署（用户明确「先做，不部署」）。

## 1. 待我审核「提交人」修正

**问题**：截图里「提交人」显示 **院系管理员（建档人）**，而实际提交的是项目 **负责人**。

**根因**：`archive.uploader_id` 是**建档人**；项目档案由负责人在「在线填报/提交」时提交，
真正的提交人记在 `archive.review_submitter_id`（提交审核时落库）。`ArchiveRead` 只下发
了 uploader_*，前端拿不到提交人。

**改法**
- `ArchiveRead` 新增 `submitter_id / submitter_name / submitter_role`；
- `archive_service._submitter_id()` = `review_submitter_id or uploader_id`，`_to_read` 用它装配
  （旧数据没有申请记录时回退上传人，行为不变）；
- `_to_reads` 的 labels/roles 批量查询把提交人也纳入（避免 N+1）；
- `TaskCenterView` 待我审核的「提交人」改用 `submitter_name ?? uploader_name`。

## 2. 教师端「我维护中的档案 / 已提交 / 已归档」三个页签

- **显示项目名**：三个页签统一加「项目名」列（`project_name`，维护档案为 `—`）；
  已归档页签原本只有「档案名称」，现在另给一列项目名。
- **去掉「表号」列**：项目档案的 `entry_code` 恒为空 → 直接从「我维护中的档案」「已提交」
  两个页签删除该列（已归档页签的「来源表」保留，它有 `form_no` 兜底）。
- **「提交」不再重复**：有**在线表格**的行，提交动作在填报页完成（填报页 `archive_id` 通道
  = `submitArchive`）→ 列表不再重复给「提交 / 标记完成」；
  **仅附件**行（没有在线填报入口，也没有别的提交路径）保留该按钮。
  判定抽成纯函数 `showSubmitButton(row)`，便于单测。

## 3. 「我维护的档案」：已撤销行加「删除记录」

**问题**：撤销只把状态改成 `cancelled`，记录仍留在列表里（历史遗留行还会越积越多），
教师没有清理入口。

**改法**
- 后端新增 `DELETE /maintenance/self/assignments/{assignment_id}`（权限 `maintenance:self:edit`）
  → `maintenance_chain_service.delete_self_assignment_record`：
  `_assert_self_assignment` 强制**只能删自己的**；只允许 `cancelled / archived / completed`；
  删除配置行与维护项行（FK `ON DELETE SET NULL` 解除档案关联，**档案本体保留**），写审计
  `self_delete_record`。
- 前端 `deleteSelfAssignmentRecord()`；`MyMaintenancePanel` 里**已撤销行**由原来的（无效）
  「撤销」换成「**删除记录**」，二次确认写明**不可恢复**；其它行仍是「撤销」。

## 4. 门禁（本轮，未部署）

| 项 | 结果 |
|---|---|
| 后端 ruff | 全绿（app / tests / scripts） |
| 后端 pytest | **593 passed** / 9 本机无 PG 环境类 / 10 skipped（新增 2 条自服务删除用例） |
| 后端 mypy | 19 条历史欠债（本轮新增 0） |
| 前端 vue-tsc / eslint | 0 / 0 |
| 前端 vitest | **161 passed**（新增 3 条：删除记录入口、三页签列、提交键判定） |
| 前端 build | 成功 |

## 5. 追加修复：「所属组织 → 人员」点教研室恒为「共 0 条」

**现象**（截图反馈）：超管 / 学院管理员 / 教研室管理员在「组织与人员」点组织树里的
**教研室**（软件教研室 / 教研 等），右侧人员列表都变成「暂无数据 · 共 0 条」。

**根因**：`GET /departments/tree` 的子节点**丢了 `parent_id`**（`OrgTreeNode` 没有该字段、
`build_tree` 也没赋值 → 全是 `null`）。前端 `onNodeClick` 写的是
`selectedCollegeId = node.parent_id ?? node.id`，于是把**教研室 id 当成学院 id**：

```
点「软件教研室」(id=3, 学院 id=1)
  旧：GET /users?college_id=3&department_id=3  → 0 条   ← 学院 id 根本不存在
  新：GET /users?college_id=1&department_id=3  → 8 条
```

（`/users` 接口本身没问题：`department_id=3` 单独查是 8 条，`college_id=1&department_id=3` 也是 8 条。）

**改法（两侧都补）**
- 后端：`OrgTreeNode` 增 `parent_id`；`organization_service.build_tree` 给教研室子节点写入真实 `parent_id`。
- 前端（防御）：`OrgPermissionView.resolveCollegeId()` —— 优先用 `parent_id`，
  缺失时**按树结构反查父学院**，旧载荷也不会再算错；`onOrgNavigate` 走同一函数。

**回归用例**
- 后端：`test_build_tree_children_carry_parent_id`（子节点必须带 parent_id）。
- 前端：`OrgPermissionView.spec` 两条 —— 子节点 `parent_id=null` 时点教研室仍能定位到学院 id；
  点学院 → 切「组织」页签、清空教研室条件。

**门禁（仍未部署）**：后端 ruff 全绿 / pytest **594 passed**（+1）/ mypy 19 条历史欠债；
前端 vue-tsc 0 / eslint 0 / vitest **163 passed**（+2）/ build 成功。
