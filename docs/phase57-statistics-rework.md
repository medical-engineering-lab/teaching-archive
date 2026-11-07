# Phase 57：统计分析板块重做（设计先行）

> 状态：**设计稿（待确认后实施）**。需求：超管 / 学院 / 教研三端看到的统计**口径不一致**；
> 要求按数据范围隔离（教研=本室 / 学院=本院及下轄教研室 / 超管=全校），并且「界面别反人类」。
> 铁律：先 docs 后代码；本轮只重做「统计分析」板块，不动其它模块。

## 1. 现状问题（实测）

- `StatisticsView.vue` 一个 ~600 行单页，混了三套口径：
  1. 任务/档案统计（`statistics/*`）；
  2. 维护统计（Phase 27 搬入的 `maintenance/*`）；
  3. 角色分流靠 `canMaintenanceStats` / 权限码**拼可见性**。
- 结果：三端看到的内容与数字都不一样；同一指标在不同块口径不同；空数据时出现半张表/空白。
- 根因：**没有统一的"数据范围 + 指标定义"**，各块各自为政。

## 2. 统一口径（唯一真源）

**数据源**：档案 `archive`（`deleted_at IS NULL`）+ 维护项 `maintenance_item`。
**废弃**：`task_batch.status` 旧口径（历史遗留，上一版就因它导致"进行中 0 / 已归档 0"）。

| 指标 | 定义（唯一口径） |
|---|---|
| 档案总数 | `archive` 未删数量（按范围） |
| 本学年档案 | `archive.year = 当前学年` |
| 待提交 / 待维护 | `maintenance_item.status IN ('pending','draft')` |
| 审核中 | `maintenance_item.status IN ('submitted','reviewing')` |
| 已退回 | `status = 'rejected'` |
| 已完成 / 已归档 | `status = 'archived'`（档案 `status='archived'` 同口径） |
| 逾期 | `deadline < 今天` 且未终态（pending/draft/rejected） |
| 完成率 | `已归档 / 应提交`；应提交=0 记 100% |
| 档案来源 | `manual / maintenance / project`（`archive_source()`） |

## 3. 数据范围（后端强制，前端只展示）

| 角色 | 可见范围 | 页面主体 |
|---|---|---|
| **超管** | 全校 | 全校总览 → **学院维度表**（可下钻）→ 教研室 → 缺失清单 |
| **学院** | 本院 + 下轄教研室 | 本院总览 → **教研室维度表** → 教师明细 → 缺失清单 |
| **教研室** | 本室 | 本室总览 → **教师明细（仅本室）** → 本室缺失清单 |

- 范围判定复用现有 `_scope_args(principal)` / `VisibilityClause`（已有），**不新造权限码**。
- 维度表只在有下級时出现（教研室端不显示"教研室维度表"，避免 1 行的废表）。

## 4. 页面结构（三端同构，避免反人类）

```text
统计分析
├─ 顶部筛选：学年 ▾   范围（超管：全部学院 ▾ / 学院：本院锁定 / 教研：本室锁定）  [刷新]
├─ 指标卡（4~5 张）：档案总数 · 本学年 · 待处理 · 逾期 · 完成率
├─ 趋势：近 6 个学年"归档数量"折线
├─ 主表（按角色切换）：
│    超管/学院 → 维度表（学院 / 教研室）｜ 点击行 = 下钻到该范围的教师明细
│    教研室     → 教师明细表（本室）
│    列：应提交 / 待提交 / 审核中 / 已退回 / 已归档 / 逾期 / 完成率（进度条）
├─ 缺失清单：未提交的档案（标题/负责人/截止/逾期天数）
└─ 维护档案来源分布：手工上传 / 维护生成 / 项目生成
```

界面约定（响应式）：
- 窄屏（<1280px）指标卡 2 列、表格横向滚动；宽屏 5 列。
- **空数据**给 `el-empty` 明确文案（如"本学年暂无数据"），不留半张表。
- 无权限的块**整块不渲染**（不是渲染后 403 报错）。
- 所有数字口径与后端一致，前端不再二次过滤。

## 5. 端点（全部复用，尽量不加新端点）

