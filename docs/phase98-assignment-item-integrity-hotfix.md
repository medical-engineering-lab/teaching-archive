# Phase 98 · assignment ↔ item ↔ archive ↔ review 四层关系缺陷热修

- 状态：**已实施 · 门禁全绿 · 未部署**
- 前置：Phase 97（材料删除审核与一致性）已实施 · 门禁全绿 · 未部署
- 仓库：`D:\work\jaioxuedangan`
- 铁律：先文档后代码；改源码走**字节级读写** + 精确锚点 `count == 1`；改完换进程复核；**不部署**；
  生产数据脚本只跑 dry-run，未获授权不 `--apply`。

---

> ⚠️ **§3.1 部分被取代（2026-10-16）**：本文件 §3.1「`can_add_entry` 维护档案分支 ——
> 已归档 / 已作废**不得被管理员绕过**」已被
> [decisions/DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md) **部分取代** ——
> **已归档（`archived`）移出该集合**（管理员可为已归档维护档案补材料）、**已作废（`void`）仍在**，
> 且 §3.4「归档后新增材料唯一合法路径 = amend」随之只对**非管理员**与**已作废**档成立。
> §3.1 正文按「历史记录」保留，**请以 DR-007 为准**。

## 0. 背景、口径与前置核查

### 0.1 四层关系（本阶段定死）

| 层 | 表 | 语义 | 本阶段禁止出现 |
|---|---|---|---|
| 配置层 | `maintenance_assignment` | 谁维护哪张表（**配置**） | assignment 还在，item 不在 |
| 材料层 | `maintenance_item` | 一份**实际材料** | item 还在，assignment 已断 |
| 档案层 | `archive` | 档案主体 | archive 已归档，仍能新增 draft 材料 |
| 流程层 | `review_record` / `review_kind` | 审核流程 | 教研删除绕过审核；撤回/退回错恢复别的材料；删除最后一条材料；已提交材料被普通「撤销」取消 |

**层级依赖方向**：`assignment → item → archive`；审核流程（`review_record`）只服务 `archive`，
不下沉到 `assignment`。**不允许**跨层直连（例：由 `assignment` 直接改 `archive.status`）。

### 0.2 缺陷清单与修复归属

| 编号 | 缺陷 | 修复节 | 主要落点 |
|---|---|---|---|
| D1 | assignment 还在，item 不在 | §1 §2 §12 | `archive_entry_service` / `maintenance_chain_service` |
| D2 | item 还在，assignment 已断 | §1 §5 | 同上 |
| D3 | archive 已归档，仍能新增 draft 材料 | §3 §12 | `archive_entry_service.can_add_entry` / `add_archive_entry` |
| D4 | 教研删除绕过审核 | §4 §6 | `can_cancel_entry` / `cancel_archive_entry` / amend 链 |
| D5 | 撤回/退回错恢复别的材料 | §4 §6 | `prev_status` 写入面收敛 + amend 作用域 |
| D6 | 删除最后一条材料 | §5 | `_ensure_not_last_material` 全路径复用 |
| D7 | 已提交材料被普通「撤销」取消 | §4 §5 | `can_cancel_entry` / `cancel_assignment` / `cancel_self_assignment` |
| D8 | void 档案被 amend 复活 | §7 | `material_delete_mode` |
| D9 | 项目档案批删后 PDF 未重生成 | §8 | `archive_service._settle_amend_products` |
| D10 | 同档案多材料自动提交被状态写闸挡住 | §9 | `maintenance_chain_service.auto_archive_due` |
| D11 | 删除材料后协作人状态残留 | §10 | 新辅助 `_recalc_member_status_after_material_delete` |
| D12 | 物理文件清理缺口 / 误删仍被引用文件 | §11 | `_hard_delete_material` |

### 0.3 生产已确认样本（本次盘点输入）

| 样本 | 现象 | 目标 |
|---|---|---|
| assignment `177` | 原 item `261` 已删；archive `267` 下还有未挂接 item `262` | item `262` 回填 `assignment_id = 177`，并同步 term / deadline |
| active assignment 无 item | 共 **14** 条 | 唯一候选的生成单条 apply 动作；多候选出人工清单；无候选按配置补建 item |
| archive `239` | 归档后新增 item `259`（1 revision / 0 attachment） | 出人工清单（有 revision，不自动删） |
| archive `253` | 归档后新增 item `216`（0 revision / 1 attachment） | 出人工清单（有附件，不自动删） |
| archive `220` | 归档后新增 item `206`（0 revision / 0 attachment） | 可安全置 `cancelled` |
| assignment `161` / item `212` / archive `253` | assignment active，item `finalized`，archive archived | 禁止前端「撤销 / 删除记录」取消 |
| assignment `157` / item `208` / archive `253` | 同上 | 同上 |
| assignment `153` / item `199` / archive `220` | 同上 | 同上 |

### 0.4 前置只读核查结论

- WorkBuddy **已收口**：仓库内最近文件变化全部来自本轮 Phase 96 / 97 产出；无 `_t98` / `_p98` 临时文件；
  仓库根 `scripts/` 下的 `_deploy_*` / `_verify_*` / `_probe_*` 全部为 2026-10-06 及更早的历史部署脚本。
