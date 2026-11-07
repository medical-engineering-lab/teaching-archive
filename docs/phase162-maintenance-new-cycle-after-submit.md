# Phase 162：提前提交后，同一张表还能再建（新周期档案）

> 基线 `1b82193`（Phase 161 之后）。**纯后端 + 测试**：不加接口、不改表结构、
> 不动前端、不改权限判据。
> 依据《给 WorkBuddy 的整改方案：维护档案提前提交后无法再次新增》（用户 2026-10-19）。

---

## 0. 现场与两个被否决的做法

教师点「新增维护档案」→ 选一张表 → **提前提交**（`submit_maintenance_archive` 把
`maintenance_item.status` 置 `finalized`、`archive.status` 置 `archived`）→ 再点
「新增维护档案」→ 选同一张表 → 返回 `skipped = 0 / created = 0`，**什么也没建**。

### 0.1 否决：只改 `assignment_find_self` 让它跳过终态 item

只让配置建出来是不够的。`create_self_assignments._link_series` 会按 `series_key`
命中**已归档的那条旧档案**，于是新 item 落到 `archived` 档案下：

- `list_self_assignments` 的 `visible_condition` 排除 `Archive.status == archived`
  → 新卡片在「我维护的档案」里**看不见**；
- `TeacherArchiveTabs` 按 `archive_status === 'archived'` 分桶 → 直接进「已归档」；
- `can_edit_maintenance_material` 对已归档档案下的材料返回只读 → 教师**编辑不了**。

功能等于没做成，只是把「看不见」从列表挪到了详情。

### 0.2 否决：复用旧 archive 再把它改回 `draft`

那会把旧归档材料重新暴露到「我维护中」，等于改写旧档案状态 + 把旧提交作废。

---

## 1. 目标行为（本批口径）

1. 旧材料仍是 `draft` → 重复新增仍 `skipped`，不重复建（真幂等）。
2. 旧材料已是 `finalized / archived / completed` → **允许**新增一条配置。
3. 旧 assignment、旧 item、旧 archive、旧提交版本、旧 PDF **全部只读**：
   不复活、不自愈、不改写、不删除。
4. 新配置必须挂到一条**新建的 `draft` 周期档案**上 —— 这样它才进得了
   「我维护的档案」、教师才编辑得了、提交得了。
5. 前端**零改动**：继续用 `MyMaintenancePanel.vue` 现有的按钮 / 弹窗 /
   `created / revived / skipped` 提示。
6. 不改 `assignment_find_self` 的 year/term 口径（跨学年草稿是另一单）。

---

## 2. 核心设计：新周期档案

`_link_series` 从「按 `series_key` 取/建」改成「**只复用 `draft` 档案**」：

```
base = get_or_create_archive_series(series_kwargs)          # 原口径，键不变
if base.status != draft:
    archive = get_or_create_archive_series(
        series_kwargs,
        series_suffix=f"cycle={item_id}",                   # 键尾追加
        allow_suffix=True,                                  # 允许 .I / .II
    )
    # 旧 base 一个字段都不动
```

- **键**：`MAINT:college=…:department=…:owner=…:category=…:form=…:year=…:cycle=<item_id>`。
  `item_id` 对同一条材料稳定 ⇒ 重复 link 命中同一条周期档案，不会每次点都新建。
- **编号**：`archive_no` 前缀必然与旧档相同（同人 / 同学年 / 同表），所以必须
  显式 `allow_suffix=True` 才会生成 `.I / .II`；普通首次建档仍是
  `allow_suffix=False`（撞号 = 重复建档 → 400）。
- **状态**：新档案由 `get_or_create_archive_series` 建成 `draft`，天然进
  「我维护的档案」。
- **为什么不用「旧档案 + 新 item」**：见 §0.1。

`series_suffix` 只放行内部形态 `cycle=<数字>`（长度 ≤ 40、不含冒号）：
`series_key` 有唯一索引 `uq_archive_series_key`，外部拼坏一次就是
「永远建不出档案」或「误命中别人的周期档案」。

### 2.1 与 `1b82193` 的关系（important）

