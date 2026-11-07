# Phase 102 · 维护档案删除审核 · 材料删除真进 `ARCHIVE_AMEND` · 归档后修改工作流

> ⚠️ **2026-10-17 反转（Phase 146 / [DR-013](decisions/DR-013-delete-material-does-not-autosubmit.md)）**：
> 本文 §3 的「`review` 模式登记待删后**立即提交** `ARCHIVE_AMEND`」**已废止**。
> 现在「提交删除申请」**只登记待删**（`pending=True` / `submitted=False`），档案**保持「修改中」**；
> 送审统一由详情页右上角「提交修改并审核」一次性完成（免审档同样要点一次才真删）。
> 正文按历史原样保留，**勿据此实现**。

> **本文档是方案（设计），尚未实施。** 口径以 §1 实测表为事实基准 —— 所有「当前不存在 / 当前行为」
> 均已用**精确字符串锚点**在源码里实测（见 §1「实测证据」列），不凭记忆。
>
> 编号说明：Phase 100 = 协作人范围 / 整档 ZIP；Phase 101 = 作废整个维护档案 / 整档提交闸门 / `M-` 编号。

---

## §0 范围（只覆盖四件事）

| # | 目标 | 主改点 |
|---|---|---|
| 1 | **维护档案管理删除**走 `ARCHIVE_DELETE` 审核 | `archive_service.delete_or_request` |
| 2 | **材料删除申请**真正进入 `ARCHIVE_AMEND` | `archive_entry_service.delete_maintenance_material` / `_cancel_material_for_amend` |
| 3 | **管理端修改归档材料**：保存并返回详情，详情主按钮提交修改 | `ArchiveDetail` 能力位 / `submit_amend` / `discard_amend_draft` / `FormFillView` / `ArchiveDetailDrawer` |
| 4 | **退出提示**三选项：继续修改 / 废弃本次修改 / 提交本次修改 | `FormFillView.beforeRouteLeave` + `ArchiveDetailDrawer.before-close` |

**明确不做**：统一预览（另开 **Phase 103**）。本阶段文档**不写**统一预览方案。

**本轮禁止**：不部署 · 不执行 `--apply` / `--cleanup` · 不改生产数据 · 不新增迁移 · 不初始化 Git。

---

## §1 方案 vs 当前代码 · 实测表（**写死为事实基准**）

### §1.1 六条前提（逐条实测）

| # | 前提（方案断言） | 实测证据 | 结论 |
|---|---|---|---|
| 1 | `has_pending_amend` 当前**不存在** | 全仓 grep 命中 **0**（`backend` / `frontend` / `docs`，排除 `node_modules`） | ✅ 属实 → **需新增**（`ArchiveDetail`） |
| 2 | `can_discard_amend` 当前**不存在** | 全仓 grep 命中 **0** | ✅ 属实 → **需新增** |
| 3 | `ArchiveDetailDrawer` 当前**没有**「提交修改 / 删除 / 保存」按钮 | `删除` 命中 **0**；`提交修改` 命中 **1**，且是上传提示文字「只提交修改申请」（`ArchiveDetailDrawer.vue:781`）；抽屉 `el-button` 实际文案仅：关闭 / 取消 / 确定 / 选择文件 / **提交申请** / 编辑 / 取消 | ⚠️ **基本属实，需精确化**：抽屉里有一个「**保存并归档 / 保存并提交审核**」按钮（`:717`），但它属于**档案元数据编辑弹窗**（`editVisible` → `submitArchiveEdit`），**与归档后修改材料无关**；抽屉**主操作区没有「保存」**。→ 归档修改所需的三个按钮**均为新增** |
| 4 | `archive_entry_service.py` 当前**没有** `submit_amend` | `submit_amend` 在该文件命中 **0**（`can_submit_amend` / `has_pending_amend` / `can_discard_amend` 亦为 0） | ✅ 属实 |
| 5 | amend 提交**真源在** `archive_service.py` | `archive_service.py`：`can_submit_amend`@**596**、`submit_amend`@**3164**（`action="amend_submit"` @3222/3234） | ✅ 属实 → Phase 102 复用，**不另造第二套** |
| 6 | `delete_or_request` 当前**明确拒绝**维护档案删除申请 | `archive_service.py:3616-3620`：`if _is_maintenance_series(archive) and not can_delete(principal, ctx): raise bad_request("维护档案不走删除审核；请在档案中心维护具体年度记录，或联系管理员停用该维护档案", ...)` | ✅ 属实 → **需放开** |

