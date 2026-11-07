# Phase 124 · 三年模拟档案（清理脚本 + 生成脚本）

> **状态**：脚本 + 测试已落地；**已于 2026-10-16 19:19–19:35 在线上执行**
> （清空 + 生成 2024/2025/2026 三年 —— 见 **§11**）。本批**不改 `app/` 业务代码**；
> 但执行时暴露 **2 处脚本缺陷 + 1 处服务层缺陷**，均已记档（§11.2–§11.4）。
>
> **口径铁律**：本批所有规模与 FK 结论**一律取「一条实测 SQL」**，不沿用任何估算。
> 与开工单不一致的 5 处已逐条按实测纠正（见 §5）。

## 1. 目标

用两个**可重复、可整体回滚**的脚本，重建一套「可识别、可整体清除」的三年模拟档案，
供演示「材料清单 / 删除分级 / 审核退回」等流程：

| 脚本 | 作用 | 默认模式 |
|---|---|---|
| `backend/scripts/clear_archives.py` | **只清档案域**（组织 / 用户 / 栏目 / 表目录 / 权限 / 配置全保留） | `dry-run` |
| `backend/scripts/seed_three_year_demo_archives.py` | 走**服务层建档入口**建 3 学年 × 50 份演示档案 | `dry-run` |

前缀 `DEMO-` 写死（项目档案编号）；维护档案编号由服务层生成（`M-…`），用 `series_key` 做幂等。

## 2. 开工前「四条硬要求」——逐条落实

| # | 要求 | 落实位置 | 证据 |
|---|---|---|---|
| 1 | **pg_dump 备份**，脚本自检 dump 存在，否则拒绝 `--apply` | `clear_archives.py::_check_dump` + `run(apply=True)` 前置 | 无 `--dump-file` → `rc=2`；路径不存在 → `rc=2`；文件为空 → `rc=2`（3 条测试） |
| 2 | **记基线 count** | §3.1 表（2026-10-16 实测，与开工单 8 项逐项吻合） | 见 §3.1 |
| 3 | **规模口径用「一条实测 SQL」为准** | §4.2 模型 + §5 差异表 | `select a.archive_type, count(distinct a.id), count(m.id) from archive a left join maintenance_item m on m.archive_id = a.id group by 1` |
| 4 | **逐路径 `git add`；只加脚本 + docs** | §10 提交清单 | 未触碰 `backend/app/`、`frontend/` |

## 3. 阶段 1 · 清理脚本 `scripts/clear_archives.py`

### 3.1 清理范围与基线

**清（11 步，逐表显式 `DELETE`，不用 `CASCADE`）**：`archive_member_attachment` /
`archive_form_attachment` / `archive_form_pdf` / `archive_form_data` / `archive_revision` /
`archive_version` / `archive_file` / `maintenance_item` / `archive_form_instance` /
`archive_member` / `archive_view_grant` / `review_record` / `archive`。

**登记不动**（各有理由，写死在 `REGISTER_ONLY`）：

| 表 | 为什么不动 |
|---|---|
| `maintenance_assignment` | **无 `archive_id` 列**，无法按档案界定；且保留它反而让 seed 的「复活既有配置」通道可用（`create_assignments` 复用同 `(user, form)` 的旧配置行） |
| `task_batch` | 档案的**父级**（`archive.project_id → task_batch` 是 SET NULL），属「任务域」 |
| `department_task` | 属「任务域」，且 `maintenance_assignment.department_task_id` 指向它 |

**保留**（不在档案域内）：`archive_category` / `archive_form` / `archive_form_version` /
`archive_annual_task` / `archive_annual_task_item` / `sys_user` / `sys_role` /
`department` / `academic_year`。

清空前基线 count（2026-10-16 实测，与开工单给的 8 项**逐项吻合**）：