| 端点 | 用途 | 改动 |
|---|---|---|
| `GET /statistics/overview?year=` | 指标卡 | 口径改 `archive`/`maintenance_item` 驱动 |
| `GET /statistics/trends` | 趋势 | 保持 |
| `GET /statistics/colleges?year=` | 超管维度表 | 保持（超管） |
| `GET /statistics/departments?year=&college_id=` | 学院维度表 / 超管下钻 | 学院端强制本院 |
| `GET /statistics/missing?year=&limit=` | 缺失清单 | 保持 |
| `GET /maintenance/statistics/overview` | 维护口径（来源分布） | 保持 |
| ~~`maintenance/teachers`~~ | 教师明细 | 由维度表下钻复用 `statistics/departments` 的教师级返回，或保留旧端点 |

## 6. 实施步骤（每步可独立验收）

1. **后端口径**：`statistics_service.overview/dimension_stats` 全面改为 `archive`+`maintenance_item` 驱动；
   补"教师明细"范围裁剪（教研=本室）。
2. **前端重做** `StatisticsView.vue`：按 §4 结构重写（单页、三端同构、角色切换主表）。
3. **空态与权限**：无权限块不渲染；空数据 `el-empty`；错误统一 `ElMessage` + 页面级 alert。
4. **门禁**：ruff / pytest / mypy + vue-tsc / eslint / vitest / build。
5. **线上验证**：超管 / 学院 / 教研三个账号各看一遍，核对同一学年下"档案总数 / 已归档 / 完成率"三者
   呈"超管 ≥ 学院 ≥ 教研"的**包含关系**，且与档案中心、项目进度的数字一致。

## 7. 验收标准

- 三端各自只看到自己范围内的数据（后端强制，前端不可越权）。
- 同一指标在不同块口径一致；与「档案中心」「项目进度」的数字一致。
- 无空白页、无半张表；筛选切换有 loading；空数据显示明确文案。

## 8. 实施记录（2026-10-05）

### 8.1 后端（已部署 + 三账号验证）
- `statistics_repository.item_stats_total` / `item_stats_by_dimension` 改以 **`maintenance_item`** 为源，
  维度列改为 archive 维度（year/college/department/category；responsible = `MaintenanceItem.user_id`），
  并用 **与档案完全相同的可见性子句**（`spec_clauses`）过滤。
- `statistics_service.overview` / `dimension_stats` / `trends` 全部传入 `spec_clauses`。
- **维护统计范围裁剪**：`maintenance_stats_service` 新增 `_resolve_department`，
  教研室管理员（`DataScope.DEPARTMENT`）在 `college_overview` / `teacher_rows` 一律被强制锁到本室，
  学院 / 超管仍可自由下钻；`GET /statistics/maintenance/overview` 新增 `department_id` 查询参数。
- 验证（2026-10-05 线上实测，`year=2026`）：`overview` 三端为
  **超管 18/11/6 · 学院 18/11/6 · 教研 17/11/6**（档案/应提交/已归档，完成率 54.5%），
  满足 超管 ≥ 学院 ≥ 教研；`colleges` → 计算机学院 18/11/6，`departments` 学院端
  → 软件教研室 17/11/6 + 计算机学院 1/0/0；教研室维护明细被裁剪为本室 3 人（学院/超管为 4 人）。

### 8.2 前端（`StatisticsView.vue` 全量重写）
- 结构：筛选（学年 ▾ + 数据范围标签 + 刷新）→ 5 张指标卡 + 状态分布 →
  近 6 学年归档趋势 → 主表（按角色）→ 缺失清单 → 维护项来源分布。
- 主表按角色：超管 = 学院维度（点行下钻教研室 → 教师）；学院 = 教研室维度（点行下钻教师）；
  教研 = 本室教师明细。面包屑可回退，教师明细带姓名查询与分页。
- 维度表列：名称 / **档案数** / 应提交 / 待提交 / 审核中 / 已退回 / 已归档 / 逾期 / 完成率（进度条）；
  表头带「点击行下钻」提示。
- 线上实测：超管 全校→计算机学院→软件教研室→教师明细 三级下钻、学院端教研室维度、
  教研端本室教师明细，三端界面与数字均与后端一致。
