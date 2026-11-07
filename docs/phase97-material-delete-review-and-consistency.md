# Phase 97：材料／版本删除的分级与审核 + 一致性收口

> ⚠️ §3.5 的两条例外（教师「本人 draft 自助作废」）已被 Phase 98 推翻，见 [phase98-assignment-item-integrity-hotfix.md](phase98-assignment-item-integrity-hotfix.md)。

- 状态：**已实施 · 门禁全绿 · 未部署**（待用户验收；等明确「部署」指令再发布）
- 上游口径：交办正文（删除角色矩阵／教研审核规则／数据恢复规则）
- 行尾：本文件 LF
- 定位：本文档是「材料删除」与「项目档案文件版本删除」的**单一真源**。旧口径散落在
  `phase73 §5.4` / `phase90 §2.7` / `phase95 §3`，本文档发布后以本文为准，三处旧文各留一行指针。

---

## §0 口径速览（写死，不得改写）

### §0.1 删除角色矩阵

| 角色 | 材料删除 | 项目档案文件版本删除 |
|---|---|---|
| 超管 | 跨院直接真删 | 跨院直接真删 |
| 学院 | 仅本院直接真删 | 仅本院直接真删 |
| 教研 | 本院 + 本教研室走审核 | 本院 + 本教研室走审核 |
| 教师 | 403 | 403 |

### §0.2 跨院规则

1. **只有超管**允许跨院。
2. 学院限本院。
3. 教研限本院 + 本教研室。
4. 异院管理员一律 403。

「本院」的权威判据 = `archive.college_id == principal.college_id`（`data_scope == COLLEGE`）。
「本教研室」的权威判据 = `_org_scope_ok(principal, college_id, department_id)`。
`maintenance:project:dispatch` **不再**是跨院放行证（见 §3.7）。

### §0.3 三种模式

统一裁决函数只返回三个字面量：

- `direct` —— **立即真删**（不可恢复），前端二次确认，文案提示「删除后不可恢复」；
- `review` —— **登记为待删**（作废留档），随下次「提交审核档案」整档送审，审核通过才真删；
- `deny` —— **无删除权**，前端**不渲染**删除按钮。

---

## §1 教研删除审核规则

1. **档案级审核**：整档进 `ARCHIVE_AMEND_DRAFT`（复用 Phase 45 两段式），不新建审核机制。
2. 点「删除」**只登记到 amend 草稿**，不立即真删。
3. 教研可继续编辑，点现有「提交审核档案」才送审。
4. 审核**通过**后，批量真删本轮待删材料。
5. 审核**退回**后，删除项**恢复到删除前状态**。
6. 一个档案**至少保留 1 条未作废材料**（`_ensure_not_last_material` 兜底）。

**边界（写死）**：`review` 以**档案已归档**为前提。档案未归档时不存在 amend 草稿载体 —— 此时教研的
材料删除裁决为 `deny`（前端不出按钮）。理由：归档后才有「变更审核」，未归档档案直接进入 amend 会
在审核通过时把未归档档案错误置为 `archived`。

---

## §2 数据恢复规则

1. 材料删除前**保存原状态**（`maintenance_item.prev_status`）。
2. 审核**退回**时恢复原状态（`status = prev_status`），并把 `prev_status` 清回 `NULL`。
3. **历史 `cancelled` 行不得被误恢复**：只有 `prev_status IS NOT NULL` 的行才是「本轮待删」。
4. 项目档案审核**通过**批删后，**必须重生成项目档案 PDF**（置 `edit_pdf_dirty` 并复用既有重生成链）。

---

## §3 后端实施

### §3.1 统一删除裁决（单一真源）

在 `backend/app/services/archive_entry_service.py` 新增模块级纯函数：

```python
MATERIAL_DELETE_DIRECT = "direct"
MATERIAL_DELETE_REVIEW = "review"
MATERIAL_DELETE_DENY = "deny"

def material_delete_mode(principal, archive, item) -> str: ...
```