Phase 161 之后那笔 `1b82193`（「放开新增我的维护档案命中终态 series」）删掉了
`_link_series` 里的 `archive_is_closed` 闸门 —— 它解决的是「撞 400」，
但把问题换成了「建出来但看不见 / 编辑不了」（§0.1）。

Phase 162 把这道理**补回结构里**，而不是靠抛错：旧档案永远不接受新 item
（`_link_series` 只复用 `draft`），只是不再 400，而是另开一条周期档案。
`ensure`（打开详情自动补建）侧的 `archive_is_closed` 闸门继续保持原样 ——
打开一条已归档档案的详情，不该凭空补出 draft 材料。

---

## 3. 代码改动

### 3.1 `backend/app/services/archive_entry_service.py`

| 函数 | 改动 |
|---|---|
| `_generate_maintenance_archive_no` | 新增 `allow_suffix: bool = False`，透传给 `archive_code_service.generate_archive_no`；默认值不变 |
| `_check_series_suffix` | **新增**：校验 `cycle=<数字>`（≤ 40 字、无冒号、纯数字），否则 400 |
| `get_or_create_archive_series` | 新增 `series_suffix` / `allow_suffix`；键尾追加后缀；`allow_suffix` 传给编号生成；建档审计 `detail` 补 `series_suffix` / `allow_suffix` |

### 3.2 `backend/app/services/archive_code_service.py`

`generate_archive_no` **只改注释**：`allow_suffix=True` 的适用面从「项目档案」扩到
「项目档案 + 维护档案的新周期」，逻辑一个字没动。

### 3.3 `backend/app/services/maintenance_chain_service.py`

`create_self_assignments` 的分支改成四条（顺序重要）：

```
existing 存在
├── existing_item 是终态（_ITEM_CANCEL_BLOCKED_STATUSES） → pass，落到「新建」
├── existing.status == cancelled                        → 复活原配置 + 原 item
├── existing_item 存在（非终态）                          → skipped（真幂等）
└── existing_item 缺失                                   → Phase 98 §2 自愈
```

- 终态判断**必须在 `cancelled` 之前**：否则「已撤销 + 已 finalized」会走复活，
  把旧 item 重置成 `pending`、`archive_id=None` —— 正是要禁止的「改写旧记录」。
- **不写 `existing = None` 再往下走**：后面的自愈分支要用 `existing.year` 和
  `session.scalar(...)`，置空只会换来 `AttributeError`（这是本批开工前那版未提交
  改动的错法，已 `git restore` 掉）。
- `skipped += 1` 仍在自愈分支之前，`test_self_heal_never_counts_as_skipped` 继续成立。
- `_ITEM_CANCEL_BLOCKED_STATUSES` 直接复用，不新写一份状态元组。
- `_link_series` 的参数抽成 `series_kwargs: dict[str, Any]`，两次调用不会参数漂移。

### 3.4 前端

**零改动**（`git status --porcelain -- frontend/` 为空）。

---

## 4. 测试

| 文件 | 覆盖 |
|---|---|
| `test_phase103_material_term_idempotency.py` §4 | 已提交后新建周期（`created=1` / `skipped=0` / 新 item 挂新周期档案 / 第二次调用带 `series_suffix=cycle=<item_id>` 与 `allow_suffix=True` / 旧 item 六个字段不变）；`finalized`、`archived`、`completed` 三态参数化；`draft` 仍 `skipped` 且不碰建档入口；active 无 item 仍自愈；`cancelled + draft` 仍复活；`cancelled + finalized` 不复活、不改写；**assignment 已删但旧档案还在（archived）→ 也开周期档案** |
| 同上（桩） | `_CtxSession` **刻意不提供 `scalar`** —— 新周期路径误落进自愈分支会直接 `AttributeError`，比补桩更能证明分支结构（§5.1.8 的要求） |
| `test_phase101_void_archive_and_amend_guard.py` | 周期档案 `generate_archive_no` 收到 `allow_suffix=True`、`series_key` 以 `:cycle=9901` 结尾、`status=draft`、`:form=` 仍解析为 7；非法后缀（`cycle=abc` / `foo=1` / `cycle=1:inject` / `cycle=` / `cycle=1x`）全部 400；源码断言改为 `allow_suffix: bool = False` + `allow_suffix=allow_suffix` |
| `test_phase39_archive_no.py` | 维护档案撞号默认仍 400；`allow_suffix=True` 撞号 → `.I`；base + `.I` 都占 → `.II` |
| `test_phase64_maintenance_archive.py` | `parse_series_form_id("MAINT:…:form=7:year=2026:cycle=9901") == 7`（`form=0` 仍 `None`） |
| `test_phase118_create_assignments.py` | `test_existing_row_is_revived_and_item_reset` 的旧 item 由 `archived` 改 `draft`：终态不再作为复活源，「撤销后复活」本身继续验证 |

