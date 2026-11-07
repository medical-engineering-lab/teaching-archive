# Phase 71：维护档案编辑闸门误判修复（`archive.status` ≠ 登记锁）

> 2026-10-06。起因：线上「教研管理员 → 我维护中的档案 → 在线填报」整页只读、保存 403，
> 但年度记录明明是 `draft`。外部诊断 + 代码复核全部证实；本文档为落档定稿。
> **状态：已实施，门禁全绿（pytest 865 / vitest 329 / build 通过），未部署。**
> ⚠️ 命名说明：`docs/` 下有两份 phase71，**是两件独立的事** ——
> 本文件管「维护档案编辑闸门」（**已实施**）；
> `phase71-archive-edit-flow-and-ia-rework.md` 管「编辑链路 / IA 整改」（**未实施**）。
> 另：本文件按 `maintenance_item.status` 判可编辑的规则，将被
> Phase 72（`phase72-maintenance-material-model.md` §6.4）**替换**为按 deadline 判。

## 1. 一句话结论

维护档案「能不能编辑」的**判据用错了字段**：

- **读路径**拿 `archive.status`（登记态）当闸门 —— 维护档案**建档即 `archived`**、
  `auto_archive_due` 到期又写 `archived`，于是**永远只读**；
  真正的业务可编辑态是 `maintenance_item.status`（`draft/finalized` 可编辑、`cancelled` 不可）。
- **写路径**的「维护档案免归档锁」豁免挂在 `series_key` 上，而线上该字段 **46/46 全 NULL**，
  豁免是死代码 —— 就算按钮放开，保存也会 403。

两处都要改，只改一处仍然存不了。

## 2. 证据（代码复核，全部命中）

### 2.1 代码定位

| # | 位置 | 问题 |
|---|---|---|
| ① | `form_service.py:1381 _instance_read`，`:1414-1439` | `item is None` 且有档案时**没有维护档案分支**，直接 `archive_status not in (SUBMITTED, ARCHIVED, VOID)` 判可编辑 —— 维护档案恒 `archived` ⇒ 恒 False |
| ② | `form_service.py:392 _ensure_archive_instance_editable` | `if getattr(archive, "series_key", None): return` —— 线上 NULL ⇒ 豁免永不生效，落到 `:405` 抛「档案已归档，不能直接修改」（403） |
| ③ | `form_service.py:475 _assert_instance_visible` | 同样的 `series_key` 死代码；维护管理员靠 `:492` 的 `maintenance:override/configure` 分支**只能看不能写**（`for_write` 落空 → forbidden） |
| ④ | `maintenance_chain_service.py:2657 auto_archive_due`（写 `ARCHIVED` 在 `:2722`） | Phase 68 口径本身是对的：**不改 `item.status`、只写 `archive.status=ARCHIVED`（「建档即登记」不变式）** —— 设计对，下游闸门没跟上 |
| ⑤ | `FormFillView.vue:683-688` | 只读文案把维护档案**一律归因为「已作废」**（`draft` 也显示「已作废…撤销取消」）；且 4 个按钮全部绑 `:disabled="!instance.editable"`，后端一处误判 → 全页瘫 |
| ⑥ | `archive_service.py:1487/1503` | `can_edit_metadata` 用 `archived_or_void` 判，维护档案 `archived` ⇒ False（实测 `can_edit_metadata=false`），同根因 |

### 2.2 线上实测（用户提供）

`/forms/instances/59?archive_id=101`：`editable=false`、`archive_type=MAINTENANCE`；
库内 `archive 101: MAINTENANCE / archived / series_key=NULL`，`maintenance_item 189: draft / form_instance_id=59`。
全库同类「`archive.archived` + `item.draft`」共 5 条（101/205/206/216×2）。

### 2.3 series_key 为什么全 NULL（侦察新发现）