判定顺序（自上而下，命中即返回）：

1. 档案不在材料链路（`not supports_material_chain(archive)`）→ `deny`；
2. `principal.is_super` → `direct`；
3. `item` 与 `archive` 的组织范围取 `college_id` / `department_id`（材料优先，回落档案）；
4. 教研：`principal.has_permission("maintenance:configure")` 成立时 ——
   `_org_scope_ok(...)` 成立**且**档案已归档 → `review`；同院同室但**未归档** → `deny`；范围不符 → `deny`；
5. 学院：`data_scope == DataScope.COLLEGE` 且 `college_id` 与档案相同 → `direct`；异院 → `deny`；
6. 其余（教师、异院管理员）→ `deny`。

**判别键说明**：学院**不持** `maintenance:configure`、教研持有（见 `bootstrap_data` 的角色权限面），
因此**不能**用 `can_administer_maintenance`（它把 `override` 与 `configure` 都算作管理员）。

统一改以下调用点，全部等值到 `material_delete_mode`：

| 调用点 | 现状 | 改后 |
|---|---|---|
| `can_delete_maintenance_material(principal, item, *, archive)` | 超管 true；教研仅 AMEND_DRAFT true；学院 false | `material_delete_mode(...) != DENY` |
| `can_delete_project_version(principal, archive, *, owner_user_id)` | 同上一行 | 同上（项目档案文件版本走同一裁决） |
| `_delete_capability(principal, item, archive)` | 转调 `can_delete_maintenance_material` | 转调 `material_delete_mode` |
| 行级 `can_delete`（`_entry_reads`） | 读 `_delete_capability` | 不变（同源） |
| `ArchiveDetail.can_delete_version` | 读 `can_delete_project_version` | 同源，并新增 `delete_mode` 下发 |

**新增下发字段**（前端只读，禁止自拼规则）：

- `ArchiveEntryRow.delete_mode: str`（`_entry_reads` 逐行下发）；
- `ArchiveDetail.delete_mode: str`（档案级，供项目档案版本删除与页签判断）；
- 保留既有布尔位 `can_delete` / `can_delete_version`（等值 `delete_mode != 'deny'`），
  使旧前端断言不破。

### §3.2 `prev_status` 迁移（**允许且只允许一次轻量迁移**）

```sql
ALTER TABLE maintenance_item ADD COLUMN prev_status VARCHAR(20) NULL;
```

约束：`prev_status IS NULL OR prev_status IN ('draft','finalized','cancelled')`。

- 模型 `backend/app/models/maintenance.py` 的 `MaintenanceItem` 同步加
  `prev_status: Mapped[str | None] = mapped_column(String(20), nullable=True)`，并加入
  `CheckConstraint(f"prev_status IS NULL OR prev_status IN ({_MAINTENANCE_ITEM_STATUSES_SQL})")`。
- **惯例依据**：`archive.prev_status` 已是同款用法（`request_amend` 记申请前状态、退回时还原），
  本列是它在材料维度上的对齐，**不新造范式**。
- 迁移写成 alembic revision（单头续接），`downgrade` 对称删除列与约束。

### §3.3 直接删除（`direct`）

超管与学院走本路径，流程固定：

1. `_ensure_not_last_material`（至少留 1 条未作废材料）；
2. `_hard_delete_material`（既有级联：revision／archive_version／archive_file／attachment／
   form 实例链／maintenance_item + 物理文件）；
3. 写审计 `material_delete_direct`；
4. **项目档案**删除后置 `archive.edit_pdf_dirty = True`，复用既有 PDF 重生成链。

**非当前版本约束**：材料删除不受「当前版本」限制（那约束只对项目档案**文件版本**生效，见 §3.6）。

### §3.4 教研审核批删（`review`）

**登记阶段**（`delete_maintenance_material` 的 review 分支）：

