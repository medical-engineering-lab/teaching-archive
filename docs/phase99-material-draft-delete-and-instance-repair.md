# Phase 99 · 材料草稿删除口径 · 在线表格实例补建 · 项目档案提交与审核链

> 状态：**已实施 · 门禁全绿 · 未部署**（2026-10-09）
>
> 本阶段**没有**新增数据库迁移（无 `alembic` 版本变更），因此不需要 `init_db.py` 同步种子。

---

## 0. 最终权限口径（本节是唯一的判定真源，代码与测试都不得超出它）

### 0.1 材料删除（`maintenance_item`）

**判据 = 档案状态 + 材料归属（`item.user_id`）**。

> ⚠️ **材料自身的 `status` 不再是教师编辑 / 删除的门槛** —— `draft` / `finalized` / `archived`
> 都不参与删除裁决；只看档案状态与归属。判据真源 = `archive_entry_service.material_delete_mode()`。

档案状态为 `draft` / `rejected`：

| 操作人 | 自己材料 | 协作人材料 |
|---|---|---|
| 教师本人（`item.user_id == principal.user_id`） | **可编辑、可删除**（`draft_direct`） | 不可编辑、不可删除（`deny`） |
| 项目负责人（`archive.responsible_user_id == principal.user_id`） | 可编辑、可删除 | **可预览、可下载**；不可编辑、不可删除（`deny`） |
| 协作人 | 可编辑、可删除（`draft_direct`） | 不可编辑、不可删除（`deny`） |
| 教研管理员（`maintenance:configure` + 本组织范围） | 可编辑、可删除（`draft_direct`） | 可编辑、可删除（`draft_direct`） |
| 学院管理员（`data_scope=COLLEGE` + 本院） | 可编辑、可删除（`direct`） | 可编辑、可删除（`direct`） |
| 超管 | 全部（`direct`，可跨院） | 全部（`direct`，可跨院） |

档案状态为 `archived`：

| 操作人 | 材料 |
|---|---|
| 教师 / 负责人 / 协作人 | **不能**直接编辑、删除（`deny`） |
| 教研管理员（本院本室） | 本组织范围走 **`review`**（登记进 amend 草稿，随整档送审，通过才真删） |
| 学院管理员（本院） | 本院 **`direct`**（真删） |
| 超管 | **`direct`**（真删，可跨院） |

其余档案状态（`submitted` / `void` 等）：超管 / 学院（本院）`direct`；教研 / 教师 `deny`
（`void` 自 Phase 98 §7 起**移出** `review` 集合）。

### 0.2 文件版本删除（`archive_version`）—— **独立口径，与材料删除分离**

> ⚠️ 判据真源 = `archive_entry_service.version_delete_mode()`（Phase 99 §5 新拆）。
> **不得**复用 `material_delete_mode()`：后者在草稿档案下会给 `draft_direct`（材料专属）。

| 操作人 | 草稿 / 已退回 / 已提交 / 已作废 | 已归档 |
|---|---|---|
| 超管 | `direct` | `direct` |
| 学院（`data_scope=COLLEGE` 且同院） | `direct` | `direct` |
| 学院（异院） | `deny` | `deny` |
| 教研（`maintenance:configure` 且同院同室） | **`deny`** | **`review`** |
| 教师 / 负责人 / 其余 | `deny` | `deny` |

**当前版本不可删**（400：「当前版本不能删除，请先上传新版本」）。`owner_user_id` 仅为签名兼容，
不参与判定。前端「归档文件」页签只读档案级 `delete_mode`（三档：`direct` / `review` / `deny`）。

### 0.3 档案级审核链（`ArchiveDetail.reviewer_count` / `requires_review`）

作用：前端「提交审核 / 提交并归档」文案的**唯一**依据。

- 提交人回落链（`archive_service.archive_submitter_id()`）：
  `review_submitter_id` → `responsible_user_id` → `uploader_id`；
