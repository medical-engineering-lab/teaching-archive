# Phase 209：终态记录清理与维护建档碰撞修复

日期：2026-10-24

## 一、现场问题

### 1. 教研管理员的「我维护的档案」误弹「档案尚未提交」

历史项目档案 998：

```text
archive_type = PROJECT
project_id   = NULL
status       = draft
archive_no   = M-C-JX-R-JX-RJ-S1-1-202600-12314
```

`_is_manual_archive()` 只检查 `series_key / project_id / task_item_id` 是否为空，把这行
误认成「手工建档草稿」。关闭详情时因此弹「离开后不会被保存」并允许丢弃。

**修复**：手工建档允许是 `PROJECT` 类型。判据保持为 `series_key / project_id / task_item_id` 三空；
`project_id=NULL` 的手动项目草稿关闭详情时仍必须物理删除。

### 2. 明明没有在办维护档案，却无法配置

旧项目档案占用了维护档案同形 `M-...` 编号。`get_or_create_archive_series()` 首次建号
在 `allow_suffix=False` 下直接抛 `DUPLICATE_KEY`，还没进入「旧周期已结束 → 另开 cycle」
的分支，于是页面显示 1 条失败。

**修复**：`_get_or_create_item_series_archive()` 捕获建号阶段的 `DUPLICATE_KEY`，
视为历史编号碰撞，立即按 `cycle=<item_id>` + `allow_suffix=True` 重新建周期档案。
判重仍在调用方先行完成，不能用这条兜底绕过「真实在办档案」的拦截。

### 3. 已归档 / 已撤销记录缺少「删除记录」

**修复**：恢复终态记录清理入口，教研与学院管理员都可用，但能力位由服务端计算：

- 项目档案：只有 `archive_status ∈ {archived, void}` 才可删，调用项目记录永久删除；
- 维护档案：只有配置、材料或档案处于终态才可删，只删配置记录，已归档档案保留；
- 教师即使有 `maintenance:self:*` 也不能调用；
- 前端只读 `can_delete_record`，不自行按角色或状态猜按钮。

## 二、接口

- `DELETE /maintenance/self/assignments/{assignment_id}`：本人终态维护配置记录清理；
- `DELETE /maintenance/projects/{archive_id}/record`：终态项目记录永久删除；
- `DELETE /maintenance/assignments/{assignment_id}`：配置管理端普通删除仍保持下线。

## 三、代码改动

- `backend/app/services/archive_service.py`
  - `_is_manual_archive()` 增加 `archive_type=MAINTENANCE` 判据。
- `backend/app/services/maintenance_chain_service.py`
  - `_get_or_create_item_series_archive()` 处理历史编号碰撞并开新周期；
  - 新增 `_can_delete_self_record()`；
  - `MaintenanceAssignmentRow` 增加 `archive_status` / `can_delete_record`；
  - 本人记录删除增加管理员权限闸。
- `backend/app/api/v1/endpoints/maintenance.py`
  - 恢复项目记录与本人终态记录删除端点。
- `backend/app/schemas/maintenance.py`
  - 行 DTO 增加终态状态与删除能力位。
- `frontend/src/components/MyMaintenancePanel.vue`
  - 终态行显示「删除记录」；项目行按 `archive_id` 删除，维护行按 `assignment_id` 清理。
- `frontend/src/components/ProjectArchiveBoard.vue`
  - 项目工作台终态行恢复「删除记录」。
- `frontend/src/components/CollegeProjectPanel.vue`
  - 学院项目进度终态行恢复「删除记录」。
- `frontend/src/api/maintenance.ts`
  - `ProjectRow` / `MaintenanceAssignmentRow` 同步能力位。

## 四、测试

- 手工草稿判据：手动建的 PROJECT 档（`project_id=NULL`）关闭详情时必须物理删除；
- 编号碰撞：旧项目档占用 M 编号时，第二次调用自动使用 `cycle=700` / `.I`；
- 终态能力位：教研、学院可删；教师、进行中记录不可删；
- 项目记录与本人记录删除端点路由到服务层；
- 前端项目行调用 `deleteProjectRecord(archive_id)`，维护行调用
  `deleteSelfAssignmentRecord(assignment_id)`；
- 旧「撤销后补删」契约继续保留：撤销动作本身不删除记录。

## 五、门禁

- backend ruff：通过；
- backend 全量 pytest：**3227 passed / 9 failed / 10 skipped**，9 条均为本机无 PostgreSQL 的
  `ConnectionRefused` 既有基线；
- frontend vue-tsc：0 error；
- frontend eslint：0 error（3 条既有 warning）；
- frontend vitest：**126 文件 / 1477 用例全通过**；
- frontend build：通过，2497 modules。

状态：已部署并通过生产轻量验收（2026-10-24）。


## 六、生产部署记录（2026-10-24）

- 备份时间戳：`20261024_122251`；数据库、`.env`、源码/前端 dist 均已备份；
  backend / worker / frontend 旧镜像均已打 `pre-phase209-*` 回滚 tag。
- 无数据库迁移；部署后 Alembic 仍为 `0065_form_field_options (head)`。
- 只重建 backend / worker 与 frontend，随后切换 backend / worker / beat / frontend，并重启 Nginx。
- 首页与健康检查均 `200`，前端容器 `healthy`；最终资源 `index-C3U_-JPC.js` 与磁盘一致。
- 生产只读核对：档案 998 为 `PROJECT / project_id=NULL / status=draft`，
  新判据 `_is_manual_archive=True`，关闭详情会按手工草稿物理删除；
  `_can_delete_self_record(... archive_status='archived') = True`。
- 两个终态删除路由在生产已注册；未认证请求返回 `401`（不是 `404/405`），确认旧下线桩已解除。

### 6.1 撤销语义修正与存量清理

- 维护档案撤销恢复为**整档物理删除**：配置、材料、文件、版本、审核与档案本体一并删除；
  项目档案仍只撤销配置，档案本体保留。
- 生产已有 2 份 `MAINTENANCE + void` 空壳：
  `archive 1010`、`archive 1011`。已先做 dry-run 并落 JSON 清单，
  再用 `cleanup_void_maintenance_archives.py --apply` 清理；当前剩余 **0**。
- 手动建档重新确认：手动建的 `PROJECT / project_id=NULL` 草稿仍是手工草稿，
  关闭详情会物理删除。生产档案 998 实测：
  `_is_manual_archive=True`、`can_discard_draft=True`。
- 相关提交：`150b96b`、`1c4f45c`、`c71eefd`。
- 入口语义：只有“手动上传建档”入口允许未提交关闭即物理删除；
  “我维护的档案”中的项目档案传 `allowDiscardDraft=false`，关闭详情只关闭，不删项目档案。
  对应提交 `ffb4e5d`。
