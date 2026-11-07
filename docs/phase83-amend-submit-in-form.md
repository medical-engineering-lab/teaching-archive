# Phase 83：归档后修改的提交入口统一到「修改页」

> 落档日期：2026-10-07 | 来源：用户 1 图 + 口头拍板（"提交修改根本用不了，统一改成在修改页提交，项目档案也是"）
> 状态：**已实施（2026-10-07，未部署）** | 无数据库迁移 | 实施记录见 §8

## 0. 一句话

归档后的修改：**详情页不再提供「提交修改」**；**提交统一在填报页（修改页）里做**，
按钮文案按「**有没有审核配置**」显示 **提交审核 / 提交**，提交后**明确反馈结果**。维护档案与项目档案**同一套**。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 「提交修改」点了 **403「无权限访问该资源」** | ✅ 根因见 §1.1；**不是权限没配** |
| 2 | 统一改成**在修改页提交** | ✅ 详情页（顶部 / 归档文件页签）**移除提交入口**；填报页唯一入口 |
| 3 | **项目档案也是** | ✅ 两类型共用同一实现 |
| 4 | 提交后**给结果反馈** | ✅ `approved` 布尔 → 两种文案（送审 / 免审生效） |

### 1.1 「提交修改」403 的根因（⚠️ 本节初稿**误诊**，已按实施期实证更正）

**初稿判断（❌ 错）**：说根因是 `maintenance_chain_service._reject_maintenance_review` 把维护档案的
一切审核入口一律拒掉（phase64/68 铁律）→ 抛 forbidden → 前端显示「无权限访问该资源」。

**实测更正（2026-10-07 实施期逐行核对代码）**：

- `_reject_maintenance_review` **不在** `maintenance_chain_service`，而在 **`archive_service.py`**；
- 它**早已在 Phase 73 / 78 收窄**：只拦**未归档**维护档案的审核；`archived` + `ARCHIVE_AMEND` 态是
  **放行**的；而且它抛的是 **400（`bad_request`）**，**不是 403**。→ 它根本不是现场那条 403 的根因。
- **真正的 403 来自「第三处闸门缺失」——能力位**：
  `frontend/src/utils/archiveActions.ts` 的 `resolvePrimaryAction` **只要** `review_kind === 'ARCHIVE_AMEND_DRAFT'`
  就把主操作切成「提交修改」，**完全不看人**。于是**任何能看到该档案的人**（被中途加入的协作人、
  非申请人的管理员……）都会看到这个按钮；一点 → 后端 `submit_amend` 校验「申请人本人」失败 → **403**。
  （与权限码 `archive:amend` **无关**，教研管理员持该码但若他不是本次申请人，照样 403。）
- 前端把 403 文案统一改写成「无权限访问该资源」（`utils/error-message.ts`），**后端原文被吞**，
  现场只看到一句无信息量的提示 —— 这也是初稿误判为「权限没配」的原因。
- 顺带暴露一个**真 bug**：`submit_amend` 原**不解析审核人**，无审核人时也置 `status='submitted'` →
  档案**永久卡在「审核中」**（没人能审、也永远不生效）。

**结论**：修法是 **补第三处闸门（能力位 `can_submit_amend`）+ 统一入口到填报页**，
**而不是**去动 `_reject_maintenance_review`。

## 2. 逐项规格

### 2.1 后端（按实施更正：不动 `_reject_maintenance_review`，改「能力位 + 免审直通」）