- 迁移 **`0051_maintenance_archive_rework.py:170-175` 本来就自带回填**：现存
  `archive_type='MAINTENANCE'` 按现算键回填、同 series 只给**最小 id** 那条
  （唯一索引 `uq_archive_series_key` 兜底），并有回归守卫 `test_phase64_migration_series_key.py`。
- 代码侧两条建档路径（`_create_archive_for_item:2286` / `_create_plain_archive_for_item:2249`）
  **都走** `get_or_create_archive_series`（`archive_entry_service.py:324`，建档时写 `series_key`）。
- 线上接口能返回 `can_edit_metadata`（Phase 67 字段）⇒ 线上代码不旧 ⇒ **最可能解释：线上部署走
  `init_db.py` 建表、从没跑过 `alembic upgrade`**，列存在但回填 UPDATE 没执行。
- **处置（拍板 ②）**：不写新迁移；真机先 `alembic current` → `alembic upgrade head` → 再查
  `series_key` 非空计数，恢复了就不需要新迁移；代码侧判定**一律改 `archive_type`**，不再依赖
  `series_key` 非空（它从此只承担「跨年度归一个档案」的分组职责）。

## 3. 拍板（2026-10-06，三项全按推荐）

| # | 决策点 | 结论 |
|---|---|---|
| ① | 本轮范围 | **P0 全做 + P1 一步到位**（后端三处判据 + 后端下发 `readonly_reason` + 前端只渲染原因） |
| ② | `series_key` | **先真机验证**（跑 alembic 看回填），**代码统一走 `archive_type`**；真机跑完仍 NULL 再立新回填迁移 |
| ③ | `finalized` 可编辑性 | **保持可编辑**（Phase 68 既有口径：确认只是状态标记，保存自动回 draft）——不是本轮变更 |

## 4. 方案

### 4.1 P0-1 读路径：维护档案按年度记录状态判可编辑

`form_service.py:_instance_read` 在 `elif archive_obj is None` **之前**插维护档案分支：

```python
from app.services import archive_entry_service

if archive_entry_service.is_maintenance_archive(archive_obj):
    pair = await archive_entry_service.entry_for_instance(session, int(instance.id))
    if pair is not None:
        entry, _pair_archive = pair
        editable = archive_entry_service.can_edit_entry(entry)   # draft/finalized=True
        readonly_reason = None if editable else "maintenance_cancelled"
    else:
        editable = False                     # 兜底：找不到年度记录 → 只读
        readonly_reason = "maintenance_no_entry"
```

- **用 `archive_type`，不用 `series_key`**（拍板 ②）。
- `finalized` 仍可编辑（拍板 ③；`archive_entry_service._EDITABLE = (draft, finalized)`，
  `:74`，直接复用 `can_edit_entry`，不新写口径）。
- **绝不能波及项目档案**：项目档案 `archived` 是真归档锁，走「申请修改」链路，原分支保持不变。

### 4.2 P0-2 写路径：两处豁免改 `archive_type`

`form_service.py:392`（`_ensure_archive_instance_editable`）与 `:475`（`_assert_instance_visible`）：

```python
# 现在（线上失效）
if getattr(archive, "series_key", None):
    return

# 改成
if archive_entry_service.is_maintenance_archive(archive):
    ...
```

- `_ensure_archive_instance_editable`：豁免后**不放空** —— 维护档案的写权仍由
  `can_write_entry`（年度记录负责人 / `maintenance:override` / `maintenance:configure` / 超管 +
  组织范围）兜底，「谁拥有这条年度记录谁能改」。该函数原本豁免即 `return`，
  改后语义一致，只是判据从 `series_key` 换成 `archive_type`。
- `_assert_instance_visible:475`：整段按年度记录判读写的分支原来就写好了
  （`can_write_entry` / `can_read_entry`），只是被 `series_key` 门槛挡成死代码 ——
  换判据即激活；`:492` 的「维护管理员只读」分支保留为兜底。