### §1.2 材料删除 review 通路的现状

| # | 前提 | 实测证据 | 结论 |
|---|---|---|---|
| 7 | 材料删除 review **只进入** `ARCHIVE_AMEND_DRAFT`，**没有**真正提交审核 | `archive_entry_service.py::_cancel_material_for_amend`（@2062-2114）只做四件事：① `_ensure_amend_draft_started()`（置 `review_kind="ARCHIVE_AMEND_DRAFT"` + 写 `review_record(action='amend_draft')`）；② `item.prev_status=原状态`；③ `item.status='cancelled'`；④ 审计 `material_delete_pending` + `emit entry_cancelled`。**全程未调用任何 `submit_amend`** | ✅ 属实 → **需补「自动提交 `ARCHIVE_AMEND`」** |

### §1.3 方案未提、但实施时**必须知道**的偏差（本阶段新增口径）

| # | 现状（实测） | 与方案的差异 | 处理 |
|---|---|---|---|
| 8 | `delete_or_request`@**3642-3647**：进入审核链后**若无审核人 → 直接软删**（**对非超管也一样**，注释写「兜底：无审核人时不阻塞业务」） | 方案要求「无审核人：**超管直接删 / 非超管 400**」→ 与现状**行为反转**（现状是"非超管也直接删"） | 按主体分档改写：`is_super` → 软删；非超管 → 400「未配置审核人，不能申请删除」 |
| 9 | `prev_status` 在删除审核路径**已保留** | —— | 方案要求「保留 `prev_status`」**已满足**，勿重复造 |
| 10 | `_ensure_not_last_material` 已在 direct / review **两条路径之前**调用（`archive_entry_service.py:1981`），文案「该档案只剩一份材料，不能删除。如需清空，请先作废/停用整个档案」 | —— | 方案要求「至少留 1 条材料」**已满足**（Phase 95 §4） |
| 11 | 材料 review 的返回体是 `{entry_id, archive_id, cancelled: True, deleted_*: 0}`，**没有** pending / submitted 字段 | 方案要求「返回 `pending` / `submitted` 明确状态」 | **需新增**返回字段（不得破坏既有键） |
| 12 | 审核类型常量：`REVIEW_KIND_DELETE="ARCHIVE_DELETE"`（@3147）、`REVIEW_KIND_AMEND="ARCHIVE_AMEND"`（@3228）、`REVIEW_KIND_AMEND_DRAFT="ARCHIVE_AMEND_DRAFT"`（@3329） | —— | 严格复用这三个常量，**不新增字面量** |
| 13 | `delete_or_request` 中维护档案硬拒（@3616）**早于** `submitted` 冲突闸（@3621） | 放开维护档后，维护档案在 `submitted` 时的报错会从「维护档案不走删除审核」变成「该档案正在审核流程中」 | 注意报错文案变更会影响既有测试断言，需同步 |

### §1.4 权限函数（实测语义）

- `can_delete(principal, ctx)`（`archive_service.py:8502`）：`is_super` → True；否则管理范围在内（学院 / 教研室）且非 void 等约束 → True。**直删判据**。
- `can_request_delete(principal, ctx)`（`:9448`）：比直删宽 —— 能直删的、本人上传 / 负责的、数据范围内的管理者都可申请。
- `material_delete_mode(principal, archive, item)`（`archive_entry_service.py:353`）→ `direct` / `draft_direct` / `review` / `deny` 四态（Phase 97/99 定死，本阶段**不改**）。

---

## §2 流程 1：维护档案管理删除走 `ARCHIVE_DELETE`

### §2.1 最终口径（写死）