- 基线门禁实值（Phase 98 开工前）：

| 门禁 | 基线值 |
|---|---|
| `ruff check app tests scripts` | All checks passed |
| `mypy app` | **16 errors / 6 files**（历史债，只防新增） |
| `pytest -q`（全量） | **1456 passed / 9 failed / 10 skipped**；9 条 FAILED 全部为 `WinError 1225` 连 PG 环境红 |
| `vue-tsc --noEmit` | exit 0 |
| `eslint .` | exit 0 |
| `vitest run` | **67 files / 563 passed** |
| `vite build` | OK（45 chunks；仅 pdfjs `eval` 存量告警） |

---

## 1. 修 assignment ↔ item 断链（D1 / D2）

### 1.1 新增统一辅助（单一真源）

`backend/app/services/archive_entry_service.py` 新增**模块级** async 函数：

```python
async def _find_assignment_successor(
    session: AsyncSession, item: MaintenanceItem, archive: Archive
) -> MaintenanceItem | None
```

**接棒材料判据（全部满足，逐条 SQL 级过滤）**：

1. `archive_id == item.archive_id`（同一档案）；
2. `user_id == item.user_id`（同一当事人）；
3. `form_id` 与 `item.form_id` **相等**（两侧同为 `NULL` 也算相等）；
4. `status != 'cancelled'`；
5. `assignment_id IS NULL`（尚未挂接任何配置）；
6. `id != item.id`（排除自身）。

排序取 `id` **最大**的一条（最近创建者优先）；命中多条时**仍取最大者**（接棒只认一条，不做批量转移）。

### 1.2 接棒动作（找到候选）

按**固定顺序**执行：

1. `successor.assignment_id = item.assignment_id`；
2. 同步 assignment 配置的 `year` / `term` / `deadline` 到接棒材料（`successor.year`、`successor.term`、
   `successor.deadline` 与 `MaintenanceAssignment` 同行字段一致）；
3. 写审计（`OperationType.UPDATE`，`target_type = _TARGET_ENTRY`，`target_id = successor.id`，
   `detail.action = "assignment_successor_transfer"`，附 `from_item_id` / `assignment_id`）；
4. **再**删除原 item（`_hard_delete_material` 的级联删除）。

### 1.3 无接棒（找不到候选）

**返回 400**，文案：`「该材料是维护配置的唯一承载，找不到接棒材料，不能删除；请先让当事人新建一份同表材料」`
（`ErrorCode.INVALID_PARAMETER`）。**不允许删除**。

### 1.4 必须接入本辅助的调用方

| 函数 | 位置 | 说明 |
|---|---|---|
| `_hard_delete_material` | `archive_entry_service.py` | 删 `item` 前若 `item.assignment_id` 非空，先找接棒；无接棒 → 400 |
| `purge_amend_cancelled_materials` | 同上 | 逐条调 `_hard_delete_material`，自动继承；**额外要求**：本函数内不得吞掉「无接棒 400」，须把该 400 记入 `warning` 并**跳过该条**（其余条继续） |
| `delete_maintenance_material` | 同上 | `direct` 分支经 `_hard_delete_material` 继承；`review` 分支不删，故不做接棒 |
| `cancel_archive_entry` 链路 | 同上 | 作废**不改** `assignment_id`，**不做接棒**；`assignment_id` 保持原值 |

**接棒只在「真删」时发生**；作废（`status = cancelled`）与待删登记**不动** `assignment_id`。

---

## 2. 修 `create_self_assignments` 不能自愈（D1）

### 2.1 触发条件

`create_self_assignments`（`maintenance_chain_service.py`）在 `assignment_find_self` 命中
**status 非 `cancelled`** 的行时，**当前**直接 `skipped += 1; continue`。改为：

**若命中行的 status 非 `cancelled` 且该配置名下 item 缺失**（`_assignment_item` 返回 `None`）→
进入**自愈分支**，不再计入 `skipped`。

### 2.2 自愈动作（固定顺序）

1. **先找可回填材料**：`user_id = 本人`、`form_id = 目标 form_id`、`year = payload.year`、
   `assignment_id IS NULL`、`status != 'cancelled'`，取 `id` 最大者；
   - 命中 → `item.assignment_id = existing.id`，并把 `year` / `term` / `deadline`
     同步为本次 payload 的值（`term = payload.term`、`deadline = 解析后的截止日`）；
2. **未命中 → 按配置补建 item**：`repo.item_create(...)` 写入
   `assignment_id` / `form_id` / `form_version_id` / `entry_id` / `user_id` / `college_id` /
   `department_id` / `year` / `term` / `status='draft'` / `deadline`；
   `college_id` / `department_id` 取 `_self_org(principal)`；
3. 回填与补建都要 `_link_series(item, form)` 挂到 series 档案（与新建路径同口径）；
4. 写审计 `action = "self_repair"`（`OperationType.UPDATE`，附 `form_id` / `year` / `term` / `deadline` /
   `repaired_item_id`）。

### 2.3 返回体

