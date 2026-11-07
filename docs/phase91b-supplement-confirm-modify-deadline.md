# Phase 91b（补充）：确认入口 / 归档后修改 / 整档截止 / 上传文件口径 / 空档案

> 落档：2026-10-07 | **本文是 `phase91-project-material-member-status-and-submit-gate.md` 的追加部分**，
> 由用户逐条拍板后补充；**phase91 主文档写于本批决策之前，未包含以下内容**。
> 状态：**待实施** | **无数据库迁移**
> ⚠️ 实施顺序：等 phase91 主实现落盘 + 门禁跑完，再做本文；不要并行改同一批文件。

## 0. 本文范围（6 条）

| § | 内容 | 用户拍板 |
|---|---|---|
| §1 | 列表「截止时间」改用整档口径（与详情一致） | 报障 |
| §2 | 「上传文件」两处列表改不可点提示 + 补回代传 | **A** |
| §3 | 归档后的「修改」入口（超管/学院/教研直改，教师只读） | 「教研改完提交审核，审核终版」+「超管都没法修改」 |
| §4 | 空档案不得归档（§2.1 的连带验收） | 实证 archive 232 |
| §5 | 协作人「确认」迁到详情抽屉；负责人不确认只提交 | 「负责人不用确认，协作人全部确认了，负责人才能提交」+「标记完成可以去掉了」 |
| §6 | 「确认」可用性与写闸同源 + 错误不再叠弹 | 「这个逻辑注意」 |

---

## 1. 列表「截止时间」与详情不一致（整档口径）

**现象**：同一维护档案，详情概览「截止日期 = 2027-08-31」，列表「截止时间」列显示「未设截止」。
**根因**：这一行是**聚合行**（Phase 64：一行 = 一条逻辑档案挂多份材料）。
- 详情用 `ArchiveDetail.deadline = max_item_deadline()`（`archive_service.py:775`，整档最大）
- 列表用 `TeacherArchiveTabs.vue:549` → `row.item.deadline ?? '未设截止'`（只取**代表材料**）

**改法**：
1. 新增纯函数 `archiveDeadline(years)` → 取非空 deadline 的**最大值**；全空返回 null
2. `TeacherArchiveTabs.vue` 的「我维护中的档案 / 已提交 / 已归档」三个页签的截止列**共用它**
3. 详情侧若已有等价逻辑，收敛到同一函数（不要两份 max）
4. ⚠️ **先验证** `/maintenance/mine` 的 `years[]` 是否带每份材料的 deadline；若不带，再动后端投影补 `archive_deadline`，**不要先改接口**

**测试**：3 份材料仅 1 份有 deadline → 显示它；全空 → 「未设截止」；2 份不同 → 显示较晚的；单份 → 行为不变。

---

## 2. 「上传文件」不可点提示（A 方案）

**现状（实测）**：
- `TeacherArchiveTabs.vue:493` ✅ 已是 `<span class="form-hint">上传文件</span>`
- `MyMaintenancePanel.vue:706` ❌ 仍是 `<el-button link @click="openUploadMaterial(row)">`
- `MaintenanceConfigPanel.vue:597` ❌ 同上
- `ArchiveOutcomeTab.vue:275-283` 详情右上「上传文件 / + 新增材料」= **真正上传入口，保留不动**

**改法（A）**：
1. 两处列表都改 `<span class="form-hint">上传文件</span>`；各自清掉 `openUploadMaterial` / `uploadVisible` / `uploadArchiveId` / `uploadItemId` / `<UploadMaterialDialog>` 挂载（`MyMaintenancePanel:1046`、`MaintenanceConfigPanel:852`）/ import
2. **补回「代负责人上传」**（否则学院/教研全系统失去代传入口）：
   - `ArchiveOutcomeTab.vue` 右上按钮：**管理员**点击时先确定「材料归属人」（默认 = `archive.responsible_user_id`，候选 = 本档案成员）
   - 透传 `ownerUserId / ownerName` 给 `UploadMaterialDialog`；**教师不弹选择**（谁上传算谁的）
   - 是否弹选择的判据**用能力位/权限码**，禁止前端拼角色名；归属人候选**必须来自后端**
   - 文案复用 `UploadMaterialDialog` 现有 `delegateHint`