- `reviewer_count` = 按该提交人解析出的审核人数量；`requires_review ⇔ reviewer_count > 0`；
- 装配点：`archive_service.get_archive()` 里的
  `capabilities.update(await archive_review_state(session, archive))`；
- ⚠️ **仅展示**。最终裁决仍在 `submit_archive()` / `owner_submit_project()`（见 §4）。

### 0.4 本阶段**未改**的口径

- **表格内容（实例）的写权**：项目档案走 `form_service.project_instance_edit_gate()`
  （OWNER 全可 / CONTRIBUTOR 限 `assigned_scope`）；维护档案走 `can_write_entry()`。
- 材料读权：`can_read_entry()` ∪ `is_archive_member()`（项目成员并集，Phase 88）。
- 材料行走停用 / 回退 / 附件管理：`can_edit_maintenance_material()` 等既有能力位。

---

## 1. 材料实例缺失修复（问题 1：表格已绑定但 `form_instance_id` 缺失）

### 1.1 症状与根因链

```
item.form_id 有值、item.form_instance_id 为空
  → 协作人点「填写」拿不到实例，只能看到「该材料尚未生成表格实例，请刷新后重试」
  → 刷新也补不上（后端不会自己补）
  → 协作人无法 ready
  → 负责人被「协作人未完成」拦住（§4 的 ①/②）
  → 项目档案永远提交不进审核
```

### 1.2 前端（`frontend/src/components/ArchiveEntryContent.vue::onEditContentRow()`）

写死四档：

1. 有 `form_instance_id` → 直接 `emit('edit-content')`；
2. 没有实例、但 `form_id` 有值 → 调 `ensureArchiveForItem(row.entry_id)`，用返回的
   `form_instance_id` 回写 `row` 后 `emit('edit-content')`；
3. 连 `form_id` 都没有 → 提示「该材料未绑定表格，无法编辑内容」；
4. 后端调用失败 → **透传**后端错误（`notifyError(err.message)`），
   不再无条件提示「尚未绑定在线表格」。

文案（写死）：`该材料尚未生成表格实例，请刷新后重试`。

### 1.3 后端补建链（**唯一真源**，不另写开实例逻辑）

`POST /maintenance/items/{item_id}/ensure-archive`
→ `maintenance_chain_service.ensure_archive_for_item()`
→ `_ensure_item_archive_and_instance()`：

- 建档幂等靠 `series_key`（college/department/owner/category/form/year）去重；
- 实例：先用材料自己那份（`item.form_instance_id`），没有则按「同档案 + 同表 + 同人」复用，
  再没有才新开空白实例（`form_service.open_manual_instance`）。

---

## 2. 草稿材料删除（问题 2：草稿档案下教师不能删自己的材料）

### 2.1 新增第 4 档 `draft_direct`

`archive_entry_service.py`：

```python
MATERIAL_DELETE_DIRECT = "direct"          # 真删（超管 / 学院本院）
MATERIAL_DELETE_DRAFT_DIRECT = "draft_direct"  # 真删（草稿态归属人 / 本组织教研）
MATERIAL_DELETE_REVIEW = "review"          # 登记待删，走档案级审核
MATERIAL_DELETE_DENY = "deny"              # 无删除权
```

`material_delete_mode(principal, archive, item)` 判定顺序（**写死**）：

```
supports_material_chain 否 → deny
超管                        → direct
教研（maintenance:configure）
  ├ 无组织归属 / 跨组织     → deny
  ├ 档案已归档              → review
  ├ 档案 draft / rejected   → draft_direct
  └ 其它状态                → deny
学院（data_scope=COLLEGE）
  ├ 本院                    → direct
  └ 异院                    → deny
材料归属人本人（item.user_id == principal.user_id）
  ├ 档案 draft / rejected   → draft_direct
  └ 其它                    → deny
其余                        → deny
```

> 判别键是 `maintenance:configure`（学院**不持有**它、教研持有）——**不能**用
> `can_administer_maintenance`（它把 `override` 与 `configure` 都算管理员，会把学院算进教研档）。

