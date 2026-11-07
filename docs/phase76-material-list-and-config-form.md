# Phase 76：材料清单（页签改名/显隐）+ 配置表自动带入 + 主操作与提交文案

> 落档日期：2026-10-07 | 来源：`整改建议.docx`（1 图）+ 2026-10-07 口头拍板 | 状态：**已拍板，待实施**
>
> **v2 修订（2026-10-07，核查后收口）**：§2.1 诊断改为「后端未装配」；§2.3 取数源改为 `parse_series_form_id()`
> 并删去 `config_json` 误引；§2.3/§2.4 按「接受不可达」收口（仅附件型档案不显示材料清单页签、不提供新增材料）；
> §3 删去「二选一」，旧能力位**废弃并移除**；§2.5 补 `isDirty` 分支与置灰门槛修正。

## 0. 一句话

「年度内容」改名「**材料清单**」且**只对有配置表的档案开放**；新增材料**直接带该档案唯一配置的那张表**（不给选表）；
顶部主操作**恒为「提前提交」**；填报页「提交」改为「**保存并提交**」。
**无配置表的档案没有"材料"概念** —— 不显示材料清单页签、也不提供新增材料，其归宿是「附件」页签直接传附件。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 顶部主操作那个位置要「**提前提交**」（现在显示「查看内容」） | ✅ 主操作只看**状态+身份**，不看提交前置；前置不满足仍在**点击时**校验（按钮不消失） |
| 2 | 「年度内容」→「**材料清单**」 | ✅ 页签名与相关文案全改 |
| 3 | 该页签**只对有表的档案开放** | ✅ `has_form` 按**档案配置表**判定（**一个档案只配一张表** → 口径唯一） |
| 4 | 新增材料**直接带配置表格** | ✅ `form_id` 缺省取配置表；**不给选表下拉**（单表） |
| 5 | 填报页「提交」→「**保存并提交**」 | ✅ 点击 = 先保存再提交（**仅在有未保存改动时才先保存**） |

**关键拍板**：**一个档案只能配置一张表** → 不存在"多张配置表"，因此
① `has_form` 直接用档案配置表判；② 新增材料无下拉、自动带上那张表。
**推论**：没有配置表的档案不显示材料清单页签、不提供新增材料（见 §2.3 / §2.4）。

## 2. 逐项规格

### 2.1 顶部主操作恒为「提前提交」

- **现状（诊断已更正）**：前端 `frontend/src/utils/archiveActions.ts` 的 `maintenancePrimary()` 读
  `detail.can_submit_maintenance`，但**后端从未装配该字段** ——
  `ArchiveDetail`（`backend/app/schemas/archives.py`）无此字段；`_archive_capabilities()`
  （`archive_service.py`）只返 5 个能力位；`get_archive` 用 `model_copy(update=…)` 合并。
  → 前端读到的**恒为 `undefined`** → 主操作**永远**回落「查看内容」。**这才是线上（MAINT-220）真因**。
- **更正说明**：服务层 `can_submit_maintenance()` 本身**只看身份+状态**（不设截止），
  三布尔前置（`has_form_materials` / `all_have_revision` / `has_attachments`）是在
  `submit_maintenance_archive()` 的 precheck 里做的 —— 所以旧诊断「该位含三布尔前置」**不成立**。
  P75 验收 #1（"未归档+本人 → 恒显示提前提交"）之所以没暴雷，是
  `ArchiveDetailDrawer.spec.ts` 把 `can_submit_maintenance: true` **直接塞进了 mock**，掩盖了未装配。
- **改**：
  - **后端**新增并**真装配** `can_attempt_submit_maintenance` = **未归档 + （本人负责 / 管理员）**，
    语义即现 `can_submit_maintenance()`（**同步、零额外查询**）。装配点两处：
    `archive_service.py` 的 `_archive_capabilities()` 加一位 + `ArchiveDetail` schema 加字段。
  - 三布尔前置**留在提交服务**里校验，不满足返回 400（按钮**不消失**）。
  - **前端** `maintenancePrimary()` 改读 `can_attempt_submit_maintenance`；
    仅「已归档 / 非本人」才回落「查看内容」（`:140-142` 的注释同步）。
  - 点「提前提交」→ 弹确认（文案沿用 phase75：「提交后…教师本人将无法再修改」）→ 调
    `POST /archives/{archive_id}/submit-maintenance`；若 400 → **原样提示后端文案**（按钮不消失）。
  - **同步删** TS 旧字段 `can_submit_maintenance` + 两处 mock（`ArchiveDetailDrawer.spec.ts`），
    堵上「mock 掩盖未装配」这个坑（新增回归断言见 §4）。

