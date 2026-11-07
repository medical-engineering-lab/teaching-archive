# Phase 153：界面冻结版整改（两处后端 BUG + 数据修复 + 三处运行修复）

> 交办依据：2026-10-18 用户《WorkBuddy 交办单：界面冻结版整改》。
> **界面冻结**：不改卡片结构、页面排版、页签、弹窗、筛选器、按钮位置、教师端布局。
> 唯一允许的界面文字变化：`finalized` 从「已确认」改为「已提交」。

## 0. 边界

| 允许 | 不允许 |
|---|---|
| 后端服务 / Worker 修 BUG | 改接口路径、权限、状态机 |
| 新增一次性数据脚本（默认 dry-run） | 改卡片 / 页面 / 筛选 / 入口 |
| 前端**数据加载**方式（拉全 / 服务端按角色查） | 改任何布局与交互形态 |
| `finalized` 文案 | 其它任何文案 |

## 1. 第一批：两处后端 BUG

### A1 Worker 每日提醒日志撞 LogRecord 保留键

- 现象：`send_task_reminders` 用 `extra=dict(report)`，报告里带 `created` →
  `Logger.makeRecord` 抛 `KeyError: "Attempt to overwrite 'created' in LogRecord"`，
  **每日提醒任务整条失败**（通知发不出去）。
- 落点 `app/workers/tasks.py`：
  - `_reminders_log_extra(report)` → `scanned_count / created_count / skipped_count / purged_count`；
  - 顺带把 `auto_archive_due_maintenance` 的 `extra=dict(report)` 也换成
    `_auto_archive_log_extra(report)`（当前键不冲突，但同类隐患一次清掉）。
- 守卫：`tests/test_phase153_worker_logging.py` —— `makeRecord` 不抛、且**全模块不允许**
  `extra=dict(` 这种原样透传。

### A2 放弃修改后维护材料状态漂移

- 现象：维护档案「归档后修改」保存 → 材料被打回 `draft`；**放弃修改**只同步了项目档案，
  维护档案缺席 → 档案 `archived`、材料停在 `draft`：既留在「我维护中」，又从「已归档」漏掉。
- 落点 `app/services/archive_service.py`：`discard_amend_draft` 追加
  `_sync_maintenance_items_after_amend_discard`：
  - 有 `submit` 版本 → `finalized`；
  - 从未提交 → `draft`；
  - `cancelled` 粘性（查询层就排除）。
- `tests/test_phase109_project_item_status_sync.py` 的「维护档案零查询」旧断言按新口径反向钉住
  （现在 1 次查询 + 材料状态变化）。

## 2. 第二批：生产数据修复（默认 dry-run）

### B1 `backend/scripts/repair_amend_discard_status.py`

- 目标集：`archive_type=MAINTENANCE` + `status=archived` + `item.status NOT IN (finalized, cancelled)`；
- 有 `submit` 版本 → 置 `finalized`；**从未提交 → 只报告不改**（改成 finalized 等于造假）；
- `--apply` **必须** `--backup <路径>`（写进 operation_log），逐行独立事务，写
  `amend_discard_status_repaired`；清单导出 JSON。
- 验收 SQL（必须 0）：

```sql
SELECT count(*) FROM archive a
JOIN maintenance_item mi ON mi.archive_id = a.id
WHERE a.archive_type = 'MAINTENANCE' AND a.status = 'archived'
  AND mi.status NOT IN ('finalized', 'cancelled');
```

### B2 `backend/scripts/cleanup_orphan_maintenance_assignments.py`

- 孤儿定义：`maintenance_assignment` 存在 **且** 名下无任何 `maintenance_item`；
- dry-run 输出 `assignment_id / user / form_id / year / status / created_at / source`；
- `--apply` 必须显式 `--ids 1,2,3` 或 `--all-orphans`（二选一）+ `--backup`；
- 删除前复查「名下仍无材料」，逐行事务 + `orphan_assignment_removed` 审计；
- **不删** archive / 文件 / 用户。

### 执行序（5 批）

1. 代码提交 → 2. 全量门禁 → 3. 数据库备份 → 4. B1 dry-run → 5. B2 dry-run →
6. 用户确认清单 → 7. apply（带 `--backup`）→ 8. 部署 → 9. 验收 SQL → 10. 次日查 Worker 日志。

## 3. 第三批：不改界面的运行修复

### C1 配置页候选人 100 人上限

- 原逻辑：先拉 100 人 → 前端按 `roles` 过滤 `DEPARTMENT_ADMIN` / `TEACHER` ——
  第 100 名之后的候选**凭空消失**。
- 现在：服务端直接 `role_code=DEPARTMENT_ADMIN`（学院端）/ `role_code=TEACHER`（教研室端），
  `fetchAllPages` 拉完所有分页。教研室下拉、人员单选、弹窗、卡片**都没动**。

### C2 列表静默截断

- 原：配置页 50 条、我维护的档案 100 条、教师维护项 100 条，之后前端分页。
- 现在：统一 `frontend/src/utils/fetchAllPages.ts`（按 `total` 逐页补齐、空页即停、
  `maxPages` 兜底），三处调用同一工具，**不再各写一份分页循环**。
- 卡片、筛选、分页器、`PAGE_SIZE=10` 前端分页**完全不变**。

### C3 状态文案

- `MAINTENANCE_STATUS_LABELS.finalized = '已提交'`；`maintenanceStatusLabel('finalized')` 同步生效，
  教师端（`TeacherArchiveTabs`）随之显示「已提交」；
- 后端一处用户可见文案同步：「材料已提交或已归档，不能撤销」（原「材料已确认…」）；
- **不动**：状态值、状态机、`locked` 存量兜底标签、协作人 `member_status='ready'` 的「已确认」
  （那是**成员确认**，不是材料状态）。

## 4. 测试

| 层 | 文件 |
|---|---|
| 后端 | `tests/test_phase153_worker_logging.py`、`tests/test_phase153_amend_discard_status.py`、`tests/test_phase153_repair_scripts.py`（dry-run / apply / 幂等 / 无 submit 不处理 / 孤儿范围必须显式） |
| 前端 | `src/phase153ListPagingAndStatus.spec.ts`（14 例：多页拉全、空页停止、maxPages、候选人按角色查、三处无写死 page_size、`finalized → 已提交`） |
| 反向钉 | `phase109`（维护档案不再零查询）、`phase151`（我维护页改为 `fetchAllPages`）、`maintenanceStatus.spec`、`TeacherArchiveTabs.spec`（材料「已提交」） |

门禁：后端 `ruff` / `mypy` / `pytest` 全量 / DR 锚点；前端 `tsc` / `lint` / `vitest` / `vite build`。
本机无 PostgreSQL 导致的 `ConnectionRefused`（9 条）属既有基线。

## 5. 明确不做（本轮暂缓）

`assignment_kind` 字段、`maintenance_assignment` 按学年独立的唯一索引迁移、审核授权模型重整、
archive 697 / 531 的定性、任何卡片 / 页面重设计、任何新增筛选或入口。
