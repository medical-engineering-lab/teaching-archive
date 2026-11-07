# Phase 101 · 作废整个维护档案 · 整档提交不得绕过 amend · 统一 `M-` 编号

> 编号说明：**Phase 100 已被「协作人确认 / 材料可见性 / 整档 ZIP」占用**
> （`docs/phase100-collaborator-scope-and-bundle-download.md`），故本阶段编号 **101**。
> 本文档是实现记录（实施后回填），口径以代码 + 测试为最终真源。

---

## §0 口径总表

### §0.1 前置复核（Phase 99 / 100 在场，本轮**未重做**）

- Phase 99 §10 的 assignment 接棒热修在场（`_find_assignment_successor` → 局部 `assignment_id` → 锁两行 →
  原材料置 `None` + flush 释放唯一键 → 接棒方占用 + 二次 flush）。本轮**未触碰**该函数。
- Phase 99 §2.1 的材料删除第 4 档 `draft_direct` 在场，本轮**未改**材料删除口径。
- Phase 100 的 `project_member_read_scope` / `_other_member_material` / 整档 ZIP 在场，本轮**未改**。

### §0.2 本轮定死的三条口径

| 口径 | 内容 |
|---|---|
| **作废整个维护档案** | 维护配置页「撤销」在该档案**只剩 1 条未作废材料**时是死路（撞 `_assert_material_floor`）。改由「作废整个档案」出入：档案置 `void` + 配置撤销 + 未作废材料 `cancelled`，**不物理删除**。 |
| **整档提交闸门** | 维护档案处于 `review_kind` 非空（归档后修改中）或 `status ∈ {submitted, reviewing}` 时，**禁止**整档「提前提交」——否则绕过 `ARCHIVE_AMEND` 审核链直达归档。 |
| **新档案编号** | 维护档案建档编号统一走 `archive_code_service.generate_archive_no(kind=KIND_MAINTENANCE, allow_suffix=False)` → `M-…`；项目档案仍 `P-…`。旧存量 `MAINT-*` **不回填**。 |

---

## §1 Spec A：作废整个维护档案

### §1.1 为什么需要（问题链）

维护档案配置页操作列原有三档：`撤销` / `删除` / `改派`。当某档案**只剩 1 条未作废材料**时：
「撤销」会减少该档案未作废材料数 → 撞 `_ensure_not_last_material` 保底闸 → 400
「该档案只剩一份材料，不能删除」；而前端**没有任何**「把整个档案作废掉」的入口 → **死路**。

### §1.2 服务层单一收口（唯一真源）

`backend/app/services/maintenance_chain_service.py::_void_maintenance_archive_core()`

固定动作（**不物理删除任何行**）：

1. `archive.status = void` + `archive.lifecycle_status = "closed"` + `archive.updated_at = now`；
2. `assignment.status = "cancelled"`；
3. 该档案下**所有未作废**（`status != 'cancelled'`）的 `maintenance_item` 置 `cancelled`（逐条，返回 `cancelled_materials` 计数）；
4. 写审计：`operation_type=UPDATE`、`action='void_maintenance_archive'`、detail 带
   `archive_id / archive_status / user_id / reason / cancelled_materials / source`；
5. 通知教师（`NotificationType.MANUAL_REMIND`，标题「维护档案已作废」）。

状态闸：

- `item is None` → 400「该维护配置没有关联的维护项，无法作废档案」；
- `item.archive_id` 为空 → 400「该维护项尚未建档，无法作废档案」；
- 档案不存在 / 已软删 → 404；
- 档案类型非 `MAINTENANCE` → 400「只有维护档案支持整档作废」；
- 档案 `status == void` → **幂等返回** `{idempotent: True, cancelled_materials: 0}`（不重复写审计 / 通知）；
- 档案 `status ∉ {draft, rejected}` → 400「当前档案状态（xxx）不允许作废：仅「草稿 / 已退回」的维护档案可作废」。

返回体：`{archive_id, assignment_id, archive_status, cancelled_materials, idempotent}`。

### §1.3 两个通道（共用同一 core，避免口径漂移）