返回体新增 `repaired` 计数；**自愈条目计入 `revived`**（与 `revived` 同桶累加），
**不得**计入 `skipped`：

```python
{"created": int, "revived": int, "repaired": int, "skipped": int, "items": list[int]}
```

`items` = `created_ids + revived_ids + repaired_ids` 去重后的列表。

### 2.4 `reassign_assignment` 的 `keep_progress` 模式

`item` 缺失时（`_assignment_item` 返回 `None`）：

1. **先补建 item**：取新教师 `SysUser`；`college_id = new_user.college_id`；
   `department_id = new_user.department_id`（缺失则回落 `college_id`）；
2. 新教师**无学院归属** → **400**（文案：`「新维护教师未归属任何学院，无法改派」`）；
3. 补建字段：`assignment_id` / `form_id` / `form_version_id` / `entry_id` / `user_id = 新教师` /
   `year` / `term` / `status='pending'` / `deadline`；
4. **禁止**只改 `assignment.user_id` 而不落 item。

此时 `notify_item_id` 取补建出的 `item.id`。

---

## 3. 封死「归档后新增材料」（D3）

### 3.1 `can_add_entry` 维护档案分支（顺序改写）

维护档案**只有同时满足**下列条件才允许新增：

1. `archive.status == 'draft'`；
2. `archive.lifecycle_status == 'active'`；
3. 当事人是**负责人本人**，以及本范围管理员（`can_administer_maintenance`）；
4. **未过截止**（`max_item_deadline` 为空视为未过；否则 `deadline >= today`）。

**判定顺序固定**：先查 `status` → 再查 `lifecycle_status` → 再查管理员 → 最后查本人 + 截止。
**管理员不后置**：管理员命中前两条任一失败即 `False`，**不得绕过**。

### 3.2 `can_add_entry` 项目档案分支（顺序保持）

项目档案分支**保持** Phase 88 既有顺序：`status ∈ {archived, void}` → `False`；
`lifecycle_status != 'active'` → `False`；再判管理员；再判 `is_archive_member`。
即项目档案同为「状态闸先于管理员判据」。

### 3.3 `add_archive_entry` 服务层

`add_archive_entry` 的权限判定**只调** `can_add_entry`（唯一真源，Phase 74 既有约定），
`False` → **403**。**不新增**第二条并行判据。

### 3.4 归档后确实需要新增材料

**唯一合法路径**：先进入 `ARCHIVE_AMEND_DRAFT`（`review_kind = 'ARCHIVE_AMEND_DRAFT'`），
由 amend 流程收编。**不允许**在 `status = archived` 的档案上直接创建 `draft` item。

---

## 4. 教研「作废」不能绕过审核（D4 / D5 / D7）

### 4.1 `can_cancel_entry` 新口径（唯一判据）

```python
return material_delete_mode(principal, archive, item) == MATERIAL_DELETE_DIRECT
```

逐个角色落到矩阵：

| 角色 | `material_delete_mode` | 可否作废 |
|---|---|---|
| 超管 | `direct`（任意档案） | **允许** |
| 学院（本院维护档案） | `direct` | **允许** |
| 学院（异院） | `deny` | **拒绝** |
| 教研（本院本室 + 档案已归档） | `review` | **拒绝**（必须走 amend） |
| 教研（未归档 / 已作废 / 跨院 / 跨室） | `deny` | **拒绝** |
| 教师 | `deny` | **拒绝** |
| 项目档案 | `deny`（`supports_material_chain` 之外的作废面） | **拒绝** |

**推翻 Phase 97 §3.5 的两条例外**：教师「本人 draft 自助作废」取消；
`can_administer_maintenance` 未归档管理档放行取消。作废权**只**随 `direct` 走。

### 4.2 `cancel_archive_entry` 同步改写

1. `status` 不是 `draft` / `finalized` → 400（既有）；
2. `can_cancel_entry` 为 `False` → **403**，文案统一 `「无权限作废该材料」`
   （删掉「已确认的年度记录需管理员才能作废」这条分支文案 —— 教师与教研都拿同一条 403）；
3. `_ensure_not_last_material`（既有，保留）；
4. **不写** `maintenance_item.prev_status`（置 `None`）；
5. 审计 `detail.action = "cancel"`，`detail` 去掉 `prev_status` 键，保留 `from_status` / `reason` / `kept`。

### 4.3 `prev_status` 写入面收敛（D5 根因）

**只有 amend 删除路径写 `maintenance_item.prev_status`**：

| 路径 | 写 `prev_status` |
|---|---|
| `_cancel_material_for_amend`（教研点删除 → amend 草稿） | **写**（记删除前状态） |
| `cancel_archive_entry`（direct 作废） | **不写**（保持 `NULL`） |
| `_hard_delete_material`（真删） | **不写**（行被删除） |
| `restore_amend_pending_materials`（退回恢复后） | **清回 `NULL`** |
| `purge_amend_cancelled_materials`（通过批删） | **不写**（行被删除） |

**原因**：`purge_amend_cancelled_materials` 与 `restore_amend_pending_materials` 的唯一范围判据是
`prev_status IS NOT NULL`。direct 作废若也写 `prev_status`，该行会被后续 amend 误清（真删掉原件），
也会被误恢复（把管理员的作废还原成在编材料）。