| 项 | 实际改动 |
|---|---|
| ~~`_reject_maintenance_review` 收窄~~ | **不动**（它已收窄、且抛 400）。只在函数上补**纠错注释**，写明「它不是 403 根因、抛的是 400」 |
| **新增纯函数 `can_submit_amend(principal, archive)`** | `archive_service`：`review_kind == 'ARCHIVE_AMEND_DRAFT'` **且** `review_submitter_id == principal.user_id`。**单一真源**，三处共用：① `_archive_capabilities` → `ArchiveDetail.can_submit_amend`；② `form_service._instance_read` → `FormInstanceRead.can_submit_amend`（**填报页据此显隐，唯一入口**）；③ 前端不再自拼 |
| `submit_amend` | 先 `if not can_submit_amend(...): raise forbidden("只有修改申请人可以提交审核")`（**非申请人 403 文案说人话**）；**新增无审核人分支**：解析审核人 → 无人则**免审直通** |
| 免审直通分支 | **先**收编产物（submit 版本 + 归档 PDF）、**再**清状态：`status='archived'`、`review_kind=None`、`review_submitter_id=None`、`approved=True`（⚠️ 顺序不能反，否则收编时机丢了 `review_kind` 判据） |
| 送审分支 | `status='submitted'`、`review_kind='ARCHIVE_AMEND'`、`approved=False`（不收编，等审核通过） |
| **新增共享函数 `_settle_amend_products(...)`** | 把「维护档案补 submit 版本 / 项目·手工重新生成 PDF」从 `_review_amend` 抽出，**免审直通分支与「审核通过」分支共用**（防两路漂移） |
| 返回体 | 新增 `ArchiveAmendSubmitResult { archive: ArchiveDetail, approved: bool }`；`approved=True`=免审已生效 / `False`=已送审 |
| 审计 | 两分支各写一条 `amend_submit`，detail 带 `approved` |

> ⚠️ 口径变更（推翻 phase64/68「维护档案免审」的**绝对**表述）：
> **首次提交免审；归档后的修改走审核**（有审核人 → 送审；无审核人 → 免审直改生效）。
> 已写进代码注释与 `docs/rbac.md`，否则下次又被人当 bug 改回去。

### 2.2 前端：详情页移除「提交修改」

| 位置 | 改动 |
|---|---|
| `components/ArchiveDetailDrawer.vue` | 删「提交修改」入口与其 `submitArchiveAmend` 调用（顶部主操作分支 + 归档文件页签内若有） |
| `utils/archiveActions.ts` | `resolvePrimaryAction` 里 **amend 的 `submit_amend` 动作分支删掉**；维护档案归档后主操作回到「查看内容」 |
| `components/ArchiveOutcomeTab.vue` | 若归档文件页签内还有「提交修改」，一并删（编辑入口只留「表格清单」行的「修改」） |

### 2.3 前端：填报页统一提交（核心）

位置：`views/FormFillView.vue` 的按钮区。

**显示条件**（实施更正）：**按后端能力位 `instance.can_submit_amend` 显隐** —— 即档案处于
**归档 + 修改中**（`archive.status='archived'` 且 `review_kind='ARCHIVE_AMEND_DRAFT'`）**且本人是本次申请人**；
维护档案与项目档案**同一分支**。（旧设计只看 `review_kind` 不看人，正是 403 的来源。）

**按钮文案**（按有无审核配置）：
```
有审核配置（fetchMyReviewers('ARCHIVE').has_reviewer === true） → [ 提交审核 ]
无审核配置                                                     → [ 提交 ]
```
- **复用** `fetchMyReviewers('ARCHIVE')`（现成，别新写接口）；**后端提交时再校验一次**（前端只决定文案）

**点击行为**：
```ts
if (isDirty) await performSaveDraft()          // 1) 先把当前内容落成 revision（失败即中断）
const r = await submitArchiveAmend(archiveId)  // 2) POST /archives/{id}/amend-submit
// 3) 结果反馈（本需求的重点）
r.approved === true  → ElMessage.success('已提交（免审），已生效')
r.approved === false → ElMessage.success('已提交，等待学院审核')
// 4) 成功 → 跳回档案详情并刷新（审核中 / 已归档）
// 5) 失败 → 原样透出后端文案（不吞）
```

**顶部提示同步改**：现文案「档案已归档：保存后请回到档案详情页点『提交修改』，经学院审核通过后才生效」
→ 改为「**档案已归档：保存后可直接在本页提交（有审核人则送审，无审核人直接生效）**」。