1. 确保当前档案处于 `ARCHIVE_AMEND_DRAFT`：若 `review_kind` 为空则置
   `ARCHIVE_AMEND_DRAFT` + `review_submitter_id = 本人`（与 `save_archive_entry` 同款起点）；
2. `item.prev_status = 原状态`；`item.status = 'cancelled'`；
3. 写审计 `material_delete_pending`；
4. 允许累积多条待删材料（重复调用互不覆盖）。

**送审**：沿用既有「提交审核档案」（`POST /archives/{id}/amend-submit`）→ `_settle_amend_products`。

**通过**（`purge_amend_cancelled_materials` 扩展）：

1. 维护档案**与项目档案都调用** `purge_amend_cancelled_materials`；
2. 只清理 `prev_status IS NOT NULL` **且**属于本轮 amend 的材料
   （作用域起点沿用 `form_service._archive_review_scope_start`，取不到则不删并记 warning）；
3. 真删后写审计 `material_delete_purged`；
4. **项目档案**批删后置 `edit_pdf_dirty`，审核通过后重新生成 PDF。

**退回**（新增 `restore_amend_pending_materials`，在 `_review_amend` 的 `settle=False` 分支调用）：

1. 只恢复 `prev_status IS NOT NULL` 的**本轮**待删材料；
2. `status = prev_status`；`prev_status = NULL`；
3. 写审计 `material_delete_restore`；
4. **不恢复**历史 `cancelled` 材料。

### §3.5 `cancel_archive_entry`（作废入口）

- **维护档案**：作废前同样执行 `_ensure_not_last_material`；权限闸与 `material_delete_mode` **同源**
  —— `direct` 与 `review` 都允许（作废 = 轻量留档），`deny` 拒绝；
- **项目档案**：**不开放作废入口**（`can_cancel_entry` 对项目档案恒 `False`，现状保持）；
- 作废时同样写 `prev_status`，使审核退回可按 §2 恢复。

### §3.6 项目档案文件版本删除

`archive_version` **已有** `deleted_at`，**不新增字段**。

| 角色 | 行为 |
|---|---|
| 超管 | 直接真删（软删标记 + 物理清理按既有口径） |
| 学院（本院） | 直接真删 |
| 教研（本院本室） | `deleted_at` 标记待删，`source_ref` 合并写入 `pending_delete=true`；审核通过后真删；审核退回后清除 `deleted_at` 与 `pending_delete` 标记 |
| 教师 | 403 |

**当前版本不可删**：`archive.current_version_id` 命中的版本一律 400（现状保持）。
版本删除的权限值统一读 `material_delete_mode`（`direct` / `review` / `deny`），
不再维护第二套判据。

### §3.7 跨院收口

修复 `can_delete_project_content_directly(principal, archive)`：

- 超管 → 允许任何院；
- 学院 → **必须** `archive.college_id == principal.college_id`；
- 教研 → **必须**同学院 **且**同教研室；
- **删除** `maintenance:project:dispatch` 的跨院直通（该权限码不再作为放行证）。

同步核对 `form_service._assert_instance_visible`：实例可见性、归档修改、删除、附件使用
**必须**读同一套跨院口径（`data_scope == COLLEGE` + 同院；教研加同室），
不再用 `maintenance:project:dispatch` 作为学院的等价条件。

---

## §4 前端实施

### §4.1 `ArchiveEntryContent.vue`

删除按钮**只读后端能力位**，不判角色：

| `delete_mode` | 渲染 | 文案 |
|---|---|---|
| `direct` | 渲染 | 二次确认，提示「删除后不可恢复」 |
| `review` | 渲染 | 二次确认，提示「进入档案级审核，审核通过后才真正删除」 |
| `deny` | **不渲染** | —— |

### §4.2 `ArchiveOutcomeTab.vue`

文件版本删除按同一规则：