3. `UploadMaterialDialog.vue` **保留**

**测试**：两处渲染为 `<span>`（源码审查 `openUploadMaterial` 归零）；管理员上传 → 材料归负责人、`uploader_id` 记实际操作人；教师上传 → 归自己；`+ 新增材料` 回归不变。

---

## 3. 归档后的「修改」入口（编辑权分级）

**现象**：已归档项目档案「归档文件」行只有 预览/下载/删除，**没有「修改」**；**超管也没有**（用户实测 GM 账号）。
**根因（自锁）**：`archive_entry_service.can_delete_project_version()`（`:349-352`）与 `can_edit_form` 同款判据：

```python
if status in (ARCHIVED, VOID):
    return bool(is_admin and review_kind == ARCHIVE_AMEND_DRAFT)
```

`is_admin`（含超管）已为真，却**被第二个条件一票否决**；而"进修改中"的唯一入口（申请修改）在 phase83 被删 → **改不了 → 永远进不了修改中 → 永远改不了**。与身份无关。

**口径（用户拍板）**：
| 角色 | 已归档 |
|---|---|
| 超管 / 学院（`data_scope=COLLEGE` 同院，或 `maintenance:project:dispatch`） | **直接可改** |
| 教研（`maintenance:configure\|override` 本范围） | **直接可改**，**不需要先「申请修改」** |
| 教师（负责人） | 只读 |

**改法**：
1. 新增 `can_edit_project_version(principal, archive)` —— 与 §2.7/§3 删除权**同一判据函数族**，不得各写一份
2. `versions[].can_edit_form` + `ArchiveDetail.capabilities` 用该函数下发
3. **不补「申请修改」按钮**（phase83 已把提交统一到填报页）
4. 首次保存自动进 `ARCHIVE_AMEND_DRAFT`（复用维护档案 phase78 §2.3 口径，不另造）
5. **提交审核 → 审核通过才是终版**：填报页「保存并提交审核」→ `POST /archives/{id}/amend-submit`
   - 通过：`_settle_amend_products()` 生成新归档 PDF 并**设为 `current_version`（终版）**，旧版本留在「历史记录」
   - 退回：**原终版不动**，档案仍 `archived`，退回原因给申请人
   - 无审核人：**400**（与 §2.1 同一条断言）
6. 「历史记录」页签的非当前版本行 → 同样读该函数族，**非当前版本可「删除」**（截图 v1 只有 预览/下载 = 同源症状）

**测试**：超管/学院/教研 已归档 → 出现「修改」且能进填报页；教师 → 不出现；审核前 `current_version` 不变；审核通过 → 指向新版本；退回 → 不变；无审核人 → 400；历史页签非当前版本出现「删除」。

---

## 4. 空档案不得归档（§2.1 的连带验收）

**实证**：线上 archive **232**（`M-C-JX-R-JX-RJ-S1-202600-1234567890`，21321）`maintenance_item=0` / 附件=0 / `archive_version=1`，却是 `archived` —— 是「无审核人 → 免审直通」的产物。

**要求**：
- phase91 §2.1 落地后**加一条验收**：无材料、无附件、无在线表格内容的档案 → 提交必须 400
- 存量同类空档案**不回溯处理**（只在 §6 登记可人工清理）
- 附件页签对"0 附件"显示「暂无附件」**是正确行为**，不要加兜底展示

---

## 5. 协作人「确认」迁到详情抽屉；负责人不确认只提交

**口径（用户拍板，写死）**：
- **负责人**：**永不显示「确认」**，只显示「提交项目」
- **协作人**：不显示「提交」，只在**详情抽屉右上角**显示「确认」
- **闸门**：协作人**全部 ready**，负责人才允许提交（无协作人时按 phase91 §2.2 —— 允许提交）