### 2.2 删除执行

- `draft_direct` / `direct` → `_hard_delete_material()`（物理删 + 审计 `material_delete_draft_direct` /
  `material_delete_direct`）；项目档案后置 `_mark_pdf_dirty_if_project()`；
- `review` → `_cancel_material_for_amend()`（记 `prev_status` + `status=cancelled` + 确保
  `ARCHIVE_AMEND_DRAFT`，审计 `material_delete_pending`）；
- 两条路径都先过 `_ensure_not_last_material()`（至少留 1 条未作废材料）。

### 2.3 前端

材料行的 `delete_mode` 联合类型 = `'direct' | 'draft_direct' | 'review' | 'deny'`
（`api/archiveEntries.ts`、`ArchiveEntryContent.vue`、`ArchiveOutcomeTab.vue` 的行内分支、
`FormFillView.vue`）。`draft_direct` 与 `direct` 同文案（「删除后**不可恢复**」）。

---

## 3. 负责人只可预览 / 下载协作人的材料（问题 2 的口径收窄）

### 3.1 删除侧（**已保证**）

判据只看 `item.user_id`，**不读** `archive.responsible_user_id`：

- `material_delete_mode()` 里归属人分支写死
  `int(getattr(item, "user_id", 0) or 0) == int(principal.user_id)`；
- 守卫测试：`material_delete_mode()` 源码中**不得**出现 `responsible_user_id`；
- 效果：负责人看协作人的材料 → `deny`；协作人自己 → `draft_direct`。两者身份严格分开。

### 3.2 读侧（**不受本次修改影响**）

负责人预览 / 下载协作人的材料继续走既有读权限：`can_read_entry()` ∪
`is_archive_member()`（项目成员并集）。本阶段未改任何读闸。

---

## 4. 项目档案提交与审核链（问题 3）

### 4.1 真实根因

**不是**审核人解析坏了。项目档案 `271` 的失败链是：

```
item 273 / 274 缺 form_instance_id
  → 协作人 user 3 无法填写
  → 协作人不能 ready
  → 负责人 user 6 被 ①/② 拦住（协作人未完成 → 400）
  → 根本没走到 submit_archive 的审核人解析（③/④）
```

### 4.2 四道闸门的处置（**写死**）

| # | 闸门 | 位置 | 处置 |
|---|---|---|---|
| ① | 协作人未 ready → 400 | `archive_service.submit_archive()` | **保留**（最底层提交通道，只拦 `/maintenance/projects/{id}/submit` 会被绕过） |
| ② | 协作人未 ready → 400 | `maintenance_chain_service.owner_submit_project()` | **保留** |
| ③ | 无审核人 → 400（非超管） | `archive_service.submit_archive()` | **保留**（Phase 91 §2.1/§2.8b 收口：不免审直通、不自动转超管） |
| ④ | 无审核人 → 400 | `maintenance_chain_service.owner_submit_project()` | **保留** |

### 4.3 新增：档案级审核链读模型

后端：

- `archive_service.archive_submitter_id(archive)` —— 回落链
  `review_submitter_id` → `responsible_user_id` → `uploader_id`；
  （`_archive_reviewers()` 已改为走同一条链，杜绝「详情说有审核人、提交说没有」两套口径）
- `archive_service._resolve_reviewers_for_submitter(session, archive, submitter_id)` ——
  `_archive_reviewers()` 与读模型**共用**；
- `archive_service.archive_review_state(session, archive)` →
  `{"reviewer_count": int, "requires_review": bool}`；
- `ArchiveDetail.reviewer_count: int = 0` / `requires_review: bool = False`（schema 默认值）。

前端：

- `api/archives.ts` 的 `ArchiveDetail` 增 `reviewer_count?: number` / `requires_review?: boolean`；
- `ArchiveDetailDrawer.vue` **不再**吃父级 prop `archiveHasReviewer`（已删除该 prop），
  改读 `detail.requires_review`：
  - 有审核人 → 标题「提交审核」、正文「提交后档案进入审核流程，审核通过才会归档」；
  - 无审核人 → 标题「提交并归档」；
