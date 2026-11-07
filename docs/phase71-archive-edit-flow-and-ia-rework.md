# Phase 71：档案编辑链路整改（去预览 / 修改中再改 / 概览收敛 / 手动上传）

> 落档日期：2026-10-06
> 上游：Phase 37（修改申请两段式）、Phase 45（`ARCHIVE_AMEND_DRAFT`）、Phase 47/51（项目模式）、
> Phase 64/65/66/67/68（维护档案年度记录 + 详情 IA + 去锁定）、Phase 70（协作可见性）
> 需求来源：`整改建议.docx`（6 张图：image1~image6）
> 状态：**已拍板，待实施**（本文件只落方案，不含代码改动）
> ⚠️ 命名说明：`docs/` 下有两份 phase71，**是两件独立的事** ——
> 本文件管「编辑链路 / IA 整改」（**未实施**）；
> `phase71-maintenance-archive-editable-gate.md` 管「维护档案编辑闸门修复」
> （**已实施、门禁全绿 2026-10-06**）。实施本文件时不要动后者已落地的代码；
> 其中 §4.5 的判据在 Phase 72（`phase72-maintenance-material-model.md` §6.4）
> 会进一步替换为按 deadline 判。

---

## 0. 一句话定稿

> 教师端「已归档」**去掉预览、点详情直接进档案详情抽屉**；项目档案在 `submitted / archived`
> 状态下**先「发起修改」进「修改中」，再编辑，最后「提交修改」走审核**（复用既有两段式，不新建审核机制）；
> 概览页**维护档案不再显示「最新成果」**、两个类型都能编辑信息且项目档案的编辑同样走「修改中」；
> 手动上传弹窗按最新口径（维护免审 / 项目审核 / 非表格文件走附件）重做分叉。
> 富文本样式（字体/字号/颜色）**本轮不做** —— 已决定继续使用纯 Markdown。

---

## 1. 需求 → 决策 → 实现（差异表）

| # | `整改建议.docx` 原文（图） | 决策 | 本方案落点 |
|---|---|---|---|
| R1 | 教师界面点预览能看到档案的这个界面 → 去掉原本的预览功能（image1 + image2） | ✅ **删预览、详情升级成档案详情** | §4.1 |
| R2 | 这个编辑能选字体，字号，字颜色（image3） | ⛔ **不做**（继续用纯 Markdown） | §9 不做清单 |
| R3 | 教研管理员能编辑这个所有内容，只是最后提交要审核（image4） | ✅ **先进修改中再改** | §4.2 |
| R4a | 维护档案的这个界面不再显示最新成果（image5） | ✅ | §4.3 |
| R4b | 维护档案和项目档案的这个界面都要提供编辑（image5） | ✅ | §4.3 |
| R4c | 能修改信息要过提交（image5） | ✅ **复用既有「修改中」通道** | §4.3 |
| R5 | 手动上传按最新的逻辑更新上传界面（image6） | ✅ | §4.4 |
| — | （本轮顺带）维护档案在线表格「保存 403 / 全只读」 | ✅ **一并修**（与 R3 同一判定点） | §4.5 |

---

## 2. 三项已拍板决策（实施时不得偏离）

1. **R1**：删掉「预览」按钮与 `onPreview()`；「详情」不再弹「维护项详情」小弹窗，改为打开**唯一一份** `ArchiveDetailDrawer`（概览 / 年度内容 / 附件 / 历史记录 / 流转记录）。
2. **R3**：项目档案在 `submitted`（审核中）或 `archived`（已归档）时，负责人 / 项目管理员**不能直接改**，须先 `POST /archives/{id}/amend-request` 进「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`），改完 `POST /archives/{id}/amend-submit` → 进入审核。**复用既有两段式，不新建审核机制、不加权限码。**
3. **R4c**：项目档案的「编辑信息」同样走上面这条「修改中 → 提交修改 → 审核」；维护档案免审，不套审核（见 §4.3 口径）。

---

## 3. 现状代码定位（实施前必读）

### 3.1 「能不能编辑」的唯一真源：`form_service._instance_read`

`backend/app/services/form_service.py:1381`，`:1414-1437`：

```python
if item is not None:                       # 任务项通道
    editable = is_editable(str(item.status))