| 表 | 行数 | 表 | 行数 |
|---|---|---|---|
| `archive` | 50 | `archive_version` | 118 |
| `maintenance_item` | 101 | `archive_revision` | 187 |
| `archive_form_instance` | 137 | `archive_member` | 67 |
| `archive_form_attachment` | 14 | `archive_file` | 128 |

### 3.2 FK 安全顺序（**实测图**，不是估算）

- **环只有 2 个**（都经 `archive` 的两个**可空**指针）：
  - `archive.current_version_id → archive_version`（SET NULL）× `archive_version.archive_id → archive`
  - `archive.maintenance_item_id → maintenance_item`（SET NULL）× `maintenance_item.archive_id → archive`

  ⇒ 第 ① 步 `UPDATE archive SET current_version_id = NULL, maintenance_item_id = NULL` 先断环。
  （SET NULL 本来也会兜住，显式断环是让顺序**不依赖「谁先谁后」**。）
- **`archive_file` 被 2 条 RESTRICT 钉住**（真正常见的坑）：
  - `archive_version.file_id → archive_file` **RESTRICT**
  - `archive_member_attachment.file_id → archive_file` **RESTRICT**

  ⇒ `archive_file`（⑦）**必须晚于** `archive_version`（⑥）与 `archive_member_attachment`（②）。
  其余指向 `archive_file` 的两条（`archive_file.source_file_id`、`archive_version.pdf_file_id`）是 SET NULL，不阻塞。

### 3.3 dry-run / `--apply` 契约

| 模式 | 行为 | 退出码 |
|---|---|---|
| `--dry-run`（默认） | 逐表 `SELECT count(*)` 报影响面；**不发任何写语句** | 恒 `0` |
| `--apply` | 先过 dump 自检 → 每表**独立事务** `DELETE`，逐表报数 | 全成功 `0`；任一步失败即停 `1`；dump 自检不过 `2` |

失败时打印**已完成的步 + 行数**，并给出 `pg_restore` 回滚命令；**不做 `DROP TABLE` / 不重建库**。

### 3.4 dump 自检的口径（易踩）

容器内只能看到**容器可访问**的路径。**生产 backend 容器无主机 bind mount**（只有具名卷 `storage-data`），
所以主机侧 `> /root/*.dump` 在容器内**看不见**。推荐：

```bash
docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams \
  | docker exec -i tams-prod-backend-1 sh -c 'cat > /data/storage/tams-pre-seed-<ts>.dump'
```

## 4. 阶段 2 · 生成脚本 `scripts/seed_three_year_demo_archives.py`

### 4.1 为什么必须走服务层（不再直插 `Archive(...)`）

旧版**直接 `Archive(...)` 插库**，绕过了建档链 → 生成物**没有材料清单 / 负责人 / 截止日期 / 学年**，
演示「材料清单 / 删除分级 / 审核退回」时是空壳。本版改走**服务层建档入口**：

| 档案类型 | 服务层入口 |
|---|---|
| 维护档案 | `maintenance_chain_service.create_assignments(...)` → `start_fill_item(item_id)` |
| 项目档案 | `maintenance_chain_service.create_project(...)` → `configure_project(...)`（**逐表逐人**配置） |

源码审查守卫：脚本里**不得**出现 `Archive(` 直插构造（测试 `test_script_is_not_empty_shell_anymore`
用「剥掉所有三引号串 + 负向后视排除 `PlannedArchive(`」的方式断言）。

### 4.2 规模模型（**一条实测 SQL 的结论**）

```sql
-- 一份档案 ──1:1── 一张表；──1:N── N 份材料（N = 该表负责人数）
select a.archive_type, count(distinct a.id) archives, count(m.id) materials,
       count(distinct m.form_id) forms
from archive a left join maintenance_item m on m.archive_id = a.id group by 1;
-- 2026-10-16 线上：MAINTENANCE 25 档 / 30 材料（21 档是 1 表×1 人）；
--                  PROJECT    25 档 / 71 材料（21 档是 1 表×3 人）⇒ 101
```