- `ArchivesView.vue` 不再向抽屉传 `archive-has-reviewer`；列表级 `archiveHasReviewer`
  **只**服务「上传流程（`submitUpload`）」与「列表行删除提示」这两处**我自己的动作**。

### 4.4 修复顺序（对生产档案 271）

1. 保留 ①/②（协作人未 ready 禁止提交）；
2. 保留 ③/④（非超管无审核人禁止提交）；
3. 修 `item 273 / 274` 的实例（§6 backfill）；
4. 协作人填写并 ready；
5. 负责人提交；
6. 验证 `archive.status = submitted` 且审核人为 `user 7`（学院管理员）。

审核链现状（有效，无需修）：`user 6 / 教研管理员` → 审核人 `user 7 / 学院管理员`；
`user 3 / 教师` → 审核人 `user 6 / 教研管理员`；`user 7 / 学院管理员` → 学院终审。

---

## 5. 文件版本删除独立口径（回退「继承 `draft_direct`」）

### 5.1 问题

Phase 99 §2 给**材料删除**加了 `draft_direct`（草稿档案下归属人 / 本组织教研可直删）。
当时 `can_delete_project_version()` 的实现是「等值 `material_delete_mode(..., None) != deny`」，
于是 `draft_direct` **外溢**到了文件版本删除 —— 草稿项目档案下教研 / 学院也能删版本了。
这不是本意。

### 5.2 修法：拆成两个函数

新增 `archive_entry_service.version_delete_mode(principal, archive) -> str`
（矩阵见 §0.2，**没有** `draft_direct` 档），并令：

- `can_delete_project_version()` 等值 `version_delete_mode(...) != deny`；
- `archive_service.delete_version()` 的服务层闸门改读 `version_delete_mode()`；
- `archive_service._archive_capabilities()` 的档案级 `detail_delete_mode` 改读
  `version_delete_mode()`（**前端「归档文件」页签的删除按钮只读它**）。

源码守卫（回归测试盯着）：`can_delete_project_version` 体内**不得**出现
`material_delete_mode`；`version_delete_mode` 体内**不得**出现 `MATERIAL_DELETE_DRAFT_DIRECT`；
`archive_service` 里**不得**再出现 `material_delete_mode(principal, archive, None)`。

### 5.3 连带回退的测试

| 文件 | 回退内容 |
|---|---|
| `tests/test_phase90_delete_and_review_scope.py::test_delete_version_draft_matrix` | 草稿态教研删版本 `✗`（恢复独立矩阵），并断言 `version_delete_mode == deny` |
| `tests/test_phase90_...::test_delete_version_archived_matrix` | 三态断言改用 `version_delete_mode` |
| `tests/test_phase82_project_archive_parity.py::..._dept_admin_on_draft_denied` | 由 `..._on_draft_direct` 改回：草稿态教研删版本 `✗` |
| `tests/test_phase82_...::..._archived_review_draft_denied` | 已归档 `review` / 草稿 `deny` |
| `frontend/src/phase98MaterialIntegrity.spec.ts` | 档案级 `computed<'direct' \| 'review' \| 'deny'>`（去掉 `draft_direct`） |

**材料删除测试保留 `draft_direct`**（`test_phase73_material_ops.py` /
`test_phase95_material_permission.py` / `test_phase97_material_delete_review.py` 未回退）。

---

## 6. 数据 backfill（§12.1 式：dry-run 默认 · 单条 apply · 禁全表 UPDATE）

### 6.1 脚本

`backend/scripts/repair_missing_form_instances.py`

- 目标集 = `maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL`；
- 分类（`classify()` 纯函数）：
  - `repair` —— 有表无实例（**唯一可写入的档**）；
  - `ok` —— 已有实例；
  - `skip_cancelled` —— 材料已作废（不补）；
  - `no_form` —— 仅附件材料（本来没有在线表）；