| 主体 | 行为 |
|---|---|
| **超管** | **直接软删**（`can_delete` → `delete_archive`） |
| **学院**（管理范围在本院） | **直接软删** |
| **教研 / 教师** | **进入 `ARCHIVE_DELETE` 审核**：`archive.prev_status=原状态` → `status=submitted` → `review_kind="ARCHIVE_DELETE"` → `review_submitter_id=申请人` → 通知审核人 → 审计（`delete_request=True` + `prev_status`） |
| **无审核人 · 超管** | 直接软删 |
| **无审核人 · 非超管** | **400「未配置审核人，不能申请删除」** |
| 审核通过 | **软删**（可恢复，`prev_status` 在库） |
| 审核退回 | 按 `prev_status` 还原 |

### §2.2 改法

**后端** `backend/app/services/archive_service.py::delete_or_request`

1. **删除** §1.1 #6 的维护档案硬拒分支（L3616-3620）；
2. 「无审核人」分支（L3642-3647）按主体分档：`is_super` → 软删；非超管 → `bad_request("未配置审核人，不能申请删除", ErrorCode.INVALID_PARAMETER)`；
3. 其余流程（`prev_status` 保留、`review_kind=ARCHIVE_DELETE`、审计、通知）**沿用不改**。

> ⚠️ **顺序**：维护硬拒移除后，维护档案在 `submitted` 时会先被 @3621 的 `conflict("该档案正在审核流程中…")` 拦下 —— 这是期望行为，但**既有测试若断言了旧文案需同步改**。

**前端** `frontend/src/views/ArchivesView.vue`

- 删除按钮按 `can_delete`（后端能力位）分流文案：可直删 → 「删除」；否则 → 「申请删除」；
- **不再出现**「维护档案不走删除审核」错误；
- 删除后按返回体 `deleted` / `review_requested` 给不同反馈。

---

## §3 流程 2：材料删除申请真正进入 `ARCHIVE_AMEND`

### §3.1 最终口径（写死）

| 模式 | 行为 |
|---|---|
| **direct**（超管 / 学院本院） | `_ensure_not_last_material` → `_hard_delete_material`（**直接真删**） |
| **review**（教研 · 本院本室 · 档案已归档） | ① 先置**待删**（`item.prev_status=原状态`、`item.status=cancelled`）；② **接着自动提交 `ARCHIVE_AMEND`**（复用 `archive_service.submit_amend`）—— **不允许**只写 `ARCHIVE_AMEND_DRAFT` 就结束 |
| **无审核人** | 按**免审直通**处理（即直接进 `ARCHIVE_AMEND` 并被 `submit_amend` 判为直接生效） |
| 保底 | **至少留 1 条材料**（已在位，§1.3 #10） |
| 接棒 | 需删材料挂有 assignment 时，**复用 Phase 99 §10 的接棒唯一真源**（先释放唯一键、再让接棒方占用，两步 flush） |
| 审计 | `material_delete_pending`（置待删）→ `amend_submit`（提交）两条都在 |
| 返回 | 明确 `pending` / `submitted` 状态字段（**新增**，不破坏既有键） |

### §3.2 改法

**后端** `backend/app/services/archive_entry_service.py::delete_maintenance_material`

- `mode == direct`：保持 `_ensure_not_last_material` → `_hard_delete_material`（**不动**）；
- `mode == review`：`_cancel_material_for_amend(...)` 之后**追加**调用 amend 提交（`archive_service.submit_amend`，或等价收口）；
- 返回体补 `pending` / `submitted` 明确状态。

> `_cancel_material_for_amend` 内部**不要**直接 import `archive_service`（会成环）——按本文件既有惯例用**函数内延迟导入**。

**前端** `frontend/src/components/ArchiveEntryContent.vue`

- `review` 模式按钮文案：**「提交删除申请」**；
- 成功后提示：**「删除申请已提交，等待审核」**；
- `direct` 模式保持**「删除后不可恢复」**的二次确认文案。

---

## §4 流程 3：管理端修改归档材料

### §4.1 最终口径（写死）

| 主体 | 流程 |
|---|---|
| **教研（有审核人）** | 详情点「修改」→ 进填报页编辑 → **保存并返回详情** → 详情主按钮变 **「提交修改并审核」** → 点击后**才**进 `ARCHIVE_AMEND` |
| **学院 / 超管** | 保存并返回详情 → 主按钮变 **「提交修改」** → 点击后**直接生效** |
| **无审核人** | 保存并返回详情 → 提交后**直接生效** |