---

## 5. 门禁（实值）

后端（`backend/.venv`）：

| 门禁 | 结果 |
|---|---|
| `pytest`（六个定向文件） | **234 passed** |
| `pytest -q`（全量） | **2425 passed / 9 failed / 10 skipped**；9 条全是 `ConnectionRefusedError`（本机无 PostgreSQL 的既有基线，均不在本批改动面） |
| `ruff check app tests` | exit 0，`All checks passed!` |
| `mypy app` | **15 errors，与基线同数、零新增**（`archive_entry_service.py:3631` 那行在 HEAD 里同样报错，只是行号从 3591 移到 3631） |

前端：`git status --porcelain -- frontend/` **为空**（本批没碰前端，按交办单不跑 `tsc / vitest / build`）。

---

## 6. 不变式（改坏了就是回归）

1. 任何路径都**不得**把 `archive.status` 从 `archived` 改回 `draft`。
2. 任何路径都**不得**改写终态 item 的 `status / archive_id / submitted_at /
   reviewed_at / entry_no / form_instance_id`。
3. 首次建档仍然 `allow_suffix=False`：同人同学年同表第二份**不会**被偷偷加后缀。
4. 周期档案的键必须能被 `parse_series_form_id` 正常解析（`:form=` 在前，`:cycle=` 在后）。
5. `draft` 档案 + `draft` item 的重复新增必须仍然 `skipped`（幂等不能被新周期逻辑吃掉）。

---

## 7. 已知边界（本批**不**处理）

1. `assignment_find_self` 仍不按 `year` / `term` 过滤，取 `id desc` 第一条：
   跨学年的草稿会互相命中 —— 那是另一单（会连带 `series_key`、编号、列表分组）。
2. 学院下发通道 `create_assignments`（`POST` 配置）**未改**：它仍是
   「命中已有行就复用复活」，包括终态 item。本批只收口「教师自己新增」这条链路。
3. 同一张表连开三个周期 = 三条 archive（`.I` / `.II`），「档案中心」会出现多张同表卡片
   —— 这是「旧周期只读 + 新周期可编辑」的必然结果，不是 bug。
4. 周期档案的 `:cycle=` 后缀**不回填**旧数据；存量档案的键保持原样。
5. **本机验证不到的一条**：`maintenance_assignment` 上的唯一索引
   `uq_maintenance_assignment (department_task_id, user_id, form_id)` 对自建配置而言
   `department_task_id` 是 `NULL` —— PostgreSQL 默认 `NULLS DISTINCT`，所以同一人同表
   插第二条配置**不会**撞索引（模型定义里没有 `NULLS NOT DISTINCT`）。
   本机没有 PostgreSQL，这条没有在真库上跑过；若线上库被建成 `NULLS NOT DISTINCT`，
   第二次新增会以 `23505` 失败，需先核对索引定义。

---

## 8. 人工验收步骤

1. 新建一个维护档案，选一张表。
2. 点「提前提交」→ 确认旧 `archive.status = archived`、旧 `item.status = finalized`。
3. 再次点「新增维护档案」，选同一主题、同一张表，保存。
4. 预期：
   - 返回 `created = 1`（不是 `skipped`），前端提示「已新增 1 张表的维护档案」；
   - 「我维护的档案」出现新卡片，状态「草稿」，可打开 / 编辑 / 提交；
   - 新档案编号带 `.I`，`series_key` 以 `:cycle=<新 item id>` 结尾；
   - 「已归档」里旧卡片仍在，旧提交时间、归档编号、版本、PDF 全部不变。
5. 把新周期也提交，再新增一次 → 应生成 `.II`，前两个周期都不动。