- `--apply-item <item_id>` 单条修复：借**材料归属人**身份跑线上同一条链
  `maintenance_chain_service.ensure_archive_for_item()`（幂等）+ 写审计
  （`operation_type = repair_missing_form_instance`）；
- 纪律：**没有** `--apply` / `--apply-all` / `--cleanup`，**没有**全表 UPDATE，**没有** DELETE。

### 6.2 生产样本

| item | 归属人 | 现象 | 动作 |
|---|---|---|---|
| 273 | user 3（协作人） | `form_id` 有值、`form_instance_id` 为空 | `repair`（单条 apply） |
| 274 | user 3（协作人） | 同上 | `repair`（单条 apply） |

### 6.3 执行流程（**未执行**）

```
1) dry-run（默认，只打印 + 导出清单）
     python scripts/repair_missing_form_instances.py
2) pg_dump 备份（脚本不代跑）
3) 逐条 --apply-item 273 / 274
4) 复查：SELECT id, form_id, form_instance_id, archive_id FROM maintenance_item WHERE id IN (273,274)
5) 协作人填写并 ready → 负责人提交 → 验证 archive.status = submitted 且审核人 = user 7
```

> ⚠️ 本机**无 PostgreSQL**，脚本只跑到纯函数 / 桩会话层（21 条测试覆盖），
> **未对真实库执行过任何 `--apply`**。授权后才按上面 5 步走。

---

## 7. 测试

### 7.1 后端（新增 51 条）

| 文件 | 条数 | 覆盖 |
|---|---|---|
| `tests/test_phase99_delete_scope_and_review_state.py` | 30 | §5 版本删除矩阵 / 分离回归 / 源码守卫 / §4 回落链 + 读模型 + 装配回归 + 最终裁决 / §3 归属守卫 |
| `tests/test_phase99_instance_repair_script.py` | 21 | §1/§6 脚本：classify 矩阵、dry-run 不写库、单条 apply + 审计、幂等、非目标拒写、纪律（无全表 UPDATE） |

### 7.2 后端（改写）

`test_phase82_project_archive_parity.py`（2 条）、`test_phase90_delete_and_review_scope.py`（1 条 +
2 处三态断言）按 §5.3 回退；`test_phase73_material_ops.py` / `test_phase95_material_permission.py` /
`test_phase97_material_delete_review.py` 的**材料** `draft_direct` 断言保留不动。

### 7.3 前端

| 文件 | 内容 |
|---|---|
| `src/phase99ArchiveReviewPrompt.spec.ts`（新增，7 条） | 源码审查契约：档案级 `reviewer_count` / `requires_review` 声明；抽屉只读 `detail.requires_review`（代码里无 `props.archiveHasReviewer`）；`ArchivesView` 不再传 `archive-has-reviewer`；档案级 `delete_mode` 收窄三档；材料行仍保留 `draft_direct` |
| `src/components/ArchiveDetailDrawer.spec.ts`（+2 条） | 项目档案 `PROJECT` 夹具补 `reviewer_count` / `requires_review`；新增「`requires_review=true` → 确认框标题『提交审核』」与「`requires_review=false` → 『提交并归档』」两条行为用例 |
| `src/phase98MaterialIntegrity.spec.ts` | 档案级联合类型断言回退为三档 |

---

## 8. 门禁（2026-10-09 实跑）

| 门禁 | 命令 / 工作目录 | 实值 |
|---|---|---|
| ruff | `ruff check app tests scripts`（`backend`） | `All checks passed!` |
| mypy | `mypy app`（`backend`） | **16 errors / 6 files**（131 源文件）—— 与基线一致，**零新增** |
| pytest | `pytest -q -p no:warnings`（`backend`） | `1581 passed · 9 failed · 10 skipped`（9 条全为 `ConnectionRefusedError` / `WinError 1225`：本机无 PG，属基线环境红） |
| vue-tsc | `node fe_gate.cjs tsc`（仓库根） | `exit 0` |
| eslint | `node fe_gate.cjs lint`（仓库根） | `exit 0` |
| vitest | `node fe_gate.cjs vitest`（仓库根） | `69 files · 586 passed` |
| vite build | 临时脚本 `build({root, build:{emptyOutDir:false}})` | `built OK`（脚本用后即删并复跑 lint） |

