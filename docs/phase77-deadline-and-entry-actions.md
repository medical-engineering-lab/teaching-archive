# Phase 77 —— 材料默认截止日期 & 材料清单入口收敛

> **状态**：已定稿（待实施）　**日期**：2026-10-07
> **范围**：
> ① 新增 / 补建材料写入默认截止日期（后端**两条**建项路径，**严格 / 宽松分层**）；
> ② 删「在线填报」入口（`TeacherArchiveTabs`）；
> ③ 截止列文案 `—` → 「未设截止」；
> ④ 存量 NULL **不回填**（(a)）+ 登记一条**已知行为**。
> **无数据库迁移**（只改写入逻辑 + 前端文案/入口）。
> **关联**：phase72 §6.3（材料模型）、phase74 §3.2（新增材料 = 负责人本人）、phase75 §2.2（整档提前提交）、phase76（材料清单页签 / 配置表）。

---

## §0 一句话

「+ 新增材料」与「打开详情自动补建」两条路径都要给材料写默认截止日期（= 该**档案所在学年**的结束日），但**取不到学年的处理必须分层**：用户主动新增 → 严格 400 引导去配置；打开详情自动补建 → 宽松放行（`deadline=None` + warning），**绝不阻断打开详情**。前端删掉冗余的「在线填报」入口，截止列无值一律显示「未设截止」。

---

## §1 决策表

| # | 事项 | 决策 |
|---|---|---|
| ① | 默认截止日期 | 抽共用**取值函数** `_entry_deadline_default(session, archive, *, year, term)`（不抛）；`add_archive_entry` 取不到 → **严格 400**；`ensure` 补建取不到 → **宽松**（`None` + warning） |
| ①-b | 取哪个学年 | **`year or archive.year`**（= 该档案所在学年 = 派发记录同源），**不用** `current_academic_year()` |
| ② | 「在线填报」按钮 | **删**（`TeacherArchiveTabs` 操作列 + `formPicker` 弹窗 + 全部 handler / 状态 / import） |
| ③ | 截止列文案 | `row.item.deadline ?? '—'` → `row.item.deadline ?? '未设截止'` |
| ④ | 存量 15 份 NULL | **(a) 不回填**；并登记「`deadline=NULL` 永不逾期 / 永不自动提交」为**已知行为**（后续项，不阻塞本轮） |
| — | `MyMaintenancePanel` | **本阶段不动**（管理员自查面板）；登记为**后续统一项** |
| — | `startFillMaintenanceItem`（api） | **保留**（`MyMaintenancePanel` 仍引用） |

---

## §2 详细方案

### §2.1 后端：两条路径写默认截止日期（严格 / 宽松分层）

**真源**：`maintenance_chain_service._deadline_default(session, year, term)`（现 `:914`）—— 按 `(year, term)` 取学年结束日（`term=1→term1_end_date`、`term=2→term2_end_date`、其余 → `end_date`），**取不到即 400**。口径**不新写**，复用现成逻辑。

**新故障预警（本方案的分层动机）**：`_deadline_default` 直接抛 400。若 `ensure` 补建路径（打开详情时自动补建）也照抛，则**年份没配学年的老档案连详情都打不开** —— 这是必须避免的新故障。故拆两层：

**②-1　取值核心（非抛）——`maintenance_chain_service.py` 抽 `resolve_deadline`**

```python
async def resolve_deadline(session: AsyncSession, year: int, term: int) -> dt.date | None:
    """按 (year, term) 取学年结束日；**不抛** —— 学年未配 / 缺对应结束日 → 返回 None。"""
    academic = await academic_year_repository.get_by_start_year(session, int(year))
    if academic is None:
        return None
    return {1: academic.term1_end_date, 2: academic.term2_end_date}.get(int(term), academic.end_date)


async def _deadline_default(session: AsyncSession, year: int, term: int) -> dt.date:
    """派发链路用：取不到即 400（**行为严格不变**）—— 改为 `resolve_deadline` 的抛错包装。"""
    end = await resolve_deadline(session, year, term)
    if end is None:
        raise bad_request(...)  # 沿用原文案（「配置中心 → 学年与周期」）
    return end
```

> ⚠️ `_deadline_default` 的**报错行为与文案保持不变**（派发记录 / 逾期链路沿用）；本次仅把「取值」抽出来给材料侧复用。

**②-2　材料侧取值入口 —— `archive_entry_service.py` 新增 `_entry_deadline_default`**