### 2.2 「年度内容」→「材料清单」

- `archiveActions.ts` `content: '年度内容'` → `'材料清单'`
- 同步范围（**全库 grep 出清单后逐条确认**，不做批量替换）：
  `archiveActions.ts` 的动作注释与文案注释、`components/ArchiveContentTab.vue` 说明文案、
  `docs/frontend.md`、当前生效的 `*.spec.ts` 断言；**`docs/phase*/` 历史文档保留原文不改**。

### 2.3 页签只对有表的档案开放

- 现状 `archiveActions.ts` `resolveArchiveTabKeys(archiveType)` **只按档案类型**给页签
  → 维护档案恒含 `content`（仅附件型档案也显示，点进去撞「尚未绑定在线表格」告警）。
- 改：
  ```ts
  resolveArchiveTabKeys(archiveType, opts?: { hasForm?: boolean })
    MAINTENANCE + hasForm   → ['overview','content','attachments','history','timeline']
    MAINTENANCE + !hasForm  → ['overview','attachments','history','timeline']   // 去掉 content
    PROJECT                 → 不变
  ```
  - `resolveDefaultTab()` 同步：维护档案默认 `content`，**无表时退化为 `attachments`**。
- 后端 `ArchiveDetail` 加 **`has_form: bool`**（`backend/app/schemas/archives.py` + `archive_service.py` 组装）：
  - **维护档案**：`parse_series_form_id(archive.series_key) is not None`
    （真源 = `series_key` 的 `:form=N`，N>0 才算有表；函数已存在，`backend/app/services/archive_entry_service.py`）。
  - **项目档案**：`config_json` 的表（phase69 字段级配置）。
  - ⚠️ **不可**用现成的 `has_online_form`（按"有没有实例"判 → 仅附件型永远无法新增有表材料，**自锁**）。
  - ⚠️ **不碰** `config_json.form_ids`：那是**项目档案**的字段级配置，维护档案不走它
    （原稿把 `config_json.form_ids[0]` 与 `series_key` 的 `:form=N` 并列，是**取数源写错**）。
- 前端 `api/archives.ts` 的 `ArchiveDetail` 加 `has_form`；`ArchiveDetailDrawer` 调
  `resolveArchiveTabKeys(type, { hasForm: detail.has_form })`。

### 2.4 新增材料直接带配置表格

- 现状 `components/ArchiveEntryContent.vue` 的 `addForm = ref({ title: '' })`、提交时**只传 `title`**
  → 新材料 `form_id` 为空 → 「该材料尚未绑定在线表格，无法编辑内容」（线上根因）。
- 改（**按「接受不可达」收口**）：
  - **后端** `POST /archives/{archive_id}/entries`：**`form_id` 缺省时取该档案配置的那张表**（单表）。
    **仅此一句** —— **删去**原稿「档案无配置表时建成仅附件材料」这半句嵌套例外。
  - **前端**新增弹窗**不加选表下拉**（单表），只留「材料名」；提交后自动带表。
- **收口说明（仅附件型档案不可达是可接受的设计）**：
  - 「+ 新增材料」入口位于 `content`（材料清单）页签内；按 §2.3，无配置表的档案**不显示该页签**
    → 该入口**不可达**（这是**接受**的设计，不把按钮下沉到附件页签）。
  - 理由：**没有配置表就没有"材料"这个概念**；仅附件型档案的归宿是「附件」页签**直接传附件**。
  - `ensure` 自动补的仅附件材料**不再暴露为可管理对象**（其附件仍在附件页签可见可管）。

### 2.5 填报页「提交」→「保存并提交」

- `frontend/src/views/FormFillView.vue` 维护档案按钮区（现为 `[保存] [新增表格] [提交]`）
  → 改为 `[保存] [新增表格] [**保存并提交**]`。
- 行为（**只在 dirty 时先 save**）：
  ```
  if (isDirty) await onSaveDraft()   // 把当前内容落成 revision
  await onSubmit()                   // 读库内容 → submit 版本 + 归档 PDF
  ```
  - 有未保存改动 → **两条版本**（**必要**：`submit` 落的是**库里已保存的内容**，不先 save 会提交旧内容）。
  - 无改动 → **只出 submit 一条版本**（避免冗余：原稿无条件 save→submit 会产生空改动版本）。
  - 任一步失败则中断并提示。
- **修置灰门槛**：`!hasContentVersion` **不能再单独**用来置灰（`save` 自己会造出内容版本使其失效）
  → 改为「`isDirty || hasContentVersion` 才可点」；或直接不看该门槛、**由后端 precheck 兜**（二选一实现时定）。