对比 Phase 98 基线：pytest `1530 → 1581`（+51）；vitest `575 → 586`（+1 个 spec 文件：
`phase99ArchiveReviewPrompt.spec.ts` 7 条 + 抽屉新增 2 条）。

---

## 9. 未做与边界（**必须知悉**）

1. **负责人「编辑」协作人材料** —— 矩阵（§0.1）写着「不可编辑」，但**当前实现**在材料层
   `can_edit` 走 `can_write_entry()` → 档案 `responsible_user_id` 命中即 `True`；
   表格内容写走 `form_service.project_instance_edit_gate()`（**OWNER 全可**）。
   即：**删除侧已按归属收窄，编辑侧尚未收窄**。本轮**未改**（用户明确「问题 1、2 不再返工」），
   如需对齐矩阵请单独立项。
2. **「无审核人 → 提交并归档」只是文案** —— 后端 Phase 91 §2.1 已收口：非超管 + 无审核人
   一律 400。抽屉在无审核人时显示「提交并归档 / 提交后将直接归档入库」，属于**展示与裁决的
   已知差异**（沿用改造前文案，仅把数据源从「我的审核人」换成「档案级审核人」）。
3. **`FormFillView.vue` / `TeacherArchiveTabs.vue` 仍用 `fetchMyReviewers`** —— 它们服务的是
   「**我**提交」的按钮文案，与档案归属无关，本轮未纳入。
4. **版本删除以外的内容删除未纳入** ——
   附件删除 `delete_archive_attachment()` 走**材料**闸门；`archive_revision`（档案版本记录）
   删除走 `can_administer_project_revision()`。两者本轮**未**统一到 `version_delete_mode()`。
5. **未部署**；§6.3 的 backfill **未执行**；无迁移、无种子改动。
6. **`ArchivesView` 列表行删除提示**仍读「我的审核人」（`archiveHasReviewer`）—— 删除是
   *当前登录人*的动作，语义上正确；与 §4 的档案级字段是两回事。

---

## 10. assignment 接棒删除的唯一约束冲突（热修）

> 触发任务：生产删除 archive 270 下的 item 271 报「数据已存在（唯一约束冲突），请刷新后重试」。
> 本节记录根因、修复顺序、行锁与测试覆盖；**未改生产数据、未部署**。

### 10.1 故障现象

- 删除 archive 270 下的 **item 271**（`assignment_id = 152`）；
- **item 277** 是同 archive、同 user、同 form 的**未挂接**后继材料；
- 删除时 `_transfer_assignment_to_successor()` 直接把 `item 277.assignment_id` 设为 152，
  而此刻 `item 271.assignment_id` **仍是** 152；
- 数据库唯一索引冲突 → 前端提示「**数据已存在（唯一约束冲突），请刷新后重试**」；
- 事务整体回滚，材料**未被删除**。

### 10.2 唯一约束名

`uq_maintenance_item_assignment`（`backend/app/models/maintenance.py`）：

```python
Index("uq_maintenance_item_assignment", "assignment_id", unique=True)
```

即 `maintenance_item.assignment_id` 上的唯一索引（PG 下多行 `NULL` 互不冲突），
语义是「**一个配置只产一条维护项**」。

### 10.3 错误顺序（修复前）

| 步骤 | 动作 | 此刻 `assignment_id` 的占用情况 |
|---|---|---|
| 1 | `successor.assignment_id = int(item.assignment_id)` | item 271 = 152、item 277 = 152 → **两行重复** |
| 2 | `session.get(MaintenanceAssignment, 152)` 同步 `year` / `term` / `deadline` | 同上 |
| 3 | `await session.flush()` | **撞 `uq_maintenance_item_assignment`** → 409 |