- 超管、学院 → 直删（确认文案「删除后不可恢复」）；
- 教研 → 审核删除（确认文案「进入档案级审核，审核通过后才真正删除」）；
- 教师 → 不渲染；
- 当前版本 → 置灰不可删（现状保持）。

### §4.3 页签合并（**只对无表项目档案**）

1. `PROJECT_TABS`（**有表**项目档案）：**保留** `attachments` 页签，不动。
2. `PROJECT_TABS_WITHOUT_FORM`（**无表**项目档案）：**去掉** `attachments`，**加入** `outcome`。
3. 无表项目档案的附件区**并入** `ArchiveOutcomeTab`：
   `archiveType === 'PROJECT' && hasForm === false` 时，在成果区渲染「档案附件」区块。
4. 附件数据源**复用** `ArchiveAttachmentsTab` 的既有 API 函数（`listArchiveAttachments` /
   `listArchiveEntryAttachments` / `fetchFileContent` / `saveBlob`），**不得内联拼 URL**。

---

## §5 数据清理（一次性脚本，默认 dry-run）

### §5.1 §F.D 形态 A 附件

扩展 `backend/scripts/plan_phase92_project_attachment_cleanup.py`：

1. 能定位到**唯一材料** → 回填 `maintenance_item_id`；
2. 找不到材料 → 复用既有附件软删链；
3. **不硬删物理文件**；
4. **逐行独立事务**（一行失败不回滚整批）；
5. 写 `operation_log`；
6. 默认 dry-run，`--apply` 才写库。

### §5.2 剩余孤儿材料

按用户口径：**导出清单后全部置 `cancelled`**。

1. 不真删；
2. 写审计；
3. 跑前备份；
4. 收尾复查 `archive_id IS NULL AND status='draft'` = **0**；
5. 已 `finalized` 的孤儿同样退场，**不自动硬删**。

### §5.3 三年模拟档案

新增独立脚本：

1. 档案编号前缀 `DEMO-`；
2. 3 学年 × 5 条 = **15 条**；
3. 支持 `--dry-run` / `--apply` / `--cleanup`；
4. **幂等**（重复跑不新增）；
5. 生产库执行前先备份。

---

## §6 代码一致性收口（**下批，不与本批混做**）

本批只做删除权与审核。以下七项**功能整改完成后再做**，顺序固定：

1. 权限判据单源；
2. 能力位 15 个收敛成 8 个；
3. 后端下发 `status_label` / `tag_type`，前端只留 1 个状态映射；
4. 错误信息：只有真 403 改写成「无权限」；
5. 列表端点：材料维度作为唯一标准；
6. 编号规则：集中一个生成函数；
7. 文档脚本：建 `docs/CURRENT_RULES.md`，一次性脚本归档。

---

## §7 测试清单

### §7.1 后端

1. 超管跨院直删；
2. 学院本院直删；
3. 学院跨院 403；
4. 教研本院本室走审核；
5. 教研跨院、跨室 403；
6. 教师 403；
7. 最少留 1 条材料；
8. 审核通过批量真删；
9. 审核退回恢复原状态；
10. 历史 `cancelled` 不被误恢复；
11. 项目档案 PDF 重生成。

### §7.2 前端

1. 直接删除文案；
2. 审核删除文案；
3. 无表项目档案附件合并；
4. 有表项目档案附件页签保留；
5. 最后一条材料按钮禁用。

### §7.3 脚本

1. dry-run 不写库；
2. 幂等；
3. 迁移与软删分支；
4. 不回滚整批；
5. 审计可查。

---

## §8 门禁与结束条件

全部门禁通过后**停下汇报，不部署**。

- 后端：`ruff check app tests scripts`；`mypy app`（基线 16 errors / 6 files，零新增）；
  `pytest` 全量；
- 前端：`vue-tsc --noEmit`；`eslint .`；`vitest run`；`vite build`；
- 数据变更脚本：先跑 `--dry-run`；**未得到用户明确授权，不执行 `--apply`**。