| 通道 | 函数 | 组织范围 |
|---|---|---|
| 配置页 | `void_maintenance_archive()` | `_config_scope` + `_assert_in_scope`（超管全量 / 学院本院 / 教研室本室） |
| 我维护的档案 | `void_self_maintenance_archive()` | `_assert_self_assignment`（恒按本人收窄） |

> ⚠️ **顺序注意**：配置页通道的 `_assert_in_scope` **先于** core 内「无维护项」检查。
> 因此 `item is None` 且 principal 非超管时得到的是 **403**（不是 400）；要命中 400 须用超管。

### §1.4 端点

`backend/app/api/v1/endpoints/maintenance.py`

- `POST /maintenance/assignments/{assignment_id}/void-archive`（依赖 `_config_panel`，与「撤销」同一写权限）
- `POST /maintenance/self/assignments/{assignment_id}/void-archive`（依赖 `_self_edit`）

请求体 `MaintenanceVoidArchive | None`（`reason` 可选，≤500，仅审计留痕）。

### §1.5 列表能力位（后端唯一真源，前端只读）

`list_assignments` 内**批量**统计（**禁止 N+1**）：

- `archive_statuses`：一次 `select(Archive.id, Archive.archive_type, Archive.status)`（与既有 `archive_types` 同一次查询产出）；
- `live_counts`：一次 `GROUP BY MaintenanceItem.archive_id`（`status != 'cancelled'`）。

逐行算出四个新字段（`schemas/maintenance.py::MaintenanceAssignmentRow`）：

| 字段 | 判据 |
|---|---|
| `live_material_count` | 该档案未作废材料数 |
| `can_cancel_assignment` | `item 存在 && live > 1 && item.status ∉ {finalized, archived, completed}` |
| `can_void_archive` | `live == 1 && 档案类型 == MAINTENANCE && 档案 status ∈ {draft, rejected}` |
| `void_blocked_reason` | `submitted/reviewing` → 「档案正在审核中，不能作废」；`archived` → 「档案已归档，不能作废」；`void` → 「档案已作废」 |

### §1.6 前端

- `api/maintenance.ts`：`voidMaintenanceArchive(assignmentId, reason?)` / `voidSelfMaintenanceArchive(assignmentId, reason?)`
  + `interface VoidArchiveResult`；`MaintenanceAssignmentRow` 透出四个新字段。
- `MaintenanceConfigPanel.vue` 操作列：`v-if row.can_void_archive` → **「作废整个档案」**；
  ⚠️ 2026-10-13 **记录更正**：配置页的「作废整个档案」**已按既有记录下线** —— 记录源
  `frontend/src/archiveListNavigation.spec.ts`「removes the obsolete void action from
  maintenance configuration」（在基线 `673bb58` 内）。作废入口改由**自服务端的档案详情抽屉**
  承担（`voidSelfMaintenanceArchive`）。

  `v-else-if !isTerminalRow(row)` → 「撤销」（`:disabled="!canConfig || row.can_cancel_assignment === false"`，
  `title` 透出 `row.void_blocked_reason ?? '当前状态不能撤销'`）；`v-else` → 「删除」。
- `MyMaintenancePanel.vue` 同能力位、同口径（「作废整个档案」优先于「删除记录 / 撤销」）。
- `onVoidArchive(row)`：`ElMessageBox.confirm`（说明「档案会停用 / 配置会撤销 / 不物理删除」）→ 调接口 → 成功提示 + 刷新。

---

## §2 Spec B：整档提交不得绕过 amend

### §2.1 `can_submit_maintenance` 收紧

`backend/app/services/archive_entry_service.py::can_submit_maintenance()`

仅当**全部**满足才 `True`：

- `is_maintenance_archive(archive)`；
- `archive.status ∈ {draft, rejected}`（**`submitted` / `reviewing` / `archived` / `void` 一律 False**）；
- `archive.review_kind` 为空（**归档后修改中 → False**）；
- `archive.lifecycle_status == "active"`；
- 超管 **或** 本人负责（`responsible_user_id == principal.user_id`）。

> 该函数同时是 `archive_service._archive_capabilities()["can_attempt_submit_maintenance"]` 的唯一来源 →
> 前端「提前提交」按钮的显隐**自动跟着收紧**，无需前端另判 `review_kind`。