---

## 5. 取消 / 删除 assignment 必须保护材料（D2 / D6 / D7）

### 5.1 取消前状态闸（`cancel_assignment` / `cancel_self_assignment`）

`item` 存在时，若 `item.status ∈ {finalized, archived, completed}` → **400**
（文案：`「该材料已提交/已归档，不能撤销；如需变更请走归档后修改审核」`）。
判定**位于**既有 terminal-status 判定之后、状态改写之前。

### 5.2 删除记录（`delete_assignment_record` / `delete_self_assignment_record`）

按 `item.archive_id` **分两支**：

| 分支 | 动作 |
|---|---|
| `item.archive_id` 非空 | **不删 item**；`item.assignment_id = NULL`；**保留**材料、内容版本、附件、归档 PDF；删除 assignment 行 |
| `item.archive_id` 为空 | 允许删除 item；再删 assignment 行 |

`_emit_task_center` 与 `_config_audit` 保留；审计 `detail` 增加 `item_kept`（布尔）与 `unlinked`（布尔）。

### 5.3 「未作废材料数量」全路径闸（D6）

所有会**改变某档案未作废材料数量**的路径，**必须先调** `archive_entry_service._ensure_not_last_material`：

| 路径 | 是否过闸 |
|---|---|
| `delete_maintenance_material`（direct 真删 / review 登记） | 过（既有） |
| `cancel_archive_entry`（direct 作废） | 过（既有） |
| `cancel_assignment` | **新增**（`item.archive_id` 非空时） |
| `cancel_self_assignment` | **新增**（`item.archive_id` 非空时） |
| `delete_assignment_record` / `delete_self_assignment_record` | **不过闸**（本支不再改材料状态；有档案时 item 只解链保留） |
| `auto_archive_due` | 不过闸（提交不减少未作废计数） |

`item.archive_id` 为空时**跳过**闸（无档案则无「档案内材料数」这一口径）。

---

## 6. 给 amend 明确作用域（D4 / D5）

### 6.1 新增统一辅助

`archive_entry_service.py` 新增模块级 async 函数：

```python
async def _ensure_amend_draft_started(
    session: AsyncSession, principal: Principal, archive: Archive
) -> bool
```

**行为（幂等）**：

1. `archive.review_kind` 已非空 → 直接返回 `False`（**不**重复写记录）；
2. 否则：
   - `archive.review_kind = _REVIEW_KIND_AMEND_DRAFT`；
   - `archive.review_submitter_id = principal.user_id`；
   - 写**一条** `ReviewRecord(archive_id, reviewer_id = principal.user_id, action='amend_draft',
     from_status='archived', to_status='ARCHIVE_AMEND_DRAFT', reason=None)`；
   - 返回 `True`。

### 6.2 调用点

| 函数 | 替换内容 |
|---|---|
| `_cancel_material_for_amend` | 用本辅助替换「`if not review_kind: 赋值`」两行 |
| `mark_version_pending_delete` | 同上 |

### 6.3 作用域判据

- `form_service._archive_review_scope_start` **不改**：仍取该档案最近一条
  `review_record`（`action ∈ {'amend_draft','amend_submit'}`）的 `created_at`；
  本阶段让它**第一次就能命中**（第 6.1 步落了 `amend_draft` 记录），不再回落到 `archived_at`；
- `purge_amend_cancelled_materials` / `restore_amend_pending_materials` 的过滤条件
  **保持** `status == 'cancelled'` **且** `prev_status IS NOT NULL` **且** `updated_at >= scope_start`；
- **审核退回只恢复本轮**：`scope_start` 之后的待删行；
- **审核通过只清理本轮**：同上；
- **`scope_start` 取不到 → 不删、不恢复**（既有 warning 分支保留）。

### 6.4 直接作废不进 amend

direct 作废**不写** `prev_status`（§4.3），因此**不会**被第 6.3 步的两条过滤命中。

---

## 7. 禁止 void 档案被 amend 复活（D8）

### 7.1 `material_delete_mode` 的教研分支收窄

```python
_status = str(getattr(archive.status, "value", archive.status))
if _status != str(ArchiveStatus.ARCHIVED):
    return MATERIAL_DELETE_DENY
return MATERIAL_DELETE_REVIEW
```

即：**只有 `archived` 允许 `review`**；`void` 从 `review` 集合移除（`void` 维度的
`draft` / `submitted` / `rejected` 一并 `deny`）。

### 7.2 void 档案的清理通道

- **超管 `direct` 删除**：唯一通道（超管分支在任何状态判定之前返回 `direct`）；
- 学院 `direct` 仅覆盖**本院档案**，`void` 档案照 `material_delete_mode` 学院分支（本院即 `direct`）；
- **void 档案不进入教研删除审核**：`material_delete_mode` 在教研分支直接 `deny`。

### 7.3 状态硬编码不动的理由

`_review_amend` 与 `submit_amend` 内 `archive.status = str(ArchiveStatus.ARCHIVED)` 的硬编码
**保持**。D8 的收敛点从「审核产物回写状态」**上移**到「入口拒绝 `void` 进 review」，
避免在 `_review_amend` 内引入第二处状态分支。