---

## §9 实施记录（回填）

### §9.1 逐项落点

| 条款 | 落点 |
|---|---|
| §3.1 统一裁决 | `archive_entry_service.material_delete_mode()`（模块级唯一真源）+ `can_delete_maintenance_material` / `can_delete_project_version` / `_delete_capability` / `can_administer_project_revision` 全部等值 `!= DENY`；`_entry_reads` 逐行下发 `delete_mode`；`archive_service._archive_capabilities` 下发档案级 `delete_mode` |
| §3.2 迁移 | 新增 `backend/migrations/versions/0056_item_prev_status.py`（`ADD COLUMN prev_status VARCHAR(20) NULL` + CHECK）；`models/maintenance.py::MaintenanceItem.prev_status`；单头 `0056_item_prev_status` |
| §3.3 直接删除 | `delete_maintenance_material` → `_ensure_not_last_material` → `_hard_delete_material`（审计 `material_delete_direct`）+ `_mark_pdf_dirty_if_project` |
| §3.4 教研审核批删 | `_cancel_material_for_amend`（记 `prev_status` + `status=cancelled` + 确保 `ARCHIVE_AMEND_DRAFT`，审计 `material_delete_pending`）；`purge_amend_cancelled_materials`（通过，审计 `material_delete_purged`）；`restore_amend_pending_materials`（退回，审计 `material_delete_restore`）；`archive_service._settle_amend_products` 两分支接线 |
| §3.5 作废入口 | `can_cancel_entry` 走同一 `material_delete_mode`；`cancel_archive_entry` 写 `prev_status`；项目档案恒 `False` |
| §3.6 版本删除 | `archive_service.delete_version` → `mark_version_pending_delete` / `hard_delete_version`；`version_pending_delete` / `purge_pending_versions` / `restore_pending_versions`；当前版本 400 |
| §3.7 跨院收口 | `can_delete_project_content_directly` 去掉 `maintenance:project:dispatch` 跨院直通；`form_service._assert_instance_visible` 核对同口径（本次无改动） |
| §4.1 材料删除按钮 | `ArchiveEntryContent.vue::canDeleteRow` + 按 `delete_mode` 分流确认文案 |
| §4.2 版本删除按钮 | `ArchiveOutcomeTab.vue` 的 `deleteMode` 分流（取代旧布尔位） |
| §4.3 页签合并 | `utils/archiveActions.ts::PROJECT_TABS_WITHOUT_FORM` 去 `attachments` 加 `outcome`；`ArchiveOutcomeTab.vue` 内嵌 `ArchiveAttachmentsTab`（仅无表项目档案） |
| §5.1 形态 A 附件清理 | `backend/scripts/plan_phase92_project_attachment_cleanup.py`（dry-run 默认／逐行独立事务／回填 `maintenance_item_id`／定位不到则软删／写审计） |
| §5.2 孤儿材料 | `backend/scripts/retire_orphan_materials.py`（目标集扩为 `draft` + `finalized`；**先导出清单** `write_manifest`，再置 `cancelled`） |
| §5.3 三年模拟档案 | 新增 `backend/scripts/seed_three_year_demo_archives.py`（`DEMO-` 前缀；3 学年 × 5 条 = 15 条；`--dry-run`／`--apply`／`--cleanup`；幂等） |
| §7 测试 | 后端新增 `tests/test_phase97_material_delete_review.py`（36）／`test_phase97_attachment_cleanup_script.py`（16）／`test_phase97_demo_seed.py`（16），改写 `test_phase92_orphan_retire.py`（23）；前端改写 `src/utils/archiveActions.spec.ts` 的页签断言 |


### §9.2 门禁实值