根因不是判据错，而是**先占用、后释放**：唯一键在同一个 flush 里出现两行同值。

### 10.4 正确顺序（修复后）

1. **捕获** —— `assignment_id = int(item.assignment_id)` 存局部变量（此后不再回读属性）；
2. **锁候选** —— `_find_assignment_successor()` 查询加 `WITH FOR UPDATE`；
3. **锁原材料行** —— `session.get(MaintenanceItem, int(item.id), with_for_update=True)`；
4. **锁配置行** —— `session.get(MaintenanceAssignment, assignment_id, with_for_update=True)`；
5. **先释放唯一键** —— `source.assignment_id = None` + `await session.flush()`；
6. **再占用** —— `successor.assignment_id = assignment_id` + 同步 `year` / `term` / `deadline`；
7. **二次 flush**；
8. 审计与日志一律用局部变量 `assignment_id`（不再读 `item.assignment_id`）。

找不到接棒材料时**文案不变**（400）：
「该材料是维护配置的唯一承载，找不到接棒材料，不能删除；请先让当事人新建一份同表材料」
—— 即「**不允许删除最后一条 assignment 承载材料**」。

### 10.5 行锁

| 加锁对象 | 方式 | 作用 |
|---|---|---|
| 接棒候选材料 | 查询 `.with_for_update()` | 两个并发删除不会抢到同一条候选；败者拿锁后重读 `assignment_id IS NULL` 不再命中 |
| 原材料行 | `session.get(..., with_for_update=True)` | 同一材料的并发删除串行 |
| 配置行 | `session.get(..., with_for_update=True)` | 同一 `assignment_id` 的接棒串行，杜绝「双双成功」 |

真并发验证需要真库；本机无 PostgreSQL，故以「行锁存在 + 源码顺序守卫 + 唯一索引语义桩」三层覆盖。

### 10.6 测试覆盖

新增 `backend/tests/test_phase99_assignment_transfer_hotfix.py`（12 条）：

- **复现**：`_legacy_transfer()`（旧顺序的可执行副本）→ 必抛 `uq_maintenance_item_assignment` 冲突；
- **修复**：flush 历史 = `[两行均空] → [接棒材料独占 152]`，全程不撞索引；
- 原 item `assignment_id` 最终为 `None`；successor 的 `assignment_id` / `year` / `term` / `deadline` 正确；
- 审计用捕获的局部变量（此时 `item.assignment_id` 已为 `None`）；
- 加锁顺序 `(MaintenanceItem, 271) → (MaintenanceAssignment, 152)`；
- 候选查询 SQL 含 `FOR UPDATE`，且六条判据仍在；
- 并发败者（候选已被占）→ 400、零写入；
- 找不到 successor → 400 且文案逐字一致；无 assignment → 不查候选 / 不加锁 / 不 flush；
- **源码顺序守卫**：`捕获 < 释放 < 释放后 flush < 占用 < 再 flush`，且旧写法不得回潮。

改写 `backend/tests/test_phase98_assignment_item_integrity.py`（3 处）：
桩 `get(entity, pk, **kwargs)` 记录 `with_for_update` 调用；`test_transfer_moves_assignment_and_syncs`
补「原材料释放 + 加锁顺序」断言；`test_find_successor_predicates` 补 `FOR UPDATE` 断言。

**已实证测试非空转**：把服务模块复制一份、还原旧顺序后用同一套桩运行，确实抛出
`duplicate key value violates unique constraint "uq_maintenance_item_assignment"`。

### 10.7 未改生产数据 / 未部署

- **未改生产数据**：故障事务已回滚，item 271 / 277 与 assignment 152 保持原状；本次只改代码与测试。
- **无迁移**：未新增任何 alembic 版本（单头仍 `0056`）。
- **未执行**任何 `--apply` / `--cleanup`。
- **未部署**。