## 3. 接口 / 能力位变更（按实施更正）

| 项 | 变更 |
|---|---|
| `POST /archives/{id}/amend-submit` | 先校验**申请人本人**（否则 403「只有修改申请人可以提交审核」）；支持**无审核人免审直通**；返回体由 `ArchiveDetail` 改为 `ApiResponse[ArchiveAmendSubmitResult]`（含 `approved: bool`） |
| `_reject_maintenance_review` | **不动**（已收窄、抛 400）；仅补纠错注释 |
| **新增能力位 `can_submit_amend`** | 三处同源：`ArchiveDetail.can_submit_amend`、`FormInstanceRead.can_submit_amend`、后端纯函数 `archive_service.can_submit_amend`。前端**只按此位显隐**，不再按 `review_kind` 自拼 |
| 详情页动作位 | `archiveActions.resolvePrimaryAction` **删掉 `submit_amend` 分支**（维护 / 项目都删）；详情页不再有任何提交修改入口 |
| 数据库 | **无迁移** |

## 4. 测试清单（已落地，见 §8）

- 后端：`can_submit_amend` 矩阵（**非申请人 = False，刻意不给超管后门**）；`submit_amend` 非申请人 → **403**
- 后端：**有审核人** → `status='submitted'`、`review_kind='ARCHIVE_AMEND'`、`approved=false`；**无审核人** → `status='archived'`、`review_kind=None`、**落了一条 submit 版本 + 归档 PDF**、`approved=true`
- 后端：不在「修改中」→ **400**（不是 403）；`_reject_maintenance_review` **抛 400 不抛 403**（钉死初稿误诊）
- 后端：**首次提交仍免审** —— 回归
- 后端：`_settle_amend_products` **共享单源**；免审分支**先收编、后清状态**
- 前端：填报页按钮按 `can_submit_amend` 显隐；`submitArchiveAmend` 返回 `approved`；两种成功文案
- 前端：详情页**无**「提交修改」入口（维护 + 项目）
- 回归：项目档案审核链、phase78/82 相关用例保持绿

## 5. 门禁（已跑，实测值）

```bash
# 前端（项目根；npm run 被沙箱拦，一律直调 node 二进制或 fe_gate.cjs）
node fe_gate.cjs tsc      # exit=0
node fe_gate.cjs lint     # exit=0
node fe_gate.cjs vitest   # 55 files / 386 passed
# 后端（cwd=backend）
python -m ruff check app tests   # All checks passed
python -m mypy app               # 16 条 / 6 文件（存量基线，零新增；行号因新增代码位移）
python -m pytest -q              # 1111 passed / 9 环境红(WinError 1225) / 10 skipped
```

## 6. 端到端验收

1. 归档后修改（维护档案 / 项目档案）：**详情页没有任何提交入口**
2. 进填报页：有审核配置 → 「**提交审核**」；无 → 「**提交**」
3. 点「提交审核」→ 提示「已提交，等待学院审核」+ 详情变**审核中**、**内容未生效**
4. 点「提交」→ 提示「已提交（免审），已生效」+ 详情回**已归档**
5. **403「无权限访问该资源」不再出现**
6. 回归：维护档案**首次提交仍免审**、项目档案审核链不变

## 7. 风险 / 不做

| 项 | 说明 |
|---|---|
| ~~风险 1~~ | ~~`_reject_maintenance_review` 收窄~~ → **不适用**：实施期确认它已收窄、且抛 400，**未改动** |
| 风险 2 | 免审直通分支必须**落一条 submit 版本 + 归档 PDF**（否则"内容改了却没版本"，与 phase73 老坑同型）—— 已由共享函数 `_settle_amend_products` + 专门测试钉住 |
| 风险 3 | 提交后**详情缓存要刷新**（跳回详情时带 `archive_id`，`ArchivesView` 重新拉取，不显示旧状态） |
| 风险 4 | **非申请人**仍可能通过 URL 直达填报页 → 按钮不显示（`can_submit_amend=false`），且后端 403 兜底 |
| 不做 | 不改项目档案审核链规则；不改维护档案首次提交的免审口径 |