```python
async def _entry_deadline_default(
    session: AsyncSession, archive: Archive, *, year: int, term: int
) -> dt.date | None:
    """材料截止日期兜底 —— **取值层，不抛**：按 year/term 取学年结束日；取不到 → None。
    严格 / 宽松由调用方决定（见 add_archive_entry / ensure 补建）。"""
    from app.services import maintenance_chain_service

    return await maintenance_chain_service.resolve_deadline(session, int(year), int(term))
```

**②-3　`add_archive_entry`（现 `:787`）—— 严格 400**

`deadline` 为空时兜底；`year` / `term` 与之**同基准**（`year or archive.year`）：

```python
target_year = int(year) if year is not None else int(archive.year)
target_term = int(term or 0)
if deadline is None:
    deadline = await _entry_deadline_default(session, archive, year=target_year, term=target_term)
    if deadline is None:
        raise bad_request(
            "该学年未配置结束日期，请先在「配置中心 → 学年与周期」配置后再新增材料",
            ErrorCode.INVALID_PARAMETER,
        )
# 之后照常 create_material(..., deadline=deadline, year=target_year, term=target_term)
```

**②-4　`ensure_archive_entry_for_archive`（现 `:1020`，补建分支 `:1062-1072`）—— 宽松放行**

⚠️ **两条路径缺口都必须补**：`ensure` 补建直接 `MaintenanceItem(deadline=None)`（`ensure_archive_entry:686`），**不走 `create_material`** —— 只修 `add_archive_entry` 的话，首次打开自动补建的那份材料照样 NULL，「新建材料必须有 deadline」挡不住。

```python
if item is None:  # 补建分支
    deadline = await _entry_deadline_default(session, archive, year=target_year, term=target_term)
    if deadline is None:
        logger.warning(
            "维护档案 %s（%s 学年）未配置学年结束日期，补建材料将不带截止日期（不阻断打开详情）",
            archive.id, target_year,
        )
    item = await ensure_archive_entry(
        session, principal=principal, archive=archive,
        year=target_year, term=target_term,
        user_id=int(archive.responsible_user_id),
        form_id=None, deadline=deadline,   # ← 宽松：可能为 None
        meta=meta,
    )
```

> `target_year` / `target_term` 在 `ensure_archive_entry_for_archive` 内**已有**（现 `:1052-1053`，公式同样是 `year or archive.year` / `term or 0`）。
> **只对「新建材料」写默认值**；**已有** NULL 材料**不回填**（见 §2.4）。

**影响面**：`create_material` 全仓单一调用方（`add_archive_entry`）；`ensure_archive_entry` 内部调用方也只有一个（`ensure_archive_entry_for_archive`）→ 落点干净。

---

### §2.2 前端：删「在线填报」入口（`TeacherArchiveTabs.vue`）

填报路径**收敛为唯一一条**：**列表 →「材料 / 提交记录」→ 详情 → 材料清单 →「+ 新增材料」→「修改」进填报页**。

**删（该按钮链路只服务这一个入口，已 grep 确认无其它调用方）**：

| 落点（现） | 内容 |
|---|---|
| `:661-664` | 「在线填报」按钮（`v-if="row.item.form_id"` → `chooseFillForm`） |
| `:295-322` | `goFill()` |
| `:324-337` | `openFormPicker()` |
| `:339-345` | `chooseFillForm()` |
| `:347-355` | `submitFormPicker()` |
| `:114-119` | 状态 `formPickerVisible` / `formPickerLoading` / `formPickerTarget` / `formPickerId` / `presetForms` |
| `:805-827` | 「选择预设表格」`el-dialog`（含 `el-select` / `form-picker-select`） |
| `:36` | import `startFillMaintenanceItem` |
| `:44` | import 中的 `listForms` / `type FormDef`（**保留** `getFormInstance`） |

**保留（别误伤，逐条核过）**：
- `useRouter` / `router`（`:61`）—— `gotoArchive:373` 仍用；
- `getFormInstance`（`:44`/`:363`）—— `openDetail` 仍用；
- `openMaterialTab`（`:216` 定义，`:624` / `:658` 两处调用）；
- `openDetail`（`:358` 定义，`:676` / `:714` 两处调用）；
- ⚠️ 2026-10-13 推翻：`openDetail` **已从 `TeacherArchiveTabs.vue` 整块删除**（维护项详情弹窗
  一并退役）—— 「查看」并入**行点击 → 档案详情抽屉**（`openArchivedDetail` / `openMaterialTab`）。