⇒ 本批目标（3 学年）：

| 项 | 每学年 | 3 学年 |
|---|---|---|
| 档案 | 50（维护 25 + 项目 25） | **150** |
| 材料 | 100（维护 25×1 + 项目 25×3） | **300** |
| 项目成员行 | 75（25×3） | **225** |

### 4.3 两条**实测约束**（不是设计偏好）

| 约束 | 为什么 |
|---|---|
| **同年 (教研室, 表) 唯一** | `build_series_key` 的分组键含 `department` / `form` / `year`；同键会收敛成同一份档案 |
| **跨学年 (负责人, 表) 唯一** | 幂等真源 `uq_maintenance_assignment(department_task_id, user_id, form_id)` **不含 `year`** → 同一 (负责人, 表) 跨学年会被 `create_assignments` 判「已存在」而**跳过**，该学年就少一份档案 |

脚本用 `owner = room.user_ids[(i // room_count + k) % len(room.user_ids)]`（`k` = 学年序）同时满足两条。

### 4.4 幂等

`decide(plan, existing)` 纯函数：维护档案命中 `series_key`、项目档案命中 `archive_no` → `skip`，
否则 `create`。`--cleanup` 走**软删**（置 `deleted_at`），并写 `seed_demo_archive` /
`cleanup_demo_archive` 审计。

### 4.5 操作主体

- 项目 / 维护建档 = `SUPER_ADMIN` principal（`resolve_super_user_id` 自动取，线上仅 1 个，`id=4`）；
- **维护档案的 `start_fill_item` 必须用负责人本人 principal** —— 它内部经 `_load_mine`
  校验 `item.user_id == principal.user_id`，用超管会 403。

## 5. 与开工单的差异（**逐条按实测纠正**）

| # | 开工单说法 | 实测 | 处置 |
|---|---|---|---|
| 1 | 组织「4 学院 / 7 教研室」 | **6 学院 / 10 教研室**（在职 ≥3 人） | 脚本**不写死**组织，运行时只读；离线取证按实测形状喂 |
| 2 | FK「含 3 个环」 | **只有 2 个环**；其余顺序要求由 RESTRICT 边驱动 | 文件头写明「按实测写死」 |
| 3 | 维护材料「30」 | 单档分布：**21 档是 1 表×1 人** ⇒ 25 档 25 材料（开工单的 28/30 是不同口径） | §4.2 模型定稿为「1 表 × N 人 = N 材料」 |
| 4 | 「`archive_file` 可晚插」 | 被 **2 条 RESTRICT** 钉住（⑥ / ② 都持有它） | ⑦ 明确晚于 ②⑥，并有测试断言 |
| 5 | 「跑脚本无需特别口径」 | **维护建档跨学年必须换 (负责人, 表)**，否则被幂等索引跳过 | §4.3 写入脚本 + 测试 |

## 6. 门禁实值（2026-10-16，本批定稿后**跑最后一次**）

| 门禁 | 实值 | 判定 |
|---|---|---|
| `ruff check app tests scripts` | `All checks passed!` | ✅ |
| `mypy app` | **14 errors / 5 files** | ✅ 与 2026-10-13 基线**逐文件一致**（全是历史债：`review_grants` / `archive_entry_service` / `archive_service` / `form_pdf_service` / `task_service`），**零新增** |
| `pytest -q`（全量） | **9 failed / 2104 passed / 10 skipped**（59.26s） | ✅ 9 条**全为** `ConnectionRefusedError[WinError 1225]`（本机无 PostgreSQL），与基线逐条一致 |
| `coverage_delta.py` | `60.91% → 65.58%`（+4.66pt），无 ⚠ 文件 | ✅ 退出码 `0`（总覆盖未下降） |
| 前端 `fe_gate.cjs` | `tsc exit=0` / `lint 0 errors 3 warnings`（`ArchiveOverviewTab.vue` 存量）/ `vitest 82 files / 764 tests passed` | ✅ 本批**前端零改动**（`git status -- frontend` 为空） |
| 本批两个测试文件 | `test_phase124_clear_archives.py` + `test_phase97_demo_seed.py` = **38 passed** | ✅ |
| 行尾 / BOM（字节级，另起进程） | 4 个文件 **CRLF=0 / loneCR=0 / BOM=0**（纯 LF，符合 `backend/**/*.py` 约定） | ✅ |