elif archive_obj is None:
    editable = True
else:                                      # ← 项目档案 / 维护档案在线表格走这里
    archive_status = str(archive_obj.status)
    ...
    editable = bool(archive_status not in (SUBMITTED, ARCHIVED, VOID) or amended_by_me or is_super)
```

**这是当前"编辑用不了"的根因之一**：用 `archive.status` 一刀切。维护档案 `status` 恒 `archived`（登记态）⇒ 恒只读；项目档案 `submitted/archived` ⇒ 只读。

### 3.2 写路径的两道闸门

| 位置 | 行为 |
|---|---|
| `form_service.py:376 _ensure_archive_instance_editable` | `:392` 维护档案豁免键是 **`series_key`**（线上全 NULL ⇒ 死代码）；`:389` `PROJECT/VOID + archived` → 抛「档案已归档，不能直接修改，需先发起修改申请」 |
| `form_service.py:475 _assert_instance_visible` | 维护档案分支同样以 `series_key` 为门槛（线上失效） |
| `form_service.py:1254 save_draft` → `:1273` | 调 `_assert_instance_visible(for_write=True)` |
| `form_service.py:1355-1373` | 保存时的状态处理：`archived/void/修改中` ⇒ 打 `ARCHIVE_AMEND_DRAFT`；否则 `submitted` 等会**打回 `draft`** |

### 3.3 修改中（amend）状态机全景 —— 本轮全部复用

| 步骤 | 端点 / 函数 | 效果 |
|---|---|---|
| 发起 | `POST /archives/{id}/amend-request`（`archive:amend`）→ `archive_service.request_amend`（`:2410`） | 要求 `status == archived`（`:2429`）；置 `review_kind=ARCHIVE_AMEND_DRAFT`（`:2500`）、`prev_status`、`review_submitter_id=本人`；**此时不进审核** |
| 编辑 | 在线表格保存 / `PATCH /archives/{id}` | 「修改中」期间**仅申请人本人**可编辑（`archive_service.py:1401 ensure_can_edit_archive`、`:1427 being_amended_by_me`） |
| 提交 | `POST /archives/{id}/amend-submit` → `submit_amend`（`:2529`） | `review_kind=ARCHIVE_AMEND`、`status=submitted`（`:2554-2555`） |
| 审核 | `_review_amend`（`:2741`） | 通过 → `status=archived`、`review_kind=None`；退回 → `status=archived`、**回到 `ARCHIVE_AMEND_DRAFT`**（`:2802`，申请人可继续改） |
| 限制 | `_reject_maintenance_review(archive)` | **维护档案不允许走 amend**（免审铁律），必须先按类型分流 |

### 3.4 能力位与前端消费

| 位置 | 现状 |
|---|---|
| `archive_service.py:1502-1506` | `can_edit_metadata = archive:update and (not archived_or_void or is_super)` ⇒ 维护档案（恒 archived）与已归档项目档案都是 **false**（按钮不渲染） |
| `archive_service.py:1815 update_archive` | 用 `can_edit(principal, ctx)`（`:252`）鉴权 —— **`can_edit` 不看 `archived`、也不认 amend 例外** ⇒ 「能力位说不能改，接口却能改」的口径分叉 |
| `frontend/src/components/ArchiveDetailDrawer.vue:119/126/134` | `canEditArchivedForm = isSuper \|\| maintenance:configure \|\| maintenance:override`；`canOpenFormEdit`；`canRequestAmend = status==='archived' && !inAmendDraft && !isSuper && archive:amend` |
| `frontend/src/components/ArchiveDetailDrawer.vue:260/270/289/438/458/544-545` | 编辑信息弹窗 / `updateArchive` 直改 / `requestArchiveAmend` / `submitArchiveAmend` / 传给归档文件页签的 `can-edit-form`、`can-request-amend` |
| `frontend/src/views/FormFillView.vue:683-688` | 只读提示**前端拼文案**（维护档案一律说「已作废」；项目档案说「已提交/审核中/已归档」）——原因分不清，需后端给 `readonly_reason` |

### 3.5 概览页

`frontend/src/components/ArchiveOverviewTab.vue`：

- `:42` 写死「档案元数据（只读）」；`:44-51`「编辑信息」受 `canEditMetadata`
- `:74-77` 「档案状态」直接显示 `archive.status`（维护档案会错误显示 **已归档**，应读 `lifecycle_status`）
- `:79-88` **无条件**渲染「最新成果」「最新 PDF」

### 3.6 手动上传弹窗

`frontend/src/views/ArchivesView.vue`：

- `:1077-1250` 弹窗（档案类型 维护/项目 + 文件 + 名称 + 编号 + 栏目 + 学院 + 教研室 + 负责人 + 学年 + 说明）
- `:413 submitUpload(alsoSubmit)` → `createArchive(...)`（`:446`）→ 可选 `submitArchive(...)`（`:483`）
- `:1237` 提示文案仍是旧审核链（「教师 → 教研室审核人…」），与 Phase 64/68 的维护免审口径不符
- 非表格文件当前走 `createArchive(file=…)` ⇒ 会建 `archive_version`，与「非表格文件只能走附件」冲突

---

## 4. 逐项改造规格

### 4.1 R1：删预览、详情升级成档案详情

**前端**

- `frontend/src/components/TeacherArchiveTabs.vue`
  - 删除 `onPreview()`（`:510`）与已归档行「预览」按钮（`:764`）
  - `openDetail(row)`（`:355`）改为：`emit('open-archive-tab', row.archive_id, 'overview')`（Phase 70 已铺好的通道 → `ArchivesView.onOpenArchiveTab` → `openDetailById`）
  - 删除 `detailVisible` / `detail`（`:105-106`）、`维护项详情` `el-dialog`（`:777-807`），以及随之无用的 `getFormInstance` 预取（`:358-366`）
  - 台账 `import { createArchivePreviewTicket }`（`:45`）若无其它引用一并删
- `frontend/src/views/ArchivesView.vue`
  - `@open-archive-tab="onOpenArchiveTab"` 已存在（Phase 70），无需改；确认 `initialTab='overview'` 生效

**不做**：`api/archives.ts createArchivePreviewTicket` **保留**（`MyMaintenancePanel` / `ArchiveOutcomeTab` / `ArchiveDetailDialog` 仍在用）。

**验收**：已归档行只剩「详情 / 下载」；点详情 → 打开档案详情抽屉「概览」；无「维护项详情」弹窗残留。

> ✅ **R1 已实施（2026-10-06 晚）**，与本节原规格有 **一处有意的偏差**：
> - **已做**：删 `onPreview()` 与「预览」按钮（连同 `createArchivePreviewTicket` import）；
>   新增 `openArchivedDetail(row)`——`archive_id===null` → `ElMessage.warning('该档案尚未生成，请稍后刷新')`，
>   否则 `emit('open-archive-tab', row.archive_id, 'overview')`；
>   `open-archive-tab` 通道放宽为 `'overview' | 'attachments' | 'history'`（TeacherArchiveTabs emit 侧 +
>   `ArchivesView.onOpenArchiveTab` 接收侧两处同步）；`api/archives.ts` 的 `createArchivePreviewTicket` 保留。
> - **偏差**：本节原计划**连「维护项详情」弹窗一起删**；实施时发现「我维护中的档案 · 查看」与
>   「已提交 · 查看审核状态」仍在用它（看的是**维护项状态**，不是档案详情）→ **保留** `detailVisible` /
>   `detail` / el-dialog / `openDetail()`，只把「已归档 · 详情」这一处入口升级。
> - 测试：`TeacherArchiveTabs.spec.ts` 新增 3 条（①无「预览」入口 ②详情 emit `(id,'overview')`、
>   无档案只提示 ③「查看 / 查看审核状态」回归仍开维护项弹窗）。门禁 tsc/lint/vitest 全绿。

---

### 4.2 R3：项目档案「先进修改中再改」

#### 4.2.1 状态矩阵（实施基准，落到后端能力函数）

| 档案 | 状态 | 负责人 OWNER | 项目管理员（`maintenance:configure/override`、DEPT_ADMIN） | 协作人 | 教师本人 |
|---|---|---|---|---|---|
| PROJECT | `draft` / `rejected` | ✅ 直接编辑 | ✅ | ✅ 自己那份 | — |
| PROJECT | `submitted` | 🔶 **先「发起修改」→ 修改中 → 编辑** | 🔶 同左 | ❌ | — |
| PROJECT | `archived` | 🔶 **先「发起修改」→ 修改中 → 编辑** | 🔶 同左 | ❌ | — |
| PROJECT | `void` | ❌ | ❌ | ❌ | — |
| PROJECT | `修改中`（`ARCHIVE_AMEND_DRAFT`） | ✅ 申请人本人 | ✅ 申请人本人 | ❌ | — |
| MAINTENANCE | 年度记录 `draft` / `finalized` | — | ✅ | — | ✅ 本人那份（免审） |
| MAINTENANCE | 年度记录 `cancelled` | — | ✅ 仅「撤销取消」 | — | ❌ |

#### 4.2.2 后端改动

1. **新增能力函数**（`backend/app/services/archive_service.py`，紧跟 `can_edit` 之后）
   `can_edit_archive_content(principal, archive) -> tuple[bool, str | None]`
   - 返回 `(可编辑, 只读原因码)`；原因码枚举：`draft_ok / amend_draft / need_amend_request / void / cancelled / not_owner`
   - 规则严格按 §4.2.1；**不再直接读 `archive.status` 做布尔判断**
2. **放宽 `request_amend` 的入口状态**（`:2429`）
   - `status != ARCHIVED` ⇒ 改为 `status not in (ARCHIVED, SUBMITTED)`
   - 原状态为 `submitted` 时：进「修改中」前**撤回在途审核**（写 `ReviewRecord(action="amend_withdraw")`、清理 pending 审核人解析结果），`prev_status=submitted`
   - `submit_amend`（`:2529`）里 `ReviewRecord(from_status=...)` 现在**写死 `ARCHIVED`**，改成 `archive.prev_status or ARCHIVED`
3. **`_instance_read`（`:1414-1437`）改为读能力函数**
   - PROJECT：`editable = can_edit_archive_content(...)[0]`（`submitted`/`archived` 时 false，但随后 `readonly_reason` 会告诉前端"可发起修改"）
   - MAINTENANCE：**按年度记录状态**判定（见 §4.5）
4. **`_ensure_archive_instance_editable`（`:376-401`）与 `_assert_instance_visible`（`:475`）**
   - 维护档案豁免键：`series_key` → **`archive_entry_service.is_maintenance_archive(archive)`**（`archive_entry_service.py:102`，按 `archive_type` 判）
   - PROJECT：保持「非修改中不可直改」，但 `submitted` 也应先走 amend（不再被 §4.2.2.1 放行的写路径静默打回 draft）
5. **`FormInstanceRead` 增字段**（`backend/app/schemas/forms.py:74-100`）
   - `readonly_reason: str | None`
   - `can_amend: bool`（是否可以向用户展示「发起修改」）
6. **`update_archive`（`:1815`）鉴权修正**
   - 从 `can_edit(principal, ctx)` 换成 `ensure_can_edit_archive(principal, archive)`（`:1401`，已含「修改中仅申请人」例外）
   - 理由：现在能力位与接口口径分叉（见 §3.4）；修正后「修改中」的元数据写入才有唯一真源

#### 4.2.3 前端改动

- `frontend/src/components/ArchiveDetailDrawer.vue`
  - `canRequestAmend`（`:134`）：`status === 'archived'` → `status === 'archived' || status === 'submitted'`；按钮文案「申请修改」→「**发起修改**」
  - `canOpenFormEdit`（`:126`）：归档态下 `canEditArchivedForm` 保留（super / configure / override 直改）**不动**，但把 `:545` 的 `can-request-amend` 与 `:544` 的 `can-edit-form` 组合口径与 §4.2.1 对齐
- `frontend/src/api/forms.ts:55-73` `FormInstance` 同步加 `readonly_reason` / `can_amend`
- `frontend/src/views/FormFillView.vue:683-688`：只读提示改为**渲染 `readonly_reason`**
  - `need_amend_request` → 「该档案已提交/已归档，需先在档案详情点『发起修改』」
  - `cancelled` → 「该年度记录已作废，可由管理员『撤销取消』」
  - 其余按码映射，**前端不再拼状态**

**验收**：教研管理员打开 image4 那种项目档案 → 表只读但出现「发起修改」；发起后两张表可编辑、可保存草稿；点「提交修改」→ 进审核；审核通过 → 仍 `archived`、`review_kind=None`。

---

### 4.3 R4：概览页三项

#### 4.3.1 R4a 维护档案不显示「最新成果」

- `frontend/src/components/ArchiveOverviewTab.vue:79-88`
  - 「最新成果」「最新 PDF」加 `v-if`（推荐由后端能力位控制，见下）
- `backend/app/services/archive_service.py:1502` 能力位块新增 `show_outcome: bool`（`MAINTENANCE=False`，其余 True），前端只读能力位、不判类型
- 顺带修「档案状态」口径（`:74-77`）
  - MAINTENANCE → 显示 `lifecycle_status`（进行中 / 已关闭）
  - 其它 → 维持 `status`
  - 由能力位 `status_kind: 'archive' | 'lifecycle'` 下发，前端不判类型

#### 4.3.2 R4b 两个类型都提供「编辑信息」

- `archive_service.py:1503 can_edit_metadata` 改为：
  - `MAINTENANCE`：`lifecycle_status == 'active'` 且（本人 / 项目管理员）⇒ true
  - `PROJECT`：`archive:update` 且 `status != void` ⇒ true（`archived` / `submitted` 也给 true，因为点进去会走 §4.3.3）
  - 其余维持原样

#### 4.3.3 R4c 改信息要过提交（复用修改中通道）

**规则（按档案类型分流）**

| 类型 | 状态 | 「编辑信息」行为 |
|---|---|---|
| PROJECT | `draft` / `rejected` | 直接 PATCH（现状） |
| PROJECT | `submitted` / `archived` 且未在修改中 | 保存前先 `requestArchiveAmend`（弹「修改原因」），再 `updateArchive` 写草稿值；提示「已保存到修改中，请点『提交修改』」 |
| PROJECT | `修改中` | 直接 `updateArchive` 写草稿值 |
| MAINTENANCE | `lifecycle_status=active` | **免审直改**（维护档案不走审核，`_reject_maintenance_review` 硬约束） |

**改动点**

- 前端 `ArchiveDetailDrawer.vue`
  - `openEditInfo`（`:270`）/ 保存函数（`:289`）：加"是否已在修改中"分支
  - 编辑信息弹窗（`:562`）在需要 amend 时增加**「修改原因」必填项**（与后端 `ArchiveRequestReason` 口径一致）
  - 提交成功后 `changed` 事件照发，列表刷新
- 后端
  - `update_archive`（`:1815`）允许 `ARCHIVE_AMEND_DRAFT` 下的写入（§4.2.2.6 已含）
  - 已归档但**不在修改中**的 `PATCH` ⇒ 明确 `400/403`（禁止绕过），提示「请先发起修改」

**验收**：项目档案「编辑信息」保存后**不立即生效**，状态变「修改中」；「提交修改」→ 审核；审核通过才看到新值。维护档案改信息立即生效（免审）。

---

### 4.4 R5：手动上传界面按最新逻辑重做

**分叉规则（按 `form.archive_type`）**

| 选项 | 表单/按钮 | 说明 |
|---|---|---|
| 维护档案 | 按钮「**上传并归档**」（无审核措辞）；必填 **栏目 / 负责人 / 学年** | 维护档案免审；落到「同负责人+同栏目+同表」那条**逻辑档案**的年度记录上 |
| 项目档案 | 保留「存为草稿 / 上传并提交审核」 | 项目档案走负责人最终提交 + 学院审核 |

**改动点**

- `frontend/src/views/ArchivesView.vue:1077-1250`
  - 按 `form.archive_type` 分叉按钮与必填校验
  - 提示文案（`:1237`）重写：删掉「教师 → 教研室审核人」旧链，改述「维护档案免审即时归集 / 项目档案需提交审核」
- `frontend/src/views/ArchivesView.vue:413 submitUpload`
  - `archive_type === 'MAINTENANCE'` 时**不再调 `submitArchive`**
  - 非表格文件（`uploadMode==='file'` 且扩展名不属表格类）⇒ **不再 `createArchive(file=…)` 建 `archive_version`**，改挂附件（复用 `archive_member_attachment` / 年度附件既有服务）
- 编号规则提示与 `backend/app/services/archive_code_service.py` 的最新实现对齐（含 `.I/.II` 去重后缀说明）

**验收**：选维护档案 → 无审核措辞、按钮为「上传并归档」；选项目档案 → 有「上传并提交审核」；仅附件上传**不新增 `archive_version`**。

---

### 4.5 共用根因：维护档案在线表格「保存 403 / 全只读」

> 与 R3 共用 `_instance_read` 这个判定点，**必须同批修**，否则 R3 改完维护档案仍然坏的。

1. **读路径**：`_instance_read` 对 MAINTENANCE 改为按**年度记录状态**判定
   - 复用 `archive_entry_service.entry_for_instance(session, instance.id)` 取年度记录
   - `can_edit_entry(item)`（`archive_entry_service.py:117`，`_EDITABLE = (draft, finalized)`，`:74`）⇒ `draft/finalized` 可编辑，`cancelled` 不可
2. **写路径**：`_ensure_archive_instance_editable`（`:392`）与 `_assert_instance_visible`（`:475`）的豁免键 `series_key` → `is_maintenance_archive(archive)`
3. **`can_edit_metadata`**：见 §4.3.2（维护档案按 `lifecycle_status`）
4. **`FormFillView.vue:683-688`** 只读文案按 `readonly_reason` 渲染（§4.2.3）

**验收**：维护档案 `archive.status=archived` + 年度记录 `draft` ⇒ 在线表格可编辑、`保存` 成功并生成新 revision；年度记录 `finalized` 仍可编辑；`cancelled` 才只读。

---

## 5. 接口契约变更汇总

| 接口 | 变更 |
|---|---|
| `GET /archive-forms/instances/{id}` | 响应新增 `readonly_reason`、`can_amend`；`editable` 判定改为 §4.2.1 矩阵 |
| `GET /archives/{id}` | 能力位新增 `show_outcome`、`status_kind`；`can_edit_metadata` 按 §4.3.2 放宽 |
| `POST /archives/{id}/amend-request` | 允许状态 `archived` → `archived \| submitted`；`submitted` 时撤回在途审核 |
| `PATCH /archives/{id}` | 已归档但非「修改中」⇒ 明确拒绝；「修改中」按 `ensure_can_edit_archive` 放行 |
| `POST /archives/{id}/amend-submit` | `ReviewRecord.from_status` 用 `prev_status`，不写死 `archived` |

> **无数据库迁移**：本轮不动表结构（`review_kind` / `prev_status` / `edit_pdf_dirty` 均已存在）。
> **无权限码变更**：不新增码、不改种子授予面，`init_db` 无需执行。

---

## 6. 测试清单（照 Phase 65/70 风格：纯函数 + 打桩 session）

**后端**

- `can_edit_archive_content` 矩阵：PROJECT × (`draft/submitted/rejected/archived/void/修改中`) × (OWNER / 管理员 / 协作人 / 无关人)
- `_instance_read`：PROJECT `submitted` ⇒ `editable=False` + `readonly_reason='need_amend_request'`；`修改中` ⇒ `True`
- `_instance_read`：MAINTENANCE + `archive.status=archived` + 年度记录 `draft/finalized` ⇒ `True`；`cancelled` ⇒ `False`
- `_ensure_archive_instance_editable`：MAINTENANCE ⇒ 不抛；PROJECT `archived` 非修改中 ⇒ 抛
- `request_amend`：`submitted` ⇒ 允许且撤回在途审核；`draft` ⇒ 400
- `submit_amend`：`from_status` 取 `prev_status`
- `update_archive`：已归档非修改中 ⇒ 拒绝；修改中 ⇒ 放行
- `can_edit_metadata`：MAINTENANCE(`active`) ⇒ true；PROJECT(`archived`) ⇒ true；`void` ⇒ false

**前端**

- `TeacherArchiveTabs`：已归档行**不渲染**「预览」；点「详情」`emit('open-archive-tab', id, 'overview')`
- `ArchiveOverviewTab`：MAINTENANCE 不渲染「最新成果」/「最新 PDF」；`status_kind='lifecycle'` 时显示进行中/已关闭
- `ArchiveDetailDrawer`：`status='submitted'` ⇒ 出现「发起修改」；`inAmendDraft` ⇒ 可直接编辑
- `FormFillView`：`readonly_reason` 三种码 → 三种文案
- `ArchivesView`：维护档案分支**不调** `submitArchive`

---

## 7. 门禁（与既有口径一致）

```bash
# 前端
cd frontend && npm run typecheck && npm run lint && npm run test && npm run build
# 后端
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>     # 允许既有 13 条基线，零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q              # 允许 9 条 WinError 1225（本机无 PG）
cd backend && ./.venv/Scripts/python.exe -m alembic heads           # 必须单头
```

---

## 8. 端到端验收清单

1. 教师端「已归档」行：只有「详情 / 下载」；点详情进档案详情抽屉，无小弹窗
2. 教研管理员打开已提交/已归档项目档案：表只读 + 有「发起修改」；发起后**可编辑**；「提交修改」→ 进审核；审核通过后档案仍 `archived`
3. 项目档案审核**退回**后：回到「修改中」，申请人可继续改并再次提交
4. 项目档案「编辑信息」：保存后**不立即生效**；走「提交修改 → 审核」
5. 维护档案概览：**无「最新成果」/「最新 PDF」**；档案状态显示**进行中/已关闭**
6. 维护档案「编辑信息」：可编辑且免审即时生效
7. 维护档案在线表格：年度记录 `draft/finalized` ⇒ **可编辑可保存**（生成新 revision）；`cancelled` ⇒ 只读且文案正确
8. 手动上传：维护档案 → 「上传并归档」无审核措辞；项目档案 → 保留「上传并提交审核」；仅附件**不产生 `archive_version`**
9. 回归：项目提交/审核、维护年度记录、归档 PDF 生成、协作可见性（Phase 70）全部不红

---

## 9. 本轮不做（明确出范围，避免误伤）

| 项 | 原因 |
|---|---|
| R2 字体 / 字号 / 颜色 | 决策：**继续使用纯 Markdown**。Markdown 语法无字体/颜色；字号只能靠 H1~H6 层级。若后续仍要，须另开 Phase 评估「受控 class 白名单 + 服务器字体安装」 |
| 新增审核机制 / 权限码 | 一律复用 `review_grant` 与既有 amend 两段式 |
| 表结构迁移 | 不需要（本轮零迁移） |
| 项目档案 `archived` 直接可改 | 明确禁止绕过「修改中」，保留留痕与审核 |
| 维护档案套审核 | 违反 Phase 64/68「维护档案免审」铁律 |

---

## 10. 实施顺序（建议切 5 个提交，逐个可回滚）

| # | 提交 | 内容 | 风险 |
|---|---|---|---|
| 1 | `R1 去预览 + 详情升级` | §4.1 | 低 |
| 2 | `概览收敛` | §4.3.1 + §4.3.2 能力位（不含 R4c） | 低 |
| 3 | `维护档案可编辑（共用根因）` | §4.5 | 中 |
| 4 | `项目档案先进修改中再改` | §4.2（含 `request_amend` 放宽 + `FormInstanceRead` 新字段 + 前端只读文案） | 中高 |
| 5 | `改信息走修改中 + 手动上传分叉` | §4.3.3 + §4.4 | 高（动接口契约） |

**每个提交后**跑 §7 门禁；第 4、5 步额外跑 §8 的 2/3/4 条验收。
