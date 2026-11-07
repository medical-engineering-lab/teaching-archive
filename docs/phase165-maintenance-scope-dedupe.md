# Phase 165：维护档案判重收敛（scope × 档案状态）

> 2026-10-19。承接 Phase 162（提前提交后新周期）与 Phase 163（撤销 = 整档物理删除）。
> 本文只讲**判重**：什么时候允许再配一份、什么时候不允许、为什么不允许。

## 1. 现场与根因

现场：同一教师、同一张表，已经提交并归档过一份维护档案；再点「新增维护档案」——
要么什么也没建，要么只回一条「已有待维护的记录」，说不清为什么。

根因不是某一条判断写错，而是判据一直挂在**错误的维度**上：

| 位置 | 当时判的是什么 | 后果 |
|---|---|---|
| `assignment_find_self()` | `user_id + form_id`，取 `id desc` 最新一条 | 含已归档的旧周期；也不看组织 |
| `create_assignments()` | `user_id + form_id + department_task_id` | 不看组织、不看档案状态 |
| `uq_maintenance_assignment` | `(department_task_id, user_id, form_id)` | 任务通道三列非空 → 第二条插不进去 |

三条叠起来：新周期既建不出来，也说不出原因。

## 2. 判据

```text
maintenance_scope = (teacher_id, form_id, college_id, department_id)
```

- `year` / `term` **不进** scope（跨学年草稿是另一单）；
- `form_id = None`（仅附件）与 `0` 归一；
- 只适用于 `archive_type = MAINTENANCE`；
- **以档案状态为准，不以某条 `assignment` 是否 `cancelled` 为准** ——
  撤销只改了配置行状态、档案还在 `draft` 时，那份档案仍然是「手上有一份」。

| 当前状态 | 是否允许新配置 |
|---|---|
| `archive.status = draft / submitted / reviewing / rejected` | 不允许 |
| `archive_id IS NULL`（配置了但没建档） | 不允许 |
| `archive.status = archived` + 材料已结束 | **允许** → 新周期档案 |
| `archive.status = void` + 材料已结束 | **允许** → 新周期档案 |
| 档案已软删 / 物理删除 | **允许** |
| `archived` / `void` 但材料仍是 `draft/pending/rejected` | 不允许（异常组合，先修复） |
| 未知状态（如 `completed`） | 不允许（不敢判就别放过去） |
| 同一教师同表，学院/教研室不同 | 两个 scope，互不阻挡 |

关键一条：**只提交了某份材料（`item.status = finalized`）但档案还是 `draft`，不算完成。**
必须等整档 `archive.status = archived`（维护档案是免审直归档，提前提交即整档归档）。

## 3. 分层：判据 / 查询 / 裁决

| 层 | 文件 | 职责 |
|---|---|---|
| 判据（纯函数） | `backend/app/services/maintenance_dedupe.py` | 状态矩阵、文案、优先级、`is_blocking` / `is_healthy_in_progress` |
| 查询（SQL） | `backend/app/repositories/maintenance_repository.py` → `list_scope_candidates()` | 捞候选行（两条分支：未建档按 item 归属 / 已建档按 archive 归属） |
| 裁决（接线） | `backend/app/services/maintenance_chain_service.py` → `find_blocking_maintenance_scope()` | 逐行问判据、按优先级挑一条报出来 |

拆三层的理由：判据可以脱离数据库测透（31 例纯函数测试）；SQL 只出现在仓库层；
两个通道共用同一个裁决入口，不会各写一套。

### 2.1 为什么「已建档」按 archive 的归属判

`assignment` / `item` 上的 `college_id` / `department_id` 会因**改派**漂移，
档案自己的 `responsible_user_id` / `college_id` / `department_id` 才是事实。
一个档案可能挂多条 item，用其中任意一条 item 的组织去判断都会错。

### 2.2 为什么「未建档」要求 `assignment_id IS NOT NULL`

`archive_id` 和 `assignment_id` 都空的 item 是「待挂接的游离材料」
（Phase 98 §2 自愈的输入），不是一份配置。拿它挡人会让配置永远建不出来。

## 4. 两个通道的结局

`create_assignments()`（学院 / 教研室下发）与 `create_self_assignments()`（教师自建）
用**同一个** `find_blocking_maintenance_scope()`：

| scope 命中 | 结局 |
|---|---|
| 档案 `draft` + 材料 `pending/draft/rejected` | `skipped`（正常在办，真幂等） |
| 有配置没建档 + 材料在办 | `skipped` |
| 配置 `cancelled` 但档案还开着 | `blocked`（历史坏账，不是「正常在办」） |
| 其余拦住的 | `blocked` + `blocked_details`（reason / archive_no / archive_status / deadline） |
| 没有命中 / 放行 | 新建 assignment + item（新周期由 165F 另开档案） |

`active` 配置但 item 缺失仍走 Phase 98 §2 自愈（只补 item）—— 它在判重**之前**，
因为那不存在「要不要新建」的问题，只是把丢了的材料补上。

### 4.1 旧任务链路的唯一索引

`department_task_id != NULL` 时，`uq_maintenance_assignment` 会挡住第二条 assignment。
按裁决**不用** `department_task_id = NULL` 绕过（那会让新配置脱离学院任务、
学院批次里再也看不到），也不改旧行 —— 用 SAVEPOINT 包住单条插入，捕获 `IntegrityError`
后记 `blocked`，原因是「旧任务链路不支持同一任务下配置新周期，请新建任务后再配置」。
只回滚这一条用户，不牵连同批其它人。