- **只对 `MAINTENANCE` 生效**；项目档案的归档锁、修改申请链路一律不动。

### 4.3 P0-3 `can_edit_metadata` 同口径修正

`archive_service.py:1503`：维护档案的 `archived` 不参与 `archived_or_void`，
改按 `lifecycle_status`（`active` 可编辑 / `closed` 不可）：

```python
if is_maintenance_archive(archive):
    archived_or_void = str(getattr(archive, "lifecycle_status", "") or "") != "active"
```

项目档案维持原状（`status in (ARCHIVED, VOID)`）。

### 4.4 P1-1 后端下发 `readonly_reason`，前端只渲染不推断

- `FormInstanceRead`（`app/schemas/forms.py`）加 `readonly_reason: str | None = None`
  （`None` = 可编辑）。取值：
  - `task_item_locked` —— 任务项通道，`item.status` 不可编辑（原 `is_editable` 分支）；
  - `maintenance_cancelled` —— 年度记录已作废；
  - `maintenance_no_entry` —— 维护档案找不到年度记录（兜底，理论上不应出现）；
  - `archive_status` —— 档案状态闸门（项目档案 submitted/archived/void 且非本人修改申请草案）。
- 前端新增 `src/utils/formReadonlyReason.ts`：枚举 → 中文文案的**唯一映射**
  （含 `maintenance_cancelled → 「该年度记录已作废…撤销取消」`、`archive_status → 原「已提交/审核中/已归档」文案`），
  配 `formReadonlyReason.spec.ts` 守护 —— 与 `taskStatus.ts` 同风格，**禁止视图里各写一套**。
- `FormFillView.vue:683-688` 改为 `readonlyHint(instance.readonly_reason)`，删掉
  `isMaintenanceArchive ? '已作废…' : '…'` 的前端推断。

### 4.5 series_key 处置（拍板 ②，不写新迁移）

真机验收时执行并记录：

```bash
# 容器内
alembic current            # 确认线上版本（怀疑停在 0050 或更早）
alembic upgrade head       # 0051 自带回填（最小 id 择一 + 唯一索引兜底）
# 再查：
SELECT count(*) FROM archive WHERE archive_type='MAINTENANCE' AND series_key IS NOT NULL;
```

- 非空计数恢复 → 无需新迁移；仍为 0 → 立一条 `0054` 回填迁移（复用 0051 的回填 SQL）。
- 代码侧**所有可编辑判定此后只认 `archive_type`**，`series_key` 只承担跨年度分组职责，
  即使个别行为 NULL 也不再影响读写闸门。

## 5. 逐文件清单

| 文件 | 改动 |
|---|---|
| `backend/app/services/form_service.py` | `_instance_read` 维护分支 + `readonly_reason` 装配（含任务通道/项目分支的 reason）；`_ensure_archive_instance_editable:392` 与 `_assert_instance_visible:475` 豁免改 `is_maintenance_archive` |
| `backend/app/schemas/forms.py` | `FormInstanceRead` 加 `readonly_reason: str \| None = None` |
| `backend/app/services/archive_service.py` | `can_edit_metadata`（`:1503`）维护档案按 `lifecycle_status` |
| `backend/tests/test_phase71_maintenance_editable_gate.py` | 新建，见 §6 |
| `frontend/src/api/forms.ts` | `FormInstanceRead` 加 `readonly_reason?` |
| `frontend/src/utils/formReadonlyReason.ts` + `.spec.ts` | 新建：枚举 → 文案唯一映射 + 守护 |
| `frontend/src/views/FormFillView.vue` | `:683-688` 改渲染 `readonly_reason`，删前端推断 |

不改：`auto_archive_due`（设计正确）、迁移（0051 已带回填）、项目档案任何链路、
`ArchiveEntryContent` / 年度记录接口（能力位已是 Phase 68 口径）。

## 6. 测试清单（照 Phase 65/69 风格：纯函数 + `_FakeSession` 打桩）