### 6.1 顺带修掉的一个**显示层真缺陷**

`run_dry` 的标注判据原为 `name.startswith("archive")` → 把 `archive_member_attachment` /
`archive_file` / `archive_version` … **全误标成「→ 置 NULL」**（它们其实是 `DELETE`）。
判据改为 `name.startswith(f"{BREAK_CYCLES_TABLE}（")`，并补测试
`test_dry_run_labels_only_break_cycle_as_null`。

**反向对照**（证明测试非空转）：临时把判据还原成旧写法 → 该测试**红**
（`1 failed, 15 passed`）；还原后 **`16 passed`**，备份 md5 与还原后 md5 一致。

## 7. 证据：dry-run 输出

### 7.1 离线等价 dry-run（本机可复算）

本机无 PostgreSQL；生产机 SSH 口令 `DEPLOY_PWD` **不在本会话环境中** ⇒ 线上 dry-run 无法执行（见 §7.2）。
改用**同一份脚本 + 假会话 / 假上下文**跑同一条 dry 路径（真跑 `run(apply=False)`），
计数喂 2026-10-16 实测值。取证脚本：`D:\work\_diag\p124_offline_dryrun.py`。

清理脚本 dry-run 打印（节选 —— 顺序即 FK 安全顺序）：

```
dry-run：**未写库**。以下为「按 FK 安全顺序」的逐表影响面
  → 置 NULL     50 行  archive（置 NULL：current_version_id IS NOT NULL OR maintenance_item_id IS NOT NULL）
        将删     14 行  archive_form_attachment
        将删    187 行  archive_revision
        将删    118 行  archive_version
        将删    128 行  archive_file          ← 晚于持有它的 ② 与 ⑥
        将删    101 行  maintenance_item
        将删    137 行  archive_form_instance
        将删     67 行  archive_member
        将删     50 行  archive                ← 永远最后
```

`--apply` 自检（不给 dump / 给不存在路径）→ **退出码 2 = 拒绝**（两例均打印拒绝原因与正确命令）。

生成脚本计划（喂实测形状：3 学年 / 10 教研室 / 前 25 张表）：

```
计划（3 学年 × 50 份 = 150 份档案）
  2025：档案 50（维护 25 + 项目 25） → 材料 100（25×1 + 25×3）；成员 75
  2026：档案 50（维护 25 + 项目 25） → 材料 100（25×1 + 25×3）；成员 75
  2027：档案 50（维护 25 + 项目 25） → 材料 100（25×1 + 25×3）；成员 75
  合计：档案 150（维护 75 + 项目 75） → 材料 300；成员 225
  幂等前置检查：将建 150 份；已存在跳过 0 份
  前缀判据自检（`DEMO-`）：项目档案编号 75/75 命中
独立复算（脚本外）：① 同年 (室, 表) 唯一 通过；② 跨学年 (负责人, 表) 唯一 通过（75/75）；③ 前缀 全命中
```

### 7.2 线上 dry-run：**未执行**（需授权 + 凭据）

两条脚本的真实 dry-run 都要**在生产 backend 容器内**执行（`--dry-run` 也要连库取计数）：

```bash
# 1) 送脚本进容器（用完即删）
docker cp backend/scripts/clear_archives.py           tams-prod-backend-1:/tmp/
docker cp backend/scripts/seed_three_year_demo_archives.py tams-prod-backend-1:/tmp/
# 2) dry-run（不写库）
docker exec -e PYTHONPATH=/app tams-prod-backend-1 python /tmp/clear_archives.py --dry-run
docker exec -e PYTHONPATH=/app tams-prod-backend-1 python /tmp/seed_three_year_demo_archives.py --dry-run
# 3) 清理
docker exec tams-prod-backend-1 rm -f /tmp/clear_archives.py /tmp/seed_three_year_demo_archives.py
```

