# Phase 81：归档态「编辑类写入」端点收口（Phase 78 §8.4 遗留）

> 落档日期：2026-10-07 ｜ 来源：Phase 78 §8.4 遗留项 + 代码核查
> 状态：**已实施** ｜ **无数据库迁移、无权限码变更**
> 本方案**不新增业务流程**，只把 Phase 78 已经建立的「归档后改动走审核」口径，从**前端能力位**补齐到**服务层写入口**。

## 0. 一句话

Phase 78 §2.3 让归档 + 管理员可编辑（首次保存进「修改中」），并在 §8.2-4 把**前端能力位**
（`can_restore` / `can_manage_attachments`）按归档态关掉；但**端点本身只校验权限、不看 `archive.status`** ——
直调 API 仍可在归档档案上**回退内容 / 加减附件 / 改名**，且**不经审核**。
本方案在服务层给这 4 个写入点补一枚同款「归档写闸」，并新增 `can_rename` 能力位让「改名」前后端一致。

## 1. 为什么要收（不是「顺手改改」）

Phase 78 的落点是**表单驱动**的：归档后管理员点「修改」→ 进填报页 → 保存（进「修改中」）→ 提交修改 → 学院审核 → 通过才生效。
这条链上的**内容保存**是**入口**（必须开放，否则进不了「修改中」）。

问题在于：**同一条材料上还有第二条写作路** —— 不走填报页、不落审核的旁路写端点。
归档后它们仍然放行，等于给「归档产物不可变」开了后门：

- 破坏**归档一致性**（回退会写新 `restore` revision + 附件清单回滚；改名会与已烙入 PDF 的材料名失配）；
- 绕过**审核**（学院/教研审核的是 `submit` 版本 + PDF，旁路写产生的 revision 不在其列）。

> **关键事实（本轮核查）**：归档 PDF 在**提交那一刻**就带上了 `title`（提交时的材料名快照，
> 见 `archive_entry_service` 的 `pdf_name_hint=final_title`）。所以**归档后改名**会让
> 「材料名 ↔ 归档 PDF」长期失配 —— 这不是审美问题，是**数据一致性问题**。

## 2. 判定规则

### 2.1 归档态写入「两分法」

| 类别 | 操作 | 归档态口径 | 依据 |
|---|---|---|---|
| **编辑类** | 内容**保存**（`save`） | **开放**（负责人 / 管理员），首次保存即进「修改中」 | Phase 78 §2.3 / §2.4 |
| **编辑类** | **回退**（`restore`） | **仅超管 / 「修改中」申请人** | 本方案 |
| **编辑类** | **上传附件**（`entry attachment upload`） | **仅超管 / 「修改中」申请人** | 本方案 |
| **编辑类** | **软删附件**（`attachment delete`） | **仅超管 / 「修改中」申请人** | 本方案 |
| **编辑类** | **改名**（`update info`） | **仅超管 / 「修改中」申请人** | 本方案 |
| **编辑类** | **材料级提交**（`submit`） | **仅超管**（其余 403，必须走 `amend-submit`） | Phase 78 §8.2-2 |
| **删除类** | 删材料（`delete material`） | 教研 / 学院 / 超管（**不看归档态以外的额外闸**） | Phase 73 §5.4（**不动**） |
| **删除类** | 删历史版本（`delete revision`） | 同上（由 `can_delete` 统管） | Phase 73 §5.4 / Phase 75 §2.5（**不动**） |

> **为什么「删历史版本」不一起收**：它由 `can_delete_maintenance_material` 把关（前端 `can_delete`），
> 该函数**不经过** `can_edit_maintenance_material`，**未被 Phase 78 §2.3 波及** → 属 Phase 73 §5.4 的
> 既定「删除类」口径，与**同样更破坏性的「删材料」**同类。只收它、不收删材料会自相矛盾；
> 要一起收必须改 §5.4（**超出本方案范围，见 §8 遗留**）。Phase 78 §8.4 把它的性质写成
> 「只校验 `can_write_entry`」是**笔误**，本方案一并修正。

### 2.2 闸门判定（唯一真源）

```
归档态编辑类写入被拒  ⇔  archive.status == ARCHIVED
                        ∧  ¬principal.is_super
                        ∧  ¬(review_kind == ARCHIVE_AMEND_DRAFT ∧ review_submitter_id == principal.user_id)
```

- 与前端 `archived_side_write_blocked`（`_entry_reads` 内）**同一判据** —— 抽成共享函数，两处同源；
- 超管沿用 Phase 52「自由修改、免审」口径，不回归；
- 「修改中」申请人＝已经在审核链里，其写入会在 `amend-submit` → 学院审核 → 通过后被
  `finalize_pending_entries_for_amend` 收编为新的 `submit` 版本 + PDF（Phase 78 §2.4）。