### §4.2 后端

- `ArchiveDetail` **新增**三个能力位：`has_pending_amend` / `can_submit_amend` / `can_discard_amend`；
  - 复用既有 `review_kind` 两态：`ARCHIVE_AMEND_DRAFT`（修改中）→ `ARCHIVE_AMEND`（已提交审核）；
- **新增** `discard_amend_draft()`：**废弃**本轮修改 → 恢复修改前内容 + 清除 review 状态；
  > ⚠️ **Phase 130 §A4/§A4b 补记**：当时实现只做了「还原本轮**待删**材料 / 待删文件版本」，
  > 「恢复修改前内容」的**另外两半没做**（实测 `archive_revision.change_type='restore'` 0 条）。
  > Phase 130 补全为三步：② 撤掉本轮**新增**材料（硬删）+ ③ 回滚本轮**改过内容**到本轮开始前。
  > 口径见 [`decisions/DR-009-amend-new-material.md`](decisions/DR-009-amend-new-material.md) 与
  > [`当前口径.md`](当前口径.md) §2.2。
- `submit_amend()` **保持**（`archive_service.py:3164`）：有审核人 → `submitted` + `ARCHIVE_AMEND`；无审核人 → 直接生效；超管 → 直接生效。

### §4.3 前端

**`frontend/src/views/FormFillView.vue`**（归档修改模式）

- **保存 = 只落 `ARCHIVE_AMEND_DRAFT`**；
- 保存成功 → **返回详情页**；
- **不在填报页直接提交审核**（现「归档后修改的唯一提交入口」= `onSubmitAmend`@594，本阶段将其从填报页**移出**，改由详情页主按钮触发）。

**`frontend/src/components/ArchiveDetailDrawer.vue`**

- 主操作优先级**增加**：**待提交修改 > 查看内容 > 查看归档文件**；
- `review_kind == "ARCHIVE_AMEND_DRAFT"` 且 `can_submit_amend` → 显示 **「提交修改并审核」**（有审核人）/ **「提交修改」**（无审核人或学院/超管）。

---

## §5 流程 4：退出提示（三选项）

**填报页（`FormFillView.beforeRouteLeave`）与详情抽屉（`ArchiveDetailDrawer` 的 `before-close`）退出时**，若存在未提交的本轮修改：

1. **继续修改** —— 留在当前页；
2. **废弃本次修改** —— 调 `discard_amend_draft()`，**恢复修改前内容**并**清除 review 状态**；
   > ⚠️ **Phase 130 §A4/§A4b**：这里的「恢复修改前内容」当时只兑现了「待删还原」；
   > 现已补全（撤本轮新增 + 回滚本轮改过内容），见 [`decisions/DR-009`](decisions/DR-009-amend-new-material.md)。
3. **提交本次修改** —— 走 §4 的提交口径（有审核人 → `ARCHIVE_AMEND`；无审核人 / 超管 → 直接生效）。

> 抽屉已有 `before-close` 把「能否丢弃草稿」回传父级的骨架（`ArchiveDetailDrawer.vue:583` 注释），本阶段**扩展为三选项**。

---

## §6 前置 bug（Phase 101 已修，**不得回退**）

`submit_maintenance_archive` / `can_submit_maintenance` 在 **Phase 101 §2 已收紧**：

- `review_kind` 非空 → 400「档案正在修改或审核中，不能整档提前提交」；
- `status ∈ {submitted, reviewing}` → 400「档案正在审核中，不能整档提前提交」；
- 幂等**仅**在 `archived and review_kind is None`。

Phase 102 的 amend 工作流**依赖**这道闸（否则整档提交会绕过 `ARCHIVE_AMEND`）。实施 Phase 102 时**不得**放宽。

---

## §7 测试（实施时必须补齐）

**后端**