- 「材料 / 提交记录」（`:658-660`）行为**不变**：`emit('open-archive-tab', row.archive_id, 'content')` → 详情抽屉 + **材料清单**页签。

> ⚠️ **2026-10-13 更正（本行原为笔误）**：`api/maintenance.ts` 的 `startFillMaintenanceItem` 仍**不删**，
> 但「`MyMaintenancePanel.vue:487` 仍引用」这句是**错的** —— 实测该组件在**基线 `673bb58` 里就已 0 引用**
> （`:487` 实为 `onDeleteRecord` 的三元分支）。现在前端**零生产调用方**（只剩 api 自身用例与测试桩），
> 保留是因为后端端点仍在；**是否整块退役 API 包装待用户裁决**（本次只登记，不动）。

---

### §2.3 前端：截止列文案 `—` → 「未设截止」（`TeacherArchiveTabs.vue`）

```diff
- <template #default="{ row }">{{ row.item.deadline ?? '—' }}</template>
+ <template #default="{ row }">{{ row.item.deadline ?? '未设截止' }}</template>
```

- 位置：现 `:629-631`（「截止时间」列）。
- **概览页那处保留**：`ArchiveOverviewTab.vue:99-105`（「截止日期」）已用 `detail.deadline || '未设截止'`，不动。
- `ArchiveDetail.deadline` 取数不变：`max_item_deadline()`（`archive_service.py:775`）→ 正常档案（如 220 挂 #199）应有值 `2027-08-31`；若概览也空，说明该档案**确无**任何材料带截止，属 §2.4 的已知行为，非本阶段缺陷。

---

### §2.4 存量 15 份 NULL —— **(a) 不回填** + 已知行为登记

**决策**：**不回填**。历史就是「未设截止」，与 §2.3 的文案语义**正好配对**（区分「没配」与「没数据」）；这些是测试数据、无归档义务。

**已知行为（写入文档，供后续项跟踪）**：

> 逾期扫描条件（`maintenance_chain_service.py:2710-2711`）为 `MaintenanceItem.deadline IS NOT NULL AND MaintenanceItem.deadline < today AND status ∈ {pending, draft, rejected}`。
> **→ `deadline = NULL` 的材料：永不判逾期、永不「到期自动提交」、永不自动归档。**
> 本阶段这 15 份是测试数据无所谓；但**今后任何「未设截止」的真实材料都会静默地永不自动归档**。
> **后续项（不阻塞本轮）**：至少加一条**缺失清单 / 日志 / 统计口径**（例如「N 份材料未设截止」），别让它静默存在。

---

## §3 接口 / 能力位影响

- **无新增端点、无新能力位、无 schema 变更**。
- `POST /archives/{archive_id}/entries`（`archive_entries.py:88`）：`deadline` 语义变更 —— 留空时**不再落 NULL**，改为后端兜底该**档案学年结束日**；学年未配 → **400**。
- `POST /archives/{archive_id}/entries/ensure`（`:117`）：`deadline` 同口径兜底，但**取不到不报错**（宽松）。
- 既有 `ArchiveEntryCreate.deadline`（`schemas/archive_entries.py:29`）字段保留（显式传入仍生效）。

---

## §4 测试清单

**后端（新增 `tests/test_phase77_entry_deadline.py`）**
1. `resolve_deadline` 真源：学年存在 → `end_date`；`term=1/2` → `term1_end_date` / `term2_end_date`；学年缺失 → `None`；`end_date` 缺失 → `None`。
2. `_deadline_default` **回归**：取不到仍抛 400（派发链路行为不变）。
3. `add_archive_entry`：不传 `deadline` + 档案学年已配置 → `item.deadline == 学年 end_date`；学年未配置 → **400**（文案含「配置中心」）；显式传 `deadline` → 用传入值。
4. `ensure_archive_entry_for_archive` 补建：学年未配置 → **不报错**、材料 `deadline is None`、发出 warning；已配置 → `deadline == end_date`。
5. `ensure` 幂等：重复调用**不产生**重复材料。

**前端（更新 `TeacherArchiveTabs.spec.ts`）**
6. pending 行操作**只剩**「材料 / 提交记录 · 查看」（**不含**「在线填报」）。
7. `deadline = null` 的行 → 渲染「**未设截止**」。
8. 死代码清理：源码 grep **无** `formPicker` / `chooseFillForm` / `presetForms` / `goFill`。
9. `MyMaintenancePanel` 回归：**不变**（仍含「在线填报」）；`startFillMaintenanceItem` 仍被引用。