### 2.3 403 文案按编辑权分流

闸门同时命中「负责人本人」与「尚未进修改中的管理员」，两者**提示必须不同**（Phase 78 §8.2-1 的教训）：

| 命中者 | 文案 |
|---|---|
| 本组织范围内的管理员（有 `maintenance:configure\|override`） | 「档案已归档，**{动作}需提交学院审核**：请先在材料列表点「修改」进入修改流程」 |
| 负责人本人 / 无关人 | 「档案已归档，**本人不可直接{动作}**；如需变更请联系教研/学院管理员」 |

## 3. 逐点处置（5 处）

| # | 函数 | 类别 | 处置 | 前端能力位（已有） |
|---|---|---|---|---|
| 1 | `restore_entry_revision` | 编辑类 | **加闸** | `can_restore`（Phase 78 已关） |
| 2 | `upload_entry_attachment` | 编辑类 | **加闸** | `can_manage_attachments`（Phase 78 已关） |
| 3 | `delete_archive_attachment` | 编辑类 | **加闸** | `can_manage_attachments`（Phase 78 已关） |
| 4 | `update_maintenance_material_info` | 编辑类 | **加闸** | **`can_rename`（本方案新增）** |
| 5 | `delete_entry_revision` | 删除类 | **不加闸**（§2.1 说明） | `can_delete`（Phase 73 §5.4） |

> 1–3 加闸后**前端能力位不变**（Phase 78 已把它们在归档态关掉）→ **零漂移**。
> 4 是个例外：改名此前挂在 `can_edit` 上，而 Phase 78 把 `can_edit` **放宽**到归档管理员，
> 改名被**顺带放开** → 必须补一枚独立能力位，否则会出现「名字能点但 403」。

## 4. 能力位对齐：新增 `can_rename`

- 后端 `_entry_reads` 下发 `can_rename = can_edit && !archived_side_write_blocked`；
- 前端 `ArchiveEntry` 增字段；`ArchiveEntryContent.vue` 的**材料名点击改名**（hover 编辑图标）
  由 `row.can_edit` 改为 `row.can_rename`（**操作列的「修改」（进填报页）仍读 `can_edit`**）；
- 语义：**归档后改名必须在「修改中」里做** —— 这样新名字会在审核通过、生成新 `submit` PDF 时被烙入，
  「材料名 ↔ 归档 PDF」恢复一致。

## 5. 不做 / 边界

1. **填报页内的附件上传**（`form_attachment_service.upload`）**不加闸** —— 它属于 Phase 78 §2.4 的
   **合法修改流程**（管理员在填报页改内容 + 加附件），加了会直接打断该流程。它走
   `_ensure_archive_instance_editable`（`can_edit_maintenance_material`），归档管理员合法。
2. **`submit_archive_entry` 的归档闸**已在 Phase 78 §8.2-2 落地，本方案不重复。
3. **删除类（§2.1）**不动，见 §8 遗留。

## 6. 测试

`backend/tests/test_phase81_archived_write_guard.py`：

- 4 个写入点 × {归档+管理员、归档+负责人、归档+超管、归档+「修改中」申请人、**未归档负责人**、**跨学院管理员**}
  → 该 403 的 403、该放行的放行；
- `can_rename` 装配：归档 + 管理员 → `False`；归档 + 「修改中」申请人 → `True`；未归档负责人 → `True`；
- 文案分流：管理员提示含「提交审核」/「修改」，负责人提示含「本人不可直接」；
- 回归：**未归档**下 4 处行为完全不变（防止把闸门写宽）。

前端 `src/phase81RenameCapability.spec.ts`：

- 源码审查：`ArchiveEntryContent.vue` 的材料名点击 / 图标读 `row.can_rename`，操作列「修改」仍读 `row.can_edit`；
- 行为：`can_rename=false` 的行点材料名不弹改名框；`can_rename=true` 正常弹。

## 7. 门禁

- 后端：`ruff` / `mypy`（保持既有基线、改动文件零新增）/ `pytest`（仅剩既有 `ConnectionRefusedError` 基线）；
- 前端：`vue-tsc` / `eslint` / `vitest` / `vite build`。

## 8. 实施记录

### 8.1 落地清单

**后端**（全部在 `app/services/archive_entry_service.py`，单文件）：