## 5. 并发：advisory lock

```sql
SELECT pg_advisory_xact_lock(hashtextextended(
  'maint_scope:' || :teacher_id || ':' || :form_id || ':' ||
  :college_id || ':' || :department_id, 0));
```

- 事务级锁，提交/回滚即释放，不需要手写解锁；
- key 拼在 **SQL** 里（`hashtextextended`），不用 Python `hash()` —— 后者跨进程随机化，
  两台 worker 会算出不同的锁，等于没锁；
- `form_id` 先归一（`None` → `0`），否则「仅附件」在两个通道会落到两把不同的锁上；
- 顺序固定：**加锁 → 查 scope → 建行**，同一个事务；
- 非 PostgreSQL 直接跳过；
- 取锁失败只记 `maintenance_scope_lock_failed` warning，**不阻断**写路径 ——
  但没有唯一索引兜底，静默失败等于悄悄退化成「只做应用层查重」，所以必须留痕。
  用 SAVEPOINT 包住是为了失败后事务仍可用（PG 里一条语句失败会 abort 整个事务）。

## 6. 周期建档统一（165F）

原来「只按 `series_key` 取档案」的逻辑散在三处：
`_create_archive_for_item()` / `_create_plain_archive_for_item()` /
`create_self_assignments._link_series()`。Phase 162 只补了第三处 ——
于是「下发 / 直配」建出来的材料仍会挂到已归档的旧档案下，
表现为「新建成功但档案里看不到、也编辑不了」。

现在三处共用 `_get_or_create_item_series_archive()`：

- base 档案 `draft` → 复用；
- 任何非 `draft` → 不改旧档案，另开周期档案：
  `series_key` 追 `:cycle=<item_id>`（对该 item 稳定，重复调用命中同一条）、
  `archive_no` 允许 `.I / .II`、状态 `draft`；
- `college_id` / `department_id` / `year` 取 **item 自己的**值（改派后材料跟着材料走）。

## 7. 前端（165G）

- 两个面板都读 `blocked_details`，用**同一份**文案函数
  `frontend/src/utils/maintenanceBlocked.ts`；
- 显示：原因（后端口径）+ 档案号 + 当前状态 + 截止时间；
- 多条时只报第一条并补「共 N 条」（一次配多位教师时，十行提示没人读得完）；
- 「已新增 / 已跳过」保留，**不再**出现「已恢复 / 已重新生成 / 复活」；
- 不新增按钮，教师端仍没有自建以外的入口。

## 8. 测试

| 文件 | 覆盖 |
|---|---|
| `backend/tests/test_phase165_scope_dedupe.py`（31） | 纯函数状态矩阵、优先级、`is_blocking`、文案字面 |
| `backend/tests/test_phase165b_scope_query.py`（35） | 查询优先级与「命中 ≠ 拦住」、SQL 口径（`IS NULL` / 只认 MAINTENANCE / 不看 year-term / 保留软删）、锁 key / 归一 / 非 PG 跳过 / 失败不阻断、同 scope 只成功一次、周期建档，`parse_series_form_id` 不受 `:cycle=` 影响 |
| `backend/tests/test_phase163a_no_revive.py`（19） | 两个通道按 scope 的结局、旧账零写入、源码守卫（无复活写法 / 单一判重入口 / 禁用 `if hit:` / 先加锁再判重） |
| `frontend/src/phase165BlockedNotice.spec.ts`（12） | 文案拼装与兜底、`void` → 「已撤销」、两面板共用一份 |

## 9. 门禁实值

| 门禁 | 结果 |
|---|---|
| `pytest -q` 全量 | **2518 passed / 9 failed / 10 skipped**；9 条全是 `ConnectionRefusedError`（本机无 PostgreSQL 的既有基线，均不在改动面） |
| `ruff check app tests scripts` | exit 0 |
| `mypy app` | 15 errors，与基线同数、零新增 |
| `vitest run` | **1145 passed / 103 files** |
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error |

## 10. 不变式

1. `year` / `term` **不进** scope。
2. 不用 `assignment.status == cancelled` 判放行。
3. `uq_maintenance_assignment` **不删**（旧任务链路还靠它）。
4. 项目档案 `create_project` 链路不动。
5. 教师端不新增自建入口。
6. `hit is not None` **不等于**「拦住」—— 一律走 `is_blocking()`。

## 11. 已知边界

1. **本机没有 PostgreSQL**：advisory lock 与 `NULLS DISTINCT` 这类只在真库成立的行为，
   由「源码 + 桩」验证，未经真库并发压测。首次上线时建议挑一个低峰窗口，
   用两个并发请求打同一个 scope 验一次。
2. **旧任务链路的新周期**仍不可用（唯一索引挡住），需要「新建任务」或后续做
   `cycle` / `round` 迁移 —— 本批明确不做。
3. **`blocked_details` 只报第一条**是显示层的取舍；接口里条数是全的。
4. 数据库层没有「同一 scope 只能有一轮未完成档案」的硬约束。要的话得加
   `maintenance_scope` 表 + 唯一索引，属后续（先跑一段时间看是否还有漏网组合）。
5. 维护档案仍是**免审直归档**：整档提前提交后立刻允许下一轮；
   单份材料提交但整档没归档时不允许下一轮。若将来要改成「审核通过才允许下一轮」，
   判重本身不用改（它只看 `archive.status`）。