后端 `test_phase71_maintenance_editable_gate.py`：

1. `_instance_read`：`archive.status=archived` + `item.status=draft` → `editable=True`、reason None；
2. 同上 + `finalized` → `editable=True`（拍板 ③）；
3. 同上 + `cancelled` → `editable=False`、`readonly_reason="maintenance_cancelled"`；
4. `_instance_read`：`PROJECT` + `archived` → `editable=False`、`readonly_reason="archive_status"`（不许被带偏）；
5. `_instance_read`：维护档案但查不到年度记录 → `editable=False`、reason `maintenance_no_entry`；
6. `_ensure_archive_instance_editable`：`MAINTENANCE` + `archived` → 不抛；
7. 同函数：`PROJECT` + `archived` → 仍抛 `forbidden`「档案已归档」；
8. `_assert_instance_visible(for_write=True)`：维护档案 + 年度记录负责人 → 放行；非负责人且无 override → 403；
9. `can_edit_metadata`：维护档案 `lifecycle=active` → True；`closed` → False；项目档案 `archived` → False；
10. 端点级（TestClient + 打桩）：`PUT /archive-forms/instances/{id}/draft` 维护档案 draft → 200 且 revision +1；
11. schema 契约：`FormInstanceRead` 有 `readonly_reason` 且默认 None。

前端：

- `formReadonlyReason.spec.ts`：4 个枚举 → 文案、未知值回落「当前状态不允许编辑」；
- `FormFillView` 既有 spec 回归（readonly 文案来源变了，注意 mock 补 `readonly_reason`）。

## 7. 验收清单（真机）

1. 教研管理员 → 我维护中的档案 → 在线填报：**不再显示「只读」标签**，字段可输入；
2. 「保存」→ 200，提示「已保存，生成 vN」，`archive_revision` +1；
3. 「新增表格」→ 可新增（不再 disabled）；
4. 「确认」→ `item.status=finalized`，**之后仍可编辑**（Phase 68 口径）；
5. 「作废」→ `cancelled` → 此时才只读，文案是「已作废…撤销取消」；
6. 概览 →「编辑信息」→ 维护档案可编辑（`can_edit_metadata=true`）；
7. 回归：**项目档案**归档后「编辑表格」仍被拦、仍提示走「申请修改」；归档元数据仍不可直接改；
8. 教师端（普通教师）同链路：仅本人年度记录可写，他人记录只读；
9. `alembic upgrade head` 后 `series_key` 非空计数回填结果记录在案（决定是否需要 0054）。

## 8. 风险与边界

- **维护档案 `archive.status` 语义自此明确**：恒为登记态，编辑只看
  `maintenance_item.status` + `lifecycle_status`；`archived`/`draft` 混用是本次根因，代码不再读它判编辑。
- 项目档案链路**零改动**（其 `archived` 是真归档锁），测试用例 4/7 专盯回归。
- `_ensure_archive_instance_editable` 豁免后写权由 `can_write_entry` 兜底，**不是放空**：
  组织范围收敛（`_org_scope_ok`）与负责人判定原样保留。
- 5 条存量「`archived` + `draft`」**不需要数据订正**（代码不再看 `archive.status`）。
- 若真机 `alembic upgrade` 间隔多个版本，按 `docs/phase69` §验收的离线 `--sql` 预演后再跑。

## 9. 执行顺序

1. 后端三处判据 + schema `readonly_reason`（§4.1-4.3 / §4.4 后端半）；
2. 后端测试（§6 后端 11 条）→ pytest / ruff / mypy 门禁；
3. 前端 `formReadonlyReason.ts` + `FormFillView` 接线（§4.4 前端半）；
4. 前端门禁 `fe_gate.cjs tsc|lint|vitest` + build；
5. 文档同步：`api.md`（FormInstanceRead 契约）、`frontend.md`（只读文案唯一映射约定）；
6. 停下汇报 → 真机验收（§7）。