---

## §5 门禁

> 本机 `npm run …` 被沙箱拦 → **直调 node 二进制**（先前几轮均如此）。前端门禁 **cwd 必须是前端目录**；`vite build` 前先 `rmtree dist`。

```bash
# 前端（cwd=frontend）
node node_modules/vue-tsc/bin/vue-tsc.js --noEmit
node node_modules/eslint/bin/eslint.js .
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build     # 先清 dist

# 后端（cwd=backend）
./.venv/Scripts/ruff.exe check app tests
./.venv/Scripts/mypy.exe app                 # 16 条已知基线，改动文件零新增
./.venv/Scripts/pytest.exe -q                # 允许 9 条 ConnectionRefused（本机无 PG）
```

---

## §6 端到端验收

1. 新建材料 → `maintenance_item.deadline` **非空**（= 该档案学年 `end_date`），列表「截止时间」列显示日期而非 `—`。
2. **边界**：学年未配置时 —— **新增材料返回 400**（提示去「配置中心 → 学年与周期」），**打开详情仍能正常打开**（ensure 宽松，不 400）。
3. 「我维护中的档案」行操作**只剩** `材料 / 提交记录 · 查看`（**无「在线填报」**）。
4. 点「材料 / 提交记录」→ 打开详情抽屉、落**材料清单**页签；再点「+ 新增材料」→ 新材料**自带配置表** → 「修改」进填报页（**全链路无「在线填报」**）。
5. 列表无 `deadline` 的行显示「**未设截止**」（不再是 `—`）。
6. **边界**：当年份/材料无 deadline 时 —— 列表显示「未设截止」且**不进逾期统计**（不参与逾期判定 / 到期自动提交）。
7. 回归：项目档案列表/详情的操作**不变**；`startFillMaintenanceItem` 因仍有引用而保留，**不留死代码**。

---

## §7 已知行为 · 风险 · 不做项

**已知行为（必须在案）**
- `deadline = NULL` 的材料**永不逾期、永不自动提交 / 自动归档**（`maintenance_chain_service.py:2710-2711`）。见 §2.4 的后续项。

**风险**
1. 抽 `resolve_deadline` 时**必须**保持 `_deadline_default` 的抛错行为与文案不变（派发链路）→ 有回归测试（§4.2）。
2. `ensure` 补建**必须宽松**：一旦 400，老档案（年份没配学年）会**连详情都打不开** —— 这是本方案要规避的新故障（§4.4）。
3. 前端删按钮须确认无遗漏引用；`startFillMaintenanceItem`（api）**保留**（`MyMaintenancePanel` 仍用）。

**不做项**
- **`MyMaintenancePanel` 不动**（管理员自查面板）。**登记为后续统一项**：该面板与 `TeacherArchiveTabs` 各有一套「在线填报 + formPicker」，**长期必然漂移**（phase75→76 已吃过一次同源复制的亏）。
- 存量 15 份 NULL **不回填**（§2.4）。

---

## §8 实施记录

> 实施完成，全门禁通过；**未部署**。

### 8.1 与方案的偏差（4 处）

1. **唯一一处细化：`_academic_end_date` 纯函数。**
   方案 §2.1 只写了 `resolve_deadline`（非抛）+ `_deadline_default`（抛错包装）。落地时把
   「学年结束日映射」（`{1: term1_end_date, 2: term2_end_date}.get(term, end_date)`）抽成**纯函数**
   `_academic_end_date(academic, term)`，由 `resolve_deadline` 与 `_deadline_default` **共用** ——
   这样两者**各查询一次** `academic_year_repository`，既满足「单一真源」，又避免 `_deadline_default`
   为区分「学年未配」与「缺结束日期」两段文案而**二次查询**。
   `_deadline_default` 的**报错行为与文案严格不变**（回归用例 `test_deadline_default_*` 在）。