### §2.2 `submit_maintenance_archive` 前置 400 + 幂等收窄

在**幂等分支之前**插入两道闸：

- `review_kind` 非空 → 400「档案正在修改或审核中，不能整档提前提交」；
- `status ∈ {submitted, reviewing}` → 400「档案正在审核中，不能整档提前提交」。

**幂等仅**发生在 `status == archived and review_kind is None`（已归档且不在审核链上）——
已归档 + `review_kind` 非空（归档后修改中）会被上面的 400 拦下，**不静默吞掉**。

### §2.3 前端主操作

`frontend/src/utils/archiveActions.ts::maintenancePrimary()`：能力位 `can_attempt_submit_maintenance` 为假时，
若 `status ∈ {submitted, reviewing}` → 返回 `{code: 'view_timeline', label: '查看审核进度'}`（**不再回落**误导性的「查看内容」）。

---

## §3 Spec B：统一新档案编号 `M-` / `P-`

### §3.1 单一入口

`archive_code_service.generate_archive_no()` 是编号唯一入口：

- `KIND_MAINTENANCE = "M"`、`KIND_PROJECT = "P"`；
- 维护档案 `allow_suffix=False`（不带 `.I` 后缀）。

### §3.2 建档链路

`archive_entry_service.get_or_create_archive_series()`：

- 签名新增 `term: int = 0`；
- 新增私有辅助 `_generate_maintenance_archive_no(session, ..., form_id, category_id)`：
  有 `form_id` → 用表格主题码；`form_id is None`（仅附件型）→ `theme_code_for_category(...)`；
- `archive_no=""` → `archive_no = await _generate_maintenance_archive_no(...)`；
- **删除**旧赋值 `archive.archive_no = f"MAINT-{archive.id}"`。

调用点 `_create_plain_archive_for_item` / `_create_archive_for_item` / `_link_series` 全部补 `term=0`。

### §3.3 存量兼容策略

存量 `MAINT-*` 编号**保留、不回填**（无迁移、无 backfill）；本链路此后**不再产生** `MAINT-*`。
同 `series_key` 命中已有档案时**不生成编号**（幂等，测试已钉）。

---

## §4 数据修复脚本（`archive 277`）—— **未执行**

`backend/scripts/repair_amend_bypass_to_submitted.py`

- **默认 dry-run**；`--apply` 仅允许 `--archive-id 277`（其它 id 直接退出码 2，不碰库）；
- 校验收紧：id == 277 / `status == archived` / `review_kind == "ARCHIVE_AMEND"` /
  `review_submitter_id == 6` / 无 `amend_approve` / 无 `amend_reject` 决策记录；
- `--apply` 只把 `archive.status` 置 `submitted`（**保留** `review_kind` / `review_submitter_id`；
  **不动** item / revision / PDF / 附件）；写 `operation_log`（`operation_type="repair_amend_bypass"`）；
- 已是 `submitted` → 幂等。

> **本轮未跑 `--apply`**，仅按要求准备脚本。

---

## §5 测试

**后端** `backend/tests/test_phase101_void_archive_and_amend_guard.py`（**46 条**，Phase 148 后全绿）

- Spec A：作废成功（archive/assignment/材料三态 + 审计 + 通知 + 不物理删除）；已 void 幂等；
  `submitted` / `archived` 拒绝；非本组织 403；无维护项 400（超管）；未建档 400；自服务非本人拒绝；
  `cancel_assignment` / `cancel_self_assignment` 最后一份材料 → 自动整档作废（Phase 148 修订）。
- 能力位：`live==1` → `can_void_archive`；`live>1` → `can_cancel_assignment`；
  `submitted/archived/void` → `void_blocked_reason`；项目档案恒不可作废；live==1 且可作废时 `can_cancel_assignment` 也放行。
- Spec B：`can_submit_maintenance` 矩阵；`submit_maintenance_archive` 两条 400；幂等只在 `archived & review_kind is None`。
- 277 脚本：`evaluate` 矩阵 / 仅 277 可 apply / dry-run 不写库 / apply 置 `submitted` + 写日志 / 幂等。
- 编号：`M-` 维护 / `M-` 仅附件 / 同 series 不生成 / `P-` 项目 / `MAINT-` 源码 needle 消失。