## 10. 实施记录（2026-10-06，代码已落地，未部署）

### 10.1 与本方案的三处偏差（现场收紧）

1. **多修了第 4 处死代码**：`archive_service.ensure_can_edit_archive:1418` 也挂在
   `series_key` 上 —— 而 `save_draft`（任务项 + archive_id 分支）、附件上传
   （`form_attachment_service:112`）、新增表格（`form_service:844`）、PDF 生成
   （`form_pdf_service:794`）都走它。只修 §4.2 两处的话教师保存仍会 403。
   同口径修复（维护档案 + 有年度记录 → 豁免；closed → 403）。
2. **豁免判据收紧为「`archive_type=MAINTENANCE` 且档案下存在年度记录」**
   （新函数 `archive_entry_service.archive_has_entries`，按 `archive_id` 查
   `maintenance_item` 限量 1 条）：纯 `archive_type` 会把**手工上传档案**（该列
   默认值就是 MAINTENANCE，且其 `archived` 是真实审核结论）的归档锁一起放开，
   违反既有 Phase 64 回归测试 `test_archived_manual_instance_still_blocked_but_series_is_not`
   的口径。线上 `series_key`/`maintenance_item_id` 都可能为 NULL，「有没有年度记录」
   才是稳定事实。
3. **`maintenance_no_entry` 不再作为读路径 reason 下发**：未回链年度记录的实例
   （新增表格 / 手工上传）分别回落「长期档案 lifecycle 闸门」与「档案状态闸门」，
   reason 用 `archive_status`；枚举值在前端映射表保留作兜底。这同时修好了
   「新增表格填不了」—— 旧逻辑下维护档案上**额外表**也恒只读。

### 10.2 门禁结果

| 门禁 | 结果 |
|---|---|
| pytest 全量 | **865 passed / 9 环境红 / 10 skipped**（9 条 = 无本机 PG 的 ConnectionRefused，非回归；Phase 71 新增 18 条） |
| ruff | 全绿 |
| mypy | 19 条 / 7 文件（存量，零新增） |
| 前端 tsc / lint | 0 错 |
| 前端 vitest | **329 passed / 50 files**（新增 `formReadonlyReason.spec` 5 条） |
| vite build | 16.32s（`emptyOutDir:false`，dist 残留旧 hash 产物为已知无害现象） |

### 10.3 改动文件清单（实测）

- `backend/app/services/archive_entry_service.py`：新增 `archive_has_entries()`；
- `backend/app/services/form_service.py`：`_ensure_archive_instance_editable` 与
  `_assert_instance_visible` 换判据；新增 `_archive_status_gate()` 纯函数；
  `_instance_read` 插维护分支 + `readonly_reason` 装配；
- `backend/app/services/archive_service.py`：`ensure_can_edit_archive` 同口径豁免；
  `_archive_capabilities.can_edit_metadata` 维护档案按 `lifecycle_status`；
- `backend/app/schemas/forms.py`：`FormInstanceRead.readonly_reason`；
- `backend/tests/test_phase71_maintenance_editable_gate.py`（新增 18 条）；
  `test_phase64_maintenance_archive.py` / `test_form_engine.py` 两处桩随判据更新；
- `frontend/src/api/forms.ts`：`FormInstance.readonly_reason?`；
- `frontend/src/utils/formReadonlyReason.ts` + `.spec.ts`（新增）；
- `frontend/src/views/FormFillView.vue`：只读提示改渲染 `readonlyHint(instance.readonly_reason)`。

### 10.4 真机验收补充

§7 的 9 条照做；另注意：验收前先跑 §4.5 的 `alembic current` / `upgrade head`，
**series_key 回填结果决定 0054 是否需要**；验收 5（作废后只读）现在由后端
`maintenance_cancelled` 下发 + `_ensure_archive_instance_editable` 403 双保险。