---

## 8. 项目档案 PDF 重生成（D9）

`archive_service._settle_amend_products` 的 `settle=True` 非维护分支，改为：

1. `pending_no` 非空 → **照旧**把该版本设为 `archive.current_version_id`；
2. **PDF 重生成判据只认标记位**：`if bool(getattr(archive, "edit_pdf_dirty", False))` →
   调 `_sync_form_pdf_to_archive`，成功后 `archive.edit_pdf_dirty = False`；
   **删掉** `pending_no is None` 这个前置条件；
3. `_sync_form_pdf_to_archive` 抛错 → `sync_detail = {"pdf_generated": False,
   "pdf_error": ...}`（既有口径，不回滚审核结果）。

**覆盖场景**：批删材料后（`_hard_delete_material` → `_mark_pdf_dirty_if_project` 置位）；
批删版本后（`hard_delete_version` → `_mark_pdf_dirty_if_project` 置位）；
**新版本与删除同时存在**（`pending_no` 非空 **且** `edit_pdf_dirty` 为真）→ 两者都执行。

---

## 9. 自动提交按 archive 分组（D10）

`maintenance_chain_service.auto_archive_due` 改为**两阶段**：

### 9.1 阶段一：逐条处理材料

保持既有循环（建档 / 挂接 → `submit_archive_entry(by='auto')`），**但删除**循环内的
`archive.status = ARCHIVED` / `archive.archived_at = now` 两行。

- 材料成功提交 → `auto_submitted += 1`，把该材料所属 `archive` 记入
  `touched: dict[int, Archive]`（同一个 archive 只记一次）；
- 材料提交失败 → `failed += 1`，**不**记入 `touched`。

### 9.2 阶段二：按档案收口

循环结束后遍历 `touched`：逐条 `archive.status = str(ArchiveStatus.ARCHIVED)`；
`archive.archived_at` 为空则填 `now`。随后 `await session.flush()`。

### 9.3 语义

同一 archive 下的**全部到期材料**先提交完，**再**把档案置为 `archived`。
修掉「第一条 item 提交后立即归档，同档案的后续 item 被归档写闸挡住」。
返回体形状不变（`checked` / `created_or_linked` / `auto_submitted` / `failed`）。

---

## 10. 删除项目材料后重算成员状态（D11）

### 10.1 新增辅助

`archive_entry_service.py` 新增模块级 async 函数：

```python
async def _recalc_member_status_after_material_delete(
    session: AsyncSession, archive: Archive
) -> int
```

**规则**：

1. 非项目档案 → 返回 `0`（维护档案无 `archive_member` 行）；
2. 取该档案全部 `ArchiveMember`（`role = 'CONTRIBUTOR'`）：
   - 该成员名下**还有**未作废材料（`maintenance_item` 以 `user_id` 关联、
     `archive_id == archive.id`、`status != 'cancelled'`）→ **保持原状态**；
   - 该成员名下**已无**未作废材料 → `member.status = 'pending'`；
3. `role = 'OWNER'` 的成员**不自动改状态**；
4. 返回被改写状态的成员数。

「成员名下材料」的关联口径：`maintenance_item.archive_id == archive.id` **且**
`maintenance_item.user_id == member.user_id`。

### 10.2 调用点

| 调用方 | 位置 |
|---|---|
| `_hard_delete_material` | 级联删除 + `flush` 之后、写审计之前 |
| `purge_amend_cancelled_materials` | 循环结束后**再调一次**（兜底：本轮无 `purge` 命中但状态需收敛时） |

---

## 11. 修物理文件清理缺口（D12）

`_hard_delete_material` 的附件收集改为**并集**：

1. `ArchiveFormAttachment.maintenance_item_id == item.id`；
2. `ArchiveFormAttachment.instance_id == item.form_instance_id`
   **且** `maintenance_item_id IS NULL`。

**物理文件删除前的引用检查（新增）**：对候选 `archive_file.id` 逐个查
`archive_version` 的 `file_id` 与 `pdf_file_id` 两列；**任一侧仍被引用 → 不删该物理文件**
（`files_kept` 记账）。只有零引用才进 `ArchiveFile` 物理删除集。

`archive_form_attachment` / `archive_form_pdf` 的物理路径照旧直删（它们不被 `archive_version` 引用）。

---

## 12. 数据修复脚本（只读 dry-run，不写库）

### 12.1 `backend/scripts/repair_orphan_assignment_items.py`

**用途**：盘点「active assignment 无 item」并给出接棒建议。

**输出（五段）**：

1. `active assignment 无 item` 清单（`assignment_id` / `user_id` / `form_id` / `year` / `term` / `deadline`）；
2. `候选接棒 item`（每行：`assignment_id` → `candidate_item_id` / `archive_id` / `status`）；
3. `多候选`（候选 > 1 的 assignment，逐条列全部候选 id）；
4. `无候选`；
5. `建议动作`（`transfer` / `manual` / `create_item` / `suggest_cancel`）。

**修复策略**：