- 维护档案删除申请：教研发起 → `submitted` + `review_kind=ARCHIVE_DELETE` + `prev_status` 保留；
- 删除审核通过 → **软删**；
- 无审核人 + 非超管 → **400**；无审核人 + 超管 → 直接删；
- 材料删除 `direct`（真删）/ `review`（置待删）；
- 材料 `review` **真正进入 `ARCHIVE_AMEND`**（`review_kind == "ARCHIVE_AMEND"`，不再是 `..._DRAFT`）；
- **至少留 1 条材料**（direct / review 两条路径都过闸）；
- assignment **接棒不撞唯一约束**（复用 Phase 99 §10 顺序）；
- 归档修改：保存 → 只落 `ARCHIVE_AMEND_DRAFT`；有审核人 → `ARCHIVE_AMEND`；无审核人 → 直接生效；
- **废弃修改恢复原内容**并清 `review` 状态；
  > ⚠️ **Phase 130 §A4/§A4b 补记**：当时只覆盖「待删还原」；现补全为三步（撤新增 / 回滚内容 / 还原待删）。
  > 「审核退回」仍**只**还原待删（取不到本轮锚点 → 新增与内容改动都保留）。
- `submit_maintenance_archive` 在 `ARCHIVE_AMEND*` 状态被**拒绝**（Phase 101 回归）。

**前端**

- 删除按钮文案分流（直删 / 申请审核）；
- 删除申请成功提示；
- 详情主按钮「提交修改并审核」；
- 保存后返回详情；
- 退出三选项；
- 无审核人 / 学院 / 超管显示「直接提交」；
- **不破坏**预览、下载、历史记录。

---

## §8 门禁（2026-10-09 实施后回填，全绿）

| 门禁 | 实值 |
|---|---|
| `ruff check app tests scripts` | All checks passed |
| `mypy app` | 16 errors / 6 files（存量基线，零新增） |
| `pytest -q -p no:warnings` | **1693 passed · 9 环境红（ConnectionRefused，本机无 PG）· 10 skipped** |
| `vue-tsc --noEmit` | 0 |
| `eslint .` | 0 |
| `vitest run` | **73 files · 646 passed** |
| `vite build` | OK（emptyOutDir:false 临时脚本，用后即删） |
| alembic | 单头 `0056`，无新增迁移 |

新增/改写测试：

- 后端新增 `tests/test_phase102_delete_amend_workflow.py`（**17**）：删除申请进 `ARCHIVE_DELETE` /
  无审核人 400 / 超管、学院直删 / submitted 409；材料 review 进 `ARCHIVE_AMEND`（pending/submitted 返回体）
  / direct 保持真删 / `submit_amend` 唯一真源；`has_pending_amend`、`can_discard_amend` 矩阵 /
  `discard_amend_draft`（成功还原 + 403 + 400）；Phase 101 回归（`ARCHIVE_AMEND_DRAFT` 态整档提交仍 400）；
  `search_archives` 行级 `can_delete` 能力位。
- 后端**改写 4 个旧契约测试**（旧口径被 §2/§3 有意推翻）：
  `test_phase64`（维护档案非超管删除：400 硬拒 → 进 `ARCHIVE_DELETE` 审核）、
  `test_phase90`（同上）、`test_phase95` / `test_phase97`（材料 review 登记：补「立即提交 amend」断言）。
- 前端新增 `phase102DeleteAmendWorkflow.spec.ts`（**21**）；改写 4 个旧契约 spec：
  `phase83AmendSubmitInForm`（整体反转：提交入口回详情页 + 退出三选项）、
  `phase78`（指引文案 → 详情页提交）、`phase98`（review 确认文案）、
  `phase99`（列表页 `loadMyArchiveReviewers` 移除 + `row.can_delete`）。

## §9 未做 / 边界

- **统一预览**不在本阶段（**Phase 103**）。
- 不新增迁移（alembic 单头仍 `0056`）。
- 维护档案删除审核**通过后**的「恢复」复用既有 `prev_status` 还原链，本阶段**不新造**恢复机制。
- 「学院」的判定沿用 `can_delete()`（后端强制），前端只读能力位。
- `delete_or_request` 无审核人 + 超管分支实际为**防御性死代码**（`can_delete` 对超管恒 True，
  直删闸先行）——保留兜底，测试按直删闸路径覆盖。