**改写**（源码推进后旧契约过期）

- `tests/test_phase53_maintenance_scope_self.py`：monkeypatch `archive_code_service.generate_archive_no` + 断言 `archive_no.startswith("M-")`。
- `tests/test_phase64_maintenance_archive.py`：同上 + 断言具体编号。

**前端** `frontend/src/phase101VoidArchiveAndAmendGuard.spec.ts`

- 纯函数：审核中（`submitted` / `reviewing`）→ `view_timeline`「查看审核进度」；草稿 + 能力位 → 「提前提交」；归档 → 「查看内容」。
- 源码审查：`voidMaintenanceArchive` / `voidSelfMaintenanceArchive` 与两端点路径、四能力位字段、
  配置页与「我维护的档案」的作废入口优先级、「提前提交」只读后端能力位。

---

## §6 门禁实值（2026-10-09 实跑）

| 门禁 | 命令 | 结果 |
|---|---|---|
| ruff | `ruff check app tests scripts` | ✅ All checks passed |
| mypy | `mypy app` | 16 errors / 6 files（**存量基线，零新增**；131 源文件） |
| pytest | `pytest -q -p no:warnings` | **1676 passed · 9 环境红 · 10 skipped**（红全是 `ConnectionRefusedError` / `WinError 1225`，本机无 PG） |
| vue-tsc | `node fe_gate.cjs tsc` | ✅ 0 |
| eslint | `node fe_gate.cjs lint` | ✅ 0（临时构建脚本已删并复跑确认） |
| vitest | `node fe_gate.cjs vitest` | **71 files · 611 passed** |
| vite build | 临时脚本 `build({build:{emptyOutDir:false}})` | ✅ `built in 24.31s`，脚本用完即删 |

对照上一阶段（Phase 100）：pytest 1634 → **1676**（+42 = 本阶段新增后端测试）；vitest 70 files/600 → **71 files/611**（+1 file/+11）。
无新增迁移（alembic 单头仍 `0056`）。

---

## §7 未做 / 边界（**必须知悉**）

- **未部署**；**未执行** `--apply` / `--cleanup`；**未改生产数据**；**未新增迁移**（单头仍 `0056`）；**未初始化 Git**。
- 存量 `MAINT-*` 不回填（仅保证新链路不再产生）。
- 「作废整个档案」只放开 **draft / rejected**；已归档的维护档案**不能**借此作废（走档案作废另议）。
- 前端两面板的「作废」入口**不判断角色**，只读后端能力位（能力字段化口径）。
- Phase 102 拟覆盖的「维护档案管理删除走 `ARCHIVE_DELETE` / 材料删除 review 真进 `ARCHIVE_AMEND` /
  管理端修改归档材料 / 退出三选项」**不在本阶段范围**。

---

## §8 2026-10-17 修订：最后一份材料「撤销」= 整档作废（Phase 148）

前文 §0.2 / §1.1 / §1.5 / §5 记录的「只剩 1 条时撤销 400，改用另一个作废入口」是 Phase 101 当时口径。
Phase 148 起以本节为准：

- `cancel_assignment` / `cancel_self_assignment` 仍先过 `_assert_material_floor`；命中最后一份材料时
  **不再抛 400**，原地调用 `_void_maintenance_archive_core(...)`，返回体即
  `{archive_id, assignment_id, archive_status: "void", cancelled_materials, idempotent}`。
- 审计 `action=void_maintenance_archive`，`source=cancel_last_material` /
  `self_cancel_last_material`。
- 列表能力位 `can_cancel_assignment` 对「live==1 且维护档案为 draft/rejected」也置 `true`；
  配置页按钮仍叫「撤销」，确认框明确提示「将作废整个档案」。
- 自服务抽屉在 `can_void_archive=true` 时只显示「作废整个档案」，不再并列一个「撤销」。
- 不物理删除档案、配置或材料；配置页撤销后仍沿用既有「撤销后删除配置记录」的收尾。