> ⚠️ **对线上容器做任何操作（含只读 + 往 `/tmp` 传文件）先拿用户授权**（项目既定纪律）。
> 本会话 `DEPLOY_PWD` 未提供 ⇒ **未执行**，也未做任何容器改动。执行与否由用户拍板。

## 8. 风险 / 回滚

| 风险 | 缓解 |
|---|---|
| 清错数据 | 只清档案域白名单；组织 / 用户 / 栏目 / 表目录 / 权限 / 配置全保留；`--apply` 前强制 dump 自检 |
| 半截清理（中途失败） | 每表独立事务 + 失败即停 + 打印已完成步 + 给 `pg_restore` 命令 |
| 物理文件成孤儿 | **只登记不清**（`archive_file` 行删后对象留在 storage），交给既有 `scripts/cleanup_orphans.py`（另批） |
| 演示数据与真实数据混淆 | 项目档案编号前缀 `DEMO-` 写死；`series_key` 幂等；`--cleanup` 只**软删** |

## 9. 待办（未做 / 需授权）

1. **线上 dry-run 取真实输出** —— 需用户授权 + `DEPLOY_PWD`（§7.2 命令已备好）。
2. **`--apply`** —— 需单独授权（先 pg_dump，再 `--apply --dump-file <容器可见路径>`）。
3. **阶段 3 验收** —— count 对照（archive +150 / maintenance_item ~300 / instance ≈300）+ UI 抽查 +
   按学年横向对比（50/50/50），均在**部署后**做。
4. `docs/README.md` 第三节索引**已滞后 3 份**（`phase118b` / `phase122` / `phase123` 未登记）——
   本批只补 `phase124` 一行，其余待后续收口一并补齐（不属本次范围）。

## 10. 提交

| commit | 类型 | 内容 |
|---|---|---|
| ① | `feat(scripts)` | 清理脚本 `clear_archives.py` + `test_phase124_clear_archives.py` |
| ② | `feat(scripts)` | 生成脚本 `seed_three_year_demo_archives.py`（改走服务层）+ `test_phase97_demo_seed.py` 重写 |
| ③ | `docs(memory)` | 本文档 + 规模口径 + 实测账 + `docs/README.md` 索引行 |

**不部署**：本批只加脚本 + 文档；跑脚本是运维动作，需单独授权。

## 11. 线上首跑（2026-10-16 19:19–19:35）：**2 处脚本缺陷 + 1 处服务层缺陷**

用户授权后在生产真跑了一遍。**清空与生成都成功**，但首跑暴露了三个问题 ——
全都是「**文档写了线上未跑过**」导致的（§7.2 那句预警说对了）。

### 11.1 执行账（实测，不是估算）

| 步 | 动作 | 结果 |
|---|---|---|
| 备份 | `pg_dump -Fc` | 主机 `/root/tams-pre-clear-20261016_191901.dump`（820K）＋**容器可见** `/data/storage/tams-pre-clear-20261016_191901.dump`（838 851 B）＋ 本机副本 —— **三份** |
| 清理 | `clear_archives.py --apply --dump-file …` | **14 步 / 1218 行**，exit **0**（archive 52 置 NULL 后删） |
| 学年 | 补 `2024-2025`（走 **API** `POST /academic-years`，`id=4`） | **必需**：未配置的学年 `resolve_deadline(strict=True)` 会 400 |
| 生成 | `seed_three_year_demo_archives.py --apply --years 2024,2025,2026` | **150 档案 / 300 材料 / 225 成员**，exit **0**（新建 150・跳过 0・失败 0） |