**改动**：
1. 后端 `ArchiveDetail.capabilities` 增：`can_confirm_member`（当前用户是 CONTRIBUTOR 且 `member.status != ready`；**OWNER 恒 false**）、`member_id`（后端给，禁止前端拼）、`pending_member_names`（未确认协作人名单）
2. `archiveActions.ts` 新增动作码 `confirm_project_member`（label「确认」）；`resolvePrimaryAction` 优先级**写死并写注释**：**确认 > 提交项目 > 查看归档文件**
3. `ArchiveDetailDrawer`：加 case → `markMemberReady(archiveId, memberId)` → 提示「已确认，等负责人提交」→ 刷新
4. 「提交项目」按钮：`pending_member_names` 非空 → **disabled + tooltip**「还有 N 位协作人未确认：张三、李四」（不再点了才 400）
5. **各端去掉「标记完成」**（一个不漏）：
   - `TeacherArchiveTabs.vue:311 / :384` + `onSubmit` 协作人分支 + import → 删
   - **`FormFillView.vue:554`**（填报页）`markMemberReady` 调用 + `:33` import → 删
   - `ProjectConfigPanel.vue:502` placeholder「标记完成」→「确认」
   - `api/maintenance.ts` 的 `markMemberReady` **保留**；`:97/:105` 注释改「确认」
6. 后端闸门**不放宽**：`owner_submit_project`(`maintenance_chain_service.py:6104-6123`) 与 `submit_archive`(`archive_service.py:2440-2472`) 都保持"协作人全 ready 才能提交"

**测试**：负责人只有「提交项目」；协作人只有「确认」；有未确认 → 提交置灰+tooltip，直调仍 400；全确认 → 可提交；无协作人 → 可提交；`markMemberReady` 接口回归不变。

---

## 6. 「确认」可用性与写闸同源 + 错误不再叠弹

**现象**：协作人点「标记完成」→ 红条「该成员名下没有分配到表格；附件模式请先上传附件再标记完成」，**同一红条叠了 5 条**。

**根因**：校验在 `maintenance_chain_service.py:6017-6038` ——
`form_ids = member.assigned_scope` 为空 → 查不到 items → 进附件分支 → 该成员附件数为 0 → 400。
**判据本身正确**（附件模式就是"先传附件再确认"）；错在**前端无前置能力位**（能点才 400）+ **同一错误重复弹**。

**改法**：
1. 抽纯函数（**写闸与能力位同源，两处共用**）：
```
can_mark_member_ready(member, items, attachment_count) -> (bool, reason|None)
  - member.role == "OWNER"              → (False, "负责人无需确认，请直接提交项目")
  - items 里已有 archived/ready          → (False, "已完成，如需修改请联系负责人重新开放")
  - items 为空（附件模式）且附件数 == 0   → (False, "请先上传附件再确认")
  - 其余                                → (True, None)
```
`mark_member_ready()` 与 `capabilities.can_confirm_member` **都调它**；capabilities 同时下发 `reason`，前端据此做提示，**不要前端自己拼规则**。
2. 前端：`can_confirm_member=false` → **不渲染**「确认」；需要解释时在材料清单/附件页签给一行灰字（用后端 `reason`）
3. **错误去重**：同一次交互只弹一条；先定位重复来源（`onSubmit` 多次触发 or 实时刷新重放）再对症修，并写进实施记录

**测试**：附件模式未传附件 → 不渲染 + 直调仍 400；已传附件 → 出现且确认后 `ready`；有表模式未填 → 不出现；已 ready/已归档 → 不出现；负责人恒不出现；一次交互 toast 调用次数 == 1。

---

## 7. 门禁 / 不部署

- 后端：`ruff` / `mypy`（基线 16 errors / 6 files，零新增）/ `pytest`（基线 9 条 `WinError 1225`；`test_previews.py::test_ticket_rejects_tampering` 为伪随机 flaky，不算回归）
- 前端：`npx vue-tsc --noEmit` / `npx eslint .` / `npx vitest run` / `npx vite build`
- 全绿后**停下汇报，不部署**