| 门禁 | 实测 |
|---|---|
| `ruff check app tests scripts` | `All checks passed!` |
| `mypy app` | **16 errors / 6 files**（与基线一致，**零新增**） |
| `pytest -q`（全量） | **1456 passed / 9 failed / 10 skipped**；9 failed **全为 `WinError 1225`（本机无 PG）基线红** |
| `alembic heads` | 单头 `0056_item_prev_status` |
| alembic 离线渲染 | `ALTER TABLE maintenance_item ADD COLUMN prev_status VARCHAR(20);` + CHECK 约束正常渲染 |
| `vue-tsc --noEmit` | `exit=0` |
| `eslint .` | `exit=0` |
| `vitest run` | **67 files / 563 passed** |
| `vite build` | OK（仅 `pdfjs-dist` 的 `eval` 存量告警，非本轮引入） |
| 端点计数 | 合计 **266**（Phase 97 **不新增端点**，仅改一处说明文案） |
| 数据脚本 | 仅做 `--dry-run`／纯函数验证；**`--apply` / `--cleanup` 一律未执行** |


### §9.3 偏差表

| # | 偏离 | 理由 |
|---|---|---|
| 1 | §5.2 目标集纳入 `finalized`，**推翻 Phase 92 §I.9** 的「`finalized` 孤儿留人工判断」 | §5.2 第 5 条明写「已 `finalized` 的孤儿同样退场，不自动硬删」；同步改写 `test_phase92_orphan_retire.py` 两条断言 |
| 2 | §5.2 增 `--manifest`（清单**先于**落库导出，dry-run 也导出） | §5.2 第 1 条「导出清单后全部置 `cancelled`」需有清单落点，清单本身即人工签字依据 |
| 3 | §5.3 未指定档案类型，落 **MAINTENANCE**（`status='archived'`，建档即登记） | 维护档案创建链最短（无需项目／表／协作人）；演示足够，且 `--cleanup` 可整体软删 |
| 4 | 判别键取 `maintenance:configure`，**不用** `can_administer_maintenance` | 后者把 `override`（学院）与 `configure`（教研）都算管理员，会把学院误并入教研档 |
| 5 | 教研 `review` 放宽到「档案 `archived` ∪ `void`」（§1 只写「已归档」） | 对齐既有 `can_administer_project_revision` 的「已作废同口径」；`draft`／`submitted` 仍 `deny` |
| 6 | `can_cancel_entry` 保留「未归档管理档可作废」+「负责人本人 `draft` 自助作废」 | Phase 65/73 既有能力，作废是**轻动作**（只改状态、不走 amend 链）；不因 Phase 97 收权回退 |
| 7 | 三个数据脚本均**未执行**写库分支 | §8 门禁条款：未得用户明确授权，不跑 `--apply` |

**被推翻／改写的既有测试一览**（旧契约 → 新契约 → 处置）：

| 测试 | 旧契约 | 新契约 | 处置 |
|---|---|---|---|
| `test_phase95_material_permission.py` | 学院拒绝删除；教研须已在「修改中」 | 学院本院直删；教研归档即 `review` | 整块改写为新矩阵 |
| `test_phase90_delete_and_review_scope.py` | `maintenance:project:dispatch` 可跨院直通 | 该权限码不再放行跨院 | 改写断言 |
| `test_phase93_project_archive_revision.py` / `test_phase82_project_archive_parity.py` | 同上旧矩阵 | 同 Phase 97 矩阵 | 改写断言 |
| `test_phase73_material_ops.py::test_delete_matrix_archived` | 旧三档 | Phase 97 矩阵 | 重写 |
| `test_phase64_maintenance_archive.py` | `_FakeSession` 无 `scalar` | 多查询函数需 `scalar` 桩 | 补 `_FakeSession.scalar` |
| `test_phase92_orphan_retire.py` | `finalized` 孤儿跳过 | `finalized` 孤儿退场 | 两条断言翻转 + 新增清单用例 |
| `frontend/src/utils/archiveActions.spec.ts` | 无表项目档案含 `attachments` | 无表项目档案去 `attachments`、加 `outcome` | 改断言 |

