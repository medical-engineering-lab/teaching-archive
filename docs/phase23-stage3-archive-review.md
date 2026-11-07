# Phase 23 阶段三 · 档案审核闭环与转换可见化（设计 + 实施）

**版本** v1 ｜ **日期** 2026-09-29 ｜ **依据** `TAMS-整改方案.md` 第 5 章 ｜ **状态** 进行中

> 铁律：新表/权限/端点/路由先改本文件，再改代码；每个增量结束停下汇报。
> 用户指令：**先开发，别着急部署**。

---

## 0. 阶段三范围与增量拆分

阶段三 = 整改方案第 5 章「档案审核闭环 + 转换可见化 + 审批时间轴」。拆为三个增量：

| 增量 | 内容 | 交付面 | 状态 |
|---|---|---|---|
| 3.1 | **档案审核闭环**（手工上传通道） | 后端核心 + 守卫测试 | 已完成 |
| 3.2 | 转换可见化（详情页状态/失败原因/重试）+ 前端提交/审核入口 | 后端字段 + 前端 | 已完成 |
| 3.3 | 审批时间轴（详情页时间线） | 后端端点 + 前端 | 已完成 |

---

## 1. 增量 3.1：档案审核闭环

### 1.1 现状与根因

- `ArchiveStatus` 已有 `draft / submitted / archived / void`（`models/enums.py:67`），但 **`submitted` 从未被任何代码使用**；
- 「归档」走通用 `update_archive` 直接把 `status` 改成 `archived`，仅凭 `status_marker_allowed`（学院及以上数据范围）放行 → **跳过审核**；
- 手工上传通道缺少「提交 / 受理 / 通过 / 退回」动作，`archive_service` 无相应函数。

### 1.2 目标状态机（**复用既有 4 个状态，不新增枚举、不改 CHECK 约束**）

```
draft ──提交──► submitted ──通过──► archived
                   │
                   └──退回──► draft（记录退回原因，可重提）
```

- **单级审核**：「受理」步骤并入审核动作（与任务通道「提交 ≠ 完成」一致）；
- 不新增 `reviewing` / `rejected` 中间态 —— 遵守前端铁律 #3「档案 status 仅
  `draft|submitted|archived|void`」，且不改 `ck_archive_status` CHECK；
- 退回原因写入 **审计日志 REVIEW detail**（`reject_reason`），不进 DB 列（本增量零迁移）。

### 1.3 权限（新增 1 个权限码）

- 新增 **`archive:review`**（归档审核，能力位），与 `task:review` 对称；
  分配给 `SUPER_ADMIN`（经 ALL）/ `COLLEGE_ADMIN` / `DEPARTMENT_ADMIN`。
- **审核三条件（缺一不可）**：
  1. 持有 `archive:review`（能力位）；
  2. 待审档案落在本人组织数据范围（`_in_org_range`）；
  3. 本人在 `review_grant_service.resolve_reviewers(target_type=ARCHIVE)` 解析出的审核人集合内，**且非**档案上传人 / 负责人（禁止自审）。
- **提交条件**：`can_edit`（上传人 / 负责人 / 范围内的管理员）**且** 至少一个有效版本。

### 1.4 服务层（`services/archive_service.py`）

- `submit_archive(session, *, principal, archive_id, meta) -> ArchiveDetail`
  - 校验 `can_edit` + `status == draft` + 版本数 ≥ 1；
  - `status = submitted`；写 `OperationType.SUBMIT` 审计；
  - 通知审核人 `notify_archive_submitted`（同事务）。
- `review_archive(session, *, principal, archive_id, action, reject_reason, meta) -> ArchiveDetail`
  - 校验三条件 + `status == submitted`；
  - `approve` → `status = archived`；`reject` → `status = draft`（退回原因必填，写审计）；
  - 写 `OperationType.REVIEW` 审计；退回时通知负责人 `notify_archive_rejected`。
- `update_archive`：**封堵状态跳跃** —— 不再接受把 `status` 改成 `submitted` / `archived`
  （必须走提交/审核端点）；`draft`（恢复正常）/ `void`（作废）元数据动作保持。