**验收（库 + API 双向）**：`archive` **150**（MAINT 75 / PROJ 75）｜`maintenance_item` **300**｜
`archive_member` **225**｜`archive_form_instance` **75**（= 维护侧；项目侧待教研室「项目配置」时开）｜
每学年 25+25；`GET /archives` total=**150**、`?year=2024 / 2025 / 2026` 各 **50**。

### 11.2 缺陷① `ModuleNotFoundError: app.models.role`（**脚本**，已修）

`resolve_super_user_id` 写的是 `from app.models.role import Role` —— **该模块不存在**
（`Role` / `UserRole` 都在 `app.models.user`）。本机 pytest 抓不到：**测试按文件路径加载脚本，
而这句是函数体内的延迟导入**，dry-run 之前不会执行到。**已修**。

### 11.3 缺陷② 超管主体手搓 → 项目档案 25/25 全失败（**脚本**，已修）

`_super_principal` 手搓 `Principal(..., is_super=True)`，**没给 `data_scope`** ⇒ 取默认值 `SELF`；
而 `archive_service._validate_responsible` 的放行分支只看 `data_scope == ALL`
（`is_super` 不在该判据里）⇒ 项目档**全部** `BusinessError: 负责人超出数据范围`。
**已修为照请求链加载**：`identity_repository.get_user_with_roles_permissions` → `build_principal`
（由角色推出 `SUPER_ADMIN → ALL`，见 `app/core/auth.py:89`）—— 不再手搓，免得服务层再加判据又漏字段。

### 11.4 缺陷③ 项目批次号**秒级碰撞**（**服务层**，**未修 · 已登记**）

`maintenance_chain_service.create_project`（`:4346`）生成
`batch_no = PRJ-{学年}-{学院}-{int(now.timestamp())}`，而 `task_batch.batch_no` 有 **UNIQUE** 约束
⇒ **同一秒内建两个同院项目必撞**。首跑实测：**75 份项目档里 40 份**
`IntegrityError: uq_task_batch_no`（`Key (batch_no)=(PRJ-2026-17-1792149696) already exists`）。

- **真实影响**：真人在界面上一秒只会点一次 ⇒ 线上**几乎碰不到**；脚本 / 并发批量建**必碰**。
- **脚本侧绕行**：`PROJECT_SPACING_SECONDS = 1.05` 按秒错开，并钉了
  `test_project_spacing_workaround_pinned`（含「为什么要 sleep」的源码断言）。
- **服务层未改** —— 改它会动**生成编号的形态**（存量编号已落库），属单独裁决，不在本批。

### 11.5 新增守卫 3 条（防再退）

| 测试 | 钉什么 |
|---|---|
| `test_script_app_imports_all_resolve` | AST 静态取出脚本里**全部** `app.*` 导入并逐个真 import —— 缺陷①②这类「延迟导入 + 名字错」的通用防线 |
| `test_super_principal_is_loaded_not_hand_rolled` | AST 查**真代码**里不许有 `is_super=True`（注释/文档串不算），且必须出现 `build_principal` / `get_user_with_roles_permissions` |
| `test_project_spacing_workaround_pinned` | 间隔常量 ≥1.0s 且源码里留着 `uq_task_batch_no` 的理由 |

另：`_stub_reads` 里把 `PROJECT_SPACING_SECONDS` 置 **0**（并注明常量本身另有专门用例钉住）——
否则该测试文件会因 75 次真实 sleep 慢 **~80 秒**（实测 0.13s → 158s）。

### 11.6 门禁（本批 · 提交前新鲜实跑）

`ruff check scripts tests/test_phase97_demo_seed.py` **All checks passed**；
`pytest -q` **9 failed / 2181 passed / 10 skipped**（9 条全是 `ConnectionRefused`，与基线逐条一致；
通过数 2178 → **2181** = 新增 3 条）。
**本批不动前端、不动 `app/`** ⇒ 前端门禁与部署均未涉及。