- 空数据一律 `el-empty`；`scope === 'self'` 整块渲染「无统计权限」空态；窄屏指标卡 2 列、表格横向滚动。
- `api/business.ts` 新增 `fetchStatisticsTrends`，`fetchStatisticsDepartments` 支持 `college_id`；
  `api/maintenance.ts` 的 `fetchMaintenanceOverview` 支持 `department_id`。

### 8.3 死代码清理
- 后端 `statistics_repository`：删除从未被调用的 `_item_aggregates` 及仅它使用的常量
  `EXCLUDED_FOR_REQUIRED` / `SUBMITTED_ITEM_STATUSES` / `REVIEWING_ITEM_STATUSES` / `COMPLETED_ITEM_STATUS`；
  `_item_scope` / `_item_conditions` / `_join_task` / `PENDING_ITEM_STATUSES` 仍被缺失明细与工作台待办使用，**保留**。
- 前端：`ProjectConfigPanel.vue` 未使用的 `deadlineText`、`TaskCenterView.vue` 未使用的
  `openArchiveReviewFormInstance` 导入已删除（eslint 0 warning）。

### 8.4 门禁
- 后端：ruff 全绿；pytest 590 passed / 9 本机无 PG 的环境红 / 10 skipped（新增 1 条范围裁剪用例）；mypy 19 条历史欠债（本次未新增）。
- 前端：vue-tsc 0、eslint 0 error 0 warning、vitest 157 passed、vite build 成功。

## 9. 续：缺失清单迁移到 `maintenance_item`（2026-10-05 第二轮）

### 9.1 为什么要动
第一轮只把「指标卡 / 维度表 / 趋势」换成 `maintenance_item`，**缺失清单仍在读旧表
`archive_annual_task_item`**（Phase 34 后不再产生新数据）→ 三端都显示「0 项」，与「待处理」
卡片数字对不上。

### 9.2 改动
- `statistics_repository.missing_items` 重写为 **`maintenance_item` + `archive`**（join 保证
  「未删除 + 非 void」口径），状态取 `pending/draft`（与指标卡「待处理」**完全同源**）；
  标题取 `archive.name → archive_form.name → 维护项 #id`；新增 `_maintenance_scope` 按
  ALL/COLLEGE/DEPARTMENT/SELF 裁剪数据范围。
- `due_soon_count`、`pending_task_summaries` 同步迁到 `maintenance_item`（同属「未提交」家族）。
- `MissingItemRow.task_id` / `WorkbenchTaskItem.task_id` 改为可空（维护链路口径没有任务项）。
- `dashboard_summary` 补传 `spec_clauses`（此前漏传 → 指标卡退化成全校口径）。
- 前端：缺失清单状态标签改用 `maintenance_status`（显示「待维护 / 草稿」而非「待提交」）。
- 顺手修掉发现的两个真 bug：
  1. `_task_item_rows` 对 `task_id=None` 做 `int()` → 教师工作台 500（已修 + 回归用例）；
  2. `file_type_distribution` 漏 join `ArchiveFile` → 笛卡尔积，文件类型计数被放大 N 倍
     （线上实测 2026 学年由错误的 25 修正为与「有当前有效版本的档案数」一致的 9）。

### 9.3 验证（线上 + 真实 PostgreSQL 集成测试）
- 线上三端 `missing` 均返回 **4 项**，与 `overview.pending_count = 4` 一致；
  行内含 标题 / 负责人 / 学院 / 教研室 / 栏目 / 截止 / 逾期天数 / 状态（待维护）。
- `test_statistics_integration` 之前**从未真正跑通过**（asyncpg 不支持一次 execute 多条语句 +
  conftest 固定指向不可达库），本轮已修好并用 SSH 隧道 + 线上临时库**实跑通过**：
  应提交 5 / 已提交 1 / 待处理 4 / 已归档 1 / 完成率 20%；软删档案 → 应提交 4、完成率 0；
  恢复 → 5 / 20%；教师 SELF 可见性；文件类型 5；缺失明细 4；Dashboard 待办；导出 xlsx。