### 1.5 端点（`api/v1/endpoints/archives.py`，+2 → 档案端点 13 → 15）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/archives/{id}/submit` | `archive:update` | 提交档案进入审核 |
| POST | `/archives/{id}/review` | `archive:review` | 审核：`{action: approve\|reject, reject_reason?}`（reject 必填原因） |

### 1.6 通知（`services/notification_service.py`）

- `notify_archive_submitted(session, *, archive, submitted_at, actor_id) -> int`
  - 收件人 = `resolve_reviewers(ARCHIVE)`（教师→教研室、教研室管理员→学院、学院管理员→超管池、超管免审）；
  - 缺人时 `notify_missing_reviewer` 兜底告警（绝不静默）。
- `notify_archive_rejected(session, *, archive, reject_reason, reviewed_at) -> int`
  - 退回 → 通知档案负责人（含原因）。

### 1.7 验收标准

1. `draft` 档案可提交；提交后 `submitted`；
2. 正确审核人 `approve` → `archived`；`reject` → `draft` 且审计记录原因；
3. 无 `archive:review` → 403；不在审核人集合 → 403；上传人/负责人自审 → 403；
4. `update_archive` 无法把状态直接改成 `archived`（必须走审核端点）；
5. 提交 / 审核分别写 `SUBMIT` / `REVIEW` 审计；
6. 端点数 +2 与 `docs/api.md` 同步；权限数 46 → 47。

### 1.8 已知偏离（记录，不在本增量修）

- **任务通道** `task_service.review_item` 当前只校验条件 ①②，**未校验 ③**（`review_grant`）；
  待 TASK_ITEM 审核授权普遍配置后再收紧（避免击穿线上正在工作的审核）。
  本增量**只对档案通道**启用完整三条件校验。

---

## 2. 增量 3.2：转换可见化 + 前端提交/审核入口（已交付）

### 2.1 前端闭环入口（让 3.1 后端可用）
- `api/archives.ts` 新增 `submitArchive` / `reviewArchive`；
- `ArchivesView.vue` 详情抽屉：**移除原「归档」按钮**（直改状态现被后端 400 拦截），改为
  - `draft` 且（本人为上传人/负责人或有管理权）→「提交审核」；
  - `submitted` 且持有 `archive:review` →「审核」（弹窗：通过并归档 / 退回，退回原因必填）。

### 2.2 转换可见化
- 后端 `VersionBrief` 增 `file_id` / `conversion_error`（当前版本 + 版本链均回填）；
- 详情抽屉：当前版本转换失败时顶部 `el-alert` 展示失败原因 + 「重试转换」；版本链每行
  失败时显示「重试」按钮（`row.file_id`）+ 失败原因 tooltip；
- 复用既有 `POST /files/{id}/conversion/retry`（`files.py::_retry_checker=archive:update`）；
- 遵循决策 2「转换失败**不阻断**」：界面可见、可重试。

## 3. 增量 3.3：审批时间轴（已交付）

- 新增端点 `GET /archives/{archive_id}/timeline`（权限 `archive:view`）：读审计日志
  （`module=archive, target_id=档案`），按时间**由旧到新**返回
  `{id, operation_type, operator_name, result, detail, created_at}`；`detail` 经
  `log_service.sanitize_detail` 脱敏。
- **关键点**：可见性沿用 `can_view`（组织/本人/授权/任务项负责人），**不需要 `log:view`**——
  否则教师看不到自己档案的流转（原 `/logs` 仅管理员可读）。
- 前端 `ArchivesView` 详情抽屉新增「流转记录」`el-timeline`（操作类型中文、操作人、摘要、时间）。
- **范围**：仅档案自身的生命周期事件。任务通道（任务项）的审核发生在任务项上
  （审计 `target_id=任务 id`），其时间线并入任务项详情属后续增量，不在本阶段。
- 数据来自既有审计日志，**不新增表**。

---

## 4. 端点数与权限账目

| 项 | 变更前 | 变更后 |
|---|---|---|
| 档案端点 | 13 | 15 |
| 权限码 | 46 | 47（+`archive:review`） |
| 业务表 | 29 | 29（无迁移） |