- 唯一候选 → 允许生成**单条** apply 动作（`--apply-item <assignment_id>`，一次只处理一条，
  转移 `assignment_id` 并同步 `year` / `term` / `deadline`）；
- 多候选 → 输出人工清单，**不**生成动作；
- 无候选 → 输出「按 assignment 配置补建 item」与「建议取消」的建议，**不**自动执行；
- **禁止**全表 `UPDATE`（脚本内不得出现无 `WHERE` 的 `update()`）。

**默认 dry-run**；`--apply-item` 才写库；无 `--apply-*` 参数时**只读**。

### 12.2 `backend/scripts/repair_post_archive_draft_items.py`

**用途**：盘点 `archived` 维护档案下的 `draft` 材料。

**分类**：

| 分类 | 判据 | 动作 |
|---|---|---|
| 可安全作废 | 该材料 revision 数 `== 0` **且** attachment 数 `== 0` | `--apply` 时置 `status = 'cancelled'`（**软处置，不物理删**） |
| 人工清单 | revision 数 `> 0` **以及** attachment 数 `> 0` | 输出清单，**不自动删** |

**默认 dry-run**；`--apply` 才写库；置 `cancelled` **不写** `prev_status`（§4.3 口径）、
写审计 `post_archive_draft_retired`；**逐行事务**（单行失败不回滚整批）。

---

## 13. 测试清单

### 13.1 后端（`tests/test_phase98_*.py`）

| # | 用例 |
|---|---|
| 1 | 删除 assignment 挂接材料，有接棒 → `assignment_id` 转移成功 + year/term/deadline 同步 |
| 2 | 删除 assignment 挂接材料，无接棒 → 400 |
| 3 | assignment 无 item，重新创建触发修复（`repaired` 计数 > 0，`skipped` 不含它） |
| 4 | `reassign_assignment` `keep_progress` 且 item 缺失 → 自动补建；新教师无学院 → 400 |
| 5 | 归档档案新增材料 → 403 |
| 6 | void 档案新增材料 → 403 |
| 7 | 教研 cancel → 403（拒绝直接 cancel） |
| 8 | direct cancel 不写 `prev_status`（值为 `NULL`） |
| 9 | amend 退回只恢复本轮材料（历史 `cancelled` 不动） |
| 10 | amend 审核通过只删本轮材料 |
| 11 | void 档案不进入 review（`material_delete_mode == 'deny'`） |
| 12 | 项目档案删除材料后 PDF 重生成（`edit_pdf_dirty` 被消费） |
| 13 | 新版本 + 删除材料同时存在时 PDF 仍重生成（`pending_no` 非空且 dirty 为真） |
| 14 | `auto_archive_due` 多材料同 archive 全部处理（两阶段收口） |
| 15 | 删除最后一条材料 → 400；最后一条 assignment item → 400 |
| 16 | `delete_assignment_record` 保留 archived item（`item_kept = True` / `assignment_id = NULL`） |
| 17 | 删除项目材料后 member 状态重算（无未作废材料 → `pending`） |
| 18 | `_find_assignment_successor` 判据六条：同档案 / 同人 / 同表 / 非同 cancelled / 未挂接 / 排除自身 |
| 19 | 脚本：dry-run 不写库 / 幂等 / 迁移与软删分支 / 不回滚整批 / 审计可查 |

### 13.2 前端（`frontend/src/**/*.spec.ts`）

| # | 用例 |
|---|---|
| 1 | `MyMaintenancePanel` 遇到 `item_id === null` 不弹死提示，显示修复/重试入口 |
| 2 | 已归档档案不显示「新增材料」 |
| 3 | `finalized` item 不显示普通「撤销」 |
| 4 | `delete_mode === 'review'` 删除文案正确 |
| 5 | `delete_mode === 'direct'` 删除文案正确 |

---

## 14. 门禁

完成代码后依次运行（**全部门禁通过后停下汇报，不部署**）：

| 门禁 | 命令（cwd） | 通过判据 |
|---|---|---|
| ruff | `ruff check app tests scripts`（`backend`） | All checks passed |
| mypy | `mypy app`（`backend`） | **16 errors / 6 files**，零新增 |
| pytest | `pytest -q -p no:warnings`（`backend`） | 9 条 `WinError 1225` 属基线，其余全绿 |
| vue-tsc | `node fe_gate.cjs tsc`（仓库根） | exit 0 |
| eslint | `node fe_gate.cjs lint`（仓库根） | exit 0 |
| vitest | `node fe_gate.cjs vitest`（仓库根） | 全绿 |
| vite build | 临时脚本调 `build({build:{emptyOutDir:false}})`（`frontend`） | OK；用完**立即删脚本**再跑 lint |

**数据脚本**：只跑 dry-run；**未获用户明确授权，不跑 `--apply`。**

---

## 15. 实施记录

### §15.1 逐项落点

落点用「文件 · 符号」定位，并在源码留 `# Phase 98 §X` 标记，可直接 grep 复核。