- 提示语同步（现文案：「维护档案不走审核：每次「保存」生成一个内容版本（草稿）；「提交」另生成一份归档 PDF，可多次提交」）
  → 把「提交」改成「保存并提交」，并说明"无改动时不会重复生成内容版本"。
- ⚠️ 与 §2.1 的「提前提交」是**两个层级**：字段级在填报页（本材料），档案级在详情顶部（整档）——文案不要混。

## 3. 接口 / 能力位变更

| 项 | 变更 |
|---|---|
| `GET /archives/{id}` | `ArchiveDetail` **新增** `has_form: bool`、`can_attempt_submit_maintenance: bool`；**废弃并移除** `can_submit_maintenance`（**从未装配、零消费方**，不留旧字段） |
| `POST /archives/{archive_id}/entries` | `form_id` 缺省 → 取该档案配置表（**仅此一句**；无配置表时该入口不可达，不再建仅附件材料） |
| `resolveArchiveTabKeys` / `resolveDefaultTab` | 增加 `hasForm` 入参（前端内部契约） |
| 数据库 | **无迁移** |

## 4. 测试清单

**后端**
- `has_form`：档案有配置表（`series_key` 含 `:form=N`，N>0）→ true；无 → false（维护档案 / 项目档案各一例）
- `POST /archives/{id}/entries`：不传 `form_id` → 新材料**带上配置表**
- `can_attempt_submit_maintenance`：未归档 + 本人 → true；+ 管理员 → true；已归档 → false；非本人且非管理员 → false
- **装配回归（重点，堵 mock 掩盖）**：直接对 `GET /archives/{id}` 的**响应体**断言
  含 `can_attempt_submit_maintenance` **且不含** `can_submit_maintenance`
- 提交前置（三布尔）仍在**提交时**生效：任一材料无内容版本 → 400「没有材料无法提交」

**前端**
- `resolveArchiveTabKeys`：维护档案 `hasForm=true` 含 `content`；`hasForm=false` **不含**；项目档案不变
- `archiveActions.spec.ts`：维护档案 `can_attempt_submit_maintenance=true` → 主操作 **「提前提交」**；已归档 → 「查看内容」
  （**删** 旧 `can_submit_maintenance` 的 mock/断言）
- `FormFillView`：dirty=true → 先 `save` 再 `submit`（两次调用、顺序正确）；dirty=false → **只** `submit`（一次）
- `ArchiveEntryContent.spec.ts`：新增弹窗**无**选表下拉
- 页签名断言：`材料清单`（当前生效文件不再出现「年度内容」）

## 5. 门禁

```bash
# 前端：npm run 在本机被沙箱拦（wsl.exe），改为直调 node 二进制（cwd 必须在前端目录）
cd frontend && node node_modules/vue-tsc/bin/vue-tsc.js --noEmit
cd frontend && node node_modules/eslint/bin/eslint.js .
cd frontend && node node_modules/vitest/vitest.mjs run
cd frontend && (rm -rf dist) && node node_modules/vite/bin/vite.js build
# 后端
cd backend && ./.venv/Scripts/ruff.exe check app tests
cd backend && ./.venv/Scripts/mypy.exe app    # 13 条基线、零新增
cd backend && ./.venv/Scripts/pytest.exe -q   # 允许 9 条 WinError 1225 / ConnectionRefused（本机无 PG）
```

## 6. 端到端验收

1. 顶部主操作：未归档 + 本人 → **恒显示「提前提交」**（即便有材料没内容也不变）；已归档 → 「查看内容」
2. **`GET /archives/{id}` 响应真的带 `can_attempt_submit_maintenance`**（不再恒 `undefined`），且**不含** `can_submit_maintenance`
3. 点「提前提交」→ 弹确认；有材料没内容 → 提示「没有材料无法提交」（按钮**不消失**）
4. 页签名 = **「材料清单」**；当前生效文件无「年度内容」残留
5. **仅附件型**档案（如 MAINT-220）→ **不显示**该页签、**不提供「+ 新增材料」**，默认落「附件」
6. 有表档案 → 显示该页签且为默认页签
7. 「+ 新增材料」→ 新材料**自带配置表**，点「修改」能直接进填报页（不再提示"尚未绑定在线表格"）
8. 填报页按钮为 `[保存] [新增表格] [保存并提交]`：有改动 → 一条 revision + 一份归档 PDF；无改动 → 只一份归档 PDF
9. 回归：项目档案页签（概览/附件/归档文件/流转记录）与主操作（保存并提交审核等）不变