| 项 | 内容 |
|---|---|
| 新增共享判据 | `archive_is_archived()` / `being_amended_by()` / `archived_edit_write_blocked()` / `ensure_archived_edit_write_allowed()`（含 403 文案分流），加常量 `_REVIEW_KIND_AMEND_DRAFT` |
| **消除重复判据** | `can_edit_maintenance_material()` 与 `_entry_reads()` 改调共享函数（旧内联 `being_amended_by_me` / `amend_draft_by_me` 清零）；`save_archive_entry()` 的「归档判定 + 置修改中」也改用共享常量 |
| **4 个入口加闸** | `restore_entry_revision`（回退版本）/ `update_maintenance_material_info`（修改材料名）/ `upload_entry_attachment`（上传附件）/ `delete_archive_attachment`（删除附件） |
| 新能力位 | `_entry_reads()` 增 `can_rename = can_edit ∧ ¬archived_edit_write_blocked` |

**前端**：

| 项 | 内容 |
|---|---|
| 类型 | `api/archiveEntries.ts` 的 `ArchiveEntry` 增 `can_rename: boolean` |
| 入口 | `components/ArchiveEntryContent.vue`：材料名点击 / hover `Edit` 图标 / `.is-editable` 三处由 `row.can_edit` 改 **`row.can_rename`**（**操作列「修改」仍读 `row.can_edit`**） |

### 8.2 实施中定下的 5 处判断（方案未覆盖）

1. **闸门放在「状态错误」之后**：`restore` / `upload` / `delete attachment` 的闸门原计划紧跟
   `can_write_entry`，实测撞掉 3 条 Phase 68 用例（`cancelled` 期望 400）。改为
   **先报「已作废 / 已删除」400，再报归档 403** —— 材料作废是更根本的状态错误，文案更准确。改名同理。
2. **删掉 `update_maintenance_material_info` 里的 `maintenance_archived` 分支**：加闸后该分支
   **不可达**（超管 / 申请人命中 `editable=True`；其余已被闸门拦下）→ 删除，避免读者误以为还有第二条路。
3. **`delete_entry_revision` 不收**：它由 `can_delete_maintenance_material` 把关（前端 `can_delete`），
   **不经过** `can_edit_maintenance_material`，**未被 Phase 78 §2.3 波及** → 属 Phase 73 §5.4
   「删除类」，与**同样更破坏性的「删材料」**同类；只收它、不收删材料会自相矛盾。
   （Phase 78 §8.4 把它写成「只校验 `can_write_entry`」是**笔误**，已在该文档更正。）
4. **填报页内附件上传不加闸**：`form_attachment_service.upload` 属于 Phase 78 §2.4 的**合法修改流程**
   （管理员在填报页改内容 + 加附件），加闸会直接打断该流程；它走
   `_ensure_archive_instance_editable`（`can_edit_maintenance_material`），归档管理员合法。
5. **改名闸门位置特殊**：必须在 `editable` 兜底**之前** —— 它要同时承接两类命中
   （负责人 `reason == maintenance_archived`；管理员 `editable=True` 但未进「修改中」）。

### 8.3 门禁

- **后端**：`ruff` OK ｜ `mypy` **16 条既有基线、`archive_entry_service.py` 零新增** ｜
  `pytest` **1069 passed / 10 skipped / 9 failed** —— 9 条 FAILED **全部**是本机无 PostgreSQL 的
  `ConnectionRefusedError`（既有基线）。新增 `tests/test_phase81_archived_write_guard.py` **29 例**。
- **前端**：`vue-tsc` 0 ｜ `eslint` 0 ｜ `vitest` **54 文件 / 378 例** ｜ `vite build` ✓（4503 modules）。
- 同步改写 **6 条旧口径用例**（同为「`archive.status=archived` 是 Phase 64/68 时代**登记态**」的过期 fixture）：
  `tests/test_phase68_maintenance_unlock.py` 2 条、`tests/test_phase64_maintenance_archive.py` 2 条
  （均改用**未归档**档案，保留其原本要验的机制）、`frontend/.../ArchiveEntryContent.spec.ts`
  2 条改名用例 + fixture 补 `can_rename`。

### 8.4 已知遗留（未收，需另行拍板）

1. **删除类未收**：归档档案上，教研 / 学院 / 超管仍可**直接删材料 / 删历史版本**（Phase 73 §5.4）。
   若认为「归档后连删除也要走审核」，须改 §5.4 —— 属**产品口径**变更，不是本方案的技术债。
2. **填报页内的附件上传不设闸**（§8.2-4）：极端情况下管理员可在填报页传附件后**不提交**，
   附件已在库。与「保存后不提交」同性质，登记为已知行为。