| 节 | 缺陷 | 落点（文件 · 符号 / 标记） | 说明 |
|---|---|---|---|
| §1 | D1 / D2 | `app/services/archive_entry_service.py` · `_find_assignment_successor` / `_transfer_assignment_to_successor` | 接棒唯一真源；调用点 `_hard_delete_material` 内 `# Phase 98 §1` |
| §2 | D1 | `app/services/maintenance_chain_service.py` · `create_self_assignments`（`# Phase 98 §2`） | active 配置但 item 缺失 → 先回填、再补建；命中计入 `repaired`，**不再进 `skipped`** |
| §2.4 | 半截状态 | 同上 · `reassign_assignment`（`# Phase 98 §2.4`） | `keep_progress` 先校验并补建 item，再改 `assignment.user_id`；校验失败直接 400，不落半截状态 |
| §3 | D3 | `app/services/archive_entry_service.py` · `can_add_entry`（`# Phase 98 §3.1`）→ `add_archive_entry` | 维护分支**状态闸先于管理员**（已归档 / 已作废不得被管理员绕过）；服务层与能力位 `can_add_entry` 同源 |
| §4 | D4 / D5 / D7 | `app/services/archive_entry_service.py` · `can_cancel_entry`（`# Phase 98 §4.1`）、`cancel_archive_entry`（`# Phase 98 §4.2` / `# Phase 98 §4.3`） | 作废**只随** `material_delete_mode == direct`；教师与教研同一条 403；direct 作废不写 `prev_status` |
| §5 | D2 / D6 / D7 | `app/services/maintenance_chain_service.py` · `cancel_assignment` / `cancel_self_assignment`（`# Phase 98 §5.1`）、`delete_assignment_record` / `delete_self_assignment_record`（`# Phase 98 §5.2`）、新 `_assert_material_floor`（`# Phase 98 §5.3`） | 终态材料禁止被「撤销」；材料已有档案时**只解链不删材料**；「至少留 1 条」闸复用 `archive_entry_service._ensure_not_last_material` |
| §6 | D4 / D5 | `app/services/archive_entry_service.py` · `_ensure_amend_draft_started`（`# Phase 98 §6`）、`_cancel_material_for_amend`、`purge_amend_cancelled_materials` / `restore_amend_pending_materials` | 进入 amend 草稿时一次性落 `review_record(action='amend_draft')` 锚点（幂等）；清理 / 还原只认本轮 `_archive_review_scope_start`，历史 `cancelled` 不动 |
| §7 | D8 | `app/services/archive_entry_service.py` · `material_delete_mode`（`# Phase 98 §7`） | 教研分支收窄为**只 `archived` → `review`**；`void` 由 `review` 移入 `deny` |
| §8 | D9 | `app/services/archive_service.py` · `_settle_amend_products`（`# Phase 98 §8`） | 项目档案 PDF 重生成**只认 `edit_pdf_dirty`**，与删除动作解耦 |
| §9 | D10 | `app/services/maintenance_chain_service.py` · `auto_archive_due`（`# Phase 98 §9`） | 两阶段收口：先逐条处理到期材料，再按 archive 分组置 `archived`（不在循环内置归档） |
| §10 | D11 | `app/services/archive_entry_service.py` · 新 `_recalc_member_status_after_material_delete`（`# Phase 98 §10`） | 材料真删后重算协作人状态（无未作废材料 → `pending`，负责人不动）；`_hard_delete_material` 与批删兜底均接线 |
| §11 | D12 | `app/services/archive_entry_service.py` · `_hard_delete_material`（`# Phase 98 §11`） | `archive_file` 的物理路径要等 `archive_version.file_id` / `pdf_file_id` 引用检查之后再决定是否进删除集 |
| §12 | D1 / D3 | `backend/scripts/repair_orphan_assignment_items.py`、`backend/scripts/repair_post_archive_draft_items.py` | 只读盘点 + 清单导出；`--dry-run` 默认，`--apply-item` 单条，**禁全表 UPDATE**；`--apply` 需用户明确授权 |
| §13 | — | 后端 `tests/test_phase98_assignment_item_integrity.py`（49）、`tests/test_phase98_repair_scripts.py`（24）；前端 `frontend/src/phase98MaterialIntegrity.spec.ts`（4 describe / 12 it / 28 断言） | 另修正 `frontend/src/phase87MaintenanceListParity.spec.ts`（见 §15.3-6） |

### §15.2 门禁实值

实测时间：2026-10-08（Phase 98 实施完成后，仓库 `D:\work\jaioxuedangan`）。

| 门禁 | 命令（cwd） | 实值 | 判据 |
|---|---|---|---|
| ruff | `ruff check app tests scripts`（`backend`） | `All checks passed!` | 通过 |
| mypy | `mypy app`（`backend`） | `Found 16 errors in 6 files (checked 131 source files)` | 零新增（与 Phase 98 前基线相同） |
| pytest | `pytest -q -p no:warnings`（`backend`） | **1530 passed / 9 failed / 10 skipped**（51.89s） | 9 条 FAILED 全部为连接 PG 失败（`ConnectionRefusedError` / `WinError 1225`，本机无 PG，属基线环境红）：`test_archives.py::test_search_returns_paged_envelope`、`test_logs.py` ×4、`test_organization.py` ×2、`test_tasks.py` ×1、`test_users_roles.py` ×1 |
| vue-tsc | `node fe_gate.cjs tsc`（仓库根） | `tsc exit=0` | 通过 |
| eslint | `node fe_gate.cjs lint`（仓库根） | `lint exit=0` | 通过 |
| vitest | `node fe_gate.cjs vitest`（仓库根） | **68 files / 575 passed** | 通过 |
| vite build | 临时脚本 `build({ root, build: { emptyOutDir: false } })`（`frontend`） | `✓ built in 16.43s` | OK；**已删脚本**并复跑 `lint exit=0` |