## 7. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | 旧位 `can_submit_maintenance` **从未装配**，直接**新增** `can_attempt_submit_maintenance` 并**彻底移除**旧字段即可（比"deprecated 一轮"更干净）；务必同步删 TS 字段与 `ArchiveDetailDrawer.spec.ts` 两处 mock |
| 风险 2 | `has_form` 判定若用"已有材料带表"会**自锁**（仅附件型永远无法新增有表材料）→ 必须按**配置表**判（`parse_series_form_id`） |
| 风险 3 | §2.5 的「保存并提交」是**材料级**，§2.1 是**档案级** → 文案与埋点不要混 |
| 风险 4 | 单测必须断言**真实装配**（读 `_archive_capabilities()` 输出 / 响应体），**不能只 mock 详情响应** —— P75 就是被 mock 掩盖成"通过" |
| 不做 | 不改项目档案页签构成；不引入多表选择；不做标注年度/学年字段；**不**为仅附件型档案提供材料级管理入口（含不把"新增材料"下沉到附件页签） |

## 8. 实施记录（2026-10-07）

### 8.1 与方案（v2）的偏差

| # | 偏差 | 说明 |
|---|---|---|
| 1 | §2.4 **无配置表 → 400**（而非静默） | 方案定「不再建仅附件材料」；实现为**显式拒绝**（`该档案未配置在线表格，无法新增材料`）。连带**改了一处既有单测**：`test_phase74_maintenance_add_entry.py::test_add_entry_passes_gate_for_owner_draft` 给档案补 `series_key="MAINT:12:form=88"`（该用例只验权限闸门）并补 `form_service._active_version` 桩。 |
| 2 | §2.3 **项目档案的 `has_form` 取数源** | 方案写「`config_json` 的表」，但 `config_json` 是 **Phase 69 项目档案字段级配置（`values` / `sources`）**，**没有"表"这一概念** → 实现改为**沿用 `has_online_form`**（有在线表格通道）。该字段**当前无前端消费方**（页签显隐只作用于维护档案），属契约预留。 |
| 3 | 「提前提交」的可见性判定**复用现成同步函数** | 未新写判定、未改名：直接调 `archive_entry_service.can_submit_maintenance()`（身份 + 状态、**不设截止、零额外查询**）—— 语义与方案 §2.1 要的 `can_attempt_submit_maintenance` 完全一致。仅"装配位"是新的。 |
| 4 | `has_form` 抽成**纯函数**以便直测 | `archive_service._archive_has_form(archive, *, has_online_form)`；`_to_detail` 调它。装配点 `_to_detail` 要打库，不适合单测。 |

### 8.2 门禁结果（全绿）

| 门禁 | 结果 |
|---|---|
| 后端 `ruff check app tests` | All checks passed |
| 后端 `mypy app` | **16 条 = 已知基线**（改动文件零新增；`archive_service.py` 两条为历史债，原 2292/2962 → 2325/2995，因本轮插入 ≈33 行而位移） |
| 后端 `pytest -q` | **986 passed / 9 failed / 10 skipped**；9 条**全为 `ConnectionRefusedError`**（本机无 PostgreSQL，允许） |
| 前端 `vue-tsc --noEmit` | **0 错** |
| 前端 `eslint .` | **0 错** |
| 前端 `vitest run` | **49 文件 / 348 例全过**（较 P75 的 341 例 **+7**） |
| 前端 `vite build`（先 rmtree dist） | ✓ built in 9.61s |

### 8.3 验收覆盖（对照 §6）

已用**单测**覆盖：#1（主操作只读新位）、#2（**装配回归**：`_archive_capabilities` 输出**含新位、不含旧位**；`ArchiveDetail.model_fields` 无旧字段）、#4（`ARCHIVE_TAB_LABELS.content = '材料清单'` + 前端 `src` 「年度内容」残留 **0**）、#5（仅附件型：无页签 / 默认「附件」/「查看内容」回落「附件」）、#6（`form_id` 缺省取配置表；显式 `form_id` 优先）、#8（dirty 分支：有改动 2 次调用、无改动 1 次）。
**#7（新材料自带配置表 → 点「修改」直接进填报页）需真机验证**（单测只能验到「`form_id` 被正确带到 `create_material`」）。

### 8.4 未做 / 待确认

- **未部署**（按「先开发、别着急部署」）。
- `can_submit_maintenance` **服务层函数保留**（`submit_maintenance_archive` 仍在调），仅 `ArchiveDetail` 上不再有该字段。
- 待确认：§8.1 偏差 2（项目档案 `has_form` 用 `has_online_form` 而非 `config_json`）—— 该字段当前无消费方，若日后项目档案也要按 `has_form` 显隐页签，需重新定口径。
