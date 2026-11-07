# Phase 166：已退回的项目档案不能再次提交（前端入口缺失）

> 2026-10-19。**后端一直是通的，缺的只是前端那个按钮。**
>
> 一句话：`archiveActions.ts` 的 `projectPrimary()` 只认 `status === 'draft'`，
> `rejected` 落到兜底分支「查看内容」；能力位 `can_submit_project` 明明是 `true`，
> 用户却看不到任何提交入口 —— 于是「被退回」在观感上等于「这档案废了」。

## 1. 根因

### 1.1 后端三处都放行 `rejected`

| 位置 | 代码 | 结论 |
|---|---|---|
| `backend/app/services/archive_service.py:134` | `ARCHIVE_SUBMITTABLE_STATUSES = {"draft", "rejected"}` | 状态集合**含**已退回 |
| `archive_service.py:2796` | `if archive.status not in ARCHIVE_SUBMITTABLE_STATUSES and not principal.is_super:` | 闸门只认这个集合，`rejected` 直接过 |
| `archive_service.py:1770` | `can_submit_project = is_project and not _in_review and not is_super and can_edit(...)` | **不看** `rejected`；`_in_review` 只含 `submitted` / `reviewing` → 负责人拿到的就是 `true` |

也就是说：负责人打开退回的档案时，后端详情接口已经下发了
`can_submit_project: true`，前端却把它当成「不能提交」。

### 1.2 前端只有一处卡住

```ts
// 旧代码（frontend/src/utils/archiveActions.ts）
if (status === 'draft' && canSubmit) { … 提交项目 … }
// rejected 不满足 → 直落兜底
return { code: 'view_content', label: '查看内容', type: 'primary' }
```

`canSubmit` 为真、状态为 `rejected` 的组合**没有任何分支接住**，
于是主操作恒为「查看内容」。

## 2. 修改点（只动前端一个函数）

`projectPrimary()` 的判据从「只认 draft」改成「draft 或 rejected」，文案按动词拼：

```ts
const isResubmit = status === 'rejected'

if ((status === 'draft' || isResubmit) && canSubmit) {
  const verb = isResubmit ? '重新提交' : '提交'
  if (opts?.deptAdmin) {
    return { code: 'submit_archive', label: opts.hasReviewer ? `${verb}审核档案` : `${verb}档案`, type: 'primary' }
  }
  return { code: 'submit_archive', label: `${verb}项目`, type: 'primary' }
}
```

### 2.1 文案矩阵（八种组合）

| 状态 | 身份 | 有审核人 | 主操作文案 |
|---|---|---|---|
| `draft` | 教师 / 学院 / 超管 | — | 提交项目 |
| `draft` | 教研管理员 | 是 | 提交审核档案 |
| `draft` | 教研管理员 | 否 | 提交档案 |
| `rejected` | 教师 / 学院 / 超管 | — | **重新提交项目** |
| `rejected` | 教研管理员 | 是 | **重新提交审核档案** |
| `rejected` | 教研管理员 | 否 | **重新提交档案** |

`rejected` 且 `can_submit_project === false`（协作人 / 不在数据范围 / 不可编辑）→
仍回落「查看内容」，**不给协作人提交入口**。

### 2.2 优先级不变

1. `unconfirm_project_member` / `confirm_project_member`（协作人确认类，最高）
2. `submit_amend`（修改中，`amendPrimary`）
3. `submit_archive`（**draft / rejected**）
4. `submitted` → `review` / `view_timeline`
5. 其余（`archived` / `void` / 能力位为假）→ `view_content`

动作码**没有新增**：重提复用 `submit_archive`，所以抽屉分发
（`case 'submit_archive': → onSubmitArchive()`）与 `submitArchive()` 的确认框、
「有审核人 → 送审」「无审核人 → 免审直通归档」分支**一行未改**。

## 3. 明确不做

- 不改 `ARCHIVE_SUBMITTABLE_STATUSES`；
- 不改 `can_submit_project` 的权限口径；
- 不改 `submit_archive()` 的状态闸 / 审核链 / 成员确认逻辑；
- 不给协作人显示提交按钮；
- 不让 `submitted` / `archived` 出现提交入口；
- 不动 `amendPrimary` 的优先级。

## 4. 测试

前端 `frontend/src/phase166RejectedProjectResubmit.spec.ts`（17 例）：

- 已退回 + 可提交 → `submit_archive` /「重新提交项目」/ `type: primary`；
- 教研管理员两档文案（有 / 无审核人）；
- 已退回 + 无提交能力（协作人）→「查看内容」；能力位未下发也不冒充可提交；
- 回归：草稿仍「提交项目」、已提交仍「审核 / 查看审核进度」、已归档 / 已作废仍「查看内容」；
- 「修改中」优先级高于重提（`has_pending_amend && can_submit_amend` → `submit_amend`）；
- 协作人确认 / 取消确认仍最前；
- 源码契约：抽屉分发到 `onSubmitArchive`，且该处理函数**不含** `status === 'draft'` 二次判断；
- 八种文案组合逐条比对。

前端 `frontend/src/utils/archiveActions.spec.ts`：原「已归档 / 已退回 / 已作废 → 查看内容」
拆成两条 —— 归档 / 作废一条，**已退回但无能力位**一条（钉住协作人仍然看不到入口）。

后端 `backend/tests/test_phase67_archive_capabilities.py` 新增 2 例（**不改业务代码**）：

- `test_rejected_project_owner_still_has_submit_capability`：`rejected` 下负责人
  `can_submit_project is True`；`submitted` 为 `False`；无关人员为 `False`；
- `test_submit_gate_admits_draft_and_rejected_only`：集合恰为 `{draft, rejected}`，
  `submit_archive()` 的闸门认这个集合，且函数体内**没有** `"draft"` 字面量
  （防止有人把前端那种「只认草稿」的写法搬回服务层）。

> 真库端到端「rejected → submit → submitted」本机无 PostgreSQL 跑不了，
> 用「集合口径 + 能力位 + 闸门源码契约」三条替代钉住前提。

## 5. 验收

1. 项目档案被退回，负责人打开详情 → 主操作「重新提交项目」/「重新提交审核档案」；
2. 点击 → 走既有 `submitArchive()`，确认框与免审直通逻辑不变；
3. 协作人打开同一档案 → 仍是「查看内容」；
4. 草稿 → 「提交项目」；已提交 → 「审核 / 查看审核进度」；已归档 → 「查看内容」。

## 6. 门禁

```
frontend: vue-tsc --noEmit / eslint / vitest run / vite build
backend:  pytest tests/test_phase67_archive_capabilities.py -q
```