对比基线（§0.4）：pytest `1456 → 1530 passed`（+74：Phase 98 后端新增 73 + 连带改写），vitest `67 files / 563 passed → 68 files / 575 passed`（+1 spec / +12 it）。mypy 维持 16/6，ruff / tsc / lint / build 全绿。

**数据脚本**：仅在本机执行 dry-run（因无 PG 直接 `ConnectionRefusedError`，与基线环境红同因）；纯函数逻辑已由 `tests/test_phase98_repair_scripts.py` 以 importlib 桩全面覆盖。**未执行任何 `--apply`，未改动生产库数据。**

### §15.3 偏差表与被推翻的旧契约

实施过程中共 6 处需要**主动推翻既有契约**（均为本阶段定死的口径变化，非回归）：

| # | 偏差 / 被推翻的旧契约 | 原口径（出处） | 新口径（本阶段） | 连带修改 |
|---|---|---|---|---|
| 1 | `can_add_entry` 维护分支**判定顺序**（D3 根因） | Phase 74 起：管理员可对非 draft 档案新增材料 | §3.1 **状态闸先于管理员** —— 已归档 / 已作废一律 `False` | `tests/test_phase74_maintenance_add_entry.py`：`test_configure_in_scope_can_add` 改为 `status="draft"` 才 True；新增 `test_configure_in_scope_archived_denied` |
| 2 | 教师「本人 draft 自助作废」（D7 根因） | Phase 97 §3.5：`can_cancel_entry` 对 owner + `self:edit` 放行 | §4.1 **只随** `material_delete_mode == direct`；教师自助通道取消 | `tests/test_phase65_teacher_permission.py`（`can_cancel` 矩阵 3 处 True→False、`test_capabilities_for_finalized_admin_can_cancel` → `..._cannot_cancel`）、`tests/test_phase64_maintenance_archive.py::test_can_cancel_entry_matrix` 重写、`tests/test_phase97_material_delete_review.py` 断言同步 |
| 3 | `void` 档案视同 `archived` 进 review（D8 根因） | Phase 97：`material_delete_mode` 对 `archived` / `void` 都给教研 `review` | §7.1 **只有 `archived` 允许 `review`**；`void` 移入 `deny` | `tests/test_phase90_delete_and_review_scope.py`：`test_delete_version_void_treated_like_archived` → `test_delete_version_void_moved_out_of_review` |
| 4 | `reassign_assignment` `keep_progress` 半截状态（源码 bug，非契约） | 原实现先改 `assignment.user_id` 再进分支校验 | §2.4 先校验并补建 item，再改 `user_id`；失败直接 400 | 无既有用例覆盖，由新增用例固化；`_assert_material_floor` 收窄类型（`getattr(item, "archive_id", None)` 守卫）以兼容旧桩并消除 mypy 新增 |
| 5 | 删除 assignment 记录时连带删材料（D2 / D6） | Phase 53：`delete_self_assignment_record` 连 `cancelled` 材料一起删 | §5.2 材料**已有档案**时只解链（`assignment_id = NULL`），不删材料；无档案才连材料一起删 | `tests/test_phase53_maintenance_scope_self.py::test_delete_self_assignment_record_deletes_cancelled_rows` 断言改为「`item_kept` / `assignment_id` 为 `None` / `session.deleted == [assignment]`」 |
| 6 | 前端「缺 item」处理（D1 / D3 前端侧） | Phase 87：`ensureRowArchive` 直接按 `item_id` 补建档案 | §2 / §13：先 `repairMissingItem(target)`（重放 `createSelfAssignments` 自愈），再 `ensureArchiveForItem(itemId)` | `frontend/src/phase87MaintenanceListParity.spec.ts` 的 `ensureRowArchive` 断言改写 |

**测试桩连带补齐**（源码新调用导致旧桩形状不足，非契约变化）：
- `tests/test_phase73_material_ops.py` · `_FakeSession` 增 `ref_count`，`scalar` 分流 `archive_version` 引用计数与「未作废材料数」（对应 §11 物理文件清理判据）。
- `tests/test_phase78_archived_amend.py` · `_SaveSession` 增 `add` 方法（对应 §6 写 `review_record`）。
- `tests/test_phase95_material_permission.py` · `_DelSession` 增 `add` 方法（同上）。

**未偏离项**：迁移单头仍为 `0056`（Phase 98 无新增迁移）；`ArchiveEntryPanel.vue` 未删；维护档案 403 文案 / 错误码沿 Phase 81 契约未动；`auto_archive_due` 到期自动建档函数的守卫测试未动。