## 8. 实施记录（2026-10-07，本会话）

> 口径：**仅实施、不部署**；无数据库迁移；临门一步跑全门禁后停下。

### 8.1 后端（`backend/`）

| 文件 | 改动 |
|---|---|
| `app/services/archive_service.py` | 新增纯函数 `can_submit_amend(principal, archive)`；新增共享函数 `_settle_amend_products(session, *, principal, archive, meta, settle)`（从 `_review_amend` 抽出）；重写 `submit_amend` → 返回 `ArchiveAmendSubmitResult`，加申请人闸门 + 免审直通分支；`_archive_capabilities` 增 `can_submit_amend`；`_reject_maintenance_review` 补纠错注释 |
| `app/schemas/archives.py` | `ArchiveDetail` 增 `can_submit_amend: bool`；新增 `ArchiveAmendSubmitResult` |
| `app/api/v1/endpoints/archives.py` | `POST /archives/{id}/amend-submit` 的 `response_model` → `ApiResponse[ArchiveAmendSubmitResult]` |
| `app/schemas/forms.py` | `FormInstanceRead` 增 `can_submit_amend: bool` |
| `app/services/form_service.py` | `_instance_read` 装配 `can_submit_amend` |
| `app/services/archive_entry_service.py` | 材料级提交 403 文案「请在档案详情点『提交修改』」→「请回到填报页点『提交审核』」 |
| `tests/test_phase83_amend_submit.py` | **新建**，22 条（能力位矩阵 / 两分支 / 非申请人 403 / 不在修改中 400 / `_reject_maintenance_review` 抛 400 / 能力位真装配 / `_settle_amend_products` 单源且先收编后清状态） |
| `tests/test_phase78_archived_amend.py`、`tests/test_phase72_save_submit_split.py` | 断言改为盯共享函数 + 新文案 |

### 8.2 前端（`frontend/`）

| 文件 | 改动 |
|---|---|
| `src/utils/archiveActions.ts` | 删 `submit_amend` 动作码；`maintenancePrimary` / `projectPrimary` 删「修改中 → 提交修改」分支 |
| `src/components/ArchiveDetailDrawer.vue` | 删 `submitArchiveAmend` import 与 `onSubmitAmend` |
| `src/components/ArchiveOverviewTab.vue` | 「修改中」提示改「完成后**在填报页**点『提交审核』（无审核人则直接生效）」 |
| `src/api/archives.ts` | `submitArchiveAmend` 返回 `ArchiveAmendSubmitResult`（含 `approved`）；新增该接口 |
| `src/api/forms.ts` | `FormInstanceRead` 增 `can_submit_amend?: boolean` |
| `src/views/FormFillView.vue` | 新增 `amendSubmitLabel` / `amendSubmitting` / `onSubmitAmend()`（唯一提交入口）；`loadMyReviewers` 取 `ARCHIVE` 链 `archiveHasReviewer`；按钮 `v-if="instance.can_submit_amend"`；已归档提示文案改写 |
| `src/utils/archiveActions.spec.ts`、`src/phase78ArchivedAmend.spec.ts` | 旧「修改中 → 提交修改」断言改为「详情页不给提交入口」 |
| `src/phase83AmendSubmitInForm.spec.ts` | **新建**，8 条（源码审查：详情页无入口 / 唯一提交入口 / API 返回体 / 类型位） |

### 8.3 门禁结论

- 后端：`ruff` 全绿；`mypy app` **16 条 / 6 文件**（存量基线，零新增）；`pytest` **1111 passed / 9 环境红 / 10 skipped**（9 红 = 无本机 PG 的 `ConnectionRefused`）。
- 前端：`tsc` exit=0；`lint` exit=0；`vitest` **55 files / 386 passed**。
- **无数据库迁移**（`alembic heads` 不变）。