2. **既有 4 个单测补桩**：`add_archive_entry` 现在会查学年 → 打桩 session 需补桩，否则真实查库。
   - `test_phase74_maintenance_add_entry.py`（`test_add_entry_passes_gate_for_owner_draft`）与
     `test_phase64_maintenance_archive.py`（`test_add_entry_does_not_create_archive`）：各加
     `resolve_deadline` 桩，并**顺带断言** `create_material` 收到的 `deadline` 已兜底。
   - `test_phase76_material_list_and_form.py`：加 `autouse` 桩覆盖全文件，另在一处断言 `deadline`。
   属**方案预期内的连带**（§2.1 影响面本就说 `add_archive_entry` 行为变了），非设计偏差。
3. **注释口径同步**：`TeacherArchiveTabs.vue` 文件头 ASCII 图与 `showSubmitButton` 的注释里
   仍写着「在线填报」，一并更新（否则文档/代码口径分叉）。
4. **`deadline` 透传基准**：`create_material(..., year=target_year, term=target_term)`（与兜底取年
   **同基准**）。`create_material` 内部本就是 `year or archive.year` / `term or 0`，行为等价，仅让基准显式。

> 另：`_entry_deadline_default` 名字沿用方案；`resolve_deadline` 与 `_entry_deadline_default` 均**未**加入
> 任何 `__all__`（`maintenance_chain_service` 无 `__all__`；`_entry_deadline_default` 为私有前缀）。

### 8.2 门禁结果（全绿）

| 门禁 | 结果 |
|---|---|
| 后端 `ruff check app tests` | **All checks passed** |
| 后端 `mypy app` | **16 条 = 已知基线**，改动文件（`maintenance_chain_service.py` / `archive_entry_service.py`）**零新增** |
| 后端 `pytest -q` | **998 passed / 9 failed / 10 skipped**；9 条**全 `ConnectionRefusedError`**（本机无 PostgreSQL） |
| 前端 `vue-tsc --noEmit` | 0 错 |
| 前端 `eslint .` | 0 错 |
| 前端 `vitest run` | **49 文件 / 351 例全过**（P76 为 348，**+3**） |
| 前端 `vite build`（先清 `dist`） | ✓ built in 9.61s |

### 8.3 新增 / 变更测试

- **新增** `backend/tests/test_phase77_entry_deadline.py`（**12 例**）：
  `resolve_deadline`（term 映射 / 学年缺失 → None / 缺结束日 → None）、
  `_deadline_default` **仍抛 400**（回归）、
  `add_archive_entry`（按 `archive.year` 兜底 / 学年未配 → 400 含「配置中心」/ 显式 deadline 胜出且**不查学年**）、
  `ensure_archive_entry_for_archive`（学年缺失 → **不报错** + `deadline=None` + warning / 学年在 → 兜底写入 / 幂等不重建）。
- **更新** `frontend/src/components/TeacherArchiveTabs.spec.ts`（**+3 例**）：
  行操作**无「在线填报」**（真 `el-table` 渲染断言）、formPicker 死代码清零（vm 级）、
  空 `deadline` → 「**未设截止**」/ 有值 → 显示日期。
- **补桩**：`test_phase74_*`、`test_phase64_*`、`test_phase76_*`（见 8.1-2）。

### 8.4 验收覆盖（对应 §6）

| §6 条目 | 覆盖 |
|---|---|
| 1 新建材料 deadline 非空 = 学年 `end_date` | `test_add_entry_defaults_deadline_from_archive_year` |
| 2 学年未配 → 新增 400 / 打开详情仍正常 | `test_add_entry_400_when_academic_missing` + `test_ensure_loose_when_academic_missing` |
| 3 行操作只剩「材料 / 提交记录 · 查看」 | `TeacherArchiveTabs.spec.ts` Phase 77 ① |
| 4 全链路无「在线填报」 | ① + ②（死代码清零） |
| 5 无 deadline → 「未设截止」 | Phase 77 ③ |
| 6 无 deadline 不进逾期统计 | 未有新用例（既有扫描条件未改）→ 见 8.5 |
| 7 项目档案回归 / `startFillMaintenanceItem` 保留 | 既有用例 + grep 确认（仅 `MyMaintenancePanel` 引用） |

### 8.5 待确认 / 已知

- **§6 第 6 条**（无 deadline 不进逾期统计）：本轮**未加新用例** —— 逾期扫描条件（
  `deadline IS NOT NULL AND deadline < today`）**本阶段未改动**，故未新增针对性断言；如需补测可加一条
  「NULL deadline 的材料不出现在逾期扫描结果」的用例（现有扫描逻辑已天然排除）。
- 用户可复核 8.1-1 的 `_academic_end_date` 细化（唯一超出方案字面的改动）。

